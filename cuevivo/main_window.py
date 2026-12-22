"""Finestra principale di Cuevivo."""
from .i18n import tr
from .appinfo import APP_NAME, settings as _app_settings
import os
import time

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QAction, QColor, QFont, QFontDatabase, QKeySequence, QPainter, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView, QHBoxLayout, QHeaderView, QLabel,
    QMainWindow, QMessageBox, QPushButton, QScrollArea, QSlider, QSplitter, QStackedWidget,
    QSizePolicy, QVBoxLayout, QWidget,
)

from .audio_engine import AudioEngine
from .engine import Controller
from .media import MediaLoader
from .model import (
    CUE_TYPES, MIN_DB, TYPE_LABELS, Show, db_to_lin, )
from .remote import MidiInput, OscServer
from .system import delete_keys
from .ui_crop import EDIT_KEY
from .ui_cuelist import C_PFL, C_STATE, CueTableModel, PflDelegate, StateDelegate
from .ui_dialogs import HelpDialog, SettingsDialog
from .ui_inspector import Inspector
from .video_output import Compositor, OutputPreview
from .window.cluster import ClusterMixin
from .window.editing import EditingMixin
from .window.files import FilesMixin
from .window.grid import GridMixin
from .window.groups import GroupsMixin
from .window.history import HistoryMixin
from .window.hardware import HardwareMixin
from .window.lists import ListsMixin
from .window.playback import PlaybackMixin
from .window.remote import RemoteMixin
from .window.video import VideoMixin
from .window.web import WebMixin
from .window.tools import ToolsMixin

FILE_FILTER = f"Show {APP_NAME} (*.cueshow);;JSON (*.json);;Tutti i file (*)"
AUTOSAVE_SECONDS = 5


class Meter(QWidget):
    """Livelli di uscita: un gruppo di barre per ogni scheda aperta, una barra per canale."""
    BAR, GAP, SEP = 5, 1, 6

    def __init__(self, audio, parent=None):
        super().__init__(parent)
        self.audio = audio
        self.setFixedHeight(56)
        self.setMinimumWidth(18)

    def _outputs(self):
        return list({id(o): o for o in self.audio.outputs.values()}.values())

    def update(self):
        outs = self._outputs()
        w = 4 + sum(len(o.meter) * (self.BAR + self.GAP) for o in outs) + self.SEP * max(0, len(outs) - 1)
        if self.width() != max(18, w):
            self.setFixedWidth(max(18, min(w, 420)))
            self.setToolTip("\n".join(tr("{0}: {1} canali", o.name, o.channels) for o in outs))
        super().update()

    def paintEvent(self, e):
        import math
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(20, 20, 24))
        h = self.height() - 2
        x = 2
        for oi, o in enumerate(self._outputs()):
            if oi:
                p.fillRect(int(x + self.SEP / 2 - 2), 2, 1, h - 2, QColor(70, 70, 80))
                x += self.SEP
            for v in o.meter:
                db = 20 * math.log10(max(float(v), 1e-5))
                frac = max(0.0, min(1.0, (db + 60) / 60))
                col = QColor(220, 60, 50) if db > -1 else QColor(230, 200, 50) if db > -12 else QColor(70, 200, 100)
                p.fillRect(int(x), int(1 + h * (1 - frac)), self.BAR, int(h * frac), col)
                x += self.BAR + self.GAP
        p.end()


class MasterSlider(QSlider):
    """Cursore del volume master: doppio clic riporta a 0 dB."""

    def mouseDoubleClickEvent(self, e):
        self.setValue(0)


class _BarScroll(QScrollArea):
    """Barra in alto (GO, standby, volume, trasporto…) che non impone mai la sua larghezza alla finestra: se lo
    spazio non basta compare una barra di scorrimento orizzontale invece di allargare la finestra oltre lo schermo
    (con molti pulsanti — proiettori, mixer, regie — o caratteri grandi)."""

    def __init__(self, inner):
        super().__init__()
        self.inner = inner
        self.setWidget(inner)
        self.setWidgetResizable(True)
        self.setFrameShape(QScrollArea.NoFrame)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self._fit()

    def minimumSizeHint(self):
        from PySide6.QtCore import QSize
        return QSize(120, self.height())

    def sizeHint(self):
        from PySide6.QtCore import QSize
        return QSize(self.inner.sizeHint().width(), self.height())

    def _fit(self):
        need = self.inner.minimumSizeHint().width() > self.viewport().width() + 1
        h = self.inner.minimumSizeHint().height() + (self.horizontalScrollBar().sizeHint().height() if need else 0)
        if self.height() != h:
            self.setFixedHeight(h)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._fit()

    def event(self, e):
        from PySide6.QtCore import QEvent
        r = super().event(e)
        if e.type() == QEvent.LayoutRequest:
            self._fit()
        return r


