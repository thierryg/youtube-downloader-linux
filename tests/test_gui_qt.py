"""Tests de la fenêtre Qt, sans écran (plateforme Qt « offscreen »)."""
from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)  # ImportError : libGL absente…
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

import generic_video_downloader.core as gvd  # noqa: E402
from conftest import requires_ffmpeg  # noqa: E402
from test_pipeline import FakeDownloader, media  # noqa: E402,F401
from generic_video_downloader.ui_qt import MainWindow  # noqa: E402


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    return QApplication.instance() or QApplication([])


def _window(tmp_path: Path, links: str = "", **kw) -> MainWindow:
    c = gvd.GuiController(gvd.Settings(output_dir=tmp_path), links, **kw)
    w = MainWindow(c)
    w.interactive = False
    return w


def _pump(qapp: QApplication, until, timeout: float = 60) -> None:
    deadline = time.monotonic() + timeout
    while not until():
        assert time.monotonic() < deadline, "délai dépassé"
        qapp.processEvents()
        time.sleep(0.02)


def test_window_builds_with_prefilled_links(qapp, tmp_path) -> None:
    w = _window(tmp_path, "https://youtu.be/AAAAAAAAAAA\nhttps://youtu.be/BBBBBBBBBBB")
    assert "2" in w.link_count.text()
    assert w.start_btn.isEnabled() and not w.cancel_btn.isEnabled()
    assert set(w.combos) == {ch.key for ch in gvd.build_choices()}
    assert w.dir_edit.text() == str(tmp_path)
    w.close()


def test_settings_enable_relevant_fields(qapp, tmp_path) -> None:
    w = _window(tmp_path)
    _, mode = w.combos["mode"]
    mode.setCurrentIndex(mode.findData("audio"))
    assert w.combos["audio_format"][1].isEnabled() and not w.combos["video_format"][1].isEnabled()
    mode.setCurrentIndex(mode.findData("video"))
    assert not w.combos["audio_format"][1].isEnabled() and w.combos["video_quality"][1].isEnabled()
    _, fmt = w.combos["audio_format"]
    mode.setCurrentIndex(mode.findData("audio"))
    fmt.setCurrentIndex(fmt.findData("flac"))
    assert not w.combos["audio_bitrate"][1].isEnabled()       # FLAC : pas de débit
    s = w.current_settings()
    assert (s.mode, s.audio_format) == ("audio", "flac")
    assert "FLAC" in w.summary.text()
    w.close()


def test_start_without_links_is_refused(qapp, tmp_path) -> None:
    w = _window(tmp_path)
    w.links.setPlainText("rien d'utile ici")
    assert "aucun lien" in w.link_count.text()
    w.start()
    assert "Aucun lien" in w.last_message and w.controller.session is None
    w.close()


@requires_ffmpeg
def test_full_download_updates_table(qapp, tmp_path, media) -> None:  # noqa: F811
    w = _window(tmp_path, downloader_factory=FakeDownloader(media, delay=0.05))
    w.links.setPlainText("https://youtu.be/AAAAAAAAAAA https://youtu.be/BBBBBBBBBBB")
    _, mode = w.combos["mode"]
    mode.setCurrentIndex(mode.findData("both"))
    w.start()
    assert not w.start_btn.isEnabled() and w.cancel_btn.isEnabled()
    assert w.links.isReadOnly()
    _pump(qapp, lambda: w.start_btn.isEnabled())
    assert w.table.rowCount() == 2
    for r in range(2):
        assert "Terminé" in w.table.item(r, 1).text()
        assert w.table.cellWidget(r, 3).value() == 1000 and w.table.cellWidget(r, 4).value() == 1000
        assert "MP4" in w.table.item(r, 5).text() and "MP3" in w.table.item(r, 5).text()
    assert w.global_bar.value() == 1000
    assert w.last_message.startswith("2 réussie(s)")
    assert len(list(tmp_path.glob("*.mp3"))) == 2 and len(list(tmp_path.glob("*.mp4"))) == 2
    revealed: list[Path] = []
    w.reveal = revealed.append                     # bouton « Ouvrir dans le dossier » de chaque ligne
    folder = w.table.cellWidget(1, w.FOLDER_COL)
    assert folder.isEnabled()
    folder.click()
    assert revealed and revealed[0].parent == tmp_path
    shot = os.environ.get("GVD_SCREENSHOT_DIR")
    if shot:
        w.resize(1180, 640)
        w.grab().save(str(Path(shot) / "qt.png"))
    w.close()


@requires_ffmpeg
def test_cancel_from_window(qapp, tmp_path, media) -> None:  # noqa: F811
    w = _window(tmp_path, downloader_factory=FakeDownloader(media, delay=0.3))
    w.links.setPlainText(" ".join(f"https://youtu.be/{c * 11}" for c in "CDEFG"))
    w.start()
    _pump(qapp, lambda: any(t.state is gvd.State.DOWNLOADING for t in w.controller.snapshot()))
    w.cancel()
    _pump(qapp, lambda: w.start_btn.isEnabled())
    assert "annulé" in w.last_message
    assert any(t.state is gvd.State.CANCELLED for t in w.controller.snapshot())
    w.close()
