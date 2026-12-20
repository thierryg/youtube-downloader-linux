#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
generic-video-downloader — Téléchargeur vidéo (YouTube, Dailymotion, Vimeo, PeerTube, replays TV…), audio et/ou vidéo :
interfaces ncurses (défaut), Qt et GTK.

L'interface est choisie d'après le nom d'appel : generic-video-downloader.py / generic-video-downloader-ncurses.py → ncurses,
generic-video-downloader-qt.py → Qt (PySide6), generic-video-downloader-gtk.py → GTK 4 (PyGObject). --ui force un choix.

Fonctionnalités
---------------
* Assistant de démarrage simple (flèches ↑↓←→ + Entrée) : audio, vidéo ou les
  deux, format de sortie, qualité, dossier, nombre de téléchargements parallèles.
* Formats audio : MP3, M4A (AAC), Opus, Ogg Vorbis, FLAC, WAV.
  Formats vidéo : MP4, MKV, WebM — qualité Max / 2160p / 1440p / 1080p / 720p / 480p / 360p.
* Vérification des dépendances au démarrage (yt-dlp, curl_cffi, ffmpeg, ffprobe, runtime JS)
  avec proposition d'installation (pip, venv local, gestionnaire de paquets).
* Interface plein écran : une ligne par vidéo, jauges « téléchargement » et
  « conversion », jauge globale, vitesse, ETA, détail des erreurs.
* Mode texte colorisé (``--ui plain``) pour les terminaux non interactifs.
* Téléchargements parallèles, nouvelles tentatives avec backoff exponentiel,
  annulation propre (q / Ctrl+C), écriture atomique des fichiers.
* Tags (titre, artiste, date, URL) et pochette (MP3 / M4A / FLAC).
* Sites autorisés : YouTube et 65 autres plateformes (``SITES`` / ``--sites``), instances PeerTube,
  passerelles IPFS et domaines ajoutés par ``--allow-domain``.
* Dédoublonnage des URLs (watch, youtu.be, shorts, playlist&index, paramètres utm_*…) et archive
  des fichiers déjà produits : relancer le script ne refait rien d'inutile.

