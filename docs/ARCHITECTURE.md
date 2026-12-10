# Architecture de ytgrab

## Vue d'ensemble

```mermaid
flowchart TD
    L1[ytgrab.py] & L2[ytgrab-ncurses.py] & L3[ytgrab-qt.py] & L4[ytgrab-gtk.py] -->|liens symboliques| LA[ytgrab_launcher.py]
    LA --> CLI[parse_args + backend_from_program argv0]
    CLI --> APP[Application · Facade]
    APP --> DEP[DependencyManager · relance éventuelle dans .venv / .venv-system]
    APP -->|ncurses / plain| TUI[CursesWizard + CursesView / TextWizard + PlainView]
    APP -->|qt / gtk| GC[GuiController]
    GC --> QT[ui_qt.MainWindow] & GTK[ui_gtk.MainWindow]
    TUI & GC --> SES[Session]
    SES --> JM[JobManager · ThreadPool]
    JM -->|1 par vidéo| TP[TrackPipeline]
    TP --> S1[PlanStep] --> S2[ResolveStep] --> S3[DownloadStep] --> S4[ConvertStep] --> S5[FinalizeStep]
    S2 & S3 --> DL[Downloader · yt-dlp]
    S4 --> TR[Transcoder · ffmpeg]
    S1 & S4 --> AR[(Archive JSON)]
    TP -->|update| ST[TrackStore]
    ST -->|TrackEvent| BUS((EventBus · Observer))
    BUS --> PV[PlainView]
    ST -->|snapshot ~7-10 Hz| CV[CursesView / fenêtres Qt, GTK]
```

## Choix de l'interface par le nom d'appel

`ytgrab_launcher.py` est l'unique exécutable ; `install.sh` crée des liens symboliques vers
lui. `backend_from_program(sys.argv[0])` retire l'extension `.py` et consulte `PROGRAM_BACKENDS` :

| Nom d'appel | Interface | Remarque |
|---|---|---|
| `ytgrab`, `ytgrab_launcher` | `auto` | ncurses si stdin/stdout sont des terminaux, sinon texte |
| `ytgrab-ncurses`, `ytgrab-curses`, `ytgrab-tui` | `curses` | |
| `ytgrab-plain`, `ytgrab-text` | `plain` | |
| `ytgrab-qt` | `qt` | repli sur `auto` sans `DISPLAY` / `WAYLAND_DISPLAY` |
| `ytgrab-gtk` | `gtk` | idem |

`--ui` est prioritaire. Le lanceur ajoute à `sys.path` le dossier **résolu** (liens suivis),
tandis que les relances (`os.execv`) réutilisent `argv[0]` **non résolu** : le nom du lien,
et donc l'interface, survit au passage dans un venv.

## Environnements d'exécution

```
python3 du PATH ──(yt-dlp absent, PEP 668)──────────────────────────► .venv/          (pip)
      │
      └──(ytgrab-gtk : gi absent ; ytgrab-qt : PySide6 ne se charge pas)──► .venv-system/   (/usr/bin/python3
                                                                                --system-site-packages)
```

* `.venv` : Python courant + `requirements.txt` (+ `requirements-qt.txt` pour Qt).
* `.venv-system` : Python **de la distribution**, qui voit PyGObject et les bibliothèques
  natives (libGL…). Partagé par Qt et GTK, lancé avec `PYTHONNOUSERSITE=1` (pas de fuite
  de `~/.local`).
* Bascule rapide : pour une interface graphique, si `.venv-system` existe et convient, on y
  va directement (une seule relance). Le test « Qt se charge » (~1,5 s) est transmis à la relance
  via `YTGRAB_VERIFIED` pour ne pas être refait. Lancement mesuré : ncurses ≈ 0,6 s,
  GTK ≈ 1 s, Qt ≈ 2,5 s.
* Garde-fou : au-delà de 3 relances (`YTGRAB_REEXEC`), arrêt avec un message clair.

## Interfaces graphiques (MVC)

* **Modèle** : `Session` (`TrackStore`, `JobManager`) — identique au mode terminal.
* **Contrôleur** : `GuiController` (sans dépendance graphique, testable seul) : `start()`,
  `cancel()`, `snapshot()`, `stats()`, `status_text()`, `poll_finished_once()`, `shutdown()`.
* **Vues** : `ui_qt.MainWindow` et `ui_gtk.MainWindow`. Une minuterie (`QTimer` /
  `GLib.timeout_add`, 150 ms) lit des instantanés dans le thread graphique : **aucun appel
  Qt/GTK depuis un thread de travail**, donc aucun verrou côté interface.
