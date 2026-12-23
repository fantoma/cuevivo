"""Marcatori di una cue in un unico punto: IN/OUT, loop, fade, curva di volume, keyframe.

Due sistemi di riferimento:
- tempo del FILE (forma d'onda, timeline dei keyframe): ogni posizione del file compare una volta;
- tempo della CUE (barre di avanzamento): 0 = avvio, il loop è «srotolato» con le sue ripetizioni.
Le viste chiedono qui i marcatori e li disegnano con paint_bar() o con il proprio stile.
"""
from .i18n import tr
from dataclasses import dataclass, field

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen, QPolygonF

COLORS = {
    "in": QColor(60, 210, 110), "out": QColor(235, 70, 70), "loop": QColor(240, 190, 40),
    "fade": QColor(235, 235, 240), "visual": QColor(255, 170, 40), "audio": QColor(80, 200, 255),
    "curve": QColor(255, 140, 220), "user": QColor(80, 210, 245),
}
KIND_LABELS = {"in": "IN", "out": "OUT", "loop": "loop", "fade": "fade", "visual": tr("keyframe immagine"),
               "audio": tr("keyframe audio"), "curve": tr("punto curva volume"), "user": tr("marker")}


@dataclass
class Mark:
    t: float
    kind: str
    label: str = ""


@dataclass
class Axis:
    """Asse temporale di una cue. first = durata del primo passaggio (IN→OUT);
    total = durata in riproduzione (None = infinita); loop = (inizio, fine) nel tempo della cue."""
    offset: float = 0.0          # tempo del file all'avvio (IN)
    first: float = 0.0
    total: float = None
    loop: tuple = None
    loops: int = 0               # ripetizioni (0 = infinite)
    fade_in: float = 0.0
    fade_out: float = 0.0
    regions: list = field(default_factory=list)   # [(t0, t1)] regioni di loop nel tempo della cue

    @property
    def length(self):
        """Lunghezza dell'asse disegnato: la durata, o il primo passaggio se il loop è infinito."""
        return self.total if self.total else self.first


def marker_id(m):
    """Id stabile del marker (lo crea se manca: i marker degli show precedenti non l'hanno)."""
    if not m.get("id"):
        import uuid
        m["id"] = uuid.uuid4().hex[:10]
    return m["id"]


def marker_triggers(show):
    """[(cue, marker)] dei marker con una scorciatoia, un MIDI o un OSC che fa play da lì."""
    out = []
    for c in show.all_cues():
        if c.type not in ("audio", "video") or getattr(c, "is_link", False):
            continue
        for m in getattr(c, "markers", None) or []:
            if isinstance(m, dict) and (m.get("hotkey") or m.get("midi") or m.get("osc")):
                out.append((c, m))
    return out


PLAY_RANGE_DEFAULT = {"start_on": False, "start": 0.0, "start_unit": "s",
                      "stop_on": False, "stop": -10.0, "stop_unit": "s"}


def play_range(settings):
    """Start at / Stop at per tutte le cue (finestra delle cue attive), con i valori di serie per i campi che
    mancano. unit «s» = secondi, «%» = percentuale del tratto IN–OUT; un valore negativo conta dalla fine."""
    pr = dict(PLAY_RANGE_DEFAULT)
    pr.update({k: v for k, v in (settings.get("play_range") or {}).items() if k in PLAY_RANGE_DEFAULT})
    return pr


def play_range_point(value, unit, length):
    """Secondi dall'IN del punto Start/Stop: positivo dall'IN, negativo dall'OUT; in % del tratto IN–OUT."""
    v = float(value or 0)
    off = length * v / 100.0 if unit == "%" else v
    if v < 0:
        off = length + off
    return max(0.0, min(length, off))


def play_range_file_times(cue, duration, settings):
    """(tempo del file di Start o None, tempo del file di Stop o None) per una cue audio/video, relativi a IN e
    OUT; None se l'opzione è spenta o la cue non ha una timeline."""
    pr = play_range(settings)
    if cue.type not in ("audio", "video") or not (pr["start_on"] or pr["stop_on"]):
        return None, None
    dur = float(duration or 0)
    if dur <= 0:
        return None, None
    a = max(0.0, float(cue.start or 0))
    b = min(dur, float(cue.end) if cue.end and cue.end > 0 else dur)
    if b <= a:
        return None, None
    L = b - a
    st = a + play_range_point(pr["start"], pr["start_unit"], L) if pr["start_on"] else None
    sp = a + play_range_point(pr["stop"], pr["stop_unit"], L) if pr["stop_on"] else None
    return st, sp


