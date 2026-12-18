"""Configuration pytest : rend generic-video-downloader importable et fournit des fixtures communes."""
from __future__ import annotations

import shutil
import subprocess
import sys
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import generic_video_downloader.core as gvd  # noqa: E402

HAS_FFMPEG = shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None
requires_ffmpeg = pytest.mark.skipif(not HAS_FFMPEG, reason="ffmpeg/ffprobe absents")


def make_config(tmp_path: Path, **settings_kw) -> gvd.Config:
    settings = gvd.Settings(output_dir=tmp_path, **settings_kw)
    return gvd.Config(settings=settings, output_dir=tmp_path, tmp_dir=tmp_path / ".generic-video-downloader-tmp",
                         embed_cover=True, retries=2, force=False)


def ffmpeg_generate(dst: Path, *lavfi_args: str) -> Path:
    """Génère un média synthétique (sinusoïde, mire…) avec ffmpeg."""
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *lavfi_args, str(dst)]
    subprocess.run(cmd, check=True, timeout=120)
    return dst


def ffprobe(path: Path, entries: str) -> str:
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", entries, "-of", "compact", str(path)],
                       capture_output=True, text=True, check=True)
    return r.stdout


@pytest.fixture
def cancel() -> threading.Event:
    return threading.Event()


@pytest.fixture
def bus() -> gvd.EventBus:
    return gvd.EventBus()


@pytest.fixture(autouse=True)
def _quiet_logging():
    gvd.setup_logging(None, verbose=False)
    yield
