# 1. Dùng python slim
FROM python:3.11-slim

# 2. Cài đặt ffmpeg và dọn dẹp cache
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# 3. Copy requirements và cài đặt
COPY requirements.txt .
RUN pip install --no-cache-dir torch torchaudio --index-url https://download.pytorch.org/whl/cpu \
    && pip install --no-cache-dir -r requirements.txt

# 4. Copy code sau cùng
COPY . .

# 5. Thiết lập môi trường để log hiện ngay lập tức
ENV PYTHONUNBUFFERED=1
ENV PYTHONDONTWRITEBYTECODE=1

# 6. Mở cổng cho API
EXPOSE 8000

# 7. Chạy đồng thời FastAPI và Worker bằng cách dùng một lệnh shell
# Dấu & ở cuối lệnh đầu tiên cho phép tiến trình chạy ngầm để tiến trình sau chạy tiếp
CMD ["sh", "-c", "uvicorn main:app --host 0.0.0.0 --port 8000 & python worker.py"]