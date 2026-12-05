# VISION AI Architecture

## Runtime Modules
1. **API & Serving (`backend/main.py`)**: FastAPI service exposing REST endpoints, range-capable media playback, SSE job event streams, and the built React workspace (`frontend/dist/`).
2. **Media & Multimodal Pipeline (`backend/pipeline.py`, `backend/screen.py`, `backend/vision.py`)**:
   - **Validation & Metadata**: FFprobe verifies container/codecs and records duration, resolution, FPS, and stream codecs.
   - **Speech Branch**: FFmpeg extracts 16 kHz mono WAV; Faster-Whisper generates millisecond-accurate transcript segments; Sentence Transformers (`all-MiniLM-L6-v2`) produces unit-normalized embeddings.
   - **Visual & OCR Branch**: FFmpeg samples frames and detects scene cuts; RapidOCR reads on-screen text; OpenCV extracts color tags, structural layout cues, and compact 64-dim descriptors (`histogram`) for visual similarity and color/scene search.
   - **Temporal Fusion**: Multimodal search combines speech segments with temporally aligned visual/OCR frames within ±4.5s.
3. **Structured Intelligence (`backend/intelligence.py`)**: Generates chapters, executive/detailed summaries, takeaways, entities, action items, keywords, and social copy, with support for manual chapter/transcript editing and optional LLM enrichment.
4. **Agentic Copilot (`backend/agents/`)**: Stateful 4-node graph (`orchestrator -> retrieval -> synthesis -> verification`) over a validated 12-tool registry (`tools.py`), enforcing citation bounds, prompt-injection isolation (`backend/llm.py`), and human-in-the-loop approval before rendering FFmpeg clips or highlight reels.
5. **Content Studio (`backend/studio.py`)**: Renders single clips (`16:9`, `9:16`, `1:1`) with optional burned-in SRT subtitles, assembles multi-clip highlight reels, and exports `SRT`, `VTT`, `TXT`, `JSON`, and `MD` reports.
