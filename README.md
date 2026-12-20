# generic-video-downloader — Téléchargeur vidéo pour Linux (audio et/ou vidéo)

`generic-video-downloader` récupère des vidéos **en audio, en vidéo ou les deux**, dans le
format de votre choix, depuis **YouTube et 65 autres sites** : plateformes vidéo (Dailymotion,
Vimeo, PeerTube, Odysee, Rumble, Twitch…), replays TV (ARTE, France.tv, France 24, Public Sénat,
LCP, BBC, DW, PBS…), médias et archives (INA, Internet Archive, Canal-U…). Voir
[Sites pris en charge](#sites-pris-en-charge). Il a **trois interfaces**, toutes simples à utiliser :

| Commande | Interface |
|---|---|
| `generic-video-downloader` / `generic-video-downloader.py` | **ncurses** dans un terminal (par défaut), texte colorisé hors terminal |
| `generic-video-downloader-ncurses` / `generic-video-downloader-ncurses.py` | ncurses |
| `generic-video-downloader-qt` / `generic-video-downloader-qt.py` | fenêtre **Qt** (PySide6) |
| `generic-video-downloader-gtk` / `generic-video-downloader-gtk.py` | fenêtre **GTK 4** (PyGObject) |

Ces commandes sont des **liens symboliques vers le même programme** (`generic_video_downloader_launcher.py`).
Au démarrage, le programme lit le nom sous lequel il a été appelé (`argv[0]`) et choisit
l'interface correspondante. L'option `--ui ncurses|qt|gtk|plain` reste prioritaire.

### Terminal (ncurses)

```
 ♫ generic-video-downloader — Nouveau téléchargement

   17 vidéos trouvées.
   Choisissez ce que vous voulez récupérer :

   › Liens             17 vidéos   (Entrée : voir, coller, copier)
     Je veux          ◀ Audio seulement (musique) ▶
     Format audio     ◀ MP3 — compatible partout ▶
     Qualité audio    ◀ 192 kb/s ▶
     Format vidéo       MP4 — compatible partout
     Qualité vidéo      1080p maximum
     En parallèle     ◀ 3 téléchargements à la fois ▶
     Dossier          /home/moi/Téléchargements

        ▶  Démarrer le téléchargement
           Quitter

 ↑↓ ligne   ←→ valeur   Entrée valider   Ctrl+V coller les liens   Ctrl+Y copier les liens   q quitter
```

La ligne **Liens** ouvre la liste des URL, comme la zone « Liens vidéo » des versions Qt/GTK.
L'assistant s'ouvre même sans `links.txt` : il suffit d'y coller ses liens.

| Touche (écran Liens) | Action |
|---|---|
| saisie, `Ctrl+Maj+V`, clic du milieu | coller par le terminal (plusieurs lignes acceptées), `Entrée` pour ajouter |
| `Ctrl+V` | coller le presse-papiers système (wl-clipboard, xclip, xsel ou pbpaste) |
| `Ctrl+Y` / `Ctrl+A` | copier le lien sélectionné / tous les liens (outil système, sinon séquence OSC 52) |
| `↑` `↓` `PgUp` `PgDn`, `Suppr` | choisir un lien, le retirer |
| `Ctrl+X` / `Ctrl+U` | vider la liste / la ligne de saisie |
| `Échap` | revenir au formulaire |

Pendant le travail, un tableau de bord affiche une ligne par vidéo avec ses jauges
**Téléchargement** et **Conversion**, plus une jauge globale, la vitesse et l'ETA :

```
  # État          Titre                                   Téléchargement     Conversion          Infos
  1 ✔ Terminé     Pharrell Williams - Happy (Official…   ████████████ 100%  ████████████ 100%   MP3 7.3 Mio
  2 ↓ Téléchargt  Tom Rosenthal | Go Solo (Lyric Video)  █████▌░░░░░░  46%  ░░░░░░░░░░░░   0%   3.1 Mio/s ETA 00:04
  3 ♪ Conversion  Danse de la Vie | Musique Celtique…    ████████████ 100%  ███████▎░░░░  61%   → MP3
 ──────────────────────────────────────────────────────────────────────────────────────────────────────
 Global  58.3% ████████████████████████████████████▍░░░░░░░░░░░░░░░░░░░░░░░░░░░░
 ✔ 1 terminées   ↷ 0 déjà là   ✖ 0 échecs   ↓ 1   ♪ 1   · 14 en attente   3.1 Mio/s   ⏱ 00:12
```

### Fenêtres Qt et GTK

Une seule fenêtre, à lire de haut en bas : **1.** collez vos liens (bouton *Coller*),
**2.** choisissez les réglages, **3.** cliquez sur *Démarrer*. Le tableau affiche les
mêmes jauges que la version terminal. Double-cliquer sur une ligne terminée ouvre le fichier,
*Ouvrir le dossier* ouvre le gestionnaire de fichiers.

| Qt (`generic-video-downloader-qt`) | GTK 4 (`generic-video-downloader-gtk`) |
|---|---|
| ![Fenêtre Qt](docs/images/qt.png) | ![Fenêtre GTK](docs/images/gtk.png) |

## Fonctionnalités

| | |
|---|---|
| **Modes** | audio seulement · vidéo (avec le son) · vidéo + fichier audio séparé |
| **Formats audio** | MP3, M4A (AAC), Opus, Ogg Vorbis, FLAC (sans perte), WAV |
| **Qualité audio** | 128 / 160 / 192 / 256 / 320 kb/s ou VBR V0 |
| **Formats vidéo** | MP4 (H.264, lisible partout), MKV (tout codec), WebM (VP9/AV1) |
| **Qualité vidéo** | maximale, 2160p, 1440p, 1080p, 720p, 480p, 360p |
| **Tags** | titre, artiste (déduit de « Artiste - Titre »), date, URL source |
| **Sites** | YouTube + 65 sites, toute instance PeerTube, passerelles IPFS, domaines ajoutés (`--allow-domain`) |
| **Pochette** | miniature de la vidéo intégrée en MP3, M4A et FLAC |
| **Robustesse** | nouvelles tentatives avec backoff et URL rafraîchies, écriture atomique, reprise, aucun ffmpeg orphelin même après `kill -9` |
| **Pas de doublons** | URLs dédoublonnées (watch, youtu.be, shorts, playlist, paramètres `utm_*`…), archive des fichiers déjà faits |
| **Interfaces** | ncurses (défaut), Qt, GTK 4, texte colorisé (`--ui plain`) pour scripts et CI |

Le flux audio n'est téléchargé **qu'une fois**, même en mode « vidéo + audio ». Quand le
codec source est déjà le bon (AAC → M4A, Opus → Opus, H.264 → MP4), il est **copié
sans réencodage** : pas de perte de qualité et c'est instantané.

## Installation

Prérequis : Linux, **Python ≥ 3.9**, `ffmpeg` (proposé à l'installation s'il manque).

```bash
cd youtube-grabber
./install.sh              # ncurses seulement
./install.sh --qt         # + interface Qt
./install.sh --gtk        # + interface GTK
./install.sh --all -y     # les trois, sans question
```

`install.sh` :

1. vérifie Python ≥ 3.9 ;
2. **crée les liens symboliques** `generic-video-downloader.py`, `generic-video-downloader-ncurses.py`, `generic-video-downloader-qt.py`,
   `generic-video-downloader-gtk.py` → `generic_video_downloader_launcher.py` (liens relatifs : le dossier reste déplaçable) ;
3. installe les dépendances de chaque interface demandée, en appelant
   `generic-video-downloader-<interface>.py --check-deps` : la logique d'installation n'existe qu'à un endroit ;
4. crée les commandes `generic-video-downloader`, `generic-video-downloader-ncurses`, `generic-video-downloader-qt`, `generic-video-downloader-gtk` dans `~/.local/bin`
   (`--prefix` pour changer, `--no-bin` pour s'en passer) ;
5. ajoute **generic-video-downloader (Qt)** et **generic-video-downloader (GTK)** au menu des applications ; les fichiers vont dans
   votre dossier de téléchargement (`xdg-user-dir DOWNLOAD`)/generic-video-downloader (`--no-desktop` pour s'en passer).

Désinstaller : `./install.sh --uninstall` (ajouter `--purge` pour supprimer aussi les
environnements virtuels). Vos fichiers téléchargés ne sont jamais touchés.

### Dépendances, vérifiées à chaque lancement

| Dépendance | Interface | Si elle est absente |
|---|---|---|
| `yt-dlp`, `curl_cffi` | toutes | `pip install -r requirements.txt` ; si le Python système le refuse (PEP 668), création d'un venv `.venv/` puis relance automatique dedans |
| `ffmpeg` / `ffprobe` | toutes | installation proposée via `apt-get`, `dnf`, `pacman`, `zypper` ou `brew` (avec `sudo`) |
| `deno` / `node` / `bun` | toutes | optionnel, recommandé : simple avertissement |
| `PySide6-Essentials` | Qt | `pip install -r requirements-qt.txt` ; le **chargement réel** de Qt est testé (bibliothèques natives comprises) |
| `libxcb-cursor0` | Qt sous X11 | installation proposée (requis par Qt ≥ 6.5) |
| PyGObject + GTK 4 | GTK | paquets de la distribution (`python3-gi gir1.2-gtk-4.0`), installation proposée |

**Environnement `.venv-system`.** Certains Python (linuxbrew, pyenv, conda…) ne voient pas
les bibliothèques du système : PyGObject y est introuvable, et PySide6 s'installe mais ne trouve
pas `libGL.so.1`. Dans ce cas, `generic-video-downloader-gtk` et `generic-video-downloader-qt` créent un environnement `.venv-system`
basé sur `/usr/bin/python3` (avec accès aux paquets système), y installent ce qu'il faut, et
s'y relancent automatiquement. Les lancements suivants y vont directement.

Si `yt-dlp` a plus de 60 jours, sa mise à jour est proposée (YouTube change souvent).

Installation manuelle équivalente (ncurses) :

```bash
sudo apt install ffmpeg            # ou dnf / pacman / zypper
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python generic_video_downloader_launcher.py
```

## Utilisation

Les exemples utilisent `generic-video-downloader`, mais toutes les commandes acceptent les mêmes options.
Les fenêtres Qt/GTK reprennent les liens et réglages passés en ligne de commande comme
valeurs de départ.

### 1. Donner les liens

Par ordre de priorité :
* des URLs en arguments : `generic-video-downloader https://youtu.be/XXXX https://…`
* un ou plusieurs fichiers : `generic-video-downloader -f liens.txt -f autres.txt`
* à défaut, `links.txt` dans le dossier courant ou à côté du script
* ou l'entrée standard : `cat liens.txt | generic-video-downloader --ui plain -m audio`

Le fichier peut contenir **n'importe quel texte**, par exemple une conversation WhatsApp
copiée telle quelle : les liens des sites pris en charge sont extraits, les autres ignorés
(et signalés dans le journal), les doublons supprimés.

### 2. Choisir quoi télécharger

Sans option de format, **l'assistant s'ouvre** (voir capture ci-dessus).
Vous pouvez aussi tout passer en ligne de commande, l'assistant est alors sauté :

```bash
generic-video-downloader -m audio -a mp3 -b 320                  # tout en MP3 320 kb/s
generic-video-downloader -m video -v mp4 -q 720                  # vidéos MP4 en 720p
generic-video-downloader -m both  -v mkv -q best -a flac         # MKV qualité max + FLAC
generic-video-downloader -m audio -a opus -o ~/Musique -j 6      # Opus, 6 en parallèle
```

### 3. Pendant le téléchargement (ncurses)

| Touche | Action |
|---|---|
| `↑` `↓` / `PgUp` `PgDn` | sélectionner une ligne (son URL, ses fichiers ou son erreur s'affichent en bas) |
| `f` | réactiver le suivi automatique de la ligne en cours |
| `q` / `Échap` / `Ctrl+C` | annuler proprement (2ᵉ `Ctrl+C` : sortie immédiate) |
| `o` | une fois terminé : ouvrir le dossier (fichier de la ligne sélectionnée mis en évidence) |
| `v` | une fois terminé : lire la ligne sélectionnée (sinon tout le lot) avec VLC |
| `Entrée` | quitter une fois terminé |

Un récapitulatif coloré s'affiche à la fin.

Dans les fenêtres Qt/GTK : chaque ligne terminée a une icône **📂 Ouvrir dans le dossier**
(le gestionnaire de fichiers s'ouvre avec le fichier sélectionné) ; à la fin du lot, la boîte
« Téléchargement terminé » propose **Ouvrir le dossier** ou **Lire avec VLC**. Bouton *Annuler*, `Ctrl+Entrée` pour démarrer et `Ctrl+Q` pour quitter (Qt). Fermer la fenêtre pendant un téléchargement demande confirmation.

### Toutes les options

```
source :
  urls                      URLs vidéo (ou texte contenant des URLs)
  -f, --file FICHIER        fichier de liens (répétable, défaut : links.txt)
  --limit N                 ne traiter que les N premières vidéos
  --sites                   lister les sites pris en charge puis quitter
  --allow-domain DOMAINE    autoriser aussi ce domaine (répétable)
sortie :
  -m, --mode                audio | video | both                 (défaut : audio)
  -a, --audio-format        mp3 | m4a | opus | ogg | flac | wav  (défaut : mp3)
  -b, --bitrate             128 | 160 | 192 | 256 | 320 | V0     (défaut : 192)
  -v, --video-format        mp4 | mkv | webm                     (défaut : mp4)
  -q, --quality             best | 2160 | 1440 | 1080 | 720 | 480 | 360 (défaut : 1080)
  -o, --output DOSSIER      dossier de sortie                    (défaut : dossier Téléchargements)
  --no-cover                ne pas intégrer la pochette
  --force                   refaire même si le fichier existe déjà
exécution :
  -j, --jobs 1-8            téléchargements simultanés           (défaut : 3)
  -r, --retries N           nouvelles tentatives par vidéo       (défaut : 3)
  --ui ncurses|qt|gtk|plain interface (défaut : déduite du nom d'appel, sinon ncurses)
  --wizard / --no-wizard    forcer / interdire l'assistant
  -y, --yes                 répondre oui aux questions d'installation
  --check-deps              vérifier/installer les dépendances puis quitter
  --log FICHIER             journal (défaut : <sortie>/generic-video-downloader.log)
  --verbose                 journal détaillé sur stderr (mode plain)
  --no-color                désactiver les couleurs (ou variable NO_COLOR)
```

### Codes de sortie

| Code | Signification |
|---|---|
| 0 | tout a réussi (ou déjà présent) |
| 1 | au moins une vidéo a échoué |
| 2 | dépendance obligatoire manquante |
| 3 | erreur d'usage (aucune URL, fichier illisible…) |
| 130 | annulé par l'utilisateur |

## Sites pris en charge

`generic-video-downloader --sites` affiche la liste à jour. En résumé :

| Catégorie | Sites |
|---|---|
| Généralistes | YouTube, Dailymotion, Vimeo, Rumble, Odysee, Twitch, Kick, Facebook Watch, TikTok, Instagram Reels, X (Twitter) |
| Alternatives et indépendantes | BitChute, Brighteon, Free Speech TV, Internet Archive, Thinkific |
| Décentralisées et open source | PeerTube (**toute instance**), Owncast (démo), GNU MediaGoblin, Funkwhale, Livepeer, IPFS (**toute passerelle**) |
| Documentaires et éducatif | ARTE, TED, Curiosity Stream, Nebula, France.tv |
| Replay TV France | France 24, TF1+, M6+, LCP, Public Sénat, LCI, BFMTV, CNEWS, TV5MONDE, RTBF Auvio |
| Chaînes internationales | BBC / BBC iPlayer, Deutsche Welle, RTÉ Player, PBS, CBC Gem, Al Jazeera, Euronews, NHK World, TRT World, CGTN, ABC News, CBS News, NBC News |
| Documentaires, enquêtes et reportages | Ushuaïa TV, National Geographic, Discovery, History, Science & Vie, Le Monde, Brut, Konbini, Mediapart, Blast, Thinkerview, Élucid |
| Archives et plateformes publiques | INA, CNC, Open Culture, Canal-U |

* **Logiciels auto-hébergés** (Owncast, MediaGoblin, Funkwhale, PeerTube sur une adresse
  inhabituelle) : `generic-video-downloader --allow-domain tv.exemple.org https://tv.exemple.org/…`.
* Une page d'accueil, une chaîne ou une playlist n'est pas une vidéo : le lien est ignoré.
* Le téléchargement passe par **yt-dlp** : extracteur dédié pour la plupart des sites,
  extracteur générique (lecteur intégré à la page) pour les autres. Si un site change, mettre
  yt-dlp à jour suffit en général.
* **Limites** : les contenus protégés par **DRM** (souvent TF1+, M6+, BBC iPlayer, CBC Gem,
  Curiosity Stream…) et les replays **géobloqués** hors de leur pays échouent sans nouvelle
  tentative ; les contenus réservés aux abonnés (Nebula, Mediapart, Thinkific…) demandent un compte.
  NewPipe, cité dans certaines listes, est une application Android et non un site.

## Fichiers produits

Par défaut, les fichiers vont dans votre dossier **Téléchargements**, dans la langue du bureau
(`XDG_DOWNLOAD_DIR` de `~/.config/user-dirs.dirs` : `~/Téléchargements`, `~/Descargas`…, sinon
`~/Downloads`). Option `-o`, ligne *Dossier* de l'assistant ou champ *Dossier* des fenêtres pour en changer.

```
~/Téléchargements/      # ou ~/Downloads, selon la langue de la session
├── Pharrell Williams - Happy (Official Video).mp3
├── Tom Rosenthal Go Solo (Lyric Video).mp4
├── .generic-video-downloader-archive.json   # vidéos déjà faites → relancer ne retélécharge rien
├── .generic-video-downloader-tmp/           # fichiers temporaires (supprimés en cas de succès)
└── generic-video-downloader.log             # journal détaillé (sorties yt-dlp et ffmpeg)
```

Les noms de fichiers reprennent le titre de la vidéo, sans les caractères interdits.
Si deux vidéos ont le même titre, l'identifiant est ajouté : `Titre [dQw4w9WgXcQ].mp3`
(YouTube) ou `Titre [arte-1a2b3c4d5e6f].mp3` (autres sites : site + empreinte de l'URL).

Une archive `.ytgrab-archive.json` créée avant le renommage (version 3) est relue
automatiquement, puis enregistrée sous le nouveau nom : rien n'est retéléchargé.

## Architecture

```
youtube-grabber/
├── install.sh              # installation + génération des liens symboliques
├── generic_video_downloader_launcher.py      # vrai point d'entrée
├── generic-video-downloader.py         ─┐
├── generic-video-downloader-ncurses.py  ├─ liens symboliques → generic_video_downloader_launcher.py (le nom choisit l'interface)
├── generic-video-downloader-qt.py       │
├── generic-video-downloader-gtk.py     ─┘
├── generic_video_downloader/
│   ├── core.py             # moteur, dépendances, ncurses, texte, contrôleur graphique
│   ├── ui_qt.py            # fenêtre Qt (importée seulement pour generic-video-downloader-qt)
│   └── ui_gtk.py           # fenêtre GTK 4 (importée seulement pour generic-video-downloader-gtk)
├── tests/                  # pytest : unitaires, conversion réelle, bout en bout, fenêtres Qt/GTK
└── docs/                   # ARCHITECTURE.md, DEVELOPPEMENT.md, captures
```

| Composant | Pattern | Rôle |
|---|---|---|
| `backend_from_program` | — | nom d'appel (`generic-video-downloader-qt.py`…) → interface |
| `DependencyManager`, `PythonPackage`, `SystemBinary`, `ImportProbe`… | Strategy | vérification et installation des dépendances, relance dans le bon venv |
| `AudioFormat`, `VideoFormat` | Strategy | profils d'encodage (codec, conteneur, copie sans réencodage) |
| `Downloader` | Adapter | encapsule l'API Python de yt-dlp (hooks de progression, annulation) |
| `Transcoder` | — | ffmpeg avec progression réelle (`-progress pipe:1`), écriture atomique |
| `PlanStep → ResolveStep → DownloadStep → ConvertStep → FinalizeStep` | Chain / Pipeline | traitement d'une vidéo |
| `TrackPipeline` | Template | nouvelles tentatives avec backoff, hook `before_retry`, état final |
| `JobManager` | — | pool de threads, annulation coopérative (`threading.Event`) |
| `TrackStore` + `EventBus` | Observer | état partagé thread-safe, notifications aux vues |
| `Archive` | Repository | mémorise les fichiers produits (JSON, écriture atomique) |
| `Session` | — | un lot : configuration + état + gestionnaire de tâches |
| `GuiController` | MVC (contrôleur) | logique commune aux fenêtres Qt et GTK |
| `CursesWizard` / `TextWizard`, `CursesView` / `PlainView` | Strategy + Factory | interfaces terminal |
| `ui_qt.MainWindow` / `ui_gtk.MainWindow` | MVC (vues) | interfaces graphiques, rafraîchies par minuterie |
| `Application` | Facade | orchestre le tout |

Ajouter un format se résume à une entrée dans `AUDIO_FORMATS` ou `VIDEO_FORMATS` :
l'assistant, les fenêtres, les options CLI et la conversion le prennent en compte automatiquement.

## Dépannage

| Symptôme | Solution |
|---|---|
| `HTTP Error 403` / `Sign in to confirm you're not a bot` | mettre à jour yt-dlp (`pip install -U "yt-dlp[default,curl-cffi]"` dans le venv), installer `deno` |
| `Requested format is not available` | choisir une autre qualité vidéo, ou `-q best` |
| `impersonate target … not available` (Dailymotion, Vimeo…) | `curl_cffi` manquant : relancer `generic-video-downloader --check-deps` ou `./install.sh` |
| `This format is DRM protected` | vidéo chiffrée (certaines vidéos Vimeo, TF1+, M6+…) : yt-dlp ne la télécharge pas, aucun contournement |
| Caractères bizarres dans l'interface | utiliser un terminal UTF-8 (`locale` doit afficher `UTF-8`) |
| La fenêtre est trop petite | 70×10 minimum pour le tableau de bord, 60×20 pour l'assistant |
| Qt : `libGL.so.1: cannot open shared object file` | Python qui ne voit pas les bibliothèques système (linuxbrew…) : `generic-video-downloader-qt` bascule seul sur `.venv-system` ; sinon `sudo apt install libgl1 libegl1` |
| Qt : `Could not load the Qt platform plugin "xcb"` | `sudo apt install libxcb-cursor0` |
| GTK : `No module named 'gi'` | `sudo apt install python3-gi gir1.2-gtk-4.0`, puis relancer `generic-video-downloader-gtk` |
| `generic-video-downloader-qt` / `generic-video-downloader-gtk` sans écran (SSH…) | bascule automatique sur l'interface terminal |
| Plus de détails | lire `<sortie>/generic-video-downloader.log` |

## Documentation développeur

* [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — conception, cycle de vie, concurrence, ajout de formats
* [docs/DEVELOPPEMENT.md](docs/DEVELOPPEMENT.md) — environnement, tests (`pytest`), conventions
* [CHANGELOG.md](CHANGELOG.md)

Tests : `.venv-system/bin/python -m pytest` (toutes interfaces) ou `.venv/bin/python -m pytest`

## Mentions légales

Ne téléchargez que des contenus pour lesquels vous avez les droits nécessaires
(vos propres vidéos, licences libres, usage privé autorisé par la loi de votre pays),
dans le respect des conditions d'utilisation de chaque site. L'outil ne contourne ni les DRM
ni les restrictions géographiques.
