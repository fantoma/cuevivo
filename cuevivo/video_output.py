"""Uscita video: composizione dei layer e correzione geometrica a 4 angoli (corner pin)."""
import time
from .i18n import tr
from PySide6.QtCore import QPointF, QRect, QRectF, Qt, Signal, QTimer
from PySide6.QtGui import QBrush, QColor, QFont, QImage, QPainter, QPen, QPolygonF, QTransform
from PySide6.QtWidgets import QWidget

try:
    from PySide6.QtOpenGLWidgets import QOpenGLWidget
except Exception:  # pragma: no cover
    QOpenGLWidget = None


def frame_quarter_turn(frame):
    """True se il fotogramma va mostrato ruotato di 90° o 270° (rotazione del formato + del fotogramma)."""
    try:
        r = int(frame.surfaceFormat().rotation().value) + int(frame.rotation().value)
    except (AttributeError, TypeError, ValueError, RuntimeError):
        return False
    return r % 180 == 90


class FrameRef:
    """Fotogramma video come arriva dal decoder (QVideoFrame), con le dimensioni di un QImage. La conversione
    in QImage (costosa: YUV → RGB sul processore) si fa solo se qualcuno lo disegna con QPainter, una volta
    sola per fotogramma; l'uscita su GPU (Qt Quick) usa direttamente il fotogramma."""
    __slots__ = ("frame", "_img", "_w", "_h", "t", "src")

    def __init__(self, frame):
        self.frame = frame
        self._img = None
        self.t = None          # ingresso dal vivo: istante di arrivo (time.monotonic), per misurare la latenza
        self.src = None        # ingresso dal vivo da cui viene (statistiche)
        s = frame.size()
        self._w, self._h = s.width(), s.height()
        if frame_quarter_turn(frame):
            # video del telefono girato (rotazione nei metadati): si mostra ruotato (toImage() e VideoOutput lo
            # ruotano), quindi le dimensioni da usare per la geometria sono quelle scambiate
            self._w, self._h = self._h, self._w

    def width(self):
        return self._w

    def height(self):
        return self._h

    def isNull(self):
        return self._w <= 0 or self._h <= 0

    def size(self):
        from PySide6.QtCore import QSize
        return QSize(self._w, self._h)

    def qimage(self):
        if self._img is None:
            # ingresso dal vivo con l'uscita su GPU: per anteprime e pannelli basta l'ultima immagine convertita
            # nel thread dell'ingresso (al più 100 ms prima), invece di convertire qui nella GUI
            alt = getattr(self.src, "last_img", None) if self.src is not None else None
            if alt is not None:
                self._img = alt
            else:
                t0 = time.perf_counter()
                self._img = self.frame.toImage()
                CONVERSIONS.note(time.perf_counter() - t0)
        return self._img


class _ConvStats:
    """Conversioni dei fotogrammi video in QImage fatte nella GUI (YUV → RGB, e copia dalla scheda video se il
    fotogramma è decodificato in hardware): quante al secondo e quanto costano. Per la diagnostica."""
    WINDOW = 3.0

    def __init__(self):
        import collections
        self.events = collections.deque()
        self.total = 0

    def note(self, dt):
        now = time.monotonic()
        self.events.append((now, dt))
        self.total += 1
        while self.events and now - self.events[0][0] > self.WINDOW:
            self.events.popleft()

    def snapshot(self):
        now = time.monotonic()
        ev = [(t, d) for t, d in self.events if now - t <= self.WINDOW]
        if not ev:
            return {"per_s": 0.0, "avg_ms": 0.0, "max_ms": 0.0, "total": self.total}
        ds = [d for _t, d in ev]
        return {"per_s": len(ev) / self.WINDOW, "avg_ms": sum(ds) / len(ds) * 1000, "max_ms": max(ds) * 1000,
                "total": self.total}


CONVERSIONS = _ConvStats()
PREVIEW_VIDEO_FPS = 12.0      # anteprime (non l'uscita): un video si converte al più 12 volte al secondo
_PREVIEW_CACHE = {}           # chiave del layer -> (istante, QImage) per le anteprime


PREVIEW_BUDGET = 0.04         # le conversioni per le anteprime non usano più del 4 % del tempo della GUI
PREVIEW_LIVE = True           # video in movimento nelle anteprime; spento: un fotogramma ogni PREVIEW_STILL s
PREVIEW_STILL = 2.0


def set_preview_live(on):
    global PREVIEW_LIVE
    PREVIEW_LIVE = bool(on)


def preview_interval():
    """Ogni quanto convertire un video per le anteprime: al più 12 volte al secondo, meno su un computer dove
    la conversione costa (un fotogramma Full HD può chiedere 15–20 ms su un portatile vecchio, ed è tempo tolto
    alla GUI che deve passare i fotogrammi all'uscita: il video in uscita andrebbe a scatti)."""
    if not PREVIEW_LIVE:
        return PREVIEW_STILL
    cv = CONVERSIONS.snapshot()
    cost = cv["avg_ms"] / 1000.0 if cv["per_s"] > 0 else 0.0
    return max(1.0 / PREVIEW_VIDEO_FPS, cost / PREVIEW_BUDGET if cost else 0.0)


def as_qimage(img):
    """QImage da disegnare (converte i fotogrammi del decoder la prima volta che servono)."""
    return img.qimage() if isinstance(img, FrameRef) else img


class Layer:
    __slots__ = ("key", "z", "order", "opacity", "image", "fit", "cue", "preview_only", "groups_fn")

    def __init__(self, key, z, order, fit="fit", cue=None):
        self.key = key
        self.z = z
        self.order = order
        self.opacity = 1.0
        self.image = None
        self.fit = fit
        self.cue = cue  # i parametri di crop/posizione/scala sono letti dal vivo dalla cue
        # solo nell'anteprima: non va sullo schermo di uscita di questa istanza, se non è uno slave
        # (testo «non inviare allo schermo master»: lo mostrano le istanze slave collegate)
        self.preview_only = False
        self.groups_fn = None   # cue → gruppi che la contengono (dal più interno), con la loro correzione