def cue_axis(cue, duration):
    """duration = durata del file (audio/video), ignorata per le immagini."""
    if cue.type in ("audio", "video"):
        dur = float(duration or 0)
        if dur <= 0:
            return None
        s = max(0.0, float(cue.start or 0))
        e = float(cue.end) if cue.end and cue.end > 0 else dur
        e = min(e, dur)
        if e <= s:
            return None
        ax = Axis(offset=s, first=e - s, fade_in=float(cue.fade_in or 0), fade_out=float(cue.fade_out or 0))
        if cue.loop:
            ls = float(cue.loop_start) if cue.loop_start and cue.loop_start > 0 else s
            le = float(cue.loop_end) if cue.loop_end and cue.loop_end > 0 else e
            ls, le = max(s, min(ls, e)), max(s, min(le, e))
            if le - ls > 0.01:
                ax.loop = (ls - s, le - s)
                ax.loops = int(cue.loop_count or 0)
        if ax.loop:
            L = ax.loop[1] - ax.loop[0]
            if ax.loops > 0:
                ax.total = ax.first + (ax.loops - 1) * L
                ax.regions = [ax.loop] + [(ax.loop[1] + (k - 1) * L, ax.loop[1] + k * L)
                                          for k in range(1, ax.loops)]
            else:
                ax.total = None
                ax.regions = [ax.loop]
        else:
            ax.total = ax.first
        return ax
    if cue.type in ("image", "pdf"):
        d = float(cue.duration or 0)
        kf_last = max([float(p.get("t", 0)) for p in (cue.preset_points or [])] or [0])
        return Axis(offset=0.0, first=d if d > 0 else max(10.0, kf_last + 5), total=d if d > 0 else None,
                    fade_in=float(cue.fade_in or 0), fade_out=float(cue.fade_out or 0))
    return None


def file_to_cue_times(ax, ft):
    """Tempi della cue in cui viene suonata la posizione ft del file (più d'uno dentro un loop)."""
    t = ft - ax.offset
    if t < -1e-9 or t > ax.first + 1e-9:
        return []
    if not ax.loop:
        return [t]
    ls, le = ax.loop
    L = le - ls
    if t < ls:
        return [t]
    if t <= le:
        n = ax.loops if ax.loops > 0 else 1
        return [t + k * L for k in range(n)]
    if ax.loops > 0:
        return [t + (ax.loops - 1) * L]
    return []     # dopo un loop infinito non si arriva mai


