"""Ispettore: modifica delle proprietà della cue selezionata."""
import os

from .i18n import tr
from .appinfo import settings as _app_settings
from PySide6.QtCore import Qt, Signal, QTimer
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout, QFrame, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit, QPushButton,
    QScrollArea, QSpinBox,
    QTabWidget, QVBoxLayout, QWidget,
)

from .model import (
    TRIGGER_LABELS, TRIGGERS, TYPE_LABELS,
)


from .inspector.control import ControlTabsMixin
from .inspector.media import MediaTabsMixin
from .inspector.mixer import MixerTabMixin
from .inspector.switcher import SwitcherTabMixin
from .inspector.presets import PresetBar  # noqa: F401  (importata anche da qui)
from .inspector.projector import ProjectorTabMixin
from .inspector.text import TextTabMixin
from .inspector.clock import ClockTabMixin


class Inspector(MediaTabsMixin, TextTabMixin, ClockTabMixin, ControlTabsMixin, MixerTabMixin, SwitcherTabMixin, ProjectorTabMixin,
                QWidget):
    edited = Signal(bool)        # True se è cambiato il file (va ricaricato)
    testRequested = Signal(str)  # id cue da provare
    stopRequested = Signal(str)
    learnMidi = Signal(object)   # callback(spec)
    learnMidiControl = Signal(object)   # callback(spec) per un controllo continuo (fader)
    oscSend = Signal(str)

    def __init__(self, show_fn, ctrl, loader, parent=None):
        super().__init__(parent)
        self.show_fn = show_fn
        self.ctrl = ctrl
        self.loader = loader
        self.cue = None
        self.bound = []
        self.timeline = None
        self.info_label = None
        self.thumb_pie = None
        self.src_label = self.out_label = None
        self.crop_panel = None
        self.mask_panel = None
        self.file_edit = self.file_state = self.preset_bar = None
        self.size_fn = None       # cue -> (w, h) del sorgente
        self.out_size_fn = None   # -> (w, h) dell'uscita
        self.hotkey_fn = None     # cue -> «impara» la scorciatoia (finestra principale)
        self.set_hotkey_fn = None  # (cue, tasto) -> imposta/toglie la scorciatoia
        self.color_fn = None      # (cue, "#rrggbb" o "") -> colore della cue
        self.duck_dialog_fn = None  # apre Audio › Ducking
        self.normalize_fn = None    # cue -> apre Normalizza con la cue scelta
        self.marker_key_fn = None   # (cue, marker) -> «impara» la scorciatoia che fa play dal marker
        self.marker_key_set_fn = None   # (cue, marker, tasto) -> imposta/toglie quella scorciatoia
        self.bus_dialog_fn = None   # apre la finestra dei bus effetti
        self.live_dialog_fn = None  # apre Periferiche › Ingressi video…
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.header = QLabel(tr("Nessuna cue selezionata"))
        self.header.setStyleSheet("font-weight:bold; font-size:13px; padding:4px;")
        lay.addWidget(self.header)
        self.tabs = QTabWidget()
        # frecce di scorrimento sempre (alcuni stili, es. Windows, le tolgono e la barra delle schede impone la
        # larghezza di tutte le schede: su uno schermo 1366×768 la finestra usciva dallo schermo)
        self.tabs.setUsesScrollButtons(True)
        self.tabs.tabBar().setExpanding(False)
        lay.addWidget(self.tabs)
        self._tab_keys = []
        self._tab_restoring = False
        self._pref_tab = str(_app_settings().value("inspector_tab", "") or "")
        self.tabs.currentChanged.connect(self._tab_chosen)
        self.loader.peaksReady.connect(self._media_ready)
        self.loader.thumbsReady.connect(self._media_ready)
        self.loader.thumbsProgress.connect(self._thumb_progress)
        self.loader.infoReady.connect(self._media_ready)
        self.ph_timer = QTimer(self)
        self.ph_timer.timeout.connect(self._update_playhead)
        self.ph_timer.start(40)

    # ------------------------------------------------------------ binding
    def _emit(self, file_changed=False):
        self.show_fn().dirty = True
        self.edited.emit(file_changed)
        for f in list(getattr(self, "_video_sep_syncs", None) or []):   # video: valori collegati all'audio
            try:
                f()
            except RuntimeError:
                pass
        if self.crop_panel is not None:
            self.crop_panel.refresh()
        if getattr(self, "_text_redraw", None) is not None:
            try:
                self._text_redraw()
            except RuntimeError:          # widget già distrutti
                self._text_redraw = None

    def _dspin(self, attr, lo, hi, step=0.1, dec=2, suffix=" s", special=None):
        w = QDoubleSpinBox()
        w.setRange(lo, hi)
        w.setDecimals(dec)
        w.setSingleStep(step)
        w.setSuffix(suffix)
        w.setKeyboardTracking(False)
        if special:
            w.setSpecialValueText(special)
        w.setValue(float(getattr(self.cue, attr) or 0))
        cue = self.cue

        def changed(v):
            setattr(cue, attr, float(v))
            self._emit()
            if self.timeline:
                self.timeline.update()
        w.valueChanged.connect(changed)
        self.bound.append((w, lambda: w.setValue(float(getattr(cue, attr) or 0))))
        return w

    def _ispin(self, attr, lo, hi, special=None, suffix=""):
        w = QSpinBox()
        w.setRange(lo, hi)
        w.setSuffix(suffix)
        w.setKeyboardTracking(False)
        if special:
            w.setSpecialValueText(special)
        w.setValue(int(getattr(self.cue, attr) or 0))
        cue = self.cue
        w.valueChanged.connect(lambda v: (setattr(cue, attr, int(v)), self._emit()))
        self.bound.append((w, lambda: w.setValue(int(getattr(cue, attr) or 0))))
        return w

    def _line(self, attr, placeholder=""):
        w = QLineEdit(str(getattr(self.cue, attr) or ""))
        w.setPlaceholderText(placeholder)
        cue = self.cue
        w.editingFinished.connect(lambda: (setattr(cue, attr, w.text()), self._emit()))
        self.bound.append((w, lambda: w.setText(str(getattr(cue, attr) or ""))))
        return w

    def _check(self, attr, text):
        w = QCheckBox(text)
        w.setChecked(bool(getattr(self.cue, attr)))
        cue = self.cue

        def changed(v):
            setattr(cue, attr, bool(v))
            self._emit()
            if self.timeline:
                self.timeline.update()
        w.toggled.connect(changed)
        self.bound.append((w, lambda: w.setChecked(bool(getattr(cue, attr)))))
        return w

    def _combo(self, attr, keys, labels):
        w = QComboBox()
        for k in keys:
            w.addItem(labels.get(k, k), k)
        cue = self.cue
        cur = getattr(cue, attr)
        if cur in keys:
            w.setCurrentIndex(keys.index(cur))
        w.currentIndexChanged.connect(lambda i: (setattr(cue, attr, w.itemData(i)), self._emit()))
        return w

    def _target_combo(self, on_change=None, attr="target"):
        w = QComboBox()
        w.setEditable(True)
        w.addItem("", "")
        cue = self.cue
        show = self.show_fn()
        nums = {}
        for c in show.all_cues():
            nums[str(c.number).strip()] = nums.get(str(c.number).strip(), 0) + 1
        for lst in show.lists:                       # cue di tutte le liste: MAIN e PANEL
            for c in lst.cues:
                if c is cue:
                    continue
                num = str(c.number).strip()
                ref = num if num and nums.get(num) == 1 else c.id     # numero ambiguo: si usa l'id
                where = "" if lst.is_main else f"[{lst.name}] "
                w.addItem(f"{where}{c.number or '·'} – {c.name or TYPE_LABELS[c.type]}", ref)
        cur = getattr(cue, attr, "") or ""
        tg = self.show_fn().resolve_target(cur) if cur else None
        if tg is not None:
            i = w.findData(tg.number or tg.id)
            if i < 0:
                i = w.findData(tg.id)
            w.setCurrentIndex(max(0, i))
        else:
            w.setEditText(cur)

        def changed(i):
            d = w.itemData(i)
            setattr(cue, attr, d if d is not None else w.currentText())
            self._emit()
            if on_change:
                on_change()

        def typed():
            txt = w.currentText().strip()
            i = w.findText(txt)
            new = w.itemData(i) if i >= 0 else txt.split(" – ")[0]
            if new == getattr(cue, attr, ""):
                return
            setattr(cue, attr, new)
            self._emit()
            if on_change:
                on_change()
        w.activated.connect(changed)
        w.lineEdit().editingFinished.connect(typed)
        return w

    def cursor_preview(self):
        """Scheda «Tempi e loop» di una cue video aperta e cursore spostato: l'uscita (e la sua anteprima)
        mostrano il fotogramma al cursore, come con la scheda Video / Immagine."""
        tl = self.timeline
        try:
            return (tl is not None and self.cue is not None and self.cue.type == "video" and tl.isVisible()
                    and getattr(tl, "cursor_used", False))
        except RuntimeError:
            return False

    def refresh_fields(self, skip=None):
        """Rilegge i valori della cue nei campi. skip: widget (con il cursore) da non toccare."""
        bars = list(self.findChildren(PresetBar))   # anche quella accanto ai tab
        if self.preset_bar is not None and self.preset_bar not in bars:
            bars.append(self.preset_bar)
        for bar in bars:
            try:
                bar.reload()
            except RuntimeError:
                pass
        kb = getattr(self, "audio_kbar", None)
        if kb is not None:
            try:
                kb.reload()
            except RuntimeError:
                self.audio_kbar = None
        for w, fn in self.bound:
            if skip is not None and (w is skip or w.isAncestorOf(skip)):
                continue
            w.blockSignals(True)
            try:
                fn()
            finally:
                w.blockSignals(False)
        from .ui_fx import RackEditor, SendsEditor
        for ed in self.findChildren(RackEditor) + self.findChildren(SendsEditor):   # rack e mandate (preset)
            try:
                ed.reload()
            except RuntimeError:
                pass
        if self.crop_panel is not None:
            self.crop_panel.refresh()
        if getattr(self, "mask_panel", None) is not None:
            try:
                self.mask_panel.reload()
            except RuntimeError:
                pass
        mp = getattr(self, "markers_panel", None)
        if mp is not None:
            try:
                mp.reload()
            except RuntimeError:
                self.markers_panel = None

    # ------------------------------------------------------------ costruzione
    def set_cue(self, cue):
        if cue is self.cue:
            return
        if cue is None and self.cue is not None:
            self._note_cleared()
        self.cue = cue
        self.rebuild()

    def _note_cleared(self):
        """Traccia nel registro della Diagnostica (solo testo, nessun avviso) chi svuota l'ispettore: serve a
        trovare i casi in cui si svuota con una cue ancora selezionata."""
        try:
            import time
            import traceback
            here = [f"{os.path.basename(f.filename)}:{f.lineno} {f.name}"
                    for f in traceback.extract_stack(limit=9)[:-2]]
            self.ctrl.log.append((time.time(), "[ispettore] svuotato da: " + " ← ".join(reversed(here))))
        except Exception:  # noqa: BLE001 - solo una traccia
            pass

    def _compact_preset_bar(self):
        """Barra dei preset accanto alle schede in versione stretta sugli schermi piccoli (meno di 1500 pixel) o se
        l'ispettore è stretto: con tutti i pulsanti imponeva all'ispettore una larghezza minima di 450–700 pixel."""
        bar = getattr(self, "preset_bar", None)
        if bar is None or not hasattr(bar, "set_compact"):
            return
        try:
            scr = self.screen()
            narrow = getattr(self, "force_compact", False) or (
                scr is not None and scr.availableGeometry().width() < 1500)
            bar.set_compact(narrow or (self.width() > 0 and self.width() < 760))
        except RuntimeError:
            pass

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._compact_preset_bar()

    def rebuild(self):
        keys = getattr(self, "_tab_keys", [])
        cur_key = keys[self.tabs.currentIndex()] if 0 <= self.tabs.currentIndex() < len(keys) else ""
        self._tab_restoring = True        # clear() e addTab() cambiano la scheda: non è una scelta dell'utente
        old_pages = [self.tabs.widget(i) for i in range(self.tabs.count())]
        self._text_redraw = None
        if getattr(self, "crop_panel", None) is not None:
            try:
                self.crop_panel.release_live()        # ingresso dal vivo: la scheda si può chiudere
            except RuntimeError:
                pass
        self.tabs.clear()
        for pg in old_pages:   # clear() non le distrugge: evita editor orfani ancora collegati
            pg.deleteLater()
        old_corner = self.tabs.cornerWidget(Qt.TopRightCorner)
        if old_corner is not None:
            self.tabs.setCornerWidget(None, Qt.TopRightCorner)
            old_corner.deleteLater()
        self.bound = []
        self.timeline = None
        self.info_label = None
        self.thumb_pie = None
        self.file_edit = None
        self.file_state = None
        self.src_label = self.out_label = None
        self.crop_panel = None
        self.mask_panel = None
        self.audio_kbar = None
        self.preset_bar = None
        self.markers_panel = None
        cue = self.cue
        if cue is None:
            self.header.setText(tr("Nessuna cue selezionata"))
            self._tab_restoring = False
            return
        self._tab_keys = []
        if getattr(cue, "is_link", False):       # collegamento: solo la scelta della cue originale
            self.header.setText(tr("Cue {0} — {1}", cue.number or '·', TYPE_LABELS["link"]))
            self.tabs.addTab(self._scrolled(self._tab_link()), tr("Collegamento"))
            self._tab_keys.append("Collegamento")
            self._tab_restoring = False
            return
        self.header.setText(tr("Cue {0} — {1}", cue.number or '·', TYPE_LABELS[cue.type]))

        def add(widget, title, scroll=True, key=None):
            # ogni scheda scorre se il pannello è basso: nessun campo resta nascosto
            if scroll:
                widget = self._scrolled(widget)
            self.tabs.addTab(widget, title)
            self._tab_keys.append(key or title)

        add(self._tab_base(), tr("Base"), key="Base")
        add(self._tab_trigger(), tr("Trigger"), key="Trigger")
        t = cue.type
        # video: la scheda Video / Immagine si costruisce prima, perché la sua timeline dei keyframe serve
        # anche alle schede Tempi e loop (cursore sulle miniature) e Audio (matrice al tempo del cursore)
        visual = self._tab_visual() if t in ("video", "image", "pdf", "live") else None
        if t == "live":
            add(self._tab_live(), tr("Ingresso"), key="Ingresso")
            add(self._tab_audio(), tr("Audio"), key="Audio")
            add(self._tab_effects(), tr("Effetti"), key="Effetti")
        if t in ("audio", "video"):
            add(self._tab_media_time(), tr("Tempi e loop"), key="Tempi e loop")
            add(self._tab_audio(), tr("Audio"), key="Audio")
            add(self._tab_effects(), tr("Effetti"), key="Effetti")
        if t == "pdf":
            add(self._tab_pdf(), tr("Pagine"), key="Pagine")
        if t in ("image", "pdf"):
            add(self._tab_image_time(), tr("Tempi"), key="Tempi e loop")
        if visual is not None:
            add(visual, tr("Video / Immagine"), scroll=False, key="Video / Immagine")
            add(self._tab_mask(), tr("Maschera"), scroll=False, key="Maschera")
        if t in ("audio", "video", "image", "pdf", "live"):
            # preset della cue (audio e video insieme), sulla riga dei tab
            self.preset_bar = self._preset_bar()
            self._compact_preset_bar()
            self.tabs.setCornerWidget(self.preset_bar, Qt.TopRightCorner)
            self.preset_bar.show()
        if t == "fade":
            add(self._tab_fade(), tr("Fade"), key="Fade")
        if t == "preset":
            add(self._tab_preset(), tr("Cambia preset"), key="Cambia preset")
        if t == "control":
            add(self._tab_control(), tr("Comando"), key="Comando")
        if t == "osc":
            add(self._tab_osc(), "OSC", key="OSC")
        if t == "projector":
            add(self._tab_projector(), tr("Proiettore"), key="Proiettore")
        if t == "mixer":
            add(self._tab_mixer(), tr("Mixer"), key="Mixer")
        if t == "switcher":
            add(self._tab_switcher(), tr("Regia video"), key="Regia video")
        if t == "text":
            add(self._tab_text(), tr("Testo"), key="Testo")
        if t == "clock":
            add(self._tab_clock(), tr("Orologio"), key="Orologio")
            self.preset_bar = self._preset_bar()          # preset dell'orologio: tutti i suoi parametri
            self._compact_preset_bar()
            self.tabs.setCornerWidget(self.preset_bar, Qt.TopRightCorner)
            self.preset_bar.show()
        if t == "midiout":
            add(self._tab_midiout(), tr("MIDI out"), key="MIDI out")
        if t == "group":
            add(self._tab_group(), tr("Gruppo"), key="Gruppo")
            # correzione dell'immagine del gruppo (dopo quella di ciascuna cue), con i suoi preset
            add(self._tab_group_visual(), tr("Video / Immagine"), scroll=False, key="Video / Immagine")
            add(self._tab_group_mask(), tr("Maschera"), scroll=False, key="Maschera")
            self.preset_bar = self._preset_bar("visual")
            self._compact_preset_bar()
            self.tabs.setCornerWidget(self.preset_bar, Qt.TopRightCorner)
            self.preset_bar.show()
        if t == "groupexit":
            add(self._tab_groupexit(), tr("Esci dal gruppo"), key="Esci dal gruppo")
        if t == "stoppanel":
            add(self._tab_stoppanel(), tr("Stop panel"), key="Stop panel")
        if t == "wait":
            add(self._tab_wait(), tr("Attesa"), key="Attesa")
        if t == "fullscreen":
            add(self._tab_fullscreen(), tr("Schermo intero"), key="Schermo intero")
        if t == "buscontrol":
            add(self._tab_buscontrol(), tr("Controllo bus"), key="Controllo bus")
        # resta sulla stessa scheda (per nome) passando da una cue all'altra; altrimenti la prima propria del tipo
        # l'ultima scheda scelta (anche dopo il riavvio); se questa cue non ce l'ha, la prima del suo tipo
        try:
            pref = self._pref_tab or cur_key
            if pref in self._tab_keys:
                self.tabs.setCurrentIndex(self._tab_keys.index(pref))
            elif self.tabs.count() > 2:
                self.tabs.setCurrentIndex(2)
            else:
                self.tabs.setCurrentIndex(0)
        finally:
            self._tab_restoring = False
        from .ui_elide import tame_combos
        tame_combos(self.tabs)          # menu con nomi di cue/file lunghi: non allargano l'ispettore

    def _tab_mask(self):
        """Maschera vettoriale della cue (forme in scala di grigi, con anteprima dal vivo)."""
        from .ui_mask import MaskPanel
        cp = self.crop_panel
        self.mask_panel = MaskPanel(self.cue, self.ctrl.comp, cp.still, cp.state, cp.locked)

        def edited():
            self.show_fn().dirty = True
            self.ctrl.comp.changed()
            self.edited.emit(False)
            if self.crop_panel is not None:
                self.crop_panel.out_view.update()
        self.mask_panel.changed.connect(edited)
        from PySide6.QtWidgets import QVBoxLayout, QWidget
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 0, 0, 0)
        v.addWidget(self._copy_from_row("mask"))
        v.addWidget(self.mask_panel, 1)
        return w

    def _tab_group_mask(self):
        """Maschera del gruppo: stessa interfaccia di quella delle cue, vale per tutte le cue del gruppo."""
        from .ui_mask import MaskPanel
        cue = self.cue

        def state():
            inst = self.ctrl.instances.get(cue.id)
            return getattr(inst, "view", None) or cue
        self.mask_panel = MaskPanel(cue, self.ctrl.comp, lambda: None, state,
                                    lambda: tr("È richiamato un preset con un'altra maschera: si modifica a gruppo "
                                               "fermo."), group=True)

        def edited():
            self.show_fn().dirty = True
            self.ctrl.comp.changed()
            self.edited.emit(False)
            gf = getattr(self, "group_frame", None)
            if gf is not None:
                try:
                    gf.update()
                except RuntimeError:
                    pass
        self.mask_panel.changed.connect(edited)
        return self.mask_panel

    def _tab_chosen(self, i):
        """Scheda scelta dall'utente: si ricorda (anche al prossimo avvio)."""
        if self._tab_restoring or not (0 <= i < len(self._tab_keys)):
            return
        self._pref_tab = self._tab_keys[i]
        _app_settings().setValue("inspector_tab", self._pref_tab)

    def _hotkey_row(self, cue):
        from PySide6.QtGui import QKeySequence
        w = QWidget()
        h = QHBoxLayout(w)
        h.setContentsMargins(0, 0, 0, 0)
        txt = QKeySequence.fromString(cue.hotkey, QKeySequence.PortableText).toString(QKeySequence.NativeText) \
            if cue.hotkey else tr("— nessuna —")
        lab = QLabel(txt)
        lab.setMinimumWidth(90)
        h.addWidget(lab)
        b = QPushButton(tr("Impara…"))
        b.setToolTip(tr("Premi un tasto (o una combinazione) che avvierà questa cue"))
        b.clicked.connect(lambda: self.hotkey_fn and self.hotkey_fn(cue))
        h.addWidget(b)
        x = QPushButton("✕")
        x.setFixedWidth(28)
        x.setToolTip(tr("Togli la scorciatoia"))
        x.setEnabled(bool(cue.hotkey))
        x.clicked.connect(lambda: self.set_hotkey_fn and self.set_hotkey_fn(cue, ""))
        h.addWidget(x)
        h.addStretch(1)
        return w

    def _color_button(self, cue):
        """Pulsante col colore della cue: il menu ha i 12 colori, «Altro…» e «Nessun colore»."""
        from PySide6.QtGui import QColor
        from PySide6.QtWidgets import QColorDialog, QGridLayout, QMenu, QToolButton, QWidgetAction
        from .grid import PALETTE
        b = QToolButton()
        b.setPopupMode(QToolButton.InstantPopup)
        b.setToolTip(tr("Colore della cue (casella del GRID e riga della lista)"))
        b.setText("    " if cue.color else tr("nessuno"))
        if cue.color:
            b.setStyleSheet(f"QToolButton{{background:{cue.color};border:1px solid #777;border-radius:3px;"
                            f"min-width:44px;}}")
        menu = QMenu(b)
        grid_w = QWidget()
        g = QGridLayout(grid_w)
        g.setContentsMargins(6, 6, 6, 6)
        g.setSpacing(3)

        def pick(col):
            menu.close()
            if self.color_fn:
                self.color_fn(cue, col)
        for i, col in enumerate(PALETTE):
            sw = QPushButton()
            sw.setFixedSize(22, 22)
            sw.setToolTip(col)
            border = "2px solid white" if cue.color == col else "1px solid #555"
            sw.setStyleSheet(f"background:{col};border:{border};border-radius:3px;")
            sw.clicked.connect(lambda _=False, col=col: pick(col))
            g.addWidget(sw, i // 6, i % 6)
        wa = QWidgetAction(menu)
        wa.setDefaultWidget(grid_w)
        menu.addAction(wa)
        menu.addSeparator()

        def other():
            c = QColorDialog.getColor(QColor(cue.color or "#2f3440"), self, tr("Colore della cue"))
            if c.isValid() and self.color_fn:
                self.color_fn(cue, c.name())
        menu.addAction(tr("Altro…"), other)
        menu.addAction(tr("Nessun colore"), lambda: self.color_fn and self.color_fn(cue, ""))
        b.setMenu(menu)
        return b

    @staticmethod
    def _scrolled(widget):
        sa = QScrollArea()
        sa.setWidget(widget)
        sa.setWidgetResizable(True)
        sa.setFrameShape(QFrame.NoFrame)
        return sa

    def _test_buttons(self):
        row = QHBoxLayout()
        row.setSpacing(4)
        b1 = QPushButton(tr("▶ Prova questa cue"))
        b1.setToolTip(tr("Avvia solo questa cue (senza catena e senza spostare il playhead)"))
        b1.clicked.connect(lambda: self.testRequested.emit(self.cue.id))
        b2 = QPushButton(tr("■ Stop"))
        b2.clicked.connect(lambda: self.stopRequested.emit(self.cue.id))
        row.addWidget(b1)
        row.addWidget(b2)
        return row

    def _disabled_check(self):
        """Disabilitata: la cue (o tutto il gruppo) non parte; il GO la salta."""
        cue = self.cue
        text = tr("Gruppo disabilitato (nessuna sua cue parte)") if cue.type == "group" and not cue.is_link \
            else tr("Disabilitata (non parte; il GO la salta)")
        cb = self._check("disabled", text)
        sh = self.show_fn()
        lst, _i = sh.list_of(cue.id)
        why = []
        if lst is not None and lst is not sh.main and lst.disabled:
            why.append(tr("il PANEL «{0}» è disabilitato", lst.name))
        hdr = sh.by_id(cue.group) if cue.group else None
        if hdr is not None and hdr.disabled:
            why.append(tr("il gruppo «{0}» è disabilitato", hdr.label()))
        if why:
            cb.setToolTip(tr("Non parte comunque: {0}", ", ".join(why)))
        return cb

    def _tab_link(self):
        """Collegamento: si sceglie solo la cue originale; tutto il resto è quello dell'originale."""
        from .model import link_target_ok
        cue = self.cue
        sh = self.show_fn()
        w = QWidget()
        v = QVBoxLayout(w)
        row = QHBoxLayout()
        row.addWidget(QLabel(tr("Cue originale")))
        cb = QComboBox()
        cb.addItem(tr("— scegli —"), "")
        for lst in sh.lists:
            for c in lst.cues:
                if link_target_ok(c):
                    cb.addItem(f"{lst.name} · {c.number or '·'} – {c.name or TYPE_LABELS.get(c.type, c.type)}", c.id)
        i = cb.findData(cue.link_target)
        if i < 0 and cue.link_target:
            cb.addItem("⚠ " + tr("collegamento rotto"), cue.link_target)
            i = cb.count() - 1
        cb.setCurrentIndex(max(0, i))

        def changed(j):
            tid = cb.itemData(j) or ""
            cue.set_target(sh.by_id(tid) if tid else None)
            self._emit()
            QTimer.singleShot(0, self.rebuild)
        cb.currentIndexChanged.connect(changed)
        row.addWidget(cb, 1)
        go = QPushButton(tr("Vai all'originale"))
        go.setEnabled(cue.original() is not None)
        go.clicked.connect(lambda: self.reveal_fn(cue.link_target) if getattr(self, "reveal_fn", None) else None)
        row.addWidget(go)
        v.addLayout(row)
        v.addWidget(self._disabled_check())
        orig = cue.original()
        if orig is None:
            msg = QLabel(tr("⚠ La cue originale non c'è più (o non è valida): il collegamento non parte. "
                            "Scegline un'altra."))
            msg.setStyleSheet("color:#e05050;")
        else:
            others = len(sh.links_to([orig.id]))
            msg = QLabel(tr("Esegue «{0}» ({1}) esattamente com'è: file, tempi, trigger, pre-wait, volumi, preset, "
                            "effetti. Per cambiarli modifica l'originale: vale per tutti i suoi collegamenti "
                            "({2} in tutto). Il collegamento ha una sua esecuzione: può suonare anche insieme "
                            "all'originale. MIDI, OSC, tasto ed eventi che avviano l'originale restano solo "
                            "all'originale.", orig.label(), TYPE_LABELS.get(orig.type, orig.type), others))
            msg.setStyleSheet("color:#999;")
        msg.setWordWrap(True)
        v.addWidget(msg)
        v.addStretch(1)
        self.link_combo = cb
        return w

    def _tab_base(self):
        """Numero, nome, prova/stop · file (cue con file) · avvio, ritardo, colore · note."""
        cue = self.cue
        w = QWidget()
        v = QVBoxLayout(w)
        v.addWidget(self._disabled_check())
        nl = len(self.show_fn().links_to([cue.id]))
        if nl:                                  # originale di collegamenti: le modifiche valgono anche per loro
            ll = QLabel(tr("↪ Questa cue ha {0} collegamenti nella scaletta: le modifiche valgono anche per loro.", nl))
            ll.setStyleSheet("color:#50c8ff;")
            ll.setWordWrap(True)
            v.addWidget(ll)
        row = QHBoxLayout()
        row.addWidget(QLabel(tr("Numero")))
        num = self._line("number")
        num.setMaximumWidth(64)
        num.setToolTip(tr("Numero della cue (unico nello show)"))
        row.addWidget(num)
        row.addSpacing(8)
        row.addWidget(QLabel(tr("Nome")))
        row.addWidget(self._line("name"), 1)
        row.addSpacing(8)
        row.addLayout(self._test_buttons())
        v.addLayout(row)
        if cue.is_media():
            v.addLayout(self._file_row([cue.type]))
            self.file_state = QLabel()
            self.file_state.setStyleSheet("color:#e66;")
            self.file_state.setVisible(False)
            v.addWidget(self.file_state)
            self._update_file_state()
        row = QHBoxLayout()
        row.addWidget(QLabel(tr("Avvio")))
        trig = self._combo("trigger", TRIGGERS, TRIGGER_LABELS)
        hdr = self.show_fn().by_id(cue.group) if cue.group else None
        st_note = ""
        if hdr is not None and hdr.type == "group" and hdr.group_mode == "stinger":
            trig.setEnabled(False)                 # nello Stinger la partenza la decide il gruppo
            st_note = tr("In un gruppo Stinger la partenza la decide il gruppo (scheda Gruppo).") + "\n"
        trig.setToolTip(st_note + tr("Manuale: parte con GO.\nInsieme alla precedente: parte quando parte la cue "
                           "sopra, dopo il ritardo.\nAlla fine della precedente: parte quando la cue sopra "
                           "termina, dopo il ritardo.\nSolo trigger: il GO non la avvia (la salta); parte "
                           "con il suo trigger MIDI/OSC, la scorciatoia, una cue Comando o un clic nel GRID. "
                           "Nella lista è segnata con «T»."))
        row.addWidget(trig, 1)
        row.addSpacing(8)
        row.addWidget(QLabel(tr("Ritardo")))
        dl = self._dspin("delay", 0, 36000, 0.1, 2)
        dl.setToolTip(tr("Ritardo (pre-wait): attesa tra il comando e la partenza della cue"))
        row.addWidget(dl)
        row.addSpacing(8)
        row.addWidget(QLabel(tr("Colore")))
        row.addWidget(self._color_button(cue))
        v.addLayout(row)
        v.addWidget(QLabel(tr("Note")))
        notes = QPlainTextEdit(cue.notes)
        notes.setMaximumHeight(90)
        notes.textChanged.connect(lambda: (setattr(cue, "notes", notes.toPlainText()), self._emit()))
        v.addWidget(notes)
        v.addStretch(1)
        return w

    def _tab_trigger(self):
        """Comandi che avviano o regolano la cue: MIDI, fader MIDI, OSC, tastiera."""
        cue = self.cue
        w = QWidget()
        f = QFormLayout(w)
        midi_row = QHBoxLayout()
        ml = self._line("midi", tr("es. note 1 60  /  cc 1 20  /  pc 1 5  (canale 0 = tutti)"))
        midi_row.addWidget(ml)
        lb = QPushButton(tr("Impara"))

        def learned(spec):
            cue.midi = spec
            ml.setText(spec)
            self._emit()
        lb.clicked.connect(lambda: self.learnMidi.emit(learned))
        midi_row.addWidget(lb)
        f.addRow(tr("Trigger MIDI"), midi_row)
        for field, label, types in (("midi_vol", tr("Fader MIDI volume"), ("audio", "video", "live")),
                                    ("midi_op", tr("Fader MIDI trasparenza"), ("video", "image", "pdf", "live"))):
            if cue.type not in types:
                continue
            row = QHBoxLayout()
            le = QLineEdit(getattr(cue, field, ""))
            le.setPlaceholderText(tr("es. cc 1 7  /  pb 1  /  pc 1 *  (canale 0 = tutti)"))
            le.setToolTip(tr("Controllo continuo (fader/potenziometro) per questa cue: dal vivo se è in "
                             "riproduzione, altrimenti modifica il valore programmato"))

            def typed(le=le, field=field):
                from .remote import normalize_control
                val = normalize_control(le.text())
                setattr(cue, field, val)
                if le.text().strip() and not val:
                    le.setStyleSheet("color:#e66;")
                else:
                    le.setStyleSheet("")
                self._emit()
            le.editingFinished.connect(typed)
            row.addWidget(le)
            b = QPushButton(tr("Impara"))

            def learned_ctl(spec, le=le, field=field):
                setattr(cue, field, spec)
                le.setText(spec)
                le.setStyleSheet("")
                self._emit()
            b.clicked.connect(lambda _=False, cb=learned_ctl: self.learnMidiControl.emit(cb))
            row.addWidget(b)
            clr = QPushButton("✕")
            clr.setFixedWidth(28)
            clr.setToolTip(tr("Togli il controllo"))
            clr.clicked.connect(lambda _=False, le=le, field=field: (le.clear(), setattr(cue, field, ""), self._emit()))
            row.addWidget(clr)
            f.addRow(label, row)
        f.addRow(tr("Trigger OSC"), self._line("osc_trigger", tr("es. /scena/1  (oltre a /cue/<numero>/start)")))
        f.addRow(tr("Scorciatoia"), self._hotkey_row(cue))
        # pulsante del GRID (e della scorciatoia): toggle o pushbutton, con la cue da avviare al rilascio
        bm = QComboBox()
        for val, lab in (("", tr("come il PANEL (Opzioni del GRID)")), ("toggle", tr("Toggle: premi = avvia, premi di nuovo = ferma")),
                         ("push", tr("Pushbutton: attiva finché è premuto, al rilascio si ferma (fade out)"))):
            bm.addItem(lab, val)
        bm.setCurrentIndex(max(0, bm.findData(getattr(cue, "grid_button", "") or "")))
        bm.setToolTip(tr("Pushbutton con trigger MIDI: il Note On avvia la cue e il Note Off della stessa nota "
                         "la ferma (con un CC: valore 0 = rilascio)"))
        rel_row = QWidget()
        rh = QHBoxLayout(rel_row)
        rh.setContentsMargins(0, 0, 0, 0)
        rh.addWidget(self._target_combo(attr="grid_release"), 1)
        rel_row.setToolTip(tr("Pushbutton: al rilascio del tasto parte anche questa cue (vuoto = nessuna)"))
        rel_wait = self._check("grid_release_wait", tr("Attendi la fine delle cue attive (anche del gruppo, dopo il fade out)"))
        rel_wait.setToolTip(tr("La cue «al rilascio» parte solo quando la cue rilasciata (o tutte le cue attive del "
                               "gruppo) ha finito il suo fade out; ripremendo il pulsante prima, non parte"))

        def bm_changed(i):
            cue.grid_button = bm.itemData(i) or ""
            rel_row.setEnabled(cue.grid_button == "push")
            rel_wait.setEnabled(cue.grid_button == "push")
            self._emit()
        bm.currentIndexChanged.connect(bm_changed)
        rel_row.setEnabled((getattr(cue, "grid_button", "") or "") == "push")
        rel_wait.setEnabled((getattr(cue, "grid_button", "") or "") == "push")
        f.addRow(tr("Pulsante"), bm)
        f.addRow(tr("Al rilascio avvia"), rel_row)
        f.addRow("", rel_wait)
        from .model import EVENT_LABELS
        from PySide6.QtWidgets import QCheckBox
        for label, keys in ((tr("Ducking"), ("duck_on", "duck_off")),
                            (tr("Comportamento slave"), ("master_lost", "promoted"))):
            row = QHBoxLayout()
            for key in keys:
                cb = QCheckBox(EVENT_LABELS[key])
                cb.setChecked(key in (cue.event_trig or []))

                def toggled(on, key=key):
                    ev = [k for k in (cue.event_trig or []) if k != key]
                    if on:
                        ev.append(key)
                    cue.event_trig = ev
                    self._emit()
                cb.toggled.connect(toggled)
                row.addWidget(cb)
            row.addStretch(1)
            f.addRow(label, row)
        ev_note = QLabel(tr("Ducking: la cue parte quando l'ingresso del ducking (Audio › Ducking) supera la "
                            "soglia o torna sotto (dopo l'hold). Slave: parte su questa istanza secondaria quando "
                            "il master non risponde più o quando diventa indipendente."))
        ev_note.setWordWrap(True)
        ev_note.setStyleSheet("color:#888; font-size:10px;")
        f.addRow(ev_note)
        if cue.trigger == "trigger":
            note = QLabel(tr("Questa cue è «Solo trigger»: il GO non la avvia, parte solo con i comandi di questa scheda, "
                             "una cue Comando o un clic nel GRID."))
        else:
            note = QLabel(tr("Questi comandi avviano la cue in qualsiasi momento, oltre al GO. Con «Avvio: Solo trigger» "
                             "(scheda Base) il GO la salta."))
        note.setWordWrap(True)
        note.setStyleSheet("color:#888; font-size:10px;")
        f.addRow(note)
        return w
