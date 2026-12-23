"""Riga «Start at / Stop at» della finestra delle cue attive: un punto di partenza e uno di fine che valgono per
tutte le cue audio e video, relativi a IN e OUT (negativi = dalla fine), in tempo o in percentuale."""
from PySide6.QtCore import Signal
from PySide6.QtWidgets import QCheckBox, QComboBox, QDoubleSpinBox, QGridLayout, QWidget

from .i18n import tr
from .markers import play_range


def fmt_range_time(v):
    """Come la timeline: «mm:ss.d» («h:mm:ss.d» oltre l'ora), «−» davanti se conta dalla fine."""
    neg = v < 0
    t = round(abs(float(v)), 1)
    h, r = divmod(t, 3600)
    m, s = divmod(r, 60)
    txt = f"{int(h)}:{int(m):02d}:{s:04.1f}" if h else f"{int(m):02d}:{s:04.1f}"
    return ("−" if neg else "") + txt


def parse_range_time(text):
    """«−1:23.4», «-83.4», «1:02:03,5», «90» → secondi (negativi = dalla fine); None se non si legge."""
    from .srt import parse_time
    t = (text or "").strip().replace("−", "-").replace(" ", "")
    neg = t.startswith("-")
    t = t.lstrip("+-")
    if not t:
        return None
    try:
        v = float(t.replace(",", "."))
    except ValueError:
        v = parse_time(t)
        if v is None:
            return None
    return -float(v) if neg else float(v)


class RangeSpin(QDoubleSpinBox):
    """Tempo come nella timeline (mm:ss.d) oppure percentuale; negativo = dalla fine (dall'OUT)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.unit = "s"
        self.setKeyboardTracking(False)
        self.setDecimals(1)
        self._set_ranges()

    def _set_ranges(self):
        if self.unit == "%":
            self.setRange(-100.0, 100.0)
            self.setSingleStep(1.0)
        else:
            self.setRange(-360000.0, 360000.0)
            self.setSingleStep(1.0)

    def set_unit(self, unit):
        self.unit = unit
        self._set_ranges()
        self.setValue(self.value())
        self.lineEdit().setText(self.textFromValue(self.value()))

    def textFromValue(self, v):
        if self.unit == "%":
            return ("−" if v < 0 else "") + f"{abs(v):.1f} %"
        return fmt_range_time(v)

    def valueFromText(self, text):
        t = text.replace("%", "").strip()
        v = parse_range_time(t)
        return self.value() if v is None else v

    def validate(self, text, pos):
        from PySide6.QtGui import QValidator
        t = text.replace("%", "").strip()
        if parse_range_time(t) is not None:
            return QValidator.Acceptable, text, pos
        ok = all(ch.isdigit() or ch in ":.,-−+ %" for ch in text)
        return (QValidator.Intermediate if ok else QValidator.Invalid), text, pos


class PlayRangeBar(QWidget):
    """Start at / Stop at: casella per accenderli, valore e unità (tempo o %). `changed(dict)` a ogni modifica."""
    changed = Signal(dict)

    def __init__(self, settings, parent=None):
        super().__init__(parent)
        self._busy = False
        # Start e Stop su due righe: la finestra delle cue attive resta stretta (anche staccata, ~400 px)
        h = QGridLayout(self)
        h.setContentsMargins(4, 2, 4, 2)
        h.setHorizontalSpacing(4)
        h.setVerticalSpacing(2)
        self.parts = {}
        for row, (key, label, tip) in enumerate((
                ("start", tr("Start at"), tr("Tutte le cue audio e video partono da questo punto (dopo l'IN; un "
                                             "valore negativo conta dall'OUT). Vale sopra a tutte le altre opzioni")),
                ("stop", tr("Stop at"), tr("Tutte le cue audio e video si fermano a questo punto (dopo l'IN; un "
                                           "valore negativo conta dall'OUT), anche dentro un loop")))):
            cb = QCheckBox(label)
            cb.setToolTip(tip)
            sp = RangeSpin()
            sp.setToolTip(tr("Tempo come nella timeline (minuti:secondi.decimi, ore oltre l'ora) o percentuale "
                             "del tratto IN–OUT; con «−» davanti conta dalla fine. Si scrive anche in secondi "
                             "(es. −30)"))
            sp.setMinimumWidth(96)
            un = QComboBox()
            un.addItem(tr("tempo"), "s")
            un.addItem("%", "%")
            un.setToolTip(tr("Tempo o percentuale del tratto tra IN e OUT"))
            h.addWidget(cb, row, 0)
            h.addWidget(sp, row, 1)
            h.addWidget(un, row, 2)
            cb.toggled.connect(self._emit)
            sp.valueChanged.connect(self._emit)
            un.currentIndexChanged.connect(lambda _i, sp=sp, un=un: (sp.set_unit(un.currentData()), self._emit()))
            self.parts[key] = (cb, sp, un)
        h.setColumnStretch(3, 1)
        self.load(settings)

    def load(self, settings):
        """Valori dallo show (senza emettere changed)."""
        pr = play_range(settings)
        self._busy = True
        try:
            for key, (cb, sp, un) in self.parts.items():
                cb.setChecked(bool(pr[key + "_on"]))
                un.setCurrentIndex(max(0, un.findData(pr[key + "_unit"])))
                sp.set_unit(pr[key + "_unit"])
                sp.setValue(float(pr[key]))
        finally:
            self._busy = False
        self._look()

    def value(self):
        out = {}
        for key, (cb, sp, un) in self.parts.items():
            out[key + "_on"] = cb.isChecked()
            out[key] = round(float(sp.value()), 2)
            out[key + "_unit"] = un.currentData()
        return out

    def _look(self):
        on = any(cb.isChecked() for cb, _sp, _un in self.parts.values())
        # acceso: fondo giallo, per non dimenticarlo durante lo spettacolo
        self.setAutoFillBackground(on)
        self.setStyleSheet("PlayRangeBar{background:#5a4a00;border-radius:4px;}" if on else "")

    def _emit(self, *_a):
        if self._busy:
            return
        self._look()
        self.changed.emit(self.value())