Design patterns
---------------
* Observer         : ``EventBus`` diffuse les changements d'état des pistes.
* Strategy         : ``AudioFormat`` / ``VideoFormat`` (profils d'encodage),
                     ``View`` (``CursesView`` / ``PlainView``), assistants de réglage.
* Factory          : ``create_view`` / ``create_wizard``.
* Pipeline (Chain) : ``TrackPipeline`` enchaîne des ``Step``.
* Repository       : ``Archive`` mémorise les fichiers produits.
* Facade           : ``Application`` orchestre l'ensemble.
"""
from __future__ import annotations

import argparse
import base64
import copy
import functools
import hashlib
import importlib
import importlib.metadata
import importlib.util
import json
import locale
import logging
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata
from abc import ABC, abstractmethod
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from datetime import date
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Iterable, Optional
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

__version__ = "4.0.0"
APP_NAME = "generic-video-downloader"

# Racine du projet (le paquet generic_video_downloader/ est dans le dossier du lanceur).
SCRIPT_DIR = Path(__file__).resolve().parent.parent
REQUIREMENTS_FILE = SCRIPT_DIR / "requirements.txt"
REQUIREMENTS_QT = SCRIPT_DIR / "requirements-qt.txt"
VENV_DIR = SCRIPT_DIR / ".venv"
VENV_SYS_DIR = SCRIPT_DIR / ".venv-system"   # Python de la distribution (GTK, Qt si besoin)
DEFAULT_LINKS_FILE = "links.txt"


def default_download_dir() -> Path:
    """Dossier « Téléchargements » de l'utilisateur, dans la langue de sa session.

    Sous Linux/BSD : ``XDG_DOWNLOAD_DIR`` (environnement, puis ``~/.config/user-dirs.dirs``,
    tenu à jour par xdg-user-dirs : ``~/Téléchargements``, ``~/Descargas``…). Ailleurs, ou à
    défaut : ``~/Downloads`` (nom réel sous macOS et Windows, seul l'affichage y est traduit).
    """
    home = Path.home()
    value = os.environ.get("XDG_DOWNLOAD_DIR")
    if not value and os.name == "posix" and sys.platform != "darwin":
        cfg = Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config") / "user-dirs.dirs"
        try:
            for line in cfg.read_text(encoding="utf-8").splitlines():
                m = re.match(r'\s*XDG_DOWNLOAD_DIR\s*=\s*"(.*)"\s*$', line)
                if m:
                    value = m.group(1)
        except OSError:
            pass
    if value:
        path = Path(os.path.expandvars(value.replace("$HOME", str(home)))).expanduser()
        if path.is_absolute() and path != home:   # xdg-user-dirs désactive un dossier en le faisant pointer sur $HOME
            return path
    return home / "Downloads"


DEFAULT_OUTPUT = default_download_dir()
REEXEC_ENV = "GVD_REEXEC"
VERIFIED_ENV = "GVD_VERIFIED"   # « ui:python » déjà validé avant une relance
YTDLP_MAX_AGE_DAYS = 60

EXIT_OK, EXIT_PARTIAL, EXIT_DEPS, EXIT_USAGE, EXIT_CANCELLED = 0, 1, 2, 3, 130

log = logging.getLogger(APP_NAME)


# ═════════════════════════════════════════════════════════════════════════════
#  Colorisation console (ANSI)
# ═════════════════════════════════════════════════════════════════════════════
class Ansi:
    """Façade de colorisation ANSI, désactivée si NO_COLOR, sortie redirigée ou TERM=dumb."""

    CODES = {
        "reset": "0", "bold": "1", "dim": "2", "underline": "4",
        "red": "31", "green": "32", "yellow": "33", "blue": "34",
        "magenta": "35", "cyan": "36", "white": "37", "grey": "90",
    }
    enabled: bool = (sys.stdout.isatty() and "NO_COLOR" not in os.environ
                     and os.environ.get("TERM", "") != "dumb")

    @classmethod
    def c(cls, text: str, *styles: str) -> str:
        if not cls.enabled or not styles:
            return text
        return f"\033[{';'.join(cls.CODES[s] for s in styles)}m{text}\033[0m"


def say(msg: str = "") -> None:
    print(msg, flush=True)


def info(msg: str) -> None:
    say(f"{Ansi.c('ℹ', 'cyan', 'bold')} {msg}")


def success(msg: str) -> None:
    say(f"{Ansi.c('✔', 'green', 'bold')} {msg}")


def warn(msg: str) -> None:
    say(f"{Ansi.c('⚠', 'yellow', 'bold')} {Ansi.c(msg, 'yellow')}")


def error(msg: str) -> None:
    print(f"{Ansi.c('✖', 'red', 'bold')} {Ansi.c(msg, 'red')}", file=sys.stderr, flush=True)


def banner() -> None:
    line = "═" * 60
    say(Ansi.c(line, "magenta"))
    say(Ansi.c(f"  ♫  {APP_NAME} v{__version__}  —  vidéos web → audio / vidéo", "bold", "magenta"))
    say(Ansi.c(line, "magenta"))


class ColorFormatter(logging.Formatter):
    STYLES = {logging.DEBUG: ("grey",), logging.INFO: ("cyan",), logging.WARNING: ("yellow",),
              logging.ERROR: ("red",), logging.CRITICAL: ("red", "bold")}

    def format(self, record: logging.LogRecord) -> str:
        return Ansi.c(super().format(record), *self.STYLES.get(record.levelno, ()))


def setup_logging(log_file: Optional[Path], verbose: bool) -> None:
    log.setLevel(logging.DEBUG)
    log.handlers.clear()
    log.propagate = False
    if log_file is not None:
        log_file.parent.mkdir(parents=True, exist_ok=True)
        fh = logging.FileHandler(log_file, encoding="utf-8")
        fh.setFormatter(logging.Formatter("%(asctime)s %(levelname)-8s [%(threadName)s] %(message)s"))
        log.addHandler(fh)
    if verbose:
        ch = logging.StreamHandler(sys.stderr)
        ch.setFormatter(ColorFormatter("%(levelname)s %(message)s"))
        log.addHandler(ch)
    if not log.handlers:
        log.addHandler(logging.NullHandler())


# ═════════════════════════════════════════════════════════════════════════════
#  Exceptions
# ═════════════════════════════════════════════════════════════════════════════
class VideoDownloaderError(Exception):
    """Erreur de base de l'application."""


class DependencyError(VideoDownloaderError):
    """Dépendance obligatoire absente."""


class CancelledByUser(VideoDownloaderError):
    """Annulation demandée."""


class NonRetryableError(VideoDownloaderError):
    """Erreur définitive (vidéo privée, supprimée…)."""


class ConversionError(VideoDownloaderError):
    """Échec ffmpeg."""


class SkipTrack(Exception):
    """Tous les fichiers demandés existent déjà."""

    def __init__(self, reason: str, paths: list[Path]):
        super().__init__(reason)
        self.paths = paths


# ═════════════════════════════════════════════════════════════════════════════
#  Profils de sortie (Strategy)
# ═════════════════════════════════════════════════════════════════════════════
@dataclass(frozen=True)
class AudioFormat:
    key: str
    label: str
    ext: str
    muxer: str
    codec: str                    # encodeur ffmpeg
    copy_codecs: tuple[str, ...]  # codecs sources copiables sans réencodage
    lossless: bool = False
    cover: bool = False
    extra: tuple[str, ...] = ()

    def codec_args(self, bitrate: str, src_codec: Optional[str]) -> list[str]:
        if src_codec in self.copy_codecs:
            return ["-c:a", "copy"]
        if self.lossless:
            return ["-c:a", self.codec]
        if bitrate.upper() == "V0":
            return ["-c:a", self.codec, "-q:a", "0"] if self.codec == "libmp3lame" else \
                   ["-c:a", self.codec, "-b:a", "256k"]
        return ["-c:a", self.codec, "-b:a", f"{bitrate}k"]


AUDIO_FORMATS: dict[str, AudioFormat] = {f.key: f for f in (
    AudioFormat("mp3", "MP3 — compatible partout", "mp3", "mp3", "libmp3lame", (), cover=True,
                extra=("-id3v2_version", "3", "-write_id3v1", "1")),
    AudioFormat("m4a", "M4A (AAC) — Apple / smartphones", "m4a", "ipod", "aac", ("aac",), cover=True,
                extra=("-movflags", "+faststart")),
    AudioFormat("opus", "Opus — le plus compact", "opus", "opus", "libopus", ("opus",)),
    AudioFormat("ogg", "Ogg Vorbis — libre", "ogg", "ogg", "libvorbis", ("vorbis",)),
    AudioFormat("flac", "FLAC — sans perte", "flac", "flac", "flac", ("flac",), lossless=True, cover=True),
    AudioFormat("wav", "WAV — non compressé", "wav", "wav", "pcm_s16le", (), lossless=True),
)}


@dataclass(frozen=True)
class VideoFormat:
    key: str
    label: str
    ext: str
    muxer: str
    prefer: str                              # filtre yt-dlp pour éviter un réencodage
    video_copy: Optional[tuple[str, ...]]    # None = tout est copiable
    audio_copy: Optional[tuple[str, ...]]
    audio_fallback: tuple[str, ...]
    video_fallback: tuple[str, ...]
    extra: tuple[str, ...] = ()


VIDEO_FORMATS: dict[str, VideoFormat] = {f.key: f for f in (
    VideoFormat("mp4", "MP4 — compatible partout", "mp4", "mp4", "[vcodec^=avc1]",
                ("h264", "hevc", "av1"), ("aac", "mp3"),
                ("-c:a", "aac", "-b:a", "192k"),
                ("-c:v", "libx264", "-preset", "veryfast", "-crf", "20"),
                ("-movflags", "+faststart")),
    VideoFormat("mkv", "MKV — meilleure qualité, tout codec", "mkv", "matroska", "",
                None, None, ("-c:a", "copy"), ("-c:v", "copy")),
    VideoFormat("webm", "WebM — format web libre", "webm", "webm", "[ext=webm]",
                ("vp8", "vp9", "av1"), ("opus", "vorbis"),
                ("-c:a", "libopus", "-b:a", "160k"),
                ("-c:v", "libvpx-vp9", "-deadline", "realtime", "-cpu-used", "8", "-b:v", "0", "-crf", "32")),
)}

VIDEO_QUALITIES = ["best", "2160", "1440", "1080", "720", "480", "360"]
AUDIO_BITRATES = ["128", "160", "192", "256", "320", "V0"]
MODES = {"audio": "Audio seulement (musique)", "video": "Vidéo (avec le son)",
         "both": "Vidéo + fichier audio séparé"}


def quality_label(q: str) -> str:
    return "Maximale disponible" if q == "best" else f"{q}p maximum"


def bitrate_label(b: str) -> str:
    return "VBR qualité max (V0)" if b.upper() == "V0" else f"{b} kb/s"


# ═════════════════════════════════════════════════════════════════════════════
#  Configuration
# ═════════════════════════════════════════════════════════════════════════════
@dataclass
class Settings:
    """Réglages modifiables (assistant / ligne de commande)."""
    mode: str = "audio"
    audio_format: str = "mp3"
    audio_bitrate: str = "192"
    video_format: str = "mp4"
    video_quality: str = "1080"
    output_dir: Path = DEFAULT_OUTPUT
    jobs: int = 3

    @property
    def want_audio(self) -> bool:
        return self.mode in ("audio", "both")

    @property
    def want_video(self) -> bool:
        return self.mode in ("video", "both")

    def describe(self) -> str:
        parts = []
        if self.want_video:
            parts.append(f"vidéo {self.video_format.upper()} {quality_label(self.video_quality)}")
        if self.want_audio:
            af = AUDIO_FORMATS[self.audio_format]
            q = "" if af.lossless else f" {bitrate_label(self.audio_bitrate)}"
            parts.append(f"audio {af.ext.upper()}{q}")
        return " + ".join(parts)


@dataclass(frozen=True)
class Config:
    settings: Settings
    output_dir: Path
    tmp_dir: Path
    embed_cover: bool
    retries: int
    force: bool

    @property
    def audio(self) -> AudioFormat:
        return AUDIO_FORMATS[self.settings.audio_format]

    @property
    def video(self) -> VideoFormat:
        return VIDEO_FORMATS[self.settings.video_format]


# ═════════════════════════════════════════════════════════════════════════════
#  Interaction utilisateur
# ═════════════════════════════════════════════════════════════════════════════
class Prompter:
    """Questions oui/non respectant --yes et l'absence de terminal."""

    def __init__(self, assume_yes: bool):
        self.assume_yes = assume_yes
        self.interactive = sys.stdin.isatty()

    def confirm(self, question: str, default: bool = True) -> bool:
        hint = "[O/n]" if default else "[o/N]"
        q = f"{Ansi.c('?', 'magenta', 'bold')} {question} {hint}"
        if self.assume_yes:
            say(f"{q} {Ansi.c('oui (--yes)', 'green')}")
            return True
        if not self.interactive:
            say(f"{q} {Ansi.c('non (pas de terminal interactif — utilisez --yes)', 'yellow')}")
            return False
        while True:
            try:
                ans = input(q + " ").strip().lower()
            except EOFError:
                return False
            if not ans:
                return default
            if ans in ("o", "oui", "y", "yes"):
                return True
            if ans in ("n", "non", "no"):
                return False
            warn("Répondez par o (oui) ou n (non).")


# ═════════════════════════════════════════════════════════════════════════════
#  Dépendances
# ═════════════════════════════════════════════════════════════════════════════
GTK_PROBE = ("import gi; gi.require_version('Gtk', '4.0'); "
             "from gi.repository import Gtk")
QT_PROBE = "from PySide6 import QtWidgets"


class Dependency(ABC):
    def __init__(self, name: str, description: str, required: bool = True):
        self.name, self.description, self.required = name, description, required

    @abstractmethod
    def is_available(self) -> bool: ...

    @abstractmethod
    def version(self) -> str: ...


class PythonPackage(Dependency):
    def __init__(self, name: str, module: str, dist: str, requirements: Path, description: str):
        super().__init__(name, description)
        self.module, self.dist, self.requirements = module, dist, requirements

    def is_available(self) -> bool:
        importlib.invalidate_caches()
        try:
            return importlib.util.find_spec(self.module) is not None
        except (ImportError, ValueError):
            return False

    def version(self) -> str:
        try:
            return importlib.metadata.version(self.dist)
        except importlib.metadata.PackageNotFoundError:
            return "?"


class GtkBinding(Dependency):
    """PyGObject + GTK 4 (paquets système : non installables proprement via pip)."""

    def __init__(self) -> None:
        super().__init__("GTK 4", "interface graphique GTK (PyGObject)")

    def is_available(self) -> bool:
        try:
            import gi
            gi.require_version("Gtk", "4.0")
            from gi.repository import Gtk  # noqa: F401
            return True
        except (ImportError, ValueError):
            return False

    def version(self) -> str:
        try:
            from gi.repository import Gtk
            return f"{Gtk.get_major_version()}.{Gtk.get_minor_version()}.{Gtk.get_micro_version()}"
        except Exception:  # noqa: BLE001
            return "?"


class ImportProbe(Dependency):
    """Vérifie qu'un module se CHARGE vraiment (bibliothèques natives comprises), dans un sous-processus."""

    def __init__(self, name: str, code: str, description: str):
        super().__init__(name, description)
        self.code = code
        self.error = ""
        self._ok: Optional[bool] = None     # résultat mis en cache (charger Qt coûte ~1 s)

    def is_available(self) -> bool:
        if self._ok is None:
            verified = os.environ.get(VERIFIED_ENV, "")
            self._ok = verified == f"qt:{sys.executable}" or self._run()
        return self._ok

    def _run(self) -> bool:
        try:
            r = subprocess.run([sys.executable, "-c", self.code], capture_output=True, text=True, timeout=120)
        except (OSError, subprocess.SubprocessError) as exc:
            self.error = str(exc)
            return False
        lines = (r.stderr or "").strip().splitlines()
        self.error = lines[-1] if lines else ""
        return r.returncode == 0

    def version(self) -> str:
        return "OK" if self.is_available() else (self.error or "échec")


class SystemBinary(Dependency):
    def __init__(self, name: str, binaries: Iterable[str], description: str,
                 packages: dict[str, str], required: bool = True, hint: str = ""):
        super().__init__(name, description, required)
        self.binaries, self.packages, self.hint = list(binaries), packages, hint

    def path(self) -> Optional[str]:
        return next((p for p in map(shutil.which, self.binaries) if p), None)

    def is_available(self) -> bool:
        return self.path() is not None

    def version(self) -> str:
        p = self.path()
        if not p:
            return "absent"
        for flag in ("-version", "--version"):
            try:
                r = subprocess.run([p, flag], capture_output=True, text=True, timeout=10)
                lines = (r.stdout or r.stderr).strip().splitlines()
                if r.returncode == 0 and lines:
                    return f"{Path(p).name}: {lines[0][:50]}"
            except (OSError, subprocess.SubprocessError):
                continue
        return "?"


class SystemLibrary(SystemBinary):
    """Bibliothèque partagée détectée via ldconfig (ex. libxcb-cursor pour Qt ≥ 6.5)."""

    def __init__(self, name: str, soname: str, description: str, packages: dict[str, str]):
        super().__init__(name, [], description, packages)
        self.soname = soname

    def is_available(self) -> bool:
        try:
            out = subprocess.run(["ldconfig", "-p"], capture_output=True, text=True, timeout=20).stdout
        except (OSError, subprocess.SubprocessError):
            return True  # impossible de vérifier : on laisse Qt se prononcer
        return self.soname in out

    def version(self) -> str:
        return self.soname if self.is_available() else "absent"


def has_display() -> bool:
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


class DependencyManager:
    """Vérifie les dépendances (selon l'interface choisie) et propose de les installer."""

    PACKAGE_MANAGERS = [
        ("apt-get", ["apt-get", "install", "-y"]), ("dnf", ["dnf", "install", "-y"]),
        ("pacman", ["pacman", "-S", "--noconfirm", "--needed"]), ("zypper", ["zypper", "install", "-y"]),
        ("brew", ["brew", "install"]),
    ]
    FFMPEG_PKGS = {pm: "ffmpeg" for pm in ("apt-get", "dnf", "pacman", "zypper", "brew")}
    VLC_PKGS = {"apt-get": "vlc", "dnf": "vlc", "pacman": "vlc", "zypper": "vlc", "brew": "--cask vlc"}
    GTK_PKGS = {"apt-get": "python3-gi gir1.2-gtk-4.0 python3-venv",
                "dnf": "python3-gobject gtk4", "pacman": "python-gobject gtk4",
                "zypper": "python3-gobject typelib-1_0-Gtk-4_0"}
    QT_LIBS = {"apt-get": "libgl1 libegl1 libxkbcommon-x11-0 libxcb-cursor0 libfontconfig1 libdbus-1-3",
               "dnf": "mesa-libGL mesa-libEGL libxkbcommon-x11 xcb-util-cursor fontconfig dbus-libs",
               "pacman": "libglvnd libxkbcommon-x11 xcb-util-cursor fontconfig dbus",
               "zypper": "Mesa-libGL1 Mesa-libEGL1 libxkbcommon-x11-0 libxcb-cursor0 fontconfig libdbus-1-3"}

    def __init__(self, prompter: Prompter, ui: str = "curses", install_optional: bool = False):
        self.prompter = prompter
        self.ui = ui
        self.install_optional = install_optional   # --check-deps (install.sh) : proposer aussi VLC
        self.ytdlp = PythonPackage("yt-dlp", "yt_dlp", "yt-dlp", REQUIREMENTS_FILE,
                                   "extraction / téléchargement des vidéos")
        self.curl_cffi = PythonPackage("curl_cffi", "curl_cffi", "curl_cffi", REQUIREMENTS_FILE,
                                       "imitation de navigateur (Dailymotion, Vimeo…)")
        self.pyside = PythonPackage("PySide6", "PySide6", "PySide6-Essentials", REQUIREMENTS_QT,
                                    "interface graphique Qt")
        self.gtk = GtkBinding()
        self.qt_load = ImportProbe("Qt (chargement)", QT_PROBE, "PySide6 + bibliothèques système")
        self.ffmpeg = SystemBinary("ffmpeg", ["ffmpeg"], "conversion audio / vidéo", self.FFMPEG_PKGS)
        self.ffprobe = SystemBinary("ffprobe", ["ffprobe"], "analyse des médias (fourni avec ffmpeg)",
                                    self.FFMPEG_PKGS)
        self.xcb_cursor = SystemLibrary("libxcb-cursor", "libxcb-cursor.so.0", "requis par Qt ≥ 6.5 sous X11",
                                        {"apt-get": "libxcb-cursor0", "dnf": "xcb-util-cursor",
                                         "pacman": "xcb-util-cursor", "zypper": "libxcb-cursor0"})
        self.jsruntime = SystemBinary("runtime JS", ["deno", "node", "bun"],
                                      "déchiffrement YouTube (recommandé)", {}, required=False,
                                      hint="https://docs.deno.com/runtime/getting_started/installation/")
        self.vlc = SystemBinary("vlc", ["vlc"], "lecture des fichiers (« Lire avec VLC »)", self.VLC_PKGS,
                                required=False, hint="sudo apt install vlc (ou snap / Flatpak org.videolan.VLC)")

    @property
    def python_packages(self) -> list[PythonPackage]:
        return [self.ytdlp, self.curl_cffi] + ([self.pyside] if self.ui == "qt" else [])

    @property
    def all(self) -> list[Dependency]:
        deps: list[Dependency] = list(self.python_packages)
        if self.ui == "qt" and self.pyside.is_available():
            deps.append(self.qt_load)
        if self.ui == "gtk":
            deps.append(self.gtk)
        deps += [self.ffmpeg, self.ffprobe]
        if self.ui == "qt" and os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"):
            deps.append(self.xcb_cursor)
        deps += [self.jsruntime, self.vlc]
        return deps

    def report(self) -> None:
        say(Ansi.c(f"Vérification des dépendances (interface : {self.ui}) :", "bold"))
        for dep in self.all:
            ok = dep.is_available()
            mark = (Ansi.c("✔", "green", "bold") if ok else
                    Ansi.c("✖", "red", "bold") if dep.required else Ansi.c("•", "yellow", "bold"))
            ver = dep.version() if ok else ("absent" if dep.required else "absent (optionnel)")
            if isinstance(dep, ImportProbe) and not ok:
                ver = dep.error or "échec"
            say(f"  {mark} {dep.name:<15} {ver:<42.42} {Ansi.c(dep.description, 'grey')}")

    def ensure(self) -> None:
        self._fast_path_system_venv()
        self.report()
        if self.ui == "gtk":
            self._ensure_gtk()        # peut relancer le script dans .venv-system
        self._ensure_python()          # peut relancer le script dans .venv
        if self.ui == "qt":
            self._ensure_qt()         # PySide6 installé mais non chargeable → .venv-system
        self._ensure_binaries()
        self._check_freshness()

    # ── Relance dans un autre interpréteur ──
    @staticmethod
    def _in_venv(venv: Path) -> bool:
        try:
            return Path(sys.prefix).resolve() == venv.resolve()
        except OSError:
            return False

    @staticmethod
    def _probe(python: Path, code: str) -> bool:
        try:
            return subprocess.run([str(python), "-c", code], capture_output=True, timeout=60).returncode == 0
        except (OSError, subprocess.SubprocessError):
            return False

    @staticmethod
    def _reexec(python: Path) -> None:
        depth = int(os.environ.get(REEXEC_ENV, "0") or 0)
        if depth >= 3:
            raise DependencyError("Boucle de relance détectée : l'environnement virtuel est incomplet.")
        os.environ[REEXEC_ENV] = str(depth + 1)
        # (chemins absolus NON résolus : bin/python3 d'un venv est un lien vers /usr/bin/python3)
        if Path(os.path.abspath(python)).is_relative_to(Path(os.path.abspath(VENV_SYS_DIR))):
            # .venv-system voit les paquets système (gi) mais pas ~/.local : environnement reproductible.
            os.environ["PYTHONNOUSERSITE"] = "1"
        sys.stdout.flush()
        sys.stderr.flush()
        # On garde le chemin d'appel NON résolu : le nom du lien symbolique choisit l'interface.
        script = os.path.abspath(sys.argv[0])
        os.execv(str(python), [str(python), script, *sys.argv[1:]])

    # ── Paquets Python (pip / venv) ──
    def _ensure_python(self) -> None:
        missing = [p for p in self.python_packages if not p.is_available()]
        if not missing:
            return
        names = ", ".join(p.name for p in missing)
        venv_py = VENV_DIR / "bin" / "python3"
        code = "import importlib.util as u; " + "; ".join(
            f"assert u.find_spec({p.module!r})" for p in self.python_packages)   # sans importer (rapide)
        if (self.ui != "gtk" and venv_py.exists() and not self._in_venv(VENV_DIR)
                and not self._in_venv(VENV_SYS_DIR) and self._probe(venv_py, code)):
            info(f"Bascule sur l'environnement virtuel {VENV_DIR}")
            self._reexec(venv_py)
        if not self.prompter.confirm(f"Paquets Python absents : {names}. Les installer via pip ?"):
            raise DependencyError(f"Requis : {names} — pip install " +
                                  " ".join(f"-r {p.requirements.name}" for p in missing))
        ok, out = self._pip_install(sys.executable, missing)
        if ok and all(p.is_available() for p in missing):
            success(f"{names} installé(s).")
            return
        if self.ui == "gtk" or self._in_venv(VENV_DIR) or self._in_venv(VENV_SYS_DIR):
            raise DependencyError(f"Installation de {names} impossible :\n{out[-1500:]}")
        warn("pip refuse d'installer dans le Python système (PEP 668) ou l'installation a échoué.")
        if not self.prompter.confirm(f"Créer l'environnement virtuel local « {VENV_DIR.name} » et y installer {names} ?"):
            raise DependencyError(f"Installation de {names} impossible :\n{out[-1500:]}")
        if not venv_py.exists():
            self._create_venv(Path(sys.executable), VENV_DIR, system_site=False)
        ok, out = self._pip_install(str(venv_py), self.python_packages)
        if not ok:
            raise DependencyError(f"Échec de l'installation dans le venv :\n{out[-1500:]}")
        success("Dépendances installées — relance automatique…")
        self._reexec(venv_py)

    def _pip_install(self, python: str, packages: list[PythonPackage]) -> tuple[bool, str]:
        target: list[str] = []
        for p in packages:
            target += ["-r", str(p.requirements)] if p.requirements.exists() else [p.dist]
        cmd = [python, "-m", "pip", "install", "--upgrade", *target]
        info("Exécution : " + Ansi.c(" ".join(cmd), "grey"))
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=1800)
        except (OSError, subprocess.SubprocessError) as exc:
            return False, str(exc)
        out = (r.stdout or "") + (r.stderr or "")
        log.debug("pip:\n%s", out)
        return r.returncode == 0, out

    @staticmethod
    def _create_venv(python: Path, target: Path, system_site: bool) -> Path:
        info(f"Création de {target} (Python : {python}) …")
        cmd = [str(python), "-m", "venv", *(["--system-site-packages"] if system_site else []), str(target)]
        r = subprocess.run(cmd, capture_output=True, text=True)
        py = target / "bin" / "python3"
        if r.returncode != 0 or not py.exists():
            shutil.rmtree(target, ignore_errors=True)
            raise DependencyError(f"Création du venv impossible : {(r.stderr or r.stdout).strip()[-400:]}\n"
                                  "Debian/Ubuntu : sudo apt install python3-venv")
        return py

    # ── Interfaces graphiques : repli sur le Python de la distribution ──
    # Certains Python (linuxbrew, pyenv, conda…) ne voient pas les bibliothèques système :
    # PyGObject y est introuvable et PySide6 ne trouve pas libGL. On crée alors UN venv
    # « .venv-system » basé sur /usr/bin/python3 (avec --system-site-packages pour gi).
    def _system_pythons(self, probe: str = "import sys; assert sys.version_info >= (3, 9)") -> list[Path]:
        current = Path(getattr(sys, "_base_executable", sys.executable)).resolve()
        seen, found = {current}, []
        for c in ("/usr/bin/python3", "/usr/local/bin/python3", "/bin/python3"):
            p = Path(c)
            if p.exists() and p.resolve() not in seen:
                seen.add(p.resolve())
                if self._probe(p, probe):
                    found.append(p)
        return found

    def _switch_to_system_venv(self, what: str, probe: str, packages: list[PythonPackage]) -> None:
        """Relance le script dans .venv-system (créé/complété si besoin) où `probe` réussit."""
        sys_py = VENV_SYS_DIR / "bin" / "python3"
        full_probe = probe + "; " + "; ".join(f"import {p.module}" for p in packages)
        if self._in_venv(VENV_SYS_DIR):
            raise DependencyError(f"{what} ne fonctionne pas non plus dans {VENV_SYS_DIR.name}.")
        if sys_py.exists() and self._probe(sys_py, full_probe):
            info(f"{what} indisponible avec ce Python : bascule sur {VENV_SYS_DIR}")
            self._reexec(sys_py)
        candidates = self._system_pythons(GTK_PROBE) or self._system_pythons()   # GTK de préférence
        if not candidates:
            raise DependencyError(f"{what} indisponible et aucun Python système utilisable n'a été trouvé.")
        base = candidates[0]
        if not sys_py.exists():
            if not self.prompter.confirm(f"Créer l'environnement « {VENV_SYS_DIR.name} » basé sur {base} "
                                         f"(accès aux bibliothèques système) pour {what} ?"):
                raise DependencyError(f"{what} indisponible avec {sys.executable}.")
            self._create_venv(base, VENV_SYS_DIR, system_site=True)
        missing = [p for p in packages if not self._probe(sys_py, f"import {p.module}")]
        if missing:
            ok, out = self._pip_install(str(sys_py), missing)
            if not ok:
                raise DependencyError(f"Échec de l'installation dans {VENV_SYS_DIR.name} :\n{out[-1500:]}")
        ok, err = self._probe_err(sys_py, probe)
        if not ok:
            raise DependencyError(f"{what} ne se charge pas dans {VENV_SYS_DIR.name} : {err}")
        success(f"{VENV_SYS_DIR.name} prêt — relance automatique…")
        self._reexec(sys_py)

    @staticmethod
    def _probe_err(python: Path, code: str) -> tuple[bool, str]:
        try:
            r = subprocess.run([str(python), "-c", code], capture_output=True, text=True, timeout=120)
        except (OSError, subprocess.SubprocessError) as exc:
            return False, str(exc)
        lines = (r.stderr or "").strip().splitlines()
        return r.returncode == 0, (lines[-1] if lines else f"code {r.returncode}")

    def _fast_path_system_venv(self) -> None:
        """Interface graphique + .venv-system déjà prêt : on y va directement (une seule relance)."""
        if self.ui not in ("qt", "gtk") or self._in_venv(VENV_SYS_DIR):
            return
        sys_py = VENV_SYS_DIR / "bin" / "python3"
        if not sys_py.exists():
            return
        if self.ui == "gtk" and self.gtk.is_available() and self.ytdlp.is_available():
            return
        probe = ((GTK_PROBE if self.ui == "gtk" else QT_PROBE)
                 + "; import importlib.util as u; assert u.find_spec('yt_dlp')")
        if self.ui == "qt" and self.pyside.is_available() and self.ytdlp.is_available() \
                and self._probe(Path(sys.executable), probe):
            return
        if self._probe(sys_py, probe):
            os.environ[VERIFIED_ENV] = f"{self.ui}:{sys_py}"   # inutile de refaire le test après relance
            self._reexec(sys_py)

    def _ensure_gtk(self) -> None:
        if self.gtk.is_available():
            return
        if not self._system_pythons(GTK_PROBE) and not (VENV_SYS_DIR / "bin" / "python3").exists():
            warn("Aucun Python système ne donne accès à GTK 4 (PyGObject).")
            self._install_system_packages("GTK 4 / PyGObject", self.GTK_PKGS)
            if not self._system_pythons(GTK_PROBE):
                raise DependencyError("GTK 4 reste introuvable après installation.")
        self._switch_to_system_venv("GTK 4", GTK_PROBE, [self.ytdlp])

    def _ensure_qt(self) -> None:
        if not self.pyside.is_available():
            return                       # _ensure_python installe PySide6 puis relance : on revient ici
        if self.qt_load.is_available():
            return
        warn(f"PySide6 est installé mais ne se charge pas avec {sys.executable} : {self.qt_load.error}")
        if self._system_pythons() or (VENV_SYS_DIR / "bin" / "python3").exists():
            self._switch_to_system_venv("Qt", QT_PROBE, [self.ytdlp, self.pyside])
        # Python système déjà utilisé : il manque des bibliothèques Qt
        self._install_system_packages("bibliothèques Qt", self.QT_LIBS)
        ok, err = self._probe_err(Path(sys.executable), QT_PROBE)
        if not ok:
            raise DependencyError(f"Qt ne se charge toujours pas : {err}")

    # ── Paquets système ──
    def _install_system_packages(self, what: str, packages: dict[str, str]) -> None:
        pm = next(((n, c) for n, c in self.PACKAGE_MANAGERS if shutil.which(n)), None)
        if pm is None or pm[0] not in packages:
            raise DependencyError(f"{what} est requis : installez-le avec le gestionnaire de paquets de votre distribution.")
        cmd = pm[1] + packages[pm[0]].split()
        if pm[0] != "brew" and os.geteuid() != 0:
            cmd = ["sudo", *cmd]
        cmd_str = " ".join(cmd)
        if not self.prompter.confirm(f"{what} est absent. Lancer « {cmd_str} » ?"):
            raise DependencyError(f"{what} est requis : {cmd_str}")
        try:
            rc = subprocess.call(cmd)
        except OSError as exc:
            raise DependencyError(f"Échec de « {cmd_str} » : {exc}")
        if rc != 0:
            raise DependencyError(f"Installation de {what} échouée (code {rc}).")

    def _ensure_binaries(self) -> None:
        deps = [self.ffmpeg, self.ffprobe, self.jsruntime, self.vlc]
        if self.xcb_cursor in self.all:
            deps.append(self.xcb_cursor)
        for dep in deps:
            if dep.is_available():
                continue
            if dep is self.vlc:
                if Opener.vlc_command() is not None:      # snap, Flatpak, macOS, Windows
                    continue
                if self.install_optional:
                    try:
                        self._install_system_packages("VLC", dep.packages)
                    except DependencyError as exc:
                        warn(f"VLC non installé : {exc}")
                    else:
                        Opener.vlc_command.cache_clear()
                        success("VLC installé.")
                    continue
            if not dep.required:
                warn(f"{dep.name} absent ({dep.description}) : certaines vidéos peuvent échouer. "
                     f"Installation : {dep.hint}")
                continue
            self._install_system_packages(dep.name, dep.packages)
            if not dep.is_available():
                raise DependencyError(f"{dep.name} reste introuvable après installation.")
            success(f"{dep.name} installé.")

    def _check_freshness(self) -> None:
        ver = self.ytdlp.version()
        m = re.match(r"(\d{4})\.(\d{1,2})\.(\d{1,2})", ver)
        if not m:
            return
        try:
            age = (date.today() - date(*map(int, m.groups()))).days
        except ValueError:
            return
        if age <= YTDLP_MAX_AGE_DAYS:
            return
        warn(f"yt-dlp {ver} a {age} jours ; YouTube change souvent, une mise à jour est conseillée.")
        if self.prompter.confirm("Mettre à jour yt-dlp maintenant ?"):
            ok, out = self._pip_install(sys.executable, [self.ytdlp])
            if ok:
                success("yt-dlp mis à jour (effectif au prochain lancement).")
            else:
                warn("Mise à jour impossible, on continue avec la version actuelle.")
                log.debug(out)


# ═════════════════════════════════════════════════════════════════════════════
#  Modèle des pistes
# ═════════════════════════════════════════════════════════════════════════════
class State(Enum):
    #             libellé        symbole terminal
    PENDING     = ("En attente", "·", False)
    RESOLVING   = ("Analyse",    "?", False)
    DOWNLOADING = ("Téléchargt", "↓", False)
    CONVERTING  = ("Conversion", "♪", False)
    DONE        = ("Terminé",    "✔", True)
    SKIPPED     = ("Déjà là",    "↷", True)
    FAILED      = ("Échec",      "✖", True)
    CANCELLED   = ("Annulé",     "⊘", True)

    @property
    def label(self) -> str:
        return self.value[0]

    @property
    def symbol(self) -> str:
        return self.value[1]

    @property
    def terminal(self) -> bool:
        return self.value[2]


@dataclass
class Track:
    index: int
    video_id: str
    url: str
    title: str = ""
    state: State = State.PENDING
    dl_progress: float = 0.0
    conv_progress: float = 0.0
    speed: Optional[float] = None
    eta: Optional[int] = None
    size: Optional[int] = None
    attempt: int = 0
    message: str = ""
    outputs: tuple[Path, ...] = ()

    @property
    def display_title(self) -> str:
        return self.title or self.video_id

    @property
    def overall(self) -> float:
        return 1.0 if self.state.terminal else 0.75 * self.dl_progress + 0.25 * self.conv_progress


class EventKind(Enum):
    STATE = "state"
    PROGRESS = "progress"


@dataclass(frozen=True)
class TrackEvent:
    kind: EventKind
    track: Track


class EventBus:
    """Observer : diffuse les événements, sans jamais faire planter l'émetteur."""

    def __init__(self) -> None:
        self._subs: list[Callable[[TrackEvent], None]] = []
        self._lock = threading.Lock()

    def subscribe(self, cb: Callable[[TrackEvent], None]) -> None:
        with self._lock:
            self._subs.append(cb)

    def publish(self, ev: TrackEvent) -> None:
        with self._lock:
            subs = list(self._subs)
        for cb in subs:
            try:
                cb(ev)
            except Exception:  # noqa: BLE001
                log.exception("Erreur dans un abonné")


class TrackStore:
    """État partagé thread-safe."""

    def __init__(self, tracks: list[Track], bus: EventBus):
        self._tracks = {t.index: t for t in tracks}
        self._order = [t.index for t in tracks]
        self._lock = threading.RLock()
        self._bus = bus

    def update(self, index: int, **changes: Any) -> None:
        with self._lock:
            t = self._tracks[index]
            old = t.state
            for k, v in changes.items():
                setattr(t, k, v)
            snap = replace(t)
        kind = EventKind.STATE if snap.state is not old else EventKind.PROGRESS
        if kind is EventKind.STATE:
            log.info("[%s] %s → %s %s", snap.video_id, old.name, snap.state.name, snap.message)
        self._bus.publish(TrackEvent(kind, snap))

    def snapshot(self) -> list[Track]:
        with self._lock:
            return [replace(self._tracks[i]) for i in self._order]


class Archive:
    """Repository JSON {"<id>:<ext>": nom_de_fichier} des fichiers déjà produits."""

    FILENAME = f".{APP_NAME}-archive.json"
    LEGACY_FILENAME = ".ytgrab-archive.json"   # avant le renommage (version 3) : toujours relue

    def __init__(self, directory: Path):
        self.directory = directory
        self.path = directory / self.FILENAME
        self._lock = threading.Lock()
        source = self.path
        if not source.exists() and (directory / self.LEGACY_FILENAME).exists():
            source = directory / self.LEGACY_FILENAME
            log.info("Reprise de l'archive %s (ancien nom)", source.name)
        try:
            data = json.loads(source.read_text(encoding="utf-8"))
            self._data: dict[str, str] = data if isinstance(data, dict) else {}
        except FileNotFoundError:
            self._data = {}
        except (ValueError, OSError) as exc:
            log.warning("Archive illisible (%s) : elle sera recréée", exc)
            self._data = {}

    def lookup(self, video_id: str, ext: str) -> Optional[Path]:
        with self._lock:
            name = self._data.get(f"{video_id}:{ext}")
        if name and (self.directory / name).exists():
            return self.directory / name
        return None

    def owner_of(self, filename: str) -> Optional[str]:
        with self._lock:
            return next((k.split(":")[0] for k, v in self._data.items() if v == filename), None)

    def record(self, video_id: str, path: Path) -> None:
        with self._lock:
            self._data[f"{video_id}:{path.suffix.lstrip('.')}"] = path.name
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self._data, indent=2, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, self.path)