class Compositor:
    """Contiene i layer visivi attivi; la finestra di uscita e l'anteprima li disegnano."""

    def __init__(self):
        self.layers = {}
        self.corners = [[0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 1.0]]
        self.grid = False
        self.out_size = (1920, 1080)  # risoluzione reale dell'uscita, in pixel
        self.counter = 0
        self.listeners = []
        self.blank = False      # cue «Schermo intero» › Blank: uscita tutta nera
        self.frozen = None      # cue «Schermo intero» › Freeze: Layer con l'immagine bloccata, fino a Unfreeze

    group_resolver = None   # impostato dal controller: cue → [stato dei gruppi che la contengono, dal più interno]

    def add(self, key, z, fit, cue=None):
        self.counter += 1
        lay = Layer(key, z, self.counter, fit, cue)
        lay.groups_fn = self.group_resolver
        self.layers[key] = lay
        return lay

    def remove(self, key, layer=None):
        # con `layer` si rimuove solo se è ancora lo stesso (una cue riavviata ne ha uno nuovo)
        if layer is None or self.layers.get(key) is layer:
            self.layers.pop(key, None)
        self.changed()

    def changed(self):
        for fn in list(self.listeners):
            try:
                fn()
            except RuntimeError:              # finestra d'uscita già distrutta da Qt: non la si avvisa più
                if fn in self.listeners:
                    self.listeners.remove(fn)

    def sorted_layers(self):
        return sorted(self.layers.values(), key=lambda l: (l.z, l.order))

    def output_layers(self):
        """Layer dello schermo di uscita: senza quelli «solo anteprima» (tranne su uno slave). Blank: nessuno
        (nero); Freeze: solo l'immagine bloccata."""
        if self.blank:
            return []
        if self.frozen is not None:
            return [self.frozen]
        return self._live_output_layers()

    def _live_output_layers(self):
        from .outputs import secondary
        ls = self.sorted_layers()
        return ls if secondary() else [l for l in ls if not l.preview_only]

    def set_blank(self, on):
        self.blank = bool(on)
        self.changed()

    def freeze(self):
        """Blocca sull'uscita l'immagine di questo momento (alla risoluzione dell'uscita, senza la correzione degli
        angoli, che la finestra di uscita applica già); quello che parte dopo non si vede fino a unfreeze()."""
        if self.frozen is not None:
            return
        from PySide6.QtGui import QImage
        W, H = (int(v) for v in self.out_size)
        img = QImage(max(1, W), max(1, H), QImage.Format_ARGB32_Premultiplied)
        img.fill(Qt.black)
        corners, self.corners = self.corners, [[0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 1.0]]
        p = QPainter(img)
        try:
            render(p, self, W, H, layers=self._live_output_layers(), output=True)
        finally:
            p.end()
            self.corners = corners
        lay = Layer("__frozen__", 10 ** 9, 0, "stretch", None)
        lay.image = img
        self.frozen = lay
        self.changed()

    def unfreeze(self):
        self.frozen = None
        self.changed()

    def out_state(self):
        """Per l'anteprima: «BLANK» / «FREEZE» quando l'uscita non mostra quello che c'è sotto, altrimenti ""."""
        return "BLANK" if self.blank else ("FREEZE" if self.frozen is not None else "")


def fit_rect(iw, ih, W, H, mode):
    if iw <= 0 or ih <= 0:
        return QRectF(0, 0, W, H)
    if mode == "stretch":
        return QRectF(0, 0, W, H)
    if mode == "native":
        return QRectF((W - iw) / 2, (H - ih) / 2, iw, ih)
    sx, sy = W / iw, H / ih
    s = min(sx, sy) if mode == "fit" else max(sx, sy)
    w, h = iw * s, ih * s
    return QRectF((W - w) / 2, (H - h) / 2, w, h)


def layer_geometry(lay, img, W, H, out_size=None):
    """(rettangolo sorgente ritagliato, rettangolo di destinazione) per un layer.

    Crop in pixel del sorgente; spostamento in pixel dell'uscita reale `out_size`
    (W×H è l'area in cui si disegna: finestra di uscita o anteprima ridotta)."""
    iw, ih = img.width(), img.height()
    c = lay.cue
    cl = ct = cr = cb = 0.0
    ox = oy = 0.0
    sc = 1.0
    sx = sy = 1.0
    fit = lay.fit
    if c is not None:
        cl, ct, cr, cb = (float(c.crop_l), float(c.crop_t), float(c.crop_r), float(c.crop_b))
        ox, oy = float(c.off_x), float(c.off_y)
        sc = max(0.01, float(c.scale) / 100)
        sx = max(0.01, float(getattr(c, "scale_x", 100) or 100) / 100)     # deformazione
        sy = max(0.01, float(getattr(c, "scale_y", 100) or 100) / 100)
        fit = c.fit
    # almeno 1 pixel visibile
    cl, ct = max(0.0, min(cl, iw - 1)), max(0.0, min(ct, ih - 1))
    cr, cb = max(0.0, min(cr, iw - 1 - cl)), max(0.0, min(cb, ih - 1 - ct))
    src = QRectF(cl, ct, iw - cl - cr, ih - ct - cb)
    ow, oh = out_size if out_size else (W, H)
    if fit == "native":
        # dimensione originale = pixel reali dell'uscita
        dst = fit_rect(src.width() * W / ow, src.height() * H / oh, W, H, "native")
    else:
        dst = fit_rect(src.width(), src.height(), W, H, fit)
    cx = dst.center().x() + ox * W / max(1, ow)
    cy = dst.center().y() + oy * H / max(1, oh)
    w, h = dst.width() * sc * sx, dst.height() * sc * sy
    return src, QRectF(cx - w / 2, cy - h / 2, w, h)


def warp_factors(cue):
    """Moltiplicatori (x, y) della prospettiva della cue: gli spostamenti degli angoli valgono alla dimensione
    100% e crescono con la dimensione (e la deformazione), così la forma resta la stessa ingrandendo."""
    try:
        sc = max(0.01, float(getattr(cue, "scale", 100) or 100) / 100)
        sx = max(0.01, float(getattr(cue, "scale_x", 100) or 100) / 100)
        sy = max(0.01, float(getattr(cue, "scale_y", 100) or 100) / 100)
    except (TypeError, ValueError):
        return 1.0, 1.0
    return sc * sx, sc * sy


def has_warp(cue):
    return cue is not None and any(a or b for a, b in (getattr(cue, "warp", None) or []))


def layer_rotation(cue):
    try:
        return float(getattr(cue, "rotation", 0) or 0) % 360.0 if cue is not None else 0.0
    except (TypeError, ValueError):
        return 0.0


_OPAQUE = {}          # cacheKey dell'immagine → nessun pixel trasparente (calcolato una volta)


def image_opaque(img):
    """True se l'immagine non ha pixel trasparenti (i fotogrammi video lo sono sempre). Le foto caricate hanno
    comunque un canale alfa: si guarda se è davvero usato, una volta per immagine."""
    if isinstance(img, FrameRef):
        return True
    if not img.hasAlphaChannel():
        return True
    key = img.cacheKey()
    v = _OPAQUE.get(key)
    if v is None:
        import numpy as np
        from PySide6.QtGui import QImage
        a = img.convertToFormat(QImage.Format_Alpha8)
        arr = np.frombuffer(a.constBits(), np.uint8, a.sizeInBytes()).reshape(a.height(), a.bytesPerLine())
        v = bool(arr[:, :a.width()].min() >= 250)
        if len(_OPAQUE) > 256:
            _OPAQUE.clear()
        _OPAQUE[key] = v
    return v


