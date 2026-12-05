# VISION AI

Search a recording for something someone said or showed on screen, then jump to the exact moment it happened. VISION AI is a local video workspace for finding evidence, editing transcripts, and turning selected moments into clips and subtitles.

![Video workspace showing the sound lesson beside its timestamped transcript](docs/images/video-workspace.png)

## Run it locally

You need Python 3.12, Node.js 20 or newer with npm, and FFmpeg with both `ffmpeg` and `ffprobe` on your PATH. The first recording you process can trigger a download of the speech and search models. The bundled demo works without a cloud API key.

Clone the repository and open its directory.

```sh
git clone https://github.com/OmkeshLamb2004/vision-ai.git
cd vision-ai
```

**Windows (PowerShell)**

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
npm.cmd --prefix frontend ci
npm.cmd --prefix frontend run build
.\.venv\Scripts\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8765
```

**macOS or Linux**

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
npm --prefix frontend ci
npm --prefix frontend run build
.venv/bin/python -m uvicorn backend.main:app --host 127.0.0.1 --port 8765
```

The API serves the built frontend at the same address. [Open the local workspace](http://127.0.0.1:8765/).

## Try the 27-second demo

1. On the dashboard, select **Open example** to load *The shape of sound*. The processing center shows when speech and visual indexing finish.
2. Open **Search**, choose **Screen OCR text**, and search for `Harmonics give instruments their voice`. Open the matching timestamp to see the slide at about 20 seconds.
3. In the video workspace, click a transcript sentence to seek to it, or ask **AI Copilot** “What makes a note sound louder?” and follow its citation.
4. Open **Clip studio**, set a start and end time, preview the range, and render an MP4.

![Dashboard with one indexed recording and the bundled sound lesson](docs/images/dashboard.png)

![Search results for the harmonics slide with matching on-screen text and a playable timestamp](docs/images/search.png)

## What you can do

| Task | Where to do it |
| --- | --- |
| Upload and organize recordings | **Library** accepts supported MP4 and WebM recordings up to 30 minutes and 1 GB each. Rename recordings, assign projects, and filter by tag or status. |
| Find evidence | **Search** combines timestamped speech, text read from slides and frames, and visual features such as color and layout. Search one recording or the whole library. |
| Review and edit | The **video workspace** synchronizes playback with the transcript, chapters, and timeline markers. Edit transcript text or chapter boundaries and export the results. |
| Ask questions | **AI Copilot** returns answers with timestamp citations and can propose clip ranges for approval before rendering. |
| Produce clips and captions | **Studio** renders landscape, vertical, or square clips, assembles highlight reels, and can burn subtitles into MP4s. Export subtitles as SRT or WebVTT. |
| Translate subtitles | Under **Studio → Social**, choose a language and use a configured translation provider. Transcripts of up to 100 cues can be downloaded as translated SRT or WebVTT with their original timing. |

## How it works

FFprobe checks uploaded media. FFmpeg extracts audio and frames. Faster-Whisper transcribes speech, RapidOCR reads on-screen text, and OpenCV indexes visual features. Sentence Transformers encodes text for semantic search. The FastAPI backend aligns matches by timestamp and the React/TypeScript frontend opens the corresponding moment.

The local library uses SQLite. Original media, indexes, transcripts, and renders persist under `.vision/`. Set `VISION_DATA_DIR` before starting the server to choose another location. Cloud-assisted features can send transcript evidence to the provider you configure. Provider settings and example environment variables are documented in the [configuration template](.env.example).

## Development and verification

For frontend live reload, leave the API running and run `npm --prefix frontend run dev` in another terminal. Use the URL printed by Vite.

Run these commands with the project's Python environment active.

```sh
python -m pytest tests -q
python -m tests.check_workflow
python -m evaluation.benchmark
```

The workflow check processes real media, tests timestamped retrieval, and checks the duration of a rendered clip. The benchmark measures retrieval and latency on the bundled lesson.

For implementation details, see the [architecture](docs/architecture.md), [API reference](docs/api-reference.md), and [database design](docs/database-design.md).
