<h1 align="center">iCAMS AI Workers</h1>

<h3 align="center">Distributed Audio &amp; Meeting Intelligence Pipeline</h3>

<p align="center">
An independent suite of AI workers that turns raw meeting recordings into speaker-attributed transcripts,<br>
semantic vectors, and traceable meeting minutes with action items and key decisions.<br>
Built on FastAPI &amp; RabbitMQ · CUDA / Apple Silicon MPS / CPU · Orchestrated with PM2
</p>

---

## Why

A long meeting recording contains overlapping speakers, background noise, and scattered decisions across tens of minutes of audio. Packing Voice Activity Detection, Speaker Recognition, Whisper STT, Vector Embedding, and LLM Summarization into a single monolithic service causes any heavy job to block the entire system and prevents scaling individual stages independently.

**iCAMS AI Workers** splits each AI stage into its own standalone worker connected over **RabbitMQ** (event-driven async processing) alongside **FastAPI** (direct REST endpoints for isolated testing). Each worker holds a single model in VRAM/RAM, processes tasks sequentially with `prefetch_count=1`, and maintains AMQP heartbeats on a background thread during long inference runs.

## What it does

Given a raw meeting video or audio file, the AI pipeline produces structured, speaker-grounded intelligence:

- **Speech Segmentation (`WK-payannote`)** — normalizes audio to 16kHz Mono WAV, filters silence, and slices valid speech segments.
- **Speaker Embedding & Identification (`WK-speechBrain`)** — extracts 192-dimensional voiceprints via ECAPA-TDNN and matches segments against enrolled speaker profiles using Cosine Similarity.
- **Batch Speech-to-Text (`WK-stt`)** — caches source audio per batch, slices segments by timestamp, and transcribes Vietnamese speech with OpenAI Whisper.
- **Semantic Vectorization (`WK-tran-embedding`)** — generates L2-normalized 1024-dimensional embeddings via `BAAI/bge-m3` for semantic search and RAG.
- **Meeting Summarization v2 (`WK-llm`)** — extracts `meeting_minutes`, `key_decisions`, and `action_items`, grounding every item with source `transcript_ids` (UUIDs).

**Hardware-aware by default**: automatically selects NVIDIA GPU (`cuda`) on Linux/Windows, Apple Silicon (`mps`) on macOS, or falls back to `cpu`.

## How it works

![iCAMS AI Workers pipeline: RabbitMQ and Object Storage connected to the five AI workers and local inference runtimes](brand/how-it-works.png)

1. **Diarize & Slice (`WK-payannote`)** — Consumes a media URL from `diarization-audio`, converts it to 16kHz Mono WAV, runs `pyannote/segmentation-3.0` (`>= MIN_SEGMENT_DURATION`), uploads sliced segments to object storage, and publishes segment metadata to `diarization-audio-result`.
2. **Enroll & Identify (`WK-speechBrain`)** — Listens on two queues: `embedding-audio` extracts 192-D speaker voiceprints for enrollment, while `Identification` scores meeting segments against `voiceProfiles` and outputs speaker labels to `Identification-result`.
3. **Batch Transcribe (`WK-stt`)** — Consumes segment lists from `stt-audio`, caches downloaded source audio by URL, slices by `startTime`/`endTime`, runs OpenAI Whisper (`large`), and publishes transcripts to `stt-audio-result`.
4. **Embed Transcripts (`WK-tran-embedding`)** — Consumes transcribed utterances from `embedding-audio-tran`, normalizes text, batch-encodes 1024-D vectors with `BAAI/bge-m3`, and returns embeddings to `embedding-audio-tran-result`.
5. **Summarize & Ground (`WK-llm` v2)** — Consumes meeting transcripts (with utterance UUIDs) from `processing-transcription`, prompts Ollama (`qwen2.5:3b`), and emits `snake_case` `meeting_minutes`, `key_decisions`, and `action_items` linked to `transcript_ids` on `processing-transcription-result`.

| Piece | Port | Input Queue | What it does |
|---|:---:|---|---|
| [`WK-payannote`](WK-payannote/README.md) | `8008` | `diarization-audio` | Speech segmentation (`pyannote/segmentation-3.0`), 16kHz WAV slicing, and object storage upload |
| [`WK-speechBrain`](WK-speechBrain/README.md) | `7894` | `embedding-audio`, `Identification` | 192-D voiceprint extraction (`spkrec-ecapa-voxceleb`) and Cosine Similarity speaker matching |
| [`WK-stt`](WK-stt/main.py) | `8088` | `stt-audio` | Vietnamese Speech-to-Text via OpenAI Whisper supporting Batch Mode (with audio caching) and Single Mode |
| [`WK-tran-embedding`](WK-tran-embedding/README.md) | `7895` | `embedding-audio-tran` | 1024-D semantic text embeddings via `BAAI/bge-m3` (`sentence-transformers`) |
| [`WK-llm`](WK-llm/README.md) | `8888` | `processing-transcription` | Meeting minutes, `key_decisions`, and `action_items` extraction grounded with `transcript_ids` via Ollama |
| [`WK-log-gateway`](WK-log-gateway/README.md) | `8999` | — | Lightweight PM2 health monitor and WebSocket log streamer |

