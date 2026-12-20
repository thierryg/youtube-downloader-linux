# -*- coding: utf-8 -*-
"""Interface graphique Qt (PySide6) de generic-video-downloader — lancée via generic-video-downloader-qt.py ou --ui qt.

Tous les widgets sont mis à jour par une minuterie dans le thread Qt, à partir
d'instantanés (``GuiController.snapshot``) : aucun appel Qt depuis les threads de travail.
"""
from __future__ import annotations

import signal
import sys
from pathlib import Path
from typing import Optional

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QFont, QGuiApplication, QIcon, QKeySequence, QShortcut
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QComboBox, QFileDialog, QFormLayout,
                               QGroupBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMainWindow,
                               QMessageBox, QPlainTextEdit, QProgressBar, QPushButton, QSizePolicy,
                               QSplitter, QStyle, QTableWidget, QTableWidgetItem, QToolButton, QVBoxLayout,
                               QWidget)

from generic_video_downloader.core import (APP_NAME, DEFAULT_OUTPUT, MODES, GuiController, Opener, Settings, State,
                                           Track, __version__, build_choices, finished_outputs, human_eta,
                                           human_size)

STATE_COLORS = {
    State.PENDING: "#7f8c8d", State.RESOLVING: "#2c6fbb", State.DOWNLOADING: "#0a84a5",
    State.CONVERTING: "#8e44ad", State.DONE: "#2e7d32", State.SKIPPED: "#b7950b",
    State.FAILED: "#c62828", State.CANCELLED: "#b7950b",
}
BAR_STYLE = ("QProgressBar {{ border: 1px solid palette(mid); border-radius: 4px; text-align: center; "
             "min-height: 16px; }} QProgressBar::chunk {{ background: {color}; border-radius: 3px; }}")


