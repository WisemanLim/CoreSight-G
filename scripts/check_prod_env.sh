#!/usr/bin/env bash
# staging/prod 기동 전 점검 — 저장소에 공개된 DB 비밀번호 예시 값이면 중단 (JWT 키는 앱이 기동 시 검사)
# Usage: check_prod_env.sh ENV_FILE
set -euo pipefail
ENV_FILE="$1"
[ -f "$ENV_FILE" ] || { echo "❌ $ENV_FILE 없음 — .env.example 을 복사해 값을 채우세요"; exit 1; }
# 우선순위는 docker compose 와 동일: 셸 환경변수 > env 파일
pw="${POSTGRES_PASSWORD-$(grep '^POSTGRES_PASSWORD=' "$ENV_FILE" | tail -1 | cut -d= -f2- | sed 's/[[:space:]]#.*$//' | tr -d "\"'" | xargs || true)}"
case "$pw" in
    ""|app|CHANGE_ME*)
        echo "❌ POSTGRES_PASSWORD 가 비어 있거나 공개된 예시 값입니다 ($ENV_FILE)"
        echo "   생성 예: openssl rand -hex 24"
        echo "   이미 만들어진 DB 볼륨은 먼저 ALTER USER <사용자> PASSWORD '<새 값>' 으로 바꾼 뒤 설정하세요"
        exit 1 ;;
esac
