"""Tests du pipeline et de la conversion, sans réseau (yt-dlp est remplacé par un faux)."""
from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any, Optional

import pytest

import generic_video_downloader.core as gvd
from conftest import ffmpeg_generate, ffprobe, make_config, requires_ffmpeg
from generic_video_downloader.core import (Archive, CancelledByUser, JobContext, JobManager, NonRetryableError, State, Step,
                    Track, TrackPipeline, TrackStore, VideoDownloaderError)


# ── Pipeline générique (étapes factices) ─────────────────────────────────────
class FlakyStep(Step):
    """Échoue `failures` fois puis réussit."""
    name = "flaky"
    retryable = True

    def __init__(self, failures: int, exc: Exception = VideoDownloaderError("boom")):
        self.failures, self.exc, self.calls, self.prepared = failures, exc, 0, 0

    def run(self, ctx: JobContext) -> None:
        self.calls += 1
        if self.calls <= self.failures:
            raise self.exc

    def before_retry(self, ctx: JobContext) -> None:
        self.prepared += 1


@pytest.fixture
def no_sleep(monkeypatch: pytest.MonkeyPatch) -> None:
    """Le backoff attend via cancel.wait() : on le rend instantané."""
    monkeypatch.setattr(threading.Event, "wait", lambda self, timeout=None: self.is_set())


def _run(steps: list, tmp_path: Path, cancel: threading.Event, bus) -> Track:
    store = TrackStore([Track(1, "vid", "url")], bus)
    TrackPipeline(steps, store, make_config(tmp_path), cancel).run(JobContext(1, "vid", "url", tmp_path))
    return store.snapshot()[0]


def test_retry_then_success(tmp_path, cancel, bus, no_sleep) -> None:
    step = FlakyStep(failures=2)
    t = _run([step], tmp_path, cancel, bus)
    assert step.calls == 3 and step.prepared == 2       # before_retry avant chaque reprise
    assert t.state is State.PENDING                     # aucune étape finale n'a changé l'état
    assert t.attempt == 3


def test_retry_exhausted_marks_failed(tmp_path, cancel, bus, no_sleep) -> None:
    step = FlakyStep(failures=99)
    t = _run([step], tmp_path, cancel, bus)
    assert step.calls == 3                               # 1 essai + retries=2
    assert t.state is State.FAILED and t.message == "boom"


def test_non_retryable_fails_immediately(tmp_path, cancel, bus, no_sleep) -> None:
    step = FlakyStep(failures=99, exc=NonRetryableError("Private video"))
    t = _run([step], tmp_path, cancel, bus)
    assert step.calls == 1 and t.state is State.FAILED


def test_cancel_marks_cancelled(tmp_path, cancel, bus) -> None:
    t = _run([FlakyStep(failures=99, exc=CancelledByUser())], tmp_path, cancel, bus)
    assert t.state is State.CANCELLED


def test_unexpected_exception_never_escapes(tmp_path, cancel, bus) -> None:
    t = _run([FlakyStep(failures=99, exc=ZeroDivisionError("bug"))], tmp_path, cancel, bus)
    assert t.state is State.FAILED and "bug" in t.message


# ── Sélecteurs yt-dlp ────────────────────────────────────────────────────────
@pytest.mark.parametrize("settings,video_sel,audio_sel", [
    (dict(mode="audio", audio_format="mp3"), None, "ba/b"),
    (dict(mode="audio", audio_format="m4a"), None, "ba[ext=m4a]/ba/b"),
    (dict(mode="audio", audio_format="opus"), None, "ba[acodec=opus]/ba/b"),
    (dict(mode="video", video_format="mp4", video_quality="720"),
     "bv*[vcodec^=avc1][height<=720]/bv*[height<=720]/b[height<=720]/bv*/b", "ba[ext=m4a]/ba/b"),
    (dict(mode="video", video_format="mkv", video_quality="best"), "bv*/bv*/b/bv*/b", "ba/b"),
])
def test_selectors(tmp_path, cancel, bus, settings, video_sel, audio_sel) -> None:
    cfg = make_config(tmp_path, **settings)
    step = gvd.DownloadStep(TrackStore([], bus), cfg, cancel, Archive(tmp_path), None, None)
    v, a = step._selectors()
    assert a == audio_sel
    if video_sel:
        assert v == video_sel


