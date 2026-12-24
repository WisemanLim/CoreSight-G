"""Phase 32 — 인증 경계 회귀 시험 (Setup 잠금 · chat/MCP 인증 · JWT 키 · ZIP 검증)."""
import io
import os
import stat
import zipfile

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

os.environ.setdefault("ENV", "local")

from app.core.config import Settings, check_jwt_secret, check_webhook_token, settings  # noqa: E402
from app.core.security import create_access_token  # noqa: E402
from app.main import app  # noqa: E402
from app.routers import router_addon_agent  # noqa: E402


# ── fixtures ──────────────────────────────────────────────────────────────────

@pytest_asyncio.fixture
async def client(tmp_path, monkeypatch):
    """사용자가 없는 새 DB (local.db 와 격리)."""
    from app.db import apply_column_migrations, run_migrations
    monkeypatch.setattr(settings, "database_url", f"sqlite:///{tmp_path}/test.db")
    monkeypatch.setattr(router_addon_agent, "_DEPLOYED", tmp_path / "deployed")
    await run_migrations()
    await apply_column_migrations()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


def _auth(role: str = "supervisor") -> dict:
    return {"Authorization": f"Bearer {create_access_token({'sub': role, 'role': role})}"}


_ACCOUNT = {"user_id": "acc1", "username": "acc1", "password": "Passw0rd!"}

_SETUP_STEPS = [
    ("PUT", "/api/setup/llm-provider", {}),
    ("POST", "/api/setup/admin", _ACCOUNT),
    ("POST", "/api/setup/user", _ACCOUNT),
    ("POST", "/api/setup/complete", None),
]


# ── Setup 잠금 ────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("with_supervisor", [False, True])
@pytest.mark.parametrize("method,path,body", _SETUP_STEPS)
async def test_setup_steps_require_admin(client: AsyncClient, method, path, body, with_supervisor):
    if with_supervisor:
        assert (await client.post("/api/setup/supervisor", json=_ACCOUNT | {"user_id": "sv"})).status_code == 201
    assert (await client.request(method, path, json=body)).status_code in (401, 403)
    assert (await client.request(method, path, json=body, headers=_auth("user"))).status_code == 403


async def test_setup_wizard_flow(client: AsyncClient):
    """supervisor 생성 → 로그인 → 나머지 단계 → 완료 후 잠금."""
    resp = await client.post("/api/setup/supervisor", json=_ACCOUNT | {"user_id": "sv"})
    assert resp.status_code == 201
    login = await client.post("/api/auth/login", json={"user_id": "sv", "password": _ACCOUNT["password"]})
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

    for method, path, body in _SETUP_STEPS:
        if path.endswith("/user"):
            body = body | {"user_id": "acc2"}
        resp = await client.request(method, path, json=body, headers=headers)
        assert resp.status_code in (200, 201), (path, resp.text)

    assert (await client.get("/api/setup/status")).json() == {"has_supervisor": True, "completed": True}
    resp = await client.post("/api/setup/admin", json=_ACCOUNT | {"user_id": "evil"})
    assert resp.status_code in (401, 403)


async def test_setup_supervisor_locked_after_complete(client: AsyncClient):
    """완료 후 supervisor 가 없어도 무인증 재생성 불가."""
    assert (await client.post("/api/setup/complete", headers=_auth())).status_code == 200
    assert (await client.post("/api/setup/supervisor", json=_ACCOUNT)).status_code == 403


# ── chat / MCP 인증 ───────────────────────────────────────────────────────────

@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer invalid"}])
@pytest.mark.parametrize("method,path,body", [
    ("POST", "/api/agent/chat", {"message": "hi"}),
    ("POST", "/api/agent/chat/stream", {"message": "hi"}),
    ("POST", "/mcp", {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}),
    ("POST", "/mcp/board", {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}),
    ("GET", "/mcp/guide", None),
    ("GET", "/mcp/board/guide", None),
])
async def test_agent_endpoints_require_token(client: AsyncClient, method, path, body, headers):
    assert (await client.request(method, path, json=body, headers=headers)).status_code in (401, 403)