# ═════════════════════════════════════════════════════════════════════════════
#  URLs
# ═════════════════════════════════════════════════════════════════════════════
@dataclass(frozen=True)
class Site:
    """Un site autorisé : préfixe de clé, nom affiché, domaines (sous-domaines inclus), catégorie."""
    key: str
    name: str
    domains: tuple[str, ...]
    category: str


@dataclass(frozen=True)
class Link:
    """Une vidéo à télécharger : clé stable (archive, dossier temporaire), URL nettoyée, site."""
    key: str
    url: str
    site: str = "YouTube"


def _sites(category: str, *entries: tuple[str, str, str]) -> list[Site]:
    return [Site(key, name, tuple(domains.split()), category) for key, name, domains in entries]


# Sites autorisés en plus de YouTube. yt-dlp a un extracteur dédié pour la plupart ;
# les autres passent par son extracteur générique (lecteur intégré à la page).
# Les contenus protégés par DRM (TF1+, M6+, BBC iPlayer, CBC Gem…) restent refusés par yt-dlp,
# et beaucoup de replays sont réservés à leur pays (géoblocage).
SITES: list[Site] = [
    Site("youtube", "YouTube", ("youtube.com", "youtube-nocookie.com", "youtu.be"), "Généralistes"),
    *_sites("Généralistes",
            ("dailymotion", "Dailymotion", "dailymotion.com dai.ly"),
            ("vimeo", "Vimeo", "vimeo.com"),
            ("rumble", "Rumble", "rumble.com"),
            ("odysee", "Odysee", "odysee.com lbry.tv"),
            ("twitch", "Twitch", "twitch.tv"),
            ("kick", "Kick", "kick.com"),
            ("facebook", "Facebook Watch", "facebook.com fb.watch"),
            ("tiktok", "TikTok", "tiktok.com"),
            ("instagram", "Instagram Reels", "instagram.com"),
            ("x", "X (Twitter)", "x.com twitter.com")),
    *_sites("Alternatives et indépendantes",
            ("bitchute", "BitChute", "bitchute.com"),
            ("brighteon", "Brighteon", "brighteon.com"),
            ("freespeechtv", "Free Speech TV", "freespeech.org"),
            ("archive", "Internet Archive", "archive.org"),
            ("thinkific", "Thinkific", "thinkific.com")),
    *_sites("Décentralisées et open source",
            ("peertube", "PeerTube", "joinpeertube.org framatube.org"),
            ("owncast", "Owncast (démo)", "watch.owncast.online"),
            ("mediagoblin", "GNU MediaGoblin", "mediagoblin.org"),
            ("funkwhale", "Funkwhale", "funkwhale.audio open.audio"),
            ("livepeer", "Livepeer", "lvpr.tv livepeer.studio"),
            ("ipfs", "IPFS", "ipfs.io dweb.link")),
    *_sites("Documentaires et éducatif",
            ("arte", "ARTE", "arte.tv"),
            ("ted", "TED", "ted.com"),
            ("curiositystream", "Curiosity Stream", "curiositystream.com"),
            ("nebula", "Nebula", "nebula.tv nebula.app"),
            ("francetv", "France.tv", "france.tv francetvinfo.fr")),
    *_sites("Replay TV France",
            ("france24", "France 24", "france24.com"),
            ("tf1", "TF1+", "tf1.fr tf1info.fr"),
            ("m6", "M6+", "m6.fr 6play.fr"),
            ("lcp", "LCP", "lcp.fr"),
            ("publicsenat", "Public Sénat", "publicsenat.fr"),
            ("lci", "LCI", "lci.fr"),
            ("bfmtv", "BFMTV", "bfmtv.com"),
            ("cnews", "CNEWS", "cnews.fr"),
            ("tv5monde", "TV5MONDE", "tv5monde.com tv5mondeplus.com"),
            ("rtbf", "RTBF Auvio", "rtbf.be")),
    *_sites("Chaînes internationales",
            ("bbc", "BBC / BBC iPlayer", "bbc.co.uk bbc.com"),
            ("dw", "Deutsche Welle", "dw.com"),
            ("rte", "RTÉ Player", "rte.ie"),
            ("pbs", "PBS", "pbs.org"),
            ("cbc", "CBC Gem", "cbc.ca"),
            ("aljazeera", "Al Jazeera", "aljazeera.com"),
            ("euronews", "Euronews", "euronews.com"),
            ("nhk", "NHK World", "nhk.or.jp"),
            ("trtworld", "TRT World", "trtworld.com"),
            ("cgtn", "CGTN", "cgtn.com"),
            ("abcnews", "ABC News", "abcnews.go.com"),
            ("cbsnews", "CBS News", "cbsnews.com"),
            ("nbcnews", "NBC News", "nbcnews.com")),
    *_sites("Documentaires, enquêtes et reportages",
            ("ushuaiatv", "Ushuaïa TV", "ushuaiatv.fr"),
            ("natgeo", "National Geographic", "nationalgeographic.com natgeotv.com"),
            ("discovery", "Discovery", "discovery.com discoveryplus.com"),
            ("history", "History", "history.com"),
            ("scienceetvie", "Science & Vie", "science-et-vie.com"),
            ("lemonde", "Le Monde", "lemonde.fr"),
            ("brut", "Brut", "brut.media"),
            ("konbini", "Konbini", "konbini.com"),
            ("mediapart", "Mediapart", "mediapart.fr"),
            ("blast", "Blast", "blast-info.fr"),
            ("thinkerview", "Thinkerview", "thinkerview.com"),
            ("elucid", "Élucid", "elucid.media")),
    *_sites("Archives et plateformes publiques",
            ("ina", "INA", "ina.fr"),
            ("cnc", "CNC", "cnc.fr"),
            ("openculture", "Open Culture", "openculture.com"),
            ("canalu", "Canal-U", "canal-u.tv")),
]


def sites_by_category() -> dict[str, list[Site]]:
    out: dict[str, list[Site]] = {}
    for s in SITES:
        out.setdefault(s.category, []).append(s)
    return out