def layer_covers(top, under, out_size=(1920, 1080)):
    """True se il layer «top» copre del tutto «under»: immagine opaca (video, foto senza trasparenza), cue al 100%
    di opacità e il suo quadrilatero contiene tutto quello di «under». Serve al crossfade: solo allora la cue che
    esce può restare piena sotto quella che entra senza che si veda (altrimenti deve sfumare anche lei)."""
    from PySide6.QtGui import QPolygonF
    try:
        ti, ui = top.image, under.image
        if ti is None or ui is None or ti.isNull() or ui.isNull():
            return False
        if not image_opaque(ti):
            return False
        c = top.cue
        if c is not None and float(getattr(c, "opacity", 1.0) or 0) < 0.995:
            return False
        if c is not None and getattr(c, "mask", None):     # con una maschera lascia vedere sotto
            return False
        if any(getattr(g, "mask", None) for g in layer_groups(top)):    # anche quella di un suo gruppo
            return False
        W, H = out_size
        tq = QPolygonF([layer_quad(top, layer_geometry(top, ti, W, H, out_size)[1], W, H, out_size).at(i)
                        for i in range(4)])
        uq = layer_quad(under, layer_geometry(under, ui, W, H, out_size)[1], W, H, out_size)
        # con un pixel di tolleranza (arrotondamenti del fit)
        grown = QPolygonF([p for p in tq])
        cx = sum(p.x() for p in grown) / 4
        cy = sum(p.y() for p in grown) / 4
        grown = QPolygonF([QPointF(p.x() + (1.5 if p.x() >= cx else -1.5), p.y() + (1.5 if p.y() >= cy else -1.5))
                           for p in grown])
        return all(grown.containsPoint(uq.at(i), Qt.OddEvenFill) for i in range(4))
    except (AttributeError, TypeError, ValueError, RuntimeError):
        return False


def layer_quad(lay, dst, W, H, out_size=None):
    """I 4 angoli (alto-sx, alto-dx, basso-dx, basso-sx) del layer dopo la rotazione (attorno al centro) e la
    deformazione prospettica."""
    pts = [dst.topLeft(), dst.topRight(), dst.bottomRight(), dst.bottomLeft()]
    c = lay.cue
    rot = layer_rotation(c)
    if rot:
        t = QTransform()
        ctr = dst.center()
        t.translate(ctr.x(), ctr.y())
        t.rotate(rot)
        t.translate(-ctr.x(), -ctr.y())
        pts = [t.map(p) for p in pts]
    if has_warp(c):
        ow, oh = out_size if out_size else (W, H)
        fx, fy = warp_factors(c)
        kx, ky = W / max(1, ow) * fx, H / max(1, oh) * fy
        pts = [QPointF(p.x() + float(w[0]) * kx, p.y() + float(w[1]) * ky) for p, w in zip(pts, c.warp)]
    return QPolygonF(pts)


# ------------------------------------------------------------------ correzione dei gruppi
# Un gruppo può avere la sua correzione dell'immagine (posizione, dimensione, rotazione, prospettiva, opacità,
# ritaglio): si applica a tutte le sue cue DOPO quella di ciascuna, come se il gruppo fosse un suo «schermo»
# (il quadro WxH) che viene spostato, ingrandito, ruotato, deformato e ritagliato. Gruppi dentro gruppi: prima il
# più interno. Unità: px d'uscita come per le cue (la prospettiva vale alla dimensione 100%).

def group_active(g):
    """True se il gruppo ha una correzione dell'immagine (valori diversi da quelli neutri)."""
    try:
        if any(float(getattr(g, k, 0) or 0) for k in ("off_x", "off_y", "rotation",
                                                       "crop_l", "crop_t", "crop_r", "crop_b")):
            return True
        if any(abs(float(getattr(g, k, 100) or 0) - 100.0) > 1e-6 for k in ("scale", "scale_x", "scale_y")):
            return True
        if abs(float(getattr(g, "opacity", 1.0)) - 1.0) > 1e-6:
            return True
        m = getattr(g, "mask", None)
        if m and isinstance(m, list):                       # maschera del gruppo
            return True
        return has_warp(g)
    except (TypeError, ValueError):
        return False


def layer_groups(lay):
    """Stato dei gruppi (con correzione) che contengono la cue del layer, dal più interno al più esterno."""
    fn = getattr(lay, "groups_fn", None)
    if fn is None or lay.cue is None:
        return []
    try:
        return [g for g in fn(lay.cue) if group_active(g)]
    except Exception:  # noqa: BLE001 - mai bloccare il disegno dell'uscita
        return []


def group_quad(g, W, H, out_size=None):
    """I 4 angoli del quadro WxH del gruppo dopo dimensione, posizione, rotazione e prospettiva."""
    ow, oh = out_size if out_size else (W, H)
    kx, ky = W / max(1, ow), H / max(1, oh)
    sc = max(0.01, float(getattr(g, "scale", 100) or 100) / 100.0)
    sx = sc * max(0.01, float(getattr(g, "scale_x", 100) or 100) / 100.0)
    sy = sc * max(0.01, float(getattr(g, "scale_y", 100) or 100) / 100.0)
    cx = W / 2.0 + float(getattr(g, "off_x", 0) or 0) * kx
    cy = H / 2.0 + float(getattr(g, "off_y", 0) or 0) * ky
    hw, hh = W * sx / 2.0, H * sy / 2.0
    pts = [QPointF(cx - hw, cy - hh), QPointF(cx + hw, cy - hh), QPointF(cx + hw, cy + hh), QPointF(cx - hw, cy + hh)]
    rot = layer_rotation(g)
    if rot:
        t = QTransform()
        t.translate(cx, cy)
        t.rotate(rot)
        t.translate(-cx, -cy)
        pts = [t.map(p) for p in pts]
    if has_warp(g):
        fx, fy = warp_factors(g)
        pts = [QPointF(p.x() + float(w[0]) * kx * fx, p.y() + float(w[1]) * ky * fy) for p, w in zip(pts, g.warp)]
    return QPolygonF(pts)


def group_transform(g, W, H, out_size=None):
    """Trasformazione (proiettiva) dal quadro WxH del gruppo alla sua posizione nell'uscita."""
    src = QPolygonF([QPointF(0, 0), QPointF(W, 0), QPointF(W, H), QPointF(0, H)])
    t = QTransform()
    if not QTransform.quadToQuad(src, group_quad(g, W, H, out_size), t):
        t = QTransform()
    return t