class MainWindow(HardwareMixin, ClusterMixin, PlaybackMixin, EditingMixin, GroupsMixin, GridMixin, ListsMixin,
                 RemoteMixin, WebMixin, VideoMixin, FilesMixin, HistoryMixin, ToolsMixin, QMainWindow):
    def __init__(self, path=None):
        super().__init__()
        from .rt import install as _rt_install
        _rt_install()                    # misura del garbage collector, GIL ceduto più spesso al thread audio
        from PySide6.QtWidgets import QApplication as _QA
        from .context_guard import install as _ctx_install
        _ctx_install(_QA.instance())     # niente menu contestuali «fantasma» sotto un menu appena scelto
        self.show_data = Show()
        self.loader = MediaLoader()
        self.audio = AudioEngine()
        self.comp = Compositor()
        self.ctrl = Controller(self.show_data, self.audio, self.loader, self.comp)
        from .video_deck import VideoPreloader
        self.ctrl.video_decks = VideoPreloader()     # video tenuti pronti (cue vicine al playhead, GRID)
        self._preload_at = 0.0
        self.ctrl.visual_started = self._ensure_output_visible
        # istanze secondarie (master / slave / ridondanza): avvolge i comandi del controller prima di
        # qualsiasi collegamento dell'interfaccia
        from .cluster import ClusterHub
        self.cluster = ClusterHub(self.ctrl, self)
        self.cluster.show_fn = lambda: self.show_data
        self.cluster.hw_fn = self._cluster_hw
        self.cluster.joinRequest.connect(self._cluster_join)
        self.cluster.commandReceived.connect(self.cluster.apply_command)
        self.cluster.showReceived.connect(self._cluster_show)
        self.cluster.masterLost.connect(self._cluster_lost)
        self.cluster.masterBack.connect(self._cluster_back)
        self.cluster.clientsChanged.connect(self._cluster_indicator)
        self.cluster.roleChanged.connect(self._cluster_indicator)
        self.cluster.kicked.connect(self._cluster_kicked)
        self.cluster.stateReceived.connect(self._cluster_state)
        self.cluster.state_fn = self._cluster_state_info
        self.cluster.chatReceived.connect(self._cluster_chat)
        self.cluster.status.connect(lambda t: self.status(t))
        self.cluster.slaveShow.connect(self._cluster_slave_show)
        self.cluster.upload_dir_fn = self._cluster_upload_dir
        self._slave_timer = QTimer(self)
        self._slave_timer.timeout.connect(self._cluster_slave_tick)
        self._slave_timer.start(300)
        self.hw_bad = {}
        from .projectors import ProjectorManager, USER_PLUGIN_DIR
        self.projectors = ProjectorManager()
        self.ctrl.projectors = self.projectors
        self.projectors.finished.connect(self._projector_done)
        from .mixers import MixerManager
        self.mixers = MixerManager()
        self.ctrl.mixers = self.mixers
        self.mixers.finished.connect(self._mixer_done)
        self.mixers.namesChanged.connect(self._mixer_names_changed)
        self.mixers.controlsChanged.connect(self._mixer_controls_changed)
        self.switchers = MixerManager()          # regie video: stessi driver (plugin con SWITCHER = True)
        self.ctrl.switchers = self.switchers
        self.switchers.finished.connect(self._mixer_done)
        self.switchers.controlsChanged.connect(self._switcher_controls_changed)
        try:
            os.makedirs(USER_PLUGIN_DIR, exist_ok=True)
        except OSError:
            pass
        self.osc = OscServer()
        try:
            from .diag_media import install_qt_log
            install_qt_log()                  # (una volta sola) messaggi di Qt Multimedia per la diagnostica
        except Exception:  # noqa: BLE001
            pass
        self.midi = MidiInput()
        from .midi_feedback import MidiFeedback
        self.midi_fb = MidiFeedback(self)          # ritorno dei valori verso i controller (anelli, fader, LED)
        self.learn_dialog = None
        self.output = None
        self._select_guard = False
        self._edit_on = False
        self.qs = _app_settings()
        from .srt import set_local_lang
        set_local_lang(str(self.qs.value("sub_lang_local", "") or ""))

        self._history_init()
        self._build_ui()
        if str(self.qs.value("active_floating", "false")).lower() in ("true", "1"):
            QTimer.singleShot(0, self.float_active)       # cue attive staccate all'ultima chiusura
        self._build_menus()
        self.set_preview_live(str(self.qs.value("preview_live", "true")).lower() in ("true", "1"))
        self._watch_screens()                # proiettori collegati o staccati con Cuevivo aperto
        self._build_shortcuts()
        self._history_reset()

        self.ctrl.changed.connect(self._ctrl_changed)
        self.ctrl.message.connect(self.status)
        self.ctrl.outputRequest.connect(self._output_request)
        self.ctrl.playheadChanged.connect(self._playhead_changed)
        self.loader.infoReady.connect(lambda p: self.model.refresh())
        self.loader.error.connect(lambda p, e: self.status(tr("Errore media «{0}»: {1}", os.path.basename(p), e)))
        self.osc.message.connect(self._osc_message)
        self.osc.client.connect(self._osc_client)
        from .webserver import WebServer
        self.web = WebServer(self._web_state, self._web_lists)
        self.web.command.connect(self._web_command)
        self.web.runningChanged.connect(self.cluster.set_web_info)    # riserva web per la ridondanza
        from .webserver import ProjRelay
        self._web_proj = {}            # id proiettore -> {"result", "ok", "corners", "status"}
        self._web_proj_jobs = {}       # (id, "lens"/"corner") -> future in corso
        self._web_corner_pending = {}  # id -> {(angolo, asse): valore} da inviare appena libero
        self._web_corner_mode = set()  # proiettori con la modalità angoli già attivata dal web
        self._web_relay = ProjRelay()
        self._web_relay.result.connect(self._web_proj_result)
        self._web_corner_timer = QTimer(self)
        self._web_corner_timer.setInterval(15)
        self._web_corner_timer.timeout.connect(self._web_corner_flush)
        self.projectors.finished.connect(self._web_proj_finished)
        self.web.status.connect(self.status)
        self.osc.status.connect(self.status)
        self.midi.message.connect(self._midi_message)
        self.midi.control.connect(self._midi_control)
        self.midi.release.connect(self._midi_release)
        self._ctl_status_t = 0.0
        self.midi.status.connect(self.status)

        self.ui_timer = QTimer(self)
        self.ui_timer.timeout.connect(self._ui_tick)
        self.ui_timer.start(50)

        self._apply_settings(first=True)
        self._update_title()
        # dopo che la finestra è comparsa: recupero da crash oppure ultimo progetto
        QTimer.singleShot(0, lambda: self._startup_open(path))
        self.autosave_timer = QTimer(self)
        self.autosave_timer.timeout.connect(self._autosave)
        self.autosave_timer.start(AUTOSAVE_SECONDS * 1000)
        g = self.qs.value("geometry")
        if g is not None:
            self.restoreGeometry(g)
        else:
            self.resize(1400, 900)

    # =========================================================== costruzione UI
    def _build_ui(self):
        central = QWidget()
        root = QVBoxLayout(central)
        root.setContentsMargins(6, 6, 6, 6)

        # allarme «master perso» (istanza secondaria): banda rossa lampeggiante finché non si preme OK
        from .ui_cluster import LostMasterAlarm
        self.lost_alarm = LostMasterAlarm(self)
        self.lost_alarm.promoteRequested.connect(lambda: self.cluster_promote())
        root.addWidget(self.lost_alarm)

        # barra GO
        bar = QHBoxLayout()
        self.go_btn = QPushButton("GO")
        self.go_btn.setFixedSize(150, 70)
        self.go_btn.setStyleSheet(
            "QPushButton{background:#1f8f45;color:white;font-size:30px;font-weight:bold;border-radius:8px;}"
            "QPushButton:pressed{background:#2bc060;}")
        self.go_btn.setFocusPolicy(Qt.NoFocus)
        self.go_btn.clicked.connect(self.go)
        bar.addWidget(self.go_btn)
        from .ui_lists import GoTarget, ListTabs
        self.go_target = GoTarget()
        self.go_target.changed.connect(self._go_target_changed)
        bar.addWidget(self.go_target, 0, Qt.AlignVCenter)
        from .ui_inputs import KeysMode
        self.keys_mode = KeysMode()                   # tasti STD / PRES (telecomando presenter, tasto destro = GO)
        self.keys_mode.changed.connect(self.set_keys_mode)
        bar.addWidget(self.keys_mode, 0, Qt.AlignVCenter)
        bar.addSpacing(6)
        sb = QVBoxLayout()
        from .ui_elide import ElidedLabel
        self.standby = ElidedLabel("—")       # nomi lunghi: puntini, non allargano la barra
        f = QFont()
        f.setPointSize(16)
        f.setBold(True)
        self.standby.setFont(f)
        self.standby_notes = ElidedLabel("")
        self.standby_notes.setStyleSheet("color:#aaa;")
        sb.addWidget(QLabel(tr("In attesa (standby):")))
        sb.addWidget(self.standby)
        sb.addWidget(self.standby_notes)
        bar.addLayout(sb, 1)
        # pannello a scomparsa dei proiettori (visibile se ce n'è almeno uno configurato)
        from .ui_projpanel import ProjectorPanel
        self.proj_btn = QPushButton(tr("📽 Proiettori ▾"))
        self.proj_btn.setCheckable(True)
        self.proj_btn.setFocusPolicy(Qt.NoFocus)
        self.proj_btn.setFixedHeight(40)
        self.proj_btn.setToolTip(tr("Controllo diretto dei proiettori configurati"))
        self.proj_btn.setStyleSheet("QPushButton{padding:0 10px;font-weight:bold;}"
                                    "QPushButton:checked{background:#3a4a6a;color:white;}")
        self.proj_panel = ProjectorPanel(self.projectors, self)
        self.proj_panel.visibilityChanged.connect(self.proj_btn.setChecked)
        self.proj_btn.toggled.connect(self._toggle_proj_panel)
        self._build_shortcuts(self.proj_panel)
        sc = QShortcut(QKeySequence("F9"), self.proj_panel)
        sc.activated.connect(self.toggle_projector_panel)
        bar.addWidget(self.proj_btn, 0, Qt.AlignVCenter)
        self.proj_btn.setVisible(False)
        # pannello a scomparsa dei mute dei mixer
        from .ui_mixers import MixerPanel
        self.mix_btn = QPushButton(tr("≣ Mixer ▾"))
        self.mix_btn.setCheckable(True)
        self.mix_btn.setFocusPolicy(Qt.NoFocus)
        self.mix_btn.setFixedHeight(40)
        self.mix_btn.setToolTip(tr("Mute dei mixer configurati (F10)"))
        self.mix_btn.setStyleSheet("QPushButton{padding:0 10px;font-weight:bold;}"
                                   "QPushButton:checked{background:#3a4a6a;color:white;}")
        self.mix_panel = MixerPanel(self.mixers, self)
        self.mix_panel.visibilityChanged.connect(self.mix_btn.setChecked)
        self.mix_btn.toggled.connect(self._toggle_mix_panel)
        self._build_shortcuts(self.mix_panel)
        bar.addWidget(self.mix_btn, 0, Qt.AlignVCenter)
        self.mix_btn.setVisible(False)
        # pannello a scomparsa delle regie video (visibile se ce n'è almeno una configurata)
        self.sw_btn = QPushButton(tr("◧ Regie ▾"))
        self.sw_btn.setCheckable(True)
        self.sw_btn.setFocusPolicy(Qt.NoFocus)
        self.sw_btn.setFixedHeight(40)
        self.sw_btn.setToolTip(tr("Comandi diretti delle regie video configurate (F11)"))
        self.sw_btn.setStyleSheet("QPushButton{padding:0 10px;font-weight:bold;}"
                                  "QPushButton:checked{background:#3a4a6a;color:white;}")
        self.sw_panel = MixerPanel(self.switchers, self, switchers=True)
        self.sw_panel.visibilityChanged.connect(self.sw_btn.setChecked)
        self.sw_btn.toggled.connect(self._toggle_sw_panel)
        self._build_shortcuts(self.sw_panel)
        bar.addWidget(self.sw_btn, 0, Qt.AlignVCenter)
        self.sw_btn.setVisible(False)
        # volume globale (master): vale per audio e video
        mv = QVBoxLayout()
        # ridondanza collegata al master: comandi ai dispositivi esterni sospesi (li manda il master)
        self.held_label = QLabel(tr("⚠ Ridondanza: comandi esterni sospesi"))
        self.held_label.setAlignment(Qt.AlignCenter)
        self.held_label.setToolTip(tr("Questa istanza è in ridondanza: mixer, regie video, proiettori, OSC e MIDI in "
                                      "uscita ricevono i comandi solo dal master. Ripartono da qui se il master viene "
                                      "perso o se l'istanza viene promossa o scollegata."))
        self.held_label.setStyleSheet("background:#c96a00;color:white;font-weight:bold;border-radius:4px;"
                                      "padding:1px 6px;")
        self.held_label.setVisible(False)
        mv.addWidget(self.held_label)
        self.master_label = QLabel(tr("Volume master"))
        self.master_label.setAlignment(Qt.AlignCenter)
        self.master_label.setStyleSheet("font-weight:bold;")
        self.master_slider = MasterSlider(Qt.Horizontal)
        self.master_slider.setRange(-600, 60)        # decimi di dB
        self.master_slider.setMinimumWidth(100)     # si stringe sugli schermi piccoli (1366×768)
        self.master_slider.setMaximumWidth(180)
        self.master_slider.setFocusPolicy(Qt.NoFocus)
        self.master_slider.setToolTip(tr("Volume globale di audio e video · doppio clic = 0 dB"))
        self.master_slider.valueChanged.connect(self._master_changed)
        mv.addStretch(1)
        mv.addWidget(self.master_label)
        mv.addWidget(self.master_slider)
        mv.addStretch(1)
        bar.addLayout(mv)
        # volume del preascolto (solo se il preascolto è configurato)
        self.pfl_box = QWidget()
        pv = QVBoxLayout(self.pfl_box)
        pv.setContentsMargins(0, 0, 0, 0)
        self.pfl_label = QLabel(tr("Preascolto"))
        self.pfl_label.setAlignment(Qt.AlignCenter)
        self.pfl_label.setStyleSheet("font-weight:bold;color:#3d8fd6;")
        self.pfl_slider = MasterSlider(Qt.Horizontal)
        self.pfl_slider.setRange(-600, 120)
        self.pfl_slider.setMinimumWidth(80)
        self.pfl_slider.setMaximumWidth(130)
        self.pfl_slider.setFocusPolicy(Qt.NoFocus)
        self.pfl_slider.setToolTip(tr("Volume del preascolto (cuffia): solo le cue con «Preascolto» · doppio clic = 0 dB"))
        self.pfl_slider.valueChanged.connect(self._pfl_changed)
        pv.addStretch(1)
        pv.addWidget(self.pfl_label)
        pv.addWidget(self.pfl_slider)
        pv.addStretch(1)
        bar.addWidget(self.pfl_box)
        self.pfl_box.setVisible(False)
        # Duck: il Master ducking (riduzione dell'uscita master quando parla il microfono del ducking)
        self.duck_btn = QPushButton(tr("Duck"))
        self.duck_btn.setCheckable(True)
        self.duck_btn.setFocusPolicy(Qt.NoFocus)
        self.duck_btn.setFixedHeight(32)
        self.duck_btn.setMinimumWidth(64)
        self.duck_btn.toggled.connect(self._duck_master_toggled)
        self.duck_btn.setContextMenuPolicy(Qt.CustomContextMenu)
        self.duck_btn.customContextMenuRequested.connect(lambda *_: self.ducking_dialog())
        # DIM: abbassa subito l'uscita master della riduzione del Master ducking (anche senza microfono)
        self.dim_btn = QPushButton("DIM")
        self.dim_btn.setCheckable(True)
        self.dim_btn.setFocusPolicy(Qt.NoFocus)
        self.dim_btn.setFixedHeight(32)
        self.dim_btn.setMinimumWidth(64)
        self.dim_btn.toggled.connect(self.set_dim)
        self.dim_btn.setContextMenuPolicy(Qt.CustomContextMenu)
        self.dim_btn.customContextMenuRequested.connect(lambda *_: self.ducking_dialog())
        dv = QVBoxLayout()
        dv.setSpacing(4)
        dv.addStretch(1)
        dv.addWidget(self.duck_btn)
        dv.addWidget(self.dim_btn)
        dv.addStretch(1)
        bar.addLayout(dv)
        self._dim_look = None
        self._transport_btns = []          # (pulsante, testo, testo corto per schermi stretti)
        self._duck_look = None
        for text, color, fn, tip in (
            (tr("❚❚ Pausa"), "#8a6d1a", self.pause_all, "F7"),
            (tr("▶ Riprendi"), "#2d5f8a", self.resume_all, "F8"),
            (tr("■ STOP TUTTO"), "#9b2525", self.stop_all, "Esc"),
        ):
            b = QPushButton(text)
            b.setFixedHeight(70)
            b.setMinimumWidth(64)
            b.setFocusPolicy(Qt.NoFocus)
            b.setToolTip(text + " (" + tip + ")")
            self._transport_btns.append((b, text, text.split(" ")[0] + (" STOP" if fn == self.stop_all else "")))
            b.setStyleSheet(f"QPushButton{{background:{color};color:white;font-weight:bold;"
                            f"font-size:14px;border-radius:8px;padding:0 12px;}}")
            b.clicked.connect(fn)
            bar.addWidget(b)
        self.meter = Meter(self.audio)
        bar.addWidget(self.meter)
        self.clock = QLabel("00:00:00")
        cf = QFontDatabase.systemFont(QFontDatabase.FixedFont)     # monospazio su ogni sistema
        cf.setPointSize(18)
        self.clock.setFont(cf)
        bar.addWidget(self.clock)
        self._bar_widget = QWidget()
        self._bar_widget.setLayout(bar)
        bar.setContentsMargins(0, 0, 0, 0)
        root.addWidget(_BarScroll(self._bar_widget))

        # tabella cue
        self.model = CueTableModel(self.show_data, self.ctrl, self.loader)
        self.model.filesDropped.connect(self._files_dropped)
        self.model.rowsMoved.connect(self._rows_moved)
        self.model.rowsCopied.connect(self._rows_copied)
        self.model.cuesDropped.connect(lambda ids, row, copy: self.drop_cues(ids, self.show_data.view, row=row, copy=copy))
        self.model.edited.connect(self._model_edited)
        from .ui_cuelist import CueTableView
        self.table = CueTableView()
        self.table.setModel(self.model)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table.setDragDropMode(QAbstractItemView.DragDrop)
        self.table.setDefaultDropAction(Qt.MoveAction)
        self.table.setDragDropOverwriteMode(False)
        self.table.setDropIndicatorShown(True)
        self.table.setAcceptDrops(True)
        self.table.setEditTriggers(QAbstractItemView.DoubleClicked | QAbstractItemView.EditKeyPressed)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(28)
        self.table.setAlternatingRowColors(True)
        self.table.setItemDelegateForColumn(C_STATE, StateDelegate(self.ctrl, lambda: self.show_data, self.table))
        self.table.setItemDelegateForColumn(C_PFL, PflDelegate(lambda: self.show_data, self.toggle_pfl, self.table))
        self.table.setColumnHidden(C_PFL, True)          # compare quando il preascolto è configurato
        hh = self.table.horizontalHeader()
        # tutte le colonne si ridimensionano trascinando il bordo dell'intestazione (doppio clic: larghezza del
        # contenuto); «Stato» riempie lo spazio rimasto (senza mai allargare la tabella oltre la finestra). Le
        # larghezze restano tra un avvio e l'altro.
        hh.setSectionResizeMode(QHeaderView.Interactive)
        hh.setStretchLastSection(False)
        hh.setSectionResizeMode(C_STATE, QHeaderView.Stretch)
        hh.setMinimumSectionSize(24)
        widths = [30, 50, 125, 300, 220, 70, 70, 110, 190, 50]
        saved = self.qs.value("cuelist_widths")
        try:
            saved = [int(x) for x in (saved or [])]
        except (TypeError, ValueError):
            saved = []
        for col, w in enumerate(widths):
            if col == C_STATE:
                continue                       # si adatta da sola allo spazio che resta
            self.table.setColumnWidth(col, saved[col] if col < len(saved) and saved[col] >= 24 else w)

        def save_widths(*_a):
            try:
                self.qs.setValue("cuelist_widths", self.table.preferred_widths(len(widths)))
                self.qs.sync()
            except RuntimeError:
                pass
        self._save_col_timer = QTimer(self)
        self._save_col_timer.setSingleShot(True)
        self._save_col_timer.setInterval(400)
        self._save_col_timer.timeout.connect(save_widths)
        hh.sectionResized.connect(lambda *_a: self._save_col_timer.start())
        self.table.selectionModel().selectionChanged.connect(self._selection_changed)
        self.table.doubleClicked.connect(self._row_double_clicked)
        # clic su una riga (anche già selezionata) la mette in standby
        self.table.clicked.connect(self._table_clicked)

        # pannello destro
        right = QWidget()
        rv = QVBoxLayout(right)
        rv.setContentsMargins(0, 0, 0, 0)
        self._build_active_area(rv)           # cue attive (dimensione, filtri, finestra separata)
        ph = QHBoxLayout()
        ph.setContentsMargins(0, 0, 0, 0)
        ph.addWidget(QLabel(tr("Anteprima uscita video")))
        ph.addStretch(1)
        # video in movimento nell'anteprima: spento, un fotogramma ogni 2 s (su un computer lento alleggerisce
        # la GUI, e il video in uscita resta fluido)
        self.preview_live_btn = QPushButton(tr("Video in movimento"))
        self.preview_live_btn.setCheckable(True)
        self.preview_live_btn.setFocusPolicy(Qt.NoFocus)
        self.preview_live_btn.setToolTip(tr("Acceso: i video si muovono nelle anteprime della regia. Spento: un "
                                            "fotogramma ogni 2 secondi, per alleggerire un computer lento (il "
                                            "video in uscita non cambia)."))
        self.preview_live_btn.setStyleSheet("QPushButton{padding:1px 8px;font-size:11px;}"
                                            "QPushButton:!checked{color:#e0b050;}")
        self.preview_live_btn.toggled.connect(self.set_preview_live)
        ph.addWidget(self.preview_live_btn)
        rv.addLayout(ph)
        self.preview = OutputPreview(self.comp, self._output_aspect)
        self.preview.selected_fn = self._current_cue
        self.preview.size_fn = self._visual_size
        self.preview.badge_fn = self._preview_badge
        self.preview.edited.connect(self._preview_edited)
        rv.addWidget(self.preview, 1)

        left = QWidget()
        lv = QVBoxLayout(left)
        lv.setContentsMargins(0, 0, 0, 0)
        lv.setSpacing(2)
        self.list_tabs = ListTabs()
        self.list_tabs.currentChanged.connect(self.show_list)
        self.list_tabs.addRequested.connect(self.add_panel)
        self.list_tabs.renameRequested.connect(self.rename_panel)
        self.list_tabs.deleteRequested.connect(self.delete_panel)
        self.list_tabs.moveRequested.connect(self.move_panel)
        self.list_tabs.addGridRequested.connect(lambda: self.add_panel("grid"))
        fb = self.list_tabs.follow_btn
        fb.setChecked(str(self.qs.value("playhead_follows", "false")).lower() in ("true", "1"))
        fb.toggled.connect(lambda on: self.qs.setValue("playhead_follows", bool(on)))
        self.list_tabs.kindRequested.connect(self.set_panel_kind)
        self.list_tabs.disableRequested.connect(self.set_panel_disabled)
        self.list_tabs.cuesDropped.connect(lambda i, ids, copy: self.drop_cues(ids, i, copy=copy))
        lv.addWidget(self.list_tabs)
        # GO locale del PANEL visualizzato (solo con «GO su: MAIN»)
        self.local_go = QWidget()
        self.local_go.setObjectName("localGo")
        self.local_go.setStyleSheet("#localGo{background:#24303f;border-radius:5px;}")
        lg = QHBoxLayout(self.local_go)
        lg.setContentsMargins(6, 4, 6, 4)
        self.local_go_btn = QPushButton("GO")
        self.local_go_btn.setFixedSize(110, 36)
        self.local_go_btn.setFocusPolicy(Qt.NoFocus)
        self.local_go_btn.setStyleSheet(
            "QPushButton{background:#1f8f45;color:white;font-size:16px;font-weight:bold;border-radius:6px;}"
            "QPushButton:pressed{background:#2bc060;}QPushButton:disabled{background:#3a4a3f;color:#888;}")
        self.local_go_btn.setToolTip(tr("GO su questo PANEL (il GO principale resta sulla MAIN)"))
        self.local_go_btn.clicked.connect(self.local_go_pressed)
        lg.addWidget(self.local_go_btn)
        self.local_stop_btn = QPushButton("STOP")
        self.local_stop_btn.setFixedSize(110, 36)
        self.local_stop_btn.setFocusPolicy(Qt.NoFocus)
        self.local_stop_btn.setStyleSheet(
            "QPushButton{background:#b3261e;color:white;font-size:16px;font-weight:bold;border-radius:6px;}"
            "QPushButton:pressed{background:#e0453a;}QPushButton:disabled{background:#4a3a3a;color:#888;}")
        self.local_stop_btn.setToolTip(tr("Ferma solo le cue di questo PANEL (le altre liste continuano)"))
        self.local_stop_btn.clicked.connect(self.local_stop_pressed)
        lg.addWidget(self.local_stop_btn)
        from .ui_elide import ElidedLabel
        self.local_standby = ElidedLabel()
        self.local_standby.setStyleSheet("color:#e8e8ee;font-size:14px;font-weight:bold;")
        lg.addWidget(self.local_standby, 1)
        self.local_go.setVisible(False)
        lv.addWidget(self.local_go)
        # la lista (tabella) oppure, per un PANEL GRID, le caselle; la tabella resta la «selezione» comune
        from .ui_grid import GridPanel
        self.grid = GridPanel(self)
        self.view_stack = QStackedWidget()
        self.view_stack.addWidget(self.table)
        self.view_stack.addWidget(self.grid)
        lv.addWidget(self.view_stack, 1)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.viewport().installEventFilter(self)     # doppio clic nello spazio vuoto = nuova cue
        self.table.customContextMenuRequested.connect(self._table_menu)
        top = QSplitter(Qt.Horizontal)
        top.addWidget(left)
        top.addWidget(right)
        top.setStretchFactor(0, 3)
        top.setStretchFactor(1, 1)
        top.setSizes([1000, 380])

        self.inspector = Inspector(lambda: self.show_data, self.ctrl, self.loader)
        self.inspector.duck_dialog_fn = lambda: self.ducking_dialog()
        self.inspector.normalize_fn = lambda cue: self.normalize_dialog().set_checked([cue.id])
        self.inspector.reveal_fn = self.reveal_cue
        self.inspector.bus_dialog_fn = lambda: self.bus_dialog()
        self.inspector.live_dialog_fn = lambda: self.video_inputs_dialog()
        self.inspector.edited.connect(self._inspector_edited)
        self.inspector.size_fn = self._visual_size
        self.inspector.out_size_fn = lambda: self.comp.out_size
        self.inspector.testRequested.connect(self.test_cue)
        self.inspector.stopRequested.connect(lambda cid: self.ctrl.stop_cue(cid, 0.1))
        self.inspector.learnMidi.connect(self.learn_midi)
        self.inspector.learnMidiControl.connect(lambda cb: self.learn_midi(cb, None, "control"))
        self.inspector.hotkey_fn = self.learn_hotkey
        self.inspector.marker_key_fn = self.learn_marker_hotkey
        self.inspector.marker_key_set_fn = self.set_marker_hotkey
        self.inspector.set_hotkey_fn = self.set_hotkey
        self.inspector.color_fn = self.grid_set_color
        self.inspector.oscSend.connect(self._send_osc_now)

        vsplit = QSplitter(Qt.Vertical)
        vsplit.addWidget(top)
        vsplit.addWidget(self.inspector)
        vsplit.setSizes([520, 380])
        root.addWidget(vsplit, 1)
        self.setCentralWidget(central)
        self.statusBar().showMessage(tr("Pronto"))
        self.engine_label = QLabel()
        self.engine_label.setMinimumWidth(80)            # testo lungo: si taglia invece di allargare la finestra
        self.engine_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.statusBar().addPermanentWidget(self.engine_label, 1)
        self.cluster_btn = QPushButton("")
        self.cluster_btn.setFlat(True)
        self.cluster_btn.setFocusPolicy(Qt.NoFocus)
        self.cluster_btn.clicked.connect(self._cluster_clicked)
        self.cluster_btn.setVisible(False)
        self.statusBar().addPermanentWidget(self.cluster_btn)
        self.version_btn = QPushButton("")
        self.version_btn.setFlat(True)
        self.version_btn.setFocusPolicy(Qt.NoFocus)
        self.version_btn.clicked.connect(lambda: self.versions_dialog())
        self.version_btn.setVisible(False)
        self.statusBar().addPermanentWidget(self.version_btn)

    def _build_menus(self):
        mb = self.menuBar()

        def add(menu, text, fn, shortcut=None):
            a = QAction(text, self)
            if shortcut:
                a.setShortcut(QKeySequence(shortcut))
            a.triggered.connect(fn)
            menu.addAction(a)
            return a

        m = mb.addMenu(tr("&File"))
        add(m, tr("Nuovo show"), self.new_show, "Ctrl+N")
        add(m, tr("Apri…"), self.open_dialog, "Ctrl+O")
        add(m, tr("Salva"), self.save, "Ctrl+S")
        add(m, tr("Salva con nome…"), self.save_as, "Ctrl+Shift+S")
        m.addSeparator()
        add(m, tr("Export bundle…"), lambda: self.export_bundle())
        add(m, tr("Import bundle…"), lambda: self.import_bundle())
        add(m, tr("Trova file mancanti…"), lambda: self.missing_files_dialog())
        add(m, tr("Esporta cue sheet (PDF / CSV)…"), lambda: self.export_cue_sheet())
        m.addSeparator()
        add(m, tr("Versioni dello show…"), self.versions_dialog, "Ctrl+Alt+V")
        add(m, tr("Copie precedenti dello show…"), self.snapshots_dialog)
        m.addSeparator()
        add(m, tr("Esci"), self.close, "Ctrl+Q")

        m = mb.addMenu(tr("&Modifica"))
        self.act_undo = add(m, tr("Annulla"), self.undo, "Ctrl+Z")
        self.act_redo = add(m, tr("Ripeti"), self.redo, "Ctrl+Shift+Z")
        sc = QShortcut(QKeySequence("Ctrl+Y"), self)
        sc.setContext(Qt.WindowShortcut)
        sc.activated.connect(self.redo)
        m.addSeparator()
        add(m, tr("Cronologia…"), self.history_dialog, "Ctrl+H")
        m.addSeparator()
        add(m, tr("Colori delle liste cue…"),
            lambda: self.settings_dialog(only=("lists",), title=tr("Colori delle liste cue")))
        self._history_changed()

        m = mb.addMenu(tr("&Cue"))
        for t in CUE_TYPES:
            add(m, tr("Nuova cue {0}", TYPE_LABELS[t]), lambda _=False, t=t: self.add_cue(t))
        from .model import FILE_CUE_TYPES
        sm = m.addMenu(tr("Nuova cue senza file"))       # niente finestra dei file: il file si sceglie dopo
        for t in FILE_CUE_TYPES:
            add(sm, TYPE_LABELS[t], lambda _=False, t=t: self.add_cue(t, empty=True))
        m.addSeparator()
        add(m, tr("Duplica"), self.duplicate, "Ctrl+D")
        add(m, tr("Crea collegamento alla cue selezionata"), self.create_link, "Ctrl+L")
        add(m, tr("Sottotitoli SRT per la cue selezionata…"), self.add_subtitles)
        add(m, tr("Abilita / disabilita le selezionate"), self.toggle_disabled, "Ctrl+Shift+D")
        add(m, tr("Trova e modifica…"), self.find_edit_dialog, "Ctrl+Shift+F")
        a_del = add(m, tr("Elimina"), self.delete_cues, "Delete")
        a_del.setShortcuts(delete_keys())             # macOS: anche ⌘⌫ (Cmd+Backspace), il «Canc» dei Mac
        add(m, tr("Sposta su"), lambda: self.move_selected(-1), "Ctrl+Up")
        add(m, tr("Sposta giù"), lambda: self.move_selected(1), "Ctrl+Down")
        add(m, tr("Rinumera tutte (lista visualizzata)"), self.renumber)
        m.addSeparator()
        add(m, tr("Raggruppa le selezionate"), self.group_selected, "Ctrl+Shift+G")
        add(m, tr("Espandi / compatta gruppo"), lambda: self.toggle_group(), "Ctrl+E")
        add(m, tr("Togli dal gruppo"), self.remove_from_group)
        add(m, tr("Sciogli il gruppo"), self.ungroup_selected)
        self.move_menu = m.addMenu(tr("Sposta le selezionate in"))
        self.move_menu.aboutToShow.connect(lambda: self._fill_move_menu(self.move_menu))
        m.addSeparator()
        add(m, tr("Nuovo PANEL"), self.add_panel, "Ctrl+Shift+N")
        add(m, tr("Lista successiva"), lambda: self.show_list((self.show_data.view + 1) % len(self.show_data.lists)),
            "Ctrl+PgDown")
        add(m, tr("Lista precedente"), lambda: self.show_list((self.show_data.view - 1) % len(self.show_data.lists)),
            "Ctrl+PgUp")
        m.addSeparator()
        add(m, tr("Prova cue selezionata"), lambda: self.test_cue(self._current_cue().id) if self._current_cue() else None, "Ctrl+T")

        m = mb.addMenu(tr("&Riproduzione"))
        add(m, "GO", self.go)
        add(m, tr("Stop tutto"), self.stop_all)
        add(m, tr("Pausa tutto"), self.pause_all)
        add(m, tr("Riprendi tutto"), self.resume_all)
        add(m, tr("Playhead alla prima cue"), lambda: self.ctrl.set_playhead(0), "Home")
        m.addSeparator()
        add(m, tr("Crossfade alla successiva"), self.crossfade_next, "F6")
        add(m, tr("Testo: frase successiva"), lambda: self.text_step(1), "Alt+Right")
        add(m, tr("Testo: frase precedente"), lambda: self.text_step(-1), "Alt+Left")

        m = mb.addMenu(tr("&Normalizza"))
        add(m, tr("Normalizza il volume delle cue (LUFS)…"), self.normalize_dialog)
        add(m, tr("Misuratore LUFS in tempo reale…"), self.loudness_meter)

        m = mb.addMenu(tr("&Uscita video"))
        self.act_out_show = add(m, tr("Mostra finestra di uscita"), self.toggle_output, "Ctrl+Shift+O")
        self.act_full = add(m, tr("Schermo intero"), self.toggle_fullscreen)
        self.act_full.setCheckable(True)
        self.screens_menu = m.addMenu(tr("Schermo di uscita"))
        self.screens_menu.aboutToShow.connect(self._fill_screens)
        m.addSeparator()
        # come le cue «Schermo intero» Blank / Freeze: a mano, anche per uscirne
        self.act_blank = add(m, tr("Blank (uscita nera)"), lambda: self.comp.set_blank(self.act_blank.isChecked()))
        self.act_blank.setCheckable(True)
        self.act_freeze = add(m, tr("Freeze (immagine bloccata)"),
                              lambda: self.comp.freeze() if self.act_freeze.isChecked() else self.comp.unfreeze())
        self.act_freeze.setCheckable(True)
        m.aboutToShow.connect(lambda: (self.act_blank.setChecked(self.comp.blank),
                                       self.act_freeze.setChecked(self.comp.frozen is not None)))
        m.addSeparator()
        add(m, tr("Geometria a 4 angoli…"), self.geometry_dialog, "Ctrl+G")
        self.act_grid = add(m, tr("Griglia di test"), self.toggle_grid)
        self.act_grid.setCheckable(True)
        self.act_preview_live = add(m, tr("Video in movimento nelle anteprime"),
                                    lambda: self.set_preview_live(self.act_preview_live.isChecked()))
        self.act_preview_live.setCheckable(True)
        from .video_output import ENGINES, engine_labels
        from PySide6.QtGui import QActionGroup as _AG
        em = m.addMenu(tr("Motore video"))
        grp = _AG(em)
        self.engine_actions = {}
        for k in ENGINES:
            a = em.addAction(engine_labels()[k])
            a.setCheckable(True)
            grp.addAction(a)
            a.triggered.connect(lambda _=False, k=k: self.set_video_engine(k))
            self.engine_actions[k] = a
        self.act_vpre = add(m, tr("Precarica i video (cue con «Precarica»)"), self._toggle_video_preload)
        self.act_vpre.setCheckable(True)
        m.addSeparator()
        self.sublang_menu = m.addMenu(tr("Lingua dei sottotitoli di questa istanza"))
        self.sublang_menu.aboutToShow.connect(self._fill_sublang)

        m = mb.addMenu(tr("Au&dio"))
        add(m, tr("Audio, OSC e MIDI…"), lambda: self.settings_dialog(), "Ctrl+,")
        add(m, tr("Bus effetti (riverbero, delay…)…"), self.bus_dialog)
        add(m, tr("Ducking…"), self.ducking_dialog)

        m = mb.addMenu(tr("I&stanze"))
        add(m, tr("WEB control…"), lambda: self.settings_dialog(("web",), tr("WEB control")))
        add(m, tr("Istanze secondarie…"), lambda: self.settings_dialog(("instances",), tr("Istanze secondarie")))
        m.addSeparator()
        add(m, tr("Diventa slave…"), self.become_slave)
        self.act_leave = add(m, tr("Esci dalla modalità slave (diventa indipendente)"), self.cluster_promote)
        self.act_leave.setEnabled(False)
        add(m, tr("Istanze e messaggi…"), self._cluster_clicked, "Ctrl+M")

        m = mb.addMenu(tr("&Periferiche"))
        add(m, tr("Proiettori…"), self.projectors_dialog)
        add(m, tr("Pannello proiettori"), self.toggle_projector_panel, "F9")
        m.addSeparator()
        add(m, tr("Mixer e schede audio…"), self.mixers_dialog)
        add(m, tr("Pannello mixer"), self.toggle_mixer_panel, "F10")
        m.addSeparator()
        add(m, tr("Regie video…"), self.switchers_dialog)
        add(m, tr("Pannello regie video"), self.toggle_switcher_panel, "F11")
        m.addSeparator()
        self.inputs_menu = m.addMenu(tr("Ingressi video"))
        self.inputs_menu.aboutToShow.connect(lambda: self._fill_inputs_menu(self.inputs_menu))
        self._fill_inputs_menu(self.inputs_menu)
        m.addSeparator()
        add(m, tr("Tastiera, presenter e mouse…"), self.inputs_dialog)
        m.addSeparator()
        add(m, tr("Profili e plugin dal sito…"), self.repository_dialog)

        from . import i18n
        lm = mb.addMenu(tr("&Lingue") + ("" if i18n.language() == "en" else " / Languages"))
        from PySide6.QtGui import QActionGroup
        grp = QActionGroup(self)
        order = {"it": 0, "en": 1, "sl": 2}
        for code, name in sorted(i18n.available().items(), key=lambda x: (order.get(x[0], 9), x[1].lower())):
            a = QAction(name, self, checkable=True)
            a.setChecked(code == i18n.language())
            a.triggered.connect(lambda _=False, code=code: self._choose_language(code))
            grp.addAction(a)
            lm.addAction(a)

        m = mb.addMenu(tr("&Aiuto"))
        self.help_menu = m
        add(m, tr("Comandi OSC / MIDI / tastiera"), lambda: HelpDialog(self).exec())
        add(m, tr("Diagnostica…"), self.diagnostics_dialog)
        add(m, tr("Messaggi dall'autore…"), self.site_messages_window)
        add(m, tr("Informazioni"), self._about)

    def start_update_check(self):
        """All'avvio: la versione pubblicata sul sito si controlla in un thread che non blocca; se è più recente,
        accanto ad «Aiuto» compare «Vedi la nuova versione» (CUEVIVO_NO_UPDATE_CHECK=1 lo disattiva)."""
        from . import __version__
        from .appinfo import env
        from .update_check import UpdateChecker
        if str(env("NO_UPDATE_CHECK", "") or "").strip() not in ("", "0"):
            return None
        self.update_checker = UpdateChecker(self, __version__)
        self.update_checker.messages_found.connect(self._site_messages().received)
        self.update_checker.start()
        return self.update_checker

    def _site_messages(self):
        """Chi riceve e mostra i messaggi dell'autore dal sito (creato al primo uso)."""
        if getattr(self, "site_messages", None) is None:
            from .ui_site_messages import SiteMessages
            self.site_messages = SiteMessages(self)
        return self.site_messages

    def site_messages_window(self):
        """Aiuto › Messaggi dall'autore…: storico dei messaggi ricevuti dal sito e delle proprie risposte (non
        modale; si apre anche senza rete)."""
        return self._site_messages().open(activate=True)

    def repository_dialog(self, updates_only=False):
        """Periferiche › Profili e plugin dal sito: profili OSC e plugin pubblicati sul sito (sempre apribile)."""
        from .ui_repository import open_repository
        return open_repository(self, None, updates_only=updates_only, modal=False)

    def start_plugin_check(self, force=False):
        """All'avvio, con il controllo della versione: al più una volta al giorno legge l'elenco dei profili e
        dei plugin dal sito (thread); con aggiornamenti accanto ad «Aiuto» compare «Aggiornamenti plugin (N)»
        («Aggiornamenti plugin mixer (N)» se sono solo plugin dei mixer usati dallo show o dalle impostazioni).
        CUEVIVO_NO_UPDATE_CHECK=1 lo disattiva (la finestra resta apribile dal menu)."""
        from .appinfo import env
        from .ui_repository import PluginUpdates
        if not force and str(env("NO_UPDATE_CHECK", "") or "").strip() not in ("", "0"):
            return None
        if getattr(self, "plugin_updates", None) is None:
            self.plugin_updates = PluginUpdates(self)
        self.plugin_updates.start(force)
        return self.plugin_updates

    def diagnostics_dialog(self):
        """Aiuto › Diagnostica: carico del processore, buffer audio, uscita video, errori."""
        from .ui_diag import DiagnosticsDialog
        d = getattr(self, "_diag_dlg", None)
        if d is None:
            d = self._diag_dlg = DiagnosticsDialog(self)
        d.show()
        d.raise_()
        d.activateWindow()
        return d

    def _about(self):
        from . import __version__
        from .ui_disclaimer import AUTHOR
        QMessageBox.about(
            self, APP_NAME,
            tr("<b>Cuevivo</b><br>Sistema di cue per spettacolo: audio, video, immagini, "
               "fade, comandi, OSC e MIDI.<br>Python + Qt6 (PySide6) · motore audio PortAudio.")
            + f"<br><br>{tr('Versione {0}', __version__)}<br><b>{AUTHOR}</b><br><br>"
            + tr("⚠ Software sperimentale: non usarlo in produzione."))

    def _build_shortcuts(self, widget=None):
        """Scorciatoie di regia, installate sia sulla finestra principale che sull'uscita."""
        widget = widget or self
        for key, fn in (("Space", lambda: self.input_action("go", "keyboard")), ("Escape", self.stop_all),
                        ("F7", self.pause_all), ("F8", self.resume_all)):
            sc = QShortcut(QKeySequence(key), widget)
            sc.setContext(Qt.WindowShortcut)
            sc.activated.connect(fn)
        if getattr(self, "input_filter", None) is None:
            # tasti del telecomando presenter e tasti laterali del mouse (Periferiche › Tastiera, presenter e mouse)
            from .ui_inputs import InputFilter
            self.input_filter = InputFilter(self)        # si mette sull'applicazione solo se serve

    def control_windows(self):
        """Finestre di regia: principale, uscita, pannelli staccati, cue attive in finestra separata."""
        from PySide6.QtWidgets import QDockWidget
        wins = [self]
        for x in [getattr(self, "output", None), getattr(self, "active_window", None)] + \
                self.findChildren(QDockWidget):
            try:
                if x is not None:
                    wins.append(x.window())
            except RuntimeError:
                pass
        return wins

    def input_action(self, act, source="keyboard"):
        """GO / cue precedente / schermo intero da tastiera, telecomando presenter o mouse. Il GO rispetta il
        blocco del doppio GO (Periferiche › Tastiera, presenter e mouse)."""
        import time
        if act == "go":
            guard = (getattr(self, "input_filter", None) and self.input_filter.p.get("guard_ms")) or 0
            now = time.monotonic()
            last = getattr(self, "_last_input_go", None)
            if guard and last is not None and (now - last) * 1000.0 < guard:
                self.status(tr("GO ignorato: doppio GO entro {0} ms", guard))
                return False
            self._last_input_go = now
            self.go()
            return True
        if act == "prev":
            if self._pdf_prev():
                return True
            self.ctrl.step_playhead(-1)
            self._update_standby()
            return True
        if act == "fullscreen":
            out = getattr(self, "output", None)
            self._output_request("close" if (out is not None and out.isVisible() and out.isFullScreen())
                                 else "open")
            return True
        return False

    def _preview_badge(self):
        """Anteprima: per la cue PDF selezionata in riproduzione, la pagina mostrata sul totale delle pagine del
        file (anche quelle non scelte), es. «pag. 5 / 12». Solo nell'anteprima, mai sull'uscita."""
        from .engine import PdfInstance
        from . import pdf_doc
        c = self._current_cue()
        if c is None or c.type != "pdf":
            return ""
        inst = self.ctrl.instances.get(c.id)
        if not isinstance(inst, PdfInstance) or inst.done or not (0 <= inst.idx < len(inst.pages)):
            return ""
        if getattr(inst, "_total", None) is None:
            inst._total = pdf_doc.page_count(c.file)
        return tr("pag. {0} / {1}", inst.pages[inst.idx] + 1, inst._total or len(inst.pages))

    def _pdf_prev(self):
        """Presenter, PagSu: con il playhead su una cue PDF in riproduzione, oltre la prima pagina, pagina
        precedente (True). Altrimenti False: PagSu va alle cue (playhead indietro), anche dalla prima pagina."""
        from .engine import PdfInstance
        lst = self.ctrl.go_list()
        pds = [x for x in self.ctrl.instances.values() if isinstance(x, PdfInstance) and not x.done
               and not x.user_stopped and getattr(x, "lst", None) is lst and x._playhead_here()]
        if not pds or pds[0].idx <= 0:
            return False
        pds[0].prev()
        return True

    def inputs_dialog(self):
        from .ui_inputs import InputsDialog, save_prefs
        d = InputsDialog(self)
        if d.exec():
            save_prefs(d.result_prefs())
            self._inputs_changed()

    def set_keys_mode(self, mode):
        """Pulsanti STD / PRES della barra in alto."""
        from .ui_inputs import set_mode
        set_mode(mode)
        self._inputs_changed()
        self.status(tr("Tasti: presenter (PagGiù / tasto destro = GO, Ctrl + tasto destro = menu)")
                    if mode == "presenter" else tr("Tasti: standard"))

    def _inputs_changed(self):
        self.input_filter.reload()
        self.keys_mode.set_value(self.input_filter.p["mode"])
        self._rebuild_hotkeys(force=True)            # tasti del presenter: tolti alle scorciatoie delle cue
        self._confirm_hotkey_conflicts()

    # =========================================================== impostazioni
    def _apply_settings(self, first=False, old=None):
        s = self.show_data.settings
        if isinstance(s.get("audio_device"), int):   # versioni precedenti: indice numerico
            s["audio_device"] = None
        self.audio.buffer = s.get("audio_buffer") or "normale"
        if first or old is None or (old.get("audio_device"), old.get("device_channels"), old.get("audio_buffer")) != \
                (s.get("audio_device"), s.get("device_channels"), s.get("audio_buffer")):
            self.audio.start(s.get("audio_device"), s.get("device_channels") or {})
            self._open_cue_outputs()
        self.audio.set_keepalive(s.get("device_keepalive") or {})
        self.audio.master = db_to_lin(float(s.get("master_db", 0)))
        from .audio_engine import preview_settings
        self.audio.preview = preview_settings(s)
        self.audio.preview_gain = db_to_lin(self.audio.preview["db"])
        if self.audio.preview["enabled"]:
            self.audio.ensure_output(self.audio.preview["device"] or None)
        self.pfl_box.setVisible(self.audio.preview["enabled"])
        self.table.setColumnHidden(C_PFL, not self.audio.preview["enabled"])
        self.grid.canvas.update()
        self.pfl_slider.blockSignals(True)
        self.pfl_slider.setValue(int(round(self.audio.preview["db"] * 10)))
        self.pfl_slider.blockSignals(False)
        self._update_pfl_label()
        self.audio.duck.configure(s.get("ducking") or {})
        if self.audio.duck.wanted() and self.audio.duck.error:
            self.status(tr("Ducking: {0}", self.audio.duck.error))
        self.duck_btn.blockSignals(True)
        self.duck_btn.setChecked(bool(self.audio.duck.cfg.get("master_on")))
        self.duck_btn.blockSignals(False)
        self.dim_btn.blockSignals(True)
        self.dim_btn.setChecked(bool(self.audio.duck.cfg.get("dim_on")))
        self.dim_btn.blockSignals(False)
        self._update_duck_btn()
        self._set_projectors(s.get("projectors") or [])
        self._set_mixers(s.get("mixers") or [])
        self._set_switchers(s.get("switchers") or [])
        self._cluster_apply_settings()
        self.master_slider.blockSignals(True)
        self.master_slider.setValue(int(round(float(s.get("master_db", 0)) * 10)))
        self.master_slider.blockSignals(False)
        self._update_master_label()
        self.go_target.set_value(s.get("go_target", "main"))
        if first or old is None or (old.get("osc_in_enabled"), old.get("osc_in_port")) != (
                s.get("osc_in_enabled"), s.get("osc_in_port")):
            if s.get("osc_in_enabled", True):
                self.osc.start(int(s.get("osc_in_port", 53000)))
            else:
                self.osc.stop()
        if first or old is None or (old.get("osc_text_enabled"), old.get("osc_text_port")) != (
                s.get("osc_text_enabled"), s.get("osc_text_port")):
            if s.get("osc_text_enabled", True):
                self.osc.start_text(int(s.get("osc_text_port", 53535)))
            else:
                self.osc.stop_text()
        if first or old is None or (old.get("web_enabled"), old.get("web_port"), old.get("web_pin")) != (
                s.get("web_enabled"), s.get("web_port"), s.get("web_pin")):
            if s.get("web_enabled"):
                self.web.start(int(s.get("web_port", 8080)), s.get("web_pin", ""))
            else:
                self.web.stop()
        self.midi.set_filters(s.get("midi_filters") or {})
        self.midi_fb.configure(s)                  # anche all'apertura dello show: tutti i valori ripartono
        if first or old is None or (old.get("midi_in_ports"), old.get("midi_in_port")) != (
                s.get("midi_in_ports"), s.get("midi_in_port")):
            ports = self._midi_ports()
            if ports:
                self.midi.open(ports)
            else:
                self.midi.close()
        self.comp.corners[:] = [list(c) for c in s.get("output_corners")]
        self.comp.grid = bool(s.get("output_grid", False))
        self.act_grid.setChecked(self.comp.grid)
        cur = self.video_engine_setting()
        for k, a in self.engine_actions.items():
            a.setChecked(k == cur)
        self.act_vpre.setChecked(bool(s.get("video_preload", True)))
        self.act_full.setChecked(bool(s.get("output_fullscreen", True)))
        self.comp.changed()
        self._update_engine_label()

    def _rescan_audio(self):
        self.audio.rescan()
        self._open_cue_outputs()
        self.status(self.audio.status)

    def _web_switch(self, on, port, pin):
        """Interfaccia web accesa / spenta subito dalla casella delle impostazioni."""
        s = self.show_data.settings
        s.update(web_enabled=bool(on), web_port=int(port), web_pin=str(pin or ""))
        self.show_data.dirty = True
        if not on:
            self.web.stop()
            self.status(tr("Interfaccia web spenta"))
            return True
        ok = self.web.start(int(port), pin)
        if not ok:
            s["web_enabled"] = False
        return ok

    def settings_dialog(self, only=("audio", "osc", "midi"), title=None):
        """Impostazioni: di serie Audio, OSC e MIDI (menu Audio); only=("web",) e only=("instances",) per
        «WEB control» e «Istanze secondarie» del menu Istanze."""
        if not isinstance(only, (tuple, list)):      # dal segnale triggered(bool) di un'azione: le schede di serie
            only = ("audio", "osc", "midi")
        d = SettingsDialog(self.show_data.settings, self.learn_midi, self, rescan_fn=self._rescan_audio,
                           web_fn=self._web_switch, only=only, title=title or tr("Audio, OSC e MIDI"),
                           audio=self.audio)
        if d.exec():
            old = dict(self.show_data.settings)
            self.show_data.settings = d.result_settings()
            self.show_data.dirty = True
            self._apply_settings(old=old)
            self.model.refresh()                     # colori delle righe delle liste

    def _master_changed(self, v):
        db = v / 10.0
        self.show_data.settings["master_db"] = db
        self.audio.master = db_to_lin(db)
        self.show_data.dirty = True
        self._update_master_label()

    def toggle_pfl(self, cue, on=None):
        """Manda la cue (o il gruppo, con tutte le sue cue) al preascolto, o la toglie. Vale anche dal vivo."""
        from .ui_cuelist import PFL_TYPES
        if cue is None or cue.type not in PFL_TYPES:
            return
        cue.pfl = (not cue.pfl) if on is None else bool(on)
        self.show_data.dirty = True
        self.model.refresh()
        self.grid.canvas.update()
        if self.inspector.cue is cue:
            self.inspector.set_cue(cue)
        if cue.pfl and not self.audio.preview.get("enabled"):
            self.status(tr("Preascolto non configurato: Audio › Audio, OSC e MIDI › Preascolto"))
        else:
            self.status(tr("PFL {0}: {1}", tr('acceso') if cue.pfl else tr('spento'), cue.label()))

    def _pfl_changed(self, v):
        from .audio_engine import preview_settings
        db = v / 10.0
        pv = preview_settings(self.show_data.settings)
        pv["db"] = db
        self.show_data.settings["preview"] = pv
        self.audio.preview = pv
        self.audio.preview_gain = db_to_lin(db) if db > MIN_DB else 0.0
        self.show_data.dirty = True
        self._update_pfl_label()

    def _update_pfl_label(self):
        db = self.pfl_slider.value() / 10.0
        self.pfl_label.setText(tr("Preascolto  ") + (tr("-∞ dB") if db <= MIN_DB else f"{db:+.1f} dB"))

    def _update_master_label(self):
        db = self.master_slider.value() / 10.0
        txt = tr("-∞ dB") if db <= MIN_DB else f"{db:+.1f} dB"
        self.master_label.setText(tr("Volume master  {0}", txt))

    def reset_underruns(self):
        """Contatori dei buchi audio a zero (Diagnostica › Azzera XRUN), anche l'avviso nella barra di stato."""
        self.audio.reset_underruns()
        self._xrun_hist = []
        self._update_engine_label()

    def _underrun_note(self):
        """Buchi audio negli ultimi 10 s (il contatore delle schede cresce a ogni underrun)."""
        now = time.monotonic()
        hist = getattr(self, "_xrun_hist", None)
        if hist is None:
            hist = self._xrun_hist = []
        n = self.audio.underruns()
        hist.append((now, n))
        while hist and now - hist[0][0] > 10:
            hist.pop(0)
        recent = n - hist[0][1] if hist else 0
        return recent

    def _update_engine_label(self):
        recent = self._underrun_note()
        parts = [self.audio.status]
        if recent:
            parts.insert(0, tr("⚠ {0} buchi audio (underrun) negli ultimi 10 s: aumenta il buffer in Audio › Audio, OSC e MIDI › Audio", recent))
        parts.append(tr("OSC :{0}", self.osc.port) if self.osc.port else tr("OSC off"))
        n = len(self.midi.ports)
        parts.append(tr("MIDI off") if not n else (tr("MIDI on") if n == 1 else tr("MIDI {0} schede", n)))
        if getattr(self, "web", None) is not None and self.web.port:
            parts.append(tr("Web :{0}", self.web.port))
        self.engine_label.setText("  ·  ".join(parts))
        self.engine_label.setStyleSheet("color:#e0b040;font-weight:bold;" if recent else "")

    # =========================================================== varie
    def status(self, msg):
        self.statusBar().showMessage(msg, 8000)

    def _update_title(self):
        name = os.path.basename(self.show_data.path) if self.show_data.path else tr("Senza titolo")
        if len(self.show_data.versions) > 1:
            name += f" [{self.show_data.active.name}]"
        self.setWindowTitle(tr("{0}{1} — Cuevivo", '● ' if self.show_data.dirty else '', name))

    def _update_edit_overlay(self):
        """Con la scheda crop aperta (e non in blind) l'uscita mostra il fermo immagine in modifica."""
        want = None
        cp = self.inspector.crop_panel
        try:
            mp = getattr(self.inspector, "mask_panel", None)
            if cp is not None and (cp.isVisible() or (mp is not None and mp.isVisible())
                                   or self.inspector.cursor_preview()) and not cp.is_blind() \
                    and cp.cue.id not in self.ctrl.instances:
                img = cp.still()
                if img is not None and not img.isNull():
                    want = (cp.cue, cp.state(), img)   # stato al tempo scelto (punti preset)
        except RuntimeError:   # pannello appena distrutto
            want = None
        lay = self.comp.layers.get(EDIT_KEY)
        if want:
            cue, st, img = want
            if lay is None:
                lay = self.comp.add(EDIT_KEY, int(cue.layer), cue.fit, cue=st)
                if not self._edit_on:
                    self._ensure_output_visible()
            lay.cue = st
            lay.image = img
            lay.z = int(cue.layer)
            lay.fit = st.fit
            from .engine import opacity_at
            cp = self.inspector.crop_panel
            pos = float(getattr(cp, "t", 0.0) or 0.0) if cp is not None else 0.0
            lay.opacity = opacity_at(cue, st, pos, getattr(cp, "duration", 0.0))       # curva dei punti e fade al tempo del cursore
            self._edit_on = True
            self.comp.changed()
        else:
            if lay is not None:
                self.comp.remove(EDIT_KEY)
            self._edit_on = False

    def _ui_tick(self):
        if self._hist_bg:
            self._hist_bg = False
            self._history_touch()
        self._update_edit_overlay()
        self._apply_view_kind()
        self._grid_tick()
        px = self._output_pixels()
        if px != self.comp.out_size:
            self.comp.out_size = px
            self.inspector._update_px_labels()
        self.clock.setText(time.strftime("%H:%M:%S"))
        self.meter.update()
        if self.ctrl.instances or self.ctrl.pending:
            self.model.refresh_state()
        self._update_title()
        self._update_engine_label()
        self.go_btn.setText("GO" if not self.ctrl.paused_all else tr("GO ❚❚"))
        self._update_duck_btn()
        self._event_tick()
        self.midi_fb.tick()
        if time.monotonic() - self._preload_at > 0.25:
            self._preload_at = time.monotonic()
            self._preload_videos()

    # =========================================================== trigger da eventi
    def fire_event(self, name):
        """Avvia le cue che hanno questo evento tra i trigger (scheda Trigger)."""
        hits = [c for c in self.show_data.all_cues() if name in (c.event_trig or [])]
        for c in hits:
            self.ctrl.trigger(c, cascade=True)
        if hits:
            from .model import EVENT_LABELS
            self.status(tr("Evento «{0}»: {1} cue avviate", EVENT_LABELS.get(name, name), len(hits)))
        return len(hits)

    def _event_tick(self):
        """Ducking sopra / sotto soglia: con cue che lo usano come trigger l'ingresso resta in ascolto."""
        now = time.monotonic()
        if now - getattr(self, "_ev_scan_at", 0.0) > 1.0:
            self._ev_scan_at = now
            want = any(k in (c.event_trig or []) for c in self.show_data.all_cues()
                       for k in ("duck_on", "duck_off"))
            if want != getattr(self, "_ev_duck", False):
                self.audio.duck.hook("__event_trig__", want)
            self._ev_duck = want
        if not getattr(self, "_ev_duck", False):
            self._ev_duck_state = None
            return
        d = self.audio.duck
        active = bool(d.listening and (d.gate or d.hold_left > 0))
        prev = getattr(self, "_ev_duck_state", None)
        self._ev_duck_state = active
        if prev is not None and active != prev:
            self.fire_event("duck_on" if active else "duck_off")

    def _toggle_video_preload(self):
        self.show_data.settings["video_preload"] = self.act_vpre.isChecked()
        self.show_data.dirty = True
        self._preload_videos()
        self.status(tr("Precaricamento dei video ") + ("attivo" if self.act_vpre.isChecked() else
                                                  tr("spento: i video si aprono quando partono")))

    def _preload_videos(self):
        """Sceglie i video da tenere pronti: vicini al playhead di ogni lista, poi la pagina del GRID, poi gli
        altri, solo per le cue con «Precarica» e fino al massimo di VideoPreloader."""
        from .video_deck import MAX_DECKS
        pre = self.ctrl.video_decks
        sh = self.show_data
        pre.enabled = bool(sh.settings.get("video_preload", True))
        busy = set(self.ctrl.instances) | {x[1].id for x in self.ctrl.pending}
        order, seen = [], set()

        def add(c):
            if len(order) >= MAX_DECKS or c.id in seen:
                return
            seen.add(c.id)
            if c.type == "video" and c.preload and c.file and c.id not in busy and os.path.exists(c.file):
                order.append((c.id, c.file, float(c.start or 0.0)))
        for lst in sh.lists:
            ph = self.ctrl.playhead_of(lst)
            if 0 <= ph < len(lst.cues):
                for c in lst.cues[ph:ph + 4]:
                    add(c)
        cur = sh.current
        if cur.is_grid:
            for c in cur.cues:
                if c.grid_pos and int(c.grid_pos[0]) == self.grid.page:
                    add(c)
        for c in sh.all_cues():
            if len(order) >= MAX_DECKS:
                break
            add(c)
        pre.update(order)

    def _choose_language(self, code):
        from . import i18n
        i18n.save_language(code)
        msg = "La nuova lingua sarà usata al prossimo avvio di Cuevivo."
        txt = tr("La nuova lingua sarà usata al prossimo avvio di Cuevivo.")
        other = i18n.load(code).get(msg, msg)
        if other != txt:
            txt += "\n\n" + other
        QMessageBox.information(self, APP_NAME, txt)

    # =========================================================== ducking
    def ducking_dialog(self):
        from .ui_ducking import DuckingDialog
        d = getattr(self, "_duck_dlg", None)
        if d is None:
            d = self._duck_dlg = DuckingDialog(self)
        d.load()
        d.show()
        d.raise_()
        d.activateWindow()

    def normalize_dialog(self):
        """Normalizza › analisi LUFS delle cue con audio e correzione del volume."""
        from .ui_loudness import NormalizeDialog
        d = getattr(self, "_norm_dlg", None)
        if d is None or d.mw is not self:
            d = self._norm_dlg = NormalizeDialog(self)
        else:
            d.reload()
        d.show()
        d.raise_()
        d.activateWindow()
        return d

    def loudness_meter(self):
        """Normalizza › misuratore LUFS in tempo reale (stile Youlean) della cue scelta."""
        from .ui_loudness import LoudnessMeterWindow
        d = getattr(self, "_lufs_win", None)
        if d is None or d.mw is not self:
            d = self._lufs_win = LoudnessMeterWindow(self)
        else:
            d.fill_cues()
            d.timer.start()
        d.show()
        d.raise_()
        d.activateWindow()
        return d

    def bus_dialog(self):
        """Finestra dei bus effetti (riverbero, delay…): rack, matrice d'uscita, volume e preset."""
        from .ui_fx import BusDialog
        d = getattr(self, "_bus_dlg", None)
        if d is None or d.mw is not self:
            d = self._bus_dlg = BusDialog(self)
        d.reload()
        d.show()
        d.raise_()
        d.activateWindow()
        return d

    def set_ducking(self, cfg):
        """Nuove impostazioni del ducking (dalla finestra o dal tasto Duck)."""
        from .ducking import duck_settings
        new = duck_settings({"ducking": cfg})
        if new != duck_settings(self.show_data.settings):
            self.show_data.settings["ducking"] = new
            self.show_data.dirty = True
        self.audio.duck.configure(self.show_data.settings["ducking"])
        self._update_duck_btn()

    def _duck_master_toggled(self, on):
        from .ducking import duck_settings
        cfg = duck_settings(self.show_data.settings)
        cfg["master_on"] = bool(on)
        self.set_ducking(cfg)
        d = self.audio.duck
        if on and cfg["master_db"] <= 0:
            self.status(tr("Duck acceso ma il Master ducking è a 0 dB: impostalo in Audio › Ducking…"))
        elif on and d.error:
            self.status(tr("Ducking: {0}", d.error))
        else:
            self.status(tr("Duck {0} (Master ducking −{1:.1f} dB)", tr('acceso') if on else tr('spento'), cfg['master_db']))

    def set_dim(self, on=None):
        """DIM acceso/spento (None = cambia): dal tasto, da MIDI o da OSC."""
        from .ducking import duck_settings
        cfg = duck_settings(self.show_data.settings)
        on = (not cfg["dim_on"]) if on is None else bool(on)
        cfg["dim_on"] = on
        self.set_ducking(cfg)
        if self.dim_btn.isChecked() != on:
            self.dim_btn.blockSignals(True)
            self.dim_btn.setChecked(on)
            self.dim_btn.blockSignals(False)
        if on and cfg["master_db"] <= 0:
            self.status(tr("DIM acceso ma la riduzione del master è 0 dB: impostala in Audio › Ducking…"))
        else:
            self.status(tr("DIM {0} (master −{1:.1f} dB)", tr('acceso') if on else tr('spento'), cfg['master_db']))

    def set_duck(self, on=None):
        """Duck (Master ducking) acceso/spento (None = cambia): da MIDI o da OSC."""
        on = (not self.duck_btn.isChecked()) if on is None else bool(on)
        self.duck_btn.setChecked(on)

    def _update_duck_btn(self):
        self._update_dim_btn()
        d = self.audio.duck
        on = bool(d.cfg.get("master_on"))
        look = ("red" if d.master_ducking else "green") if (on and d.master_active) else ("warn" if on else "off")
        if look == self._duck_look:
            return
        self._duck_look = look
        bg = {"red": "#c62828", "green": "#2e7d32", "warn": "#8a6d1a", "off": "#3a3c44"}[look]
        self.duck_btn.setStyleSheet(f"QPushButton{{background:{bg};color:white;font-weight:bold;"
                                    f"border-radius:6px;padding:0 10px;}}")
        db = float(d.cfg.get("master_db") or 0)
        why = {"red": tr("sta intervenendo"), "green": tr("acceso, in ascolto"),
               "warn": tr("acceso ma non attivo (riduzione a 0 dB o ingresso non disponibile)"), "off": "spento"}[look]
        self.duck_btn.setToolTip(tr("Master ducking: abbassa l'uscita master di {0:.1f} dB quando l'ingresso del ducking supera la soglia — {1}. Tasto destro: impostazioni del ducking.", db, why))

    def _update_dim_btn(self):
        d = self.audio.duck
        on = bool(d.cfg.get("dim_on"))
        look = ("on" if d.dim_active else "warn") if on else "off"
        if look == self._dim_look:
            return
        self._dim_look = look
        bg = {"on": "#d08000", "warn": "#8a6d1a", "off": "#3a3c44"}[look]
        self.dim_btn.setStyleSheet(f"QPushButton{{background:{bg};color:white;font-weight:bold;"
                                   f"border-radius:6px;padding:0 10px;}}")
        db = float(d.cfg.get("master_db") or 0)
        why = {"on": "acceso", "warn": tr("acceso ma la riduzione è 0 dB"), "off": "spento"}[look]
        self.dim_btn.setToolTip(tr("DIM: abbassa l'uscita master di {0:.1f} dB (la riduzione del Master ducking) — {1}. Anche da MIDI (Audio › Audio, OSC e MIDI › MIDI) e OSC (/dim). Tasto destro: impostazioni del ducking.", db, why))

    COMPACT_W = 1300

    def resizeEvent(self, e):
        """Schermi stretti (es. 1366×768): pulsanti di trasporto con il solo simbolo e orologio nascosto, così la
        barra in alto non obbliga la finestra a essere più larga dello schermo."""
        super().resizeEvent(e)
        self._update_compact()

    def showEvent(self, e):
        super().showEvent(e)
        self._update_compact()

    def _update_compact(self):
        scr = self.screen()
        narrow_screen = getattr(self, "force_compact", False) or (
            scr is not None and scr.availableGeometry().width() < 1500)
        compact = narrow_screen or self.width() < self.COMPACT_W
        if compact != getattr(self, "_compact", None):
            self._compact = compact
            for b, full, short in getattr(self, "_transport_btns", []):
                b.setText(short if compact else full)
            if getattr(self, "clock", None) is not None:
                self.clock.setVisible(not compact)
            lt = getattr(self, "list_tabs", None)
            if lt is not None:                   # schermo stretto: testo corto (quello intero nel suggerimento)
                lt.set_compact(compact)

    def closeEvent(self, e):
        if not self._confirm_discard():
            e.ignore()
            return
        self.qs.setValue("geometry", self.saveGeometry())
        self._remove_autosave()        # chiusura regolare: nessun recupero necessario
        aw = getattr(self, "active_window", None)
        if aw is not None:             # cue attive staccate: si chiudono con il programma (e restano staccate)
            self._closing_active = True
            self.qs.setValue("active_geometry", aw.saveGeometry())
            aw.close()
        if self.cluster.role == "slave":
            from .outputs import hold
            hold(False)
        self.ctrl.stop_all(0)
        self.ctrl.video_decks.clear()
        self.audio.stop()
        self.osc.stop()
        self.osc.stop_text()
        self.midi.close()
        self.projectors.shutdown()
        self.mixers.shutdown()
        self.switchers.shutdown()
        self.web.stop()
        if self.output is not None:
            self.output.close()
        e.accept()
