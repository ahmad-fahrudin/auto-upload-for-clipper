"""GPU-only faster-whisper transcriber (strictly CUDA, zero CPU fallback)."""

from __future__ import annotations

import json
import subprocess
import tempfile
from pathlib import Path

from uploader.metadata import transcript_path_for

_CUDA_WORKER_CODE = r"""
import ctypes, glob, json, sys
from pathlib import Path

wav_path = sys.argv[1]
model_name = sys.argv[2]
lang = sys.argv[3] or None

for pat in (
    str(Path(sys.prefix) / "lib/python*/site-packages/nvidia/*/lib/*.so*"),
    str(Path(sys.prefix) / "lib64/python*/site-packages/nvidia/*/lib/*.so*"),
):
    for p in sorted(glob.glob(pat)):
        try:
            ctypes.CDLL(p, mode=ctypes.RTLD_GLOBAL)
        except OSError:
            pass

from faster_whisper import WhisperModel
import ctranslate2

cuda_count = ctranslate2.get_cuda_device_count()
if cuda_count < 1:
    sys.stderr.write("ERROR: CUDA GPU tidak terdeteksi oleh ctranslate2 (device=cuda wajib).\n")
    sys.exit(2)

model = WhisperModel(model_name, device="cuda", compute_type="int8")
segments_gen, info = model.transcribe(
    wav_path,
    language=lang,
    vad_filter=True,
    beam_size=1,
)
segments = []
for s in segments_gen:
    text = (s.text or "").strip()
    if text:
        segments.append({"t0": round(float(s.start), 2), "t1": round(float(s.end), 2), "text": text})

out = {
    "device": "cuda",
    "model": model_name,
    "language": getattr(info, "language", lang),
    "duration": round(float(getattr(info, "duration", 0.0)), 2),
    "text": " ".join(seg["text"] for seg in segments),
    "segments": segments,
}
print(json.dumps(out, ensure_ascii=False))
"""


def transcribe_video_cuda(
    video_path: Path,
    *,
    whisper_python: str = "~/.editorial-raea/venv/bin/python",
    model_name: str = "small",
    language: str = "id",
    max_seconds: int = 180,
    overwrite: bool = False,
) -> Path:
    """Transcribe video audio on NVIDIA GPU using faster-whisper CUDA only."""
    out_path = transcript_path_for(video_path)
    if out_path.exists() and not overwrite:
        return out_path

    py_bin = Path(whisper_python).expanduser()
    if not py_bin.exists():
        raise FileNotFoundError(
            f"Python environment GPU faster-whisper tidak ditemukan di {py_bin}. "
            "Pastikan ~/.editorial-raea/venv tersedia."
        )

    with tempfile.TemporaryDirectory(prefix="clipper_tx_") as tmp_dir:
        wav_path = Path(tmp_dir) / "audio.wav"
        ffmpeg_cmd = [
            "ffmpeg",
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(video_path),
            "-t",
            str(max_seconds),
            "-vn",
            "-ac",
            "1",
            "-ar",
            "16000",
            str(wav_path),
        ]
        ff = subprocess.run(ffmpeg_cmd, capture_output=True, text=True)
        if ff.returncode != 0:
            raise RuntimeError(f"FFmpeg gagal ekstrak audio dari {video_path.name}: {ff.stderr.strip()}")

        proc = subprocess.run(
            [str(py_bin), "-c", _CUDA_WORKER_CODE, str(wav_path), model_name, language],
            capture_output=True,
            text=True,
        )
        if proc.returncode != 0:
            raise RuntimeError(
                "Transkripsi faster-whisper CUDA gagal (tidak ada fallback CPU sesuai kebijakan GPU).\n"
                f"{proc.stderr.strip() or proc.stdout.strip()}"
            )

        payload = json.loads(proc.stdout.strip().splitlines()[-1])
        payload["video_file"] = video_path.name
        out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return out_path