# ── PlanStep ─────────────────────────────────────────────────────────────────
def test_plan_skips_when_everything_exists(tmp_path, cancel, bus) -> None:
    archive = Archive(tmp_path)
    for ext in ("mp4", "mp3"):
        (tmp_path / f"t.{ext}").write_bytes(b"x")
        archive.record("vid", tmp_path / f"t.{ext}")
    cfg = make_config(tmp_path, mode="both")
    store = TrackStore([Track(1, "vid", "url")], bus)
    step = gvd.PlanStep(store, cfg, cancel, archive, None, None)
    with pytest.raises(gvd.SkipTrack):
        step.run(JobContext(1, "vid", "url", tmp_path))


def test_plan_only_missing_outputs(tmp_path, cancel, bus) -> None:
    archive = Archive(tmp_path)
    (tmp_path / "t.mp3").write_bytes(b"x")
    archive.record("vid", tmp_path / "t.mp3")
    cfg = make_config(tmp_path, mode="both")
    ctx = JobContext(1, "vid", "url", tmp_path)
    gvd.PlanStep(TrackStore([Track(1, "vid", "url")], bus), cfg, cancel, archive, None, None).run(ctx)
    assert ctx.targets == ["video"] and ctx.existing == [tmp_path / "t.mp3"]


# ── Conversion réelle avec ffmpeg ────────────────────────────────────────────
@pytest.fixture(scope="module")
def media(tmp_path_factory) -> dict[str, Path]:
    if not gvd.shutil.which("ffmpeg"):
        pytest.skip("ffmpeg absent")
    d = tmp_path_factory.mktemp("media")
    return {
        "audio": ffmpeg_generate(d / "src.audio.webm", "-f", "lavfi", "-i", "sine=f=440:d=3",
                                 "-c:a", "libopus"),
        "video": ffmpeg_generate(d / "src.video.mp4", "-f", "lavfi", "-i", "testsrc=d=3:s=320x240:r=25",
                                 "-c:v", "libx264", "-pix_fmt", "yuv420p"),
        "cover": ffmpeg_generate(d / "src.audio.jpg", "-f", "lavfi", "-i", "color=c=red:s=64x64",
                                 "-frames:v", "1"),
    }


@requires_ffmpeg
@pytest.mark.parametrize("fmt", list(gvd.AUDIO_FORMATS))
def test_transcode_audio_every_format(tmp_path, cancel, media, fmt) -> None:
    t = gvd.Transcoder(cancel)
    af = gvd.AUDIO_FORMATS[fmt]
    dst = tmp_path / f"out.{af.ext}"
    progress: list[float] = []
    cover = media["cover"] if af.cover else None
    t.run(t.audio_cmd(media["audio"], af, "128", {"title": "Titre é", "artist": "Moi"}, cover),
          dst, 3.0, progress.append)
    assert dst.exists() and not dst.with_name(dst.name + ".part").exists()
    assert progress[0] == 0.0 and progress[-1] == 1.0
    assert progress == sorted(progress)
    probe = ffprobe(dst, "stream=codec_type")
    assert "codec_type=audio" in probe
    if af.cover:
        assert "codec_type=video" in probe          # pochette intégrée
    if fmt not in ("wav",):
        assert "Titre é" in ffprobe(dst, "format_tags=title:stream_tags=title")


@requires_ffmpeg
@pytest.mark.parametrize("fmt", list(gvd.VIDEO_FORMATS))
def test_transcode_video_every_format(tmp_path, cancel, media, fmt) -> None:
    t = gvd.Transcoder(cancel)
    vf = gvd.VIDEO_FORMATS[fmt]
    dst = tmp_path / f"out.{vf.ext}"
    t.run(t.video_cmd(media["video"], media["audio"], vf, {"title": "T"}), dst, 3.0, lambda f: None)
    probe = ffprobe(dst, "stream=codec_type")
    assert "codec_type=video" in probe and "codec_type=audio" in probe


@requires_ffmpeg
def test_transcode_failure_leaves_no_partial(tmp_path, cancel) -> None:
    bogus = tmp_path / "bogus.webm"
    bogus.write_bytes(b"not a media file")
    t = gvd.Transcoder(cancel)
    dst = tmp_path / "out.mp3"
    with pytest.raises(gvd.ConversionError):
        t.run(t.audio_cmd(bogus, gvd.AUDIO_FORMATS["mp3"], "128", {}, None), dst, None, lambda f: None)
    assert list(tmp_path.iterdir()) == [bogus]