class MainWindow(QMainWindow):
    REFRESH_MS = 150
    COLUMNS = ["#", "État", "Titre", "Téléchargement", "Conversion", "Infos", ""]
    FOLDER_COL = 6

    def __init__(self, controller: GuiController):
        super().__init__()
        self.controller = controller
        self.interactive = True          # False dans les tests : pas de boîtes de dialogue
        self.last_message = ""
        self._rows_for: Optional[object] = None
        self.combos: dict[str, tuple] = {}
        self.setWindowTitle(f"{APP_NAME} — Téléchargeur vidéo")
        self.setWindowIcon(QIcon.fromTheme("folder-download", self.style().standardIcon(QStyle.SP_ArrowDown)))
        self.resize(1180, 780)
        self._build()
        self._load_settings(controller.settings)
        self._update_link_count()
        self._set_running(False)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(self.REFRESH_MS)

    # ── construction ──────────────────────────────────────────────────────
    def _build(self) -> None:
        central = QWidget()
        root = QVBoxLayout(central)
        root.setContentsMargins(12, 12, 12, 8)
        self.setCentralWidget(central)

        top = QHBoxLayout()
        root.addLayout(top)

        # 1. Liens
        links_box = QGroupBox("1. Liens vidéo")
        lv = QVBoxLayout(links_box)
        self.links = QPlainTextEdit()
        self.links.setPlaceholderText("Collez ici vos liens vidéo — YouTube, Vimeo, ARTE, PeerTube… "
                                      "(un par ligne, ou n'importe quel texte "
                                      "qui en contient : ils seront détectés automatiquement).")
        self.links.setPlainText(self.controller.links_text)
        self.links.textChanged.connect(self._update_link_count)
        lv.addWidget(self.links)
        row = QHBoxLayout()
        self.link_count = QLabel()
        paste = QPushButton("Coller")
        paste.setIcon(QIcon.fromTheme("edit-paste"))
        paste.clicked.connect(self._paste)
        clear = QPushButton("Vider")
        clear.setIcon(QIcon.fromTheme("edit-clear"))
        clear.clicked.connect(self.links.clear)
        row.addWidget(self.link_count, 1)
        row.addWidget(paste)
        row.addWidget(clear)
        lv.addLayout(row)
        top.addWidget(links_box, 3)

        # 2. Réglages
        set_box = QGroupBox("2. Réglages")
        form = QFormLayout(set_box)
        form.setLabelAlignment(Qt.AlignRight)
        for ch in build_choices():
            cb = QComboBox()
            for value, label in ch.options:
                cb.addItem(label, value)
            cb.setToolTip(ch.help)
            cb.currentIndexChanged.connect(self._on_settings_changed)
            self.combos[ch.key] = (ch, cb)
            form.addRow(ch.label, cb)
        dir_row = QHBoxLayout()
        self.dir_edit = QLineEdit()
        browse = QPushButton("Parcourir…")
        browse.setIcon(self.style().standardIcon(QStyle.SP_DirOpenIcon))
        browse.clicked.connect(self._browse)
        dir_row.addWidget(self.dir_edit, 1)
        dir_row.addWidget(browse)
        form.addRow("Dossier", dir_row)
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        self.summary.setStyleSheet("color: palette(dark); font-style: italic;")
        form.addRow("", self.summary)
        top.addWidget(set_box, 2)

        # 3. Actions
        actions = QHBoxLayout()
        self.start_btn = QPushButton("  Démarrer le téléchargement")
        self.start_btn.setIcon(self.style().standardIcon(QStyle.SP_MediaPlay))
        f = self.start_btn.font()
        f.setPointSizeF(f.pointSizeF() * 1.15)
        f.setBold(True)
        self.start_btn.setFont(f)
        self.start_btn.setMinimumHeight(38)
        self.start_btn.setDefault(True)
        self.start_btn.clicked.connect(self.start)
        self.cancel_btn = QPushButton("  Annuler")
        self.cancel_btn.setIcon(self.style().standardIcon(QStyle.SP_MediaStop))
        self.cancel_btn.setMinimumHeight(38)
        self.cancel_btn.clicked.connect(self.cancel)
        self.open_btn = QPushButton("  Ouvrir le dossier")
        self.open_btn.setIcon(self.style().standardIcon(QStyle.SP_DirOpenIcon))
        self.open_btn.setMinimumHeight(38)
        self.open_btn.clicked.connect(self.open_folder)
        actions.addWidget(self.start_btn, 2)
        actions.addWidget(self.cancel_btn, 1)
        actions.addWidget(self.open_btn, 1)
        root.addLayout(actions)

        # 4. Tableau des vidéos
        self.table = QTableWidget(0, len(self.COLUMNS))
        self.table.setHorizontalHeaderLabels(self.COLUMNS)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        hh = self.table.horizontalHeader()
        for col, mode in enumerate([QHeaderView.ResizeToContents, QHeaderView.ResizeToContents,
                                    QHeaderView.Stretch, QHeaderView.Fixed, QHeaderView.Fixed,
                                    QHeaderView.Interactive, QHeaderView.Fixed]):
            hh.setSectionResizeMode(col, mode)
        self.table.setColumnWidth(3, 170)
        self.table.setColumnWidth(4, 170)
        self.table.setColumnWidth(5, 210)
        self.table.setColumnWidth(self.FOLDER_COL, 36)
        self.table.cellDoubleClicked.connect(self._open_row)
        self.table.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        root.addWidget(self.table, 1)

        # 5. Progression globale
        glob = QHBoxLayout()
        lbl = QLabel("Progression globale")
        lbl.setStyleSheet("font-weight: bold;")
        self.global_bar = QProgressBar()
        self.global_bar.setRange(0, 1000)
        self.global_bar.setFormat("%p %")
        self.global_bar.setStyleSheet(BAR_STYLE.format(color="#2e7d32"))
        glob.addWidget(lbl)
        glob.addWidget(self.global_bar, 1)
        root.addLayout(glob)
        self.status = QLabel("Prêt.")
        root.addWidget(self.status)
        self.statusBar().showMessage(f"{APP_NAME} v{__version__} — double-cliquez sur une ligne terminée "
                                     "pour ouvrir le fichier, icône dossier pour la voir dans son dossier")
        QShortcut(QKeySequence("Ctrl+Return"), self, activated=self.start)
        QShortcut(QKeySequence("Ctrl+Q"), self, activated=self.close)

    # ── réglages ──────────────────────────────────────────────────────────
    def _load_settings(self, s: Settings) -> None:
        for key, (ch, cb) in self.combos.items():
            cb.blockSignals(True)
            cb.setCurrentIndex(ch.index_of(getattr(s, key)))
            cb.blockSignals(False)
        self.dir_edit.setText(str(s.output_dir))
        self._on_settings_changed()

    def current_settings(self) -> Settings:
        values = {key: cb.currentData() for key, (_, cb) in self.combos.items()}
        return Settings(output_dir=Path(self.dir_edit.text().strip() or str(DEFAULT_OUTPUT)).expanduser(), **values)

    def _on_settings_changed(self, *_: object) -> None:
        s = self.current_settings()
        for ch, cb in self.combos.values():
            cb.setEnabled(ch.enabled(s) and not self.controller.running)
        self.summary.setText(f"→ {s.describe()}")

    def _browse(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Dossier de sortie", self.dir_edit.text())
        if d:
            self.dir_edit.setText(d)

    def _paste(self) -> None:
        text = QGuiApplication.clipboard().text()
        if text:
            cur = self.links.toPlainText().rstrip()
            self.links.setPlainText((cur + "\n" if cur else "") + text)

    def _update_link_count(self) -> None:
        n = self.controller.count_links(self.links.toPlainText())
        self.link_count.setText(f"<b>{n}</b> vidéo{'s' if n > 1 else ''} détectée{'s' if n > 1 else ''}"
                                if n else "<i>aucun lien vidéo reconnu</i>")

    # ── actions ───────────────────────────────────────────────────────────
    def start(self) -> None:
        if self.controller.running:
            return
        ok, msg = self.controller.start(self.current_settings(), self.links.toPlainText())
        self.last_message = msg
        if not ok:
            self._message(QMessageBox.Warning, "Impossible de démarrer", msg)
            return
        self._populate(self.controller.snapshot())
        self._set_running(True)
        self.statusBar().showMessage(msg)

    def cancel(self) -> None:
        self.controller.cancel()
        self.cancel_btn.setEnabled(False)

    def open_folder(self) -> None:
        d = self.controller.output_dir if self.controller.session else Path(self.dir_edit.text()).expanduser()
        if d.exists():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(d)))

    def reveal(self, path: Path) -> None:
        """Ouvre le dossier du fichier dans le gestionnaire de fichiers, fichier sélectionné."""
        Opener.reveal(path)
        self.statusBar().showMessage(f"Ouverture du dossier de {path.name}…", 4000)

    def play_vlc(self, files: list[Path]) -> None:
        if Opener.vlc_command() is None:
            self._message(QMessageBox.Warning, "VLC introuvable",
                          "VLC n'est pas installé (paquet vlc, snap ou Flatpak org.videolan.VLC).")
        elif not Opener.play_vlc(files):
            self._message(QMessageBox.Warning, "VLC", "Impossible de lancer VLC.")

    def _folder_button(self, row: int) -> QToolButton:
        btn = QToolButton()
        btn.setIcon(QIcon.fromTheme("folder-open", self.style().standardIcon(QStyle.SP_DirOpenIcon)))
        btn.setAutoRaise(True)
        btn.setToolTip("Ouvrir dans le dossier")
        btn.setEnabled(False)
        btn.clicked.connect(lambda _=False, r=row: self._reveal_row(r))
        return btn

    def _reveal_row(self, row: int) -> None:
        tracks = self.controller.snapshot()
        if 0 <= row < len(tracks) and tracks[row].outputs:
            self.reveal(tracks[row].outputs[0])

    def _open_row(self, row: int, _col: int) -> None:
        tracks = self.controller.snapshot()
        if 0 <= row < len(tracks):
            t = tracks[row]
            target = QUrl.fromLocalFile(str(t.outputs[0])) if t.outputs else QUrl(t.url)
            QDesktopServices.openUrl(target)

    def _set_running(self, running: bool) -> None:
        self.start_btn.setEnabled(not running)
        self.cancel_btn.setEnabled(running)
        self.links.setReadOnly(running)
        self.dir_edit.setEnabled(not running)
        self._on_settings_changed()

    def _message(self, icon: QMessageBox.Icon, title: str, text: str) -> None:
        if not self.interactive:
            return
        box = QMessageBox(icon, title, text, QMessageBox.Ok, self)
        box.open()  # non bloquant

    # ── tableau ───────────────────────────────────────────────────────────
    def _bar(self, color: str) -> QProgressBar:
        bar = QProgressBar()
        bar.setRange(0, 1000)
        bar.setFormat("%p %")
        bar.setStyleSheet(BAR_STYLE.format(color=color))
        return bar

    def _populate(self, tracks: list[Track]) -> None:
        self.table.setRowCount(len(tracks))
        for r, t in enumerate(tracks):
            for c in (0, 1, 2, 5):
                self.table.setItem(r, c, QTableWidgetItem())
            self.table.item(r, 0).setTextAlignment(Qt.AlignCenter)
            self.table.setCellWidget(r, 3, self._bar("#0a84a5"))
            self.table.setCellWidget(r, 4, self._bar("#8e44ad"))
            self.table.setCellWidget(r, self.FOLDER_COL, self._folder_button(r))
        self._rows_for = self.controller.session

    def refresh(self) -> None:
        if self.controller.session is None:
            return
        tracks = self.controller.snapshot()
        if self._rows_for is not self.controller.session or self.table.rowCount() != len(tracks):
            self._populate(tracks)
        for r, t in enumerate(tracks):
            self._update_row(r, t)
        overall, _ = self.controller.stats()
        self.global_bar.setValue(int(overall * 1000))
        self.status.setText(self.controller.status_text())
        if self.controller.poll_finished_once():
            self._on_finished(tracks)

    def _update_row(self, r: int, t: Track) -> None:
        bold = QFont()
        bold.setBold(True)
        self.table.item(r, 0).setText(str(t.index))
        st = self.table.item(r, 1)
        st.setText(f"{t.state.symbol}  {t.state.label}")
        st.setForeground(QColor(STATE_COLORS[t.state]))
        st.setFont(bold)
        title = self.table.item(r, 2)
        title.setText(t.display_title)
        tip = [t.display_title, t.url] + [str(p) for p in t.outputs]
        if t.state is State.FAILED:
            tip.append(f"Erreur : {t.message}")
        title.setToolTip("\n".join(tip))
        full = t.state in (State.DONE, State.SKIPPED)
        for col, frac in ((3, t.dl_progress), (4, t.conv_progress)):
            bar = self.table.cellWidget(r, col)
            bar.setValue(1000 if full else int(frac * 1000))
        if t.state is State.DOWNLOADING and t.speed:
            extra = f"{human_size(t.speed)}/s — reste {human_eta(t.eta)}"
        elif t.state is State.DONE:
            extra = f"{t.message} · {human_size(t.size)}"
        else:
            extra = t.message
        info = self.table.item(r, 5)
        info.setText(extra)
        info.setForeground(QColor(STATE_COLORS[State.FAILED]) if t.state is State.FAILED else QColor())
        info.setToolTip(t.message)
        folder = self.table.cellWidget(r, self.FOLDER_COL)
        has_file = any(p.exists() for p in t.outputs)
        if folder is not None and folder.isEnabled() != has_file:
            folder.setEnabled(has_file)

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
        self.statusBar().showMessage(text.splitlines()[0])
        QApplication.alert(self)
        files = finished_outputs(tracks)
        if not files or not self.interactive:
            self._message(QMessageBox.Warning if failed else QMessageBox.Information,
                          "Téléchargement terminé", text)
            return
        box = QMessageBox(QMessageBox.Warning if failed else QMessageBox.Information,
                          "Téléchargement terminé", text, QMessageBox.NoButton, self)
        folder = box.addButton("Ouvrir le dossier", QMessageBox.ActionRole)
        folder.setIcon(QIcon.fromTheme("folder-open", self.style().standardIcon(QStyle.SP_DirOpenIcon)))
        vlc = box.addButton("Lire avec VLC", QMessageBox.ActionRole)
        vlc.setIcon(QIcon.fromTheme("vlc", self.style().standardIcon(QStyle.SP_MediaPlay)))
        vlc.setEnabled(Opener.vlc_command() is not None)
        if not vlc.isEnabled():
            vlc.setToolTip("VLC n'est pas installé")
        box.addButton("Fermer", QMessageBox.RejectRole)
        box.setDefaultButton(folder)

        def clicked(button) -> None:
            if button is folder:
                self.reveal(files[0])
            elif button is vlc:
                self.play_vlc(files)
        box.buttonClicked.connect(clicked)
        box.open()  # non bloquant

    # ── fermeture ─────────────────────────────────────────────────────────
    def closeEvent(self, event) -> None:  # noqa: N802 (API Qt)
        if self.controller.running and self.interactive:
            answer = QMessageBox.question(self, "Quitter",
                                          "Des téléchargements sont en cours.\nLes annuler et quitter ?")
            if answer != QMessageBox.Yes:
                event.ignore()
                return
        self.timer.stop()
        self.controller.shutdown()
        event.accept()


def run_qt(controller: GuiController) -> int:
    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setApplicationName(APP_NAME)
    app.setApplicationDisplayName("generic-video-downloader")
    app.setDesktopFileName("generic-video-downloader-qt")
    win = MainWindow(controller)
    win.show()
    # Ctrl+C dans le terminal ferme proprement la fenêtre (la minuterie rend la main à Python).
    signal.signal(signal.SIGINT, lambda *_: win.close())
    app.exec()
    controller.shutdown()
    failed = any(t.state is State.FAILED for t in controller.snapshot())
    return 1 if failed else 0


__all__ = ["MainWindow", "run_qt", "MODES"]
