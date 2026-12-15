"""Lista delle cue (modello tabellare con drag&drop) e pannello delle cue attive."""
from .i18n import tr
import json

from PySide6.QtCore import QAbstractTableModel, QEvent, QMimeData, QModelIndex, QPointF, QRectF, Qt, Signal, QTimer
from PySide6.QtGui import QColor, QFont, QGuiApplication, QPainter, QPen
from PySide6.QtWidgets import QStyledItemDelegate, QStyle, QTableView, QWidget

from .media import fmt_time
from .model import TRIGGER_SHORT, TYPE_ICONS, TYPE_LABELS

COLS = ["", "#", tr("Tipo"), tr("Nome"), tr("File / Target"), tr("Ritardo"), tr("Durata"), tr("Avvio"), tr("Stato"), "PFL"]
C_PLAYHEAD, C_NUM, C_TYPE, C_NAME, C_TARGET, C_DELAY, C_DUR, C_TRIG, C_STATE, C_PFL = range(10)
PFL_TYPES = ("audio", "video", "group")      # cue che possono andare al preascolto


def pfl_inherited(show, cue):
    """Il gruppo (o un gruppo sopra) che manda la cue al preascolto, None se nessuno."""
    seen = set()
    g = show.by_id(cue.group) if cue.group else None
    while g is not None and g.id not in seen:
        seen.add(g.id)
        if g.pfl:
            return g
        g = show.by_id(g.group) if g.group else None
    return None


def paint_pfl_button(p, r, on, inherited=False):
    """Pulsante «PFL»: blu pieno se acceso, bordo blu se ereditato dal gruppo, grigio se spento."""
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    f = QFont(p.font())
    f.setBold(True)
    ps = f.pointSizeF() if f.pointSizeF() > 0 else 9.0
    f.setPointSizeF(max(6.5, min(ps, r.height() * 0.48)))
    p.setFont(f)
    if on:
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(40, 120, 200))
        p.drawRoundedRect(r, 4, 4)
        p.setPen(QColor(255, 255, 255))
    else:
        p.setBrush(QColor(0, 0, 0, 60))
        p.setPen(QPen(QColor(70, 150, 230) if inherited else QColor(120, 122, 132), 1.2))
        p.drawRoundedRect(r.adjusted(0.5, 0.5, -0.5, -0.5), 4, 4)
        p.setPen(QColor(110, 170, 240) if inherited else QColor(150, 152, 162))
    p.drawText(r, Qt.AlignCenter, "PFL")
    p.restore()


class PflDelegate(QStyledItemDelegate):
    """Colonna «PFL» della lista: un clic manda la cue (o il gruppo) al preascolto o la toglie."""

    def __init__(self, show_fn, toggle_fn, parent=None):
        super().__init__(parent)
        self.show_fn = show_fn
        self.toggle_fn = toggle_fn

    @staticmethod
    def _btn(rect):
        r = QRectF(rect)
        w = min(r.width() - 6, 40.0)
        return QRectF(r.center().x() - w / 2, r.top() + 4, w, r.height() - 8)

    def paint(self, p, opt, idx):
        if opt.state & QStyle.State_Selected:
            p.fillRect(opt.rect, opt.palette.highlight())
        else:
            bg = idx.data(Qt.BackgroundRole)
            if bg is not None:
                p.fillRect(opt.rect, bg)
        cues = self.show_fn().cues
        if not 0 <= idx.row() < len(cues):
            return
        cue = cues[idx.row()]
        if cue.type not in PFL_TYPES:
            return
        inh = pfl_inherited(self.show_fn(), cue) is not None
        paint_pfl_button(p, self._btn(opt.rect), bool(cue.pfl), inh)

    def editorEvent(self, event, model, opt, idx):
        t = event.type()
        if t in (QEvent.MouseButtonPress, QEvent.MouseButtonRelease, QEvent.MouseButtonDblClick) \
                and event.button() == Qt.LeftButton:
            cues = self.show_fn().cues
            if 0 <= idx.row() < len(cues) and cues[idx.row()].type in PFL_TYPES \
                    and self._btn(opt.rect).contains(event.position()):
                if t == QEvent.MouseButtonRelease:
                    self.toggle_fn(cues[idx.row()])
                return True              # il clic sul pulsante non seleziona la riga né sposta il playhead
        return False
ROW_MIME = "application/x-cuestage-rows"
CUES_MIME = "application/x-cuestage-cues"      # {"list": id della lista di partenza, "ids": [id delle cue]}


def hand_pixmap(copy=False):
    """Manina chiusa (e un «+» per la copia) per il cursore durante il trascinamento delle cue."""
    from PySide6.QtGui import QPainterPath, QPixmap
    pm = QPixmap(32, 32)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    path = QPainterPath()
    path.addRoundedRect(QRectF(7, 12, 15, 13), 5, 5)               # palmo
    for i in range(4):                                             # dita piegate
        path.addRoundedRect(QRectF(7 + i * 3.8, 8, 4.4, 8), 2.2, 2.2)
    path.addRoundedRect(QRectF(3, 14, 7, 4.5), 2.2, 2.2)           # pollice
    path = path.simplified()
    p.setPen(QPen(QColor(0, 0, 0), 1.4))
    p.setBrush(QColor(255, 255, 255))
    p.drawPath(path)
    if copy:
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(40, 170, 80))
        p.drawEllipse(QRectF(19, 19, 12, 12))
        p.setPen(QPen(QColor(255, 255, 255), 2))
        p.drawLine(25, 21.5, 25, 28.5)
        p.drawLine(21.5, 25, 28.5, 25)
    p.end()
    return pm


def cue_duration(cue, loader):
    t = cue.type
    if t in ("audio", "video"):
        d = loader.duration(cue.file) if cue.file else 0.0
        if not d:
            return None
        end = cue.end if cue.end > 0 else d
        base = max(0.0, end - cue.start)
        if cue.loop:
            if not cue.loop_count:
                return float("inf")
            ls = cue.loop_start if cue.loop_start > 0 else cue.start
            le = cue.loop_end if cue.loop_end > 0 else end
            base += (int(cue.loop_count) - 1) * max(0.0, le - ls)
        return base
    if t in ("image", "pdf", "live"):
        return float(cue.duration) if cue.duration else float("inf")
    if t in ("fade", "preset"):
        return float(cue.fade_duration)
    if t == "wait":
        return float(cue.duration)
    return 0.0


def wayland():
    return QGuiApplication.platformName().startswith("wayland")


