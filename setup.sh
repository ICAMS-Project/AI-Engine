#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
FORCE_INSTALL=false

if [[ "${1:-}" == "--install" || "${1:-}" == "-i" ]]; then
  FORCE_INSTALL=true
fi

echo "======================================================="
echo "[*] AI Worker Portable Setup — Root: $ROOT_DIR"
echo "======================================================="

# 1. Kiểm tra công cụ hệ thống
for cmd in python3 node npm; do
  if ! command -v "$cmd" >/dev/null 2>&1; then
    echo "[x] Thiếu '$cmd'. Vui lòng cài đặt '$cmd' trước khi chạy."
    exit 1
  fi
done

if ! command -v ffmpeg >/dev/null 2>&1; then
  echo "[!] Cảnh báo: Chưa tìm thấy 'ffmpeg' trong PATH (cần cho pyannote, speechBrain, stt)."
  echo "    - macOS: brew install ffmpeg"
  echo "    - Ubuntu/Debian: sudo apt-get install -y ffmpeg"
fi

if ! command -v pm2 >/dev/null 2>&1; then
  echo "[*] Chưa có PM2. Đang cài đặt pm2 global qua npm..."
  npm install -g pm2
fi

# 2. Thiết lập 5 Python Workers
PYTHON_WORKERS=("WK-payannote" "WK-speechBrain" "WK-stt" "WK-llm" "WK-tran-embedding")

for worker in "${PYTHON_WORKERS[@]}"; do
  W_DIR="$ROOT_DIR/$worker"
  echo ""
  echo "--- [$worker] ---"

  # Tạo file .env từ .env.example nếu chưa có
  if [[ ! -f "$W_DIR/.env" && -f "$W_DIR/.env.example" ]]; then
    cp "$W_DIR/.env.example" "$W_DIR/.env"
    echo "[+] Đã tạo $worker/.env từ .env.example"
  fi

  if [[ -x "$W_DIR/venv/Scripts/python.exe" ]]; then
    VENV_PY="$W_DIR/venv/Scripts/python.exe"
  else
    VENV_PY="$W_DIR/venv/bin/python"
  fi
  NEED_PIP=false

  # Kiểm tra venv có tồn tại và chạy được trên máy hiện tại không
  if [[ ! -x "$VENV_PY" ]] || ! "$VENV_PY" -c "import sys" >/dev/null 2>&1; then
    echo "[*] Đang tạo mới Python virtualenv cho $worker..."
    rm -rf "$W_DIR/venv"
    python3 -m venv "$W_DIR/venv" || python -m venv "$W_DIR/venv"
    if [[ -x "$W_DIR/venv/Scripts/python.exe" ]]; then
      VENV_PY="$W_DIR/venv/Scripts/python.exe"
    else
      VENV_PY="$W_DIR/venv/bin/python"
    fi
    NEED_PIP=true
  elif ! "$VENV_PY" -c "import fastapi, pika" >/dev/null 2>&1; then
    NEED_PIP=true
  fi

  if [[ "$NEED_PIP" == true || "$FORCE_INSTALL" == true ]]; then
    echo "[*] Đang cài đặt dependencies từ $worker/requirements.txt..."
    "$VENV_PY" -m pip install --upgrade pip
    "$VENV_PY" -m pip install -r "$W_DIR/requirements.txt"
  else
    echo "[v] Virtualenv hợp lệ (dùng './setup.sh --install' nếu muốn cài lại pip)."
  fi
done

# 3. Thiết lập WK-log-gateway (Node.js)
GW_DIR="$ROOT_DIR/WK-log-gateway"
echo ""
echo "--- [WK-log-gateway] ---"
if [[ ! -f "$GW_DIR/.env" && -f "$GW_DIR/.env.example" ]]; then
  cp "$GW_DIR/.env.example" "$GW_DIR/.env"
  echo "[+] Đã tạo WK-log-gateway/.env từ .env.example"
fi

if [[ ! -d "$GW_DIR/node_modules/ws" || "$FORCE_INSTALL" == true ]]; then
  echo "[*] Đang cài đặt npm packages cho WK-log-gateway..."
  npm --prefix "$GW_DIR" install
else
  echo "[v] node_modules đã sẵn sàng."
fi

echo ""
echo "======================================================="
echo "[v] Hoàn tất thiết lập! Chạy './start.sh' để khởi động PM2."
echo "======================================================="
