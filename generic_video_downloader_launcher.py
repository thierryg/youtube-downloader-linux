#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Lanceur de generic-video-downloader.

Ce fichier est la cible des liens symboliques créés par install.sh :

    generic-video-downloader.py          → interface par défaut (ncurses, ou texte hors terminal)
    generic-video-downloader-ncurses.py  → ncurses
    generic-video-downloader-qt.py       → Qt (PySide6)
    generic-video-downloader-gtk.py      → GTK 4 (PyGObject)

Le nom avec lequel le programme est appelé (sys.argv[0]) choisit l'interface ;
l'option --ui reste prioritaire.
"""
import sys
from pathlib import Path

if sys.version_info < (3, 9):
    sys.exit("generic-video-downloader nécessite Python 3.9 ou plus récent.")

# Dossier réel du projet, même quand on est appelé via un lien symbolique.
sys.path.insert(0, str(Path(__file__).resolve().parent))

from generic_video_downloader.core import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