class UrlParser:
    """Extrait les liens vidéo reconnus de n'importe quel texte (chat copié-collé, etc.).

    YouTube garde son identifiant natif (11 caractères) ; les autres sites autorisés
    (``SITES``, instances PeerTube, passerelles IPFS, ``--allow-domain``) reçoivent une
    clé stable « <site>-<empreinte de l'URL nettoyée> », utilisée pour l'archive et le dédoublonnage.
    """

    URL_RE = re.compile(r"https?://[^\s<>\"'\]\[]+", re.IGNORECASE)
    ID_PATTERNS = [
        re.compile(r"(?:youtube\.com|youtube-nocookie\.com)/(?:watch\?(?:[^#\s]*&)?v=|shorts/|embed/|live/|v/)"
                   r"([A-Za-z0-9_-]{11})"),
        re.compile(r"youtu\.be/([A-Za-z0-9_-]{11})"),
    ]
    YOUTUBE_DOMAINS = ("youtube.com", "youtube-nocookie.com", "youtu.be")
    # Logiciels auto-hébergés reconnus à la forme du chemin, quel que soit le domaine.
    PATH_RULES = [
        (Site("peertube", "PeerTube (toute instance)", (), "Décentralisées et open source"),
         re.compile(r"^/(?:w/(?!p/)[A-Za-z0-9]{20,24}|videos/watch/(?!playlist/)[0-9a-f-]{36})/?$")),
        (Site("ipfs", "IPFS (passerelle)", (), "Décentralisées et open source"),
         re.compile(r"^/ipfs/[A-Za-z0-9]{46,}(?:/.*)?$")),
    ]
    # Réécritures vers une forme que yt-dlp sait extraire sans compte. Exemple : les pages
    # vimeo.com/<id> exigent désormais une connexion, le lecteur player.vimeo.com non.
    REWRITES = [
        (re.compile(r"^https?://(?:www\.)?vimeo\.com/(\d+)(?:/([0-9a-f]{6,}))?/?(?:\?.*)?$"),
         lambda m: f"https://player.vimeo.com/video/{m.group(1)}" + (f"?h={m.group(2)}" if m.group(2) else "")),
    ]
    TRACKING = re.compile(r"^(?:utm_\w+|fbclid|gclid|igsh|igshid|si|mc_[ce]id|xtor|at_\w+)$", re.IGNORECASE)
    TRAILING = ".,;:!?)»"
    extra_domains: tuple[str, ...] = ()   # --allow-domain (Owncast, MediaGoblin… auto-hébergés)

    @classmethod
    def allow_domains(cls, domains: Iterable[str]) -> None:
        cleaned = []
        for d in domains:
            d = d.strip().lower()
            d = re.sub(r"^[a-z]+://", "", d).split("/")[0].split(":")[0].removeprefix("www.")
            if d:
                cleaned.append(d)
        cls.extra_domains = tuple(dict.fromkeys(cleaned))

    @staticmethod
    def _host_in(host: str, domains: Iterable[str]) -> bool:
        return any(host == d or host.endswith("." + d) for d in domains)

    @classmethod
    def site_for(cls, host: str) -> Optional[Site]:
        host = host.lower().split(":")[0].rstrip(".")
        return next((s for s in SITES if cls._host_in(host, s.domains)), None)

    @classmethod
    def clean(cls, url: str) -> str:
        """URL sans fragment ni paramètres de suivi (utm_*, fbclid…), schéma et hôte en minuscules."""
        parts = urlsplit(url)
        query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if not cls.TRACKING.match(k)]
        return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path or "/",
                           urlencode(query, doseq=True), ""))

    @classmethod
    def parse(cls, url: str) -> Optional[Link]:
        """Lien reconnu, ou None (site non autorisé, page d'accueil, chaîne YouTube…)."""
        vid = next((m.group(1) for p in cls.ID_PATTERNS if (m := p.search(url))), None)
        if vid:
            return Link(vid, cls.canonical(vid), "YouTube")
        url = url.rstrip(cls.TRAILING)
        try:
            parts = urlsplit(url)
            host = (parts.hostname or "").rstrip(".")
        except ValueError:
            return None
        if not host or cls._host_in(host, cls.YOUTUBE_DOMAINS):
            return None                      # chaîne, playlist, recherche YouTube… : pas une vidéo
        site = cls.site_for(host)
        if site is None:
            site = next((s for s, rule in cls.PATH_RULES if rule.match(parts.path)), None)
        if site is None and cls._host_in(host, cls.extra_domains):
            site = Site("web", host, (host,), "Domaines ajoutés")
        if site is None or (parts.path in ("", "/") and not parts.query):
            return None
        clean = cls.clean(url)
        for pattern, rewrite in cls.REWRITES:
            if m := pattern.match(clean):
                clean = rewrite(m)
        digest = hashlib.sha1(clean.encode("utf-8")).hexdigest()[:12]
        return Link(f"{site.key}-{digest}", clean, site.name)

    @classmethod
    def extract(cls, text: str) -> list[Link]:
        links, seen = [], set()
        for url in cls.URL_RE.findall(text):
            link = cls.parse(url)
            if link is None:
                log.warning("URL ignorée (site non pris en charge ou pas une vidéo) : %s", url)
            elif link.key not in seen:
                seen.add(link.key)
                links.append(link)
        return links

    @classmethod
    def extract_ids(cls, text: str) -> list[str]:
        return [link.key for link in cls.extract(text)]

    @staticmethod
    def canonical(video_id: str) -> str:
        return f"https://www.youtube.com/watch?v={video_id}"

    @staticmethod
    def as_link(item: "Link | str") -> Link:
        """Accepte un Link ou un identifiant YouTube nu (compatibilité)."""
        return item if isinstance(item, Link) else Link(item, UrlParser.canonical(item), "YouTube")


# ═════════════════════════════════════════════════════════════════════════════
#  Utilitaires
# ═════════════════════════════════════════════════════════════════════════════
_FORBIDDEN = re.compile(r'[\\/:*?"<>|\x00-\x1f]')
_NOISE = re.compile(r"\s*[(\[](?:official\s*)?(?:music\s*|lyrics?\s*|audio\s*|hd\s*|hq\s*|4k\s*)*"
                    r"(?:video|clip|audio|lyrics?|version|visuali[sz]er)\s*[)\]]", re.IGNORECASE)


def sanitize_filename(name: str, max_bytes: int = 150) -> str:
    name = _FORBIDDEN.sub(" ", unicodedata.normalize("NFC", name))
    name = re.sub(r"\s+", " ", name).strip(" .")
    raw = name.encode("utf-8")
    if len(raw) > max_bytes:
        name = raw[:max_bytes].decode("utf-8", "ignore").rstrip(" .")
    return name or "media"


def human_size(n: Optional[float]) -> str:
    if not n:
        return "-"
    for unit in ("o", "Kio", "Mio", "Gio"):
        if n < 1024:
            return f"{n:.0f} {unit}" if unit == "o" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} Tio"


def human_eta(sec: Optional[int]) -> str:
    if sec is None:
        return "--:--"
    m, s = divmod(int(sec), 60)
    return f"{m:02d}:{s:02d}" if m < 60 else f"{m // 60}h{m % 60:02d}"


def build_tags(info: dict) -> dict[str, str]:
    title = info.get("track") or info.get("title") or info.get("id", "")
    artist = info.get("artist") or info.get("creator") or ""
    if not artist:
        m = re.match(r"^\s*(.+?)\s+[-–—]\s+(.+)$", title)
        if m:
            artist, title = m.group(1), m.group(2)
        else:
            artist = re.sub(r"\s*-\s*Topic$", "", info.get("uploader") or info.get("channel") or "")
    tags = {
        "title": _NOISE.sub("", title).strip() or title,
        "artist": artist.strip(),
        "album": info.get("album") or "",
        "date": str(info.get("release_year") or (info.get("upload_date") or "")[:4]),
        "comment": info.get("webpage_url") or "",
    }
    return {k: v for k, v in tags.items() if v}


def text_bar(frac: float, width: int, unicode_ok: bool = True) -> str:
    frac = max(0.0, min(1.0, frac))
    if not unicode_ok:
        n = int(round(frac * width))
        return "#" * n + "-" * (width - n)
    partials = " ▏▎▍▌▋▊▉"
    total = frac * width
    full = int(total)
    rest = int((total - full) * 8)
    bar = "█" * full
    if full < width:
        bar += (partials[rest] if rest else "░") + "░" * (width - full - 1)
    return bar


# ═════════════════════════════════════════════════════════════════════════════
#  Téléchargement (yt-dlp)
# ═════════════════════════════════════════════════════════════════════════════
class Opener:
    """Ouvre un fichier dans le gestionnaire de fichiers ou dans VLC (sans dépendance graphique).

    Les commandes sont lancées détachées : l'interface ne reste jamais bloquée.
    """

    @staticmethod
    def _spawn(cmd: list[str]) -> bool:
        try:
            subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, start_new_session=os.name == "posix")
            return True
        except OSError:
            return False

    @staticmethod
    def _show_items(uri: str) -> bool:
        """Interface freedesktop FileManager1 : ouvre le dossier avec le fichier sélectionné."""
        dest, obj = "org.freedesktop.FileManager1", "/org/freedesktop/FileManager1"
        if shutil.which("gdbus"):
            cmd = ["gdbus", "call", "--session", "--dest", dest, "--object-path", obj,
                   "--method", f"{dest}.ShowItems", f"['{uri}']", ""]
        elif shutil.which("dbus-send"):
            cmd = ["dbus-send", "--session", "--print-reply", f"--dest={dest}", obj,
                   f"{dest}.ShowItems", f"array:string:{uri}", "string:"]
        else:
            return False
        try:
            return subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                  stderr=subprocess.DEVNULL, timeout=5).returncode == 0
        except (OSError, subprocess.SubprocessError):
            return False

    @classmethod
    def reveal_now(cls, path: Path) -> bool:
        """Affiche ``path`` dans le gestionnaire de fichiers (fichier sélectionné si possible)."""
        path = Path(path).expanduser()
        if not path.exists():
            path = path.parent
            if not path.exists():
                return False
        path = path.resolve()
        is_file = path.is_file()
        folder = path.parent if is_file else path
        if sys.platform == "darwin":
            return cls._spawn(["open", "-R", str(path)] if is_file else ["open", str(folder)])
        if os.name == "nt":
            return cls._spawn(["explorer", f"/select,{path}"] if is_file else ["explorer", str(folder)])
        # Le chemin est percent-encodé par as_uri() : ni apostrophe ni virgule ne subsistent.
        if is_file and cls._show_items(path.as_uri()):
            return True
        for opener in (["xdg-open"], ["gio", "open"]):
            if shutil.which(opener[0]):
                return cls._spawn(opener + [str(folder)])
        return False

    @classmethod
    def reveal(cls, path: Path) -> None:
        """``reveal_now`` dans un fil séparé (l'appel D-Bus peut prendre un instant)."""
        threading.Thread(target=cls.reveal_now, args=(path,), name="reveal", daemon=True).start()

    @staticmethod
    @functools.lru_cache(maxsize=1)
    def vlc_command() -> Optional[tuple[str, ...]]:
        """Commande de lancement de VLC (paquet, snap, Flatpak, macOS, Windows), ou None."""
        found = shutil.which("vlc")
        if found:
            return (found,)
        if sys.platform == "darwin" and Path("/Applications/VLC.app").exists():
            return ("open", "-a", "VLC")
        if os.name == "nt":
            for base in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)")):
                exe = Path(base or "") / "VideoLAN" / "VLC" / "vlc.exe"
                if base and exe.exists():
                    return (str(exe),)
        if shutil.which("flatpak"):
            try:
                r = subprocess.run(["flatpak", "info", "org.videolan.VLC"], capture_output=True, timeout=5)
                if r.returncode == 0:
                    return ("flatpak", "run", "org.videolan.VLC")
            except (OSError, subprocess.SubprocessError):
                pass
        return None

    @classmethod
    def play_vlc(cls, paths: Iterable[Path]) -> bool:
        """Ouvre les fichiers existants de ``paths`` dans VLC (en liste de lecture)."""
        files = [str(Path(p).resolve()) for p in paths if Path(p).is_file()]
        cmd = cls.vlc_command()
        return bool(files and cmd) and cls._spawn(list(cmd) + files)


def finished_outputs(tracks: Iterable[Track]) -> list[Path]:
    """Fichiers produits (ou déjà présents) par un lot, dans l'ordre des vidéos."""
    return [p for t in tracks if t.state in (State.DONE, State.SKIPPED) for p in t.outputs if p.exists()]


class _YtDlpLogger:
    """Redirige yt-dlp vers le fichier de log (l'interface reste propre)."""

    def debug(self, msg: str) -> None:
        log.debug("yt-dlp: %s", msg)

    info = debug

    def warning(self, msg: str) -> None:
        log.warning("yt-dlp: %s", msg)

    def error(self, msg: str) -> None:
        log.error("yt-dlp: %s", msg)


ProgressCB = Callable[[float, Optional[float], Optional[int], Optional[int]], None]


class Downloader:
    NON_RETRYABLE = ("private video", "video unavailable", "this video is not available",
                     "has been removed", "members-only", "copyright", "confirm your age",
                     "unsupported url", "has been terminated", "requested format is not available",
                     "drm", "in your country", "from your location", "geo restrict",
                     "account authentication is required", "requires authentication",
                     "only works when logged-in")
    THUMB_EXTS = (".webp", ".jpg", ".jpeg", ".png")

    def __init__(self, cancel: threading.Event):
        import yt_dlp  # vérifié au démarrage
        self._yt = yt_dlp
        self.cancel = cancel
        self._runtimes = {n: {} for n in ("deno", "node", "bun") if shutil.which(n)}

    def _opts(self, **extra: Any) -> dict:
        opts: dict[str, Any] = {
            "quiet": True, "noprogress": True, "logger": _YtDlpLogger(),
            "noplaylist": True, "retries": 10, "fragment_retries": 10,
            "socket_timeout": 30, "continuedl": True, "overwrites": False,
        }
        if self._runtimes:
            opts["js_runtimes"] = self._runtimes
        opts.update(extra)
        return opts

    def _wrap(self, exc: BaseException) -> Exception:
        if self.cancel.is_set() or isinstance(exc, CancelledByUser):
            return CancelledByUser()
        msg = re.sub(r"\x1b\[[0-9;]*m", "", str(exc)).replace("ERROR: ", "").strip()
        if any(p in msg.lower() for p in self.NON_RETRYABLE):
            return NonRetryableError(msg)
        return VideoDownloaderError(msg or exc.__class__.__name__)

    def resolve(self, url: str) -> dict:
        """Extraction des métadonnées SANS sélection de format (réutilisable ensuite)."""
        try:
            with self._yt.YoutubeDL(self._opts()) as ydl:
                return ydl.extract_info(url, download=False, process=False)
        except Exception as exc:  # noqa: BLE001
            raise self._wrap(exc) from exc

    def fetch(self, info: dict, selector: str, workdir: Path, tag: str,
              on_progress: ProgressCB, thumbnail: bool = False) -> tuple[Path, Optional[Path]]:
        """Télécharge un flux (sélecteur yt-dlp) dans workdir/<id>.<tag>.<ext>."""
        workdir.mkdir(parents=True, exist_ok=True)
        vid = info["id"]
        last = [0.0]

        def hook(d: dict) -> None:
            if self.cancel.is_set():
                raise CancelledByUser()
            if d.get("status") == "downloading":
                now = time.monotonic()
                if now - last[0] < 0.1:
                    return
                last[0] = now
                total = d.get("total_bytes") or d.get("total_bytes_estimate")
                done = d.get("downloaded_bytes") or 0
                if total:
                    frac = done / total
                elif d.get("fragment_count"):
                    frac = (d.get("fragment_index") or 0) / d["fragment_count"]
                else:
                    frac = 0.0
                on_progress(min(frac, 0.999), d.get("speed"), d.get("eta"), total)
            elif d.get("status") == "finished":
                on_progress(1.0, None, 0, d.get("total_bytes") or d.get("downloaded_bytes"))

        opts = self._opts(format=selector, progress_hooks=[hook], writethumbnail=thumbnail,
                          outtmpl={"default": str(workdir / f"%(id)s.{tag}.%(ext)s")},
                          paths={"home": str(workdir), "temp": str(workdir)})
        try:
            with self._yt.YoutubeDL(opts) as ydl:
                result = ydl.process_ie_result(copy.deepcopy(info), download=True)
        except BaseException as exc:  # noqa: BLE001 - KeyboardInterrupt inclus
            if isinstance(exc, KeyboardInterrupt):
                raise
            raise self._wrap(exc) from exc

        media = None
        for rd in (result or {}).get("requested_downloads") or []:
            fp = rd.get("filepath")
            if fp and Path(fp).exists():
                media = Path(fp)
                break
        if media is None:
            media = next((p for p in sorted(workdir.glob(f"{vid}.{tag}.*"))
                          if p.suffix.lower() not in self.THUMB_EXTS
                          and not p.name.endswith((".part", ".ytdl", ".json"))), None)
        if media is None:
            raise VideoDownloaderError(f"fichier {tag} introuvable après téléchargement")
        thumb = None
        if thumbnail:
            thumb = next((p for ext in self.THUMB_EXTS
                          if (p := workdir / f"{vid}.{tag}{ext}").exists() and p.stat().st_size), None)
        return media, thumb


