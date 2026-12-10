"""Sélection de l'interface par nom d'appel, lanceur, liens symboliques, contrôleur graphique."""
from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

import ytgrabber.core as ytgrab
from conftest import ROOT, requires_ffmpeg
from test_pipeline import FakeDownloader, media  # noqa: F401 (fixture réutilisée)


@pytest.mark.parametrize("argv0,expected", [
    ("ytgrab.py", "auto"),
    ("/usr/local/bin/ytgrab", "auto"),
    ("./ytgrab-ncurses.py", "curses"),
    ("/home/x/.local/bin/ytgrab-ncurses", "curses"),
    ("ytgrab-qt.py", "qt"),
    ("ytgrab-qt", "qt"),
    ("/opt/ytgrab/ytgrab-gtk.py", "gtk"),
    ("ytgrab_gtk.py", "gtk"),
    ("ytgrab-plain", "plain"),
    ("ytgrab_launcher.py", "auto"),
    ("quelque-chose.py", "auto"),
])
def test_backend_from_program_name(argv0: str, expected: str) -> None:
    assert ytgrab.backend_from_program(argv0) == expected


@pytest.mark.parametrize("argv,argv0,expected", [
    ([], "ytgrab-qt.py", "qt"),
    ([], "ytgrab-gtk.py", "gtk"),
    ([], "ytgrab-ncurses.py", "curses"),
    (["--ui", "qt"], "ytgrab-ncurses.py", "qt"),          # --ui est prioritaire
    (["--ui", "ncurses"], "ytgrab.py", "curses"),
    ([], "ytgrab.py", "auto"),
])
def test_application_ui_selection(argv, argv0, expected) -> None:
    assert ytgrab.Application(ytgrab.parse_args(argv), argv0=argv0).ui == expected


def test_resolve_ui_never_picks_a_gui_automatically(monkeypatch) -> None:
    monkeypatch.setattr(sys.stdout, "isatty", lambda: False)
    assert ytgrab.resolve_ui("auto") == "plain"
    assert ytgrab.resolve_ui("ncurses") == "curses"
    assert ytgrab.resolve_ui("qt") == "qt"


def test_dependency_set_depends_on_ui() -> None:
    p = ytgrab.Prompter(False)
    names = lambda ui: {d.name for d in ytgrab.DependencyManager(p, ui).all}  # noqa: E731
    assert "PySide6" in names("qt") and "GTK 4" not in names("qt")
    assert "GTK 4" in names("gtk") and "PySide6" not in names("gtk")
    assert not {"PySide6", "GTK 4"} & names("curses")


# ── Lanceur et liens symboliques (processus réel) ────────────────────────────
def _run(exe: Path, *args: str) -> subprocess.CompletedProcess:
    env = dict(os.environ, NO_COLOR="1", DISPLAY="", WAYLAND_DISPLAY="")
    return subprocess.run([sys.executable, str(exe), *args], capture_output=True, text=True, env=env, timeout=120)


def test_launcher_version() -> None:
    r = _run(ROOT / "ytgrab_launcher.py", "--version")
    assert r.returncode == 0 and ytgrab.__version__ in r.stdout


@pytest.mark.parametrize("name,ui", [("ytgrab", "plain"), ("ytgrab-ncurses", "curses"),
                                     ("ytgrab-qt", "qt"), ("ytgrab-gtk", "gtk")])
def test_symlink_names_reach_launcher(tmp_path: Path, name: str, ui: str) -> None:
    """Chaque lien symbolique est reconnu par son nom (hors terminal : ytgrab → texte)."""
    link = tmp_path / f"{name}.py"
    link.symlink_to(ROOT / "ytgrab_launcher.py")
    r = _run(link, "--check-deps")
    # Le code de retour dépend des dépendances installées (PySide6, .venv-gtk) :
    # on vérifie seulement que la bonne interface a été choisie d'après le nom.
    assert f"(interface : {ui})" in r.stdout, r.stdout + r.stderr


def test_gui_without_display_falls_back(tmp_path: Path) -> None:
    link = tmp_path / "ytgrab-qt.py"
    link.symlink_to(ROOT / "ytgrab_launcher.py")
    empty = tmp_path / "vide.txt"
    empty.write_text("aucun lien")
    r = _run(link, "--no-wizard", "-m", "audio", "-f", str(empty), "-o", str(tmp_path / "out"))
    assert r.returncode == ytgrab.EXIT_USAGE              # aucun lien → erreur d'usage, rien téléchargé
    assert "Aucun affichage graphique" in r.stdout
    assert "interface : plain" in r.stdout


# ── GuiController (logique partagée Qt / GTK) ────────────────────────────────
def test_controller_rejects_empty_links(tmp_path: Path) -> None:
    c = ytgrab.GuiController(ytgrab.Settings(output_dir=tmp_path), "")
    ok, msg = c.start(ytgrab.Settings(output_dir=tmp_path), "pas de lien ici")
    assert not ok and "Aucun lien" in msg
    assert c.status_text() == "Prêt." and c.snapshot() == []


@requires_ffmpeg
def test_controller_full_run(tmp_path: Path, media) -> None:  # noqa: F811
    fake = FakeDownloader(media)
    c = ytgrab.GuiController(ytgrab.Settings(output_dir=tmp_path), "", downloader_factory=fake)
    ok, msg = c.start(ytgrab.Settings(output_dir=tmp_path, mode="audio", audio_format="mp3"),
                      "https://youtu.be/AAAAAAAAAAA et https://youtu.be/BBBBBBBBBBB")
    assert ok and msg.startswith("2 vidéos")
    assert c.running
    ok2, msg2 = c.start(ytgrab.Settings(output_dir=tmp_path), "https://youtu.be/CCCCCCCCCCC")
    assert not ok2 and "déjà en cours" in msg2
    deadline = time.monotonic() + 60
    while not c.finished:
        assert time.monotonic() < deadline
        time.sleep(0.05)
    assert c.poll_finished_once() is True
    assert c.poll_finished_once() is False                 # notification unique
    assert [t.state for t in c.snapshot()] == [ytgrab.State.DONE] * 2
    assert "✔ 2 terminées" in c.status_text()
    c.shutdown()
