# 1. Base image Python slim
FROM python:3.11-slim

# 2. Cài đặt FFmpeg và thư viện âm thanh libsndfile
RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg \
    libsndfile1 \
    git \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# 3. Cài đặt Torch CPU trước để tối ưu dung lượng image
COPY requirements.txt .
RUN pip install --no-cache-dir torch torchaudio --index-url https://download.pytorch.org/whl/cpu \
    && pip install --no-cache-dir -r requirements.txt

# 4. Copy toàn bộ mã nguồn
COPY . .

# 5. Môi trường để log in ngay lập tức
ENV PYTHONUNBUFFERED=1
ENV PYTHONDONTWRITEBYTECODE=1

# 6. Mở cổng
EXPOSE 8008

# 7. Khởi chạy bằng python main.py (tự động nhận biến HOST, PORT từ .env)
CMD ["python", "main.py"]

