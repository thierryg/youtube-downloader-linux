# -*- coding: utf-8 -*-
"""Interface graphique GTK 4 (PyGObject) de generic-video-downloader — lancée via generic-video-downloader-gtk.py ou --ui gtk.

Compatible GTK ≥ 4.0 (Ubuntu 22.04 fournit la 4.6) : seules des API présentes depuis 4.0
sont utilisées. Les widgets sont mis à jour par GLib.timeout_add dans le thread principal.
"""
from __future__ import annotations

import signal
import sys
from html import escape
from pathlib import Path
from typing import Callable, Optional

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gio, GLib, Gtk, Pango  # noqa: E402

from generic_video_downloader.core import (APP_NAME, DEFAULT_OUTPUT, GuiController, Opener, Settings,  # noqa: E402
                                           State, Track, __version__, build_choices, finished_outputs,
                                           human_eta, human_size)

STATE_COLORS = {
    State.PENDING: "#7f8c8d", State.RESOLVING: "#2c6fbb", State.DOWNLOADING: "#0a84a5",
    State.CONVERTING: "#8e44ad", State.DONE: "#2e7d32", State.SKIPPED: "#b7950b",
    State.FAILED: "#c62828", State.CANCELLED: "#b7950b",
}
CSS = b"""
.ytg-title { font-weight: bold; }
.ytg-header label { font-weight: bold; opacity: 0.75; }
progressbar.dl progress { background-color: #0a84a5; }
progressbar.conv progress { background-color: #8e44ad; }
progressbar.global progress { background-color: #2e7d32; }
progressbar trough, progressbar progress { min-height: 10px; }
.ytg-start { font-weight: bold; padding: 6px 18px; }
.ytg-list row { padding: 0; }
"""

COL_WIDTHS = (36, 130, -1, 150, 150, 210, 34)  # -1 : extensible ; dernière colonne : bouton « dossier »


def _cell(widget: Gtk.Widget, width: int) -> Gtk.Widget:
    if width > 0:
        widget.set_size_request(width, -1)
    else:
        widget.set_hexpand(True)
    return widget


class TrackRow(Gtk.ListBoxRow):
    """Une ligne du tableau : #, état, titre, 2 jauges, infos."""

    def __init__(self, track: Track, on_reveal: Optional[Callable[[Path], None]] = None):
        super().__init__()
        self.track = track
        self.on_reveal = on_reveal or Opener.reveal
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        for m in ("top", "bottom"):
            getattr(box, f"set_margin_{m}")(4)
        box.set_margin_start(6)
        box.set_margin_end(6)
        self.idx = _cell(Gtk.Label(label=str(track.index), xalign=1), COL_WIDTHS[0])
        self.state = _cell(Gtk.Label(xalign=0), COL_WIDTHS[1])
        self.title = _cell(Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.END), COL_WIDTHS[2])
        self.dl = _cell(Gtk.ProgressBar(show_text=True, valign=Gtk.Align.CENTER), COL_WIDTHS[3])
        self.dl.add_css_class("dl")
        self.conv = _cell(Gtk.ProgressBar(show_text=True, valign=Gtk.Align.CENTER), COL_WIDTHS[4])
        self.conv.add_css_class("conv")
        self.info = _cell(Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.END), COL_WIDTHS[5])
        self.folder = _cell(Gtk.Button(icon_name="folder-open-symbolic", valign=Gtk.Align.CENTER,
                                       tooltip_text="Ouvrir dans le dossier", sensitive=False), COL_WIDTHS[6])
        self.folder.set_has_frame(False)
        self.folder.connect("clicked", lambda *_: self._reveal())
        for w in (self.idx, self.state, self.title, self.dl, self.conv, self.info, self.folder):
            box.append(w)
        self.set_child(box)
        self.update(track)

    def _reveal(self) -> None:
        files = [p for p in self.track.outputs if p.exists()]
        if files:
            self.on_reveal(files[0])

    def update(self, t: Track) -> None:
        self.track = t
        has_file = any(p.exists() for p in t.outputs)
        if self.folder.get_sensitive() != has_file:
            self.folder.set_sensitive(has_file)
        color = STATE_COLORS[t.state]
        self.state.set_markup(f'<span foreground="{color}" weight="bold">{t.state.symbol}  '
                              f'{escape(t.state.label)}</span>')
        self.title.set_text(t.display_title)
        tip = [t.display_title, t.url] + [str(p) for p in t.outputs]
        if t.state is State.FAILED:
            tip.append(f"Erreur : {t.message}")
        self.set_tooltip_text("\n".join(tip))
        full = t.state in (State.DONE, State.SKIPPED)
        for bar, frac in ((self.dl, t.dl_progress), (self.conv, t.conv_progress)):
            f = 1.0 if full else max(0.0, min(1.0, frac))
            bar.set_fraction(f)
            bar.set_text(f"{f * 100:.0f} %")
        if t.state is State.DOWNLOADING and t.speed:
            extra = f"{human_size(t.speed)}/s — reste {human_eta(t.eta)}"
        elif t.state is State.DONE:
            extra = f"{t.message} · {human_size(t.size)}"
        else:
            extra = t.message
        if t.state is State.FAILED:
            self.info.set_markup(f'<span foreground="{STATE_COLORS[State.FAILED]}">{escape(extra)}</span>')
        else:
            self.info.set_text(extra)