async def test_mcp_proxy_port_requires_token(client: AsyncClient):
    """에이전트별 프록시 포트는 별도 앱 — 동일하게 인증되어야 한다."""
    from app.services.mcp_proxy_server import _make_agent_app
    body = {"jsonrpc": "2.0", "id": 1, "method": "initialize"}
    async with AsyncClient(transport=ASGITransport(app=_make_agent_app("board")), base_url="http://test") as c:
        assert (await c.post("/mcp", json=body)).status_code == 401
        assert (await c.post("/mcp", json=body, headers={"Authorization": "Bearer invalid"})).status_code == 401
        resp = await c.post("/mcp", json=body, headers=_auth("user"))
    assert resp.status_code == 200
    assert resp.json()["result"]["serverInfo"]["name"] == "wise-agent-board"


# ── JWT 키 ────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("env", ["staging", "prod", "production"])
@pytest.mark.parametrize("key", ["", "change-me-in-production", "CHANGE_ME_32_CHARS_MINIMUM"])
def test_placeholder_jwt_secret_rejected(env, key):
    with pytest.raises(RuntimeError):
        check_jwt_secret(Settings(_env_file=None, env=env, jwt_secret_key=key))


def test_jwt_secret_allowed():
    check_jwt_secret(Settings(_env_file=None, env="local", jwt_secret_key="change-me-in-production"))
    check_jwt_secret(Settings(_env_file=None, env="prod", jwt_secret_key="0123456789abcdef" * 4))


@pytest.mark.parametrize("token", ["", "coresight-webhook-token"])
def test_placeholder_webhook_token_rejected(token):
    with pytest.raises(RuntimeError):
        check_webhook_token(Settings(_env_file=None, env="prod", alert_webhook_token=token))
    check_webhook_token(Settings(_env_file=None, env="local", alert_webhook_token="coresight-webhook-token"))


async def test_empty_webhook_token_never_matches(client: AsyncClient, monkeypatch):
    monkeypatch.setattr(settings, "alert_webhook_token", "")
    resp = await client.post("/api/alerts/webhook", json={"alerts": []}, headers={"Authorization": "Bearer "})
    assert resp.status_code in (401, 403)


# ── ZIP 업로드 검증 ───────────────────────────────────────────────────────────

