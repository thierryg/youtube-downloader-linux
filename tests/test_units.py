"""Tests unitaires (sans réseau ni ffmpeg)."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

import generic_video_downloader.core as gvd
from generic_video_downloader.core import (AUDIO_FORMATS, Archive, EventBus, EventKind, Settings, State, Track,
                    TrackStore, UrlParser)


# ── UrlParser ────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("url,expected", [
    ("https://www.youtube.com/watch?v=ZbZSe6N_BXs", "ZbZSe6N_BXs"),
    ("https://youtu.be/cwLMTlOxCes?is=t87QMN3CPYm8G3VB", "cwLMTlOxCes"),
    ("https://youtube.com/shorts/FUTN0c8M4Lg?is=PoUaygURhK_DRFNM", "FUTN0c8M4Lg"),
    ("https://www.youtube.com/watch?v=fmMNlmn1DPc&list=PLAE6183BE2D4B6DC8&index=1", "fmMNlmn1DPc"),
    ("https://www.youtube.com/watch?feature=share&v=_qeb7--JpVA", "_qeb7--JpVA"),
    ("https://m.youtube.com/watch?v=0jq1H8Jb2w4", "0jq1H8Jb2w4"),
    ("https://www.youtube.com/embed/9eqGTW9o8hQ", "9eqGTW9o8hQ"),
    ("https://www.youtube-nocookie.com/embed/9eqGTW9o8hQ", "9eqGTW9o8hQ"),
    ("https://www.youtube.com/live/GOsfvjwwe2E", "GOsfvjwwe2E"),
])
def test_url_forms(url: str, expected: str) -> None:
    assert UrlParser.extract_ids(url) == [expected]


def test_url_dedup_keeps_order() -> None:
    text = ("https://youtu.be/AAAAAAAAAAA https://www.youtube.com/watch?v=BBBBBBBBBBB "
            "https://youtube.com/shorts/AAAAAAAAAAA")
    assert UrlParser.extract_ids(text) == ["AAAAAAAAAAA", "BBBBBBBBBBB"]


def test_url_from_chat_text_ignores_noise() -> None:
    chat = """[10:25, 08/12/2026] Sophie: https://youtu.be/s08dzwsWQOQ?is=2Y8Z
    Danse de la Vie | Musique Celtique 🍀 youtu.be
    Voir aussi https://example.com/page et https://www.youtube.com/channel/UCxyz
    [10:36] https://youtu.be/yDSK91mUNLU?is=vkFj"""
    assert UrlParser.extract_ids(chat) == ["s08dzwsWQOQ", "yDSK91mUNLU"]


def test_url_canonical() -> None:
    assert UrlParser.canonical("ZbZSe6N_BXs") == "https://www.youtube.com/watch?v=ZbZSe6N_BXs"


def test_links_file_parses() -> None:
    links = Path(__file__).resolve().parent.parent / "links.txt"
    if not links.exists():
        pytest.skip("links.txt absent")
    ids = UrlParser.extract_ids(links.read_text(encoding="utf-8"))
    assert len(ids) == len(set(ids)) > 0


# ── Utilitaires ──────────────────────────────────────────────────────────────
def test_sanitize_filename_removes_forbidden() -> None:
    assert gvd.sanitize_filename('a/b\\c:d*e?f"g<h>i|j') == "a b c d e f g h i j"


def test_sanitize_filename_limits_bytes_without_breaking_utf8() -> None:
    name = gvd.sanitize_filename("é" * 200, max_bytes=21)
    assert len(name.encode("utf-8")) <= 21
    assert name == "é" * 10


@pytest.mark.parametrize("raw", ["", "   ", "...", "///"])
def test_sanitize_filename_never_empty(raw: str) -> None:
    assert gvd.sanitize_filename(raw) == "media"


def test_build_tags_splits_artist_and_cleans_noise() -> None:
    tags = gvd.build_tags({"title": "Pharrell Williams - Happy (Official Video)",
                              "upload_date": "20131121", "webpage_url": "https://y/x"})
    assert tags["artist"] == "Pharrell Williams"
    assert tags["title"] == "Happy"
    assert tags["date"] == "2013"
    assert tags["comment"] == "https://y/x"


def test_build_tags_pipe_is_not_an_artist_separator() -> None:
    tags = gvd.build_tags({"title": "Tom Rosenthal | Go Solo (Lyric Video)", "uploader": "Tom Rosenthal"})
    assert tags["artist"] == "Tom Rosenthal"
    assert tags["title"] == "Tom Rosenthal | Go Solo"


def test_build_tags_prefers_explicit_metadata_and_strips_topic() -> None:
    assert gvd.build_tags({"title": "X - Y", "track": "Song", "artist": "Band"})["artist"] == "Band"
    assert gvd.build_tags({"title": "Song", "uploader": "Band - Topic"})["artist"] == "Band"


