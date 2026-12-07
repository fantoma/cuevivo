"""Editor delle maschere vettoriali (scheda «Maschera» delle cue video, immagine e PDF).

A sinistra l'elenco delle forme e i loro valori, a destra l'anteprima: l'immagine (ritagliata) se la maschera la
segue, il quadro dell'uscita se è ferma sullo schermo. Sull'anteprima: clic = sceglie la forma, trascina
l'interno = sposta, quadratini = dimensione (Maiusc = dal centro), pallino in alto = rotazione (Maiusc = a passi
di 15°); poligono: trascina i punti, Ctrl+clic = aggiunge un punto, doppio clic su un punto = lo toglie.
Ogni modifica arriva subito all'uscita.
"""
import copy
import logging
import math
import os

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QTransform
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog, QFormLayout, QGridLayout, QHBoxLayout, QLabel, QListWidget,
    QMenu, QPushButton, QScrollArea, QSplitter, QToolButton, QVBoxLayout, QWidget,
)

from . import masks
from .i18n import tr
from .video_output import (
    FrameRef, Layer, as_qimage, corner_transform, group_active, group_transform, groups_transform, layer_geometry, layer_groups, render,
)

log = logging.getLogger(__name__)

KIND_LABELS = {
    "rect": tr("Rettangolo"), "rrect": tr("Rettangolo arrotondato"), "ellipse": tr("Ellisse"),
    "poly": tr("Poligono"), "lgrad": tr("Sfumatura lineare"), "rgrad": tr("Sfumatura radiale"),
    "png": tr("Immagine PNG"),
}
OP_LABELS = {
    "add": tr("Aggiungi"), "sub": tr("Sottrai"), "inter": tr("Interseca"), "xor": tr("Escludi"),
    "max": tr("Più chiaro"), "min": tr("Più scuro"),
}
OP_TIPS = {
    "add": tr("Somma i grigi a quanto disegnato prima (bianco = si vede)"),
    "sub": tr("Toglie i grigi della forma da quanto disegnato prima (fa un buco)"),
    "inter": tr("Resta solo dove si sovrappone a quanto disegnato prima"),
    "xor": tr("Si vede dove c'è una sola delle due (le parti sovrapposte si annullano)"),
    "max": tr("Il più chiaro dei due"),
    "min": tr("Il più scuro dei due"),
}
SPACE_LABELS = {"image": tr("Segue l'immagine"), "screen": tr("Ferma sullo schermo")}
GROUP_SPACE_LABELS = {"image": tr("Segue il gruppo"), "screen": tr("Ferma sullo schermo")}
HANDLE = 6


def _rot(v, deg):
    a = math.radians(deg)
    c, s = math.cos(a), math.sin(a)
    return QPointF(v.x() * c - v.y() * s, v.x() * s + v.y() * c)