Payload schemas and service-specific details are documented in [`WK-payannote/README.md`](WK-payannote/README.md), [`WK-speechBrain/README.md`](WK-speechBrain/README.md), [`WK-tran-embedding/README.md`](WK-tran-embedding/README.md), [`WK-llm/README.md`](WK-llm/README.md), and [`WK-log-gateway/README.md`](WK-log-gateway/README.md).

## Repository layout

```text
WK-payannote/       FastAPI + RabbitMQ worker for speech segmentation (PyAnnote + S3/RustFS)
WK-speechBrain/     FastAPI + RabbitMQ worker for voiceprint & speaker identification (ECAPA-TDNN)
WK-stt/             FastAPI + RabbitMQ worker for batch & single speech-to-text (OpenAI Whisper)
WK-tran-embedding/  FastAPI + RabbitMQ worker for semantic transcript embeddings (BAAI/bge-m3)
WK-llm/             FastAPI + RabbitMQ worker for meeting minutes v2 & decision grounding (Ollama)
WK-log-gateway/     Node.js PM2 health & WebSocket log streaming service
ecosystem.config.js Portable PM2 config resolving paths dynamically via __dirname
brand/              System architecture diagram (how-it-works.html is its source)
setup.sh            Bootstrap script for .env files, Python venvs, pip packages, and npm dependencies
start.sh            One-command launcher: runs setup.sh and starts/restarts all PM2 processes
set-env.sh          Batch utility to update any environment variable across all WK-*/.env files
```

## Run it locally

Requirements: **Python 3.10+**, **Node.js 18+**, **npm**, **ffmpeg**, and **Ollama** (with `qwen2.5:3b` pulled for `WK-llm`). Works on **Linux**, **macOS**, and **Windows (WSL2 / Git Bash)**.

```bash
# 1. Bootstrap environments (on a fresh machine) and start all PM2 workers
./start.sh

# 2. Or force-reinstall Python & Node dependencies after requirements.txt changes
./setup.sh --install

# 3. Bulk-update an environment variable across all workers and restart PM2
./set-env.sh --restart RABBITMQ_HOST <RABBITMQ_HOST>
./set-env.sh --restart HF_TOKEN <YOUR_HF_TOKEN>
```

On first run, `./start.sh` checks system tools (`python3`, `node`, `npm`, `ffmpeg`), installs `pm2` globally if missing, copies each `.env.example` to `.env`, creates isolated virtualenvs, installs all dependencies, and launches all workers via [`ecosystem.config.js`](ecosystem.config.js).

## Queues Reference

| Worker | Input Queue (Consume) | Output Queue (Publish) | Payload Summary |
|---|---|---|---|
| `wk-payannote` | `diarization-audio` | `diarization-audio-result` | Media URL → sliced `segments` metadata & storage URLs |
| `wk-speechbrain` | `embedding-audio` | `embedding-audio-result` | Voice sample URL → 192-D speaker `embedding` |
| `wk-speechbrain` | `Identification` | `Identification-result` | `voiceProfiles` + `segments` → `segments` with `person` & `similarity` |
| `wk-stt` | `stt-audio` | `stt-audio-result` | `segments` batch (or single segment) → `segments` with `text` / `transcript` |
| `wk-tran-embedding` | `embedding-audio-tran` | `embedding-audio-tran-result` | `transcripts` → 1024-D `embedding` vectors |
| `wk-llm` (v2) | `processing-transcription` | `processing-transcription-result` | `transcripts` (with UUIDs) → `meeting_minutes`, `key_decisions`, `action_items` |

## Things worth knowing

- **Dual-input architecture.** Every AI worker launches its RabbitMQ consumer on a daemon thread inside FastAPI's `lifespan` hook, allowing it to consume production queues while exposing local REST endpoints for isolated testing.
- **Non-blocking AMQP heartbeats.** Heavy inference jobs (full-meeting diarization or 70+ Whisper segments) run on a dedicated `threading.Thread` while the main thread calls `ch.connection.sleep(1.0)` to keep the RabbitMQ connection alive.
- **Automatic accelerator selection (`CUDA` → `MPS` → `CPU`).** `get_device()` automatically picks NVIDIA CUDA on Linux/Windows, Apple Silicon MPS on macOS, or CPU fallback; override anytime via `DEVICE` in `.env`.
- **Batch audio caching in `WK-stt`.** When multiple segments reference the same master recording URL, `WK-stt` downloads and caches the file once per batch and cleans up all temporary `temp_*` files in a `finally` block.
- **Traceable decisions in `WK-llm` v2.** Outputs are normalized to `snake_case` and every entry in `key_decisions` and `action_items` carries a `transcript_ids` array pointing back to the exact source utterance UUIDs.
- **Zero machine-specific paths.** `ecosystem.config.js` resolves interpreters dynamically via `path.join(__dirname, ...)` (supporting both `venv/bin/python` and `venv/Scripts/python.exe`), and `WK-log-gateway` discovers global `pm2` via `npm root -g`.

## License

Internal AI service suite for **iCAMS**. Powered by open-source models and libraries (`pyannote.audio`, `speechbrain`, `openai-whisper`, `BAAI/bge-m3`, `Ollama`).