def group_clip(g, W, H, out_size=None):
    """Ritaglio del gruppo: il rettangolo che resta del suo quadro (None se non ritaglia)."""
    ow, oh = out_size if out_size else (W, H)
    kx, ky = W / max(1, ow), H / max(1, oh)
    l, t_, r, b = (max(0.0, float(getattr(g, k, 0) or 0)) for k in ("crop_l", "crop_t", "crop_r", "crop_b"))
    if not (l or t_ or r or b):
        return None
    return QRectF(l * kx, t_ * ky, max(0.0, W - (l + r) * kx), max(0.0, H - (t_ + b) * ky))


def groups_transform(groups, W, H, out_size=None):
    """Trasformazione complessiva dei gruppi (dal più interno al più esterno) dal quadro all'uscita."""
    t = QTransform()
    for g in groups:
        t = t * group_transform(g, W, H, out_size)
    return t


def groups_opacity(groups):
    op = 1.0
    for g in groups:
        try:
            op *= max(0.0, min(1.0, float(getattr(g, "opacity", 1.0))))
        except (TypeError, ValueError):
            pass
    return op


def apply_groups(p, groups, W, H, out_size=None):
    """Sul QPainter: trasformazioni e ritagli dei gruppi (dal più esterno al più interno), prima del layer."""
    for g in reversed(groups):
        p.setTransform(group_transform(g, W, H, out_size), True)
        clip = group_clip(g, W, H, out_size)
        if clip is not None:
            p.setClipRect(clip, Qt.IntersectClip)


def draw_layer(p, lay, img, W, H, out_size, preview=False):
    """Disegna un layer (crop, posizione, scala, prospettiva) nel sistema di coordinate corrente.
    preview: anteprima (non l'uscita): per gli ingressi dal vivo basta la miniatura preparata nel thread
    dell'ingresso, invece di convertire e ridurre ogni volta il fotogramma intero nella GUI."""
    thumb = None
    if preview and isinstance(img, FrameRef) and img.src is not None and img.width() > 0 and img.height() > 0:
        thumb = getattr(img.src, "thumb", None)
        if thumb is not None and thumb.isNull():
            thumb = None
    if thumb is None and preview and isinstance(img, FrameRef) and img.src is None and img._img is None:
        # video nell'anteprima (non l'uscita): convertire ogni fotogramma Full HD nella GUI costa (con la
        # decodifica in hardware anche la copia dalla scheda video); per guardarlo bastano 12 al secondo
        now = time.monotonic()
        hit = _PREVIEW_CACHE.get(lay.key)
        if hit is not None and now - hit[0] < preview_interval() and hit[1].width() == img.width() \
                and hit[1].height() == img.height():
            thumb = hit[1]
        else:
            q = img.qimage()
            if q is not None and not q.isNull():
                _PREVIEW_CACHE[lay.key] = (now, q)
                if len(_PREVIEW_CACHE) > 32:
                    _PREVIEW_CACHE.pop(next(iter(_PREVIEW_CACHE)))
        if thumb is not None:
            src, dst = layer_geometry(lay, img, W, H, out_size)
            img = thumb
    if thumb is not None and img is not thumb:
        src, dst = layer_geometry(lay, img, W, H, out_size)          # geometria del fotogramma intero
        kx, ky = thumb.width() / img.width(), thumb.height() / img.height()
        src = QRectF(src.x() * kx, src.y() * ky, src.width() * kx, src.height() * ky)
        img = thumb
    elif thumb is None:
        img = as_qimage(img)
        if img is None or img.isNull():
            return
        src, dst = layer_geometry(lay, img, W, H, out_size)
    c = lay.cue
    if c is not None and getattr(c, "mask", None) and getattr(c, "mask_space", "image") != "screen":
        # maschera che segue l'immagine: sulla parte ritagliata, in px dell'immagine
        from .masks import apply_mask, mask_image
        piece = img.copy(src.toAlignedRect())
        if not piece.isNull():
            img = apply_mask(piece, mask_image(c, piece.width(), piece.height(), piece.width()))
            src = QRectF(0, 0, img.width(), img.height())
    if has_warp(lay.cue) or layer_rotation(lay.cue):
        rect_poly = QPolygonF([dst.topLeft(), dst.topRight(), dst.bottomRight(), dst.bottomLeft()])
        lt = QTransform()
        if QTransform.quadToQuad(rect_poly, layer_quad(lay, dst, W, H, out_size), lt):
            p.save()
            p.setTransform(lt, True)   # prima la prospettiva del layer, poi la correzione d'uscita
            p.drawImage(dst, img, src)
            p.restore()
            return
    p.drawImage(dst, img, src)


def _draw_masked(p, comp, lay, img, groups, cw, ch, preview=False):
    """Layer con maschere da applicare su un «foglio» grande quanto il quadro WxH: quella della cue ferma sullo
    schermo e quelle dei gruppi (che segue il gruppo = nel suo quadro, prima della sua correzione; ferma sullo
    schermo = dopo). Le correzioni dei gruppi fra una maschera e l'altra si applicano disegnando il foglio in uno
    nuovo; quelle dopo l'ultima maschera direttamente nell'uscita (con gli angoli)."""
    from .masks import apply_mask, has_mask, mask_image, mask_space
    bw, bh = max(1, int(round(cw))), max(1, int(round(ch)))
    ref = (comp.out_size or (bw, bh))[0]

    def sheet():
        b = QImage(bw, bh, QImage.Format_ARGB32_Premultiplied)
        b.fill(0)
        bp = QPainter(b)
        bp.setRenderHint(QPainter.SmoothPixmapTransform, True)
        bp.setRenderHint(QPainter.Antialiasing, True)
        bp.scale(bw / max(1e-6, cw), bh / max(1e-6, ch))
        return b, bp
    buf, bp = sheet()
    draw_layer(bp, lay, img, cw, ch, comp.out_size, preview)
    bp.end()
    c = lay.cue
    if c is not None and has_mask(c) and mask_space(c) == "screen":
        buf = apply_mask(buf, mask_image(c, bw, bh, ref))
    pending = []

    def flush(buf):
        if not pending:
            return buf
        nb, np_ = sheet()
        apply_groups(np_, pending, cw, ch, comp.out_size)
        np_.drawImage(QRectF(0, 0, cw, ch), buf)
        np_.end()
        pending.clear()
        return nb
    for g in groups:                                    # dal più interno
        gm = has_mask(g)
        if gm and mask_space(g) != "screen":
            buf = flush(buf)
            buf = apply_mask(buf, mask_image(g, bw, bh, ref))
        pending.append(g)
        if gm and mask_space(g) == "screen":
            buf = flush(buf)
            buf = apply_mask(buf, mask_image(g, bw, bh, ref))
    op = lay.opacity * (groups_opacity(groups) if groups else 1.0)
    if op <= 0.001:
        return
    p.save()
    if pending:
        apply_groups(p, pending, cw, ch, comp.out_size)
    p.setOpacity(max(0.0, min(1.0, op)))
    p.drawImage(QRectF(0, 0, cw, ch), buf)
    p.restore()