class MaskCanvas(QWidget):
    """Anteprima con le forme: si scelgono e si modificano con il mouse."""
    changed = Signal()          # forma modificata (trascinamento)
    selected = Signal(int)

    def __init__(self, panel, parent=None):
        super().__init__(parent)
        self.panel = panel
        self.drag = None
        self.setMinimumSize(240, 140)
        self.setMouseTracking(True)
        self.timer = QTimer(self)                # fotogrammi dal vivo (cue in riproduzione)
        self.timer.timeout.connect(lambda: self.update() if self.isVisible() else None)
        self.timer.start(100)

    # ------------------------------------------------ geometria
    def area(self):
        """(ox, oy, w, h) del riferimento nel widget: proporzioni dell'immagine ritagliata o dell'uscita."""
        rw, rh = self.panel.ref_size()
        ar = rw / rh if rh else 16 / 9
        m = 12
        W, H = max(10, self.width() - 2 * m), max(10, self.height() - 2 * m)
        if W / H > ar:
            w, h = H * ar, H
        else:
            w, h = W, W / ar
        return (self.width() - w) / 2, (self.height() - h) / 2, w, h

    def view_t(self):
        """Dal riferimento (0..w, 0..h) al widget: nello spazio dello schermo con i gruppi e i 4 angoli."""
        ox, oy, w, h = self.area()
        p = self.panel
        if p.group:
            # gruppo: i gruppi che lo contengono e gli angoli; «segue il gruppo» = prima anche la sua correzione
            t = groups_transform(p.outer_groups(), w, h, p.comp.out_size) \
                * corner_transform(w, h, p.comp.corners, ox, oy)
            if p.space() != "screen":
                t = group_transform(p.state(), w, h, p.comp.out_size) * t
            return t, w, h
        if p.space() == "screen":
            lay = p.layer()
            groups = layer_groups(lay) if lay is not None else []
            t = corner_transform(w, h, p.comp.corners, ox, oy)
            return (groups_transform(groups, w, h, p.comp.out_size) * t if groups else t), w, h
        return QTransform.fromTranslate(ox, oy), w, h

    def _box(self, s, w, h):
        """Riquadro (non ruotato), centro e rotazione della forma in px del riferimento."""
        r = QRectF(float(s.get("x", 0)) * w, float(s.get("y", 0)) * h, float(s.get("w", 0)) * w,
                   float(s.get("h", 0)) * h)
        return r, r.center(), float(s.get("rot", 0) or 0)

    def handles(self, s, w, h):
        """[(tipo, punto nel riferimento, dati)]: punti del poligono, quadratini e rotazione."""
        if s.get("kind") == "poly":
            return [("pt", QPointF(float(x) * w, float(y) * h), i) for i, (x, y) in enumerate(s.get("pts") or [])]
        r, c, rot = self._box(s, w, h)
        out = []
        for sx in (-1, 0, 1):
            for sy in (-1, 0, 1):
                if sx == 0 and sy == 0:
                    continue
                local = QPointF(sx * r.width() / 2, sy * r.height() / 2)
                out.append(("size", c + _rot(local, rot), (sx, sy)))
        top = QPointF(0, -r.height() / 2 - 24 * self._k())
        out.append(("rot", c + _rot(top, rot), None))
        return out

    def _k(self):
        """px del riferimento per px dello schermo (le maniglie restano della stessa grandezza)."""
        t, w, h = self.view_t()
        a = t.map(QPointF(0, 0))
        b = t.map(QPointF(w, 0))
        d = math.hypot(b.x() - a.x(), b.y() - a.y())
        return w / d if d > 1e-6 else 1.0

    # ------------------------------------------------ disegno
    def paintEvent(self, _e):
        p = QPainter(self)
        try:
            self._paint(p)
        except Exception as ex:  # noqa: BLE001 - l'anteprima non deve mai lasciare il painter aperto
            log.warning("anteprima maschera: %s", ex)
        finally:
            p.end()

    def _paint(self, p):
        p.fillRect(self.rect(), QColor(20, 21, 26))
        pan = self.panel
        ox, oy, w, h = self.area()
        t, _, _ = self.view_t()
        if pan.group:
            # gruppo: l'uscita com'è (cue in esecuzione e fermo della cue in modifica); senza: la maschera in grigi
            p.fillRect(QRectF(ox, oy, w, h), Qt.black)
            p.save()
            p.setClipRect(QRectF(ox, oy, w, h))
            if pan.comp.layers:
                render(p, pan.comp, w, h, ox, oy, output=False)
            else:
                p.setTransform(t, True)
                self._mask_only(p, QRectF(0, 0, w, h))
            p.restore()
            if pan.space() != "screen":                 # il quadro del gruppo
                p.setPen(QPen(QColor(0, 220, 255, 150), 1, Qt.DashLine))
                p.setBrush(Qt.NoBrush)
                p.drawPolygon(t.map(QRectF(0, 0, w, h)))
        elif pan.space() == "screen":
            p.fillRect(QRectF(ox, oy, w, h), Qt.black)
            lay = pan.layer()
            if lay is not None:
                others = [ly for k, ly in pan.comp.layers.items() if k != pan.cue.id and not str(k).startswith("__")]
                layers = sorted(others + [lay], key=lambda ly: (ly.z, ly.order))
                p.save()
                p.setClipRect(QRectF(ox, oy, w, h))
                render(p, pan.comp, w, h, ox, oy, layers=layers)
                p.restore()
            else:
                self._mask_only(p, QRectF(ox, oy, w, h))
        else:
            img = pan.ref_image()
            box = QRectF(ox, oy, w, h)
            self._checker(p, box)
            if img is not None:
                p.setOpacity(0.22)                          # la parte nascosta si intuisce
                p.drawImage(box, img)
                p.setOpacity(1.0)
                st = pan.state()
                shown = masks.apply_mask(img, masks.mask_image(st, img.width(), img.height(), pan.ref_size()[0])) \
                    if masks.has_mask(st) else img
                p.drawImage(box, shown)
            else:
                self._mask_only(p, box)
        # contorni delle forme e maniglie della forma scelta
        p.setRenderHint(QPainter.Antialiasing)
        shapes = pan.shapes()
        sel = pan.current()
        for i, s in enumerate(shapes):
            poly = t.map(masks.shape_outline(s, w, h))
            col = QColor(255, 200, 60) if i == sel else QColor(80, 200, 255, 170)
            p.setPen(QPen(col, 1.6 if i == sel else 1.0, Qt.SolidLine if i == sel else Qt.DashLine))
            p.setBrush(Qt.NoBrush)
            p.drawPolygon(poly)
        if 0 <= sel < len(shapes) and not pan.locked():
            s = shapes[sel]
            hs = self.handles(s, w, h)
            if s.get("kind") != "poly":
                r, c, _rot_ = self._box(s, w, h)
                top = [x for x in hs if x[0] == "rot"][0][1]
                edge = [x for x in hs if x[0] == "size" and x[2] == (0, -1)][0][1]
                p.setPen(QPen(QColor(255, 200, 60), 1))
                p.drawLine(t.map(edge), t.map(top))
            for kind, pt, _d in hs:
                q = t.map(pt)
                p.setPen(QPen(Qt.black, 1))
                p.setBrush(QColor(255, 90, 60) if kind == "rot" else QColor(255, 200, 60))
                if kind == "size":
                    p.drawRect(QRectF(q.x() - HANDLE / 2 - 1, q.y() - HANDLE / 2 - 1, HANDLE + 2, HANDLE + 2))
                else:
                    p.drawEllipse(q, HANDLE / 2 + 1.5, HANDLE / 2 + 1.5)
        msg = pan.locked()
        if msg:
            p.setPen(QColor(255, 200, 120))
            p.drawText(QRectF(8, 4, self.width() - 16, 40), Qt.AlignLeft | Qt.TextWordWrap, msg)

    def _checker(self, p, box):
        p.fillRect(box, QColor(40, 40, 46))
        s = 12
        c = QColor(56, 56, 64)
        y = 0
        while y < box.height():
            x = (int(y / s) % 2) * s
            while x < box.width():
                p.fillRect(QRectF(box.x() + x, box.y() + y, min(s, box.width() - x), min(s, box.height() - y)), c)
                x += 2 * s
            y += s

    def _mask_only(self, p, box):
        """Senza fotogramma: la maschera stessa in grigi."""
        st = self.panel.state()
        if not masks.has_mask(st):
            p.setPen(QColor(140, 140, 150))
            p.drawText(box, Qt.AlignCenter, tr("Nessuna cue del gruppo in uscita") if self.panel.group
                       else tr("Nessun fotogramma"))
            return
        w, h = max(1, int(box.width())), max(1, int(box.height()))
        rw = self.panel.ref_size()[0]
        a = masks.render_array(st.mask, bool(getattr(st, "mask_invert", False)), w, h, rw)
        im = QImage(np.ascontiguousarray(a).data, w, h, w, QImage.Format_Grayscale8).copy()
        p.drawImage(box, im)

    # ------------------------------------------------ mouse
    def _ref_point(self, pos):
        t, w, h = self.view_t()
        inv, ok = t.inverted()
        return (inv.map(pos) if ok else pos), w, h

    def _hit_handle(self, pos):
        pan = self.panel
        sel = pan.current()
        shapes = pan.shapes()
        if not (0 <= sel < len(shapes)):
            return None
        t, w, h = self.view_t()
        for kind, pt, d in self.handles(shapes[sel], w, h):
            q = t.map(pt)
            if (q.x() - pos.x()) ** 2 + (q.y() - pos.y()) ** 2 <= (HANDLE + 4) ** 2:
                return kind, d
        return None

    def _hit_shape(self, rp, w, h):
        shapes = self.panel.shapes()
        sel = self.panel.current()
        order = ([sel] if 0 <= sel < len(shapes) else []) + list(reversed(range(len(shapes))))
        for i in order:
            if masks.shape_outline(shapes[i], w, h).containsPoint(rp, Qt.OddEvenFill):
                return i
        return -1

    def mousePressEvent(self, e):
        if e.button() != Qt.LeftButton or self.panel.locked():
            return
        pos = e.position()
        rp, w, h = self._ref_point(pos)
        shapes = self.panel.shapes()
        hit = self._hit_handle(pos)
        if hit is not None:
            i = self.panel.current()
            self.drag = (hit[0], hit[1], copy.deepcopy(shapes[i]), rp, i)
            return
        sel = self.panel.current()
        if (e.modifiers() & Qt.ControlModifier) and 0 <= sel < len(shapes) and shapes[sel].get("kind") == "poly":
            self._add_point(shapes[sel], rp, w, h)
            self.changed.emit()
            self.update()
            return
        i = self._hit_shape(rp, w, h)
        if i >= 0:
            if i != sel:
                self.selected.emit(i)
            self.drag = ("move", None, copy.deepcopy(shapes[i]), rp, i)
        self.update()

    def _add_point(self, s, rp, w, h):
        """Ctrl+clic: nuovo punto sul lato più vicino."""
        pts = s.get("pts") or []
        best, at = None, len(pts)
        for i in range(len(pts)):
            a = QPointF(pts[i][0] * w, pts[i][1] * h)
            b = QPointF(pts[(i + 1) % len(pts)][0] * w, pts[(i + 1) % len(pts)][1] * h)
            ab = b - a
            ln = ab.x() ** 2 + ab.y() ** 2
            f = 0.0 if ln <= 1e-9 else max(0.0, min(1.0, ((rp.x() - a.x()) * ab.x() + (rp.y() - a.y()) * ab.y()) / ln))
            q = a + ab * f
            d = (q.x() - rp.x()) ** 2 + (q.y() - rp.y()) ** 2
            if best is None or d < best:
                best, at = d, i + 1
        pts.insert(at, [rp.x() / w, rp.y() / h])
        s["pts"] = pts

    def mouseMoveEvent(self, e):
        if self.drag is None:
            hit = self._hit_handle(e.position())
            self.setCursor(Qt.CrossCursor if hit is not None else Qt.ArrowCursor)
            return
        kind, data, s0, p0, i = self.drag
        shapes = self.panel.shapes()
        if not (0 <= i < len(shapes)):
            self.drag = None
            return
        s = shapes[i]
        rp, w, h = self._ref_point(e.position())
        shift = bool(e.modifiers() & Qt.ShiftModifier)
        if kind == "move":
            dx, dy = (rp.x() - p0.x()) / w, (rp.y() - p0.y()) / h
            if s.get("kind") == "poly":
                s["pts"] = [[x + dx, y + dy] for x, y in s0.get("pts") or []]
            else:
                s["x"], s["y"] = s0["x"] + dx, s0["y"] + dy
        elif kind == "pt":
            s["pts"][data] = [rp.x() / w, rp.y() / h]
        elif kind == "rot":
            r, c, _ = self._box(s0, w, h)
            ang = math.degrees(math.atan2(rp.y() - c.y(), rp.x() - c.x())) + 90.0
            if shift:
                ang = round(ang / 15.0) * 15.0
            s["rot"] = round(((ang + 180.0) % 360.0) - 180.0, 2)
        elif kind == "size":
            self._resize(s, s0, data, rp, w, h, shift)
        self.changed.emit()
        self.update()

    def _resize(self, s, s0, d, rp, w, h, from_center):
        sx, sy = d
        r, c, rot = self._box(s0, w, h)
        v = _rot(rp - c, -rot)                       # mouse nel riferimento della forma (centro, non ruotato)
        nw, nh = r.width(), r.height()
        if from_center:
            if sx:
                nw = max(2.0, abs(v.x()) * 2)
            if sy:
                nh = max(2.0, abs(v.y()) * 2)
            nc = c
        else:
            # lato (o angolo) opposto fermo
            ax, ay = -sx * r.width() / 2, -sy * r.height() / 2
            if sx:
                nw = max(2.0, (v.x() - ax) * sx)
            if sy:
                nh = max(2.0, (v.y() - ay) * sy)
            mid = QPointF(ax + sx * nw / 2 if sx else 0.0, ay + sy * nh / 2 if sy else 0.0)
            nc = c + _rot(mid, rot)
        s["w"], s["h"] = nw / w, nh / h
        s["x"], s["y"] = (nc.x() - nw / 2) / w, (nc.y() - nh / 2) / h

    def mouseReleaseEvent(self, _e):
        if self.drag is not None:
            self.drag = None
            self.panel.drag_done()

    def mouseDoubleClickEvent(self, e):
        if self.panel.locked():
            return
        hit = self._hit_handle(e.position())
        shapes = self.panel.shapes()
        sel = self.panel.current()
        if hit is not None and hit[0] == "pt" and len(shapes[sel].get("pts") or []) > 3:
            del shapes[sel]["pts"][hit[1]]
            self.drag = None
            self.changed.emit()
            self.panel.drag_done()
            self.update()