# ═════════════════════════════════════════════════════════════════════════════
#  Conversion (ffmpeg)
# ═════════════════════════════════════════════════════════════════════════════
class Transcoder:
    def __init__(self, cancel: threading.Event):
        self.cancel = cancel
        self.ffmpeg = shutil.which("ffmpeg") or "ffmpeg"
        self.ffprobe = shutil.which("ffprobe") or "ffprobe"
        # Si generic-video-downloader meurt brutalement (kill -9, plantage), le noyau termine ffmpeg :
        # pas de processus orphelin qui continuerait à écrire sur le disque.
        setpriv = shutil.which("setpriv")
        self._guard = [setpriv, "--pdeathsig", "TERM", "--"] if setpriv and sys.platform.startswith("linux") else []

    # ── analyse ──
    def probe(self, path: Path, stream: str) -> Optional[str]:
        """Codec du premier flux 'a' ou 'v'."""
        try:
            r = subprocess.run([self.ffprobe, "-v", "error", "-select_streams", f"{stream}:0",
                                "-show_entries", "stream=codec_name", "-of", "default=nw=1:nk=1",
                                str(path)], capture_output=True, text=True, timeout=60)
            return r.stdout.strip().splitlines()[0] if r.stdout.strip() else None
        except (OSError, subprocess.SubprocessError):
            return None

    def duration(self, path: Path) -> Optional[float]:
        try:
            r = subprocess.run([self.ffprobe, "-v", "error", "-show_entries", "format=duration",
                                "-of", "default=nw=1:nk=1", str(path)],
                               capture_output=True, text=True, timeout=60)
            return float(r.stdout.strip())
        except (OSError, subprocess.SubprocessError, ValueError):
            return None

    # ── construction des commandes ──
    @staticmethod
    def _meta(tags: dict[str, str]) -> list[str]:
        out: list[str] = []
        for k, v in tags.items():
            out += ["-metadata", f"{k}={v}"]
        return out

    def audio_cmd(self, src: Path, fmt: AudioFormat, bitrate: str, tags: dict[str, str],
                  cover: Optional[Path]) -> list[str]:
        cmd = ["-i", str(src)]
        if cover:
            cmd += ["-i", str(cover)]
        cmd += ["-map", "0:a:0"]
        if cover:
            cmd += ["-map", "1:v:0", "-c:v", "mjpeg", "-disposition:v:0", "attached_pic",
                    "-metadata:s:v", "title=Album cover", "-metadata:s:v", "comment=Cover (front)"]
        cmd += fmt.codec_args(bitrate, self.probe(src, "a"))
        cmd += list(fmt.extra) + self._meta(tags) + ["-f", fmt.muxer]
        return cmd

    def video_cmd(self, vsrc: Path, asrc: Optional[Path], fmt: VideoFormat,
                  tags: dict[str, str]) -> list[str]:
        cmd = ["-i", str(vsrc)]
        if asrc:
            cmd += ["-i", str(asrc), "-map", "0:v:0", "-map", "1:a:0"]
        else:
            cmd += ["-map", "0:v:0", "-map", "0:a:0?"]
        vcodec = self.probe(vsrc, "v")
        acodec = self.probe(asrc or vsrc, "a")
        cmd += ["-c:v", "copy"] if fmt.video_copy is None or vcodec in fmt.video_copy else list(fmt.video_fallback)
        cmd += ["-c:a", "copy"] if fmt.audio_copy is None or acodec in fmt.audio_copy else list(fmt.audio_fallback)
        cmd += list(fmt.extra) + self._meta(tags) + ["-f", fmt.muxer]
        return cmd

    # ── exécution avec progression ──
    def run(self, args: list[str], dst: Path, duration: Optional[float],
            on_progress: Callable[[float], None]) -> None:
        part = dst.with_name(dst.name + ".part")
        cmd = [*self._guard, self.ffmpeg, "-hide_banner", "-nostdin", "-y", "-loglevel", "error",
               *args, "-progress", "pipe:1", "-nostats", str(part)]
        log.debug("ffmpeg: %s", " ".join(cmd))
        on_progress(0.0)
        with tempfile.TemporaryFile(mode="w+") as errbuf:
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=errbuf, text=True, bufsize=1)
            try:
                assert proc.stdout is not None
                for line in proc.stdout:
                    if self.cancel.is_set():
                        proc.terminate()
                        break
                    key, _, val = line.strip().partition("=")
                    if key in ("out_time_us", "out_time_ms") and duration and val.isdigit():
                        on_progress(min(int(val) / 1e6 / duration, 0.999))
                rc = proc.wait(timeout=120)
            except BaseException:
                proc.kill()
                proc.wait()
                part.unlink(missing_ok=True)
                raise
            if self.cancel.is_set():
                part.unlink(missing_ok=True)
                raise CancelledByUser()
            if rc != 0:
                errbuf.seek(0)
                part.unlink(missing_ok=True)
                raise ConversionError(errbuf.read().strip()[-400:] or f"ffmpeg code {rc}")
        os.replace(part, dst)  # écriture atomique
        on_progress(1.0)


# ═════════════════════════════════════════════════════════════════════════════
#  Pipeline par vidéo (Chain / Template)
# ═════════════════════════════════════════════════════════════════════════════
@dataclass
class JobContext:
    index: int
    video_id: str
    url: str
    workdir: Path
    targets: list[str] = field(default_factory=list)   # "video" / "audio" encore à produire
    existing: list[Path] = field(default_factory=list)
    info: dict = field(default_factory=dict)
    video_src: Optional[Path] = None
    audio_src: Optional[Path] = None
    thumb: Optional[Path] = None
    outputs: list[Path] = field(default_factory=list)


class Step(ABC):
    name = "step"
    retryable = False

    def __init__(self, store: TrackStore, config: Config, cancel: threading.Event, archive: Archive,
                 downloader: Downloader, transcoder: Transcoder):
        self.store, self.config, self.cancel, self.archive = store, config, cancel, archive
        self.downloader, self.transcoder = downloader, transcoder

    def check_cancel(self) -> None:
        if self.cancel.is_set():
            raise CancelledByUser()

    @abstractmethod
    def run(self, ctx: JobContext) -> None: ...

    def before_retry(self, ctx: JobContext) -> None:
        """Appelé avant une nouvelle tentative (à surcharger)."""


class PlanStep(Step):
    """Détermine les fichiers à produire ; saute la vidéo si tout existe déjà."""
    name = "plan"

    def run(self, ctx: JobContext) -> None:
        s = self.config.settings
        wanted = ([("video", self.config.video.ext)] if s.want_video else []) + \
                 ([("audio", self.config.audio.ext)] if s.want_audio else [])
        for kind, ext in wanted:
            found = None if self.config.force else self.archive.lookup(ctx.video_id, ext)
            if found:
                ctx.existing.append(found)
            else:
                ctx.targets.append(kind)
        if not ctx.targets:
            self.store.update(ctx.index, title=ctx.existing[0].stem, outputs=tuple(ctx.existing))
            raise SkipTrack("déjà téléchargé", ctx.existing)


class ResolveStep(Step):
    name = "resolve"
    retryable = True

    def run(self, ctx: JobContext) -> None:
        self.check_cancel()
        self.store.update(ctx.index, state=State.RESOLVING, message="")
        ctx.info = self.downloader.resolve(ctx.url)
        if ctx.info.get("_type") == "playlist":
            raise NonRetryableError("l'URL désigne une playlist, pas une vidéo")
        ctx.info.setdefault("webpage_url", ctx.url)
        self.store.update(ctx.index, title=ctx.info.get("title") or ctx.video_id)


class DownloadStep(Step):
    name = "download"
    retryable = True

    def _selectors(self) -> tuple[str, str]:
        s, vf, af = self.config.settings, self.config.video, self.config.audio
        h = "" if s.video_quality == "best" else f"[height<={s.video_quality}]"
        video_sel = f"bv*{vf.prefer}{h}/bv*{h}/b{h}/bv*/b"
        if (s.want_video and vf.key == "mp4") or af.key == "m4a":
            audio_sel = "ba[ext=m4a]/ba/b"
        elif (s.want_video and vf.key == "webm") or af.key == "opus":
            audio_sel = "ba[acodec=opus]/ba/b"
        else:
            audio_sel = "ba/b"
        return video_sel, audio_sel

    def run(self, ctx: JobContext) -> None:
        idx = ctx.index
        self.store.update(idx, state=State.DOWNLOADING, dl_progress=0.0, message="")
        video_sel, audio_sel = self._selectors()
        need_video = "video" in ctx.targets
        need_cover = "audio" in ctx.targets and self.config.embed_cover and self.config.audio.cover
        # Le flux vidéo pèse ~80 % du volume, le flux audio ~20 %.
        plan = ([("video", video_sel, 0.0, 0.8)] if need_video else []) + \
               [("audio", audio_sel, 0.8 if need_video else 0.0, 0.2 if need_video else 1.0)]
        for tag, selector, base, weight in plan:
            self.check_cancel()

            def progress(f: float, speed: Optional[float], eta: Optional[int], total: Optional[int],
                         base: float = base, weight: float = weight, tag: str = tag) -> None:
                self.store.update(idx, dl_progress=base + f * weight, speed=speed, eta=eta,
                                  size=total, message=f"flux {tag}")

            media, thumb = self.downloader.fetch(ctx.info, selector, ctx.workdir, tag, progress,
                                                 thumbnail=need_cover and tag == "audio")
            if tag == "video":
                ctx.video_src = media
            else:
                ctx.audio_src, ctx.thumb = media, thumb
        self.store.update(idx, dl_progress=1.0, speed=None, eta=None, message="")

    def before_retry(self, ctx: JobContext) -> None:
        # Les URL de flux (YouTube et bien d'autres) sont signées et expirent (HTTP 403) :
        # on repart de fichiers propres et de métadonnées fraîches.
        for p in ctx.workdir.glob("*"):
            if p.is_file() and p.name.endswith((".part", ".ytdl")) or ".part-Frag" in p.name:
                p.unlink(missing_ok=True)
        ctx.info = self.downloader.resolve(ctx.url)
        ctx.info.setdefault("webpage_url", ctx.url)


class ConvertStep(Step):
    name = "convert"

    def _target(self, ctx: JobContext, ext: str) -> Path:
        base = sanitize_filename(ctx.info.get("title") or ctx.video_id)
        target = self.config.output_dir / f"{base}.{ext}"
        if target.exists() and self.archive.owner_of(target.name) != ctx.video_id:
            target = self.config.output_dir / f"{base} [{ctx.video_id}].{ext}"
        return target

    def run(self, ctx: JobContext) -> None:
        self.check_cancel()
        idx, n = ctx.index, len(ctx.targets)
        self.store.update(idx, state=State.CONVERTING, conv_progress=0.0)
        tags = build_tags(ctx.info)
        t = self.transcoder
        for i, kind in enumerate(ctx.targets):
            self.check_cancel()

            def progress(f: float, i: int = i) -> None:
                self.store.update(idx, conv_progress=(i + f) / n)

            if kind == "video":
                assert ctx.video_src is not None
                fmt = self.config.video
                dst = self._target(ctx, fmt.ext)
                self.store.update(idx, message=f"→ {fmt.ext.upper()}")
                dur = ctx.info.get("duration") or t.duration(ctx.video_src)
                t.run(t.video_cmd(ctx.video_src, ctx.audio_src, fmt, tags), dst, dur, progress)
            else:
                assert ctx.audio_src is not None
                fmt = self.config.audio
                dst = self._target(ctx, fmt.ext)
                self.store.update(idx, message=f"→ {fmt.ext.upper()}")
                dur = ctx.info.get("duration") or t.duration(ctx.audio_src)
                bitrate = self.config.settings.audio_bitrate
                try:
                    t.run(t.audio_cmd(ctx.audio_src, fmt, bitrate, tags, ctx.thumb), dst, dur, progress)
                except ConversionError as exc:
                    if not ctx.thumb:
                        raise
                    log.warning("[%s] pochette refusée (%s) : nouvel essai sans", ctx.video_id, exc)
                    t.run(t.audio_cmd(ctx.audio_src, fmt, bitrate, tags, None), dst, dur, progress)
            ctx.outputs.append(dst)
            self.archive.record(ctx.video_id, dst)


class FinalizeStep(Step):
    name = "finalize"

    def run(self, ctx: JobContext) -> None:
        shutil.rmtree(ctx.workdir, ignore_errors=True)
        outs = tuple(ctx.existing + ctx.outputs)
        self.store.update(ctx.index, state=State.DONE, outputs=outs, conv_progress=1.0,
                          size=sum(p.stat().st_size for p in ctx.outputs if p.exists()),
                          message=", ".join(p.suffix.lstrip(".").upper() for p in outs))


class TrackPipeline:
    """Exécute les étapes, gère les reprises et l'état final."""

    def __init__(self, steps: list[Step], store: TrackStore, config: Config, cancel: threading.Event):
        self.steps, self.store, self.config, self.cancel = steps, store, config, cancel

    def _attempt(self, step: Step, ctx: JobContext) -> None:
        attempts = self.config.retries + 1 if step.retryable else 1
        for n in range(1, attempts + 1):
            try:
                self.store.update(ctx.index, attempt=n)
                step.run(ctx)
                return
            except (CancelledByUser, SkipTrack, NonRetryableError):
                raise
            except VideoDownloaderError as exc:
                if n >= attempts or self.cancel.is_set():
                    raise
                delay = min(2 ** n, 30)
                log.warning("[%s] %s : échec %d/%d (%s), reprise dans %ds",
                            ctx.video_id, step.name, n, attempts, exc, delay)
                self.store.update(ctx.index, message=f"nouvel essai {n + 1}/{attempts} dans {delay}s")
                if self.cancel.wait(delay):
                    raise CancelledByUser() from exc
                try:
                    step.before_retry(ctx)
                except (CancelledByUser, NonRetryableError):
                    raise
                except VideoDownloaderError as prep_exc:
                    log.warning("[%s] préparation de la reprise échouée : %s", ctx.video_id, prep_exc)

    def run(self, ctx: JobContext) -> None:
        idx = ctx.index
        try:
            for step in self.steps:
                self._attempt(step, ctx)
        except SkipTrack as s:
            self.store.update(idx, state=State.SKIPPED, message=str(s), outputs=tuple(s.paths))
        except CancelledByUser:
            self.store.update(idx, state=State.CANCELLED, message="annulé", speed=None, eta=None)
        except (VideoDownloaderError, OSError) as exc:
            msg = (str(exc).strip().splitlines() or [exc.__class__.__name__])[-1]
            self.store.update(idx, state=State.FAILED, message=msg[:300], speed=None, eta=None)
        except Exception as exc:  # noqa: BLE001 - un worker ne doit jamais mourir en silence
            log.exception("[%s] erreur inattendue", ctx.video_id)
            self.store.update(idx, state=State.FAILED, message=f"erreur interne : {exc}"[:300])


class JobManager:
    """Distribue les vidéos sur un pool de threads."""

    STEPS = (PlanStep, ResolveStep, DownloadStep, ConvertStep, FinalizeStep)

    def __init__(self, store: TrackStore, config: Config, archive: Archive,
                 downloader_factory: Optional[Callable[[threading.Event], Any]] = None):
        self.store, self.config, self.archive = store, config, archive
        self.downloader_factory = downloader_factory or Downloader  # injectable (tests)
        self.cancel_event = threading.Event()
        self._futures: list[Future] = []
        self._executor: Optional[ThreadPoolExecutor] = None
        self.started_at = time.monotonic()

    def _process(self, track: Track) -> None:
        if self.cancel_event.is_set():
            self.store.update(track.index, state=State.CANCELLED, message="annulé")
            return
        deps = (self.store, self.config, self.cancel_event, self.archive,
                self.downloader_factory(self.cancel_event), Transcoder(self.cancel_event))
        ctx = JobContext(track.index, track.video_id, track.url, self.config.tmp_dir / track.video_id)
        TrackPipeline([S(*deps) for S in self.STEPS], self.store, self.config, self.cancel_event).run(ctx)

    def start(self) -> None:
        self.started_at = time.monotonic()
        self._executor = ThreadPoolExecutor(max_workers=self.config.settings.jobs, thread_name_prefix="job")
        self._futures = [self._executor.submit(self._process, t) for t in self.store.snapshot()]

    def cancel(self) -> None:
        if not self.cancel_event.is_set():
            log.warning("Annulation demandée")
            self.cancel_event.set()

    @property
    def finished(self) -> bool:
        return bool(self._futures) and all(f.done() for f in self._futures)

    def shutdown(self) -> None:
        if self._executor:
            self._executor.shutdown(wait=True)
        try:
            self.config.tmp_dir.rmdir()
        except OSError:
            pass


# ═════════════════════════════════════════════════════════════════════════════
#  Assistant de réglages (Strategy : curses / texte)
# ═════════════════════════════════════════════════════════════════════════════
@dataclass
class Choice:
    """Une ligne de l'assistant : libellé, valeurs possibles, aide, activation."""
    key: str
    label: str
    options: list[tuple[Any, str]]
    help: str
    enabled: Callable[[Settings], bool] = lambda s: True

    def index_of(self, value: Any) -> int:
        return next((i for i, (v, _) in enumerate(self.options) if v == value), 0)


def build_choices() -> list[Choice]:
    return [
        Choice("mode", "Je veux", list(MODES.items()),
               "Audio = fichier son uniquement. Vidéo = film avec le son. Les deux = un fichier de chaque."),
        Choice("audio_format", "Format audio", [(k, f.label) for k, f in AUDIO_FORMATS.items()],
               "MP3 si vous ne savez pas : il se lit partout (voiture, téléphone, ordinateur).",
               lambda s: s.want_audio),
        Choice("audio_bitrate", "Qualité audio", [(b, bitrate_label(b)) for b in AUDIO_BITRATES],
               "192 kb/s est un bon compromis ; 320 kb/s pour la meilleure qualité MP3.",
               lambda s: s.want_audio and not AUDIO_FORMATS[s.audio_format].lossless),
        Choice("video_format", "Format vidéo", [(k, f.label) for k, f in VIDEO_FORMATS.items()],
               "MP4 si vous ne savez pas : il se lit sur tous les appareils.",
               lambda s: s.want_video),
        Choice("video_quality", "Qualité vidéo", [(q, quality_label(q)) for q in VIDEO_QUALITIES],
               "1080p = Full HD. Une qualité plus haute donne des fichiers bien plus gros.",
               lambda s: s.want_video),
        Choice("jobs", "En parallèle", [(n, f"{n} téléchargement{'s' if n > 1 else ''} à la fois")
                                        for n in range(1, 9)],
               "Plus de téléchargements simultanés = plus rapide, si votre connexion suit."),
    ]