def test_text_bar() -> None:
    assert gvd.text_bar(0, 10) == "░" * 10
    assert gvd.text_bar(1, 10) == "█" * 10
    assert len(gvd.text_bar(0.33, 10)) == 10
    assert gvd.text_bar(0.5, 10, unicode_ok=False) == "#####-----"
    assert gvd.text_bar(7, 4) == "████"  # bornée


def test_human_formats() -> None:
    assert gvd.human_size(None) == "-"
    assert gvd.human_size(512) == "512 o"
    assert gvd.human_size(1536) == "1.5 Kio"
    assert gvd.human_eta(None) == "--:--"
    assert gvd.human_eta(75) == "01:15"
    assert gvd.human_eta(3725) == "1h02"


# ── Profils de format ────────────────────────────────────────────────────────
def test_audio_codec_args() -> None:
    mp3, m4a, flac = AUDIO_FORMATS["mp3"], AUDIO_FORMATS["m4a"], AUDIO_FORMATS["flac"]
    assert mp3.codec_args("320", "opus") == ["-c:a", "libmp3lame", "-b:a", "320k"]
    assert mp3.codec_args("V0", "opus") == ["-c:a", "libmp3lame", "-q:a", "0"]
    assert m4a.codec_args("192", "aac") == ["-c:a", "copy"]          # pas de réencodage
    assert m4a.codec_args("192", "opus") == ["-c:a", "aac", "-b:a", "192k"]
    assert flac.codec_args("128", "opus") == ["-c:a", "flac"]        # sans perte : bitrate ignoré


def test_every_format_is_consistent() -> None:
    for f in gvd.AUDIO_FORMATS.values():
        assert f.ext and f.muxer and f.codec and f.label
    for f in gvd.VIDEO_FORMATS.values():
        assert f.ext and f.muxer and f.audio_fallback and f.video_fallback


def test_settings_flags_and_description() -> None:
    s = Settings(mode="both", audio_format="flac", video_format="mkv", video_quality="best")
    assert s.want_audio and s.want_video
    assert s.describe() == "vidéo MKV Maximale disponible + audio FLAC"
    assert Settings(mode="audio").describe() == "audio MP3 192 kb/s"
    assert not Settings(mode="video").want_audio


def test_wizard_choices_cover_settings() -> None:
    s = Settings()
    for ch in gvd.build_choices():
        assert hasattr(s, ch.key)
        assert ch.options[ch.index_of(getattr(s, ch.key))][0] == getattr(s, ch.key)
    quality = next(c for c in gvd.build_choices() if c.key == "audio_bitrate")
    assert quality.enabled(Settings(audio_format="mp3"))
    assert not quality.enabled(Settings(audio_format="wav"))  # sans perte : pas de qualité


# ── Archive ──────────────────────────────────────────────────────────────────
def test_archive_roundtrip(tmp_path: Path) -> None:
    f = tmp_path / "Song.mp3"
    f.write_bytes(b"x")
    a = Archive(tmp_path)
    assert a.lookup("vid", "mp3") is None
    a.record("vid", f)
    assert Archive(tmp_path).lookup("vid", "mp3") == f   # persistée
    assert a.lookup("vid", "mp4") is None
    assert a.owner_of("Song.mp3") == "vid"
    f.unlink()
    assert a.lookup("vid", "mp3") is None                 # fichier supprimé → à refaire


def test_archive_corrupted_is_recreated(tmp_path: Path) -> None:
    (tmp_path / Archive.FILENAME).write_text("{pas du json")
    a = Archive(tmp_path)
    f = tmp_path / "a.mp3"
    f.write_bytes(b"x")
    a.record("id", f)
    assert json.loads((tmp_path / Archive.FILENAME).read_text()) == {"id:mp3": "a.mp3"}


# ── Store / EventBus ─────────────────────────────────────────────────────────
def test_store_publishes_state_and_progress_events(bus: EventBus) -> None:
    events: list = []
    bus.subscribe(events.append)
    store = TrackStore([Track(1, "id", "url")], bus)
    store.update(1, dl_progress=0.5)
    store.update(1, state=State.DOWNLOADING)
    store.update(1, state=State.DOWNLOADING, dl_progress=0.6)
    assert [e.kind for e in events] == [EventKind.PROGRESS, EventKind.STATE, EventKind.PROGRESS]
    assert events[-1].track.dl_progress == 0.6


def test_store_snapshot_is_a_copy(bus: EventBus) -> None:
    store = TrackStore([Track(1, "id", "url")], bus)
    snap = store.snapshot()[0]
    snap.title = "modifié"
    assert store.snapshot()[0].title == ""


