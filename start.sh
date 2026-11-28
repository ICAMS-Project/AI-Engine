#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# Tự động kiểm tra và tạo venv / node_modules / .env nếu chạy trên máy mới
bash "$ROOT_DIR/setup.sh" "$@"

echo ""
echo "[*] Đang khởi động / cập nhật toàn bộ AI Workers trên PM2..."
pm2 startOrRestart "$ROOT_DIR/ecosystem.config.js" --update-env
pm2 status

echo ""
echo "======================================================="
echo "[v] Hệ thống đã chạy!"
echo "    - Health Check: http://localhost:8999/health"
echo "    - Swagger UI:   http://localhost:8999/docs"
echo "    - Realtime WS:  ws://localhost:8999/ws/logs"
echo "======================================================="