# ── Bout en bout hors ligne : JobManager + faux downloader ──────────────────
class FakeDownloader:
    """Remplace yt-dlp : 'télécharge' en copiant des médias générés localement."""

    def __init__(self, media: dict[str, Path], fail_ids: set[str] = frozenset(), delay: float = 0.0):
        self.media, self.fail_ids, self.delay = media, fail_ids, delay
        self.fetches: list[tuple[str, str]] = []

    def __call__(self, cancel: threading.Event) -> "FakeDownloader":  # factory
        self.cancel = cancel
        return self

    def resolve(self, url: str) -> dict:
        vid = url.rsplit("=", 1)[-1]
        if vid in self.fail_ids:
            raise NonRetryableError("Video unavailable")
        return {"id": vid, "title": f"Artiste - Morceau {vid}", "duration": 3, "webpage_url": url}

    def fetch(self, info: dict, selector: str, workdir: Path, tag: str, on_progress,
              thumbnail: bool = False) -> tuple[Path, Optional[Path]]:
        workdir.mkdir(parents=True, exist_ok=True)
        self.fetches.append((info["id"], tag))
        for f in (0.25, 0.5, 1.0):
            if self.cancel.is_set():
                raise CancelledByUser()
            time.sleep(self.delay)
            on_progress(f, 1000.0, 1, 100)
        src = self.media[tag]
        dst = workdir / f"{info['id']}.{tag}{src.suffix}"
        dst.write_bytes(src.read_bytes())
        thumb = None
        if thumbnail:
            thumb = workdir / f"{info['id']}.{tag}.jpg"
            thumb.write_bytes(self.media["cover"].read_bytes())
        return dst, thumb


def _manager(tmp_path: Path, bus, fake: FakeDownloader, ids: list[str], **settings) -> JobManager:
    cfg = make_config(tmp_path, **settings)
    store = TrackStore([Track(i, v, gvd.UrlParser.canonical(v)) for i, v in enumerate(ids, 1)], bus)
    return JobManager(store, cfg, Archive(tmp_path), downloader_factory=fake)


def _wait(manager: JobManager, timeout: float = 60) -> None:
    deadline = time.monotonic() + timeout
    while not manager.finished:
        assert time.monotonic() < deadline, "le pipeline n'a pas terminé à temps"
        time.sleep(0.05)
    manager.shutdown()


@requires_ffmpeg
def test_end_to_end_both_modes(tmp_path, bus, media) -> None:
    fake = FakeDownloader(media, fail_ids={"BADBADBADBA"})
    ids = ["AAAAAAAAAAA", "BBBBBBBBBBB", "BADBADBADBA"]
    m = _manager(tmp_path, bus, fake, ids, mode="both", audio_format="mp3", video_format="mp4")
    m.start()
    _wait(m)
    tracks = m.store.snapshot()
    assert [t.state for t in tracks] == [State.DONE, State.DONE, State.FAILED]
    for t in tracks[:2]:
        assert {p.suffix for p in t.outputs} == {".mp4", ".mp3"}
        assert all(p.exists() for p in t.outputs)
        assert t.outputs[0].name == f"Artiste - Morceau {t.video_id}.mp4"
    assert not (tmp_path / ".generic-video-downloader-tmp").exists()           # nettoyage
    # un seul téléchargement audio par vidéo, même en mode « les deux »
    assert sorted(fake.fetches).count(("AAAAAAAAAAA", "audio")) == 1

    # Relance : tout est sauté, rien n'est retéléchargé
    fake.fetches.clear()
    m2 = _manager(tmp_path, gvd.EventBus(), fake, ids[:2], mode="both")
    m2.start()
    _wait(m2)
    assert [t.state for t in m2.store.snapshot()] == [State.SKIPPED, State.SKIPPED]
    assert fake.fetches == []


@requires_ffmpeg
def test_end_to_end_cancellation(tmp_path, bus, media) -> None:
    fake = FakeDownloader(media, delay=0.3)
    m = _manager(tmp_path, bus, fake, [f"{c * 11}" for c in "CDEFG"], mode="audio", jobs=2)
    m.start()
    time.sleep(0.4)
    m.cancel()
    _wait(m)
    states = {t.state for t in m.store.snapshot()}
    assert states <= {State.CANCELLED, State.DONE}
    assert State.CANCELLED in states
    assert not list(tmp_path.glob("*.part"))


# ── Réseau (optionnel) ───────────────────────────────────────────────────────
@pytest.mark.network
def test_real_youtube_resolve(cancel) -> None:
    pytest.importorskip("yt_dlp")
    info: dict[str, Any] = gvd.Downloader(cancel).resolve("https://www.youtube.com/watch?v=jNQXAC9IVRw")
    assert info["id"] == "jNQXAC9IVRw" and info.get("title")
