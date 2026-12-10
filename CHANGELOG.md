# Changelog

## 3.0.0 — 2026-12-10
* Interfaces graphiques **Qt** (PySide6) et **GTK 4** (PyGObject), en plus de ncurses (défaut).
* Choix de l'interface d'après le nom d'appel : `ytgrab.py`, `ytgrab-ncurses.py`,
  `ytgrab-qt.py`, `ytgrab-gtk.py` sont des liens symboliques vers `ytgrab_launcher.py`.
* `install.sh` : liens symboliques, dépendances par interface, commandes dans `~/.local/bin`,
  raccourcis du menu des applications, désinstallation (`--uninstall [--purge]`).
* Code organisé en paquet `ytgrabber/` (`core`, `ui_qt`, `ui_gtk`) ; Qt et GTK ne sont importés
  que si nécessaire.
* Environnement `.venv-system` (Python de la distribution) quand le Python courant ne voit pas
  GTK ou les bibliothèques natives de Qt (linuxbrew, pyenv…) ; vérification du chargement réel de Qt.
* ffmpeg ne peut plus survivre à un arrêt brutal de ytgrab (`setpriv --pdeathsig`).
* Démarrage accéléré (ncurses 3,6 s → 0,6 s ; Qt 11,8 s → 2,5 s).
* Tests : sélection d'interface, liens symboliques, contrôleur graphique, fenêtres Qt et GTK.


## 2.0.0 — 2026-12-10
* Choix audio / vidéo / les deux, formats MP3, M4A, Opus, Ogg, FLAC, WAV, MP4, MKV, WebM.
* Assistant interactif ncurses (et version texte).
* Copie des flux sans réencodage quand c'est possible ; flux audio téléchargé une seule fois.
* Les nouvelles tentatives réanalysent la vidéo (URL expirées, HTTP 403).
* Suite de tests pytest (unitaires, conversion réelle, bout en bout hors ligne).

## 1.0.0
* Première version : YouTube → MP3, interface ncurses, vérification des dépendances.
