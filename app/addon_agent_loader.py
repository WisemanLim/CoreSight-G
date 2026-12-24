"""Addon Agent 동적 핫 디플로이 로더 (F4).

참조: SmartHaccp-MultiAgent app/addon_agent_loader.py
패턴: importlib.util.spec_from_file_location → router 추출 → app.include_router()
"""
import importlib.util
import logging
import re
from pathlib import Path

from fastapi import FastAPI

logger = logging.getLogger("uvicorn.error")

_app: FastAPI | None = None
_DEPLOYED_DIR = Path("addon-agents/deployed")
_active_prefixes: set[str] = set()  # /api/addon/{key} — 활성 라우트 추적
_routes: dict[str, list] = {}  # prefix → include_router 가 추가한 라우트 객체 (재배포 시 제거용)


def _pg_to_sqlite(sql: str) -> str:
    """PostgreSQL DDL → SQLite 호환 변환 (SQLite 환경에서만 적용)."""
    from app.core.config import settings
    if not settings.database_url.startswith("sqlite"):
        return sql
    sql = re.sub(r"\bSERIAL\b", "INTEGER", sql, flags=re.IGNORECASE)
    sql = re.sub(r"\bBOOLEAN\b", "INTEGER", sql, flags=re.IGNORECASE)
    sql = re.sub(r"\bDEFAULT\s+NOW\s*\(\)", "DEFAULT CURRENT_TIMESTAMP", sql, flags=re.IGNORECASE)
    sql = re.sub(r"\bDEFAULT\s+FALSE\b", "DEFAULT 0", sql, flags=re.IGNORECASE)
    sql = re.sub(r"\bDEFAULT\s+TRUE\b", "DEFAULT 1", sql, flags=re.IGNORECASE)
    sql = re.sub(r"\bVARCHAR\s*\(\s*\d+\s*\)", "TEXT", sql, flags=re.IGNORECASE)
    return sql


def split_sql(text: str) -> list[str]:
    """SQL 을 문장 단위로 분리 — 문자열·식별자·주석·$tag$ 본문 안의 `;` 는 무시."""
    token = re.compile(
        r"'(?:[^']|'')*'|\"(?:[^\"]|\"\")*\"|--[^\n]*|/\*.*?\*/|(\$\w*\$).*?\1|;",
        re.DOTALL,
    )
    stmts, start = [], 0
    for m in token.finditer(text):
        if m.group() == ";":
            stmts.append(text[start:m.start()])
            start = m.end()
    stmts.append(text[start:])
    # 주석만 남은 조각은 제외
    return [s.strip() for s in stmts if re.sub(r"--[^\n]*|/\*.*?\*/", "", s, flags=re.DOTALL).strip()]


async def apply_sql(sql_path: str) -> None:
    """addon SQL 파일 실행 (CREATE TABLE IF NOT EXISTS — 멱등)."""
    from app.db import execute_write
    path = Path(sql_path)
    if not path.exists():
        logger.warning("[addon_loader] sql_path 없음: %s", sql_path)
        return
    sql_text = path.read_text(encoding="utf-8")
    for stmt in split_sql(sql_text):
        try:
            await execute_write(_pg_to_sqlite(stmt))
        except Exception as exc:  # noqa: BLE001 — 기존 객체 충돌 등은 배포를 막지 않되 기록한다
            logger.warning("[addon_loader] SQL 실패 %s: %s — %.80s", sql_path, exc, stmt)
    logger.info("[addon_loader] sql applied: %s", sql_path)


async def init(app: FastAPI) -> None:
    global _app
    _app = app
    await _load_all_from_disk()


async def _load_all_from_disk() -> None:
    """DB 에 등록된 활성 Addon Agent — SQL 적용 후 라우터 로드 (앱 재시작 복원)."""
    from app.db import fetch_all
    rows = await fetch_all(
        "SELECT agent_key, router_path, api_prefix, sql_path FROM tbl_addon_agents WHERE is_active = 1"
    )
    count = 0
    for row in rows:
        if row.get("sql_path"):
            await apply_sql(row["sql_path"])
        if load_router(row["agent_key"], row["router_path"], row["api_prefix"]):
            count += 1
    logger.info("[addon_loader] restored %d/%d addon(s) from DB", count, len(rows))


def _remove_routes(api_prefix: str) -> None:
    """이전 배포분의 라우트 제거 — 남아 있으면 옛 핸들러가 먼저 매칭된다."""
    old = {id(r) for r in _routes.pop(api_prefix, [])}
    if _app is None or not old:
        return
    _app.router.routes[:] = [r for r in _app.router.routes if id(r) not in old]
    _app.openapi_schema = None  # 스키마 캐시 무효화


def load_router(agent_key: str, router_path: str, api_prefix: str) -> bool:
    """ZIP 배포 후 라우터 파일을 런타임에 등록."""
    if _app is None:
        logger.error("[addon_loader] app 미초기화")
        return False
    if not router_path:
        return False

    try:
        spec = importlib.util.spec_from_file_location(f"addon_{agent_key}", router_path)
        if spec is None or spec.loader is None:
            raise ImportError(f"spec 로드 실패: {router_path}")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)  # type: ignore[union-attr]
        router = getattr(module, "router", None)
        if router is None:
            raise AttributeError(f"{router_path} 에 'router' 변수 없음")
        _remove_routes(api_prefix)
        before = {id(r) for r in _app.router.routes}
        _app.include_router(router, prefix=api_prefix)
        _routes[api_prefix] = [r for r in _app.router.routes if id(r) not in before]
        _active_prefixes.add(api_prefix)
        logger.info("[addon_loader] loaded %s → %s", agent_key, api_prefix)
        return True
    except Exception as exc:  # noqa: BLE001
        logger.error("[addon_loader] %s 로드 실패: %s", agent_key, exc)
        return False


def unload_router(agent_key: str, api_prefix: str) -> None:
    """활성 prefix 와 라우트 제거."""
    _active_prefixes.discard(api_prefix)
    _remove_routes(api_prefix)
    logger.info("[addon_loader] unloaded %s", agent_key)


def is_active_prefix(request_path: str) -> bool:
    """요청 경로가 활성 addon prefix에 속하는지 확인."""
    for prefix in _active_prefixes:
        if request_path.startswith(prefix):
            return True
    return False
