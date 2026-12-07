"""Uscita video su GPU (Qt Quick): i fotogrammi del decoder vanno alla scheda video senza essere convertiti dal
processore né disegnati con QPainter; crop, posizione, scala, rotazione, prospettiva e correzione a 4 angoli
diventano una matrice per ogni layer. Se Qt Quick non ha una GPU (renderer «software») l'uscita chiede di
tornare al motore classico (raster), che fa tutto con QPainter."""
import os

from PySide6.QtCore import QObject, QRectF, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QImage, QMatrix4x4, QPainter, QPolygonF, QTransform
from PySide6.QtWidgets import QWidget

from .video_output import (
    FrameRef, _OutputMixin, corner_transform, group_clip, group_transform, groups_opacity, has_warp,
    layer_geometry, layer_groups, layer_quad, layer_rotation, render,
)

QML_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "qml")

try:
    from PySide6.QtQml import QQmlComponent
    from PySide6.QtQuick import QQuickImageProvider, QSGRendererInterface
    from PySide6.QtQuickWidgets import QQuickWidget
except Exception:                     # Qt Quick non disponibile: si usa solo il motore classico
    QQuickWidget = None


def quick_possible():
    """Qt Quick c'è e la piattaforma può avere una GPU (non «offscreen», «minimal», «vnc»)."""
    from PySide6.QtGui import QGuiApplication
    if QQuickWidget is None or os.environ.get("QT_QUICK_BACKEND", "").lower() == "software":
        return False
    return QGuiApplication.platformName() not in ("offscreen", "minimal", "vnc", "linuxfb")


def qt_matrix(t):
    """QTransform (vettori riga, proiettivo) → QMatrix4x4 per la proprietà transform di un Item."""
    return QMatrix4x4(t.m11(), t.m21(), 0.0, t.m31(),
                      t.m12(), t.m22(), 0.0, t.m32(),
                      0.0, 0.0, 1.0, 0.0,
                      t.m13(), t.m23(), 0.0, t.m33())


def layer_matrix(lay, img, W, H, out_size, corners):
    """(rettangolo sorgente dopo il crop, matrice) di un layer: il rettangolo va nel quadrilatero d'uscita."""
    src, dst = layer_geometry(lay, img, W, H, out_size)
    sx = dst.width() / max(1e-6, src.width())
    sy = dst.height() / max(1e-6, src.height())
    m = QTransform(sx, 0.0, 0.0, sy, dst.x(), dst.y())
    if has_warp(lay.cue) or layer_rotation(lay.cue):
        rect_poly = QPolygonF([dst.topLeft(), dst.topRight(), dst.bottomRight(), dst.bottomLeft()])
        lt = QTransform()
        if QTransform.quadToQuad(rect_poly, layer_quad(lay, dst, W, H, out_size), lt):
            m = m * lt
    if corners is not None:
        m = m * corner_transform(W, H, corners)
    return src, m


def layer_chain(lay, img, W, H, out_size, corners):
    """Come layer_matrix, con la correzione dei gruppi e le maschere su un foglio. Restituisce (src, matrice del
    layer, contenitori): i contenitori sono [(tipo, QRectF, matrice, proprietario)] dal più interno al più esterno,
    tipo "clip" (ritaglio di un gruppo) o "mask" (foglio WxH con la maschera del proprietario: la cue ferma sullo
    schermo o un gruppo); la matrice del layer porta nel primo contenitore (o nell'uscita), quella di ogni
    contenitore nel successivo (l'ultimo nell'uscita)."""
    from .masks import has_mask, mask_space
    groups = layer_groups(lay)
    c = lay.cue
    screen_mask = c is not None and has_mask(c) and mask_space(c) == "screen"
    if not groups and not screen_mask:
        src, m = layer_matrix(lay, img, W, H, out_size, corners)
        return src, m, []
    src, m = layer_matrix(lay, img, W, H, out_size, None)
    clips = []                      # [tipo, rettangolo, matrice fino al livello successivo, proprietario]
    cur = m                         # matrice in costruzione (verso il contenitore successivo o l'uscita)

    def box(kind, rect, owner):
        nonlocal cur, m
        if kind == "clip":
            cur = cur * QTransform.fromTranslate(-rect.x(), -rect.y())   # origine in alto a sinistra del riquadro
        if clips:
            clips[-1][2] = cur
        else:
            m = cur
        clips.append([kind, rect, None, owner])
        cur = QTransform.fromTranslate(rect.x(), rect.y()) if kind == "clip" else QTransform()
    if screen_mask:                 # maschera della cue ferma sullo schermo: foglio grande quanto il quadro
        box("mask", QRectF(0, 0, W, H), c)
    for g in groups:                # dal più interno
        gm = has_mask(g)
        if gm and mask_space(g) != "screen":            # segue il gruppo: nel suo quadro
            box("mask", QRectF(0, 0, W, H), g)
        clip = group_clip(g, W, H, out_size)
        if clip is not None:
            box("clip", clip, None)
        cur = cur * group_transform(g, W, H, out_size)
        if gm and mask_space(g) == "screen":            # ferma sullo schermo: dopo la sua correzione
            box("mask", QRectF(0, 0, W, H), g)
    cur = cur * corner_transform(W, H, corners)
    if clips:
        clips[-1][2] = cur
    else:
        m = cur
    return src, m, [tuple(x) for x in clips]