def _zip(entries: list[tuple[str | zipfile.ZipInfo, bytes]]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries:
            zf.writestr(name, data, zipfile.ZIP_DEFLATED)
    return buf.getvalue()


def _symlink() -> zipfile.ZipInfo:
    info = zipfile.ZipInfo("Evil-link")
    info.create_system = 3
    info.external_attr = (stat.S_IFLNK | 0o777) << 16
    return info


@pytest.mark.parametrize("filename,entries", [
    ("Evil.zip", [("../evil.py", b"x")]),
    ("Evil.zip", [("/tmp/evil.py", b"x")]),
    ("Evil.zip", [("a\\..\\evil.py", b"x")]),
    ("Evil.zip", [(_symlink(), b"/etc")]),
    ("Evil.zip", [(f"f{i}", b"") for i in range(router_addon_agent._MAX_ENTRIES + 1)]),
    ("Evil.zip", [("bomb", b"\0" * (router_addon_agent._MAX_UNCOMPRESSED + 1))]),
    ("...zip", [("..-app.py", b"x")]),
    ("a b.zip", [("a b-app.py", b"x")]),
])
async def test_upload_rejects_unsafe_zip(client: AsyncClient, tmp_path, filename, entries):
    resp = await client.post(
        "/api/addon-agents/upload",
        files={"file": (filename, _zip(entries), "application/zip")},
        headers=_auth("admin"),
    )
    assert resp.status_code == 400, resp.text
    # 검증 실패 시 어떤 파일도 풀리지 않아야 한다
    assert not (tmp_path / "deployed").exists()


async def test_upload_requires_admin(client: AsyncClient):
    files = {"file": ("Evil.zip", _zip([("Evil-app.py", b"x")]), "application/zip")}
    assert (await client.post("/api/addon-agents/upload", files=files)).status_code in (401, 403)
    resp = await client.post("/api/addon-agents/upload", files=files, headers=_auth("user"))
    assert resp.status_code == 403


# ── 로그인 제한 · 로그아웃 유지 · addon 배포 (Stage 2) ─────────────────────────

async def test_login_rate_limit(client: AsyncClient, monkeypatch):
    from app.core import login_guard
    monkeypatch.setattr(login_guard, "_failures", {})
    monkeypatch.setattr(settings, "login_max_failures", 3)
    bad = {"user_id": "sv", "password": "wrong"}
    for _ in range(3):
        assert (await client.post("/api/auth/login", json=bad)).status_code == 401
    assert (await client.post("/api/auth/login", json=bad)).status_code == 429
    # 다른 계정은 영향 없음
    assert (await client.post("/api/auth/login", json=bad | {"user_id": "other"})).status_code == 401


async def test_logout_survives_restart(client: AsyncClient, monkeypatch):
    from app.core import security
    from app.db import run_migrations
    headers = _auth()
    assert (await client.get("/api/agent-registry/", headers=headers)).status_code == 200
    assert (await client.post("/api/auth/logout", headers=headers)).status_code == 200
    monkeypatch.setattr(security, "_revoked", {})   # 재시작 재현: 메모리 비움 → DB 에서 복원
    await run_migrations()
    assert (await client.get("/api/agent-registry/", headers=headers)).status_code == 401
    # 임의 문자열은 저장하지 않는다
    await client.post("/api/auth/logout", headers={"Authorization": "Bearer junk"})
    assert len(security._revoked) == 1


def test_split_sql():
    from app.addon_agent_loader import split_sql
    text = (
        "-- a; b\nCREATE TABLE t (a TEXT DEFAULT 'x;y');\n/* ; */\n"
        "INSERT INTO t VALUES ('it''s; ok');\n"
        "CREATE FUNCTION f() AS $$ BEGIN; END; $$ LANGUAGE plpgsql;\n-- 끝; 주석"
    )
    stmts = split_sql(text)
    assert len(stmts) == 3
    assert stmts[0].endswith("DEFAULT 'x;y')") and stmts[2].endswith("LANGUAGE plpgsql")


@pytest.mark.parametrize("url,ok", [
    ("http://localhost:8001/card", True), ("https://agent.example.com", True),
    ("file:///etc/passwd", False), ("http://169.254.169.254/latest", False),
    ("http://[::ffff:169.254.169.254]/", False),
])
async def test_registry_url_check(client: AsyncClient, url, ok):
    body = {"agent_key": "r1", "agent_name": "r1", "agent_card_url": url}
    resp = await client.post("/api/agent-registry/", json=body, headers=_auth())
    assert resp.status_code == (201 if ok else 400), resp.text


def test_default_admin_placeholder():
    from app.core.config import check_default_admin
    with pytest.raises(RuntimeError):
        check_default_admin(Settings(_env_file=None, env="prod", default_admin_password="Admin123!"))
    check_default_admin(Settings(_env_file=None, env="local", default_admin_password="Admin123!"))
    check_default_admin(Settings(_env_file=None, env="prod", default_admin_password="S0mething-else"))


_APP_V = "from fastapi import APIRouter\nrouter = APIRouter()\n@router.get('/v')\ndef v():\n    return {}\n"


async def test_redeploy_and_rollback(client: AsyncClient, tmp_path, monkeypatch):
    """재배포 시 새 코드가 응답하고, 로드 실패한 업로드는 이전 배포를 남긴다."""
    from app import addon_agent_loader
    monkeypatch.setattr(addon_agent_loader, "_app", app)
    monkeypatch.setattr(router_addon_agent, "_FRONT_DEPLOYED", tmp_path / "front")

    async def upload(code: str):
        data = _zip([("RedeployX-app.py", code.encode())])
        return await client.post(
            "/api/addon-agents/upload?force=true",
            files={"file": ("RedeployX.zip", data, "application/zip")}, headers=_auth(),
        )

    url = "/api/addon/redeployx/v"
    try:
        for n in (1, 22):
            resp = await upload(_APP_V.format(n))
            assert resp.status_code == 200, resp.text
            assert (await client.get(url)).json() == n
        assert (await upload("def broken(:")).status_code == 500
        assert (await client.get(url)).json() == 22
        deployed = tmp_path / "deployed"
        assert (deployed / "redeployx/RedeployX-app.py").read_text() == _APP_V.format(22)
        assert [p.name for p in deployed.iterdir()] == ["redeployx"]
    finally:
        addon_agent_loader.unload_router("redeployx", "/api/addon/redeployx")
    assert (await client.get(url)).status_code == 404


# ── MCP 프록시 포트 정리 — 자기 프로세스 SIGTERM 금지 ─────────────────────────

@pytest_asyncio.fixture
async def mcp_proxy(client: AsyncClient, tmp_path, monkeypatch):
    """(등록 함수, 대기 함수, 기록된 시그널) — os.kill 은 기록만 하고 실제로 보내지 않는다."""
    import asyncio
    import socket

    from app.db import _PH, execute_write
    from app.services import mcp_proxy_server

    killed: list[int] = []
    monkeypatch.setattr(os, "kill", lambda pid, sig: killed.append(pid))
    monkeypatch.setattr(router_addon_agent, "_FRONT_DEPLOYED", tmp_path / "front")
    keys = ("mcpa", "mcpb")
    for key in keys:
        await execute_write(
            f"INSERT INTO tbl_addon_agents (agent_key, agent_name, api_prefix) VALUES ({_PH},{_PH},{_PH})",
            (key, key, f"/api/addon/{key}"),
        )
    with socket.socket() as a, socket.socket() as b:
        a.bind(("0.0.0.0", 0))
        b.bind(("0.0.0.0", 0))
        ports = a.getsockname()[1], b.getsockname()[1]

    async def put(key: str, port: int, enabled: bool = True) -> None:
        resp = await client.put(
            f"/api/mcp-configs/{key}", json={"port": port, "is_enabled": enabled}, headers=_auth(),
        )
        assert resp.status_code == 200, resp.text

    async def listening(port: int, expected: bool) -> bool:
        """프록시 기동/종료는 비동기 — 기대 상태가 될 때까지 최대 5초 대기."""
        for _ in range(50):
            with socket.socket() as s:
                if (s.connect_ex(("127.0.0.1", port)) == 0) is expected:
                    return True
            await asyncio.sleep(0.1)
        return False

    yield put, listening, ports, killed
    for key in keys:
        await mcp_proxy_server.stop(key)


async def test_mcp_port_change_keeps_process(client: AsyncClient, mcp_proxy):
    """포트 변경 → 새 포트로 재기동, 비활성화·삭제 → 포트 해제. 백엔드 자신은 종료하지 않는다."""
    put, listening, (p1, p2), killed = mcp_proxy
    await put("mcpa", p1)
    assert await listening(p1, True)
    await put("mcpa", p2)
    assert await listening(p1, False) and await listening(p2, True)
    await put("mcpa", p2, enabled=False)
    assert await listening(p2, False)
    await put("mcpa", p1)
    assert await listening(p1, True)
    assert (await client.delete("/api/mcp-configs/mcpa", headers=_auth())).status_code == 204
    assert await listening(p1, False)
    assert killed == []


@pytest.mark.parametrize("shared", [False, True])
async def test_addon_delete_keeps_process(client: AsyncClient, mcp_proxy, shared):
    """addon 삭제 → 해당 프록시만 종료. 같은 포트를 다른 에이전트가 쓰고 있으면 그대로 둔다."""
    put, listening, (port, _), killed = mcp_proxy
    if shared:
        await put("mcpb", port)
        assert await listening(port, True)
    await put("mcpa", port)
    assert await listening(port, True)
    assert (await client.delete("/api/addon-agents/mcpa", headers=_auth())).status_code == 200
    assert await listening(port, shared)
    assert killed == []