class MaskPanel(QWidget):
    """Scheda «Maschera»: elenco delle forme, valori della forma scelta e anteprima dal vivo."""
    changed = Signal()

    def __init__(self, cue, comp, still_fn, state_fn=None, locked_fn=None, parent=None, group=False):
        super().__init__(parent)
        self.group = group                           # maschera di un gruppo (vale per tutte le sue cue)
        self.cue = cue
        self.comp = comp
        self.still_fn = still_fn                     # -> fermo immagine a piena risoluzione (o None)
        self.state_fn = state_fn or (lambda: cue)    # stato al tempo del cursore (keyframe, marker)
        self.locked_fn = locked_fn or (lambda: None)
        self._sel = 0 if self.shapes() else -1
        self._loading = False
        h = QHBoxLayout(self)
        h.setContentsMargins(0, 0, 0, 0)
        split = QSplitter(Qt.Horizontal)
        split.setChildrenCollapsible(False)
        h.addWidget(split, 1)

        w = QWidget()
        v = QVBoxLayout(w)
        f = QFormLayout()
        self.space_cb = QComboBox()
        for k in masks.SPACES:
            self.space_cb.addItem((GROUP_SPACE_LABELS if group else SPACE_LABELS)[k], k)
        if group:
            self.space_cb.setToolTip(tr("Segue il gruppo: la maschera è nel quadro del gruppo e si sposta, ingrandisce "
                                        "e ruota con la sua correzione.\nFerma sullo schermo: la maschera resta ferma "
                                        "e il gruppo le passa sotto.\nVale per tutte le cue del gruppo, dopo le loro "
                                        "maschere."))
        else:
            self.space_cb.setToolTip(tr("Segue l'immagine: la maschera si sposta, ingrandisce e ruota con la cue "
                                        "(coordinate dell'immagine ritagliata).\nFerma sullo schermo: la maschera "
                                        "resta ferma sul quadro dell'uscita e l'immagine le passa sotto."))
        self.space_cb.currentIndexChanged.connect(self._space_changed)
        f.addRow(tr("Riferimento"), self.space_cb)
        self.invert_cb = QCheckBox(tr("Inverti la maschera"))
        self.invert_cb.toggled.connect(self._invert_changed)
        f.addRow("", self.invert_cb)
        v.addLayout(f)

        self.list = QListWidget()
        self.list.setMinimumHeight(64)
        self.list.setMaximumHeight(110)
        self.list.currentRowChanged.connect(self._row_changed)
        v.addWidget(self.list)
        bar = QHBoxLayout()
        self.add_btn = QToolButton()
        self.add_btn.setText(tr("+ Forma"))
        self.add_btn.setPopupMode(QToolButton.InstantPopup)
        menu = QMenu(self.add_btn)
        for k in masks.KINDS:
            menu.addAction(KIND_LABELS[k], lambda k=k: self.add_shape(k))
        self.add_btn.setMenu(menu)
        bar.addWidget(self.add_btn)
        for text, tip, fn in (("⧉", tr("Duplica la forma"), self._dup),
                              ("↑", tr("Sposta su (prima)"), lambda: self._move(-1)),
                              ("↓", tr("Sposta giù (dopo)"), lambda: self._move(1)),
                              ("✕", tr("Elimina la forma"), self._delete)):
            b = QToolButton()
            b.setText(text)
            b.setToolTip(tip)
            b.clicked.connect(lambda _c=False, fn=fn: fn())
            bar.addWidget(b)
        bar.addStretch(1)
        clear = QPushButton(tr("Togli la maschera"))
        clear.clicked.connect(self._clear)
        bar.addWidget(clear)
        v.addLayout(bar)

        # valori della forma scelta
        self.form_w = QWidget()
        g = QGridLayout(self.form_w)
        g.setContentsMargins(0, 4, 0, 0)
        self.fields = {}
        row = 0
        self.op_cb = QComboBox()
        for k in masks.OPS:
            self.op_cb.addItem(OP_LABELS[k], k)
            self.op_cb.setItemData(self.op_cb.count() - 1, OP_TIPS[k], Qt.ToolTipRole)
        self.op_cb.currentIndexChanged.connect(lambda _i: self._set("op", self.op_cb.currentData()))
        g.addWidget(QLabel(tr("Operazione")), row, 0)
        g.addWidget(self.op_cb, row, 1, 1, 3)
        row += 1

        def spin(key, lo, hi, dec, suffix, scale=1.0, step=1.0):
            sp = QDoubleSpinBox()
            sp.setRange(lo, hi)
            sp.setDecimals(dec)
            sp.setSingleStep(step)
            sp.setSuffix(suffix)
            sp.setKeyboardTracking(False)
            sp.valueChanged.connect(lambda val, key=key, scale=scale: self._set(key, val / scale))
            self.fields[key] = (sp, scale)
            return sp
        self.gray_l = QLabel(tr("Grigio"))
        self.gray2_l = QLabel(tr("Grigio 2"))
        g.addWidget(self.gray_l, row, 0)
        g.addWidget(spin("gray", 0, 100, 0, " %", 100.0, 5), row, 1)
        g.addWidget(self.gray2_l, row, 2)
        g.addWidget(spin("gray2", 0, 100, 0, " %", 100.0, 5), row, 3)
        row += 1
        g.addWidget(QLabel(tr("Sfuma bordi")), row, 0)
        g.addWidget(spin("feather", 0, 2000, 0, " px", 1.0, 5), row, 1)
        self.radius_l = QLabel(tr("Raggio angoli"))
        g.addWidget(self.radius_l, row, 2)
        g.addWidget(spin("radius", 0, 100, 0, " %", 100.0, 5), row, 3)
        row += 1
        for (a, la), (b, lb) in ((("x", "X"), ("y", "Y")), (("w", tr("Larghezza")), ("h", tr("Altezza")))):
            g.addWidget(QLabel(la), row, 0)
            g.addWidget(spin(a, -500, 500, 1, " %", 100.0), row, 1)
            g.addWidget(QLabel(lb), row, 2)
            g.addWidget(spin(b, -500, 500, 1, " %", 100.0), row, 3)
            row += 1
        g.addWidget(QLabel(tr("Rotazione")), row, 0)
        g.addWidget(spin("rot", -180, 180, 1, "°"), row, 1)
        row += 1
        self.png_l = QLabel(tr("File PNG"))
        self.png_lbl = QLabel()
        self.png_lbl.setStyleSheet("color:#aaa;")
        self.png_btn = QPushButton(tr("Scegli…"))
        self.png_btn.clicked.connect(self._pick_png)
        g.addWidget(self.png_l, row, 0)
        g.addWidget(self.png_lbl, row, 1, 1, 2)
        g.addWidget(self.png_btn, row, 3)
        self.fields["x"][0].setToolTip(tr("Posizioni e dimensioni in % del riferimento (immagine o schermo)"))
        self.fields["feather"][0].setToolTip(tr("Sfumatura dei bordi in px del riferimento (px dell'immagine o "
                                                "dell'uscita)"))
        self.fields["gray"][0].setToolTip(tr("Livello di grigio: 100% = bianco = si vede, 0% = nero = nascosto"))
        v.addWidget(self.form_w)
        hint = QLabel(tr("Anteprima: clic = sceglie la forma, trascina = sposta, quadratini = dimensione (Maiusc = dal "
                         "centro), pallino rosso = ruota (Maiusc = passi di 15°). Poligono: trascina i punti, "
                         "Ctrl+clic = aggiunge un punto, doppio clic = toglie il punto. Le modifiche arrivano subito "
                         "all'uscita, anche in riproduzione."))
        hint.setWordWrap(True)
        hint.setStyleSheet("color:#888; font-size:10px;")
        v.addWidget(hint)
        v.addStretch(1)
        sc = QScrollArea()
        sc.setWidgetResizable(True)
        sc.setFrameShape(QScrollArea.NoFrame)
        sc.setWidget(w)
        sc.setMinimumWidth(min(w.sizeHint().width() + 20, 300))
        split.addWidget(sc)

        self.canvas = MaskCanvas(self)
        self.canvas.changed.connect(self._canvas_changed)
        self.canvas.selected.connect(self._select)
        split.addWidget(self.canvas)
        split.setStretchFactor(0, 0)
        split.setStretchFactor(1, 1)
        split.setSizes([w.sizeHint().width() + 20, 600])
        self.reload()

    # ------------------------------------------------ dati
    def shapes(self):
        m = getattr(self.cue, "mask", None)
        if not isinstance(m, list):
            m = []
            self.cue.mask = m
        return m

    def state(self):
        st = self.state_fn()
        return st if st is not None else self.cue

    def locked(self):
        """Messaggio se al tempo del cursore vale un keyframe o un marker (sola visualizzazione)."""
        try:
            st = self.state_fn()
        except (RuntimeError, AttributeError):
            return None
        if st is None or st is self.cue or getattr(st, "mask", None) is self.cue.mask:
            return None
        return self.locked_fn()

    def space(self):
        return masks.mask_space(self.state())

    def current(self):
        return self._sel if 0 <= self._sel < len(self.shapes()) else -1

    def layer(self):
        """Layer della cue per l'anteprima sullo schermo: dal vivo se in riproduzione, altrimenti il fermo."""
        live = self.comp.layers.get(self.cue.id)
        limg = live.image if live is not None else None
        if limg is not None and not isinstance(limg, FrameRef):
            limg = as_qimage(limg)
        elif limg is not None and limg.src is None:      # fotogramma di un video (FrameRef) → QImage
            limg = as_qimage(limg)
        if limg is not None and not limg.isNull():      # ingresso dal vivo: resta FrameRef (miniature)
            lay = Layer(self.cue.id, live.z, 10 ** 9, live.fit, live.cue)
            lay.image, lay.opacity = limg, live.opacity
            lay.groups_fn = self.comp.group_resolver
            return lay
        img = self.still_fn()
        if img is None or img.isNull():
            return None
        st = self.state()
        lay = Layer(self.cue.id, int(self.cue.layer), 10 ** 9, st.fit, st)
        lay.image = img
        lay.opacity = float(st.opacity)
        lay.groups_fn = self.comp.group_resolver
        return lay

    def ref_image(self):
        """Immagine ritagliata (riferimento della maschera che segue l'immagine)."""
        lay = self.layer()
        if lay is None:
            return None
        src, _dst = layer_geometry(lay, lay.image, 100, 100, self.comp.out_size)
        img = lay.image
        if isinstance(img, FrameRef):                   # ingresso dal vivo: la miniatura, non il fotogramma intero
            th = getattr(img.src, "thumb", None) if img.src is not None else None
            if th is not None and not th.isNull() and img.width() > 0:
                kx, ky = th.width() / img.width(), th.height() / img.height()
                src = QRectF(src.x() * kx, src.y() * ky, src.width() * kx, src.height() * ky)
                img = th
            else:
                img = as_qimage(img)
        piece = img.copy(src.toAlignedRect())
        if piece.isNull():
            return None
        if max(piece.width(), piece.height()) > 1280:               # anteprima: basta più piccola
            piece = piece.scaled(1280, 1280, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        return piece

    def outer_groups(self):
        """Gruppi (con correzione) che contengono il gruppo, dal più interno."""
        fn = getattr(self.comp, "group_resolver", None)
        if fn is None:
            return []
        try:
            return [g for g in fn(self.cue) if group_active(g)]
        except Exception:  # noqa: BLE001 - solo anteprima
            return []

    def ref_size(self):
        if self.group or self.space() == "screen":
            return self.comp.out_size or (1920, 1080)
        lay = self.layer()
        if lay is not None:
            src, _dst = layer_geometry(lay, lay.image, 100, 100, self.comp.out_size)
            if src.width() > 0 and src.height() > 0:
                return src.width(), src.height()
        return 16, 9

    # ------------------------------------------------ interfaccia
    def reload(self):
        self._loading = True
        try:
            self.space_cb.setCurrentIndex(max(0, self.space_cb.findData(masks.mask_space(self.cue))))
            self.invert_cb.setChecked(bool(getattr(self.cue, "mask_invert", False)))
            self.list.clear()
            for i, s in enumerate(self.shapes()):
                self.list.addItem(self._label(i, s))
            if self.current() < 0 and self.shapes():
                self._sel = 0
            self.list.setCurrentRow(self.current())
        finally:
            self._loading = False
        self._load_fields()
        self.canvas.update()

    def _label(self, i, s):
        k = s.get("kind", "rect")
        name = KIND_LABELS.get(k, k)
        if k == "png" and s.get("file"):
            name += f" ({os.path.basename(s['file'])})"
        return f"{i + 1}. {name} · {OP_LABELS.get(s.get('op', 'add'), '')}"

    def _load_fields(self):
        i = self.current()
        self.form_w.setEnabled(i >= 0)
        if i < 0:
            return
        s = self.shapes()[i]
        k = s.get("kind")
        self._loading = True
        try:
            self.op_cb.setCurrentIndex(max(0, self.op_cb.findData(s.get("op", "add"))))
            for key, (sp, scale) in self.fields.items():
                default = 0.0 if key != "radius" else 0.25
                sp.blockSignals(True)
                sp.setValue(float(s.get(key, default) or 0) * scale)
                sp.blockSignals(False)
            grad = k in ("lgrad", "rgrad")
            for wdg in (self.gray2_l, self.fields["gray2"][0]):
                wdg.setVisible(grad)
            self.gray_l.setText(tr("Grigio 1") if grad else tr("Grigio"))
            for wdg in (self.radius_l, self.fields["radius"][0]):
                wdg.setVisible(k == "rrect")
            for key in ("x", "y", "w", "h", "rot"):
                self.fields[key][0].setEnabled(k != "poly")
            for wdg in (self.png_l, self.png_lbl, self.png_btn):
                wdg.setVisible(k == "png")
            self.png_lbl.setText(os.path.basename(s.get("file") or "") or tr("(nessuno)"))
        finally:
            self._loading = False

    def _refresh_fields_only(self):
        """Dopo un trascinamento: aggiorna i numeri senza ricostruire l'elenco."""
        i = self.current()
        if i < 0:
            return
        s = self.shapes()[i]
        for key, (sp, scale) in self.fields.items():
            if key in s:
                sp.blockSignals(True)
                sp.setValue(float(s.get(key) or 0) * scale)
                sp.blockSignals(False)

    def _emit(self):
        self.canvas.update()
        self.changed.emit()

    def _set(self, key, val):
        if self._loading or self.locked():
            return
        i = self.current()
        if i < 0:
            return
        s = self.shapes()[i]
        if s.get(key) == val:
            return
        s[key] = val
        if key == "op":
            self.list.item(i).setText(self._label(i, s))
        self._emit()

    def _space_changed(self, _i):
        if self._loading:
            return
        self.cue.mask_space = self.space_cb.currentData()
        self._emit()

    def _invert_changed(self, on):
        if self._loading:
            return
        self.cue.mask_invert = bool(on)
        self._emit()

    def _row_changed(self, row):
        if self._loading:
            return
        self._sel = row
        self._load_fields()
        self.canvas.update()

    def _select(self, i):
        self._sel = i
        self._loading = True
        self.list.setCurrentRow(i)
        self._loading = False
        self._load_fields()

    def _canvas_changed(self):
        self._refresh_fields_only()
        self.changed.emit()

    def drag_done(self):
        self._load_fields()

    def add_shape(self, kind):
        if self.locked():
            return
        s = masks.default_shape(kind)
        if kind == "png":
            path = self._ask_png()
            if not path:
                return
            s["file"] = path
        if self.shapes() and kind in ("rect", "rrect", "ellipse", "poly"):
            s["op"] = "add"
        self.shapes().append(s)
        self._sel = len(self.shapes()) - 1
        self.reload()
        self._emit()

    def _ask_png(self):
        path, _f = QFileDialog.getOpenFileName(self, tr("Immagine per la maschera"), "",
                                               tr("Immagini (*.png *.jpg *.jpeg *.bmp *.tif *.tiff)"))
        return path

    def _pick_png(self):
        i = self.current()
        if i < 0 or self.locked():
            return
        path = self._ask_png()
        if path:
            self.shapes()[i]["file"] = path
            self.reload()
            self._emit()

    def _dup(self):
        i = self.current()
        if i < 0 or self.locked():
            return
        s = copy.deepcopy(self.shapes()[i])
        if s.get("kind") == "poly":
            s["pts"] = [[x + 0.03, y + 0.03] for x, y in s.get("pts") or []]
        else:
            s["x"], s["y"] = float(s.get("x", 0)) + 0.03, float(s.get("y", 0)) + 0.03
        self.shapes().insert(i + 1, s)
        self._sel = i + 1
        self.reload()
        self._emit()

    def _move(self, d):
        i = self.current()
        j = i + d
        sh = self.shapes()
        if i < 0 or not (0 <= j < len(sh)) or self.locked():
            return
        sh[i], sh[j] = sh[j], sh[i]
        self._sel = j
        self.reload()
        self._emit()

    def _delete(self):
        i = self.current()
        if i < 0 or self.locked():
            return
        del self.shapes()[i]
        self._sel = min(i, len(self.shapes()) - 1)
        self.reload()
        self._emit()

    def _clear(self):
        if not self.shapes() or self.locked():
            return
        self.shapes().clear()
        self.cue.mask_invert = False
        self._sel = -1
        self.reload()
        self._emit()

    def refresh(self):
        self.canvas.update()
