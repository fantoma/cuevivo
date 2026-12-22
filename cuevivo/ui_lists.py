"""Tab delle liste di cue: MAIN + PANEL, con il selettore della lista su cui agisce GO."""
from .i18n import tr
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (QButtonGroup, QHBoxLayout, QLabel, QMenu, QPushButton, QSizePolicy, QTabBar, QToolButton,
                               QVBoxLayout, QWidget)

GO_COL = QColor(40, 170, 80)


def _dot(col):
    pm = QPixmap(12, 12)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(Qt.NoPen)
    p.setBrush(col)
    p.drawRoundedRect(1, 1, 10, 10, 2, 2)
    p.end()
    return QIcon(pm)


def list_color(i):
    from .ui_cuelist import list_color as lc
    return lc(i)


TAB_CHARS = 28          # caratteri massimi del nome di una lista nel suo tab


class ListTabs(QWidget):
    """Barra dei tab sopra la tabella delle cue."""
    currentChanged = Signal(int)
    addRequested = Signal()
    renameRequested = Signal(int)
    deleteRequested = Signal(int)
    moveRequested = Signal(int, int)        # indice, direzione
    addGridRequested = Signal()
    kindRequested = Signal(int, str)        # indice, «list» / «grid»
    disableRequested = Signal(int, bool)    # indice, disabilitato
    cuesDropped = Signal(int, list, bool)   # cue trascinate su un tab: indice, id, copia (Ctrl)

    def __init__(self, parent=None):
        super().__init__(parent)
        h = QHBoxLayout(self)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(4)
        self.bar = QTabBar()
        self.bar.setExpanding(False)
        self.bar.setDrawBase(False)
        self.bar.setFocusPolicy(Qt.NoFocus)
        self.bar.setContextMenuPolicy(Qt.CustomContextMenu)
        self.bar.customContextMenuRequested.connect(self._menu)
        self.bar.tabBarDoubleClicked.connect(lambda i: i > 0 and self.renameRequested.emit(i))
        self.bar.currentChanged.connect(self._changed)
        self.bar.setStyleSheet("QTabBar::tab{padding:4px 14px;font-weight:bold;}"
                               "QTabBar::tab:selected{background:#3a4a6a;color:white;}")
        h.addWidget(self.bar)
        # cue trascinate dalla lista sopra un tab: rilasciate lì si spostano; tenute ferme, il tab si apre
        self.bar.setAcceptDrops(True)
        self.bar.installEventFilter(self)
        from PySide6.QtCore import QTimer
        self._spring = QTimer(self)
        self._spring.setSingleShot(True)
        self._spring.setInterval(700)
        self._spring.timeout.connect(self._spring_open)
        self._spring_i = -1
        self.add_btn = QToolButton()
        self.add_btn.setText(tr("+ PANEL"))
        self.add_btn.setToolTip(tr("Nuova lista di cue (PANEL)"))
        self.add_btn.setFocusPolicy(Qt.NoFocus)
        self.add_btn.clicked.connect(self.addRequested.emit)
        h.addWidget(self.add_btn)
        self.add_grid_btn = QToolButton()
        self.add_grid_btn.setText(tr("+ GRID"))
        self.add_grid_btn.setToolTip(tr("Nuovo PANEL a caselle (GRID): cue da cliccare o da tastiera, su più pagine"))
        self.add_grid_btn.setFocusPolicy(Qt.NoFocus)
        self.add_grid_btn.clicked.connect(self.addGridRequested.emit)
        h.addWidget(self.add_grid_btn)
        self.follow_btn = QToolButton()
        self.follow_btn.setText(tr("Playhead segue la selezione"))
        self.follow_btn.setCheckable(True)
        self.follow_btn.setFocusPolicy(Qt.NoFocus)
        self.follow_btn.setToolTip(tr("Spento: il clic seleziona la cue senza spostare il playhead, il doppio clic "
                                      "sposta il playhead. Acceso: il playhead va sulla cue selezionata e il doppio "
                                      "clic la fa partire. Nelle colonne «#» e «Nome» il doppio clic le modifica."))
        self.follow_btn.setStyleSheet("QToolButton:checked{background:#f2c200;color:black;border:1px solid #b08c00;}")
        self._follow_tip = self.follow_btn.toolTip()
        h.addWidget(self.follow_btn)
        h.addStretch(1)
        self.kinds = []
        self.disabled = set()
        self._guard = False

    def set_compact(self, on):
        """Schermi stretti (1366 px): «Playhead segue la selezione» in breve, così la finestra non si allarga."""
        full = tr("Playhead segue la selezione")
        self.follow_btn.setText(tr("Segui") if on else full)
        # stretto: il pulsante può restringersi (non allarga la finestra); il testo intero è nel suggerimento
        self.follow_btn.setMinimumWidth(28 if on else 0)
        self.follow_btn.setSizePolicy(QSizePolicy.Preferred if on else QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.follow_btn.setToolTip((full + " — " if on else "") + self._follow_tip)

    def set_lists(self, names, current, go_index, running, kinds=None, disabled=None):
        """names: nomi delle liste ([0] = MAIN) · go_index: lista di GO · running: set di indici in play ·
        disabled: indici dei PANEL disabilitati (nome barrato e grigio)."""
        self.kinds = list(kinds or [])
        self.disabled = set(disabled or ())
        self._guard = True
        while self.bar.count() > len(names):
            self.bar.removeTab(self.bar.count() - 1)
        for i, n in enumerate(names):
            full = n
            if len(n) > TAB_CHARS:             # nome lungo: puntini (intero nel suggerimento), la barra non si allarga
                n = n[:TAB_CHARS - 1].rstrip() + "…"
            if i in self.disabled:             # barrato: il tab non ha un carattere proprio
                n = "".join(ch + "\u0336" for ch in n)
            text = ("▶ " if i in running else "") + n + ("  ⏵GO" if i == go_index else "")
            if i < self.bar.count():
                if self.bar.tabText(i) != text:
                    self.bar.setTabText(i, text)
            else:
                self.bar.addTab(text)
            self.bar.setTabTextColor(i, QColor(125, 125, 132) if i in self.disabled else
                                     GO_COL if i == go_index and i != current else QColor())
            if len(names) > 1:          # stesso colore dell'etichetta nel pannello «Cue attive»
                self.bar.setTabIcon(i, _dot(list_color(i)))
            else:
                self.bar.setTabIcon(i, QIcon())
            self.bar.setTabToolTip(i, (full + "\n" if full != n.replace("\u0336", "") else "")
                                   + (tr("Lista principale") if i == 0 else tr("PANEL · doppio clic: rinomina · "
                                      "tasto destro: altre azioni"))
                                   + (tr("\nGO agisce su questa lista") if i == go_index else "")
                                   + (tr("\nCue in riproduzione") if i in running else ""))
        if self.bar.currentIndex() != current:
            self.bar.setCurrentIndex(current)
        self._guard = False

    def eventFilter(self, obj, ev):
        from PySide6.QtCore import QEvent
        from .ui_cuelist import CUES_MIME
        if obj is self.bar:
            t = ev.type()
            if t in (QEvent.DragEnter, QEvent.DragMove):
                if not ev.mimeData().hasFormat(CUES_MIME):
                    return False
                i = self.bar.tabAt(ev.position().toPoint())
                if i >= 0 and i != self.bar.currentIndex():
                    ev.acceptProposedAction()
                    if i != self._spring_i:
                        self._spring_i = i
                        self._spring.start()
                else:
                    ev.accept() if t == QEvent.DragEnter else ev.ignore()
                    self._spring_i = -1
                    self._spring.stop()
                return True
            if t == QEvent.DragLeave:
                self._spring_i = -1
                self._spring.stop()
                return False
            if t == QEvent.Drop:
                self._spring.stop()
                self._spring_i = -1
                md = ev.mimeData()
                if not md.hasFormat(CUES_MIME):
                    return False
                import json
                i = self.bar.tabAt(ev.position().toPoint())
                if i >= 0 and i != self.bar.currentIndex():
                    ids = json.loads(bytes(md.data(CUES_MIME)).decode()).get("ids") or []
                    copy = ev.dropAction() == Qt.CopyAction or bool(ev.modifiers() & Qt.ControlModifier)
                    ev.setDropAction(Qt.CopyAction if copy else Qt.MoveAction)
                    ev.accept()
                    self.cuesDropped.emit(i, list(ids), copy)
                return True
        return super().eventFilter(obj, ev)

    def _spring_open(self):
        """Cue tenute sopra un tab: si apre quella lista, per lasciarle in un punto preciso."""
        i = self._spring_i
        self._spring_i = -1
        if 0 <= i < self.bar.count() and i != self.bar.currentIndex():
            self.bar.setCurrentIndex(i)

    def _changed(self, i):
        if not self._guard and i >= 0:
            self.currentChanged.emit(i)

    def _menu(self, pos):
        i = self.bar.tabAt(pos)
        m = QMenu(self)
        m.addAction(tr("Nuovo PANEL"), self.addRequested.emit)
        m.addAction(tr("Nuovo PANEL GRID (caselle)"), self.addGridRequested.emit)
        if i > 0:
            m.addSeparator()
            m.addAction(tr("Rinomina…"), lambda: self.renameRequested.emit(i))
            if i < len(self.kinds) and self.kinds[i] == "grid":
                m.addAction(tr("Mostra come lista"), lambda: self.kindRequested.emit(i, "list"))
            else:
                m.addAction(tr("Mostra come griglia (GRID)"), lambda: self.kindRequested.emit(i, "grid"))
            a = m.addAction(tr("Sposta a sinistra"), lambda: self.moveRequested.emit(i, -1))
            a.setEnabled(i > 1)
            a = m.addAction(tr("Sposta a destra"), lambda: self.moveRequested.emit(i, 1))
            a.setEnabled(i < self.bar.count() - 1)
            m.addSeparator()
            off = i in getattr(self, "disabled", set())
            m.addAction(tr("Abilita PANEL") if off else tr("Disabilita PANEL"),
                        lambda: self.disableRequested.emit(i, not off))
            m.addAction(tr("Elimina PANEL…"), lambda: self.deleteRequested.emit(i))
        m.exec(self.bar.mapToGlobal(pos))


class GoTarget(QWidget):
    """Accanto al GO: GO sempre sulla MAIN oppure sul PANEL selezionato."""
    changed = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(2)
        lab = QLabel(tr("GO su"))
        lab.setAlignment(Qt.AlignCenter)
        lab.setStyleSheet("color:#888;font-size:11px;")
        v.addWidget(lab)
        self.group = QButtonGroup(self)
        self.btns = {}
        for key, text, tip in (("main", "MAIN", tr("GO avvia sempre la cue in standby della MAIN, "
                                                 "qualunque lista si stia guardando")),
                               ("panel", "PANEL", tr("GO segue la lista selezionata nei tab (MAIN o PANEL)"))):
            b = QPushButton(text)
            b.setCheckable(True)
            b.setFocusPolicy(Qt.NoFocus)
            b.setFixedSize(64, 26)
            b.setToolTip(tip)
            b.setStyleSheet("QPushButton{font-weight:bold;font-size:11px;}"
                            "QPushButton:checked{background:#1f8f45;color:white;}")
            self.group.addButton(b)
            self.btns[key] = b
            v.addWidget(b)
        self.group.buttonClicked.connect(self._clicked)

    def set_value(self, key):
        self.btns.get(key, self.btns["main"]).setChecked(True)

    def value(self):
        return "panel" if self.btns["panel"].isChecked() else "main"

    def _clicked(self, _b):
        self.changed.emit(self.value())