class Clipboard:
    """Presse-papiers système pour l'interface terminal.

    Lecture et écriture via wl-clipboard (Wayland), xclip / xsel (X11), pbcopy (macOS)
    ou termux ; à défaut, l'écriture passe par la séquence OSC 52, que la plupart des
    terminaux récents relaient vers le presse-papiers (y compris à travers SSH).
    """

    READERS = [
        ("WAYLAND_DISPLAY", ["wl-paste", "--no-newline"]),
        ("DISPLAY", ["xclip", "-selection", "clipboard", "-o"]),
        ("DISPLAY", ["xsel", "--clipboard", "--output"]),
        (None, ["pbpaste"]),
        (None, ["termux-clipboard-get"]),
    ]
    WRITERS = [
        ("WAYLAND_DISPLAY", ["wl-copy"]),
        ("DISPLAY", ["xclip", "-selection", "clipboard", "-i"]),
        ("DISPLAY", ["xsel", "--clipboard", "--input"]),
        (None, ["pbcopy"]),
        (None, ["termux-clipboard-set"]),
    ]

    @staticmethod
    def _tools(table: list[tuple[Optional[str], list[str]]]) -> list[list[str]]:
        return [cmd for env, cmd in table if (env is None or os.environ.get(env)) and shutil.which(cmd[0])]

    @classmethod
    def get(cls) -> Optional[str]:
        """Texte du presse-papiers, ou None si aucun outil n'est disponible."""
        for cmd in cls._tools(cls.READERS):
            try:
                r = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, timeout=3)
            except (OSError, subprocess.SubprocessError):
                continue
            if r.returncode == 0:
                return r.stdout.decode("utf-8", "replace")
        return None

    @classmethod
    def set(cls, text: str) -> str:
        """Copie ``text`` ; retourne le moyen employé (nom de l'outil ou « OSC 52 »)."""
        for cmd in cls._tools(cls.WRITERS):
            try:
                # Pas de tube en sortie : xclip / wl-copy restent en arrière-plan pour servir la sélection.
                r = subprocess.run(cmd, input=text.encode("utf-8"), stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL, timeout=3)
            except (OSError, subprocess.SubprocessError):
                continue
            if r.returncode == 0:
                return cmd[0]
        payload = base64.b64encode(text.encode("utf-8")).decode("ascii")
        sys.stdout.write(f"\033]52;c;{payload}\a")
        sys.stdout.flush()
        return "OSC 52"


def parse_links(text: str, known: Iterable[Link] = ()) -> tuple[list[Link], int]:
    """Nouveaux liens reconnus dans ``text`` (sans doublon avec ``known``) et nombre d'URLs ignorées.

    Contrairement à ``UrlParser.extract``, ne journalise rien : utilisable sous curses.
    """
    seen = {ln.key for ln in known}
    found, ignored = [], 0
    for url in UrlParser.URL_RE.findall(text):
        link = UrlParser.parse(url)
        if link is None:
            ignored += 1
        elif link.key not in seen:
            seen.add(link.key)
            found.append(link)
    return found, ignored


def plural(n: int, word: str) -> str:
    return f"{n} {word}{'s' if n > 1 else ''}"


class Wizard(ABC):
    @abstractmethod
    def ask(self, settings: Settings, links_text: str) -> Optional[tuple[Settings, str]]:
        """Retourne les réglages validés et le texte des liens, ou None si l'utilisateur abandonne."""


# Touches de contrôle (le formulaire est en mode raw : Ctrl+C arrive comme un caractère).
CTRL_A, CTRL_C, CTRL_U, CTRL_V, CTRL_X, CTRL_Y = "\x01", "\x03", "\x15", "\x16", "\x18", "\x19"


class CursesWizard(Wizard):
    """Formulaire plein écran : ↑↓ ligne, ←→ valeur, Entrée démarrer ; écran « Liens » pour coller/copier."""

    def ask(self, settings: Settings, links_text: str) -> Optional[tuple[Settings, str]]:
        import curses
        self.c = curses
        self.links, _ = parse_links(links_text)
        self.status = ""
        chosen = curses.wrapper(self._loop, replace(settings))
        return None if chosen is None else (chosen, "\n".join(ln.url for ln in self.links))

    def _paste_clipboard(self) -> None:
        text = Clipboard.get()
        if text is None:
            self.status = ("Presse-papiers inaccessible (installez wl-clipboard, xclip ou xsel) : "
                           "collez avec Ctrl+Maj+V ou le clic du milieu dans l'écran Liens.")
            return
        added, ignored = parse_links(text, self.links)
        self.links += added
        self.status = (f"{plural(len(added), 'lien')} ajouté{'s' if len(added) > 1 else ''} depuis le presse-papiers"
                       + (f", {plural(ignored, 'URL')} non reconnue{'s' if ignored > 1 else ''}" if ignored else "")
                       + "." if added or ignored else "Aucun lien dans le presse-papiers.")

    def _copy(self, links: list[Link]) -> None:
        if not links:
            self.status = "Aucun lien à copier."
            return
        how = Clipboard.set("\n".join(ln.url for ln in links))
        self.status = f"{plural(len(links), 'lien')} copié{'s' if len(links) > 1 else ''} ({how})."

    def _read_key(self, scr: Any) -> Any:
        try:
            return scr.get_wch()
        except self.c.error:
            return None

    def _loop(self, scr: Any, s: Settings) -> Optional[Settings]:
        c = self.c
        try:
            c.curs_set(0)
        except c.error:
            pass
        c.raw()
        try:
            c.set_escdelay(25)
        except (AttributeError, c.error):
            pass
        colors = init_curses_colors(c)
        scr.keypad(True)
        choices = build_choices()
        rows: list[str] = ["links"] + [ch.key for ch in choices] + ["output_dir", "start", "quit"]
        cur = 1 if self.links else 0

        def enabled(row: str) -> bool:
            ch = next((x for x in choices if x.key == row), None)
            return ch.enabled(s) if ch else True

        def move(delta: int) -> int:
            i = cur
            for _ in range(len(rows)):
                i = (i + delta) % len(rows)
                if enabled(rows[i]):
                    return i
            return cur

        while True:
            scr.erase()
            h, w = scr.getmaxyx()
            if h < 20 or w < 60:
                put(scr, 0, 0, "Agrandissez la fenêtre (min 60x20) — q pour quitter", colors.red)
                scr.refresh()
                if scr.getch() in (ord("q"), 27):
                    return None
                continue
            count = len(self.links)
            put(scr, 0, 0, f" ♫ {APP_NAME} — Nouveau téléchargement ".ljust(w), colors.header)
            put(scr, 2, 3, f"{plural(count, 'vidéo')} trouvée{'s' if count > 1 else ''}." if count else
                "Aucun lien vidéo pour l'instant : ouvrez « Liens » pour en coller.",
                colors.bold if count else colors.yellow)
            put(scr, 3, 3, "Choisissez ce que vous voulez récupérer :", colors.dim)

            y = 5
            for i, row in enumerate(rows):
                selected = i == cur
                on = enabled(row)
                if row in ("start", "quit"):
                    if row == "start":
                        y += 1
                    label = "  ▶  Démarrer le téléchargement  " if row == "start" else "     Quitter      "
                    attr = (colors.button_on if selected else colors.button) if row == "start" else \
                           (colors.sel if selected else colors.dim)
                    put(scr, y, 6, label, attr)
                    y += 1
                    continue
                if row == "links":
                    name = "Liens"
                    value_txt = (f" {plural(count, 'vidéo')} " if count else " aucun ") + \
                                ("  (Entrée : voir, coller, copier)" if selected else "")
                elif row == "output_dir":
                    name, value = "Dossier", str(s.output_dir)
                    value_txt = f" {value} " + ("  (Entrée pour modifier)" if selected else "")
                else:
                    ch = next(x for x in choices if x.key == row)
                    name = ch.label
                    value_txt = f" ◀ {ch.options[ch.index_of(getattr(s, row))][1]} ▶ " if on else \
                                f"   {ch.options[ch.index_of(getattr(s, row))][1]}   "
                put(scr, y, 3, "›" if selected else " ", colors.cyan)
                put(scr, y, 5, f"{name:<15}", colors.bold if on else colors.disabled)
                put(scr, y, 21, value_txt, colors.sel if selected else (colors.value if on else colors.disabled))
                y += 1

            # Aide contextuelle
            row = rows[cur]
            ch = next((x for x in choices if x.key == row), None)
            help_txt = ch.help if ch else {
                "links": "Entrée ouvre la liste des liens : collez, ajoutez, retirez ou copiez des URL.",
                "output_dir": "Dossier où seront enregistrés les fichiers (créé si besoin).",
                "start": f"Récapitulatif : {s.describe()}",
                "quit": "Quitter sans rien télécharger.",
            }[row]
            if self.status:
                put(scr, h - 5, 3, self.status[: w - 6], colors.cyan)
            put(scr, h - 4, 3, help_txt[: w - 6], colors.yellow)
            put(scr, h - 2, 0, " ↑↓ ligne   ←→ valeur   Entrée valider   Ctrl+V coller les liens   "
                               "Ctrl+Y copier les liens   q quitter ".ljust(w), colors.footer)
            scr.refresh()

            key = self._read_key(scr)
            self.status = ""
            if key in (c.KEY_UP, "k"):
                cur = move(-1)
            elif key in (c.KEY_DOWN, "j", "\t"):
                cur = move(1)
            elif key in (c.KEY_LEFT, c.KEY_RIGHT, "h", "l", " ") and ch and enabled(row):
                step = -1 if key in (c.KEY_LEFT, "h") else 1
                i = (ch.index_of(getattr(s, row)) + step) % len(ch.options)
                setattr(s, row, ch.options[i][0])
            elif key == CTRL_V:
                self._paste_clipboard()
            elif key == CTRL_Y:
                self._copy(self.links)
            elif key in ("\n", "\r", c.KEY_ENTER):
                if row == "quit":
                    return None
                if row == "links":
                    self._links_screen(scr, colors)
                    continue
                if row == "output_dir":
                    new = self._edit(scr, y_of(rows, cur), str(s.output_dir), colors)
                    if new:
                        s.output_dir = Path(new).expanduser()
                    continue
                if not self.links:
                    self.status = "Ajoutez au moins un lien vidéo avant de démarrer."
                    cur = 0
                    continue
                return s
            elif key in ("q", "Q", "\x1b", CTRL_C):
                return None
            elif key == c.KEY_RESIZE:
                c.update_lines_cols()

    def _links_screen(self, scr: Any, colors: "CursesColors") -> None:
        """Liste des liens : saisie ou collage (terminal ou presse-papiers), retrait, copie."""
        c = self.c
        buf, sel, top = "", max(0, len(self.links) - 1), 0
        self.status = ""

        def commit() -> None:
            nonlocal buf, sel
            if not buf.strip():
                buf = ""
                return
            added, ignored = parse_links(buf, self.links)
            self.links += added
            if added:
                sel = len(self.links) - 1
                self.status = f"{plural(len(added), 'lien')} ajouté{'s' if len(added) > 1 else ''}."
            elif ignored:
                self.status = "URL non reconnue (site non pris en charge, ou pas une vidéo) — voir --sites."
            elif UrlParser.URL_RE.search(buf):
                self.status = "Lien déjà présent dans la liste."
            else:
                self.status = "Aucune URL dans le texte saisi."
            buf = ""

        while True:
            scr.erase()
            h, w = scr.getmaxyx()
            put(scr, 0, 0, f" ♫ {APP_NAME} — Liens vidéo ({len(self.links)}) ".ljust(w), colors.header)
            put(scr, 2, 3, "Tapez ou collez des liens (Ctrl+Maj+V, clic du milieu, ou Ctrl+V pour le "
                           "presse-papiers) :", colors.dim)
            room = max(10, w - 8)
            shown = buf.replace("\n", " ")[-room:]
            put(scr, 3, 3, "> ", colors.cyan)
            put(scr, 3, 5, shown, colors.bold)

            list_y, list_h = 5, max(1, h - 11)
            if not self.links:
                put(scr, list_y, 5, "(aucun lien pour l'instant)", colors.disabled)
            sel = min(sel, max(0, len(self.links) - 1))
            if sel < top:
                top = sel
            elif sel >= top + list_h:
                top = sel - list_h + 1
            for i, ln in enumerate(self.links[top: top + list_h]):
                n = top + i
                put(scr, list_y + i, 3, fit(f"{n + 1:>3}. {ln.site:<14} {ln.url}", w - 4),
                    colors.sel if n == sel else 0)
            if len(self.links) > list_h:
                put(scr, list_y + list_h, 3, f"… {top + 1}-{min(top + list_h, len(self.links))} "
                                             f"sur {len(self.links)}", colors.dim)
            if self.status:
                put(scr, h - 4, 3, self.status[: w - 6], colors.yellow)
            put(scr, h - 2, 0, " Entrée ajouter   ↑↓ choisir   Suppr retirer   Ctrl+V coller   Ctrl+Y copier "
                               "le lien   Ctrl+A copier tout   Ctrl+X vider   Échap retour ".ljust(w), colors.footer)
            try:
                c.curs_set(1)
            except c.error:
                pass
            scr.move(3, min(w - 1, 5 + len(shown)))
            scr.refresh()

            key = self._read_key(scr)
            # Collage par le terminal : tout le texte arrive d'un coup, on le lit avant de redessiner.
            scr.nodelay(True)
            keys = [key]
            while isinstance(keys[-1], str) and keys[-1] not in ("\x1b",):
                nxt = self._read_key(scr)
                if nxt is None:
                    break
                keys.append(nxt)
            scr.nodelay(False)

            for key in keys:
                if key is None:
                    continue
                if isinstance(key, str) and key in ("\n", "\r"):
                    commit()
                elif key == c.KEY_ENTER:
                    commit()
                elif isinstance(key, str) and key.isprintable():
                    buf += key
                    self.status = ""
                elif key in (c.KEY_BACKSPACE, "\x7f", "\b"):
                    buf = buf[:-1]
                elif key == CTRL_U:
                    buf = ""
                elif key == c.KEY_UP:
                    sel = max(0, sel - 1)
                elif key == c.KEY_DOWN:
                    sel = min(len(self.links) - 1, sel + 1) if self.links else 0
                elif key == c.KEY_PPAGE:
                    sel = max(0, sel - list_h)
                elif key == c.KEY_NPAGE:
                    sel = min(len(self.links) - 1, sel + list_h) if self.links else 0
                elif key == c.KEY_DC and self.links:
                    gone = self.links.pop(sel)
                    self.status = f"Retiré : {gone.url}"
                elif key == CTRL_V:
                    if buf.strip():
                        commit()
                    before = len(self.links)
                    self._paste_clipboard()
                    if len(self.links) > before:
                        sel = len(self.links) - 1
                elif key == CTRL_Y:
                    self._copy(self.links[sel: sel + 1])
                elif key == CTRL_A:
                    self._copy(self.links)
                elif key == CTRL_X:
                    n = len(self.links)
                    self.links.clear()
                    buf = ""
                    self.status = f"{plural(n, 'lien')} retiré{'s' if n > 1 else ''}." if n else ""
                elif key in ("\x1b", CTRL_C, c.KEY_F10):
                    if buf.strip():
                        commit()
                    try:
                        c.curs_set(0)
                    except c.error:
                        pass
                    return
                elif key == c.KEY_RESIZE:
                    c.update_lines_cols()

    def _edit(self, scr: Any, y: int, current: str, colors: "CursesColors") -> Optional[str]:
        c = self.c
        h, w = scr.getmaxyx()
        put(scr, y, 21, " " * (w - 22), 0)
        put(scr, y, 21, "> ", colors.cyan)
        c.echo()
        try:
            c.curs_set(1)
        except c.error:
            pass
        try:
            raw = scr.getstr(y, 23, max(10, w - 25))
            text = raw.decode("utf-8", "replace").strip() if isinstance(raw, bytes) else str(raw).strip()
        finally:
            c.noecho()
            try:
                c.curs_set(0)
            except c.error:
                pass
        return text or current


def y_of(rows: list[str], cur: int) -> int:
    """Ordonnée d'une ligne du formulaire (le bouton Démarrer est précédé d'une ligne vide)."""
    return 5 + cur + (1 if rows.index("start") <= cur else 0)


class TextWizard(Wizard):
    """Questions numérotées, pour l'interface texte."""

    def ask(self, settings: Settings, links_text: str) -> Optional[tuple[Settings, str]]:
        s = replace(settings)
        count = len(parse_links(links_text)[0])
        say(Ansi.c(f"\n{count} vidéo(s) trouvée(s). Réglages (Entrée = valeur proposée) :", "bold"))
        try:
            for ch in build_choices():
                if not ch.enabled(s):
                    continue
                say(Ansi.c(f"\n{ch.label}", "cyan", "bold") + Ansi.c(f"  — {ch.help}", "grey"))
                default = ch.index_of(getattr(s, ch.key))
                for i, (_, label) in enumerate(ch.options, 1):
                    mark = Ansi.c("●", "green") if i - 1 == default else " "
                    say(f"   {mark} {i}. {label}")
                while True:
                    ans = input(f"   Votre choix [{default + 1}] : ").strip()
                    if not ans:
                        break
                    if ans.isdigit() and 1 <= int(ans) <= len(ch.options):
                        setattr(s, ch.key, ch.options[int(ans) - 1][0])
                        break
                    warn(f"Tapez un nombre entre 1 et {len(ch.options)}.")
            ans = input(Ansi.c("\nDossier de sortie", "cyan", "bold") + f" [{s.output_dir}] : ").strip()
            if ans:
                s.output_dir = Path(ans).expanduser()
        except EOFError:
            return None
        say(f"\n{Ansi.c('Récapitulatif :', 'bold')} {s.describe()} → {s.output_dir}")
        return (s, links_text) if Prompter(False).confirm("Lancer le téléchargement ?") else None