class MainWindow(Gtk.ApplicationWindow):
    REFRESH_MS = 150

    def __init__(self, app: Optional[Gtk.Application], controller: GuiController):
        super().__init__(application=app, title=f"{APP_NAME} — Téléchargeur vidéo")
        self.controller = controller
        self.interactive = True          # False dans les tests : pas de boîtes de dialogue
        self.last_message = ""
        self.rows: list[TrackRow] = []
        self._rows_for: Optional[object] = None
        self.combos: dict[str, tuple] = {}
        self._dialogs: list = []         # garde les dialogues natifs en vie
        self._closing = False
        self.set_default_size(1180, 780)
        self.set_icon_name("folder-download")
        self._install_css()
        self._build()
        self._load_settings(controller.settings)
        self._update_link_count()
        self._set_running(False)
        self.connect("close-request", self._on_close_request)
        self._timer = GLib.timeout_add(self.REFRESH_MS, self._tick)

    # ── construction ──────────────────────────────────────────────────────
    @staticmethod
    def _install_css() -> None:
        from gi.repository import Gdk
        display = Gdk.Display.get_default()
        if display is None:
            return
        provider = Gtk.CssProvider()
        provider.load_from_data(CSS)
        Gtk.StyleContext.add_provider_for_display(display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

    def _build(self) -> None:
        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        for side in ("top", "bottom", "start", "end"):
            getattr(root, f"set_margin_{side}")(12)
        self.set_child(root)

        top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        top.set_vexpand(False)             # …sans que l'expansion remonte : la place libre va à la liste
        root.append(top)

        # 1. Liens
        links_frame = Gtk.Frame(label="1. Liens vidéo")
        links_frame.set_hexpand(True)
        lv = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        for side in ("top", "bottom", "start", "end"):
            getattr(lv, f"set_margin_{side}")(8)
        scroll = Gtk.ScrolledWindow()
        scroll.set_min_content_height(150)
        scroll.set_vexpand(True)           # remplit le cadre « Liens »…
        self.links = Gtk.TextView(monospace=True, wrap_mode=Gtk.WrapMode.WORD_CHAR)
        self.links.get_buffer().set_text(self.controller.links_text)
        self.links.get_buffer().connect("changed", lambda *_: self._update_link_count())
        self.links.set_tooltip_text("Collez ici vos liens vidéo — YouTube, Vimeo, ARTE, PeerTube… "
                                    "(un par ligne, ou n'importe quel texte "
                                    "qui en contient : ils sont détectés automatiquement).")
        scroll.set_child(self.links)
        lv.append(scroll)
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.link_count = Gtk.Label(xalign=0, hexpand=True)
        paste = Gtk.Button(label="Coller")
        paste.connect("clicked", lambda *_: self._paste())
        clear = Gtk.Button(label="Vider")
        clear.connect("clicked", lambda *_: self.set_links(""))
        for w in (self.link_count, paste, clear):
            row.append(w)
        lv.append(row)
        links_frame.set_child(lv)
        top.append(links_frame)

        # 2. Réglages
        set_frame = Gtk.Frame(label="2. Réglages")
        grid = Gtk.Grid(column_spacing=10, row_spacing=6)
        for side in ("top", "bottom", "start", "end"):
            getattr(grid, f"set_margin_{side}")(8)
        for r, ch in enumerate(build_choices()):
            label = Gtk.Label(label=ch.label, xalign=1)
            dd = Gtk.DropDown.new_from_strings([lbl for _, lbl in ch.options])
            dd.set_tooltip_text(ch.help)
            dd.set_hexpand(True)
            dd.connect("notify::selected", lambda *_: self._on_settings_changed())
            self.combos[ch.key] = (ch, dd)
            grid.attach(label, 0, r, 1, 1)
            grid.attach(dd, 1, r, 1, 1)
        r = len(self.combos)
        grid.attach(Gtk.Label(label="Dossier", xalign=1), 0, r, 1, 1)
        dir_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.dir_entry = Gtk.Entry(hexpand=True)
        browse = Gtk.Button(label="Parcourir…")
        browse.connect("clicked", lambda *_: self._browse())
        dir_box.append(self.dir_entry)
        dir_box.append(browse)
        grid.attach(dir_box, 1, r, 1, 1)
        self.summary = Gtk.Label(xalign=0, wrap=True)
        self.summary.add_css_class("dim-label")
        grid.attach(self.summary, 1, r + 1, 1, 1)
        set_frame.set_child(grid)
        top.append(set_frame)

        # 3. Actions
        actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8, homogeneous=False)
        self.start_btn = Gtk.Button(label="▶  Démarrer le téléchargement", hexpand=True)
        self.start_btn.add_css_class("suggested-action")
        self.start_btn.add_css_class("ytg-start")
        self.start_btn.connect("clicked", lambda *_: self.start())
        self.cancel_btn = Gtk.Button(label="■  Annuler")
        self.cancel_btn.add_css_class("destructive-action")
        self.cancel_btn.connect("clicked", lambda *_: self.cancel())
        self.open_btn = Gtk.Button(label="Ouvrir le dossier")
        self.open_btn.connect("clicked", lambda *_: self.open_folder())
        for w in (self.start_btn, self.cancel_btn, self.open_btn):
            actions.append(w)
        root.append(actions)

        # 4. Liste des vidéos (en-tête + ListBox)
        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        header.add_css_class("ytg-header")
        header.set_margin_start(7)
        header.set_margin_end(7)
        for text, width in zip(("#", "État", "Titre", "Téléchargement", "Conversion", "Infos", ""), COL_WIDTHS):
            header.append(_cell(Gtk.Label(label=text, xalign=1 if text == "#" else 0), width))
        root.append(header)
        list_scroll = Gtk.ScrolledWindow(vexpand=True)
        list_scroll.set_min_content_height(220)
        list_scroll.add_css_class("frame")
        self.listbox = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE)
        self.listbox.add_css_class("ytg-list")
        self.listbox.connect("row-activated", self._on_row_activated)
        self.placeholder = Gtk.Label(label="Les vidéos apparaîtront ici une fois le téléchargement démarré.")
        self.placeholder.add_css_class("dim-label")
        self.listbox.set_placeholder(self.placeholder)
        list_scroll.set_child(self.listbox)
        root.append(list_scroll)

        # 5. Progression globale + statut
        glob = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        glob.append(Gtk.Label(label="Progression globale", css_classes=["ytg-title"]))
        self.global_bar = Gtk.ProgressBar(show_text=True, hexpand=True, valign=Gtk.Align.CENTER)
        self.global_bar.add_css_class("global")
        glob.append(self.global_bar)
        root.append(glob)
        self.status = Gtk.Label(label="Prêt.", xalign=0)
        root.append(self.status)
        foot = Gtk.Label(label=f"{APP_NAME} v{__version__} — double-cliquez sur une ligne terminée "
                               "pour ouvrir le fichier, icône dossier pour la voir dans son dossier", xalign=0)
        foot.add_css_class("dim-label")
        root.append(foot)

    # ── réglages ──────────────────────────────────────────────────────────
    def _load_settings(self, s: Settings) -> None:
        for key, (ch, dd) in self.combos.items():
            dd.set_selected(ch.index_of(getattr(s, key)))
        self.dir_entry.set_text(str(s.output_dir))
        self._on_settings_changed()

    def current_settings(self) -> Settings:
        values = {}
        for key, (ch, dd) in self.combos.items():
            i = dd.get_selected()
            values[key] = ch.options[i if 0 <= i < len(ch.options) else 0][0]
        out = self.dir_entry.get_text().strip() or str(DEFAULT_OUTPUT)
        return Settings(output_dir=Path(out).expanduser(), **values)

    def _on_settings_changed(self) -> None:
        if not hasattr(self, "summary"):
            return
        s = self.current_settings()
        for ch, dd in self.combos.values():
            dd.set_sensitive(ch.enabled(s) and not self.controller.running)
        self.summary.set_text(f"→ {s.describe()}")

    def links_text(self) -> str:
        buf = self.links.get_buffer()
        return buf.get_text(buf.get_start_iter(), buf.get_end_iter(), True)

    def set_links(self, text: str) -> None:
        self.links.get_buffer().set_text(text)

    def _update_link_count(self) -> None:
        n = self.controller.count_links(self.links_text())
        self.link_count.set_markup(f"<b>{n}</b> vidéo{'s' if n > 1 else ''} détectée{'s' if n > 1 else ''}"
                                   if n else "<i>aucun lien vidéo reconnu</i>")

    def _paste(self) -> None:
        clipboard = self.get_clipboard()

        def done(cb, res) -> None:
            try:
                text = cb.read_text_finish(res)
            except GLib.Error:
                return
            if text:
                cur = self.links_text().rstrip()
                self.set_links((cur + "\n" if cur else "") + text)
        clipboard.read_text_async(None, done)

    def _browse(self) -> None:
        dlg = Gtk.FileChooserNative.new("Dossier de sortie", self, Gtk.FileChooserAction.SELECT_FOLDER,
                                        "Choisir", "Annuler")

        def on_response(d, response) -> None:
            if response == Gtk.ResponseType.ACCEPT and d.get_file() is not None:
                self.dir_entry.set_text(d.get_file().get_path())
            self._dialogs.remove(d)
        dlg.connect("response", on_response)
        self._dialogs.append(dlg)
        dlg.show()

    # ── actions ───────────────────────────────────────────────────────────
    def start(self) -> None:
        if self.controller.running:
            return
        ok, msg = self.controller.start(self.current_settings(), self.links_text())
        self.last_message = msg
        if not ok:
            self._message(Gtk.MessageType.WARNING, "Impossible de démarrer", msg)
            return
        self._populate(self.controller.snapshot())
        self._set_running(True)
        self.status.set_text(msg)

    def cancel(self) -> None:
        self.controller.cancel()
        self.cancel_btn.set_sensitive(False)

    @staticmethod
    def _launch(uri: str) -> None:
        try:
            Gio.AppInfo.launch_default_for_uri(uri, None)
        except GLib.Error:
            pass

    def open_folder(self) -> None:
        d = self.controller.output_dir if self.controller.session else Path(self.dir_entry.get_text()).expanduser()
        if d.exists():
            self._launch(d.resolve().as_uri())

    def reveal(self, path: Path) -> None:
        """Ouvre le dossier du fichier dans le gestionnaire de fichiers, fichier sélectionné."""
        Opener.reveal(path)
        self.status.set_text(f"Ouverture du dossier de {path.name}…")

    def play_vlc(self, files: list[Path]) -> None:
        if Opener.vlc_command() is None:
            self._message(Gtk.MessageType.WARNING, "VLC introuvable",
                          "VLC n'est pas installé (paquet vlc, snap ou Flatpak org.videolan.VLC).")
        elif not Opener.play_vlc(files):
            self._message(Gtk.MessageType.WARNING, "VLC", "Impossible de lancer VLC.")

    def _on_row_activated(self, _lb: Gtk.ListBox, row: TrackRow) -> None:
        t = row.track
        self._launch(t.outputs[0].resolve().as_uri() if t.outputs else t.url)

    def _set_running(self, running: bool) -> None:
        self.start_btn.set_sensitive(not running)
        self.cancel_btn.set_sensitive(running)
        self.links.set_editable(not running)
        self.dir_entry.set_sensitive(not running)
        self._on_settings_changed()

    def _message(self, kind: Gtk.MessageType, title: str, text: str,
                 buttons: Gtk.ButtonsType = Gtk.ButtonsType.OK,
                 on_response: Optional[Callable[[int], None]] = None,
                 extra: tuple[tuple[str, int, bool], ...] = ()) -> None:
        """Boîte de dialogue non bloquante ; ``extra`` : boutons (libellé, réponse, actif) ajoutés en tête."""
        if not self.interactive:
            return
        dlg = Gtk.MessageDialog(transient_for=self, modal=True, message_type=kind,
                                buttons=Gtk.ButtonsType.NONE if extra else buttons, text=title,
                                secondary_text=text)
        for label, response, active in extra:
            dlg.add_button(label, response).set_sensitive(active)
        if extra:
            dlg.add_button("Fermer", Gtk.ResponseType.CLOSE)
            dlg.set_default_response(extra[0][1])

        def respond(d, response) -> None:
            d.destroy()
            if on_response:
                on_response(response)
        dlg.connect("response", respond)
        dlg.present()

    # ── liste ─────────────────────────────────────────────────────────────
    def _populate(self, tracks: list[Track]) -> None:
        for row in self.rows:
            self.listbox.remove(row)
        self.rows = [TrackRow(t, self.reveal) for t in tracks]
        for row in self.rows:
            self.listbox.append(row)
        self._rows_for = self.controller.session

    def refresh(self) -> None:
        if self.controller.session is None:
            return
        tracks = self.controller.snapshot()
        if self._rows_for is not self.controller.session or len(self.rows) != len(tracks):
            self._populate(tracks)
        for row, t in zip(self.rows, tracks):
            row.update(t)
        overall, _ = self.controller.stats()
        self.global_bar.set_fraction(overall)
        self.global_bar.set_text(f"{overall * 100:.1f} %")
        self.status.set_text(self.controller.status_text())
        if self.controller.poll_finished_once():
            self._on_finished(tracks)

    def _tick(self) -> bool:
        if self._closing:
            return False
        try:
            self.refresh()
        except Exception as exc:  # noqa: BLE001 - la minuterie ne doit jamais s'arrêter en silence
            print(f"[generic-video-downloader-gtk] erreur de rafraîchissement : {exc}", file=sys.stderr)
        return True

    def _on_finished(self, tracks: list[Track]) -> None:
        self._set_running(False)
        done = sum(t.state is State.DONE for t in tracks)
        skipped = sum(t.state is State.SKIPPED for t in tracks)
        failed = [t for t in tracks if t.state is State.FAILED]
        cancelled = self.controller.session.manager.cancel_event.is_set()
        text = (f"{done} réussie(s), {skipped} déjà présente(s), {len(failed)} échec(s)"
                + (" — lot annulé." if cancelled else "."))
        if failed:
            text += "\n\nÉchecs :\n" + "\n".join(f"• {t.display_title} : {t.message}" for t in failed[:8])
        self.last_message = text
        kind = Gtk.MessageType.WARNING if failed else Gtk.MessageType.INFO
        files = finished_outputs(tracks)
        if not files:
            self._message(kind, "Téléchargement terminé", text)
            return
        open_folder, open_vlc = 1, 2

        def respond(response: int) -> None:
            if response == open_folder:
                self.reveal(files[0])
            elif response == open_vlc:
                self.play_vlc(files)
        self._message(kind, "Téléchargement terminé", text, on_response=respond,
                      extra=(("Ouvrir le dossier", open_folder, True),
                             ("Lire avec VLC", open_vlc, Opener.vlc_command() is not None)))

    # ── fermeture ─────────────────────────────────────────────────────────
    def _really_close(self) -> None:
        self._closing = True
        self.controller.shutdown()
        self.destroy()

    def _on_close_request(self, *_: object) -> bool:
        if self._closing:
            return False
        if self.controller.running and self.interactive:
            self._message(Gtk.MessageType.QUESTION, "Quitter ?",
                          "Des téléchargements sont en cours. Les annuler et quitter ?",
                          Gtk.ButtonsType.YES_NO,
                          lambda resp: self._really_close() if resp == Gtk.ResponseType.YES else None)
            return True   # on attend la réponse
        self._closing = True
        self.controller.shutdown()
        return False


def run_gtk(controller: GuiController) -> int:
    app = Gtk.Application(application_id="io.github.generic_video_downloader.Gtk", flags=Gio.ApplicationFlags.NON_UNIQUE)
    holder: dict[str, MainWindow] = {}

    def on_activate(application: Gtk.Application) -> None:
        win = MainWindow(application, controller)
        holder["win"] = win
        win.present()

    app.connect("activate", on_activate)

    def on_sigint() -> bool:
        win = holder.get("win")
        if win is not None:
            win.close()
        else:
            app.quit()
        return GLib.SOURCE_CONTINUE

    GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGINT, on_sigint)
    app.run([sys.argv[0]])          # nos options ne concernent pas GTK
    controller.shutdown()
    failed = any(t.state is State.FAILED for t in controller.snapshot())
    return 1 if failed else 0