def drag_image(n, copy=False, with_hand=False):
    """Immagine che segue il puntatore durante il trascinamento: «N cue» e, dove il cursore non si può
    cambiare (Wayland: lo decide il compositor), anche la manina. Restituisce (pixmap, hotspot)."""
    from PySide6.QtCore import QPoint
    from PySide6.QtGui import QFontMetrics, QPixmap
    text = tr("{0} cue", n)
    f = QFont()
    f.setBold(True)
    fm = QFontMetrics(f)
    tw, th = fm.horizontalAdvance(text) + 14, fm.height() + 6
    hand = hand_pixmap(copy) if with_hand else None
    W = (32 if hand else 18) + tw
    H = max(32, th + 18)
    pm = QPixmap(W, H)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    if hand is not None:
        p.drawPixmap(0, 0, hand)
    x0 = W - tw
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(40, 170, 80) if copy else QColor(58, 74, 106))
    p.drawRoundedRect(QRectF(x0, H - th, tw, th), 5, 5)
    p.setPen(QColor(255, 255, 255))
    p.setFont(f)
    p.drawText(QRectF(x0, H - th, tw, th), Qt.AlignCenter, text)
    p.end()
    return pm, (QPoint(14, 14) if hand is not None else QPoint(-6, -6))


class CueTableView(QTableView):
    """Tabella delle cue: durante il trascinamento il cursore è una manina (con «+» se Ctrl duplica).
    Le colonne stanno sempre nella larghezza visibile: se non entrano si stringono Nome e File/Target."""

    STATE_MIN = 110          # spazio minimo per la barra di avanzamento della colonna Stato
    SHRINK = ((C_NAME, 120), (C_TARGET, 80))      # colonne che si stringono (fino a questa larghezza)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._pref = {}               # larghezze scelte (dall'utente o salvate): quelle che si ricordano
        self._fitting = False
        self.horizontalHeader().sectionResized.connect(self._section_resized)

    def _section_resized(self, col, _old, new):
        if not self._fitting and col != C_STATE:
            self._pref[col] = int(new)

    def preferred_widths(self, n):
        """Larghezze da salvare: quelle scelte, non quelle strette solo perché manca spazio."""
        return [int(self._pref.get(c, self.columnWidth(c))) for c in range(n)]

    def fit_columns(self):
        """Stringe Nome e File/Target solo nella vista (finché manca spazio); con più spazio tornano alla
        larghezza scelta."""
        hh = self.horizontalHeader()
        avail = self.viewport().width()
        if avail <= 0 or not self.isVisible():
            return
        self._fitting = True
        try:
            for col, _low in self.SHRINK:
                want = self._pref.get(col)
                if want and self.columnWidth(col) != want:
                    self.setColumnWidth(col, want)
            fixed = sum(self.columnWidth(c) for c in range(hh.count())
                        if c != C_STATE and not self.isColumnHidden(c))
            over = fixed + self.STATE_MIN - avail
            for col, low in self.SHRINK:
                if over <= 0:
                    break
                cut = min(over, max(0, self.columnWidth(col) - low))
                if cut > 0:
                    self.setColumnWidth(col, self.columnWidth(col) - cut)
                    over -= cut
        finally:
            self._fitting = False

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.fit_columns()

    def startDrag(self, actions):
        from PySide6.QtGui import QDrag
        idx = [i for i in self.selectedIndexes() if i.column() == 0] or self.selectedIndexes()
        if not idx:
            return
        md = self.model().mimeData(idx)
        drag = QDrag(self)
        drag.setMimeData(md)
        n = len({i.row() for i in idx})
        pm, hot = drag_image(n, copy=bool(QGuiApplication.keyboardModifiers() & Qt.ControlModifier),
                             with_hand=wayland())
        drag.setPixmap(pm)
        drag.setHotSpot(hot)
        if not wayland():
            # X11, Windows, macOS: il cursore stesso diventa la manina
            drag.setDragCursor(hand_pixmap(False), Qt.MoveAction)
            drag.setDragCursor(hand_pixmap(True), Qt.CopyAction)
        drag.exec(actions, Qt.MoveAction)

    def _foreign(self, e):
        """Id delle cue trascinate da un'altra lista (None se vengono da questa)."""
        md = e.mimeData()
        if not md.hasFormat(CUES_MIME):
            return None
        info = json.loads(bytes(md.data(CUES_MIME)).decode())
        if info.get("list") == self.model().show.current.id:
            return None
        return list(info.get("ids") or [])

    def dragMoveEvent(self, e):
        # cue di un'altra lista: la vista le rifiuterebbe se cadono su righe selezionate («su sé stesse»)
        if self._foreign(e) is not None:
            e.acceptProposedAction()
            return
        super().dragMoveEvent(e)

    def dropEvent(self, e):
        ids = self._foreign(e)
        if ids is None:
            super().dropEvent(e)
            return
        pos = e.position().toPoint()
        idx = self.indexAt(pos)
        n = len(self.model().show.cues)
        row = n
        if idx.isValid():
            row = idx.row() + (1 if pos.y() > self.visualRect(idx).center().y() else 0)
        copy = e.dropAction() == Qt.CopyAction or bool(e.modifiers() & Qt.ControlModifier)
        e.setDropAction(Qt.CopyAction if copy else Qt.MoveAction)
        e.accept()
        self.model().cuesDropped.emit(ids, int(row), copy)