def create_wizard(ui: str) -> Wizard:
    return CursesWizard() if ui == "curses" else TextWizard()


# ═════════════════════════════════════════════════════════════════════════════
#  Vues de progression (Strategy)
# ═════════════════════════════════════════════════════════════════════════════
@dataclass
class CursesColors:
    header: int = 0
    footer: int = 0
    bold: int = 0
    dim: int = 0
    disabled: int = 0
    value: int = 0
    sel: int = 0
    button: int = 0
    button_on: int = 0
    green: int = 0
    yellow: int = 0
    red: int = 0
    cyan: int = 0
    magenta: int = 0
    blue: int = 0


def init_curses_colors(c: Any) -> CursesColors:
    col = CursesColors(bold=c.A_BOLD, dim=c.A_DIM, disabled=c.A_DIM, sel=c.A_REVERSE,
                       header=c.A_REVERSE | c.A_BOLD, footer=c.A_REVERSE,
                       button=c.A_BOLD, button_on=c.A_REVERSE | c.A_BOLD)
    if not c.has_colors():
        return col
    c.start_color()
    try:
        c.use_default_colors()
        bg = -1
    except c.error:
        bg = c.COLOR_BLACK
    pairs = {
        1: (c.COLOR_BLACK, c.COLOR_CYAN), 2: (c.COLOR_GREEN, bg), 3: (c.COLOR_YELLOW, bg),
        4: (c.COLOR_RED, bg), 5: (c.COLOR_CYAN, bg), 6: (c.COLOR_MAGENTA, bg), 7: (c.COLOR_BLUE, bg),
        8: (c.COLOR_BLACK, c.COLOR_WHITE), 9: (c.COLOR_BLACK, c.COLOR_GREEN), 10: (c.COLOR_WHITE, bg),
    }
    for n, (fg, b) in pairs.items():
        c.init_pair(n, fg, b)
    cp = c.color_pair
    col.header = cp(1) | c.A_BOLD
    col.footer = cp(8)
    col.green, col.yellow, col.red = cp(2) | c.A_BOLD, cp(3), cp(4) | c.A_BOLD
    col.cyan, col.magenta, col.blue = cp(5) | c.A_BOLD, cp(6) | c.A_BOLD, cp(7) | c.A_BOLD
    col.value = cp(5)
    col.sel = cp(1) | c.A_BOLD
    col.button = cp(2) | c.A_BOLD
    col.button_on = cp(9) | c.A_BOLD
    col.dim = cp(10) | c.A_DIM
    col.disabled = cp(10) | c.A_DIM
    return col


def put(win: Any, y: int, x: int, text: str, attr: int = 0) -> None:
    """addstr tolérant : tronque et ignore les erreurs de bord d'écran."""
    import curses
    h, w = win.getmaxyx()
    if y < 0 or y >= h or x >= w:
        return
    text = text[: max(0, w - x - (1 if y == h - 1 else 0))]
    try:
        win.addstr(y, x, text, attr)
    except curses.error:
        pass


def fit(text: str, width: int) -> str:
    if width <= 0:
        return ""
    return text if len(text) <= width else text[: max(0, width - 1)] + "…"


@dataclass
class Summary:
    tracks: list[Track]
    elapsed: float
    cancelled: bool

    def count(self, state: State) -> int:
        return sum(1 for t in self.tracks if t.state is state)


class View(ABC):
    def __init__(self, store: TrackStore, bus: EventBus, config: Config):
        self.store, self.bus, self.config = store, bus, config

    @abstractmethod
    def run(self, manager: JobManager) -> Summary: ...

    @staticmethod
    def stats(tracks: list[Track]) -> tuple[float, dict[State, int]]:
        counts = {s: 0 for s in State}
        for t in tracks:
            counts[t.state] += 1
        return sum(t.overall for t in tracks) / max(len(tracks), 1), counts

    def summary(self, manager: JobManager) -> Summary:
        return Summary(self.store.snapshot(), time.monotonic() - manager.started_at,
                       manager.cancel_event.is_set())


class PlainView(View):
    """Sortie texte colorisée : une ligne par changement d'état + barre globale (TTY)."""

    STYLE = {State.PENDING: ("grey",), State.RESOLVING: ("blue",), State.DOWNLOADING: ("cyan",),
             State.CONVERTING: ("magenta",), State.DONE: ("green", "bold"), State.SKIPPED: ("yellow",),
             State.FAILED: ("red", "bold"), State.CANCELLED: ("yellow",)}

    def __init__(self, *a: Any):
        super().__init__(*a)
        self._tty = sys.stdout.isatty()
        self._lock = threading.Lock()
        self._uni = (sys.stdout.encoding or "").lower().startswith("utf")
        self.bus.subscribe(self._on_event)

    def _on_event(self, ev: TrackEvent) -> None:
        if ev.kind is not EventKind.STATE:
            return
        t = ev.track
        n = len(self.store.snapshot())
        extra = f"  {Ansi.c(t.message, 'red' if t.state is State.FAILED else 'grey')}" if t.message else ""
        line = f"[{t.index:>2}/{n}] {Ansi.c(f'{t.state.symbol} {t.state.label:<10}', *self.STYLE[t.state])} " \
               f"{t.display_title[:70]}{extra}"
        with self._lock:
            if self._tty:
                sys.stdout.write("\r\033[2K")
            say(line)

    def _status(self) -> str:
        tracks = self.store.snapshot()
        overall, c = self.stats(tracks)
        speed = sum(t.speed or 0 for t in tracks if t.state is State.DOWNLOADING)
        return (f"{Ansi.c(text_bar(overall, 30, self._uni), 'cyan')} {overall * 100:5.1f}%  "
                f"{Ansi.c('✔', 'green')} {c[State.DONE]}  {Ansi.c('↷', 'yellow')} {c[State.SKIPPED]}  "
                f"{Ansi.c('✖', 'red')} {c[State.FAILED]}  {Ansi.c('↓', 'cyan')} {c[State.DOWNLOADING]}  "
                f"{Ansi.c('♪', 'magenta')} {c[State.CONVERTING]}  {human_size(speed)}/s")

    def run(self, manager: JobManager) -> Summary:
        manager.start()
        try:
            while not manager.finished:
                if self._tty:
                    with self._lock:
                        sys.stdout.write("\r\033[2K" + self._status())
                        sys.stdout.flush()
                time.sleep(0.2)
        finally:
            manager.shutdown()
        if self._tty:
            sys.stdout.write("\r\033[2K")
        say(self._status())
        return self.summary(manager)


class CursesView(View):
    """Tableau de bord plein écran."""

    def __init__(self, *a: Any):
        super().__init__(*a)
        import curses
        self.c = curses
        self.offset = 0
        self.selected = 0
        self.follow = True
        self.uni = "utf" in (locale.getpreferredencoding(False) or "").lower()
        self.col = CursesColors()
        self.notice = ""

    def _state_attr(self, s: State) -> int:
        col = self.col
        return {State.PENDING: col.dim, State.RESOLVING: col.blue, State.DOWNLOADING: col.cyan,
                State.CONVERTING: col.magenta, State.DONE: col.green, State.SKIPPED: col.yellow,
                State.FAILED: col.red, State.CANCELLED: col.yellow}[s]

    def _draw(self, scr: Any, tracks: list[Track], manager: JobManager, finished: bool) -> None:
        col = self.col
        scr.erase()
        h, w = scr.getmaxyx()
        if h < 10 or w < 70:
            put(scr, 0, 0, "Fenêtre trop petite (min 70x10)", col.red)
            scr.refresh()
            return
        overall, counts = self.stats(tracks)
        elapsed = time.monotonic() - manager.started_at
        s = self.config.settings

        put(scr, 0, 0, fit(f" ♫ {APP_NAME} — {len(tracks)} vidéos — {s.describe()} → {self.config.output_dir} ", w)
            .ljust(w), col.header)

        bar_w = 12 if w >= 125 else (8 if w >= 100 else 5)
        info_w = 22
        title_w = max(10, w - (18 + 2 * (bar_w + 7) + 1 + info_w) - 1)
        put(scr, 1, 0, fit(f"{'#':>3} {'État':<13} {'Titre':<{title_w}} {'Téléchargement':<{bar_w + 7}}"
                           f"{'Conversion':<{bar_w + 7}} {'Infos':<{info_w}}", w), col.bold | self.c.A_UNDERLINE)

        top, list_h = 2, h - 7
        if self.follow:
            active = [i for i, t in enumerate(tracks) if not t.state.terminal and t.state is not State.PENDING]
            if active:
                self.selected = active[0]
        self.selected = max(0, min(self.selected, len(tracks) - 1))
        if self.selected < self.offset:
            self.offset = self.selected
        elif self.selected >= self.offset + list_h:
            self.offset = self.selected - list_h + 1

        for row, t in enumerate(tracks[self.offset:self.offset + list_h]):
            y, i = top + row, self.offset + row
            sel = i == self.selected and not self.follow
            sattr = self._state_attr(t.state)
            put(scr, y, 0, f"{t.index:>3}", col.sel if sel else col.dim)
            put(scr, y, 4, f"{t.state.symbol} {t.state.label:<11}", sattr)
            put(scr, y, 18, fit(t.display_title, title_w).ljust(title_w),
                col.sel if sel else (col.bold if t.state is State.DONE else 0))
            x = 18 + title_w + 1
            for frac, attr in ((t.dl_progress, col.cyan), (t.conv_progress, col.magenta)):
                if t.state in (State.SKIPPED, State.DONE):
                    frac = 1.0
                battr = col.red if t.state is State.FAILED else (attr if frac > 0 else col.dim)
                put(scr, y, x, text_bar(frac, bar_w, self.uni), battr)
                put(scr, y, x + bar_w, f" {frac * 100:3.0f}% ", col.dim)
                x += bar_w + 7
            if t.state is State.DOWNLOADING and t.speed:
                extra = f"{human_size(t.speed)}/s ETA {human_eta(t.eta)}"
            elif t.state is State.DONE:
                extra = f"{t.message} {human_size(t.size)}"
            else:
                extra = t.message
            put(scr, y, x + 1, fit(extra, info_w), col.red if t.state is State.FAILED else col.dim)

        if len(tracks) > list_h:
            put(scr, top, w - 1, "▲" if self.offset > 0 else " ", col.dim)
            put(scr, top + list_h - 1, w - 1, "▼" if self.offset + list_h < len(tracks) else " ", col.dim)

        y = h - 5
        put(scr, y, 0, ("─" if self.uni else "-") * w, col.dim)
        if tracks:
            t = tracks[self.selected]
            if t.state is State.FAILED:
                put(scr, y + 1, 0, fit(f" #{t.index} ERREUR : {t.message}", w), col.red)
            else:
                where = "  →  " + ", ".join(p.name for p in t.outputs) if t.outputs else ""
                put(scr, y + 1, 0, fit(f" #{t.index} {t.url}{where}", w), col.dim)
        if self.notice:
            put(scr, y + 1, 0, fit(f" {self.notice}", w).ljust(w), col.yellow)

        label = f" Global {overall * 100:5.1f}% "
        put(scr, y + 2, 0, label, col.bold)
        put(scr, y + 2, len(label), text_bar(overall, max(10, w - len(label) - 2), self.uni),
            col.green if finished else col.cyan)

        speed = sum(t.speed or 0 for t in tracks if t.state is State.DOWNLOADING)
        x = 1
        for txt, attr in ((f"✔ {counts[State.DONE]} terminées", col.green),
                          (f"↷ {counts[State.SKIPPED]} déjà là", col.yellow),
                          (f"✖ {counts[State.FAILED]} échecs", col.red),
                          (f"↓ {counts[State.DOWNLOADING]}", col.cyan),
                          (f"♪ {counts[State.CONVERTING]}", col.magenta),
                          (f"· {counts[State.PENDING]} en attente", col.dim),
                          (f"{human_size(speed)}/s", col.cyan),
                          (f"⏱ {human_eta(int(elapsed))}", col.dim)):
            put(scr, y + 3, x, txt, attr)
            x += len(txt) + 3

        if manager.cancel_event.is_set() and not finished:
            status = " Annulation en cours… "
        elif finished:
            status = " Terminé !   o ouvrir le dossier   v lire avec VLC   Entrée / q quitter "
        else:
            status = " q quitter   ↑↓ voir le détail d'une ligne   f suivi automatique "
        put(scr, h - 1, 0, fit(status, w).ljust(w - 1), col.footer)
        scr.refresh()

    def _loop(self, scr: Any, manager: JobManager) -> None:
        c = self.c
        try:
            c.curs_set(0)
        except c.error:
            pass
        self.col = init_curses_colors(c)
        scr.keypad(True)
        scr.timeout(100)
        manager.start()
        while True:
            finished = manager.finished
            self._draw(scr, self.store.snapshot(), manager, finished)
            if finished and manager.cancel_event.is_set():
                break
            key = scr.getch()
            if key == -1:
                continue
            if key in (ord("q"), ord("Q"), 27):
                if finished:
                    break
                manager.cancel()
            elif finished and key in (10, 13, c.KEY_ENTER):
                break
            elif finished and key in (ord("o"), ord("O"), ord("v"), ord("V")):
                self.notice = self._open_result(key in (ord("o"), ord("O")))
                continue
            elif key in (c.KEY_UP, ord("k"), c.KEY_DOWN, ord("j"), c.KEY_PPAGE, c.KEY_NPAGE):
                self.follow = False
                self.notice = ""
                self.selected += {c.KEY_UP: -1, ord("k"): -1, c.KEY_DOWN: 1, ord("j"): 1,
                                  c.KEY_PPAGE: -10, c.KEY_NPAGE: 10}[key]
            elif key in (ord("f"), ord("F")):
                self.follow = not self.follow
            elif key == c.KEY_RESIZE:
                c.update_lines_cols()

    def _open_result(self, folder: bool) -> str:
        """Touche o / v en fin de lot : fichier sélectionné en priorité, sinon tout le lot."""
        tracks = self.store.snapshot()
        sel = tracks[self.selected] if 0 <= self.selected < len(tracks) else None
        mine = [p for p in (sel.outputs if sel else []) if p.exists()]
        files = mine or finished_outputs(tracks)
        if folder:
            Opener.reveal(files[0] if files else self.config.output_dir)
            return f"Ouverture de {self.config.output_dir}…"
        if not files:
            return "Aucun fichier à lire."
        if Opener.vlc_command() is None:
            return "VLC est introuvable (paquet vlc, snap ou Flatpak org.videolan.VLC)."
        if not Opener.play_vlc(files):
            return "Impossible de lancer VLC."
        return f"VLC : {plural(len(files), 'fichier')}."

    def run(self, manager: JobManager) -> Summary:
        try:
            self.c.wrapper(self._loop, manager)
        finally:
            if not manager.finished:
                manager.cancel()
            manager.shutdown()
        return self.summary(manager)


def resolve_ui(kind: str) -> str:
    """auto → ncurses si terminal interactif, sinon texte. Les interfaces graphiques sont explicites."""
    if kind == "ncurses":
        return "curses"
    if kind != "auto":
        return kind
    interactive = sys.stdout.isatty() and sys.stdin.isatty() and os.environ.get("TERM", "dumb") != "dumb"
    if interactive and importlib.util.find_spec("curses") is not None:
        return "curses"
    return "plain"


def create_view(kind: str, store: TrackStore, bus: EventBus, config: Config) -> View:
    """Factory de vues."""
    if kind == "curses":
        try:
            return CursesView(store, bus, config)
        except ImportError:
            warn("Module curses indisponible : bascule en mode texte.")
    return PlainView(store, bus, config)


# ═════════════════════════════════════════════════════════════════════════════
#  Session et contrôleur graphique
# ═════════════════════════════════════════════════════════════════════════════
class Session:
    """Un lot de téléchargements : configuration + état + gestionnaire de tâches."""

    def __init__(self, settings: Settings, ids: "list[Link | str]", *, embed_cover: bool = True, retries: int = 3,
                 force: bool = False, log_file: Optional[Path] = None, verbose: bool = False,
                 downloader_factory: Optional[Callable[[threading.Event], Any]] = None):
        out = settings.output_dir.expanduser().resolve()
        out.mkdir(parents=True, exist_ok=True)
        self.settings = replace(settings, output_dir=out)
        self.config = Config(settings=self.settings, output_dir=out, tmp_dir=out / f".{APP_NAME}-tmp",
                             embed_cover=embed_cover, retries=max(0, retries), force=force)
        self.log_file = log_file or (out / f"{APP_NAME}.log")
        setup_logging(self.log_file, verbose)
        log.info("=== %s v%s — %d vidéos — %s → %s ===", APP_NAME, __version__, len(ids),
                 self.settings.describe(), out)
        self.bus = EventBus()
        links = [UrlParser.as_link(x) for x in ids]
        self.store = TrackStore([Track(i, ln.key, ln.url) for i, ln in enumerate(links, 1)], self.bus)
        self.manager = JobManager(self.store, self.config, Archive(out), downloader_factory)