def cue_to_file(ax, t):
    """(tempo del file, n. di ripetizione del loop o 0) per un tempo della cue; None se oltre la fine."""
    if t < 0:
        return None
    if not ax.loop or t <= ax.loop[1]:
        return (ax.offset + t, 0) if t <= ax.first + 1e-9 else None
    ls, le = ax.loop
    L = le - ls
    if ax.loops <= 0 or t < le + (ax.loops - 1) * L - 1e-9:
        k = int((t - le) // L) + 1
        return ax.offset + ls + ((t - le) % L), k
    rest = t - (ax.loops - 1) * L
    return (ax.offset + rest, 0) if rest <= ax.first + 1e-9 else None


def unrolled_regions(ax, upto):
    """Regioni di loop nel tempo della cue fino a «upto» (con loop infinito: le ripetizioni visibili)."""
    if not ax.loop:
        return []
    if ax.loops > 0:
        return list(ax.regions)
    ls, le = ax.loop
    L = le - ls
    out = [ax.loop]
    k = 1
    while le + (k - 1) * L < upto and k < 1000:
        out.append((le + (k - 1) * L, le + k * L))
        k += 1
    return out


def display_pos(ax, elapsed):
    """Posizione da mostrare sull'asse (con loop infinito il cursore resta dentro la regione di loop)."""
    if ax.total is None and ax.loop and elapsed > ax.loop[1]:
        ls, le = ax.loop
        return ls + ((elapsed - ls) % (le - ls))
    return min(elapsed, ax.length)


def cue_marks(cue, ax):
    """Marcatori nel tempo della cue, per le barre di avanzamento."""
    from . import keyframes as kf
    out = []
    if ax.fade_in > 0:
        out.append(Mark(min(ax.fade_in, ax.length), "fade", tr("fine fade in ({0:.1f} s)", ax.fade_in)))
    if ax.fade_out > 0 and ax.total:
        out.append(Mark(max(0.0, ax.total - ax.fade_out), "fade", tr("inizio fade out ({0:.1f} s)", ax.fade_out)))
    for i, (a, b) in enumerate(ax.regions):
        out.append(Mark(a, "loop", tr("inizio loop") + (tr(" (ripetizione {0})", i) if i else "")))
        out.append(Mark(b, "loop", tr("fine loop")))
    for ft, db in (cue.curve or []) if cue.type in ("audio", "video") else []:
        for t in file_to_cue_times(ax, float(ft)):
            out.append(Mark(t, "curve", tr("curva {0:+.1f} dB", float(db))))
    # marker dell'utente: pallini azzurri sul lato superiore della barra
    if cue.type in ("audio", "video"):
        for um in getattr(cue, "markers", None) or []:
            if not isinstance(um, dict):
                continue
            try:
                ft = float(um.get("t", 0))
            except (TypeError, ValueError):
                continue
            for t in file_to_cue_times(ax, ft):
                out.append(Mark(t, "user", f"{um.get('name') or 'M'} · {tr('marker')}"))
    for p in (cue.preset_points or []):
        try:
            t = float(p.get("t", 0))
        except (TypeError, ValueError, AttributeError):
            continue
        if t <= ax.length + 1e-6:
            out.append(Mark(t, p.get("kind", "visual"), f"{kf.KIND_LABELS.get(p.get('kind'), '')}: "
                                                        f"{kf.label(p.get('preset', ''))}"))
    return out


# ------------------------------------------------------------------ disegno

def diamond(p, x, y, d, color, hollow=False):
    p.setPen(QPen(QColor(0, 0, 0, 160), 0.8))
    p.setBrush(QColor(30, 30, 36) if hollow else color)
    if hollow:
        p.setPen(QPen(color, 1.2))
    p.drawPolygon(QPolygonF([QPointF(x, y - d), QPointF(x + d, y), QPointF(x, y + d), QPointF(x - d, y)]))


def paint_bar(p, rect, ax, marks, pos, fill, show_text=None):
    """Barra di avanzamento con tutti i marcatori. pos = tempo della cue da mostrare."""
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    L = max(1e-6, ax.length)

    def X(t):
        return rect.left() + max(0.0, min(1.0, t / L)) * rect.width()

    p.setPen(Qt.NoPen)
    p.setBrush(QColor(40, 42, 50))
    p.drawRoundedRect(rect, 3, 3)
    # regioni di loop
    for a, b in ax.regions:
        c = QColor(COLORS["loop"])
        c.setAlpha(55)
        p.fillRect(QRectF(X(a), rect.top(), max(1.0, X(b) - X(a)), rect.height()), c)
    # avanzamento
    x = X(pos)
    if x > rect.left():
        rr = QRectF(rect.left(), rect.top(), x - rect.left(), rect.height())
        p.setBrush(fill)
        p.drawRoundedRect(rr, 3, 3)
    # rampe dei fade: ombreggiato il volume «mancante», con la diagonale del fade
    h = rect.height()
    ramps = []
    if ax.fade_in > 0:
        ramps.append((X(0.0), X(ax.fade_in), True))
    if ax.fade_out > 0 and ax.total:
        ramps.append((X(ax.total - ax.fade_out), X(ax.total), False))
    for xa, xb, up in ramps:
        if up:
            poly = QPolygonF([QPointF(xa, rect.top()), QPointF(xb, rect.top()), QPointF(xa, rect.bottom())])
            line = (QPointF(xa, rect.bottom()), QPointF(xb, rect.top()))
        else:
            poly = QPolygonF([QPointF(xa, rect.top()), QPointF(xb, rect.top()), QPointF(xb, rect.bottom())])
            line = (QPointF(xa, rect.top()), QPointF(xb, rect.bottom()))
        c = QColor(0, 0, 0, 90)
        p.setPen(Qt.NoPen)
        p.setBrush(c)
        p.drawPolygon(poly)
        p.setPen(QPen(COLORS["fade"], 1))
        p.drawLine(*line)
    # testo (sotto ai marcatori, che restano tutti visibili)
    if show_text:
        tw = p.fontMetrics().horizontalAdvance(show_text) + 10
        plate = QRectF(rect.center().x() - tw / 2, rect.top() + 1, tw, rect.height() - 2)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(0, 0, 0, 120))
        p.drawRoundedRect(plate, 3, 3)
        p.setPen(QColor(255, 255, 255))
        p.drawText(plate, Qt.AlignCenter, show_text)
    # marcatori
    for m in marks:
        mx = X(m.t)
        col = COLORS.get(m.kind, QColor(200, 200, 200))
        if m.kind in ("loop", "fade"):
            p.setPen(QPen(col, 1.2, Qt.SolidLine if m.kind == "loop" else Qt.DashLine))
            p.drawLine(QPointF(mx, rect.top()), QPointF(mx, rect.bottom()))
        elif m.kind == "curve":
            p.setPen(Qt.NoPen)
            p.setBrush(col)
            p.drawEllipse(QPointF(mx, rect.bottom() - 2), 1.8, 1.8)
        elif m.kind in ("visual", "audio"):
            yy = rect.top() + (2.5 if m.kind == "visual" else h - 2.5)
            diamond(p, mx, yy, min(4.0, h / 3), col, hollow=m.label.endswith(": base"))
        elif m.kind == "user":
            p.setPen(QPen(QColor(0, 0, 0, 150), 0.8))
            p.setBrush(col)
            p.drawEllipse(QPointF(mx, rect.top() + 0.5), 2.6, 2.6)
    # cursore
    if pos > 0:
        p.setPen(QPen(QColor(255, 255, 255), 1.5))
        p.drawLine(QPointF(x, rect.top() - 1), QPointF(x, rect.bottom() + 1))
    if ax.total is None:
        p.setPen(COLORS["loop"])
        p.drawText(QRectF(rect.right() - 14, rect.top(), 13, h), Qt.AlignCenter, "∞")
    p.restore()


