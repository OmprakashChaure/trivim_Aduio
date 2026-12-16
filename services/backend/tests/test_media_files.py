"""Media checks against real files produced by the bundled FFmpeg."""
import subprocess

import pytest

from app.media import MediaValidationError, probe_media
from conftest import FFMPEG_DIR

FFMPEG = FFMPEG_DIR / "ffmpeg.exe"
pytestmark = pytest.mark.skipif(not FFMPEG.is_file(), reason="run scripts/fetch-ffmpeg.ps1 first")

TONE = ["-f", "lavfi", "-i", "sine=frequency=440:duration=2"]
PICTURE = ["-f", "lavfi", "-i", "color=c=green:s=64x64:d=2"]


def make(path, *args):
    subprocess.run([str(FFMPEG), "-v", "error", "-y", *args, str(path)], check=True, timeout=60)
    return path


@pytest.mark.parametrize("extension", ["mp3", "wav", "m4a", "flac", "aac", "ogg", "mp4", "mov", "webm"])
def test_every_supported_format_is_accepted(tmp_path, extension):
    inputs = [*TONE, *PICTURE] if extension in {"mp4", "mov", "webm"} else TONE
    codec = ["-c:v", "mpeg4"] if extension in {"mp4", "mov"} else []
    info = probe_media(make(tmp_path / f"नमुना sample.{extension}", *inputs, *codec))
    assert info.duration_ms == pytest.approx(2000, abs=250)
    assert info.channels and info.sample_rate


def test_video_without_audio_is_rejected(tmp_path):
    with pytest.raises(MediaValidationError) as error:
        probe_media(make(tmp_path / "silent.mp4", *PICTURE, "-c:v", "mpeg4"))
    assert error.value.code == "MEDIA_INVALID"


@pytest.mark.parametrize("content", [b"", b"this is not audio" * 100])
def test_file_with_only_the_right_extension_is_rejected(tmp_path, content):
    fake = tmp_path / "fake.mp3"
    fake.write_bytes(content)
    with pytest.raises(MediaValidationError) as error:
        probe_media(fake)
    assert error.value.code == "MEDIA_INVALID"


def test_playlist_renamed_as_audio_cannot_open_other_files(tmp_path):
    segment = make(tmp_path / "segment.ts", *TONE, "-c:a", "aac")
    playlist = tmp_path / "playlist.mp3"
    playlist.write_text(f"#EXTM3U\n#EXT-X-TARGETDURATION:2\n#EXTINF:2,\n{segment.name}\n#EXT-X-ENDLIST\n")
    with pytest.raises(MediaValidationError):
        probe_media(playlist)
