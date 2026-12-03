"""Anteprima della correzione dell'immagine di un gruppo (Ispettore › gruppo › Video / Immagine).

Mostra l'uscita come la disegna Cuevivo (le cue in esecuzione, con la correzione del gruppo) e, sopra, il «quadro»
del gruppo: il rettangolo dello schermo portato dove la correzione lo mette (dimensione, posizione, rotazione,
prospettiva), con il ritaglio tratteggiato. Trascina dentro = sposta, trascina un angolo = prospettiva, rotella =
dimensione (Maiusc+rotella = rotazione), Ctrl+trascina sul perimetro = ritaglio."""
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
                           "Ctrl+trascina sul perimetro = ritaglio · rotella = dimensione · Maiusc+rotella = "
                           "rotazione"))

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

    # ---- ritaglio (Ctrl+trascina sul perimetro)
    def _frame_t(self):
        """Dal quadro del gruppo (0..w, 0..h) al widget: correzione del gruppo, poi quella a 4 angoli."""
        ox, oy, w, h = self._area()
        return group_transform(self.state_fn(), w, h, self.comp.out_size) * self._screen()

    def _crop_rect(self):
        """Rettangolo che resta dopo il ritaglio, nelle coordinate del quadro (tutto il quadro se non ritaglia)."""
        ox, oy, w, h = self._area()
        r = group_clip(self.state_fn(), w, h, self.comp.out_size)
        return r if r is not None else QRectF(0, 0, w, h)

    def _crop_edges_at(self, pos, tol=8.0):
        """Lati del ritaglio vicini al punto (nel widget): sottoinsieme di "l", "t", "r", "b"."""
        t = self._frame_t()
        r = self._crop_rect()
        tl, tr_, br, bl = (t.map(p) for p in (r.topLeft(), r.topRight(), r.bottomRight(), r.bottomLeft()))
        edges = {"t": (tl, tr_), "r": (tr_, br), "b": (bl, br), "l": (tl, bl)}

        def dist(p, a, b):
            ax, ay, bx, by = a.x(), a.y(), b.x(), b.y()
            dx, dy = bx - ax, by - ay
            L = dx * dx + dy * dy
            u = 0.0 if L <= 0 else max(0.0, min(1.0, ((p.x() - ax) * dx + (p.y() - ay) * dy) / L))
            qx, qy = ax + u * dx - p.x(), ay + u * dy - p.y()
            return (qx * qx + qy * qy) ** 0.5
        return {k for k, (a, b) in edges.items() if dist(pos, a, b) <= tol}

    def _apply_crop(self, edges, pos):
        """Sposta i lati del ritaglio al punto del mouse (coordinate del quadro → px d'uscita)."""
        inv, ok = self._frame_t().inverted()
        if not ok:
            return
        q = inv.map(pos)
        ox, oy, w, h = self._area()
        ow, oh = self.comp.out_size
        kx, ky = ow / max(1.0, w), oh / max(1.0, h)
        c = self.cue
        x, y = max(0.0, min(w, q.x())) * kx, max(0.0, min(h, q.y())) * ky     # px d'uscita dal bordo sx / alto
        cl, ct, cr, cb = (float(getattr(c, k, 0) or 0) for k in ("crop_l", "crop_t", "crop_r", "crop_b"))
        if "l" in edges:
            c.crop_l = int(round(max(0.0, min(x, ow - cr - 4))))
        if "r" in edges:
            c.crop_r = int(round(max(0.0, min(ow - x, ow - cl - 4))))
        if "t" in edges:
            c.crop_t = int(round(max(0.0, min(y, oh - cb - 4))))
        if "b" in edges:
            c.crop_b = int(round(max(0.0, min(oh - y, oh - ct - 4))))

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
        c = self.cue
        if e.modifiers() & Qt.ControlModifier:          # Ctrl: ritaglio dal perimetro
            edges = self._crop_edges_at(pos)
            if edges:
                self.drag = ("crop", pos, edges)
                self.update()
            return
        i = self._corner_at(pos)
        if i is not None:
            self.drag = (i, pos, [list(x) for x in (c.warp or [[0, 0]] * 4)])
        elif self._quad().containsPoint(pos, Qt.OddEvenFill):
            self.drag = ("move", pos, (float(c.off_x or 0), float(c.off_y or 0)))
        self.update()

    def mouseMoveEvent(self, e):
        if not self.drag:
            if e.modifiers() & Qt.ControlModifier:
                ed = self._crop_edges_at(e.position())
                self.setCursor(Qt.SizeFDiagCursor if len(ed) >= 2 else Qt.SizeHorCursor if ed & {"l", "r"} else
                               Qt.SizeVerCursor if ed else Qt.ArrowCursor)
                return
            q = self._quad()
            self.setCursor(Qt.CrossCursor if self._corner_at(e.position()) is not None else
                           Qt.SizeAllCursor if q.containsPoint(e.position(), Qt.OddEvenFill) else Qt.ArrowCursor)
            return
        kind, start, orig = self.drag
        if kind == "crop":
            self._apply_crop(orig, e.position())
            self.changed.emit()
            self.update()
            return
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
