import os
from pathlib import Path

FFMPEG_DIR = Path(__file__).resolve().parents[3] / "packaging" / "ffmpeg" / "bin"
if (FFMPEG_DIR / "ffprobe.exe").is_file():
    os.environ.setdefault("TRIVIM_FFPROBE_PATH", str(FFMPEG_DIR / "ffprobe.exe"))
