# 🏗️ iCAMS AI Workers — System Architecture

Hệ thống gồm **4 AI Worker** chạy độc lập, giao tiếp với **Backend NestJS** thông qua **RabbitMQ** (message queue) và **REST API callback**. Tất cả được quản lý bởi **PM2** trên cùng 1 máy AI Server.

---

## Sơ đồ kiến trúc tổng thể

```mermaid
graph TB
    subgraph CLIENT["🖥️ Client / Frontend"]
        USER["Người dùng"]
    end

    subgraph BACKEND_SERVER["☁️ Backend Server (100.103.219.4:8080)"]
        NESTJS["NestJS Backend API"]
        DB[("PostgreSQL DB")]
        RUSTFS["RustFS / S3<br/>File Storage"]
        NESTJS --- DB
        NESTJS --- RUSTFS
    end

    subgraph MQ["📨 RabbitMQ (100.103.219.4:5672)"]
        Q1["📬 diarization-audio"]
        Q2["📬 embedding-audio"]
        Q3["📬 stt-audio"]
        Q4["📬 processing-transcription"]
    end

    subgraph AI_SERVER["🤖 AI Worker Server (100.125.56.43) — PM2 Managed"]
        subgraph WK1["WK-payannote :8008"]
            WK1_API["FastAPI + PyAnnote"]
            WK1_RMQ["RabbitMQ Consumer"]
        end
        subgraph WK2["WK-speechBrain :8000"]
            WK2_API["FastAPI + SpeechBrain"]
            WK2_RMQ["RabbitMQ Consumer"]
        end
        subgraph WK3["WK-stt :8088"]
            WK3_API["FastAPI + Whisper"]
            WK3_RMQ["RabbitMQ Consumer"]
        end
        subgraph WK4["WK-llm :8888"]
            WK4_API["FastAPI + Ollama"]
            WK4_RMQ["RabbitMQ Consumer"]
        end
        OLLAMA["🧠 Ollama Server<br/>qwen2.5:3b<br/>localhost:11434"]
    end

    USER -->|Upload video/<br/>audio| NESTJS
    NESTJS -->|Publish message| Q1
    NESTJS -->|Publish message| Q2
    NESTJS -->|Publish message| Q3
    NESTJS -->|Publish message| Q4

    Q1 -->|Consume| WK1_RMQ
    Q2 -->|Consume| WK2_RMQ
    Q3 -->|Consume| WK3_RMQ
    Q4 -->|Consume| WK4_RMQ

    WK1_RMQ --- WK1_API
    WK2_RMQ --- WK2_API
    WK3_RMQ --- WK3_API
    WK4_RMQ --- WK4_API

    WK1_API -->|"POST /audio-segments/upload-segments<br/>Callback kết quả diarization"| NESTJS
    WK2_API -->|"PATCH /voice-samples/{id}/embedding<br/>PATCH /audio-segments/{id}<br/>Callback kết quả nhận diện"| NESTJS
    WK3_API -->|"POST /transcripts/stt-callback<br/>Callback kết quả STT"| NESTJS
    WK4_API -->|"POST /meeting-minutes/callback<br/>Callback biên bản họp"| NESTJS
    WK4_API -->|"Inference request"| OLLAMA

    WK1_API -.->|"Tải video/audio"| RUSTFS
    WK2_API -.->|"Tải audio segment"| RUSTFS
    WK3_API -.->|"Tải audio segment"| RUSTFS

    style CLIENT fill:#e8f5e9,stroke:#2e7d32
    style BACKEND_SERVER fill:#e3f2fd,stroke:#1565c0
    style MQ fill:#fff3e0,stroke:#e65100
    style AI_SERVER fill:#fce4ec,stroke:#c62828
    style WK1 fill:#f3e5f5,stroke:#7b1fa2
    style WK2 fill:#e8eaf6,stroke:#283593
    style WK3 fill:#e0f7fa,stroke:#00695c
    style WK4 fill:#fff8e1,stroke:#f57f17
```

---

## Luồng xử lý chính (Processing Pipeline)