* Les modules `ui_qt` / `ui_gtk` ne sont importés que pour l'interface demandée : ncurses
  fonctionne sans Qt ni GTK installés.
* GTK : uniquement des API présentes depuis GTK 4.0 (Ubuntu 22.04 fournit la 4.6).

## Cycle de vie d'une vidéo

```
PENDING ─► RESOLVING ─► DOWNLOADING ─► CONVERTING ─► DONE
   │            │             │              │
   │            └──────┬──────┴──────────────┴─► FAILED     (après N tentatives / erreur définitive)
   │                   └───────────────────────► CANCELLED  (q, Ctrl+C, SIGTERM)
   └─► SKIPPED  (tous les fichiers demandés sont déjà dans l'archive)
```

| Étape | Réessayable | Rôle |
|---|---|---|
| `PlanStep` | non | calcule les fichiers à produire (`video`, `audio`) ; lève `SkipTrack` si tout existe |
| `ResolveStep` | oui | `extract_info(process=False)` : métadonnées et liste des formats, sans sélection |
| `DownloadStep` | oui | télécharge le flux vidéo (si besoin) puis le flux audio, chacun avec son sélecteur ; `before_retry` réanalyse la vidéo (les URL signées expirent → HTTP 403) et purge les `.part` |
| `ConvertStep` | non | ffmpeg avec progression ; essaie de copier les flux, sinon réencode ; nouvel essai sans pochette si elle est refusée |
| `FinalizeStep` | — | supprime le dossier temporaire et publie l'état `DONE` |

## Concurrence

* Un `ThreadPoolExecutor` (`--jobs`) exécute un `TrackPipeline` par vidéo. Chaque worker a
  ses propres instances `Downloader` / `Transcoder` : yt-dlp n'est pas partagé entre threads.
* Toutes les écritures d'état passent par `TrackStore.update()` (RLock). Les vues lisent des
  **copies** (`snapshot()`), jamais les objets partagés.
* L'annulation est coopérative : un `threading.Event` est consulté par les hooks de
  progression yt-dlp, par la boucle de lecture de `ffmpeg -progress` et par le backoff
  (`cancel.wait(delay)` au lieu de `sleep`). Un second Ctrl+C fait `os._exit(130)`.
* L'`Archive` est protégée par un verrou et réécrite atomiquement (`tmp` + `os.replace`).

## Écriture des fichiers

ffmpeg écrit dans `<nom>.<ext>.part` (le muxer est forcé avec `-f`), puis `os.replace`
renomme le fichier : un fichier final n'est **jamais** incomplet. En cas d'échec ou
d'annulation, le `.part` est supprimé.

## Choix des flux

| Sortie | Sélecteur vidéo | Sélecteur audio | Réencodage évité si… |
|---|---|---|---|
| MP4 | `bv*[vcodec^=avc1][height<=H]` puis repli | `ba[ext=m4a]` | vidéo H.264/HEVC/AV1, audio AAC/MP3 |
| WebM | `bv*[ext=webm][height<=H]` puis repli | `ba[acodec=opus]` | vidéo VP8/VP9/AV1, audio Opus/Vorbis |
| MKV | `bv*[height<=H]` | `ba` | toujours (copie intégrale) |
| M4A / Opus | — | `ba[ext=m4a]` / `ba[acodec=opus]` | codec source identique |

## Ajouter un format

```python
AUDIO_FORMATS = {f.key: f for f in (
    ...
    AudioFormat("aiff", "AIFF — Apple sans perte", "aiff", "aiff", "pcm_s16be", (), lossless=True),
)}
```

L'assistant, `--audio-format` et la conversion le prennent en compte automatiquement.
Ajoutez un cas dans `tests/test_pipeline.py::test_transcode_audio_every_format`
(paramétré automatiquement sur `AUDIO_FORMATS`).

## Ajouter une interface

* **Terminal** : sous-classer `View` (méthode `run(manager) -> Summary`), s'abonner à `EventBus`
  ou lire `TrackStore.snapshot()`, puis l'enregistrer dans `create_view()`.
* **Graphique** : écrire `ytgrabber/ui_<nom>.py` avec une fonction `run_<nom>(controller) -> int`
  qui pilote un `GuiController`, l'ajouter dans `Application._run_gui`, dans `PROGRAM_BACKENDS`,
  `UI_CHOICES`, dans `DependencyManager.all` (ses dépendances) et dans la liste `LINKS` de `install.sh`.