class GuiController:
    """Logique commune aux interfaces graphiques (Qt, GTK) — le contrôleur du MVC.

    Les vues graphiques n'appellent jamais le pipeline directement : elles lisent des
    instantanés (``snapshot``) depuis leur propre minuterie, dans le thread de l'interface.
    """

    def __init__(self, settings: Settings, links_text: str, *, embed_cover: bool = True, retries: int = 3,
                 force: bool = False, log_file: Optional[Path] = None,
                 downloader_factory: Optional[Callable[[threading.Event], Any]] = None):
        self.settings = replace(settings)
        self.links_text = links_text
        self._opts = dict(embed_cover=embed_cover, retries=retries, force=force, log_file=log_file,
                          downloader_factory=downloader_factory)
        self.session: Optional[Session] = None
        self._summary_done = False

    # ── état ──
    @staticmethod
    def count_links(text: str) -> int:
        return len(UrlParser.extract_ids(text))

    @property
    def running(self) -> bool:
        return self.session is not None and not self.session.manager.finished

    @property
    def finished(self) -> bool:
        return self.session is not None and self.session.manager.finished

    def snapshot(self) -> list[Track]:
        return self.session.store.snapshot() if self.session else []

    def stats(self) -> tuple[float, dict[State, int]]:
        return View.stats(self.snapshot())

    def elapsed(self) -> float:
        return time.monotonic() - self.session.manager.started_at if self.session else 0.0

    def status_text(self) -> str:
        if not self.session:
            return "Prêt."
        overall, c = self.stats()
        speed = sum(t.speed or 0 for t in self.snapshot() if t.state is State.DOWNLOADING)
        parts = [f"✔ {c[State.DONE]} terminées", f"↷ {c[State.SKIPPED]} déjà là", f"✖ {c[State.FAILED]} échecs"]
        if self.running:
            parts += [f"↓ {c[State.DOWNLOADING]}", f"♪ {c[State.CONVERTING]}", f"· {c[State.PENDING]} en attente",
                      f"{human_size(speed)}/s"]
        parts.append(f"⏱ {human_eta(int(self.elapsed()))}")
        if self.session.manager.cancel_event.is_set():
            parts.insert(0, "Annulation…" if self.running else "Annulé")
        return "   ".join(parts)

    # ── actions ──
    def start(self, settings: Settings, links_text: str) -> tuple[bool, str]:
        if self.running:
            return False, "Un téléchargement est déjà en cours."
        ids = UrlParser.extract(links_text)
        if not ids:
            return False, ("Aucun lien vidéo reconnu (YouTube, Vimeo, ARTE… : voir generic-video-downloader --sites). "
                           "Collez des liens dans la zone « Liens ».")
        self.settings, self.links_text = replace(settings), links_text
        try:
            self.session = Session(self.settings, ids, **self._opts)
        except OSError as exc:
            return False, f"Dossier de sortie inutilisable : {exc}"
        self.session.manager.start()
        self._summary_done = False
        return True, f"{len(ids)} vidéos — {self.settings.describe()}"

    def cancel(self) -> None:
        if self.session:
            self.session.manager.cancel()

    def poll_finished_once(self) -> bool:
        """Vrai une seule fois, au moment où le lot se termine (pour notifier l'utilisateur)."""
        if self.finished and not self._summary_done:
            self._summary_done = True
            self.session.manager.shutdown()
            return True
        return False

    def shutdown(self) -> None:
        if self.session:
            self.session.manager.cancel() if self.running else None
            self.session.manager.shutdown()

    @property
    def output_dir(self) -> Path:
        return self.session.config.output_dir if self.session else self.settings.output_dir.expanduser()


# ═════════════════════════════════════════════════════════════════════════════
#  Application (Facade)
# ═════════════════════════════════════════════════════════════════════════════
def print_sites() -> None:
    """Affiche les sites autorisés, par catégorie (--sites)."""
    say(Ansi.c("Sites pris en charge", "bold", "underline"))
    for category, sites in sites_by_category().items():
        say()
        say(Ansi.c(category, "bold", "cyan"))
        for site in sites:
            say(f"  {site.name:<28} {Ansi.c(' '.join(site.domains), 'grey')}")
    say()
    say(Ansi.c("Reconnus sur tout domaine", "bold", "cyan"))
    say("  PeerTube                     …/w/<id>, …/videos/watch/<uuid>")
    say("  IPFS                         …/ipfs/<cid>")
    if UrlParser.extra_domains:
        say()
        say(Ansi.c("Ajoutés par --allow-domain", "bold", "cyan"))
        for d in UrlParser.extra_domains:
            say(f"  {d}")
    say()
    say(Ansi.c("Les vidéos protégées par DRM et les replays géobloqués hors de leur pays échouent "
               "(limite de yt-dlp, pas de contournement).", "grey"))


PROGRAM_BACKENDS = {
    f"{APP_NAME}{suffix}": ui for suffix, ui in (
        ("", "auto"), ("-ncurses", "curses"), ("-curses", "curses"), ("-tui", "curses"),
        ("-plain", "plain"), ("-text", "plain"), ("-qt", "qt"), ("-gtk", "gtk"))
}
UI_CHOICES = ["auto", "curses", "ncurses", "plain", "qt", "gtk"]


def backend_from_program(argv0: str) -> str:
    """Le nom d'appel (lien symbolique) choisit l'interface : generic-video-downloader-qt.py → qt, etc."""
    name = Path(argv0).name
    for suffix in (".py", ".pyw"):
        if name.endswith(suffix):
            name = name[: -len(suffix)]
    return PROGRAM_BACKENDS.get(name.replace("_", "-"), "auto")


class Application:
    def __init__(self, args: argparse.Namespace, argv0: Optional[str] = None):
        self.args = args
        requested = args.ui or backend_from_program(argv0 if argv0 is not None else sys.argv[0])
        self.ui = "curses" if requested == "ncurses" else requested

    def _collect_text(self, read_stdin: bool) -> str:
        chunks: list[str] = list(self.args.urls)
        files = [Path(f) for f in self.args.file]
        if not chunks and not files:
            files += [p for p in (Path.cwd() / DEFAULT_LINKS_FILE, SCRIPT_DIR / DEFAULT_LINKS_FILE)
                      if p.exists()][:1]
        for f in files:
            try:
                chunks.append(f.read_text(encoding="utf-8", errors="replace"))
                info(f"Liens lus depuis {Ansi.c(str(f), 'bold')}")
            except OSError as exc:
                raise VideoDownloaderError(f"Lecture de {f} impossible : {exc}")
        if read_stdin and not chunks and not sys.stdin.isatty():
            chunks.append(sys.stdin.read())
        return "\n".join(chunks)

    def _settings_from_args(self) -> Settings:
        a = self.args
        d = Settings()
        return Settings(mode=a.mode or d.mode, audio_format=a.audio_format or d.audio_format,
                        audio_bitrate=a.bitrate or d.audio_bitrate,
                        video_format=a.video_format or d.video_format,
                        video_quality=a.quality or d.video_quality,
                        output_dir=a.output or d.output_dir, jobs=a.jobs or d.jobs)

    def _wizard_wanted(self) -> bool:
        a = self.args
        if a.no_wizard or not sys.stdin.isatty() or not sys.stdout.isatty():
            return False
        return a.wizard or not any((a.mode, a.audio_format, a.video_format, a.quality, a.bitrate))

    @staticmethod
    def _install_signals(manager: JobManager) -> None:
        def handler(signum: int, frame: Any) -> None:
            if manager.cancel_event.is_set():
                os._exit(EXIT_CANCELLED)  # 2ᵉ Ctrl+C : sortie immédiate
            manager.cancel()
        signal.signal(signal.SIGINT, handler)
        signal.signal(signal.SIGTERM, handler)

    @staticmethod
    def _print_summary(summary: Summary) -> None:
        say()
        say(Ansi.c("Récapitulatif", "bold", "underline"))
        style = {State.DONE: ("green",), State.SKIPPED: ("yellow",), State.FAILED: ("red",),
                 State.CANCELLED: ("yellow", "dim")}
        for t in summary.tracks:
            st = Ansi.c(f"{t.state.symbol} {t.state.label:<10}", *style.get(t.state, ("grey",)))
            names = " | ".join(p.name for p in t.outputs) or t.display_title
            msg = f"  {Ansi.c(t.message, 'red')}" if t.state is State.FAILED else ""
            say(f"  {t.index:>2}. {st} {names}{msg}")
        say()
        say(f"  {Ansi.c(str(summary.count(State.DONE)), 'green', 'bold')} réussies, "
            f"{Ansi.c(str(summary.count(State.SKIPPED)), 'yellow', 'bold')} déjà présentes, "
            f"{Ansi.c(str(summary.count(State.FAILED)), 'red', 'bold')} échecs, "
            f"{Ansi.c(str(summary.count(State.CANCELLED)), 'yellow')} annulées — "
            f"durée {human_eta(int(summary.elapsed))}.")

    # ── interfaces graphiques ──
    def _run_gui(self) -> int:
        a = self.args
        links = UrlParser.extract(self._collect_text(read_stdin=False))
        controller = GuiController(self._settings_from_args(), "\n".join(ln.url for ln in links),
                                   embed_cover=not a.no_cover, retries=a.retries, force=a.force, log_file=a.log)
        info(f"Ouverture de l'interface {self.ui.upper()}…")
        if self.ui == "qt":
            from generic_video_downloader.ui_qt import run_qt
            return run_qt(controller)
        from generic_video_downloader.ui_gtk import run_gtk
        return run_gtk(controller)

    def run(self) -> int:
        a = self.args
        UrlParser.allow_domains(a.allow_domain)
        if a.sites:
            print_sites()
            return EXIT_OK
        banner()
        if self.ui in ("qt", "gtk") and not has_display() and not a.check_deps:
            warn(f"Aucun affichage graphique (DISPLAY / WAYLAND_DISPLAY) : interface {self.ui} indisponible, "
                 "bascule sur l'interface terminal.")
            self.ui = "auto"
        ui = resolve_ui(self.ui)
        DependencyManager(Prompter(a.yes), ui, install_optional=a.check_deps).ensure()
        if a.check_deps:
            success("Toutes les dépendances obligatoires sont présentes.")
            return EXIT_OK
        if ui in ("qt", "gtk"):
            self.ui = ui
            return self._run_gui()

        no_links = ("Aucune URL vidéo reconnue : passez des URLs, -f fichier.txt, ou créez links.txt "
                    "(sites pris en charge : --sites).")
        ids = UrlParser.extract(self._collect_text(read_stdin=True))
        wizard = self._wizard_wanted()
        # L'assistant ncurses permet de coller des liens : il s'ouvre même sans lien.
        if not ids and not (wizard and ui == "curses"):
            error(no_links)
            return EXIT_USAGE

        settings = self._settings_from_args()
        if wizard:
            chosen = create_wizard(ui).ask(settings, "\n".join(ln.url for ln in ids))
            if chosen is None:
                info("Abandon, rien n'a été téléchargé.")
                return EXIT_OK
            settings, text = chosen
            ids = UrlParser.extract(text)
            if not ids:
                error(no_links)
                return EXIT_USAGE
        if a.limit:
            ids = ids[: a.limit]

        session = Session(settings, ids, embed_cover=not a.no_cover, retries=a.retries, force=a.force,
                          log_file=a.log, verbose=a.verbose and ui == "plain")
        info(f"{len(ids)} vidéos — {Ansi.c(settings.describe(), 'bold')} → "
             f"{Ansi.c(str(session.config.output_dir), 'bold')}")
        info(f"Journal détaillé : {Ansi.c(str(session.log_file), 'grey')}")
        self._install_signals(session.manager)
        summary = create_view(ui, session.store, session.bus, session.config).run(session.manager)
        self._print_summary(summary)
        if summary.cancelled:
            return EXIT_CANCELLED
        return EXIT_PARTIAL if summary.count(State.FAILED) else EXIT_OK


def parse_args(argv: Optional[list[str]] = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        prog=APP_NAME,
        description="Télécharge des vidéos (YouTube, Dailymotion, Vimeo, PeerTube, ARTE, France.tv, replays TV…) "
                    "en audio et/ou vidéo (interfaces ncurses, Qt, GTK).",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="L'interface dépend du nom d'appel : generic-video-downloader / generic-video-downloader-ncurses (terminal), generic-video-downloader-qt, generic-video-downloader-gtk.\n"
               "Sans option de format, un assistant interactif s'ouvre.\n\nExemples :\n"
               "  %(prog)s                                   # assistant + links.txt\n"
               "  %(prog)s -m audio -a mp3 -b 320            # tout en MP3 320 kb/s\n"
               "  %(prog)s -m video -v mp4 -q 720 URL...     # vidéos MP4 720p\n"
               "  %(prog)s --ui qt                           # fenêtre Qt\n"
               "  %(prog)s --sites                           # sites pris en charge\n"
               "  %(prog)s --allow-domain tv.exemple.org URL # Owncast/PeerTube auto-hébergé\n")
    g = p.add_argument_group("source")
    g.add_argument("urls", nargs="*", help="URLs vidéo (ou texte contenant des URLs) ; voir --sites")
    g.add_argument("-f", "--file", action="append", default=[], metavar="FICHIER",
                   help="fichier contenant des liens (répétable, défaut : links.txt)")
    g.add_argument("--limit", type=int, default=0, help="ne traiter que les N premières vidéos")
    g.add_argument("--sites", action="store_true", help="lister les sites pris en charge puis quitter")
    g.add_argument("--allow-domain", action="append", default=[], metavar="DOMAINE",
                   help="autoriser aussi ce domaine (répétable ; ex. instance Owncast ou MediaGoblin)")
    g = p.add_argument_group("sortie")
    g.add_argument("-m", "--mode", choices=list(MODES), help="audio, video ou both (défaut : audio)")
    g.add_argument("-a", "--audio-format", choices=list(AUDIO_FORMATS), help="format audio (défaut : mp3)")
    g.add_argument("-b", "--bitrate", choices=AUDIO_BITRATES, help="qualité audio en kb/s (défaut : 192)")
    g.add_argument("-v", "--video-format", choices=list(VIDEO_FORMATS), help="format vidéo (défaut : mp4)")
    g.add_argument("-q", "--quality", choices=VIDEO_QUALITIES, help="hauteur max de la vidéo (défaut : 1080)")
    g.add_argument("-o", "--output", type=Path, help=f"dossier de sortie (défaut : {DEFAULT_OUTPUT})")
    g.add_argument("--no-cover", action="store_true", help="ne pas intégrer la miniature comme pochette")
    g.add_argument("--force", action="store_true", help="refaire même si le fichier existe déjà")
    g = p.add_argument_group("exécution")
    g.add_argument("-j", "--jobs", type=int, choices=range(1, 9), metavar="1-8",
                   help="téléchargements simultanés (défaut : 3)")
    g.add_argument("-r", "--retries", type=int, default=3, help="nouvelles tentatives par vidéo (défaut : 3)")
    g.add_argument("--ui", choices=UI_CHOICES,
                   help="interface ; par défaut déduite du nom d'appel (generic-video-downloader-qt → qt…), sinon ncurses")
    g.add_argument("--wizard", action="store_true", help="forcer l'assistant même avec des options")
    g.add_argument("--no-wizard", action="store_true", help="ne jamais afficher l'assistant")
    g.add_argument("-y", "--yes", action="store_true", help="oui à toutes les questions d'installation")
    g.add_argument("--check-deps", action="store_true", help="vérifier/installer les dépendances puis quitter")
    g.add_argument("--log", type=Path, help="fichier journal (défaut : <sortie>/generic-video-downloader.log)")
    g.add_argument("--verbose", action="store_true", help="journal détaillé sur stderr (mode plain)")
    g.add_argument("--no-color", action="store_true", help="désactiver les couleurs")
    p.add_argument("-V", "--version", action="version", version=f"%(prog)s {__version__}")
    return p.parse_args(argv)


def main(argv: Optional[list[str]] = None) -> int:
    try:
        locale.setlocale(locale.LC_ALL, "")
    except locale.Error:
        pass
    args = parse_args(argv)
    if args.no_color:
        Ansi.enabled = False
    try:
        return Application(args).run()
    except DependencyError as exc:
        error(str(exc))
        return EXIT_DEPS
    except VideoDownloaderError as exc:
        error(str(exc))
        return EXIT_USAGE
    except KeyboardInterrupt:
        error("Interrompu.")
        return EXIT_CANCELLED
