"""Maschere vettoriali in scala di grigi per cue video, immagine e PDF.

Una maschera è un elenco di forme (cue.mask), disegnate in ordine e combinate con un'operazione:
- forme: rettangolo («rect»), rettangolo arrotondato («rrect»), ellisse («ellipse»), poligono («poly»), sfumatura
  lineare («lgrad»), sfumatura radiale («rgrad»), immagine PNG in scala di grigi («png»);
- ogni forma ha un livello di grigio (bianco = si vede, nero = nascosto), una sfumatura dei bordi in px e
  un'operazione con quanto disegnato prima: Aggiungi, Sottrai, Interseca, Escludi, Più chiaro, Più scuro
  (operazioni semplici: costano solo quando la maschera cambia, mai a ogni fotogramma);
- coordinate in proporzione (0..1) del riferimento: l'immagine (ritagliata) se la maschera la segue
  («mask_space» = «image»), il quadro dell'uscita se è ferma sullo schermo («screen»). La sfumatura è in px del
  riferimento (px dell'immagine o px d'uscita);
- cue.mask_invert inverte il risultato.

La maschera si calcola solo quando cambia (cache) e si applica a ogni fotogramma come canale alfa: sull'uscita
classica con QPainter (DestinationIn), su GPU con MultiEffect di Qt Quick.
"""
import json
import math
import os
from collections import OrderedDict

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QLinearGradient, QPainter, QPolygonF, QRadialGradient, QTransform

KINDS = ("rect", "rrect", "ellipse", "poly", "lgrad", "rgrad", "png")
OPS = ("add", "sub", "inter", "xor", "max", "min")
SPACES = ("image", "screen")
MAX_SIDE = 1920                    # lato massimo della maschera calcolata (oltre si ingrandisce, morbida)


def default_shape(kind):
    s = {"kind": kind, "x": 0.25, "y": 0.25, "w": 0.5, "h": 0.5, "rot": 0.0, "gray": 1.0, "feather": 0.0,
         "op": "add"}
    if kind == "rrect":
        s["radius"] = 0.25
    elif kind == "poly":
        s["pts"] = [[0.5, 0.2], [0.8, 0.75], [0.2, 0.75]]
    elif kind in ("lgrad", "rgrad"):
        s.update({"x": 0.0, "y": 0.0, "w": 1.0, "h": 1.0, "gray2": 0.0})
        if kind == "rgrad":
            s.update({"x": 0.15, "y": 0.1, "w": 0.7, "h": 0.8})
    elif kind == "png":
        s.update({"x": 0.0, "y": 0.0, "w": 1.0, "h": 1.0, "file": ""})
    return s


def file_shapes(d):
    """Forme PNG (con un file) di una cue in forma di dict: la sua maschera e quelle dei suoi preset visivi.
    Servono a salvataggio (percorso relativo), bundle e cluster, come il file della cue."""
    lists = [d.get("mask")]
    pres = d.get("presets")
    if isinstance(pres, dict) and isinstance(pres.get("visual"), dict):
        lists += [p.get("mask") for p in pres["visual"].values() if isinstance(p, dict)]
    for lst in lists:
        for s in lst or []:
            if isinstance(s, dict) and s.get("kind") == "png" and s.get("file"):
                yield s


def has_mask(c):
    m = getattr(c, "mask", None)
    return bool(m) and isinstance(m, list)


def mask_space(c):
    s = getattr(c, "mask_space", "image") or "image"
    return s if s in SPACES else "image"


def _key(c):
    shapes = getattr(c, "mask", None) or []
    files = []
    for s in shapes:
        if s.get("kind") == "png" and s.get("file"):
            try:
                files.append(os.path.getmtime(s["file"]))
            except OSError:
                files.append(0)
    return json.dumps([shapes, bool(getattr(c, "mask_invert", False)), files], sort_keys=True)


def _poly(s, w, h):
    return QPolygonF([QPointF(float(x) * w, float(y) * h) for x, y in (s.get("pts") or [])])


def shape_outline(s, w, h):
    """Contorno della forma (QPolygonF) in coordinate 0..w, 0..h: per l'editor e i test."""
    if s.get("kind") == "poly":
        return _poly(s, w, h)
    r = QRectF(float(s.get("x", 0)) * w, float(s.get("y", 0)) * h, float(s.get("w", 0)) * w, float(s.get("h", 0)) * h)
    t = QTransform()
    rot = float(s.get("rot", 0) or 0)
    if rot:
        c = r.center()
        t.translate(c.x(), c.y())
        t.rotate(rot)
        t.translate(-c.x(), -c.y())
    if s.get("kind") in ("ellipse", "rgrad"):
        pts = [QPointF(r.center().x() + r.width() / 2 * math.cos(a / 32 * 2 * math.pi),
                       r.center().y() + r.height() / 2 * math.sin(a / 32 * 2 * math.pi)) for a in range(32)]
        return t.map(QPolygonF(pts))
    return t.map(QPolygonF(r))


