#!/usr/bin/env bash
# ─────────────────────────────────────────────────────────────────────────────
#  install.sh — installation de generic-video-downloader
#  (téléchargeur audio / vidéo : YouTube, Vimeo, PeerTube, ARTE, replays TV…)
#
#  1. vérifie Python ≥ 3.9
#  2. crée les liens symboliques du projet :
#       generic-video-downloader.py  generic-video-downloader-ncurses.py
#       generic-video-downloader-qt.py  generic-video-downloader-gtk.py
#         →  generic_video_downloader_launcher.py
#     (le nom d'appel choisit l'interface)
#  3. installe les dépendances de chaque interface demandée en déléguant à
#     « generic-video-downloader-<ui>.py --check-deps » (yt-dlp, ffmpeg, PySide6, GTK…)
#  4. crée les commandes generic-video-downloader, generic-video-downloader-ncurses,
#     generic-video-downloader-qt, generic-video-downloader-gtk dans <prefix>/bin
#  5. ajoute des raccourcis au menu des applications pour Qt et GTK
#
#  ./install.sh --help pour les options.
# ─────────────────────────────────────────────────────────────────────────────
set -Eeuo pipefail

PROJECT_DIR="$(cd -- "$(dirname -- "$(readlink -f -- "${BASH_SOURCE[0]}")")" && pwd)"
readonly PROJECT_DIR
readonly LAUNCHER="generic_video_downloader_launcher.py"
readonly LINKS=(generic-video-downloader generic-video-downloader-ncurses generic-video-downloader-qt generic-video-downloader-gtk)
readonly DESKTOP_IDS=(generic-video-downloader-qt generic-video-downloader-gtk)

PREFIX="${HOME}/.local"
DATA_HOME="${XDG_DATA_HOME:-${HOME}/.local/share}"
BACKENDS=()
ASSUME_YES=0   # transmis à generic-video-downloader (--yes)
DO_BIN=1
DO_DESKTOP=1
DO_DEPS=1
UNINSTALL=0
PURGE=0

# ── Affichage ────────────────────────────────────────────────────────────────
if [[ -t 1 && -z "${NO_COLOR:-}" ]]; then
    C_RESET=$'\e[0m' C_BOLD=$'\e[1m' C_RED=$'\e[31m' C_GREEN=$'\e[32m'
    C_YELLOW=$'\e[33m' C_CYAN=$'\e[36m' C_MAGENTA=$'\e[35m' C_GREY=$'\e[90m'
else
    C_RESET='' C_BOLD='' C_RED='' C_GREEN='' C_YELLOW='' C_CYAN='' C_MAGENTA='' C_GREY=''
fi
step()  { printf '\n%s==>%s %s%s%s\n' "$C_MAGENTA$C_BOLD" "$C_RESET" "$C_BOLD" "$*" "$C_RESET"; }
info()  { printf '%sℹ%s %s\n' "$C_CYAN$C_BOLD" "$C_RESET" "$*"; }
ok()    { printf '%s✔%s %s\n' "$C_GREEN$C_BOLD" "$C_RESET" "$*"; }
warn()  { printf '%s⚠ %s%s\n' "$C_YELLOW$C_BOLD" "$*" "$C_RESET" >&2; }
die()   { printf '%s✖ %s%s\n' "$C_RED$C_BOLD" "$*" "$C_RESET" >&2; exit "${2:-1}"; }
trap 'die "Erreur inattendue ligne $LINENO (commande : $BASH_COMMAND)"' ERR

usage() {
    cat <<EOF
${C_BOLD}Usage :${C_RESET} ./install.sh [options]

Interfaces (cumulables, défaut : ncurses) :
  --ncurses            interface terminal (toujours disponible)
  --qt                 interface graphique Qt (PySide6, ~100 Mo via pip)
  --gtk                interface graphique GTK 4 (paquets système PyGObject)
  --all                les trois

Options :
  --prefix DIR         où créer bin/generic-video-downloader* (défaut : ~/.local)
  --no-bin             ne pas créer les commandes dans <prefix>/bin
  --no-desktop         ne pas créer les raccourcis du menu des applications
  --no-deps            ne pas vérifier/installer les dépendances
  -y, --yes            répondre oui à toutes les questions
  --uninstall          retirer commandes, raccourcis et liens symboliques
  --purge              avec --uninstall : supprimer aussi .venv et .venv-system
  -h, --help           afficher cette aide

Exemples :
  ./install.sh                  # ncurses seulement
  ./install.sh --qt -y          # ncurses + Qt, sans questions
  ./install.sh --all            # ncurses + Qt + GTK
  ./install.sh --uninstall --purge
EOF
}

