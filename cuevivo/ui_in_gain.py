"""Gain d'ingresso (clip gain) di una zona della timeline: guadagno ±24 dB con fade in/out e forma del fade."""
import copy

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout, QLabel,
                               QVBoxLayout)

from .i18n import tr
from .media import IN_GAIN_MAX, fmt_time
from .model import FADE_SHAPE_LABELS, FADE_SHAPES


class InGainDialog(QDialog):
    """Modifica la zona «zone» (dict di cue.in_gain) mentre si cambiano i valori: on_change() a ogni ritocco
    (la timeline si ridisegna e, se la cue suona, si sente subito). Annulla rimette i valori di prima."""

    def __init__(self, zone, on_change, parent=None, new=False):
        super().__init__(parent)
        self.zone = zone
        self.orig = copy.deepcopy(zone)
        self.on_change = on_change
        self.setWindowTitle(tr("Gain d'ingresso") if not new else tr("Gain d'ingresso sulla selezione"))
        v = QVBoxLayout(self)
        t0, t1 = float(zone["t0"]), float(zone["t1"])
        span = max(0.0, t1 - t0)
        info = QLabel(tr("Zona {0} – {1} ({2:.2f} s). Il gain d'ingresso agisce sul suono letto dal file, prima "
                         "degli effetti della cue, del volume, della curva e dei fade.", fmt_time(t0), fmt_time(t1),
                         span))
        info.setWordWrap(True)
        info.setStyleSheet("color:#888;")
        v.addWidget(info)
        f = QFormLayout()
        self.db = QDoubleSpinBox()
        self.db.setRange(-IN_GAIN_MAX, IN_GAIN_MAX)
        self.db.setSingleStep(0.5)
        self.db.setDecimals(1)
        self.db.setSuffix(" dB")
        self.db.setValue(float(zone.get("db", 0.0)))
        f.addRow(tr("Guadagno"), self.db)
        self.fi = QDoubleSpinBox()
        self.fo = QDoubleSpinBox()
        for sb, key in ((self.fi, "fade_in"), (self.fo, "fade_out")):
            sb.setRange(0.0, round(span * 1000))
            sb.setDecimals(0)
            sb.setSingleStep(10)
            sb.setSuffix(" ms")
            sb.setValue(round(float(zone.get(key, 0.0) or 0.0) * 1000))
        f.addRow(tr("Fade in"), self.fi)
        f.addRow(tr("Fade out"), self.fo)
        self.shape = QComboBox()
        for s in FADE_SHAPES:
            self.shape.addItem(FADE_SHAPE_LABELS.get(s, s), s)
        i = self.shape.findData(zone.get("shape") or "scurve")
        self.shape.setCurrentIndex(max(0, i))
        f.addRow(tr("Forma del fade"), self.shape)
        v.addLayout(f)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        v.addWidget(bb)
        for w in (self.db, self.fi, self.fo):
            w.valueChanged.connect(self._apply)
        self.shape.currentIndexChanged.connect(self._apply)
        self.setWindowFlags(self.windowFlags() & ~Qt.WindowContextHelpButtonHint)

    def _apply(self, *_a):
        z = self.zone
        z["db"] = round(float(self.db.value()), 1)
        z["fade_in"] = round(float(self.fi.value()) / 1000.0, 3)
        z["fade_out"] = round(float(self.fo.value()) / 1000.0, 3)
        z["shape"] = self.shape.currentData() or "scurve"
        self.on_change()

    def reject(self):
        self.zone.clear()
        self.zone.update(self.orig)
        self.on_change()
        super().reject()