```mermaid
sequenceDiagram
    participant User as 👤 Người dùng
    participant BE as ☁️ NestJS Backend
    participant RMQ as 📨 RabbitMQ
    participant WK1 as 🎵 WK-payannote
    participant WK2 as 🔊 WK-speechBrain
    participant WK3 as 📝 WK-stt
    participant WK4 as 🧠 WK-llm
    participant S3 as 📦 RustFS/S3
    participant Ollama as 🤖 Ollama

    User->>BE: Upload video cuộc họp
    BE->>S3: Lưu file video
    BE->>RMQ: Publish → queue "diarization-audio"

    Note over WK1: Bước 1 — Tách câu / Tách người nói
    RMQ->>WK1: Consume message
    WK1->>S3: Tải video từ RustFS
    WK1->>WK1: PyAnnote Diarization<br/>(Convert → WAV 16kHz → Tách câu)
    WK1->>WK1: Cắt từng audio segment
    WK1->>BE: POST /audio-segments/upload-segments<br/>(Upload tất cả segment files)
    WK1->>RMQ: ACK ✅

    Note over BE: Backend lưu segments và trigger tiếp
    BE->>RMQ: Publish → queue "embedding-audio"
    BE->>RMQ: Publish → queue "stt-audio"

    par Bước 2a — Nhận diện người nói
        RMQ->>WK2: Consume message
        WK2->>S3: Tải audio segment
        WK2->>WK2: SpeechBrain ECAPA-TDNN<br/>(Trích xuất voice embedding)
        WK2->>WK2: Cosine Similarity matching
        WK2->>BE: PATCH /audio-segments/{id}<br/>(speakerId, confidence)
        WK2->>RMQ: ACK ✅
    and Bước 2b — Phiên âm văn bản
        RMQ->>WK3: Consume message
        WK3->>S3: Tải audio segment
        WK3->>WK3: OpenAI Whisper large<br/>(Speech-To-Text tiếng Việt)
        WK3->>BE: POST /transcripts/stt-callback<br/>(transcript text)
        WK3->>RMQ: ACK ✅
    end

    Note over BE: Khi đủ tất cả segments đã STT xong
    BE->>RMQ: Publish → queue "processing-transcription"

    Note over WK4: Bước 3 — Tổng hợp biên bản cuộc họp
    RMQ->>WK4: Consume message
    WK4->>Ollama: Gửi prompt + transcript
    Ollama->>WK4: Meeting minutes + Action items
    WK4->>BE: POST /meeting-minutes/callback
    WK4->>RMQ: ACK ✅

    BE->>User: Thông báo hoàn tất 🎉
```

---

## Chi tiết từng Worker

| Worker | Port | AI Model | RabbitMQ Queue | Chức năng | Callback URL |
|--------|------|----------|----------------|-----------|--------------|
| **WK-payannote** | `:8008` | PyAnnote segmentation-3.0 | `diarization-audio` | Tách câu & nhận diện người nói (Diarization) | `POST /audio-segments/upload-segments` |
| **WK-speechBrain** | `:8000` | SpeechBrain ECAPA-TDNN | `embedding-audio` | Trích xuất voice embedding & nhận diện speaker | `PATCH /voice-samples/{id}/embedding` · `PATCH /audio-segments/{id}` |
| **WK-stt** | `:8088` | OpenAI Whisper (large) | `stt-audio` | Phiên âm tiếng nói → văn bản (STT) | `POST /transcripts/stt-callback` |
| **WK-llm** | `:8888` | Ollama qwen2.5:3b | `processing-transcription` | Tổng hợp biên bản họp & trích xuất action items | `POST /meeting-minutes/callback` |

---

## Thông tin hạ tầng

| Thành phần | Địa chỉ | Ghi chú |
|------------|---------|---------|
| **Backend NestJS** | `100.103.219.4:8080` | API chính, quản lý dữ liệu |
| **RabbitMQ** | `100.103.219.4:5672` | Message broker (user: admin) |
| **AI Worker Server** | `100.125.56.43` | Chạy 4 worker bằng PM2 |
| **Ollama LLM** | `localhost:11434` | Local LLM inference server |
| **RustFS / S3** | Qua Backend | File storage cho video/audio |

---

## Giao tiếp giữa các thành phần

```mermaid
graph LR
    subgraph Input["📥 Dual Input Mode"]
        HTTP["HTTP REST API<br/>(Direct call)"]
        AMQP["AMQP RabbitMQ<br/>(Queue consume)"]
    end

    subgraph Worker["🤖 Mỗi Worker"]
        FASTAPI["FastAPI Server<br/>(main.py)"]
        RMQ_CONSUMER["RabbitMQ Consumer<br/>(worker.py)"]
        AI_ENGINE["AI/ML Engine<br/>(utils.py)"]
    end

    subgraph Output["📤 Output"]
        CALLBACK["REST Callback<br/>→ Backend NestJS"]
        ACK["RabbitMQ ACK/NACK"]
    end

    HTTP --> FASTAPI
    AMQP --> RMQ_CONSUMER
    FASTAPI --> AI_ENGINE
    RMQ_CONSUMER --> AI_ENGINE
    AI_ENGINE --> CALLBACK
    RMQ_CONSUMER --> ACK

    style Input fill:#e8f5e9,stroke:#2e7d32
    style Worker fill:#e3f2fd,stroke:#1565c0
    style Output fill:#fff3e0,stroke:#e65100
```

> **📌 Note:** Mỗi worker đều có **2 chế độ nhận việc**: nhận trực tiếp qua REST API (để test/debug) và nhận tự động qua RabbitMQ queue (production). Cả 2 chế độ chạy song song trong cùng 1 process FastAPI nhờ `lifespan` event.

> **⚠️ Important:** Tất cả worker đều dùng `prefetch_count=1` — mỗi lúc chỉ xử lý **1 task** để tránh quá tải GPU/CPU. Nếu cần scale, chạy thêm instance worker trên máy khác.

---

## Khởi chạy

```bash
# Khởi động tất cả workers bằng PM2
pm2 start ecosystem.config.js

# Kiểm tra trạng thái
pm2 status

# Xem log realtime
pm2 logs
```
