"""Isolated short-lived worker subprocess for Whisper transcription and RapidOCR/OpenCV frame analysis.

Running C++/ONNX inference in short-lived subprocesses prevents memory fragmentation and lets the OS
reclaim model heaps immediately after each stage completes.
"""

import base64
import json
import sys
import wave
from pathlib import Path

import numpy as np


def _run_transcribe(wav_path: str, model_name: str, duration_ms: int, output_json: str) -> None:
    from faster_whisper import WhisperModel

    options = dict(device="cpu", compute_type="int8", cpu_threads=2)
    try:
        model = WhisperModel(model_name, local_files_only=True, **options)
    except (OSError, ValueError):
        model = WhisperModel(model_name, **options)

    with wave.open(wav_path, "rb") as wav:
        pcm = np.frombuffer(wav.readframes(wav.getnframes()), dtype="<i2")
    samples = pcm.astype(np.float32) / 32768.0
    speech, info = model.transcribe(samples, vad_filter=True, beam_size=3)
    detected_lang = getattr(info, "language", None) or "en"

    segments = []
    last_end = 0
    speaker_idx = 1
    for part in speech:
        start = max(0, round(part.start * 1000))
        end = min(duration_ms, round(part.end * 1000))
        text = part.text.strip()
        if text and start < end:
            if segments and start - last_end >= 2200:
                speaker_idx = 2 if speaker_idx == 1 else 1
            segments.append({
                "start_ms": start,
                "end_ms": end,
                "text": text,
                "speaker": f"Speaker {speaker_idx}",
            })
            last_end = end

    Path(output_json).write_text(
        json.dumps({"language": detected_lang, "segments": segments}, ensure_ascii=False),
        encoding="utf-8",
    )


def _run_ocr(manifest_json: str, output_json: str) -> None:
    from rapidocr_onnxruntime import RapidOCR
    from .vision import analyze_frame

    items = json.loads(Path(manifest_json).read_text(encoding="utf-8"))
    ocr = RapidOCR(intra_op_num_threads=1, inter_op_num_threads=1, det_limit_side_len=544)

    previous_text = None
    previous_hist = None
    results = []
    for item in items:
        time_ms = int(item["time_ms"])
        path = item["path"]
        lines, _ = ocr(path, use_cls=False)
        text = "\n".join(line[1].strip() for line in lines or [] if line[2] >= 0.65)
        vis = analyze_frame(path, text)
        hist = vis["histogram"]
        visual_sim = float(np.dot(previous_hist, hist)) if previous_hist is not None else 0.0
        scene_change = 1 if (previous_hist is None or visual_sim < 0.88) else 0
        keep = bool(text != previous_text or previous_text is None or visual_sim < 0.86)
        if keep:
            previous_hist = hist
        previous_text = text
        results.append({
            "time_ms": time_ms,
            "path": path,
            "text": text,
            "visual_tags": vis["visual_tags"],
            "visual_summary": vis["visual_summary"],
            "dominant_colors": vis["dominant_colors"],
            "histogram_b64": base64.b64encode(hist.astype("<f4").tobytes()).decode("ascii"),
            "scene_change": scene_change,
            "keep": keep,
        })

    Path(output_json).write_text(json.dumps(results, ensure_ascii=False), encoding="utf-8")


def main() -> None:
    mode = sys.argv[1]
    if mode == "transcribe":
        _run_transcribe(sys.argv[2], sys.argv[3], int(sys.argv[4]), sys.argv[5])
    elif mode == "ocr":
        _run_ocr(sys.argv[2], sys.argv[3])
    else:
        raise ValueError(f"Unknown worker mode: {mode}")


if __name__ == "__main__":
    main()
