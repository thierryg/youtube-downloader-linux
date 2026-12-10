#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Lanceur de ytgrab.

Ce fichier est la cible des liens symboliques créés par install.sh :

    ytgrab.py          → interface par défaut (ncurses, ou texte hors terminal)
    ytgrab-ncurses.py  → ncurses
    ytgrab-qt.py       → Qt (PySide6)
    ytgrab-gtk.py      → GTK 4 (PyGObject)

Le nom avec lequel le programme est appelé (sys.argv[0]) choisit l'interface ;
l'option --ui reste prioritaire.
"""
import sys
from pathlib import Path

if sys.version_info < (3, 9):
    sys.exit("ytgrab nécessite Python 3.9 ou plus récent.")

# Dossier réel du projet, même quand on est appelé via un lien symbolique.
sys.path.insert(0, str(Path(__file__).resolve().parent))

from ytgrabber.core import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