def _gray(v):
    g = int(round(max(0.0, min(1.0, float(v))) * 255))
    return QColor(g, g, g)


_PNG = OrderedDict()


def _png_gray(path):
    try:
        key = (path, os.path.getmtime(path))
    except OSError:
        return None
    im = _PNG.get(key)
    if im is None:
        from PySide6.QtGui import QImageReader
        rd = QImageReader(path)
        rd.setAutoTransform(True)
        im = rd.read()
        if im.isNull():
            return None
        im = im.convertToFormat(QImage.Format_Grayscale8)
        _PNG[key] = im
        while len(_PNG) > 8:
            _PNG.popitem(last=False)
    return im


def _draw_shape(s, w, h):
    """Una forma in un'immagine Grayscale8 w×h (nero dove non c'è)."""
    img = QImage(w, h, QImage.Format_Grayscale8)
    img.fill(0)
    kind = s.get("kind", "rect")
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    p.setRenderHint(QPainter.SmoothPixmapTransform)
    p.setPen(Qt.NoPen)
    r = QRectF(float(s.get("x", 0)) * w, float(s.get("y", 0)) * h, float(s.get("w", 0)) * w, float(s.get("h", 0)) * h)
    rot = float(s.get("rot", 0) or 0)
    if kind != "poly" and rot:
        c = r.center()
        p.translate(c.x(), c.y())
        p.rotate(rot)
        p.translate(-c.x(), -c.y())
    if kind == "rect":
        p.setBrush(_gray(s.get("gray", 1)))
        p.drawRect(r)
    elif kind == "rrect":
        rad = max(0.0, min(1.0, float(s.get("radius", 0.25)))) * min(r.width(), r.height()) / 2
        p.setBrush(_gray(s.get("gray", 1)))
        p.drawRoundedRect(r, rad, rad)
    elif kind == "ellipse":
        p.setBrush(_gray(s.get("gray", 1)))
        p.drawEllipse(r)
    elif kind == "poly":
        p.setBrush(_gray(s.get("gray", 1)))
        p.drawPolygon(_poly(s, w, h))
    elif kind == "lgrad":
        g = QLinearGradient(QPointF(r.left(), r.center().y()), QPointF(r.right(), r.center().y()))
        g.setColorAt(0, _gray(s.get("gray", 1)))
        g.setColorAt(1, _gray(s.get("gray2", 0)))
        p.setBrush(g)
        p.drawRect(p.transform().inverted()[0].mapRect(QRectF(0, 0, w, h)).adjusted(-2, -2, 2, 2))
    elif kind == "rgrad":
        # sfumatura ellittica: un cerchio di raggio 1 deformato nel riquadro
        c = r.center()
        p.translate(c.x(), c.y())
        p.scale(max(0.5, r.width() / 2), max(0.5, r.height() / 2))
        g = QRadialGradient(QPointF(0, 0), 1.0)
        g.setColorAt(0, _gray(s.get("gray", 1)))
        g.setColorAt(1, _gray(s.get("gray2", 0)))
        p.setBrush(g)
        p.drawRect(p.transform().inverted()[0].mapRect(QRectF(0, 0, w, h)).adjusted(-2, -2, 2, 2))
    elif kind == "png":
        im = _png_gray(s.get("file") or "")
        if im is not None:
            p.drawImage(r, im)
            g = float(s.get("gray", 1))
            if g < 0.999:                       # livello: scurisce l'immagine
                p.setCompositionMode(QPainter.CompositionMode_Multiply)
                p.fillRect(r, _gray(g))
    p.end()
    return img


def _as_array(img):
    w, h = img.width(), img.height()
    return np.frombuffer(img.constBits(), np.uint8, img.sizeInBytes()).reshape(h, img.bytesPerLine())[:, :w].copy()