def corner_transform(W, H, corners, ox=0.0, oy=0.0, sx=1.0, sy=1.0):
    """Trasformazione proiettiva che porta il rettangolo WxH sui 4 angoli (normalizzati)."""
    src = QPolygonF([QPointF(0, 0), QPointF(W, 0), QPointF(W, H), QPointF(0, H)])
    dst = QPolygonF([QPointF(ox + c[0] * W * sx, oy + c[1] * H * sy) for c in corners])
    t = QTransform()
    if not QTransform.quadToQuad(src, dst, t):
        t = QTransform()
    return t


def draw_grid(p, W, H):
    pen = QPen(QColor(255, 255, 255), max(1.0, W / 960))
    p.setPen(pen)
    n = 8
    for i in range(n + 1):
        x = W * i / n
        y = H * i / n
        p.drawLine(QPointF(x, 0), QPointF(x, H))
        p.drawLine(QPointF(0, y), QPointF(W, y))
    p.setPen(QPen(QColor(255, 200, 0), max(2.0, W / 480)))
    p.drawLine(QPointF(0, 0), QPointF(W, H))
    p.drawLine(QPointF(W, 0), QPointF(0, H))
    r = min(W, H) * 0.35
    p.setBrush(Qt.NoBrush)
    p.drawEllipse(QPointF(W / 2, H / 2), r, r)
    f = QFont()
    f.setPixelSize(max(10, int(H / 14)))
    f.setBold(True)
    p.setFont(f)
    p.setPen(QColor(0, 220, 255))
    m = H / 40
    labels = ["1", "2", "3", "4"]
    pos = [(m, m), (W - m, m), (W - m, H - m), (m, H - m)]
    aligns = [Qt.AlignLeft | Qt.AlignTop, Qt.AlignRight | Qt.AlignTop,
              Qt.AlignRight | Qt.AlignBottom, Qt.AlignLeft | Qt.AlignBottom]
    for lab, (x, y), al in zip(labels, pos, aligns):
        rect = QRectF(x - W * 0.2 if al & Qt.AlignRight else x, y - H * 0.2 if al & Qt.AlignBottom else y,
                      W * 0.2, H * 0.2)
        p.drawText(rect, int(al), lab)


def render(p, comp, W, H, ox=0.0, oy=0.0, sx=1.0, sy=1.0, handles=False, active_corner=-1,
           layers=None, output=False):
    """Disegna l'uscita completa in un'area WxH (offset/scala per l'anteprima).
    `layers`: lista alternativa di layer (altrimenti quelli attivi nel compositore);
    output: è lo schermo di uscita (senza i layer «solo anteprima»)."""
    p.setRenderHint(QPainter.SmoothPixmapTransform, True)
    p.setRenderHint(QPainter.Antialiasing, True)
    cw, ch = W, H  # dimensione del "canvas" logico
    t = corner_transform(cw, ch, comp.corners, ox, oy, sx, sy)
    p.save()
    p.setTransform(t, True)
    if layers is None:
        layers = comp.output_layers() if output else comp.sorted_layers()
    for lay in layers:
        img = lay.image
        if img is None or img.isNull() or lay.opacity <= 0.001:
            continue
        groups = layer_groups(lay)
        c = lay.cue
        if (c is not None and getattr(c, "mask", None) and getattr(c, "mask_space", "image") == "screen") \
                or any(getattr(g, "mask", None) for g in groups):
            _draw_masked(p, comp, lay, img, groups, cw, ch, not output)   # maschere su fogli (cue sullo schermo, gruppi)
            continue
        if groups:                                  # correzione dei gruppi: dopo quella della cue
            op = lay.opacity * groups_opacity(groups)
            if op <= 0.001:
                continue
            p.save()
            apply_groups(p, groups, cw, ch, comp.out_size)
            p.setOpacity(max(0.0, min(1.0, op)))
            draw_layer(p, lay, img, cw, ch, comp.out_size, not output)
            p.restore()
            continue
        p.setOpacity(max(0.0, min(1.0, lay.opacity)))
        draw_layer(p, lay, img, cw, ch, comp.out_size, not output)
    p.setOpacity(1.0)
    if comp.grid or handles:
        draw_grid(p, cw, ch)
    p.restore()
    if handles:
        pts = [QPointF(ox + c[0] * W * sx, oy + c[1] * H * sy) for c in comp.corners]
        p.setPen(QPen(QColor(0, 220, 255), 1.5))
        p.setBrush(Qt.NoBrush)
        p.drawPolygon(QPolygonF(pts))
        for i, pt in enumerate(pts):
            col = QColor(255, 80, 60) if i == active_corner else QColor(0, 220, 255)
            p.setBrush(QBrush(col))
            p.drawEllipse(pt, 7, 7)


def bring_to_front(win):
    """Porta la finestra di uscita davanti anche alle finestre degli altri programmi (presentazioni, browser…)
    senza prenderle la tastiera: la regia resta pronta per il GO. Restituisce il modo usato."""
    import sys
    try:
        win.raise_()
    except RuntimeError:
        return None
    # chiamate native solo con la piattaforma vera: con «offscreen» (test) winId() non è una finestra del
    # sistema e passarla a Cocoa fa cadere il programma
    from PySide6.QtGui import QGuiApplication
    plat = QGuiApplication.platformName()
    try:
        if sys.platform.startswith("win") and plat == "windows":
            import ctypes
            hwnd = int(win.winId())
            u = ctypes.windll.user32
            flags = 0x0001 | 0x0002 | 0x0010 | 0x0040     # NOSIZE, NOMOVE, NOACTIVATE, SHOWWINDOW
            u.SetWindowPos(hwnd, -1, 0, 0, 0, 0, flags)    # HWND_TOPMOST: sopra tutto…
            u.SetWindowPos(hwnd, -2, 0, 0, 0, 0, flags)    # …poi HWND_NOTOPMOST: resta davanti ma non «sempre sopra»
            return "win32"
        if sys.platform == "darwin" and plat == "cocoa":
            import ctypes
            import ctypes.util
            objc = ctypes.cdll.LoadLibrary(ctypes.util.find_library("objc"))
            objc.objc_msgSend.restype = ctypes.c_void_p
            objc.objc_msgSend.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
            objc.sel_registerName.restype = ctypes.c_void_p
            objc.sel_registerName.argtypes = [ctypes.c_char_p]
            view = ctypes.c_void_p(int(win.winId()))                    # NSView
            nswin = objc.objc_msgSend(view, objc.sel_registerName(b"window"))
            if nswin:
                objc.objc_msgSend(ctypes.c_void_p(nswin), objc.sel_registerName(b"orderFrontRegardless"))
                return "cocoa"
    except Exception:  # noqa: BLE001 - resta il raise_() di Qt
        pass
    return "qt"


