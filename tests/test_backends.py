"""Sélection de l'interface par nom d'appel, lanceur, liens symboliques, contrôleur graphique."""
from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

import generic_video_downloader.core as gvd
from conftest import ROOT, requires_ffmpeg
from test_pipeline import FakeDownloader, media  # noqa: F401 (fixture réutilisée)


@pytest.mark.parametrize("argv0,expected", [
    ("generic-video-downloader.py", "auto"),
    ("/usr/local/bin/generic-video-downloader", "auto"),
    ("./generic-video-downloader-ncurses.py", "curses"),
    ("/home/x/.local/bin/generic-video-downloader-ncurses", "curses"),
    ("generic-video-downloader-qt.py", "qt"),
    ("generic-video-downloader-qt", "qt"),
    ("/opt/generic-video-downloader/generic-video-downloader-gtk.py", "gtk"),
    ("generic_video_downloader_gtk.py", "gtk"),
    ("generic-video-downloader-plain", "plain"),
    ("generic_video_downloader_launcher.py", "auto"),
    ("quelque-chose.py", "auto"),
])
def test_backend_from_program_name(argv0: str, expected: str) -> None:
    assert gvd.backend_from_program(argv0) == expected


@pytest.mark.parametrize("argv,argv0,expected", [
    ([], "generic-video-downloader-qt.py", "qt"),
    ([], "generic-video-downloader-gtk.py", "gtk"),
    ([], "generic-video-downloader-ncurses.py", "curses"),
    (["--ui", "qt"], "generic-video-downloader-ncurses.py", "qt"),          # --ui est prioritaire
    (["--ui", "ncurses"], "generic-video-downloader.py", "curses"),
    ([], "generic-video-downloader.py", "auto"),
])
def test_application_ui_selection(argv, argv0, expected) -> None:
    assert gvd.Application(gvd.parse_args(argv), argv0=argv0).ui == expected


def test_resolve_ui_never_picks_a_gui_automatically(monkeypatch) -> None:
    monkeypatch.setattr(sys.stdout, "isatty", lambda: False)
    assert gvd.resolve_ui("auto") == "plain"
    assert gvd.resolve_ui("ncurses") == "curses"
    assert gvd.resolve_ui("qt") == "qt"


def test_dependency_set_depends_on_ui() -> None:
    p = gvd.Prompter(False)
    names = lambda ui: {d.name for d in gvd.DependencyManager(p, ui).all}  # noqa: E731
    assert "PySide6" in names("qt") and "GTK 4" not in names("qt")
    assert "GTK 4" in names("gtk") and "PySide6" not in names("gtk")
    assert not {"PySide6", "GTK 4"} & names("curses")


# ── Lanceur et liens symboliques (processus réel) ────────────────────────────
def _run(exe: Path, *args: str) -> subprocess.CompletedProcess:
    env = dict(os.environ, NO_COLOR="1", DISPLAY="", WAYLAND_DISPLAY="")
    return subprocess.run([sys.executable, str(exe), *args], capture_output=True, text=True, env=env, timeout=120)


def test_launcher_version() -> None:
    r = _run(ROOT / "generic_video_downloader_launcher.py", "--version")
    assert r.returncode == 0 and gvd.__version__ in r.stdout


@pytest.mark.parametrize("name,ui", [("generic-video-downloader", "plain"), ("generic-video-downloader-ncurses", "curses"),
                                     ("generic-video-downloader-qt", "qt"), ("generic-video-downloader-gtk", "gtk")])
def test_symlink_names_reach_launcher(tmp_path: Path, name: str, ui: str) -> None:
    """Chaque lien symbolique est reconnu par son nom (hors terminal : generic-video-downloader → texte)."""
    link = tmp_path / f"{name}.py"
    link.symlink_to(ROOT / "generic_video_downloader_launcher.py")
    r = _run(link, "--check-deps")
    # Le code de retour dépend des dépendances installées (PySide6, .venv-gtk) :
    # on vérifie seulement que la bonne interface a été choisie d'après le nom.
    assert f"(interface : {ui})" in r.stdout, r.stdout + r.stderr


def test_gui_without_display_falls_back(tmp_path: Path) -> None:
    link = tmp_path / "generic-video-downloader-qt.py"
    link.symlink_to(ROOT / "generic_video_downloader_launcher.py")
    empty = tmp_path / "vide.txt"
    empty.write_text("aucun lien")
    r = _run(link, "--no-wizard", "-m", "audio", "-f", str(empty), "-o", str(tmp_path / "out"))
    assert r.returncode == gvd.EXIT_USAGE              # aucun lien → erreur d'usage, rien téléchargé
    assert "Aucun affichage graphique" in r.stdout
    assert "interface : plain" in r.stdout


# ── GuiController (logique partagée Qt / GTK) ────────────────────────────────
def test_controller_rejects_empty_links(tmp_path: Path) -> None:
    c = gvd.GuiController(gvd.Settings(output_dir=tmp_path), "")
    ok, msg = c.start(gvd.Settings(output_dir=tmp_path), "pas de lien ici")
    assert not ok and "Aucun lien" in msg
    assert c.status_text() == "Prêt." and c.snapshot() == []


@requires_ffmpeg
def test_controller_full_run(tmp_path: Path, media) -> None:  # noqa: F811
    fake = FakeDownloader(media)
    c = gvd.GuiController(gvd.Settings(output_dir=tmp_path), "", downloader_factory=fake)
    ok, msg = c.start(gvd.Settings(output_dir=tmp_path, mode="audio", audio_format="mp3"),
                      "https://youtu.be/AAAAAAAAAAA et https://youtu.be/BBBBBBBBBBB")
    assert ok and msg.startswith("2 vidéos")
    assert c.running
    ok2, msg2 = c.start(gvd.Settings(output_dir=tmp_path), "https://youtu.be/CCCCCCCCCCC")
    assert not ok2 and "déjà en cours" in msg2
    deadline = time.monotonic() + 60
    while not c.finished:
        assert time.monotonic() < deadline
        time.sleep(0.05)
    assert c.poll_finished_once() is True
    assert c.poll_finished_once() is False                 # notification unique
    assert [t.state for t in c.snapshot()] == [gvd.State.DONE] * 2
    assert "✔ 2 terminées" in c.status_text()
    c.shutdown()