class CueTableModel(QAbstractTableModel):
    filesDropped = Signal(list, int)
    rowsMoved = Signal(list, int)
    rowsCopied = Signal(list, int)       # Ctrl + trascina: copie delle righe alla riga indicata
    cuesDropped = Signal(list, int, bool)  # cue di un'altra lista rilasciate qui: id, riga, copia
    edited = Signal()

    def __init__(self, show, ctrl, loader):
        super().__init__()
        self.show = show
        self.ctrl = ctrl
        self.loader = loader

    hw_bad = {}          # id cue -> motivo (istanza secondaria con hardware diverso dal master)

    def set_show(self, show):
        self.beginResetModel()
        self.show = show
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.show.cues)

    def columnCount(self, parent=QModelIndex()):
        return len(COLS)

    def headerData(self, s, o, role=Qt.DisplayRole):
        if o == Qt.Horizontal and role == Qt.DisplayRole:
            return COLS[s]
        return None

    def data(self, idx, role=Qt.DisplayRole):
        if not idx.isValid():
            return None
        cue = self.show.cues[idx.row()]
        col = idx.column()
        if role == Qt.DisplayRole or role == Qt.EditRole:
            if col == C_PLAYHEAD:
                t = "T" if cue.trigger == "trigger" else ""      # «Solo trigger»: non parte col GO
                return ("▶" + t) if idx.row() == self.ctrl.playhead else t
            if col == C_NUM:
                return cue.number
            if col == C_TYPE:
                return f"{TYPE_ICONS.get(cue.type, '')} {TYPE_LABELS.get(cue.type, cue.type)}"
            if col == C_NAME:
                if role == Qt.EditRole:
                    return cue.name
                if cue.type == "group":
                    from .groups import GROUP_SHORT, block_end
                    lst = self.show.current
                    i = idx.row()
                    n = block_end(lst.cues, i) - i - 1
                    arrow = "▸" if cue.collapsed else "▾"
                    return tr("{0} {1}   [{2} · {3} cue]", arrow, cue.name or tr('Gruppo'), GROUP_SHORT.get(cue.group_mode, cue.group_mode), n)
                if cue.group:
                    return f"      ↳ {cue.name}"
                return cue.name
            if col == C_TARGET:
                if cue.is_media():
                    return cue.file.rsplit("/", 1)[-1] if cue.file else tr("— nessun file —")
                if cue.type == "buscontrol" or (cue.type == "preset" and str(cue.target or "").startswith("bus:")):
                    from .buses import bus_by_id
                    bid = cue.bus_target if cue.type == "buscontrol" else cue.target[4:]
                    b = bus_by_id(self.show, bid)
                    return tr("→ bus «{0}»", b.get("name") or "") if b else tr("— nessun bus —")
                if cue.type in ("fade", "control", "preset"):
                    if cue.type == "control" and cue.action == "stop_all":
                        return tr("tutte")
                    tg = self.show.resolve_target(cue.target)
                    if tg is not None and cue.type == "control" and cue.target_scope == "current":
                        from .engine import SCOPE_ACTIONS, scope_applies
                        if cue.action in SCOPE_ACTIONS and scope_applies(tg):
                            return tr("→ {0} · solo la cue corrente", tg.label())
                    return f"→ {tg.label()}" if tg else (f"→ ? ({cue.target})" if cue.target else tr("— nessun target —"))
                if cue.type == "group":
                    m = cue.group_mode
                    from .engine import fmt_div, tap_active
                    if tap_active(cue):
                        return ((tr("♩ {0:g} BPM · una cue ogni {1} battito", float(cue.group_bpm), fmt_div(cue.group_tap_div)) if float(cue.group_tap_div) <= 1 else tr("♩ {0:g} BPM · una cue ogni {1} battiti", float(cue.group_bpm), fmt_div(cue.group_tap_div)))
                                + (tr(" · casuale") if m == "rloop" else tr(" · col GO a tempo") if m == "sequence" else ""))
                    if m in ("loop", "rloop"):
                        hold = f"{float(cue.group_hold):g} s" if float(cue.group_hold or 0) > 0 else tr("durata della cue")
                        adv = tr("avanza col GO · ESC esce") if (m == "rloop" and cue.group_advance == "go") else tr("ogni {0}", hold)
                        return tr("{0} · crossfade {1:g} s", adv, float(cue.group_xfade))
                    if m in ("playlist", "rplaylist"):
                        xf = float(cue.group_xfade or 0)
                        how = tr("in ordine casuale, ") if m == "rplaylist" else ""
                        return (tr("{0}una dopo l'altra", how) + (tr(" · in loop") if cue.group_loop else "")
                                + (tr(" · crossfade {0:g} s", xf) if xf > 0 else ""))
                    return {"sequence": tr("prima cue col GO, poi in sequenza"), "random": tr("una cue a caso"),
                            "all": tr("tutte insieme (con i loro pre-wait)")}.get(m, "")
                if cue.type == "text":
                    from .text_render import split_phrases
                    if cue.text_mode == "srt":
                        from .srt import norm_lang
                        tg = self.show.by_id(cue.srt_target) if cue.srt_target else None
                        langs = ", ".join(norm_lang(t.get("lang")) or "?" for t in cue.srt_tracks or [])
                        return tr("SRT → {0} · {1}", tg.label() if tg is not None else tr("nessuna cue"),
                                  langs or tr("nessun file"))
                    if cue.text_mode == "sequence":
                        ps = split_phrases(cue.text_content)
                        first = ps[0].replace("\n", " / ") if ps else tr("— nessun testo —")
                        return tr("T {0} frasi · «{1}»", len(ps), first[:50])
                    t = (cue.text_content or "").replace("\n", " / ")
                    return tr("T «{0}»", t[:60]) if t else tr("— nessun testo —")
                if cue.type == "clock":
                    from .clock_render import CLOCK_MODE_LABELS, fmt_hms
                    lab = CLOCK_MODE_LABELS.get(cue.clock_mode, cue.clock_mode)
                    if cue.clock_mode == "countdown":
                        lab += f" · {fmt_hms(float(cue.clock_cd_start or 0))}"
                    elif cue.clock_mode == "timer" and float(cue.clock_tm_max or 0) > 0:
                        lab += f" · max {fmt_hms(float(cue.clock_tm_max))}"
                    return "◷ " + lab + (tr(" · solo slave") if cue.clock_no_master else "")
                if cue.type == "midiout":
                    lines = [l.strip() for l in (cue.mo_msgs or "").splitlines() if l.strip() and not l.strip().startswith("#")]
                    return (f"♫ {cue.mo_port or 'predefinita'}: " + " · ".join(lines[:3]) + (" …" if len(lines) > 3 else "")) if lines else tr("— nessun messaggio —")
                if cue.type == "stoppanel":
                    from .engine import stop_panel_targets
                    fade = float(cue.stop_fade or 0)
                    tail = tr(" · fade {0:g} s", fade) if fade > 0 else ""
                    if "*" in (cue.sp_panels or []):
                        pre = f"«{self.show.main.name}» + " if self.show.main.id in cue.sp_panels else ""
                        return tr("⊠ {0}tutti i PANEL", pre) + tail
                    names = [f"«{lst.name}»" for lst in stop_panel_targets(self.show, cue)]
                    return ("⊠ " + ", ".join(names) + tail) if names else tr("— nessuna lista scelta —")
                if cue.type == "groupexit":
                    tg = self.show.resolve_target(cue.target) if cue.target else self.show.by_id(cue.group)
                    return tr("⇥ esce da «{0}»", tg.label()) if tg else tr("— nessun gruppo —")
                if cue.type == "switcher":
                    sm = getattr(self.ctrl, "switchers", None)
                    conf = sm.find(cue.sw_target) if sm and cue.sw_target else None
                    who = (conf.get("name") or conf.get("midi_out")) if conf else tr("— nessuna regia —")
                    parts = []
                    for d in cue.sw_cmds or []:
                        if not d.get("key"):
                            continue
                        info = sm.control_info(cue.sw_target, d["key"]) if sm else None
                        if info is None:
                            parts.append(f"{d['key']} = {d.get('value')}")
                        elif info["type"] == "action":
                            parts.append(info["name"])
                        else:
                            from .ui_mixers import _ctl_text
                            parts.append(f"{info['name']} = {_ctl_text(info, int(d.get('value') or 0))}")
                    return f"{who}: " + ("; ".join(parts) if parts else tr("— nessun comando —"))
                if cue.type == "mixer":
                    from .mixers import KIND_SHORT, fmt_db
                    mm = getattr(self.ctrl, "mixers", None)
                    conf = mm.find(cue.mix_target) if mm else None
                    who = (conf.get("name") or conf.get("host")) if conf else tr("— nessun mixer —")
                    if cue.mix_action == "control":
                        info = mm.control_info(cue.mix_target, cue.mix_ctl) if mm else None
                        if info:
                            from .ui_mixers import _ctl_text
                            val = _ctl_text(info, int(cue.mix_ctl_value or 0))
                        else:
                            val = str(cue.mix_ctl_value)
                        from .alsactl import pretty_name
                        return f"{who}: {pretty_name(cue.mix_ctl) if cue.mix_ctl else tr('— nessun controllo —')} = {val}"
                    if cue.mix_action in ("mute", "unmute"):
                        from .mixers import mute_states, mute_summary
                        return f"{who}: {mute_summary(mute_states(cue))}"
                    what = None
                    if cue.mix_action == "duck":
                        what = tr("{0} ⇣ ducking −{1:.1f} dB", fmt_db(float(cue.mix_level)), float(cue.mix_duck_db or 0))
                    if what is None:
                        what = fmt_db(float(cue.mix_level)) + (tr(" in {0:.1f} s", float(cue.mix_fade)) if cue.mix_fade else "")
                    from .mixers import parse_numbers
                    nums = parse_numbers(cue.mix_channels) or []
                    nm = mm.channel_name(cue.mix_target, cue.mix_kind, nums[0]) if mm and len(nums) == 1 else ""
                    return (f"{who}: {KIND_SHORT.get(cue.mix_kind, cue.mix_kind)} {cue.mix_channels}"
                            + (f" «{nm}»" if nm else "") + f" {what}")
                if cue.type == "projector":
                    pm = getattr(self.ctrl, "projectors", None)
                    conf = pm.find(cue.proj_target) if pm else None
                    from .projectors import ACTIONS
                    act = ACTIONS.get(cue.proj_action, cue.proj_action)
                    drv = pm.registry.get(conf.get("driver")) if conf is not None else None
                    if drv is not None:
                        acts = dict(drv.actions())
                        act = acts.get(cue.proj_action) or tr("⚠ {0} (non supportata)", act)
                    elif conf is not None:
                        act = tr("⚠ driver «{0}» mancante", conf.get('driver'))
                    who = conf.get("name") if conf else tr("— nessun proiettore —")
                    extra = ""
                    if cue.proj_action == "input" or cue.proj_action == "raw":
                        extra = f" {cue.proj_value}"
                    elif cue.proj_action in ("zoom", "focus", "shift_h", "shift_v"):
                        extra = f" {'+' if int(cue.proj_dir) >= 0 else '−'}{cue.proj_steps}"
                    return f"⌖ {who}: {act}{extra}"
                if cue.type == "osc":
                    fade = ""
                    if float(cue.osc_fade or 0) > 0:
                        from .engine import osc_fade_index_for
                        if osc_fade_index_for(cue, self.show.settings) is not None:
                            fade = " · " + tr("fade {0:g} s", float(cue.osc_fade))
                    if cue.osc_device:
                        from .osc_profiles import describe
                        dev = next((d for d in self.show.settings.get("osc_devices") or []
                                    if d.get("id") == cue.osc_device), None)
                        who = dev.get("name") if dev else tr("— dispositivo mancante —")
                        return f"{who}: {describe(dev.get('profile') if dev else '', cue.osc_cmd, cue.osc_params)}" + fade
                    return f"{cue.osc_host}:{cue.osc_port} {cue.osc_address} {cue.osc_args}".strip() + fade
                return ""
            if col == C_DELAY:
                return fmt_time(cue.delay) if cue.delay else ""
            if col == C_DUR:
                d = cue_duration(cue, self.loader)
                if d is None:
                    return "…" if cue.file else ""
                return fmt_time(d) if d else ""
            if col == C_TRIG:
                return TRIGGER_SHORT.get(cue.trigger, cue.trigger)
            if col in (C_STATE, C_PFL):
                return ""
        if role in (Qt.FontRole, Qt.ForegroundRole) and self.show.cue_disabled(cue, self.show.current):
            # disabilitata (lei, il suo gruppo o il PANEL): testo grigio e barrato
            if role == Qt.ForegroundRole:
                return QColor(125, 125, 132)
            f = QFont()
            f.setStrikeOut(True)
            f.setBold((cue.type == "group" and col in (C_TYPE, C_NAME)) or col in (C_PLAYHEAD, C_NUM))
            return f
        if role == Qt.FontRole and cue.type == "group" and col in (C_TYPE, C_NAME):
            f = QFont()
            f.setBold(True)
            return f
        if role == Qt.ToolTipRole and col == C_PLAYHEAD and cue.trigger == "trigger":
            return tr("Solo trigger: il GO non la avvia (parte con MIDI, OSC, scorciatoia, cue Comando o clic nel GRID)")
        if role == Qt.ToolTipRole and cue.type == "group" and col in (C_TYPE, C_NAME):
            return tr("Clic sulla colonna «Tipo» (o Ctrl+E): espandi / compatta il gruppo")
        if role == Qt.FontRole and col in (C_PLAYHEAD, C_NUM):
            f = QFont()
            f.setBold(True)
            return f
        if role == Qt.ForegroundRole:
            if col == C_PLAYHEAD:
                return QColor(80, 220, 120) if idx.row() == self.ctrl.playhead else QColor(240, 190, 60)
            if col == C_TRIG and cue.trigger != "manual":
                return QColor(240, 190, 60)
            if col == C_TARGET and cue.is_media() and not cue.file:
                return QColor(230, 90, 90)
        if role == Qt.BackgroundRole and cue.id in self.hw_bad and self.ctrl.cue_state(cue.id) is None:
            return QColor(120, 28, 28)          # hardware diverso da quello del master
        if role == Qt.ToolTipRole and cue.id in self.hw_bad:
            return "⚠ " + self.hw_bad[cue.id]
        if role == Qt.BackgroundRole:
            st = self.ctrl.cue_state(cue.id)
            if cue.type == "group" and st is None and idx.row() != self.ctrl.playhead:
                return QColor(52, 44, 78)        # riga del gruppo
            if st is not None and not isinstance(st, float):
                return row_color(self.show, "active")
            if isinstance(st, float):
                return row_color(self.show, "wait")
            if idx.row() == self.ctrl.playhead:
                return row_color(self.show, "ready")   # cue in standby (prossimo GO)
            if cue.color:                   # colore scelto dall'utente (anche casella del GRID)
                c = QColor(cue.color)
                c.setAlpha(110 if col == C_NUM else 60)
                return c
        if role == Qt.TextAlignmentRole and col in (C_DELAY, C_DUR):
            return int(Qt.AlignRight | Qt.AlignVCenter)
        if role == Qt.ToolTipRole and col == C_PFL and cue.type in PFL_TYPES:
            g = pfl_inherited(self.show, cue)
            return (tr("Preascolto acceso: la cue suona solo in cuffia · clic per spegnere") if cue.pfl else
                    tr("In preascolto tramite il gruppo «{0}»", g.label()) if g else
                    tr("Clic: manda la cue al preascolto (solo in cuffia)")) + \
                (tr(" — vale per tutte le cue del gruppo") if cue.type == "group" else "")
        if role == Qt.ToolTipRole and col == C_TARGET and cue.file:
            return cue.file
        if role == Qt.ToolTipRole and cue.notes:
            return cue.notes
        return None

    def setData(self, idx, value, role=Qt.EditRole):
        if role != Qt.EditRole or not idx.isValid():
            return False
        cue = self.show.cues[idx.row()]
        if idx.column() == C_NUM:
            cue.number = str(value).strip()
        elif idx.column() == C_NAME:
            cue.name = str(value)
        else:
            return False
        self.show.dirty = True
        self.dataChanged.emit(idx, idx)
        self.edited.emit()
        return True

    def flags(self, idx):
        base = Qt.ItemIsEnabled | Qt.ItemIsDropEnabled
        if not idx.isValid():
            return base
        f = base | Qt.ItemIsSelectable | Qt.ItemIsDragEnabled
        link = getattr(self.show.cues[idx.row()], "is_link", False) if idx.row() < len(self.show.cues) else False
        if idx.column() in (C_NUM, C_NAME) and not link:        # i collegamenti non si modificano
            f |= Qt.ItemIsEditable
        return f

    def refresh(self, rows=None, cols=None):
        n = len(self.show.cues)
        if n == 0:
            return
        self.dataChanged.emit(self.index(0, 0), self.index(n - 1, len(COLS) - 1))

    def refresh_state(self):
        n = len(self.show.cues)
        if n:
            self.dataChanged.emit(self.index(0, C_STATE), self.index(n - 1, C_STATE))

    # ---------------------------------------------------- drag & drop
    def supportedDropActions(self):
        return Qt.MoveAction | Qt.CopyAction

    def supportedDragActions(self):
        return Qt.MoveAction | Qt.CopyAction

    def mimeTypes(self):
        return [ROW_MIME, CUES_MIME, "text/uri-list"]

    def mimeData(self, indexes):
        rows = sorted({i.row() for i in indexes})
        md = QMimeData()
        md.setData(ROW_MIME, json.dumps(rows).encode())
        cues = self.show.cues
        md.setData(CUES_MIME, json.dumps({"list": self.show.current.id,
                                          "ids": [cues[r].id for r in rows if 0 <= r < len(cues)]}).encode())
        return md

    def canDropMimeData(self, data, action, row, col, parent):
        return data.hasFormat(ROW_MIME) or data.hasUrls()

    def dropMimeData(self, data, action, row, col, parent):
        if data.hasFormat(CUES_MIME):
            info = json.loads(bytes(data.data(CUES_MIME)).decode())
            if info.get("list") != self.show.current.id:
                # cue trascinate da un'altra lista (il tab è stato aperto tenendole sopra)
                if row < 0:
                    row = parent.row() if parent.isValid() else len(self.show.cues)
                self.cuesDropped.emit(list(info.get("ids") or []), int(row), action == Qt.CopyAction)
                return False
        if row < 0:
            row = parent.row() if parent.isValid() else len(self.show.cues)
            cues = self.show.cues
            if parent.isValid() and 0 <= row < len(cues) and cues[row].type == "group":
                # rilasciate SOPRA la riga di un gruppo: entrano nel gruppo, in fondo
                from .groups import block_end
                row = block_end(cues, row)
        if data.hasFormat(ROW_MIME):
            rows = json.loads(bytes(data.data(ROW_MIME)).decode())
            if action == Qt.CopyAction:              # Ctrl + trascina = duplica
                self.rowsCopied.emit(rows, row)
            else:
                self.rowsMoved.emit(rows, row)
            return False  # gestito da noi: la vista non deve rimuovere righe
        if data.hasUrls():
            paths = [u.toLocalFile() for u in data.urls() if u.isLocalFile()]
            if paths:
                self.filesDropped.emit(paths, row)
            return False
        return False


