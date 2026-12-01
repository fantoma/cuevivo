"""Tastiera, telecomando presenter e mouse (Periferiche › Tastiera, presenter e mouse…).

Impostazioni di questo computer (non dello show: dipendono dal telecomando e dal mouse collegati):
- mappatura «standard» (Spazio = GO, Esc = STOP tutto, F7/F8 pausa e riprendi) oppure «presenter», che aggiunge
  i tasti dei telecomandi per presentazioni: Avanti (PagGiù) = GO, Indietro (PagSu) = cue precedente in standby,
  F5 / Maiusc+F5 = apre e chiude lo schermo intero dell'uscita; facoltative anche le frecce → / ←;
- in Presenter anche il tasto destro del mouse = GO (Ctrl + tasto destro apre i menu): si sceglie dalla barra in
  alto (pulsanti STD / PRES) solo quando serve;
- tasti laterali del mouse: Avanti = GO, Indietro = cue precedente;
- blocco del doppio GO: un GO da tastiera, telecomando o mouse arrivato entro questo tempo dal precedente si ignora
  (i telecomandi a radio a volte ripetono il tasto). MIDI, OSC e interfaccia web non sono toccati.

I tasti del presenter si prendono a livello di applicazione, prima dei widget: anche con il cursore in un campo
numerico dell'ispettore PagGiù fa GO. Restano ai campi di testo (dove si scrive) e non valgono nelle finestre di
dialogo.
"""
from PySide6.QtCore import QEvent, QObject, Qt, Signal
from PySide6.QtWidgets import (QAbstractSpinBox, QButtonGroup, QCheckBox, QDialog, QDialogButtonBox, QGroupBox,
                               QLabel, QLineEdit, QPlainTextEdit, QPushButton, QRadioButton, QSpinBox, QTextEdit,
                               QVBoxLayout, QWidget)

from .appinfo import settings as _app_settings
from .i18n import tr

MODES = ("standard", "presenter")


def prefs():
    """{"mode", "arrows", "mouse_side", "guard_ms"} di questo computer."""
    s = _app_settings()

    def _bool(v):
        return v in (True, "true", "1", 1)
    mode = str(s.value("input/mode", "standard") or "standard")
    try:
        guard = max(0, min(2000, int(s.value("input/go_guard_ms", 0) or 0)))
    except (TypeError, ValueError):
        guard = 0
    return {"mode": mode if mode in MODES else "standard", "arrows": _bool(s.value("input/arrows", False)),
            "mouse_side": _bool(s.value("input/mouse_side", False)), "guard_ms": guard,
            "right_go": _bool(s.value("input/right_go", True))}


def save_prefs(p):
    s = _app_settings()
    s.setValue("input/mode", p.get("mode", "standard"))
    s.setValue("input/arrows", bool(p.get("arrows")))
    s.setValue("input/mouse_side", bool(p.get("mouse_side")))
    s.setValue("input/go_guard_ms", int(p.get("guard_ms") or 0))
    s.setValue("input/right_go", bool(p.get("right_go", True)))
    s.sync()


def set_mode(mode):
    p = prefs()
    p["mode"] = mode if mode in MODES else "standard"
    save_prefs(p)


def presenter_keys(p=None):
    """{tasto (testo portabile): azione} dei tasti del presenter attivi ({} in modalità standard)."""
    p = p or prefs()
    if p["mode"] != "presenter":
        return {}
    keys = {"PgDown": "go", "PgUp": "prev", "F5": "fullscreen", "Shift+F5": "fullscreen"}
    if p.get("arrows"):
        keys.update({"Right": "go", "Left": "prev"})
    return keys


def _key_text(ev):
    from PySide6.QtGui import QKeySequence
    mods = ev.modifiers() & (Qt.ShiftModifier | Qt.ControlModifier | Qt.AltModifier | Qt.MetaModifier)
    return QKeySequence(ev.key() | mods.value).toString(QKeySequence.PortableText)


def _types_text(w):
    """Il widget col fuoco è un campo dove si scrive testo (lì i tasti restano al campo)."""
    if isinstance(w, (QPlainTextEdit, QTextEdit)):
        return not w.isReadOnly()
    if isinstance(w, QLineEdit):
        return not isinstance(w.parent(), QAbstractSpinBox) and not w.isReadOnly()
    return False