def marks_tooltip(marks, ax, t_hover, width_px):
    """Testo per il marcatore più vicino alla posizione (in tempo della cue) sotto il mouse."""
    tol = ax.length / max(1.0, width_px) * 5
    near = [m for m in marks if abs(m.t - t_hover) <= tol]
    from .media import fmt_time
    return "\n".join(f"{fmt_time(m.t)}  {m.label or KIND_LABELS.get(m.kind, m.kind)}" for m in near)


FADE_MODES = ("after", "before", "prev", "next")


def marker_window(markers, m, start, end):
    """(tempo di partenza dell'azione, durata del fade) nel file per il marker m.

    after  = il fade parte dal marker e dura «fade» secondi
    before = il fade finisce sul marker (parte «fade» secondi prima)
    prev   = dal marker precedente (o dall'IN) a questo
    next   = da questo marker al successivo (o all'OUT)"""
    t = float(m.get("t", 0))
    mode = m.get("fade_mode") or "after"
    dur = max(0.0, float(m.get("fade", 0) or 0))
    if (m.get("action") or "none") not in ("preset", "stop"):
        return t, 0.0
    if mode == "before":
        return max(float(start), t - dur), min(dur, max(0.0, t - float(start)))
    if mode == "prev":
        prev = max([float(x.get("t", 0)) for x in markers if x is not m and float(x.get("t", 0)) < t] or [float(start)])
        return prev, max(0.0, t - prev)
    if mode == "next":
        nxt = min([float(x.get("t", 0)) for x in markers if x is not m and float(x.get("t", 0)) > t] or [float(end)])
        return t, max(0.0, nxt - t)
    return t, dur


def find_marker(markers, key):
    """Marker per id (o, per i marker senza id, per nome)."""
    if not key:
        return None
    for m in markers:
        if isinstance(m, dict) and m.get("id") == key:
            return m
    return next((m for m in markers if isinstance(m, dict) and m.get("name") == key), None)


LOOP_BACK_MIN = 0.05     # s: un passo indietro più piccolo non è un giro del loop


def due_markers(items, prev, pos):
    """Azioni da eseguire passando dalla posizione prev alla pos del file (anche al giro del loop).
    items: [(tempo di partenza, durata, marker)]; restituisce [(marker, durata)] in ordine."""
    out = []
    if pos < prev and prev - pos < LOOP_BACK_MIN:
        # appena indietro (es. dopo «vai al marker» l'audio di una scheda vera non è ancora andato avanti):
        # non è un giro del loop, nessun marker
        return out
    for t, dur, m in items or ():
        if pos >= prev:
            if prev < t <= pos:
                out.append((t, m, dur))
        elif t > prev or t <= pos:       # il loop è ripartito
            out.append((t if t > prev else t + 1e9, m, dur))
    return [(m, dur) for _t, m, dur in sorted(out, key=lambda x: x[0])]