def _marker_bar_data(ctrl, cue, inst):
    """(asse, marcatori, posizione) per una cue in riproduzione, oppure None se non ha una timeline."""
    from .markers import cue_axis, cue_marks, display_pos
    if cue.type not in ("audio", "video", "image", "pdf"):
        return None
    dur = ctrl.loader.duration(cue.file) if cue.file and cue.type not in ("image", "pdf") else 0
    if cue.type == "video" and not dur:
        dur = getattr(inst, "file_dur", 0)
    ax = cue_axis(cue, dur)
    if ax is None:
        return None
    t = inst.cue_time() if hasattr(inst, "cue_time") else inst.elapsed
    return ax, cue_marks(cue, ax), display_pos(ax, t)


def _bar_text(inst):
    tot = inst.total()
    if tot:
        return f"{fmt_time(inst.elapsed)} / -{fmt_time(max(0.0, tot - inst.elapsed))}"
    return f"{fmt_time(inst.elapsed)}  ∞"


class StateDelegate(QStyledItemDelegate):
    """Disegna l'avanzamento nella colonna 'Stato'."""

    def __init__(self, ctrl, show_fn, parent=None):
        super().__init__(parent)
        self.ctrl = ctrl
        self.show_fn = show_fn

    def paint(self, p, opt, idx):
        if opt.state & QStyle.State_Selected:
            p.fillRect(opt.rect, opt.palette.highlight())
        cue = self.show_fn().cues[idx.row()]
        st = self.ctrl.cue_state(cue.id)
        r = QRectF(opt.rect).adjusted(3, 4, -3, -4)
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        remote = getattr(self.ctrl, "remote_running", None) or {}
        if st is None and cue.id in remote:                  # istanza SLAVE: cue in esecuzione sul master
            p.setPen(QColor(110, 170, 255))
            p.drawText(r, Qt.AlignVCenter | Qt.AlignLeft, tr("▶ sul master {0}", fmt_time(remote[cue.id])))
        elif isinstance(st, float):
            p.setPen(QColor(240, 200, 80))
            p.drawText(r, Qt.AlignVCenter | Qt.AlignLeft, f"⧗ {fmt_time(st)}")
        elif st is not None and _marker_bar_data(self.ctrl, cue, st) is not None:
            from .markers import paint_bar
            ax, marks, pos = _marker_bar_data(self.ctrl, cue, st)
            paused = st.paused or self.ctrl.paused_all
            col = QColor(230, 170, 40) if paused else QColor(60, 200, 110)
            f = QFont(opt.font)
            f.setPointSizeF(max(7.0, f.pointSizeF() * 0.85))
            p.setFont(f)
            paint_bar(p, r, ax, marks, pos, col, ("⏸ " if paused else "") + _bar_text(st))
        elif st is not None:
            prog = st.progress()
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(40, 42, 50))
            p.drawRoundedRect(r, 3, 3)
            col = QColor(230, 170, 40) if (st.paused or self.ctrl.paused_all) else QColor(60, 200, 110)
            if prog is None:
                # durata infinita (loop): barra che pulsa
                p.setBrush(col.darker(160))
                p.drawRoundedRect(r, 3, 3)
                txt = f"{fmt_time(st.elapsed)}  ∞"
            else:
                rr = QRectF(r)
                rr.setWidth(r.width() * prog)
                p.setBrush(col)
                p.drawRoundedRect(rr, 3, 3)
                tot = st.total() or 0
                txt = f"{fmt_time(st.elapsed)} / -{fmt_time(max(0.0, tot - st.elapsed))}"
                if hasattr(st, "status_text"):
                    txt = st.status_text()
            p.setPen(QColor(255, 255, 255))
            f = QFont(opt.font)
            f.setPointSizeF(max(7.0, f.pointSizeF() * 0.85))
            p.setFont(f)
            p.drawText(r, Qt.AlignCenter, ("⏸ " if st.paused or self.ctrl.paused_all else "") + txt)
        if st is not None and not isinstance(st, float):
            from .ui_duckicon import paint_duck
            paint_duck(p, r, st, self.ctrl)
        p.restore()

    def helpEvent(self, event, view, opt, idx):
        cue = self.show_fn().cues[idx.row()]
        st = self.ctrl.cue_state(cue.id)
        if st is not None and not isinstance(st, float):
            data = _marker_bar_data(self.ctrl, cue, st)
            if data:
                from PySide6.QtWidgets import QToolTip
                from .markers import marks_tooltip
                ax, marks, pos = data
                r = opt.rect.adjusted(3, 4, -3, -4)
                t = (event.pos().x() - r.left()) / max(1, r.width()) * ax.length
                txt = marks_tooltip(marks, ax, t, r.width())
                if txt:
                    QToolTip.showText(event.globalPos(), txt, view)
                    return True
        return super().helpEvent(event, view, opt, idx)