class InputFilter(QObject):
    """Filtro dell'applicazione: tasti del presenter e tasti laterali del mouse nelle finestre di regia."""

    _TYPES = (QEvent.ShortcutOverride, QEvent.KeyPress, QEvent.MouseButtonPress, QEvent.MouseButtonDblClick,
              QEvent.MouseButtonRelease, QEvent.ContextMenu)

    def __init__(self, mw):
        super().__init__(mw)
        self.mw = mw
        self._installed = False
        self.reload()

    def reload(self):
        """Rilegge le impostazioni. Il filtro sta sull'applicazione solo se serve (mappatura Presenter o tasti
        laterali del mouse): in modalità standard nessun costo sugli eventi."""
        from PySide6.QtWidgets import QApplication
        self.p = prefs()
        self.keys = presenter_keys(self.p)
        self.right_go = self.p["mode"] == "presenter" and bool(self.p.get("right_go"))
        need = bool(self.keys or self.p.get("mouse_side") or self.right_go)
        app = QApplication.instance()
        if need and not self._installed:
            app.installEventFilter(self)
        elif not need and self._installed:
            app.removeEventFilter(self)
        self._installed = need

    def _our_window(self, obj):
        try:
            win = obj.window() if hasattr(obj, "window") else None
        except RuntimeError:
            return False
        return win is not None and win in self.mw.control_windows()

    def eventFilter(self, obj, ev):
        t = ev.type()
        if t not in self._TYPES:
            return False
        if t in (QEvent.ShortcutOverride, QEvent.KeyPress) and self.keys:
            k = _key_text(ev)
            act = self.keys.get(k)
            if act is None or not self._our_window(obj):
                return False
            sig = (int(t), ev.key(), ev.timestamp())
            if _types_text(obj):                # il tasto va a un campo dove si scrive: resta lì
                self._from_text = sig           # anche quando il campo non lo usa e passa al widget che lo contiene
                return False
            if getattr(self, "_from_text", None) == sig:
                return False
            if t == QEvent.ShortcutOverride:
                ev.accept()                    # il tasto non va a una scorciatoia: arriva qui come KeyPress
                return True
            if not ev.isAutoRepeat():
                self.mw.input_action(act, "presenter")
            return True
        if t == QEvent.MouseButtonPress and self.p.get("mouse_side") and \
                ev.button() in (Qt.ForwardButton, Qt.BackButton) and self._our_window(obj):
            self.mw.input_action("go" if ev.button() == Qt.ForwardButton else "prev", "mouse")
            return True
        if self.right_go:
            # Presenter: tasto destro = GO; con Ctrl resta il tasto destro di sempre (menu)
            if t == QEvent.ContextMenu:
                if ev.reason() == ev.Reason.Mouse and not (ev.modifiers() & Qt.ControlModifier) \
                        and self._our_window(obj):
                    return True
                return False
            if t in (QEvent.MouseButtonPress, QEvent.MouseButtonDblClick, QEvent.MouseButtonRelease) and \
                    ev.button() == Qt.RightButton and not (ev.modifiers() & Qt.ControlModifier) and \
                    self._our_window(obj):
                if t != QEvent.MouseButtonRelease:
                    self.mw.input_action("go", "mouse")
                return True
        return False


class InputsDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("Tastiera, presenter e mouse"))
        p = prefs()
        v = QVBoxLayout(self)
        note = QLabel(tr("Impostazioni di questo computer (non dello show): valgono nella finestra principale, "
                         "nell'uscita e nei pannelli, non nelle finestre di dialogo."))
        note.setWordWrap(True)
        note.setStyleSheet("color:#999;")
        v.addWidget(note)
        g = QGroupBox(tr("Mappatura dei tasti"))
        gv = QVBoxLayout(g)
        self.std = QRadioButton(tr("Standard: Spazio = GO · Esc = STOP tutto · F7 = pausa tutto · F8 = riprendi"))
        self.pres = QRadioButton(tr("Presenter (telecomando per presentazioni): in più Avanti (PagGiù) = GO · "
                                    "Indietro (PagSu) = cue precedente · F5 = apre / chiude lo schermo intero"))
        self.pres.setToolTip(tr("I telecomandi per presentazioni sono tastiere: il tasto Avanti manda PagGiù, "
                                "Indietro PagSu, il tasto della presentazione F5 / Maiusc+F5 e poi Esc (che resta "
                                "STOP tutto). Funzionano quando la finestra attiva è Cuevivo."))
        for r in (self.std, self.pres):
            gv.addWidget(r)
        (self.pres if p["mode"] == "presenter" else self.std).setChecked(True)
        self.arrows = QCheckBox(tr("Anche le frecce → e ← (alcuni telecomandi mandano queste): nella regia le frecce "
                                   "non spostano più selezione e cursori"))
        self.arrows.setChecked(p["arrows"])
        gv.addWidget(self.arrows)
        self.right = QCheckBox(tr("In Presenter anche il tasto destro del mouse = GO (Ctrl + tasto destro apre i "
                                  "menu)"))
        self.right.setChecked(p["right_go"])
        gv.addWidget(self.right)
        warn = QLabel(tr("Con la mappatura Presenter le scorciatoie delle cue su PagGiù, PagSu, F5 (e frecce) "
                         "vengono ignorate. Si passa da una mappatura all'altra anche con i pulsanti STD / PRES "
                         "nella barra in alto."))
        warn.setWordWrap(True)
        warn.setStyleSheet("color:#999;")
        gv.addWidget(warn)
        v.addWidget(g)
        self.mouse = QCheckBox(tr("Tasti laterali del mouse: Avanti = GO · Indietro = cue precedente"))
        self.mouse.setChecked(p["mouse_side"])
        v.addWidget(self.mouse)
        self.guard = QSpinBox()
        self.guard.setRange(0, 2000)
        self.guard.setSingleStep(50)
        self.guard.setSuffix(" ms")
        self.guard.setSpecialValueText(tr("spento"))
        self.guard.setValue(p["guard_ms"])
        self.guard.setToolTip(tr("Un GO da tastiera, telecomando o mouse arrivato entro questo tempo dal precedente "
                                 "viene ignorato (i telecomandi a radio a volte ripetono il tasto). MIDI, OSC e "
                                 "interfaccia web non sono toccati. Consigliato: 300 ms."))
        from PySide6.QtWidgets import QHBoxLayout
        h = QHBoxLayout()
        h.addWidget(QLabel(tr("Blocco del doppio GO")))
        h.addWidget(self.guard)
        h.addStretch(1)
        v.addLayout(h)
        self.pres.toggled.connect(self._sync)
        self._sync()
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        v.addWidget(bb)

    def _sync(self, *_a):
        self.arrows.setEnabled(self.pres.isChecked())
        self.right.setEnabled(self.pres.isChecked())

    def result_prefs(self):
        return {"mode": "presenter" if self.pres.isChecked() else "standard", "arrows": self.arrows.isChecked(),
                "mouse_side": self.mouse.isChecked(), "guard_ms": self.guard.value(),
                "right_go": self.right.isChecked()}


class KeysMode(QWidget):
    """Barra in alto, accanto a «GO su»: mappatura dei tasti STD (standard) o PRES (presenter: telecomando e tasto
    destro del mouse = GO). Si cambia al volo, solo quando serve."""
    changed = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(2)
        lab = QLabel(tr("Tasti"))
        lab.setAlignment(Qt.AlignCenter)
        lab.setStyleSheet("color:#888;font-size:11px;")
        v.addWidget(lab)
        self.group = QButtonGroup(self)
        self.btns = {}
        for key, text, tip in (
                ("standard", "STD", tr("Tasti standard: Spazio = GO · Esc = STOP tutto · F7 / F8 pausa e riprendi; "
                                       "il tasto destro apre i menu")),
                ("presenter", "PRES", tr("Presenter: in più Avanti (PagGiù) = GO · Indietro (PagSu) = cue "
                                         "precedente · F5 = schermo intero · tasto destro del mouse = GO "
                                         "(Ctrl + tasto destro = menu). Impostazioni: Periferiche › Tastiera, "
                                         "presenter e mouse"))):
            b = QPushButton(text)
            b.setCheckable(True)
            b.setFocusPolicy(Qt.NoFocus)
            b.setFixedSize(64, 26)
            b.setToolTip(tip)
            b.setStyleSheet("QPushButton{font-weight:bold;font-size:11px;}"
                            "QPushButton:checked{background:#2a6fb0;color:white;}")
            self.group.addButton(b)
            self.btns[key] = b
            v.addWidget(b)
        self.group.buttonClicked.connect(self._clicked)
        self.set_value(prefs()["mode"])

    def set_value(self, mode):
        b = self.btns.get(mode) or self.btns["standard"]
        b.setChecked(True)

    def value(self):
        return next(k for k, b in self.btns.items() if b.isChecked())

    def _clicked(self, b):
        self.changed.emit(next(k for k, x in self.btns.items() if x is b))