class _OutputMixin:
    cornersChanged = None  # definito nelle sottoclassi

    def _init_output(self, comp):
        self.comp = comp
        self.edit_mode = False
        self.drag = -1
        self.setWindowTitle(tr("Cuevivo – Uscita video"))
        self.setMouseTracking(True)
        self.setMinimumSize(160, 90)          # mai una finestra di 1×1 (Wayland a volte la crea così)
        self.resize(960, 540)
        pal = self.palette()
        pal.setColor(self.backgroundRole(), Qt.black)
        self.setPalette(pal)
        self.setAutoFillBackground(True)
        comp.listeners.append(self.update)

    def detach(self):
        """Smette di ricevere gli aggiornamenti della composizione (prima di chiudere e distruggere la finestra)."""
        for fn in (self.update, getattr(self, "sync", None)):
            if fn in self.comp.listeners:
                self.comp.listeners.remove(fn)

    def _paint(self, p):
        import time as _t
        t0 = _t.perf_counter()
        p.fillRect(self.rect(), Qt.black)
        render(p, self.comp, self.width(), self.height(), handles=self.edit_mode,
               active_corner=self.drag, output=True)
        if any(isinstance(lay.image, FrameRef) and lay.image.t is not None for lay in self.comp.layers.values()):
            from .live_video import live_refs, note_shown          # ingressi dal vivo: latenza interna
            note_shown(live_refs(self.comp.output_layers()))
        # diagnostica: tempo di disegno e fotogrammi al secondo dell'uscita
        dt = _t.perf_counter() - t0
        st = self.__dict__.setdefault("_diag", {"avg": 0.0, "max": 0.0, "n": 0, "total": 0, "t0": _t.monotonic(),
                                                "fps": 0.0})
        st["avg"] = dt if st["total"] == 0 else st["avg"] * 0.9 + dt * 0.1
        st["max"] = max(st["max"], dt)
        st["n"] += 1
        st["total"] += 1
        now = _t.monotonic()
        if now - st["t0"] >= 1.0:
            st["fps"] = st["n"] / (now - st["t0"])
            st["n"], st["t0"] = 0, now

    def set_edit_mode(self, on):
        self.edit_mode = on
        self.setCursor(Qt.CrossCursor if on else (Qt.BlankCursor if self.isFullScreen() else Qt.ArrowCursor))
        self.update()

    def mousePressEvent(self, e):
        if not self.edit_mode:
            return
        pos = e.position()
        best, bd = -1, 1e9
        for i, c in enumerate(self.comp.corners):
            d = (c[0] * self.width() - pos.x()) ** 2 + (c[1] * self.height() - pos.y()) ** 2
            if d < bd:
                best, bd = i, d
        self.drag = best
        self.update()

    def mouseMoveEvent(self, e):
        if self.edit_mode and self.drag >= 0 and e.buttons() & Qt.LeftButton:
            pos = e.position()
            self.comp.corners[self.drag] = [pos.x() / max(1, self.width()), pos.y() / max(1, self.height())]
            self.cornersChanged.emit()
            self.comp.changed()

    def mouseReleaseEvent(self, e):
        self.drag = -1
        self.update()

    def place_on_screen(self, screen, fullscreen):
        from PySide6.QtWidgets import QApplication
        screens = QApplication.screens()
        if screen is None or not (0 <= screen < len(screens)):
            screen = len(screens) - 1  # di default l'ultimo schermo (proiettore)
        scr = screens[screen]
        self.setScreen(scr)
        if fullscreen:
            self.setGeometry(scr.geometry())
            self.showFullScreen()
            if not self.edit_mode:
                self.setCursor(Qt.BlankCursor)
        else:
            g = scr.availableGeometry()
            if g.width() < 320 or g.height() < 180:     # schermo non ancora noto (Wayland): misure di ripiego
                g = scr.geometry() if scr.geometry().width() >= 320 else QRect(0, 0, 1280, 720)
            self.showNormal()
            self.setGeometry(g.x() + 40, g.y() + 40, max(320, min(960, g.width() - 80)),
                             max(180, min(540, g.height() - 80)))
            self.setCursor(Qt.ArrowCursor)
        self.show()
        self.raise_()


class RasterOutput(QWidget, _OutputMixin):
    cornersChanged = Signal()

    def __init__(self, comp):
        super().__init__(None, Qt.Window)
        self._init_output(comp)

    def paintEvent(self, e):
        p = QPainter(self)
        self._paint(p)
        p.end()


if QOpenGLWidget is not None:
    class GLOutput(QOpenGLWidget, _OutputMixin):
        cornersChanged = Signal()

        def __init__(self, comp):
            super().__init__(None, Qt.Window)
            self._init_output(comp)

        def gpu_used(self):
            return self.__dict__.get("_gpu")

        def paintGL(self):
            if "_gpu" not in self.__dict__:
                self._gpu = gpu_record(gl_strings(self.context()))
            p = QPainter(self)
            self._paint(p)
            p.end()
else:
    GLOutput = None


def opengl_available():
    """Verifica che sia possibile creare un contesto OpenGL (altrimenti si usa il rendering software)."""
    try:
        from PySide6.QtGui import QOffscreenSurface, QOpenGLContext
        ctx = QOpenGLContext()
        if not ctx.create():
            return False
        surf = QOffscreenSurface()
        surf.create()
        ok = ctx.makeCurrent(surf)
        ctx.doneCurrent()
        return bool(ok)
    except Exception:
        return False


SOFTWARE_GL = ("llvmpipe", "softpipe", "swiftshader", "swrast", "basic render", "gdi generic", "software rasterizer")


def gl_strings(ctx):
    """(produttore, modello, versione) del contesto OpenGL corrente, o None."""
    try:
        f = ctx.functions()
        return tuple((f.glGetString(x) or "").strip() for x in (0x1F00, 0x1F01, 0x1F02))
    except Exception:
        return None


def gpu_record(strings, api="OpenGL"):
    """Descrizione della scheda video da (produttore, modello, versione): software = OpenGL emulato dal processore."""
    if not strings or not strings[1]:
        return None
    vendor, renderer, version = strings
    low = renderer.lower()
    return {"vendor": vendor, "renderer": renderer, "version": version, "api": api,
            "software": any(k in low for k in SOFTWARE_GL)}


