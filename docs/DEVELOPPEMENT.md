# Développement

## Mise en place

```bash
./install.sh --all -y                      # liens symboliques + .venv + .venv-system
.venv/bin/pip install -r requirements-dev.txt
.venv-system/bin/pip install pytest        # pour tester Qt et GTK ensemble
```

## Tests

```bash
.venv-system/bin/python -m pytest          # tout, y compris les fenêtres Qt ET GTK (~15 s)
.venv/bin/python -m pytest                 # Python courant ; les fenêtres indisponibles sont sautées
.venv-system/bin/python -m pytest -m network   # tests réels (YouTube, Vimeo, Dailymotion, Internet Archive)
.venv-system/bin/python -m pytest -k gtk       # un sous-ensemble
```

| Fichier | Contenu |
|---|---|
| `tests/test_units.py` | URLs, noms de fichiers, tags, barres, formats, réglages, archive, EventBus/Store, CLI |
| `tests/test_pipeline.py` | reprises et backoff, sélecteurs yt-dlp, plan, conversion ffmpeg réelle de **chaque** format audio et vidéo (médias synthétiques `lavfi`), bout en bout hors ligne avec un faux downloader (mode « les deux », échec, relance sans rien retélécharger, annulation) |
| `tests/test_backends.py` | nom d'appel → interface, priorité de `--ui`, liens symboliques réels vers le lanceur, repli sans écran, dépendances par interface, `GuiController` |
| `tests/test_gui_qt.py` | fenêtre Qt en mode `offscreen` : champs activés selon le mode, refus sans lien, téléchargement complet, annulation |
| `tests/test_gui_gtk.py` | fenêtre GTK 4 (construite sans être affichée ; nécessite `DISPLAY`) : mêmes scénarios |

* Les tests de conversion sont sautés si ffmpeg est absent ; ceux d'une fenêtre, si sa
  bibliothèque ne se charge pas.
* Le downloader est injecté (`JobManager(downloader_factory=…)`, `GuiController(downloader_factory=…)`) :
  tout le pipeline et les fenêtres se testent sans réseau.
* `GVD_SCREENSHOT_DIR=/tmp/captures` : le test Qt y enregistre `qt.png`.
* Quand Qt et GTK sont chargés dans le **même** processus (suite complète), GLib peut afficher
  un `g_main_context_pop_thread_default: assertion failed` à la sortie : sans conséquence,
  cela n'arrive jamais à l'usage (un seul toolkit par processus).

## Tests manuels des interfaces

```bash
./generic-video-downloader-ncurses.py --limit 3 -o /tmp/essai      # assistant + tableau de bord
./generic-video-downloader-qt.py --limit 3 -o /tmp/essai
./generic-video-downloader-gtk.py --limit 3 -o /tmp/essai
tmux new -d -s t -x 130 -y 32 './generic-video-downloader-ncurses.py --limit 3 -o /tmp/essai'
tmux capture-pane -p -t t                        # « capture d'écran » texte de ncurses
```

## Script d'installation

```bash
shellcheck install.sh                            # doit rester sans avertissement
XDG_DATA_HOME=/tmp/s ./install.sh --all -y --prefix /tmp/p     # essai sans toucher ~/.local
XDG_DATA_HOME=/tmp/s ./install.sh --uninstall --prefix /tmp/p
```

## Conventions

* Python ≥ 3.9 ; le cœur est testé sous 3.10 (`.venv-system`) et 3.14.
* Messages destinés à l'utilisateur en français ; détails techniques dans le journal.
* Aucune sortie de yt-dlp ou ffmpeg sur le terminal : tout passe par `logging` → `generic-video-downloader.log`.
* Toute erreur d'un worker devient un état `FAILED` avec un message lisible ;
  aucun thread ne doit mourir en silence.
* ffmpeg est lancé via `setpriv --pdeathsig TERM` : jamais d'orphelin.
* Aucun appel Qt/GTK hors du thread graphique.