if QQuickWidget is not None:
    class _Images(QQuickImageProvider):
        """Immagini e testi dei layer (QImage) per gli elementi Image della scena."""

        def __init__(self):
            super().__init__(QQuickImageProvider.Image)
            self.images = {}

        def requestImage(self, ident, size, requested):
            key = ident.rsplit("/", 1)[0]
            img = self.images.get(key)
            return img if img is not None else QImage(1, 1, QImage.Format_ARGB32_Premultiplied)

    class _Overlay(QWidget):
        """Griglia di prova e maniglie dei 4 angoli sopra la scena (in modifica della geometria)."""

        def __init__(self, out):
            super().__init__(out)
            self.out = out
            self.setAttribute(Qt.WA_TransparentForMouseEvents)
            self.setAttribute(Qt.WA_NoSystemBackground)
            self.setAttribute(Qt.WA_TranslucentBackground)

        def paintEvent(self, _e):
            if not (self.out.edit_mode or self.out.comp.grid):
                return
            p = QPainter(self)
            render(p, self.out.comp, self.width(), self.height(), handles=self.out.edit_mode,
                   active_corner=self.out.drag, layers=[])
            p.end()

    class QuickOutput(_OutputMixin, QQuickWidget):
        """Finestra di uscita su GPU. Stesse funzioni della finestra classica (schermo, schermo intero, angoli)."""
        cornersChanged = Signal()
        fallbackRequested = Signal(str)       # niente GPU: tornare al motore classico (motivo)

        def __init__(self, comp):
            QQuickWidget.__init__(self, None)
            self.setWindowFlags(Qt.Window)
            self.setResizeMode(QQuickWidget.SizeRootObjectToView)
            self.setClearColor(Qt.black)
            self.images = _Images()
            self.engine().addImageProvider("cs", self.images)
            self.setSource(QUrl.fromLocalFile(os.path.join(QML_DIR, "output.qml")))
            self.root = self.rootObject()
            self.layer_comp = QQmlComponent(self.engine(), QUrl.fromLocalFile(os.path.join(QML_DIR, "layer.qml")))
            # ritagli della correzione dei gruppi (contenitori che tagliano il layer)
            self.clip_comp = QQmlComponent(self.engine(), QUrl.fromLocalFile(os.path.join(QML_DIR, "groupclip.qml")))
            self.items = {}                   # chiave layer -> (elemento, sink video, ultimo fotogramma/immagine)
            self.gen = 0
            self.engine_name = "quick"
            self.api_checked = False
            self._init_output(comp)
            comp.listeners.remove(self.update)
            comp.listeners.append(self.sync)
            self.overlay = _Overlay(self)
            self.overlay.resize(self.size())
            self.sceneGraphError.connect(lambda _e, msg: self.fallbackRequested.emit(msg))
            qw = self.quickWindow()
            qw.beforeRendering.connect(self._t_start, Qt.DirectConnection)
            qw.afterRendering.connect(self._t_end, Qt.DirectConnection)
            self._t0 = None
            if self.status() != QQuickWidget.Ready or self.layer_comp.isError():
                msg = "; ".join(e.toString() for e in list(self.errors()) + list(self.layer_comp.errors()))
                QTimer.singleShot(0, lambda: self.fallbackRequested.emit(msg or "QML"))

        # ---- diagnostica (stessi valori della finestra classica)
        def _t_start(self):
            import time as _t
            self._t0 = _t.perf_counter()
            if "_gpu" not in self.__dict__:          # thread di rendering: il contesto OpenGL della scena è corrente
                from PySide6.QtGui import QOpenGLContext
                from .video_output import gl_strings, gpu_record
                ctx = QOpenGLContext.currentContext()
                self._gpu = gpu_record(gl_strings(ctx), self.api_name()) if ctx is not None else None

        def gpu_used(self):
            """Scheda video della scena (None con Vulkan / Metal / Direct3D: si usa quella vista da OpenGL)."""
            return self.__dict__.get("_gpu")

        def _t_end(self):
            import time as _t
            pend = self.__dict__.pop("_live_pending", None)
            if pend:                                  # ingressi dal vivo: fotogrammi appena disegnati
                from .live_video import note_shown
                note_shown(pend)
            if self._t0 is None:
                return
            dt = _t.perf_counter() - self._t0
            st = self.__dict__.setdefault("_diag", {"avg": 0.0, "max": 0.0, "n": 0, "total": 0,
                                                    "t0": _t.monotonic(), "fps": 0.0})
            st["avg"] = dt if st["total"] == 0 else st["avg"] * 0.9 + dt * 0.1
            st["max"] = max(st["max"], dt)
            st["n"] += 1
            st["total"] += 1
            now = _t.monotonic()
            if now - st["t0"] >= 1.0:
                st["fps"] = st["n"] / (now - st["t0"])
                st["n"], st["t0"] = 0, now

        def graphics_api(self):
            try:
                return self.quickWindow().rendererInterface().graphicsApi()
            except Exception:
                return None

        def api_name(self):
            api = self.graphics_api()
            return getattr(api, "name", str(api)) if api is not None else "?"

        # ---- eventi della finestra
        def resizeEvent(self, e):
            QQuickWidget.resizeEvent(self, e)
            self.overlay.resize(self.size())
            self.sync()

        def update(self):
            self.overlay.update()
            self.sync()

        def set_edit_mode(self, on):
            _OutputMixin.set_edit_mode(self, on)
            self.overlay.update()

        def mousePressEvent(self, e):
            _OutputMixin.mousePressEvent(self, e)
            self.overlay.update()

        def mouseMoveEvent(self, e):
            _OutputMixin.mouseMoveEvent(self, e)
            self.overlay.update()

        def mouseReleaseEvent(self, e):
            _OutputMixin.mouseReleaseEvent(self, e)
            self.overlay.update()

        # ---- scena
        def _comp(self, name):
            """Componenti QML usati solo quando servono (maschere): se non si caricano, uscita classica."""
            attr = "_c_" + name.replace(".", "_")
            comp = getattr(self, attr, None)
            if comp is None:
                comp = QQmlComponent(self.engine(), QUrl.fromLocalFile(os.path.join(QML_DIR, name)))
                setattr(self, attr, comp)
            return comp

        def _drop(self, it):
            it["obj"].setProperty("visible", False)
            it["obj"].deleteLater()
            for c in it["clips"]:
                c.setProperty("visible", False)
                c.deleteLater()

        def _item(self, key, masked=False):
            it = self.items.get(key)
            if it is not None and it.get("masked", False) != masked:       # maschera aggiunta o tolta
                self._drop(self.items.pop(key))
                it = None
            if it is None:
                obj = (self._comp("layer_mask.qml") if masked else self.layer_comp).create()
                if obj is None:
                    self.fallbackRequested.emit("layer_mask.qml (QtQuick.Effects)" if masked else "layer.qml")
                    return None
                obj.setParentItem(self.root)
                obj.setParent(self.root)
                vo = obj.findChild(QObject, "vo")
                img = obj.findChild(QObject, "img")
                sink = vo.property("videoSink") if vo is not None else None
                it = self.items[key] = {"obj": obj, "sink": sink, "img": img, "last": None, "clips": [],
                                        "masked": masked, "mask_keys": {}}
            return it

        def _clips(self, it, clips):
            """Contenitori di ritaglio dei gruppi per un layer: tanti quanti i ritagli, incatenati dal più esterno
            (figlio della scena) al più interno (che contiene il layer). Restituisce l'elemento in cima."""
            have = it["clips"]
            kinds = [x[0] for x in clips]
            if [getattr(c, "_kind", "clip") for c in have] != kinds:      # cambiati: si rifanno
                it["obj"].setParentItem(self.root)
                for c in have:
                    c.setProperty("visible", False)
                    c.deleteLater()
                have.clear()
                it["mask_keys"] = {k: v for k, v in it.get("mask_keys", {}).items() if k == 0}   # fogli rifatti
            while len(have) < len(clips):
                k = kinds[len(have)]
                comp = self._comp("maskbox.qml") if k == "mask" else self.clip_comp
                c = comp.create()
                if c is None:
                    if k == "mask":
                        self.fallbackRequested.emit("maskbox.qml (QtQuick.Effects)")
                    return it["obj"]
                c._kind = k
                c.setParent(self.root)
                have.append(c)
            parent = self.root
            for c, (k, rect, t, _o) in zip(reversed(have), reversed(clips)):     # dal più esterno
                c.setParentItem(parent)
                c.setProperty("width", rect.width())
                c.setProperty("height", rect.height())
                c.setProperty("m", qt_matrix(t))
                parent = c.findChild(QObject, "sheet") if k == "mask" else c
            it["obj"].setParentItem(parent)
            return have[-1] if have else it["obj"]

        def _set_mask(self, it, lay, target, owner, w, h, ref_w, slot=0):
            """Immagine della maschera (della cue o di un gruppo) per il layer o un suo foglio: si ricarica solo se
            cambia."""
            from .masks import _key, mask_image
            key = (_key(owner), bool(getattr(owner, "mask_invert", False)), int(w), int(h), round(float(ref_w), 1))
            keys = it.setdefault("mask_keys", {})
            if keys.get(slot) == key:
                return
            keys[slot] = key
            mkey = f"mask:{lay.key}:{slot}"
            self.images.images[mkey] = mask_image(owner, w, h, ref_w, gpu=True)
            self.gen += 1
            target.setProperty("maskSrc", f"image://cs/{mkey}/{self.gen}")

        def sync(self):
            """Porta la scena allo stato del compositore (chiamata a ogni cambiamento dei layer)."""
            if not self.isVisible():
                return
            if not self.api_checked and self.graphics_api() is not None:
                self.api_checked = True
                if self.graphics_api() == QSGRendererInterface.Software:
                    self.fallbackRequested.emit("Qt Quick: renderer software (nessuna GPU)")
                    return
            comp = self.comp
            W, H = max(1, self.width()), max(1, self.height())
            seen = set()
            live = [lay.image for lay in comp.output_layers()
                    if isinstance(lay.image, FrameRef) and lay.image.t is not None]
            if live:
                self._live_pending = live
            for lay in comp.output_layers():
                img = lay.image
                if img is None or img.isNull():
                    continue
                c = lay.cue
                has_m = c is not None and bool(getattr(c, "mask", None))
                img_mask = has_m and getattr(c, "mask_space", "image") != "screen"
                it = self._item(lay.key, img_mask)
                if it is None:
                    return
                seen.add(lay.key)
                obj = it["obj"]
                src, m, clips = layer_chain(lay, img, W, H, comp.out_size, comp.corners)
                top = self._clips(it, clips) if (clips or it["clips"]) else obj
                if img_mask:                 # maschera che segue l'immagine: sul riquadro ritagliato
                    self._set_mask(it, lay, obj, c, max(1, src.width()), max(1, src.height()), max(1, src.width()))
                ref_w = comp.out_size[0] if comp.out_size else W
                for i, (box, (kind, _r, _t, owner)) in enumerate(zip(it["clips"], clips)):
                    if kind == "mask" and getattr(box, "_kind", "") == "mask":     # fogli: della cue o dei gruppi
                        self._set_mask(it, lay, box, owner, W, H, ref_w, i + 1)
                video = isinstance(img, FrameRef)
                obj.setProperty("isVideo", video)
                obj.setProperty("srcX", src.x())
                obj.setProperty("srcY", src.y())
                obj.setProperty("fullW", float(img.width()))
                obj.setProperty("fullH", float(img.height()))
                obj.setProperty("width", src.width())
                obj.setProperty("height", src.height())
                obj.setProperty("m", qt_matrix(m))
                op = float(lay.opacity) * groups_opacity(layer_groups(lay))
                obj.setProperty("opacity", max(0.0, min(1.0, op)))
                obj.setProperty("visible", op > 0.001)
                top.setProperty("z", float(lay.z) * 1e6 + float(lay.order % 1000000))
                if it["last"] is not img:
                    it["last"] = img
                    if video:
                        if it["sink"] is not None:
                            it["sink"].setVideoFrame(img.frame)
                    else:
                        self.gen += 1
                        self.images.images[lay.key] = img
                        it["img"].setProperty("source", f"image://cs/{lay.key}/{self.gen}")
            for key in [k for k in self.items if k not in seen]:
                it = self.items.pop(key)
                self.images.images.pop(key, None)
                self.images.images.pop(f"mask:{key}", None)
                self._drop(it)
            self.overlay.update()

        def place_on_screen(self, screen, fullscreen):
            _OutputMixin.place_on_screen(self, screen, fullscreen)
            QTimer.singleShot(0, self.sync)
else:
    QuickOutput = None
