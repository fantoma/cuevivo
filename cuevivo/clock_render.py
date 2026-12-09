"""Cue Orologio: disegno dell'orologio (digitale, analogico, conto alla rovescia, cronometro) in un'immagine grande
quanto l'uscita, trasparente fuori dall'area scelta (come i testi)."""
import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QImage, QPainter, QPainterPath, QPen

from .i18n import tr

CLOCK_MODES = ("digital", "analog", "countdown", "timer")
CLOCK_MODE_LABELS = {"digital": tr("Orologio digitale"), "analog": tr("Orologio analogico"),
                     "countdown": tr("Conto alla rovescia"), "timer": tr("Cronometro (timer)")}
CLOCK_END_LABELS = {"hold": tr("resta fermo e lampeggia"), "stop": tr("la cue finisce"),
                    "over": tr("continua a contare")}


def fmt_hms(sec, hours=False):
    """Secondi interi → «M:SS» / «MM:SS», «H:MM:SS» se servono le ore (o se chieste); negativo con «−»."""
    sec = int(sec)
    neg = sec < 0
    sec = abs(sec)
    h, rest = divmod(sec, 3600)
    m, s = divmod(rest, 60)
    txt = f"{h}:{m:02d}:{s:02d}" if (h or hours) else f"{m:02d}:{s:02d}"
    return ("−" + txt) if neg else txt


def counter_text(cue, value):
    """Testo del contatore: conto alla rovescia (secondi rimasti, arrotondati in su) o cronometro (passati)."""
    if cue.clock_mode == "countdown":
        rem = value
        shown = math.ceil(rem - 1e-6) if rem > 0 else -math.floor(-rem + 1e-6) if rem < 0 else 0
        big = float(cue.clock_cd_start or 0) >= 3600
        return fmt_hms(shown, hours=big)
    big = float(cue.clock_tm_max or 0) >= 3600
    return fmt_hms(math.floor(value + 1e-6), hours=big)


def _area(cue, W, H):
    x, y, w, h = (float(v) for v in (cue.clock_area or [35, 40, 30, 20]))
    return QRectF(W * x / 100.0, H * y / 100.0, max(1.0, W * w / 100.0), max(1.0, H * h / 100.0))


def _bg_color(cue):
    if not cue.clock_bg:
        return None
    c = QColor(cue.clock_bg)
    c.setAlphaF(max(0.0, min(1.0, float(cue.clock_bg_opacity or 0) / 100.0)))
    return c


def render_clock(cue, state, W, H):
    """state: {"text": str, "color": "#rrggbb", "visible": bool} per i contatori e l'orologio digitale,
    {"h", "m", "s"} per quello analogico."""
    W, H = max(16, int(W)), max(16, int(H))
    img = QImage(W, H, QImage.Format_ARGB32_Premultiplied)
    img.fill(Qt.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setRenderHint(QPainter.TextAntialiasing, True)
    r = _area(cue, W, H)
    try:
        if cue.clock_mode == "analog":
            _analog(p, cue, r, state)
        else:
            _digital(p, cue, r, state)
    finally:
        p.end()
    return img


def _digital(p, cue, r, state):
    bg = _bg_color(cue)
    if bg is not None and bg.alpha() > 0:
        rad = min(r.width(), r.height()) * 0.12
        p.setPen(Qt.NoPen)
        p.setBrush(bg)
        p.drawRoundedRect(r, rad, rad)
    text = state.get("text") or ""
    if not text or not state.get("visible", True):
        return
    pad = r.height() * 0.08
    inner = r.adjusted(pad, pad, -pad, -pad)
    # dimensione decisa su un testo di riferimento (cifre «8»): la scritta non cambia grandezza a ogni secondo
    ref = "".join("8" if ch.isdigit() else ch for ch in text)
    f = QFont(cue.clock_font or "Sans Serif")
    f.setBold(bool(cue.clock_bold))
    f.setPixelSize(100)
    fm = QFontMetricsF(f)
    wr = max(1.0, fm.horizontalAdvance(ref))
    hr = max(1.0, fm.ascent() + fm.descent() * 0.4)
    size = max(4.0, min(inner.width() / wr, inner.height() / hr) * 100.0)
    f.setPixelSize(int(size))
    p.setFont(f)
    p.setPen(QColor(state.get("color") or cue.clock_color or "#ffffff"))
    p.drawText(inner, Qt.AlignCenter, text)


def _analog(p, cue, r, state):
    d = min(r.width(), r.height())
    c = r.center()
    rad = d / 2.0 * 0.96
    col = QColor(state.get("color") or cue.clock_color or "#ffffff")
    bg = _bg_color(cue)
    if bg is not None and bg.alpha() > 0:
        p.setPen(Qt.NoPen)
        p.setBrush(bg)
        p.drawEllipse(c, rad, rad)
    if not state.get("visible", True):
        return
    p.setBrush(Qt.NoBrush)
    p.setPen(QPen(col, max(1.0, d * 0.012)))
    p.drawEllipse(c, rad, rad)
    for i in range(60):                                       # tacche: ore spesse, minuti sottili
        a = math.radians(i * 6)
        big = i % 5 == 0
        r0 = rad * (0.84 if big else 0.9)
        p.setPen(QPen(col, max(1.0, d * (0.022 if big else 0.007)), Qt.SolidLine, Qt.FlatCap))
        p.drawLine(QPointF(c.x() + r0 * math.sin(a), c.y() - r0 * math.cos(a)),
                   QPointF(c.x() + rad * 0.95 * math.sin(a), c.y() - rad * 0.95 * math.cos(a)))
    h, m, s = float(state.get("h", 0)), float(state.get("m", 0)), float(state.get("s", 0))

    def hand(angle, length, width, color, back=0.12):
        a = math.radians(angle)
        sx, sy = math.sin(a), -math.cos(a)
        path = QPainterPath()
        path.moveTo(c.x() - sx * rad * back, c.y() - sy * rad * back)
        path.lineTo(c.x() + sx * rad * length, c.y() + sy * rad * length)
        p.setPen(QPen(color, width, Qt.SolidLine, Qt.RoundCap))
        p.drawPath(path)
    hand((h % 12 + m / 60.0) * 30.0, 0.5, max(2.0, d * 0.045), col)
    hand((m + s / 60.0) * 6.0, 0.78, max(1.5, d * 0.03), col)
    if cue.clock_seconds:
        acc = QColor(cue.clock_accent or "#ff3b30")
        hand(s * 6.0, 0.86, max(1.0, d * 0.012), acc, back=0.2)
        p.setPen(Qt.NoPen)
        p.setBrush(acc)
        p.drawEllipse(c, d * 0.025, d * 0.025)
    else:
        p.setPen(Qt.NoPen)
        p.setBrush(col)
        p.drawEllipse(c, d * 0.03, d * 0.03)
