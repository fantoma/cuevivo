"""Scheda dell'ispettore per le cue Orologio (digitale, analogico, conto alla rovescia, cronometro)."""
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QFont, QPainter, QPixmap
from PySide6.QtWidgets import (
    QCheckBox, QColorDialog, QComboBox, QDoubleSpinBox, QFontComboBox, QFormLayout, QGridLayout, QGroupBox,
    QHBoxLayout, QLabel, QPushButton, QSpinBox, QVBoxLayout, QWidget,
)

from ..i18n import tr


class HmsEdit(QWidget):
    """Tempo in ore, minuti e secondi (valore in secondi)."""

    def __init__(self, seconds, on_change, zero_text="", parent=None):
        super().__init__(parent)
        h = QHBoxLayout(self)
        h.setContentsMargins(0, 0, 0, 0)
        self.sp = []
        for hi, suf in ((99, " h"), (59, " min"), (59, " s")):
            sp = QSpinBox()
            sp.setRange(0, hi)
            sp.setSuffix(suf)
            sp.setKeyboardTracking(False)
            sp.setWrapping(hi == 59)
            self.sp.append(sp)
            h.addWidget(sp)
        self.zero = QLabel(zero_text)
        self.zero.setStyleSheet("color:#999;")
        h.addWidget(self.zero)
        h.addStretch(1)
        self.set(seconds)
        for sp in self.sp:
            sp.valueChanged.connect(lambda _v: (self._zero(), on_change(self.value())))

    def set(self, seconds):
        s = max(0, int(round(float(seconds or 0))))
        for sp, v in zip(self.sp, (s // 3600, s % 3600 // 60, s % 60)):
            sp.blockSignals(True)
            sp.setValue(v)
            sp.blockSignals(False)
        self._zero()

    def value(self):
        return float(self.sp[0].value() * 3600 + self.sp[1].value() * 60 + self.sp[2].value())

    def _zero(self):
        self.zero.setVisible(bool(self.zero.text()) and self.value() <= 0)


class ClockTabMixin:
    def _tab_clock(self):
        from ..audio_engine import device_label, list_devices
        from ..clock_render import CLOCK_END_LABELS, CLOCK_MODE_LABELS, CLOCK_MODES, render_clock
        cue = self.cue
        mode = cue.clock_mode
        counter = mode in ("countdown", "timer")
        w = QWidget()
        outer = QHBoxLayout(w)
        left = QVBoxLayout()
        f = QFormLayout()
        mc = QComboBox()
        for k in CLOCK_MODES:
            mc.addItem(CLOCK_MODE_LABELS[k], k)
        mc.setCurrentIndex(max(0, mc.findData(mode)))
        mc.currentIndexChanged.connect(lambda j: (setattr(cue, "clock_mode", mc.itemData(j)), self._emit(),
                                                  QTimer.singleShot(0, self.rebuild)))
        f.addRow(tr("Tipo"), mc)
        if not counter:
            note = QLabel(tr("Mostra l'ora del computer: la pausa non lo ferma."))
            note.setStyleSheet("color:#999;")
            f.addRow("", note)

        # --- posizione e grandezza
        pre = QComboBox()
        places = {"center": ([35, 40, 30, 20], tr("Al centro")),
                  "big": ([10, 25, 80, 50], tr("Grande al centro")),
                  "tr": ([72, 3, 25, 12], tr("In alto a destra")),
                  "tl": ([3, 3, 25, 12], tr("In alto a sinistra")),
                  "br": ([72, 85, 25, 12], tr("In basso a destra")),
                  "bl": ([3, 85, 25, 12], tr("In basso a sinistra")),
                  "full": ([0, 0, 100, 100], tr("Schermo intero"))}
        pre.addItem(tr("— posizione rapida —"))
        for k, (_a, lab) in places.items():
            pre.addItem(lab, k)
        f.addRow(tr("Posizione"), pre)
        arow = QHBoxLayout()
        spins = []
        for j, lab in enumerate(("x", "y", tr("larg."), tr("alt."))):
            sp = QDoubleSpinBox()
            sp.setRange(0, 100)
            sp.setDecimals(1)
            sp.setSuffix(" %")
            sp.setKeyboardTracking(False)
            sp.setValue(float((cue.clock_area or [35, 40, 30, 20])[j]))
            sp.setToolTip(tr("{0} dell'area in % dell'uscita: l'orologio la riempie", lab))
            spins.append(sp)
            arow.addWidget(QLabel(lab))
            arow.addWidget(sp)
        f.addRow(tr("Area"), arow)

        def area_changed(*_):
            cue.clock_area = [round(sp.value(), 1) for sp in spins]
            self._emit()
        for sp in spins:
            sp.valueChanged.connect(area_changed)

        def place(j):
            if j <= 0:
                return
            cue.clock_area = [float(v) for v in places[pre.itemData(j)][0]]
            for sp, v in zip(spins, cue.clock_area):
                sp.blockSignals(True)
                sp.setValue(v)
                sp.blockSignals(False)
            pre.setCurrentIndex(0)
            self._emit()
        pre.currentIndexChanged.connect(place)

        # --- aspetto
        def color_btn(attr, allow_none=False):
            b = QPushButton()
            b.setFixedWidth(70)

            def paint():
                c = getattr(cue, attr)
                b.setText(tr("nessuno") if not c else "")
                b.setStyleSheet(f"background:{c};" if c else "")
            paint()

            def pick():
                c = QColorDialog.getColor(QColor(getattr(cue, attr) or "#000000"), self, tr("Colore"))
                if c.isValid():
                    setattr(cue, attr, c.name())
                    paint()
                    self._emit()
            b.clicked.connect(pick)
            if allow_none:
                b.setContextMenuPolicy(Qt.CustomContextMenu)
                b.setToolTip(tr("Clic: scegli · tasto destro: nessuno sfondo"))
                b.customContextMenuRequested.connect(lambda *_: (setattr(cue, attr, ""), paint(), self._emit()))
            return b
        crow = QHBoxLayout()
        crow.addWidget(QLabel(tr("Cifre / lancette") if mode == "analog" else tr("Cifre")))
        crow.addWidget(color_btn("clock_color"))
        if mode == "analog":
            crow.addWidget(QLabel(tr("Secondi")))
            crow.addWidget(color_btn("clock_accent"))
        crow.addStretch(1)
        f.addRow(tr("Colore"), crow)
        brow = QHBoxLayout()
        brow.addWidget(color_btn("clock_bg", allow_none=True))
        brow.addWidget(self._dspin("clock_bg_opacity", 0, 100, 5, 0, suffix=" %"))
        brow.addStretch(1)
        f.addRow(tr("Sfondo") if mode != "analog" else tr("Quadrante"), brow)
        if mode != "analog":
            frow = QHBoxLayout()
            fc = QFontComboBox()
            fc.setCurrentFont(QFont(cue.clock_font or "Sans Serif"))
            fc.currentFontChanged.connect(lambda font: (setattr(cue, "clock_font", font.family()), self._emit()))
            frow.addWidget(fc, 1)
            frow.addWidget(self._check("clock_bold", tr("Grassetto")))
            f.addRow(tr("Carattere"), frow)
        if not counter:
            f.addRow("", self._check("clock_seconds", tr("Mostra i secondi")))
        f.addRow(tr("Dissolvenza"), self._dspin("clock_fade", 0, 10, 0.1, 1))
        f.addRow(tr("Layer"), self._ispin("layer", 0, 99))
        nm = self._check("clock_no_master", tr("Non inviare allo schermo master"))
        nm.setToolTip(tr("Come per i sottotitoli: l'orologio non compare sullo schermo di uscita di questa "
                         "istanza (né di uno slave di ridondanza) ma solo nell'anteprima; uno slave collegato "
                         "non di ridondanza lo mostra sul suo schermo, con il tempo del master"))
        f.addRow("", nm)
        left.addLayout(f)
        left.addStretch(1)
        outer.addLayout(left, 3)

        right = QVBoxLayout()
        if counter:
            right.addWidget(self._clock_counter_box(cue, CLOCK_END_LABELS))
            right.addWidget(self._clock_events_box(cue))
            g = QGroupBox(tr("Beep"))
            fb = QFormLayout(g)
            dev = QComboBox()
            eng = self.ctrl.audio
            dname, dch, _ = eng.resolve(None)
            dev.addItem(tr("Predefinita del progetto — {0}", dname), "")
            for d in list_devices():
                dev.addItem(device_label(d), d["id"])
            i = dev.findData(cue.audio_device or "")
            if i < 0:
                dev.addItem(tr("{0} (non collegata)", cue.audio_device.split('|', 1)[-1]), cue.audio_device)
                i = dev.count() - 1
            dev.setCurrentIndex(i)
            dev.currentIndexChanged.connect(lambda k: (setattr(cue, "audio_device", dev.itemData(k) or ""),
                                                       self._emit()))
            fb.addRow(tr("Scheda audio"), dev)
            vrow = QHBoxLayout()
            vol = self._dspin("clock_beep_db", -60, 12, 1, 0, suffix=" dB", special=tr("muto"))
            vrow.addWidget(vol)
            test = QPushButton(tr("Prova"))

            def try_beep():
                from ..audio_engine import Voice
                from ..live_video import beep
                from ..model import db_to_lin
                v = Voice(beep(1000.0, 0.2), 0.0, 0.0, False, 0.0, 0.0, 0, db_to_lin(float(cue.clock_beep_db)),
                          None, 0.0, 0.0)
                self.ctrl.audio.remove("__clock_test__")
                self.ctrl.audio.play("__clock_test__", v, cue.audio_device or None)
            test.clicked.connect(try_beep)
            vrow.addWidget(test)
            vrow.addStretch(1)
            fb.addRow(tr("Volume"), vrow)
            right.addWidget(g)
        # --- anteprima
        prev = QLabel()
        prev.setFixedSize(320, 180)
        prev.setStyleSheet("background:#111;border:1px solid #444;")
        right.addWidget(prev)
        right.addStretch(1)
        outer.addLayout(right, 2)

        def draw_preview():
            import time as _t
            from ..clock_render import counter_text
            W, H = self.ctrl.comp.out_size
            inst = self.ctrl.instances.get(cue.id)
            if inst is not None and hasattr(inst, "state") and not inst.done:
                st = inst.state()
                st["visible"] = True
            elif mode == "analog":
                t = _t.localtime()
                st = {"h": t.tm_hour, "m": t.tm_min, "s": t.tm_sec}
            elif mode == "digital":
                st = {"text": _t.strftime("%H:%M:%S" if cue.clock_seconds else "%H:%M")}
            else:
                st = {"text": counter_text(cue, float(cue.clock_cd_start or 0) if mode == "countdown" else 0.0)}
            img = render_clock(cue, st, int(W), int(H))
            pm = QPixmap(320, 180)
            pm.fill(QColor("#111"))
            pp = QPainter(pm)
            pp.setRenderHint(QPainter.SmoothPixmapTransform, True)
            pp.drawImage(pm.rect(), img)
            x, y, ww, hh = (float(v) for v in cue.clock_area)
            pp.setPen(QColor(80, 160, 255))
            pp.drawRect(int(320 * x / 100), int(180 * y / 100), int(320 * ww / 100), int(180 * hh / 100))
            pp.end()
            prev.setPixmap(pm)

        def redraw():
            draw_preview()
            inst = self.ctrl.instances.get(cue.id)
            if inst is not None and hasattr(inst, "refresh") and not inst.done:
                inst.refresh()               # modificata mentre va: l'uscita si aggiorna subito
        self._text_redraw = redraw            # chiamata a ogni modifica (come per i testi)
        tmr = QTimer(prev)                    # l'anteprima va avanti con l'orologio
        tmr.timeout.connect(draw_preview)
        tmr.start(500)
        draw_preview()
        return w

    def _clock_counter_box(self, cue, end_labels):
        cd = cue.clock_mode == "countdown"
        g = QGroupBox(tr("Conto alla rovescia") if cd else tr("Cronometro"))
        f = QFormLayout(g)

        def setter(attr):
            return lambda v: (setattr(cue, attr, float(v)), self._emit())
        if cd:
            f.addRow(tr("Parte da"), HmsEdit(cue.clock_cd_start, setter("clock_cd_start")))
            wl = HmsEdit(cue.clock_cd_warn, setter("clock_cd_warn"), tr("nessun avviso"))
            wl.setToolTip(tr("Quanto prima dello zero cambia colore e/o lampeggia"))
            f.addRow(tr("Avviso a"), wl)
        else:
            f.addRow(tr("Tempo massimo"), HmsEdit(cue.clock_tm_max, setter("clock_tm_max"),
                                                  tr("nessuno: conta fino allo stop")))
            f.addRow(tr("Tempo parziale"), HmsEdit(cue.clock_tm_partial, setter("clock_tm_partial"),
                                                   tr("nessuno")))
        wrow = QHBoxLayout()
        rc = self._check("clock_warn_recolor", tr("Cambia colore"))
        wrow.addWidget(rc)
        b = QPushButton()
        b.setFixedWidth(60)

        def paint():
            b.setStyleSheet(f"background:{cue.clock_warn_color};")
        paint()

        def pick():
            c = QColorDialog.getColor(QColor(cue.clock_warn_color or "#ff3030"), self, tr("Colore"))
            if c.isValid():
                cue.clock_warn_color = c.name()
                paint()
                self._emit()
        b.clicked.connect(pick)
        wrow.addWidget(b)
        wrow.addWidget(self._check("clock_warn_blink", tr("Lampeggia")))
        wrow.addWidget(self._check("clock_blink_beep", tr("Beep a ogni lampeggio")))
        wrow.addStretch(1)
        f.addRow(tr("Dall'avviso") if cd else tr("Dal parziale"), wrow)
        keys = ["hold", "stop", "over"]
        f.addRow(tr("Allo zero") if cd else tr("Al tempo massimo"), self._combo("clock_end", keys, end_labels))
        return g

    def _clock_events_box(self, cue):
        """Partenza, avviso / parziale, zero / tempo massimo: beep e cue da avviare."""
        cd = cue.clock_mode == "countdown"
        g = QGroupBox(tr("Eventi"))
        grid = QGridLayout(g)
        grid.addWidget(QLabel(tr("Beep")), 0, 1)
        grid.addWidget(QLabel(tr("Avvia la cue")), 0, 2)
        rows = (("start", tr("Alla partenza")),
                ("warn", tr("All'avviso") if cd else tr("Al tempo parziale")),
                ("end", tr("Allo zero") if cd else tr("Al tempo massimo")))
        for r, (key, lab) in enumerate(rows, start=1):
            grid.addWidget(QLabel(lab), r, 0)
            cb = QCheckBox()
            cb.setChecked(bool(getattr(cue, f"clock_beep_{key}")))
            cb.toggled.connect(lambda on, key=key: (setattr(cue, f"clock_beep_{key}", on), self._emit()))
            grid.addWidget(cb, r, 1, Qt.AlignCenter)
            tc = self._target_combo(attr=f"clock_cue_{key}")
            tc.setMinimumWidth(200)
            tc.setToolTip(tr("Cue da avviare (vuoto = nessuna)"))
            grid.addWidget(tc, r, 2)
        grid.setColumnStretch(2, 1)
        return g