# ── Arguments ────────────────────────────────────────────────────────────────
while (($#)); do
    case "$1" in
        --ncurses|--curses) BACKENDS+=(ncurses) ;;
        --qt)               BACKENDS+=(qt) ;;
        --gtk)              BACKENDS+=(gtk) ;;
        --all)              BACKENDS+=(ncurses qt gtk) ;;
        --prefix)           [[ $# -ge 2 ]] || die "--prefix attend un dossier" 3; PREFIX="$2"; shift ;;
        --prefix=*)         PREFIX="${1#*=}" ;;
        --no-bin)           DO_BIN=0 ;;
        --no-desktop)       DO_DESKTOP=0 ;;
        --no-deps)          DO_DEPS=0 ;;
        -y|--yes)           ASSUME_YES=1 ;;
        --uninstall)        UNINSTALL=1 ;;
        --purge)            PURGE=1 ;;
        -h|--help)          usage; exit 0 ;;
        *)                  usage >&2; die "Option inconnue : $1" 3 ;;
    esac
    shift
done
((${#BACKENDS[@]})) || BACKENDS=(ncurses)
# dédoublonnage en gardant l'ordre ; ncurses toujours inclus
mapfile -t BACKENDS < <(printf '%s\n' ncurses "${BACKENDS[@]}" | awk '!seen[$0]++')
PREFIX="${PREFIX/#\~/$HOME}"
BIN_DIR="${PREFIX}/bin"
APP_DIR="${DATA_HOME}/applications"

# ── Désinstallation ──────────────────────────────────────────────────────────
uninstall() {
    step "Désinstallation"
    local name f
    for name in "${LINKS[@]}"; do
        f="${BIN_DIR}/${name}"
        if [[ -L "$f" && "$(readlink -f -- "$f")" == "${PROJECT_DIR}/${LAUNCHER}" ]]; then
            rm -f -- "$f" && ok "supprimé : $f"
        fi
        f="${PROJECT_DIR}/${name}.py"
        if [[ -L "$f" ]]; then rm -f -- "$f" && ok "supprimé : $f"; fi
    done
    for name in "${DESKTOP_IDS[@]}"; do
        f="${APP_DIR}/${name}.desktop"
        if [[ -f "$f" ]] && grep -q "^X-Generic-Video-Downloader=1" "$f"; then
            rm -f -- "$f" && ok "supprimé : $f"
        fi
    done
    command -v update-desktop-database >/dev/null && update-desktop-database "$APP_DIR" 2>/dev/null || true
    if ((PURGE)); then
        for f in "${PROJECT_DIR}/.venv" "${PROJECT_DIR}/.venv-system" "${PROJECT_DIR}/.venv-gtk"; do
            if [[ -d "$f" ]]; then rm -rf -- "$f" && ok "supprimé : $f"; fi
        done
    fi
    ok "Désinstallation terminée (vos fichiers téléchargés ne sont pas touchés)."
}

# ── Installation ─────────────────────────────────────────────────────────────
check_python() {
    step "Python"
    command -v python3 >/dev/null || die "python3 introuvable : installez Python ≥ 3.9" 2
    python3 - <<'PY' || die "Python ≥ 3.9 requis (trouvé : $(python3 --version 2>&1))" 2
import sys
sys.exit(0 if sys.version_info >= (3, 9) else 1)
PY
    ok "$(python3 --version) ($(command -v python3))"
    [[ -f "${PROJECT_DIR}/${LAUNCHER}" ]] || die "${LAUNCHER} introuvable dans ${PROJECT_DIR}" 2
    chmod +x "${PROJECT_DIR}/${LAUNCHER}"
}

make_local_links() {
    step "Liens symboliques du projet"
    local name target
    for name in "${LINKS[@]}"; do
        target="${PROJECT_DIR}/${name}.py"
        if [[ -e "$target" && ! -L "$target" ]]; then
            warn "${target} existe et n'est pas un lien symbolique : ignoré"
            continue
        fi
        ln -sfn -- "${LAUNCHER}" "$target"     # lien relatif : le projet reste déplaçable
        ok "${name}.py → ${LAUNCHER}"
    done
}

install_deps() {
    step "Dépendances"
    local ui yes_flag=()
    ((ASSUME_YES)) && yes_flag=(--yes)
    for ui in "${BACKENDS[@]}"; do
        info "Interface ${C_BOLD}${ui}${C_RESET} : vérification des dépendances…"
        if "${PROJECT_DIR}/generic-video-downloader-${ui}.py" --check-deps "${yes_flag[@]}"; then
            ok "interface ${ui} prête"
        else
            local rc=$?
            if [[ "$ui" == ncurses ]]; then
                die "Les dépendances de base ne sont pas installées (code $rc)." 2
            fi
            warn "Interface ${ui} non installée (code $rc) : les autres restent utilisables."
            INSTALLED_FAILED+=("$ui")
        fi
    done
}

make_bin_links() {
    step "Commandes dans ${BIN_DIR}"
    mkdir -p -- "$BIN_DIR"
    local name f
    for name in "${LINKS[@]}"; do
        f="${BIN_DIR}/${name}"
        if [[ -e "$f" && ! -L "$f" ]]; then
            warn "${f} existe et n'est pas un lien symbolique : ignoré"
            continue
        fi
        # On pointe vers le lien du projet (generic-video-downloader-qt.py…) : le nom reste reconnu,
        # et le lanceur retrouve le projet en résolvant les liens.
        ln -sfn -- "${PROJECT_DIR}/${name}.py" "$f"
        ok "${name} → ${PROJECT_DIR}/${name}.py"
    done
    case ":${PATH}:" in
        *":${BIN_DIR}:"*) ;;
        *) warn "${BIN_DIR} n'est pas dans votre PATH. Ajoutez à ~/.bashrc ou ~/.zshrc :"
           # shellcheck disable=SC2016  # $PATH doit rester littéral dans la ligne à copier
           printf '      export PATH="%s:$PATH"\n' "$BIN_DIR" ;;
    esac
}

write_desktop() {   # write_desktop <id> <nom> <commentaire>
    local id="$1" name="$2" comment="$3" exec_path download_dir
    if ((DO_BIN)); then exec_path="${BIN_DIR}/${id}"; else exec_path="${PROJECT_DIR}/${id}.py"; fi
    # Dossier « Téléchargements » réel de l'utilisateur, quelle que soit la langue du bureau.
    download_dir="$(xdg-user-dir DOWNLOAD 2>/dev/null || true)"
    [[ -n "$download_dir" && "$download_dir" != "$HOME" ]] || download_dir="${HOME}/Downloads"
    cat > "${APP_DIR}/${id}.desktop" <<EOF
[Desktop Entry]
Type=Application
Version=1.0
Name=${name}
GenericName=Téléchargeur vidéo
Comment=${comment}
Exec="${exec_path}" -o "${download_dir}/generic-video-downloader"
Path=${HOME}
Icon=folder-download
Terminal=false
Categories=AudioVideo;Audio;Video;Network;
Keywords=youtube;vimeo;dailymotion;peertube;replay;mp3;audio;video;download;télécharger;
StartupNotify=true
X-Generic-Video-Downloader=1
EOF
    ok "${APP_DIR}/${id}.desktop"
}

make_desktop() {
    local gui=0 ui
    for ui in "${BACKENDS[@]}"; do [[ "$ui" == qt || "$ui" == gtk ]] && gui=1; done
    ((gui)) || return 0
    step "Raccourcis du menu des applications"
    mkdir -p -- "$APP_DIR"
    for ui in "${BACKENDS[@]}"; do
        [[ " ${INSTALLED_FAILED[*]:-} " == *" ${ui} "* ]] && continue
        case "$ui" in
            qt)  write_desktop generic-video-downloader-qt  "generic-video-downloader (Qt)"  "Télécharger l'audio ou la vidéo de YouTube, Vimeo, ARTE, PeerTube, replays TV…" ;;
            gtk) write_desktop generic-video-downloader-gtk "generic-video-downloader (GTK)" "Télécharger l'audio ou la vidéo de YouTube, Vimeo, ARTE, PeerTube, replays TV…" ;;
        esac
    done
    command -v update-desktop-database >/dev/null && update-desktop-database "$APP_DIR" 2>/dev/null || true
}