def _blur(a, radius):
    """Sfocatura gaussiana approssimata (3 passate a scatola, calcolata in piccolo e riportata in grande)."""
    if radius < 0.75:
        return a
    h, w = a.shape
    f = max(1, int(radius // 6))
    if f > 1:
        small = QImage(np.ascontiguousarray(a).data, w, h, w, QImage.Format_Grayscale8).scaled(
            max(1, w // f), max(1, h // f), Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
        b = _as_array(small).astype(np.float32)
    else:
        b = a.astype(np.float32)
    r = max(1, int(round(radius / f / 1.7)))         # 3 passate ≈ gaussiana con sigma ~ r
    for _ in range(3):
        c = np.cumsum(np.pad(b, ((0, 0), (r + 1, r)), mode="edge"), axis=1)
        b = (c[:, 2 * r + 1:] - c[:, :-2 * r - 1]) / (2 * r + 1)
        c = np.cumsum(np.pad(b, ((r + 1, r), (0, 0)), mode="edge"), axis=0)
        b = (c[2 * r + 1:, :] - c[:-2 * r - 1, :]) / (2 * r + 1)
    out = np.ascontiguousarray(b.clip(0, 255).astype(np.uint8))
    if f > 1:
        bh, bw = out.shape
        big = QImage(out.data, bw, bh, bw, QImage.Format_Grayscale8).scaled(w, h, Qt.IgnoreAspectRatio,
                                                                            Qt.SmoothTransformation)
        out = _as_array(big)
    return out


def _combine(acc, s, op):
    a = acc.astype(np.int32)
    b = s.astype(np.int32)
    if op == "sub":
        r = a - b
    elif op == "inter":
        r = a * b // 255
    elif op == "xor":
        r = a + b - 2 * a * b // 255
    elif op == "max":
        r = np.maximum(a, b)
    elif op == "min":
        r = np.minimum(a, b)
    else:                                       # add
        r = a + b
    return r.clip(0, 255).astype(np.uint8)


def render_array(shapes, invert, w, h, ref_w):
    """Maschera w×h (uint8, 0 = nascosto, 255 = visibile). ref_w: larghezza del riferimento (per la sfumatura)."""
    w, h = max(1, int(w)), max(1, int(h))
    acc = np.zeros((h, w), np.uint8)
    k = w / max(1.0, float(ref_w or w))
    for s in shapes or ():
        if s.get("kind") not in KINDS:
            continue
        a = _as_array(_draw_shape(s, w, h))
        fe = float(s.get("feather", 0) or 0) * k
        if fe > 0:
            a = _blur(a, fe)
        acc = _combine(acc, a, s.get("op", "add"))
    if invert:
        acc = 255 - acc
    return acc


# inversa della smoothstep: la maschera di MultiEffect (GPU) passa l'alfa per una smoothstep; con i valori
# precorretti il risultato torna lineare (grigio 25% = 25% di opacità)
_INV_SMOOTH = np.array([int(round(255 * (0.5 - math.sin(math.asin(1 - 2 * (i / 255.0)) / 3))))
                        for i in range(256)], np.uint8)
_CACHE = OrderedDict()


def mask_image(c, w, h, ref_w, gpu=False):
    """QImage della maschera della cue (o della vista con i preset): Alpha8 per l'uscita classica, ARGB32 con
    l'alfa precorretto per la GPU. In cache: si ricalcola solo se forme, dimensione o PNG cambiano."""
    w, h = max(1, int(w)), max(1, int(h))
    if max(w, h) > MAX_SIDE:
        k = MAX_SIDE / max(w, h)
        w, h, ref_w = max(1, int(w * k)), max(1, int(h * k)), ref_w * k
    key = (_key(c), w, h, round(float(ref_w), 1), gpu)
    img = _CACHE.get(key)
    if img is not None:
        _CACHE.move_to_end(key)
        return img
    a = render_array(getattr(c, "mask", None) or [], bool(getattr(c, "mask_invert", False)), w, h, ref_w)
    if gpu:
        al = _INV_SMOOTH[a]
        rgba = np.empty((h, w, 4), np.uint8)
        rgba[..., 0] = rgba[..., 1] = rgba[..., 2] = 255
        rgba[..., 3] = al
        img = QImage(rgba.data, w, h, w * 4, QImage.Format_RGBA8888).copy()
    else:
        img = QImage(np.ascontiguousarray(a).data, w, h, w, QImage.Format_Alpha8).copy()
    _CACHE[key] = img
    while len(_CACHE) > 24:
        _CACHE.popitem(last=False)
    return img


def apply_mask(img, mask):
    """Copia di img (ARGB premoltiplicata) con la maschera come alfa (stretchata alla sua dimensione)."""
    out = img.convertToFormat(QImage.Format_ARGB32_Premultiplied)
    if out is img:
        out = img.copy()
    p = QPainter(out)
    p.setRenderHint(QPainter.SmoothPixmapTransform)
    p.setCompositionMode(QPainter.CompositionMode_DestinationIn)
    p.drawImage(QRectF(0, 0, out.width(), out.height()), mask)
    p.end()
    return out