_GPU = []


def gpu_info():
    """Scheda video vista da OpenGL (una volta per sessione), anche se l'uscita non la usa; None se non c'è OpenGL."""
    if not _GPU:
        rec = None
        try:
            from PySide6.QtGui import QOffscreenSurface, QOpenGLContext
            ctx = QOpenGLContext()
            if ctx.create():
                surf = QOffscreenSurface()
                surf.create()
                if ctx.makeCurrent(surf):
                    rec = gpu_record(gl_strings(ctx))
                    ctx.doneCurrent()
        except Exception:
            rec = None
        _GPU.append(rec)
    return _GPU[0]


def gpu_status(out):
    """(testo, livello) per la diagnostica: GPU usata o no dall'uscita video e quale modello.
    livello: 0 = GPU in uso, 1 = non usata o emulata dal processore, 2 = nessuna GPU."""
    from .i18n import tr
    eng = getattr(out, "engine_name", "") if out is not None else ""
    used = out.gpu_used() if out is not None and hasattr(out, "gpu_used") else None
    info = used or gpu_info()
    if info is None:
        if eng == "quick":
            api = out.api_name() if hasattr(out, "api_name") else ""
            return tr("in uso ({0}), modello non rilevato", api), 0
        return tr("nessuna GPU disponibile (OpenGL non funziona): tutto sul processore"), 2
    name = info["renderer"] + (f" — {info['vendor']}" if info.get("vendor") else "")
    if info["software"]:
        return tr("nessuna GPU reale: OpenGL emulato dal processore ({0})", name), 2
    if eng in ("quick", "gl"):
        how = tr("video e conversione dei fotogrammi") if eng == "quick" else tr("solo per mostrare l'immagine")
        return tr("in uso ({0}): {1}", how, name), 0
    if out is None:
        return tr("presente: {0}", name), 1
    return tr("non usata (motore raster) · presente: {0}", name), 1


ENGINES = ("auto", "quick", "gl", "raster")


def engine_labels():
    from .i18n import tr
    return {"auto": tr("Automatico (GPU, con ripiego raster)"), "quick": tr("GPU (Qt Quick)"),
            "gl": tr("Classico con OpenGL (QPainter)"), "raster": tr("Raster (solo processore)")}


def resolve_engine(engine):
    """Motore video da usare davvero: «auto» = GPU se possibile, altrimenti classico (OpenGL o raster)."""
    from .appinfo import env as _env
    env = (_env("VIDEO_ENGINE") or "").strip().lower()
    if env in ENGINES:
        engine = env
    if engine not in ENGINES:
        engine = "auto"
    if engine in ("auto", "quick"):
        from .video_quick import quick_possible
        if quick_possible() and opengl_available():
            return "quick"
        engine = "gl"
    if engine == "gl" and not (GLOutput is not None and opengl_available()):
        return "raster"
    return engine


def make_output(comp, engine="auto"):
    """Finestra di uscita del motore scelto (vedi resolve_engine). Compatibile con il vecchio argomento booleano
    (True = OpenGL se c'è, False = raster)."""
    if engine is True:
        engine = "auto"
    elif engine is False:
        engine = "raster"
    eng = resolve_engine(engine)
    out = _make_output(comp, eng)
    from . import live_video
    live_video.CPU_IMAGES = out.engine_name != "quick"     # ingressi dal vivo: QImage pronti per il processore
    return out


def _make_output(comp, eng):
    if eng == "quick":
        try:
            from .video_quick import QuickOutput
            out = QuickOutput(comp)
            out.engine_name = "quick"
            return out
        except Exception:
            eng = "gl" if (GLOutput is not None and opengl_available()) else "raster"
    if eng == "gl":
        try:
            out = GLOutput(comp)
            out.engine_name = "gl"
            return out
        except Exception:
            pass
    out = RasterOutput(comp)
    out.engine_name = "raster"
    return out


class _Size:
    """Sostituto di QImage con solo le dimensioni (per calcolare la geometria)."""

    def __init__(self, w, h):
        self._w, self._h = max(1, int(w)), max(1, int(h))

    def width(self):
        return self._w

    def height(self):
        return self._h