summary() {
    step "Terminé"
    local ui cmd
    for ui in "${BACKENDS[@]}"; do
        [[ " ${INSTALLED_FAILED[*]:-} " == *" ${ui} "* ]] && continue
        if ((DO_BIN)); then cmd="generic-video-downloader-${ui}"; else cmd="${PROJECT_DIR}/generic-video-downloader-${ui}.py"; fi
        printf '  %s%-16s%s %s\n' "$C_GREEN$C_BOLD" "$ui" "$C_RESET" "$cmd"
    done
    if ((DO_BIN)); then cmd="generic-video-downloader"; else cmd="${PROJECT_DIR}/generic-video-downloader.py"; fi
    printf '\n  %s%-17s%s %s  (interface par défaut : ncurses dans un terminal)\n' "$C_BOLD" "défaut" "$C_RESET" "$cmd"
    printf '  %sDésinstaller : %s/install.sh --uninstall [--purge]%s\n' "$C_GREY" "$PROJECT_DIR" "$C_RESET"
}

main() {
    printf '%s════════════════════════════════════════════════════════════%s\n' "$C_MAGENTA" "$C_RESET"
    printf '%s  ♫  Installation de generic-video-downloader%s   (%s)\n' "$C_MAGENTA$C_BOLD" "$C_RESET" "$PROJECT_DIR"
    printf '%s════════════════════════════════════════════════════════════%s\n' "$C_MAGENTA" "$C_RESET"
    if ((UNINSTALL)); then uninstall; exit 0; fi
    INSTALLED_FAILED=()
    info "Interfaces demandées : ${BACKENDS[*]}"
    check_python
    make_local_links
    ((DO_DEPS)) && install_deps
    ((DO_BIN)) && make_bin_links
    ((DO_DESKTOP)) && make_desktop
    summary
}

main
