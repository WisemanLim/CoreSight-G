"""로그인 실패 제한 — (클라이언트 IP, 계정) 단위 인메모리 슬라이딩 창 (단일 프로세스)."""
import time

from app.core.config import settings

_MAX_KEYS = 10_000
_failures: dict[tuple[str, str], list[float]] = {}


def _recent(key: tuple[str, str]) -> list[float]:
    cutoff = time.monotonic() - settings.login_failure_window_sec
    return [t for t in _failures.get(key, []) if t > cutoff]


def is_blocked(key: tuple[str, str]) -> bool:
    return 0 < settings.login_max_failures <= len(_recent(key))


def record_failure(key: tuple[str, str]) -> None:
    if len(_failures) >= _MAX_KEYS:  # 무한 증가 방지 — 창이 지난 항목부터, 그래도 많으면 가장 오래된 항목 제거
        for k in [k for k in _failures if not _recent(k)]:
            del _failures[k]
        if len(_failures) >= _MAX_KEYS:
            del _failures[next(iter(_failures))]
    _failures[key] = [*_recent(key), time.monotonic()]


def clear(key: tuple[str, str]) -> None:
    _failures.pop(key, None)
