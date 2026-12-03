"""Anteprima della correzione dell'immagine di un gruppo (Ispettore › gruppo › Video / Immagine).

Mostra l'uscita come la disegna Cuevivo (le cue in esecuzione, con la correzione del gruppo) e, sopra, il «quadro»
del gruppo: il rettangolo dello schermo portato dove la correzione lo mette (dimensione, posizione, rotazione,
prospettiva), con il ritaglio tratteggiato. Trascina dentro = sposta, trascina un angolo = prospettiva, rotella =
dimensione (Maiusc+rotella = rotazione)."""
from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QWidget

from .i18n import tr
from .video_output import corner_transform, group_clip, group_quad, group_transform, render, warp_factors

HANDLE = 9


class GroupFrameView(QWidget):
    changed = Signal()

    def __init__(self, cue, comp, parent=None):
        super().__init__(parent)
        self.cue = cue                      # il gruppo (si modifica direttamente la cue)
        self.comp = comp
        self.state_fn = lambda: cue         # valori in uso (vista dell'istanza, con i «Cambia preset»)
        self.drag = None
        self.setMinimumSize(240, 140)
        self.setMouseTracking(True)
        from PySide6.QtCore import QTimer
        self._timer = QTimer(self)                 # segue le cue in esecuzione e i «Cambia preset»
        self._timer.timeout.connect(lambda: self.update() if self.isVisible() else None)
        self._timer.start(100)
        self.setToolTip(tr("Quadro del gruppo: trascina dentro = sposta · trascina un angolo = prospettiva · "
                           "rotella = dimensione · Maiusc+rotella = rotazione"))

    # ---- geometria
    def _area(self):
        ow, oh = self.comp.out_size
        W, H = self.width() - 16, self.height() - 16
        s = min(W / max(1, ow), H / max(1, oh))
        w, h = ow * s, oh * s
        return (self.width() - w) / 2.0, (self.height() - h) / 2.0, w, h

    def _screen(self):
        """Trasformazione dal quadro (coordinate 0..w, 0..h) al widget, con la correzione a 4 angoli."""
        ox, oy, w, h = self._area()
        return corner_transform(w, h, self.comp.corners, ox, oy)

    def _quad(self):
        ox, oy, w, h = self._area()
        q = group_quad(self.state_fn(), w, h, self.comp.out_size)
        t = self._screen()
        return QPolygonF([t.map(q.at(i)) for i in range(4)])

    # ---- disegno
    def paintEvent(self, _e):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(24, 24, 28))
        ox, oy, w, h = self._area()
        p.fillRect(QRectF(ox, oy, w, h), QColor(0, 0, 0))
        render(p, self.comp, w, h, ox, oy, output=False)
        p.setRenderHint(QPainter.Antialiasing)
        g = self.state_fn()
        clip = group_clip(g, w, h, self.comp.out_size)
        if clip is not None:            # ritaglio: tratteggiato dentro il quadro
            t = group_transform(g, w, h, self.comp.out_size) * self._screen()
            p.setPen(QPen(QColor(255, 210, 60), 1, Qt.DashLine))
            p.setBrush(Qt.NoBrush)
            p.drawPolygon(t.map(QPolygonF(clip)))
        q = self._quad()
        p.setPen(QPen(QColor(0, 220, 255), 1.6))
        p.setBrush(Qt.NoBrush)
        p.drawPolygon(q)
        for i in range(4):
            p.setBrush(QBrush(QColor(255, 80, 60) if self.drag and self.drag[0] == i else QColor(0, 220, 255)))
            p.drawEllipse(q.at(i), HANDLE / 2 + 1, HANDLE / 2 + 1)
        p.setPen(QColor(150, 150, 160))
        p.drawText(QRectF(6, 4, self.width() - 12, 16), Qt.AlignLeft,
                   tr("Uscita · quadro del gruppo"))
        p.end()

    # ---- mouse
    def _corner_at(self, pos):
        q = self._quad()
        for i in range(4):
            if (q.at(i) - pos).manhattanLength() <= HANDLE + 3:
                return i
        return None

    def mousePressEvent(self, e):
        if e.button() != Qt.LeftButton:
            return
        pos = e.position()
        i = self._corner_at(pos)
        c = self.cue
        if i is not None:
            self.drag = (i, pos, [list(x) for x in (c.warp or [[0, 0]] * 4)])
        elif self._quad().containsPoint(pos, Qt.OddEvenFill):
            self.drag = ("move", pos, (float(c.off_x or 0), float(c.off_y or 0)))
        self.update()

    def mouseMoveEvent(self, e):
        if not self.drag:
            q = self._quad()
            self.setCursor(Qt.CrossCursor if self._corner_at(e.position()) is not None else
                           Qt.SizeAllCursor if q.containsPoint(e.position(), Qt.OddEvenFill) else Qt.ArrowCursor)
            return
        kind, start, orig = self.drag
        ox, oy, w, h = self._area()
        ow, oh = self.comp.out_size
        d = e.position() - start
        px, py = d.x() * ow / max(1.0, w), d.y() * oh / max(1.0, h)      # in px d'uscita
        c = self.cue
        if kind == "move":
            c.off_x = int(round(orig[0] + px))
            c.off_y = int(round(orig[1] + py))
        else:
            fx, fy = warp_factors(c)                                      # alla dimensione 100%
            wp = [list(x) for x in orig]
            while len(wp) < 4:
                wp.append([0, 0])
            wp[kind] = [int(round(orig[kind][0] + px / fx)), int(round(orig[kind][1] + py / fy))]
            c.warp = wp
        self.changed.emit()
        self.update()

    def mouseReleaseEvent(self, _e):
        self.drag = None
        self.update()

    def wheelEvent(self, e):
        steps = e.angleDelta().y() / 120.0
        if not steps:
            return
        c = self.cue
        if e.modifiers() & Qt.ShiftModifier:
            c.rotation = round(float(c.rotation or 0) + steps, 1)
        else:
            c.scale = round(max(1.0, min(1000.0, float(c.scale or 100) * (1.05 ** steps))), 1)
        self.changed.emit()
        self.update()
        e.accept()