def test_eventbus_isolates_failing_subscriber(bus: EventBus) -> None:
    received: list = []
    bus.subscribe(lambda e: 1 / 0)
    bus.subscribe(received.append)
    TrackStore([Track(1, "id", "url")], bus).update(1, state=State.DONE)
    assert len(received) == 1


def test_track_overall_progress() -> None:
    t = Track(1, "id", "url", dl_progress=1.0, conv_progress=0.5)
    assert t.overall == pytest.approx(0.875)
    t.state = State.FAILED
    assert t.overall == 1.0


# ── CLI ──────────────────────────────────────────────────────────────────────
def test_parse_args_defaults() -> None:
    a = gvd.parse_args([])
    assert a.mode is None and a.ui is None and a.retries == 3 and a.file == []


def test_parse_args_full() -> None:
    a = gvd.parse_args(["-m", "both", "-a", "flac", "-v", "webm", "-q", "720", "-j", "5",
                           "-o", "/tmp/x", "URL"])
    app = gvd.Application(a)
    s = app._settings_from_args()
    assert (s.mode, s.audio_format, s.video_format, s.video_quality, s.jobs) == \
           ("both", "flac", "webm", "720", 5)
    assert s.output_dir == Path("/tmp/x")


@pytest.mark.parametrize("bad", [["-a", "aiff"], ["-j", "0"], ["-q", "999"], ["-m", "karaoke"]])
def test_parse_args_rejects_invalid(bad: list[str]) -> None:
    with pytest.raises(SystemExit):
        gvd.parse_args(bad)


# ── Liens collés dans l'assistant ncurses / presse-papiers ──────────────────
def test_parse_links_dedup_and_ignored() -> None:
    known, _ = gvd.parse_links("https://youtu.be/dQw4w9WgXcQ")
    text = ("salut https://www.youtube.com/watch?v=dQw4w9WgXcQ&utm_source=x "
            "https://www.dailymotion.com/video/x8abcd1 https://example.com/page")
    added, ignored = gvd.parse_links(text, known)
    assert [ln.url for ln in added] == ["https://www.dailymotion.com/video/x8abcd1"]
    assert ignored == 1


def test_clipboard_falls_back_to_osc52(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture) -> None:
    monkeypatch.setattr(gvd.shutil, "which", lambda name: None)
    assert gvd.Clipboard.get() is None
    assert gvd.Clipboard.set("https://youtu.be/dQw4w9WgXcQ") == "OSC 52"
    import base64
    assert base64.b64encode(b"https://youtu.be/dQw4w9WgXcQ").decode() in capsys.readouterr().out


# ── Dossier par défaut, ouverture dans le dossier / VLC ─────────────────────
def test_default_download_dir_follows_xdg(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("XDG_DOWNLOAD_DIR", raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    (tmp_path / "user-dirs.dirs").write_text('XDG_DOWNLOAD_DIR="$HOME/Téléchargements"\n', encoding="utf-8")
    if os.name == "posix" and sys.platform != "darwin":
        assert gvd.default_download_dir() == Path.home() / "Téléchargements"
    (tmp_path / "user-dirs.dirs").write_text('XDG_DOWNLOAD_DIR="$HOME/"\n', encoding="utf-8")  # désactivé
    assert gvd.default_download_dir() == Path.home() / "Downloads"
    monkeypatch.setenv("XDG_DOWNLOAD_DIR", str(tmp_path / "dl"))
    assert gvd.default_download_dir() == tmp_path / "dl"


def test_opener_reveal_and_vlc(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    f = tmp_path / "Clip, l'été.mp4"
    f.write_bytes(b"x")
    spawned: list[list[str]] = []
    monkeypatch.setattr(gvd.Opener, "_spawn", staticmethod(lambda cmd: spawned.append(cmd) or True))
    monkeypatch.setattr(gvd.Opener, "_show_items", staticmethod(lambda uri: False))
    monkeypatch.setattr(gvd.Opener, "vlc_command", staticmethod(lambda: ("vlc",)))
    assert gvd.Opener.reveal_now(f)
    if sys.platform.startswith("linux"):
        assert spawned[-1][-1] == str(tmp_path.resolve())     # repli : dossier ouvert par xdg-open / gio
    assert gvd.Opener.play_vlc([f, tmp_path / "absent.mp4"])
    assert spawned[-1] == ["vlc", str(f.resolve())]
    assert not gvd.Opener.reveal_now(tmp_path / "nope" / "x.mp4")


def test_finished_outputs_keeps_existing_files(tmp_path: Path) -> None:
    a, b = tmp_path / "a.mp3", tmp_path / "b.mp3"
    a.write_bytes(b"x")
    tracks = [Track(1, "id1", "u1", state=State.DONE, outputs=[a, b]),
              Track(2, "id2", "u2", state=State.FAILED, outputs=[a])]
    assert gvd.finished_outputs(tracks) == [a]
