"""Tests de la fenêtre GTK 4.

Nécessitent PyGObject + GTK 4 et un affichage (la fenêtre est construite mais jamais
affichée). Lancer avec l'environnement GTK :  .venv-gtk/bin/python -m pytest tests/test_gui_gtk.py
"""
from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

gi = pytest.importorskip("gi")
try:
    gi.require_version("Gtk", "4.0")
except ValueError:
    pytest.skip("GTK 4 absent", allow_module_level=True)
if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
    pytest.skip("aucun affichage disponible pour GTK", allow_module_level=True)

from gi.repository import GLib, Gtk  # noqa: E402

import generic_video_downloader.core as gvd  # noqa: E402
from conftest import requires_ffmpeg  # noqa: E402
from test_pipeline import FakeDownloader, media  # noqa: E402,F401
from generic_video_downloader.ui_gtk import MainWindow  # noqa: E402


def _pump(until, timeout: float = 60) -> None:
    ctx = GLib.MainContext.default()
    deadline = time.monotonic() + timeout
    while not until():
        assert time.monotonic() < deadline, "délai dépassé"
        while ctx.pending():
            ctx.iteration(False)
        time.sleep(0.02)


def _window(tmp_path: Path, links: str = "", **kw) -> MainWindow:
    c = gvd.GuiController(gvd.Settings(output_dir=tmp_path), links, **kw)
    w = MainWindow(None, c)
    w.interactive = False
    return w


def _select(w: MainWindow, key: str, value) -> None:
    ch, dd = w.combos[key]
    dd.set_selected(ch.index_of(value))


def test_window_builds_with_prefilled_links(tmp_path) -> None:
    w = _window(tmp_path, "https://youtu.be/AAAAAAAAAAA\nhttps://youtu.be/BBBBBBBBBBB")
    assert "2" in w.link_count.get_label()
    assert w.start_btn.get_sensitive() and not w.cancel_btn.get_sensitive()
    assert w.dir_entry.get_text() == str(tmp_path)
    assert Gtk.get_major_version() == 4
    w.destroy()


def test_settings_enable_relevant_fields(tmp_path) -> None:
    w = _window(tmp_path)
    _select(w, "mode", "video")
    assert not w.combos["audio_format"][1].get_sensitive()
    assert w.combos["video_quality"][1].get_sensitive()
    _select(w, "mode", "audio")
    _select(w, "audio_format", "wav")
    assert not w.combos["audio_bitrate"][1].get_sensitive()
    assert w.current_settings().audio_format == "wav"
    assert "WAV" in w.summary.get_text()
    w.destroy()


def test_start_without_links_is_refused(tmp_path) -> None:
    w = _window(tmp_path)
    w.set_links("rien d'utile")
    w.start()
    assert "Aucun lien" in w.last_message and w.controller.session is None
    w.destroy()


@requires_ffmpeg
def test_full_download_updates_rows(tmp_path, media) -> None:  # noqa: F811
    w = _window(tmp_path, downloader_factory=FakeDownloader(media, delay=0.05))
    w.set_links("https://youtu.be/AAAAAAAAAAA https://youtu.be/BBBBBBBBBBB")
    _select(w, "mode", "audio")
    _select(w, "audio_format", "m4a")
    w.start()
    assert not w.start_btn.get_sensitive() and w.cancel_btn.get_sensitive()
    _pump(lambda: w.start_btn.get_sensitive())
    assert len(w.rows) == 2
    for row in w.rows:
        assert row.track.state is gvd.State.DONE
        assert row.dl.get_fraction() == 1.0 and row.conv.get_fraction() == 1.0
        assert "M4A" in row.info.get_text()
    assert w.global_bar.get_fraction() == 1.0
    assert w.last_message.startswith("2 réussie(s)")
    assert len(list(tmp_path.glob("*.m4a"))) == 2
    revealed: list[Path] = []
    row = w.rows[0]
    row.on_reveal = revealed.append                # bouton « Ouvrir dans le dossier » de la ligne
    assert row.folder.get_sensitive()
    row.folder.emit("clicked")
    assert revealed and revealed[0].suffix == ".m4a"
    w.destroy()