# sfondo delle righe delle liste cue secondo lo stato (show settings["list_colors"], si cambiano in
# Modifica › Colori delle liste cue…): in esecuzione, pronta per il GO (playhead), in attesa del pre-wait
ROW_COLORS = {"active": "#1e462d", "ready": "#20344e", "wait": "#463c19"}
ROW_COLOR_LABELS = {"active": tr("Cue attive (in esecuzione)"), "ready": tr("Cue pronta per partire (prossimo GO)"),
                    "wait": tr("Cue in attesa (pre-wait)")}


def row_color(show, key):
    cols = (getattr(show, "settings", None) or {}).get("list_colors") or {}
    c = QColor(str(cols.get(key) or ROW_COLORS[key]))
    return c if c.isValid() else QColor(ROW_COLORS[key])


LIST_COLORS = [QColor(70, 110, 170), QColor(150, 90, 170), QColor(40, 140, 140), QColor(180, 110, 50),
               QColor(160, 70, 100), QColor(90, 140, 60), QColor(120, 100, 70), QColor(70, 90, 150)]


def list_color(index):
    """Colore di una lista: MAIN = blu, poi un colore per PANEL."""
    return LIST_COLORS[index % len(LIST_COLORS)]


def _paint_cue_meter(p, area, inst, ctrl):
    """Piccolo vumeter verticale dell'audio della cue (1 barra mono, 2 per stereo/multicanale)."""
    voice = getattr(inst, "voice", None)
    lv = getattr(voice, "meter", None)
    if voice is None or lv is None or not len(lv) or voice.done:
        return
    vals = [float(lv[0])] if len(lv) == 1 else [float(max(lv[0::2])), float(max(lv[1::2]))]
    if voice.paused or ctrl.paused_all:
        vals = [0.0] * len(vals)
    n = len(vals)
    w = (area.width() - (n - 1)) / n
    import math
    for i, a in enumerate(vals):
        col = QRectF(area.left() + i * (w + 1), area.top(), w, area.height())
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(20, 21, 26))
        p.drawRect(col)
        db = 20 * math.log10(a) if a > 1e-6 else -90.0
        frac = max(0.0, min(1.0, (db + 60.0) / 60.0))        # scala −60…0 dBFS
        if frac <= 0:
            continue
        h = col.height() * frac
        fill = QRectF(col.left(), col.bottom() - h, col.width(), h)
        c = QColor(220, 60, 50) if db > -1.0 else QColor(230, 190, 60) if db > -9.0 else QColor(70, 200, 110)
        p.setBrush(c)
        p.drawRect(fill)


