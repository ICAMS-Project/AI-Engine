#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
AUTO_RESTART=false

if [[ "${1:-}" == "--restart" || "${1:-}" == "-r" ]]; then
  AUTO_RESTART=true
  shift
fi

if [[ $# -lt 2 ]]; then
  echo "Cách dùng:"
  echo "  ./set-env.sh <TEN_BIEN> <GIA_TRI>            # Cập nhật biến trong tất cả WK-*/.env"
  echo "  ./set-env.sh --restart <TEN_BIEN> <GIA_TRI>  # Cập nhật biến và restart PM2 ngay"
  echo ""
  echo "Ví dụ:"
  echo "  ./set-env.sh --restart RABBITMQ_HOST <RABBITMQ_HOST>"
  echo "  ./set-env.sh --restart HF_TOKEN <YOUR_HF_TOKEN>"
  exit 1
fi

KEY="$1"
VAL="$2"

for env_file in "$ROOT_DIR"/WK-*/.env; do
  [[ -f "$env_file" ]] || continue
  if grep -qE "^${KEY}=" "$env_file"; then
    python3 - "$env_file" "$KEY" "$VAL" <<'PY'
import sys, re
path, key, val = sys.argv[1], sys.argv[2], sys.argv[3]
with open(path, "r", encoding="utf-8") as f:
    content = f.read()
content = re.sub(rf"(?m)^{re.escape(key)}=.*$", f"{key}={val}", content)
with open(path, "w", encoding="utf-8") as f:
    f.write(content)
PY
    echo "[v] Đã cập nhật ${KEY}=${VAL} trong ${env_file#$ROOT_DIR/}"
  fi
done

if [[ "$AUTO_RESTART" == true ]]; then
  echo "[*] Đang restart toàn bộ PM2 workers với env mới..."
  pm2 restart all --update-env
fi
