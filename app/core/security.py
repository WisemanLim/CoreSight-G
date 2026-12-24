"""JWT 인증 + 패스워드 해싱 (bcrypt).

참조: SmartHaccp-MultiAgent app/security.py
변경: SHA256 → bcrypt 직접 사용 (passlib 호환성 이슈 제거)
"""
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import bcrypt as _bcrypt
import jwt
from jwt import InvalidTokenError as JWTError

from app.core.config import settings

# 로그아웃된 토큰 {jti: 만료시각(epoch)} — tbl_revoked_tokens 의 메모리 사본 (기동 시 복원, 만료분은 제거)
_revoked: dict[str, int] = {}


def hash_password(plain: str) -> str:
    return _bcrypt.hashpw(plain.encode(), _bcrypt.gensalt()).decode()


def verify_password(plain: str, hashed: str) -> bool:
    try:
        return _bcrypt.checkpw(plain.encode(), hashed.encode())
    except Exception:
        return False


def create_access_token(data: dict[str, Any]) -> str:
    payload = data.copy()
    payload["exp"] = datetime.now(timezone.utc) + timedelta(
        minutes=settings.jwt_expire_minutes
    )
    payload["jti"] = str(uuid.uuid4())  # 동일 초 내 중복 토큰 방지
    return jwt.encode(payload, settings.jwt_secret_key, algorithm=settings.jwt_algorithm)


def verify_token(token: str) -> dict[str, Any]:
    payload = jwt.decode(token, settings.jwt_secret_key, algorithms=[settings.jwt_algorithm])
    if payload.get("jti") in _revoked:
        raise JWTError("Token revoked")
    return payload


def load_revoked(rows: list[tuple[str, int]]) -> None:
    """DB 에 저장된 로그아웃 토큰 복원 (기동 시)."""
    _revoked.update(rows)


def revoke_token(token: str) -> tuple[str, int] | None:
    """토큰 폐기 → 저장할 (jti, exp). 서명이 틀리거나 만료된 토큰은 저장할 필요가 없어 None."""
    try:
        payload = verify_token(token)
    except JWTError:
        return None
    jti, exp = payload.get("jti"), payload.get("exp")
    if not jti or not exp:
        return None
    now = time.time()
    for old in [k for k, v in _revoked.items() if v < now]:
        del _revoked[old]
    _revoked[jti] = int(exp)
    return jti, int(exp)