class OutputPreview(QWidget):
    """Anteprima ridotta dell'uscita; permette di spostare/scalare/ritagliare la cue selezionata."""
    edited = Signal()

    def __init__(self, comp, aspect_fn, parent=None):
        super().__init__(parent)
        self.comp = comp
        self.aspect_fn = aspect_fn
        self.selected_fn = lambda: None     # -> cue visiva selezionata o None
        self.size_fn = lambda cue: None     # -> (larghezza, altezza) del sorgente
        self.badge_fn = lambda: ""          # -> scritta nell'angolo (es. la pagina del PDF selezionato), solo qui
        self.drag = None
        self.setMinimumSize(160, 90)
        self.setMouseTracking(True)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.update)
        self.timer.start(66)

    def _area(self):
        ar = self.aspect_fn() or (16 / 9)
        W, H = self.width() - 8, self.height() - 8
        if W / H > ar:
            w, h = H * ar, H
        else:
            w, h = W, W / ar
        return (self.width() - w) / 2, (self.height() - h) / 2, w, h

    def _selected(self):
        cue = self.selected_fn()
        if cue is None or not cue.is_visual():
            return None, None
        lay = self.comp.layers.get(cue.id)
        if lay is not None and lay.image is not None and not lay.image.isNull():
            size = _Size(lay.image.width(), lay.image.height())
        else:
            wh = self.size_fn(cue)
            if not wh:
                return cue, None
            size = _Size(*wh)
        return cue, size

    def _geom(self, cue, size, w, h):
        return layer_geometry(Layer(cue.id, 0, 0, cue.fit, cue), size, w, h, self.comp.out_size)

    def paintEvent(self, e):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(30, 30, 34))
        ox, oy, w, h = self._area()
        p.fillRect(QRectF(ox, oy, w, h), Qt.black)
        p.save()
        p.setClipRect(QRectF(ox, oy, w, h))
        render(p, self.comp, w, h, ox, oy)
        p.restore()
        cue, size = self._selected()
        if cue is not None and size is not None:
            _, dst = self._geom(cue, size, w, h)
            t = corner_transform(w, h, self.comp.corners, ox, oy)
            poly = t.map(layer_quad(Layer(cue.id, 0, 0, cue.fit, cue), dst, w, h, self.comp.out_size))
            p.setRenderHint(QPainter.Antialiasing)
            p.setPen(QPen(QColor(255, 180, 40), 1.5, Qt.DashLine))
            p.setBrush(Qt.NoBrush)
            p.drawPolygon(poly)
        state = self.comp.out_state()
        if state:                                # uscita nera o bloccata: l'anteprima mostra ciò che c'è sotto
            f = p.font()
            f.setBold(True)
            p.setFont(f)
            fm = p.fontMetrics()
            txt = tr("USCITA: {0}", state)
            r = QRectF(ox + 4, oy + 4, fm.horizontalAdvance(txt) + 12, fm.height() + 4)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(200, 30, 30, 220))
            p.drawRoundedRect(r, 4, 4)
            p.setPen(Qt.white)
            p.drawText(r, Qt.AlignCenter, txt)
        try:
            badge = self.badge_fn() or ""
        except Exception:  # noqa: BLE001 - una scritta non deve fermare l'anteprima
            badge = ""
        if badge:                                # solo nell'anteprima: l'uscita non la mostra
            f = p.font()
            f.setBold(True)
            p.setFont(f)
            fm = p.fontMetrics()
            r = QRectF(ox + w - fm.horizontalAdvance(badge) - 16, oy + 4, fm.horizontalAdvance(badge) + 12,
                       fm.height() + 4)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(0, 0, 0, 170))
            p.drawRoundedRect(r, 4, 4)
            p.setPen(QColor(255, 180, 40))
            p.drawText(r, Qt.AlignCenter, badge)
        p.end()

    def _to_canvas(self, pos):
        ox, oy, w, h = self._area()
        t = corner_transform(w, h, self.comp.corners, ox, oy)
        inv, ok = t.inverted()
        return (inv.map(pos) if ok else pos), w, h

    def mousePressEvent(self, e):
        cue, size = self._selected()
        if cue is None or size is None or e.button() != Qt.LeftButton:
            return
        pt, w, h = self._to_canvas(e.position())
        edge = None
        if e.modifiers() & Qt.ShiftModifier:
            _, dst = self._geom(cue, size, w, h)
            d = {"crop_l": abs(pt.x() - dst.left()), "crop_r": abs(pt.x() - dst.right()),
                 "crop_t": abs(pt.y() - dst.top()), "crop_b": abs(pt.y() - dst.bottom())}
            edge = min(d, key=d.get)
        self.drag = (cue, pt, edge, float(cue.off_x), float(cue.off_y),
                     {k: float(getattr(cue, k)) for k in ("crop_l", "crop_r", "crop_t", "crop_b")})
        self.setCursor(Qt.SizeAllCursor)

    def mouseMoveEvent(self, e):
        if not self.drag:
            return
        cue, start, edge, px, py, crops = self.drag
        pt, w, h = self._to_canvas(e.position())
        dx, dy = pt.x() - start.x(), pt.y() - start.y()
        if edge is None:
            ow, oh = self.comp.out_size
            cue.off_x = int(round(px + dx / w * ow))
            cue.off_y = int(round(py + dy / h * oh))
        else:
            cue2, size = self._selected()
            if size is None:
                return
            # pixel di sorgente rappresentati da un pixel dell'anteprima lungo quel lato
            for k, val in crops.items():
                setattr(cue, k, int(val))
            src, dst = self._geom(cue, size, w, h)
            if edge in ("crop_l", "crop_r"):
                delta = (dx if edge == "crop_l" else -dx) / max(1.0, dst.width()) * src.width()
                lim = size.width() - 1 - crops["crop_r" if edge == "crop_l" else "crop_l"]
            else:
                delta = (dy if edge == "crop_t" else -dy) / max(1.0, dst.height()) * src.height()
                lim = size.height() - 1 - crops["crop_b" if edge == "crop_t" else "crop_t"]
            setattr(cue, edge, int(round(max(0.0, min(lim, crops[edge] + delta)))))
        self.edited.emit()
        self.update()

    def mouseReleaseEvent(self, e):
        self.drag = None
        self.setCursor(Qt.ArrowCursor)

    def wheelEvent(self, e):
        cue, size = self._selected()
        if cue is None:
            return
        f = 1.05 if e.angleDelta().y() > 0 else 1 / 1.05
        cue.scale = round(max(1.0, min(1000.0, float(cue.scale) * f)), 1)
        self.edited.emit()
        self.update()


class MappingEditor(QWidget):
    """Editor degli angoli in miniatura (dialogo geometria)."""
    changed = Signal()

    def __init__(self, comp, aspect_fn, parent=None):
        super().__init__(parent)
        self.comp = comp
        self.aspect_fn = aspect_fn
        self.active = 0
        self.dragging = False
        self.setMinimumSize(480, 300)
        self.setFocusPolicy(Qt.StrongFocus)

    def _area(self):
        ar = self.aspect_fn() or (16 / 9)
        m = 30
        W, H = self.width() - 2 * m, self.height() - 2 * m
        if W / H > ar:
            w, h = H * ar, H
        else:
            w, h = W, W / ar
        return (self.width() - w) / 2, (self.height() - h) / 2, w, h

    def paintEvent(self, e):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(24, 24, 28))
        ox, oy, w, h = self._area()
        p.setPen(QPen(QColor(90, 90, 100), 1, Qt.DashLine))
        p.drawRect(QRectF(ox, oy, w, h))
        render(p, self.comp, w, h, ox, oy, handles=True, active_corner=self.active)
        p.end()

    def mousePressEvent(self, e):
        ox, oy, w, h = self._area()
        pos = e.position()
        best, bd = 0, 1e9
        for i, c in enumerate(self.comp.corners):
            d = (ox + c[0] * w - pos.x()) ** 2 + (oy + c[1] * h - pos.y()) ** 2
            if d < bd:
                best, bd = i, d
        self.active = best
        self.dragging = True
        self.update()

    def mouseMoveEvent(self, e):
        if not self.dragging:
            return
        ox, oy, w, h = self._area()
        pos = e.position()
        self.comp.corners[self.active] = [(pos.x() - ox) / w, (pos.y() - oy) / h]
        self.comp.changed()
        self.changed.emit()
        self.update()

    def mouseReleaseEvent(self, e):
        self.dragging = False

    def keyPressEvent(self, e):
        k = e.key()
        if Qt.Key_1 <= k <= Qt.Key_4:
            self.active = k - Qt.Key_1
            self.update()
            return
        step = 0.01 if e.modifiers() & Qt.ShiftModifier else 0.001
        dx = {Qt.Key_Left: -step, Qt.Key_Right: step}.get(k, 0)
        dy = {Qt.Key_Up: -step, Qt.Key_Down: step}.get(k, 0)
        if dx or dy:
            c = self.comp.corners[self.active]
            c[0] += dx
            c[1] += dy
            self.comp.changed()
            self.changed.emit()
            self.update()
            return
        super().keyPressEvent(e)