class ActivePanel(QWidget):
    """Elenco grafico delle cue in esecuzione/in attesa con avanzamento e tasto stop."""
    stopRequested = Signal(str)
    pauseRequested = Signal(str)
    showCueRequested = Signal(str)      # clic sull'etichetta della lista: mostra la cue nella sua lista

    ROW_H = 50
    SCALES = (0.7, 1.0, 1.4, 2.0)                # dimensione delle righe: compatta, normale, grande, enorme
    MEDIA_TYPES = ("audio", "video", "image", "pdf", "live", "text", "clock")

    def __init__(self, ctrl, parent=None):
        super().__init__(parent)
        self.ctrl = ctrl
        self.rows = []
        self.setMinimumHeight(120)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.update)
        self.timer.start(50)
        self.setMouseTracking(True)
        self.bars = []
        self.scale = 1.0            # dimensione delle righe
        self.hide_groups = False    # filtro: niente gruppi (si vedono le loro cue)
        self._scrub = None          # trascinamento del cursore: {cid, bar, ax, t, was_paused}
        self.only_media = False     # filtro: solo audio, video, immagini, PDF e testi

    def set_view(self, scale=None, hide_groups=None, only_media=None):
        if scale is not None:
            self.scale = max(0.5, min(3.0, float(scale)))
        if hide_groups is not None:
            self.hide_groups = bool(hide_groups)
        if only_media is not None:
            self.only_media = bool(only_media)
        self.update()

    def _keep(self, cue):
        if self.hide_groups and cue.type == "group":
            return False
        if self.only_media and cue.type not in self.MEDIA_TYPES:
            return False
        return True

    def _items(self):
        items = []
        for cue, rem in self.ctrl.waiting():
            if self._keep(cue):
                items.append(("wait", cue, rem))
        for inst in self.ctrl.instances.values():
            if self._keep(inst.cue):
                items.append(("run", inst.cue, inst))
        return items

    def paintEvent(self, e):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(26, 27, 32))
        p.setRenderHint(QPainter.Antialiasing)
        items = self._items()
        self.rows = []
        self.bars = []
        self.badges = []
        self.labels = []                 # nomi come disegnati (con i puntini se troppo lunghi)
        s = self.scale
        p.scale(s, s)                     # tutto in coordinate «normali», ingrandite o ridotte
        W = self.width() / s
        if not items:
            p.setPen(QColor(120, 120, 130))
            p.drawText(QRectF(0, 0, W, self.height() / s), Qt.AlignCenter, tr("Nessuna cue attiva"))
            self.setMinimumHeight(120)
            p.end()
            return
        y = 4
        f = QFont(self.font())
        fb = QFont(f)
        fb.setBold(True)
        for kind, cue, x in items:
            r = QRectF(4, y, W - 8, self.ROW_H - 6)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(38, 40, 48))
            p.drawRoundedRect(r, 5, 5)
            p.setFont(fb)
            tx = r.left() + 8
            show = self.ctrl.show
            lst, _ = show.list_of(cue.id) if hasattr(show, "list_of") else (None, -1)
            # spazio per il nome: a destra c'è il tempo; al nome restano almeno alcuni caratteri
            data = _marker_bar_data(self.ctrl, cue, x) if kind != "wait" else None
            right_txt = (("⏸ " if (x.paused or self.ctrl.paused_all) else "") + _bar_text(x)) if data is not None else ""
            p.setFont(f)
            rw = p.fontMetrics().horizontalAdvance(right_txt) + 12 if right_txt else 0
            p.setFont(fb)
            name_end = min(r.right() - 72, r.left() + 8 + r.width() - 92 - rw)
            min_name = p.fontMetrics().horizontalAdvance(f"{TYPE_ICONS.get(cue.type, '')}  {cue.number or 'X'}…") + 4
            if lst is not None and len(show.lists) > 1:
                # etichetta della lista (MAIN / nome del PANEL): si accorcia lei se lo spazio non basta al nome
                fs = QFont(fb)
                fs.setPointSizeF(max(6.0, fb.pointSizeF() * 0.85))
                p.setFont(fs)
                room = name_end - tx - 6 - min_name - 12
                name = p.fontMetrics().elidedText(lst.name if len(lst.name) <= 16 else lst.name[:15] + "…",
                                                  Qt.ElideRight, int(max(0, room)))
                tw = p.fontMetrics().horizontalAdvance(name) + 12
                badge = QRectF(tx, r.top() + 3, tw, 16)
                p.setPen(Qt.NoPen)
                p.setBrush(list_color(show.lists.index(lst)))
                p.drawRoundedRect(badge, 3, 3)
                p.setPen(QColor(255, 255, 255))
                p.drawText(badge, Qt.AlignCenter, name)
                self.badges.append((badge, cue.id, lst.name))
                tx += tw + 6
                p.setFont(fb)
            p.setPen(QColor(235, 235, 240))
            # nome della cue con i puntini: non deve coprire il tempo scritto a destra sulla stessa riga
            tr_ = QRectF(tx, r.top() + 2, max(0.0, name_end - tx), 18)
            shown = p.fontMetrics().elidedText(f"{TYPE_ICONS.get(cue.type, '')}  {cue.label()}", Qt.ElideRight,
                                               int(max(0, tr_.width())))
            p.drawText(tr_, Qt.AlignLeft | Qt.AlignVCenter, shown)
            self.labels.append(shown)
            bar = QRectF(r.left() + 8, r.top() + 22, r.width() - 92, 18)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(55, 57, 66))
            p.drawRoundedRect(bar, 3, 3)
            p.setFont(f)
            if kind == "wait":
                p.setPen(QColor(240, 200, 80))
                p.drawText(bar, Qt.AlignCenter, tr("in attesa  ⧗ {0}", fmt_time(x)))
                sb = QRectF(r.right() - 34, r.top() + 8, 28, 26)
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(170, 50, 50))
                p.drawRoundedRect(sb, 4, 4)
                p.setPen(QColor(255, 255, 255))
                p.drawText(sb, Qt.AlignCenter, "■")
                self.rows.append((None, sb, cue.id))
            else:
                inst = x
                prog = inst.progress()
                paused = inst.paused or self.ctrl.paused_all
                col = QColor(230, 170, 40) if paused else QColor(60, 200, 110)
                if data is not None:
                    from .markers import paint_bar
                    ax, marks, pos = data
                    sc = self._scrub
                    if sc is not None and sc["cid"] == cue.id:
                        pos = sc["t"]                 # trascinamento in corso: il cursore segue il mouse
                    paint_bar(p, bar, ax, marks, pos, col)
                    if sc is not None and sc["cid"] == cue.id:
                        p.setPen(QPen(QColor(255, 255, 255), 2))
                        xx = bar.left() + bar.width() * min(1.0, pos / max(1e-6, ax.length))
                        p.drawLine(QPointF(xx, bar.top() - 3), QPointF(xx, bar.bottom() + 3))
                    self.bars.append((bar, ax, marks, cue.id))
                    p.setPen(QColor(200, 200, 210))
                    if sc is not None and sc["cid"] == cue.id:
                        right_txt = self._scrub_text(sc)
                    p.drawText(QRectF(r.left() + 8, r.top() + 2, r.width() - 92, 18),
                               Qt.AlignRight | Qt.AlignVCenter, right_txt)
                elif prog is not None:
                    bb = QRectF(bar)
                    bb.setWidth(bar.width() * prog)
                    p.setBrush(col)
                    p.drawRoundedRect(bb, 3, 3)
                    rem = max(0.0, (inst.total() or 0) - inst.elapsed)
                    txt = f"-{fmt_time(rem)}"
                else:
                    p.setBrush(col.darker(170))
                    p.drawRoundedRect(bar, 3, 3)
                    txt = "∞"
                if data is None:
                    if hasattr(inst, "status_text"):
                        txt = inst.status_text()
                    p.setPen(QColor(255, 255, 255))
                    p.drawText(bar, Qt.AlignCenter, f"{fmt_time(inst.elapsed)}   {txt}")
                from .ui_duckicon import paint_duck, paint_pfl
                paint_duck(p, bar, inst, self.ctrl)
                paint_pfl(p, bar, inst)
                _paint_cue_meter(p, QRectF(bar.right() + 4, r.top() + 6, 10, r.height() - 12), inst, self.ctrl)
                # pulsanti pausa / stop
                pb = QRectF(r.right() - 66, r.top() + 8, 28, 26)
                sb = QRectF(r.right() - 34, r.top() + 8, 28, 26)
                p.setBrush(QColor(80, 80, 92))
                p.setPen(Qt.NoPen)
                p.drawRoundedRect(pb, 4, 4)
                p.setBrush(QColor(170, 50, 50))
                p.drawRoundedRect(sb, 4, 4)
                p.setPen(QColor(255, 255, 255))
                p.drawText(pb, Qt.AlignCenter, "▶" if paused else "❚❚")
                p.drawText(sb, Qt.AlignCenter, "■")
                self.rows.append((pb, sb, cue.id))
            y += self.ROW_H
        self.setMinimumHeight(max(120, int((y + 4) * s)))
        p.end()

    def mouseMoveEvent(self, e):
        from PySide6.QtWidgets import QToolTip
        from .markers import marks_tooltip
        pos = e.position() / self.scale
        for badge, _cid, name in getattr(self, "badges", []):
            if badge.contains(pos):
                QToolTip.showText(e.globalPosition().toPoint(), tr("Lista «{0}» · clic per mostrarla", name), self)
                return
        sc = self._scrub
        if sc is not None:
            sc["t"] = self._bar_time(sc["bar"], sc["ax"], pos.x())
            QToolTip.showText(e.globalPosition().toPoint(), self._scrub_text(sc), self)
            self.update()
            return
        on_bar = any(b[0].adjusted(0, -3, 0, 3).contains(pos) for b in getattr(self, "bars", []))
        self.setCursor(Qt.SizeHorCursor if on_bar else Qt.ArrowCursor)
        for bar, ax, marks, _cid in getattr(self, "bars", []):
            if bar.adjusted(0, -3, 0, 3).contains(pos):
                txt = marks_tooltip(marks, ax, (pos.x() - bar.left()) / max(1, bar.width()) * ax.length,
                                    bar.width())
                if txt:
                    QToolTip.showText(e.globalPosition().toPoint(), txt, self)
                    return
        QToolTip.hideText()

    @staticmethod
    def _scrub_text(sc):
        """Tempo scelto trascinando: della cue e assoluto del file («⇥ 01:23.4 · file 01:33.4»)."""
        from .markers import cue_to_file
        from .ui_markers import fmt_hms
        ft = cue_to_file(sc["ax"], sc["t"])
        return "⇥ " + fmt_time(sc["t"]) + (tr(" · file {0}", fmt_hms(ft[0])) if ft is not None else "")

    @staticmethod
    def _bar_time(bar, ax, x):
        """Tempo della cue corrispondente alla posizione x sulla barra."""
        return max(0.0, min(1.0, (x - bar.left()) / max(1.0, bar.width()))) * ax.length

    def mouseReleaseEvent(self, e):
        """Fine del trascinamento: la cue riprende dal punto scelto (resta in pausa se lo era già)."""
        sc, self._scrub = self._scrub, None
        if sc is None:
            return super().mouseReleaseEvent(e)
        cue = self.ctrl.show.by_id(sc["cid"]) if hasattr(self.ctrl.show, "by_id") else None
        inst = self.ctrl.instances.get(sc["cid"])
        if cue is not None and inst is not None and not inst.done:
            self.ctrl.restart_from(cue, sc["t"])
            if sc["was_paused"]:
                self.ctrl.pause_cue(sc["cid"], True)
        self.update()

    def mousePressEvent(self, e):
        pos = e.position() / self.scale
        if e.button() == Qt.LeftButton:
            for bar, ax, _marks, cid in getattr(self, "bars", []):
                inst = self.ctrl.instances.get(cid)
                if bar.adjusted(0, -3, 0, 3).contains(pos) and inst is not None and not inst.done \
                        and not getattr(inst, "_closing", False):
                    # trascinamento del cursore: la cue si sospende finché non si rilascia
                    self._scrub = {"cid": cid, "bar": QRectF(bar), "ax": ax, "was_paused": bool(inst.paused),
                                   "t": self._bar_time(bar, ax, pos.x())}
                    if not inst.paused:
                        self.ctrl.pause_cue(cid, True)
                    self.update()
                    return
        for badge, cid, _name in getattr(self, "badges", []):
            if badge.contains(pos):
                self.showCueRequested.emit(cid)
                return
        for pb, sb, cid in self.rows:
            if sb.contains(pos):
                self.stopRequested.emit(cid)
                return
            if pb is not None and pb.contains(pos):
                self.pauseRequested.emit(cid)
                return
