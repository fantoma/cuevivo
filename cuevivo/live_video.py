"""Ingressi video dal vivo: schede di acquisizione UVC e webcam (Qt Multimedia: V4L2 su Linux, Media Foundation
su Windows, AVFoundation su macOS), più una sorgente di prova interna (barre e orologio) per programmare senza
scheda.

- Gli ingressi sono nelle impostazioni dello show (settings["video_inputs"]): nome, scheda (riconosciuta per
  identità, poi per nome), formato (risoluzione, fps, tipo di pixel), audio (scheda, canali), ritardo dell'audio
  per il lip sync e ritardo del display. Le cue «Ingresso video» scelgono un ingresso.
- Una scheda si apre una volta sola: più cue sullo stesso ingresso condividono l'acquisizione (conteggio).
  L'audio idem: un LiveInput per ingresso, una coda (LiveTap) per cue.
- Ogni fotogramma arriva come FrameRef con l'istante di arrivo: le uscite annotano quando lo mostrano, così si
  misura la latenza interna (arrivo → a schermo). La latenza «vera», dall'uscita del segnale al suo ritorno, si
  misura con la calibrazione in loop (Calibrator): lampo sull'uscita video e beep sull'uscita audio, riportati
  all'ingresso con i cavi; la differenza video − audio è il ritardo da dare all'audio.
"""
import collections
import math
import threading
import time

import numpy as np
from PySide6.QtCore import QObject, QTimer, Signal

from .i18n import tr

TEST_ID = "__test__"           # sorgente di prova interna
TEST_FORMATS = [(1280, 720, 30.0), (1920, 1080, 30.0), (640, 360, 25.0)]


class LiveError(Exception):
    pass


# ------------------------------------------------------------------ dispositivi e formati
def pixel_name(pf):
    name = getattr(pf, "name", None) or str(pf)
    name = name.split(".")[-1].replace("Format_", "")
    return {"Jpeg": "MJPEG", "YUYV": "YUYV", "UYVY": "UYVY", "NV12": "NV12", "NV21": "NV21",
            "YUV420P": "I420", "P010": "P010"}.get(name, name)


def format_label(f):
    return f"{int(f['w'])}×{int(f['h'])} · {float(f['fps']):g} fps · {f.get('pixel') or '?'}"


def list_devices():
    """[{id, name, formats: [{w, h, fps, pixel}]}]: prima la sorgente di prova, poi le schede del sistema."""
    out = [{"id": TEST_ID, "name": tr("Barre di prova (senza scheda)"),
            "formats": [{"w": w, "h": h, "fps": f, "pixel": "RGB"} for w, h, f in TEST_FORMATS]}]
    try:
        from PySide6.QtMultimedia import QMediaDevices
        devs = QMediaDevices.videoInputs()
    except Exception:  # noqa: BLE001 - Qt Multimedia senza backend
        return out
    for d in devs:
        fmts, seen = [], set()
        for f in d.videoFormats():
            r = f.resolution()
            item = {"w": r.width(), "h": r.height(), "fps": round(float(f.maxFrameRate()), 2),
                    "pixel": pixel_name(f.pixelFormat())}
            k = (item["w"], item["h"], item["fps"], item["pixel"])
            if k not in seen and item["w"] > 0:
                seen.add(k)
                fmts.append(item)
        fmts.sort(key=lambda f: (-f["w"] * f["h"], -f["fps"], f["pixel"] == "MJPEG"))
        out.append({"id": bytes(d.id()).hex(), "name": d.description(), "formats": fmts})
    return out


def _find_device(spec):
    """QCameraDevice dell'ingresso: per identità, poi per nome (la stessa scheda in un'altra porta USB)."""
    from PySide6.QtMultimedia import QMediaDevices
    devs = list(QMediaDevices.videoInputs())
    want = str(spec.get("device") or "")
    for d in devs:
        if bytes(d.id()).hex() == want:
            return d
    name = str(spec.get("device_name") or "")
    for d in devs:
        if name and d.description() == name:
            return d
    return None


def _pick_format(dev, spec):
    """Formato della scheda più vicino a quello scelto (risoluzione, fps, tipo di pixel)."""
    fmts = list(dev.videoFormats())
    if not fmts:
        return None
    w, h = int(spec.get("width") or 0), int(spec.get("height") or 0)
    fps = float(spec.get("fps") or 0)
    pix = str(spec.get("pixel") or "")

    def score(f):
        r = f.resolution()
        return (abs(r.width() * r.height() - w * h) if w else -r.width() * r.height(),
                abs(float(f.maxFrameRate()) - fps) if fps else -float(f.maxFrameRate()),
                0 if (not pix or pixel_name(f.pixelFormat()) == pix) else 1)
    return min(fmts, key=score)


def frame_from_image(img):
    """QVideoFrame da un QImage (sorgente di prova)."""
    from PySide6.QtGui import QImage
    from PySide6.QtMultimedia import QVideoFrame, QVideoFrameFormat
    img = img.convertToFormat(QImage.Format_RGBX8888)
    try:
        return QVideoFrame(img)                       # Qt ≥ 6.8
    except TypeError:
        fmt = QVideoFrameFormat(img.size(), QVideoFrameFormat.Format_RGBX8888)
        f = QVideoFrame(fmt)
        if f.map(QVideoFrame.WriteOnly):
            try:
                dst = f.bits(0)
                n = min(len(dst), img.sizeInBytes())
                dst[:n] = bytes(img.constBits())[:n]
            finally:
                f.unmap()
        return f


# ------------------------------------------------------------------ statistiche
class Stats:
    """Fotogrammi al secondo reali, fotogrammi persi, latenza interna (arrivo → a schermo)."""

    def __init__(self):
        self.frames = 0
        self.lost = 0
        self.fps = 0.0
        self.nominal = 0.0
        self._last = None
        self._shown = None
        self.disp = collections.deque(maxlen=240)
        self.lock = threading.Lock()

    def arrive(self, t):
        if self._last is not None:
            dt = t - self._last
            if dt > 0:
                inst = 1.0 / dt
                self.fps = inst if self.fps <= 0 else self.fps * 0.9 + inst * 0.1
                ref = self.nominal or self.fps
                if ref > 0 and dt > 1.8 / ref:
                    self.lost += max(0, int(round(dt * ref)) - 1)
        self._last = t
        self.frames += 1

    def shown(self, ref, now=None):
        """Un'uscita ha mostrato il fotogramma (una volta per fotogramma)."""
        if ref is self._shown or ref.t is None:
            return
        self._shown = ref
        with self.lock:
            self.disp.append((now or time.monotonic()) - ref.t)

    def display_ms(self):
        with self.lock:
            v = sorted(self.disp)
        return v[len(v) // 2] * 1000.0 if v else None


def note_shown(refs, now=None):
    """Le uscite chiamano questa funzione con i fotogrammi appena mostrati (FrameRef degli ingressi dal vivo)."""
    now = now or time.monotonic()
    for r in refs:
        src = getattr(r, "src", None)
        if src is not None and getattr(r, "t", None) is not None:
            src.stats.shown(r, now)


def live_refs(layers):
    """FrameRef degli ingressi dal vivo tra le immagini dei layer."""
    from .video_output import FrameRef
    return [lay.image for lay in layers if isinstance(lay.image, FrameRef) and lay.image.t is not None]


# ------------------------------------------------------------------ sorgenti
class Source(QObject):
    """Sorgente di fotogrammi: emette FrameRef con l'istante di arrivo."""
    frame = Signal(object)

    def __init__(self, spec):
        super().__init__()
        self.spec = dict(spec)
        self.latest = None
        self.error = ""
        self.stats = Stats()
        self.stats.nominal = float(spec.get("fps") or 0)
        self.hooks = []                # funzione(FrameRef): misure (calibrazione)

    def _deliver(self, f, t=None):
        from .video_output import FrameRef
        ref = FrameRef(f)
        ref.t = t if t is not None else time.monotonic()
        ref.src = self
        self.stats.arrive(ref.t)
        self.latest = ref
        for fn in list(self.hooks):
            try:
                fn(ref)
            except Exception:  # noqa: BLE001
                pass
        self.frame.emit(ref)

    def open(self):
        pass

    def close(self):
        pass

    def active(self):
        return not self.error


class CameraSource(Source):
    """Scheda di acquisizione o webcam tramite Qt Multimedia (QCamera → QVideoSink)."""

    def __init__(self, spec):
        super().__init__(spec)
        self.camera = self.session = self.sink = None

    def open(self):
        from PySide6.QtMultimedia import QCamera, QMediaCaptureSession, QVideoSink
        self.close()
        dev = _find_device(self.spec)
        if dev is None:
            self.error = tr("scheda «{0}» non collegata", self.spec.get("device_name") or self.spec.get("device"))
            return
        cam = QCamera(dev)
        fmt = _pick_format(dev, self.spec)
        if fmt is not None:
            cam.setCameraFormat(fmt)
            self.stats.nominal = float(fmt.maxFrameRate())
        ses = QMediaCaptureSession()
        sink = QVideoSink()
        ses.setCamera(cam)
        ses.setVideoSink(sink)
        sink.videoFrameChanged.connect(self._on_frame)
        cam.errorOccurred.connect(self._on_error)
        self.camera, self.session, self.sink = cam, ses, sink
        self.error = ""
        cam.start()

    def _on_frame(self, f):
        if f.isValid():
            self._deliver(f)

    def _on_error(self, _err, text):
        self.error = text or tr("errore della scheda")

    def active(self):
        return self.camera is not None and not self.error and self.camera.isActive()

    def close(self):
        cam, ses, sink = self.camera, self.session, self.sink
        self.camera = self.session = self.sink = None
        if cam is not None:
            try:
                sink.videoFrameChanged.disconnect(self._on_frame)
            except (RuntimeError, TypeError):
                pass
            cam.stop()
            for o in (sink, ses, cam):
                QTimer.singleShot(1500, o.deleteLater)     # Qt Multimedia libera i suoi thread con calma


class TestSource(Source):
    """Barre di colore, una barra che scorre e l'orologio: per programmare senza scheda (e per le prove, con
    level_fn che decide la luminosità del fotogramma)."""

    def __init__(self, spec):
        super().__init__(spec)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.level_fn = None          # funzione(istante) -> grigio 0…255 o None (barre)
        self._bars = None
        self.n = 0

    def open(self):
        fps = float(self.spec.get("fps") or 30.0) or 30.0
        self.stats.nominal = fps
        self.timer.start(max(5, int(round(1000.0 / fps))))
        self.error = ""

    def close(self):
        self.timer.stop()

    def active(self):
        return self.timer.isActive()

    def _image(self, now):
        from PySide6.QtCore import QRectF, Qt
        from PySide6.QtGui import QColor, QFont, QImage, QPainter
        w = max(16, int(self.spec.get("width") or 1280))
        h = max(9, int(self.spec.get("height") or 720))
        lvl = self.level_fn(now) if self.level_fn is not None else None
        if lvl is not None:
            img = QImage(w, h, QImage.Format_RGB32)
            g = max(0, min(255, int(lvl)))
            img.fill(QColor(g, g, g))
            return img
        if self._bars is None or self._bars.width() != w or self._bars.height() != h:
            bars = QImage(w, h, QImage.Format_RGB32)
            p = QPainter(bars)
            cols = [(192, 192, 192), (192, 192, 0), (0, 192, 192), (0, 192, 0), (192, 0, 192), (192, 0, 0),
                    (0, 0, 192)]
            for i, c in enumerate(cols):
                p.fillRect(QRectF(i * w / 7, 0, w / 7 + 1, h * 0.75), QColor(*c))
            p.fillRect(QRectF(0, h * 0.75, w, h * 0.25), QColor(16, 16, 16))
            p.end()
            self._bars = bars
        img = self._bars.copy()
        p = QPainter(img)
        x = (self.n * 8) % w
        p.fillRect(QRectF(x, h * 0.75, max(4, w / 64), h * 0.25), Qt.white)
        p.setPen(Qt.white)
        f = QFont()
        f.setPixelSize(max(10, h // 12))
        p.setFont(f)
        p.drawText(QRectF(0, h * 0.78, w, h * 0.2), Qt.AlignCenter,
                   time.strftime("%H:%M:%S") + f".{int((time.time() % 1) * 10)}  ·  {self.n}")
        p.end()
        return img

    def _tick(self):
        now = time.monotonic()
        self.n += 1
        self._deliver(frame_from_image(self._image(now)), now)


# ------------------------------------------------------------------ ingressi dello show
def default_input(n=1, device=None):
    d = device or {"id": TEST_ID, "name": tr("Barre di prova (senza scheda)"),
                   "formats": [{"w": 1280, "h": 720, "fps": 30.0, "pixel": "RGB"}]}
    f = (d.get("formats") or [{"w": 1280, "h": 720, "fps": 30.0, "pixel": ""}])[0]
    import uuid
    return {"id": uuid.uuid4().hex[:10], "name": tr("Ingresso {0}", n), "device": d["id"], "device_name": d["name"],
            "width": f["w"], "height": f["h"], "fps": f["fps"], "pixel": f.get("pixel", ""),
            "audio": {"on": False, "device": "", "ch": 1, "ch2": 2},
            "audio_delay_ms": 0.0, "display_delay_ms": 0.0, "measured": {}}


class InputManager(QObject):
    """Ingressi dello show: apertura condivisa delle schede (video e audio), riconnessione quando una scheda
    torna, ritardo dell'audio."""
    changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.specs = {}
        self.sources = {}            # id -> [Source, utilizzatori]
        self.audio = {}              # id -> [LiveInput, utilizzatori, firma]
        self._lingering = {}         # id -> QTimer: chiusura rimandata (vedi release)
        self._md = None
        try:
            from PySide6.QtMultimedia import QMediaDevices
            self._md = QMediaDevices(self)
            self._md.videoInputsChanged.connect(self._hotplug)
        except Exception:  # noqa: BLE001
            self._md = None

    # ---- configurazione
    def set_inputs(self, lst):
        old = self.specs
        self.specs = {str(s.get("id")): dict(s) for s in (lst or []) if s.get("id")}
        for iid, ent in list(self.sources.items()):
            new = self.specs.get(iid)
            if new is None:
                continue
            o = old.get(iid) or {}
            if any(o.get(k) != new.get(k) for k in ("device", "device_name", "width", "height", "fps", "pixel")):
                # formato o scheda cambiati: si riapre; le cue in corso si ricollegano (segnale changed)
                old_src = ent[0]
                old_src.close()
                if (new.get("device") == TEST_ID) == isinstance(old_src, TestSource):
                    old_src.spec = dict(new)
                    old_src.stats.nominal = float(new.get("fps") or 0)
                    old_src.open()
                else:
                    src = self._make(new)
                    src.hooks = old_src.hooks
                    ent[0] = src
        for iid, ent in list(self.audio.items()):
            a = (self.specs.get(iid) or {}).get("audio") or {}
            if self._asig(a) != ent[2]:
                ent[0].close()
                ent[0].device, ent[0].ch, ent[0].ch2 = a.get("device") or "", int(a.get("ch") or 1), \
                    int(a.get("ch2") or 0)
                ent[2] = self._asig(a)
                if a.get("on"):
                    ent[0].open()
        self.changed.emit()

    def spec(self, iid):
        return self.specs.get(str(iid or ""))

    def _make(self, spec):
        src = TestSource(spec) if spec.get("device") == TEST_ID else CameraSource(spec)
        src.open()
        return src

    # ---- video
    def acquire(self, iid):
        spec = self.spec(iid)
        if spec is None:
            raise LiveError(tr("ingresso video non trovato (Periferiche › Ingressi video…)"))
        ent = self.sources.get(spec["id"])
        if ent is None:
            ent = self.sources[spec["id"]] = [self._make(spec), 0]
        ent[1] += 1
        t = self._lingering.pop(spec["id"], None)
        if t is not None:
            t.stop()
        return ent[0]

    def source(self, iid):
        ent = self.sources.get(iid)
        return ent[0] if ent is not None else None

    def release(self, iid, linger=0.0):
        """Una cue (o un'anteprima) non usa più l'ingresso. Con linger la scheda resta aperta ancora un po':
        riaprirla costa (fino a un secondo) e chi la rilascia spesso la richiede subito (ispettore ricostruito,
        cue fermata e ripartita)."""
        ent = self.sources.get(iid)
        if ent is None:
            return
        ent[1] -= 1
        if ent[1] > 0:
            return
        if linger > 0:
            t = self._lingering.get(iid)
            if t is None:
                t = self._lingering[iid] = QTimer(self)
                t.setSingleShot(True)
                t.timeout.connect(lambda iid=iid: self._close_if_unused(iid))
            t.start(int(linger * 1000))
            return
        self._close_if_unused(iid)

    def _close_if_unused(self, iid):
        t = self._lingering.pop(iid, None)
        if t is not None:
            t.stop()
            t.deleteLater()
        ent = self.sources.get(iid)
        if ent is not None and ent[1] <= 0:
            ent[0].close()
            self.sources.pop(iid, None)

    # ---- audio
    @staticmethod
    def _asig(a):
        return (bool(a.get("on")), a.get("device") or "", int(a.get("ch") or 1), int(a.get("ch2") or 0))

    def acquire_audio(self, iid):
        """(LiveInput, LiveTap) dell'audio dell'ingresso, o (None, None) se l'ingresso non ha audio."""
        spec = self.spec(iid)
        a = (spec or {}).get("audio") or {}
        if not a.get("on"):
            return None, None
        ent = self.audio.get(spec["id"])
        if ent is None:
            from .audio_input import LiveInput
            live = LiveInput(a.get("device"), a.get("ch"), a.get("ch2"))
            live.open()
            ent = self.audio[spec["id"]] = [live, 0, self._asig(a)]
        ent[1] += 1
        return ent[0], ent[0].tap()

    def release_audio(self, iid, tap):
        ent = self.audio.get(iid)
        if ent is None:
            return
        if tap is not None:
            ent[0].untap(tap)
        ent[1] -= 1
        if ent[1] <= 0:
            ent[0].close()
            self.audio.pop(iid, None)

    def audio_delay(self, iid):
        """Ritardo dell'audio (s) per il lip sync: quello misurato o scelto, più il ritardo del display."""
        s = self.spec(iid) or {}
        return max(0.0, (float(s.get("audio_delay_ms") or 0) + float(s.get("display_delay_ms") or 0)) / 1000.0)

    # ---- schede collegate / staccate
    def _hotplug(self):
        for iid, ent in list(self.sources.items()):
            src = self.source(iid)
            if isinstance(src, CameraSource) and not src.active():
                src.open()
        self.changed.emit()

    def close_all(self):
        for t in self._lingering.values():
            t.stop()
        self._lingering.clear()
        for iid in list(self.sources):
            self.sources.pop(iid)[0].close()
        for iid in list(self.audio):
            self.audio.pop(iid)[0].close()


def status_text(mgr, iid):
    """Stato dal vivo di un ingresso: scheda, fps reali, persi, latenza interna, audio e ritardo."""
    spec = mgr.spec(iid) if mgr is not None else None
    if spec is None:
        return tr("Nessun ingresso scelto.")
    src = mgr.source(spec["id"])
    parts = []
    if src is None:
        parts.append(tr("Ingresso chiuso: si apre quando la cue parte o con la scheda Video / Immagine aperta."))
    elif src.error:
        parts.append("⚠ " + src.error)
    else:
        st = src.stats
        parts.append(tr("{0:.1f} fps reali · {1} fotogrammi persi", st.fps, st.lost))
        d = st.display_ms()
        if d is not None:
            parts.append(tr("latenza interna (arrivo → a schermo) {0:.0f} ms", d))
    a = spec.get("audio") or {}
    if a.get("on"):
        ent = mgr.audio.get(spec["id"])
        if ent is not None and ent[0].error:
            parts.append("⚠ " + tr("audio: {0}", ent[0].error))
        parts.append(tr("ritardo audio {0:.0f} ms", mgr.audio_delay(spec["id"]) * 1000.0))
    else:
        parts.append(tr("ingresso senza audio"))
    m = spec.get("measured") or {}
    if m.get("video_ms") is not None:
        parts.append(tr("ultima misura ({0}): video {1:.0f} ms", m.get("at", ""), m["video_ms"])
                     + (tr(", audio {0:.0f} ms", m["audio_ms"]) if m.get("audio_ms") is not None else ""))
    return " · ".join(parts)


# ------------------------------------------------------------------ calibrazione in loop
def luma(ref):
    """Luminosità media (0…255) di un fotogramma, su una versione piccolissima."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QImage
    img = ref.qimage() if hasattr(ref, "qimage") else ref
    if img is None or img.isNull():
        return None
    small = img.scaled(16, 9, Qt.IgnoreAspectRatio, Qt.FastTransformation).convertToFormat(QImage.Format_Grayscale8)
    a = np.frombuffer(bytes(small.constBits()), np.uint8)[: small.bytesPerLine() * small.height()]
    a = a.reshape(small.height(), small.bytesPerLine())[:, : small.width()]
    return float(a.mean())


def beep(freq=1000.0, dur=0.12):
    n = int(dur * 48000)
    t = np.arange(n) / 48000.0
    env = np.minimum(1.0, np.minimum(t, dur - t) / 0.004)
    x = (0.5 * np.sin(2 * math.pi * freq * t) * env).astype(np.float32)
    return np.stack((x, x), axis=1)


class Calibrator(QObject):
    """Misura in loop: lampo bianco sull'uscita video e beep sull'uscita audio, ripetuti; l'ingresso li riceve
    (cavi dall'uscita all'ingresso) e si calcolano i tempi di andata e ritorno. Risultato: latenza video, audio,
    coda dell'audio dal vivo e differenza = ritardo da dare all'audio."""
    progress = Signal(str)
    finished = Signal(object)

    SETTLE, FLASH, REST = 0.8, 1.5, 0.6
    KEY = "__calib__"

    def __init__(self, ctrl, iid, reps=6):
        super().__init__()
        self.ctrl = ctrl
        self.iid = iid
        self.reps = int(reps)
        self.mgr = ctrl.live_inputs
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._step)
        self.res_v, self.res_a = [], []
        self.blocks = collections.deque()
        self.running = False

    # ---- avvio / fine
    def start(self):
        from PySide6.QtGui import QColor, QImage
        self.src = self.mgr.acquire(self.iid)
        self.live, self.tap = self.mgr.acquire_audio(self.iid)
        self.src.hooks.append(self._on_frame)
        if self.live is not None:
            self.live.listeners.append(self._on_audio)
        self.black = QImage(16, 9, QImage.Format_RGB32)
        self.black.fill(QColor(0, 0, 0))
        self.white = QImage(16, 9, QImage.Format_RGB32)
        self.white.fill(QColor(255, 255, 255))
        comp = self.ctrl.comp
        self.layer = comp.add(self.KEY, 10 ** 6, "stretch")
        self.layer.image = self.black
        self.layer.opacity = 1.0
        comp.changed()
        self.rep = 0
        self.lums = []                 # (istante, luminosità) dei fotogrammi
        self.noise = []
        self._phase("settle")
        self.running = True
        self.timer.start(10)

    def _phase(self, name):
        self.phase = name
        self.t_phase = time.monotonic()

    def stop(self, result=None):
        if not self.running:
            return
        self.running = False
        self.timer.stop()
        try:
            self.src.hooks.remove(self._on_frame)
        except ValueError:
            pass
        if self.live is not None and self._on_audio in self.live.listeners:
            self.live.listeners.remove(self._on_audio)
        self.ctrl.comp.remove(self.KEY, self.layer)
        self.ctrl.audio.remove(self.KEY)
        self.mgr.release_audio(self.iid, self.tap)
        self.mgr.release(self.iid)
        self.finished.emit(result if result is not None else self.result())

    # ---- misure
    def _on_frame(self, ref):
        if self.running:
            v = luma(ref)
            if v is not None:
                self.lums.append((ref.t, v))

    def _on_audio(self, x, t_cap):          # thread audio: solo in coda
        self.blocks.append((t_cap, np.abs(x).max(axis=1)))

    def _audio_onset(self, t_from, thr):
        """Primo campione oltre la soglia dopo t_from (istante), o None."""
        hit = None
        while self.blocks:
            t0, env = self.blocks.popleft()
            if hit is not None:
                continue
            idx = np.nonzero(env > thr)[0]
            for i in idx:
                t = t0 + i / 48000.0
                if t >= t_from:
                    hit = t
                    break
        return hit

    def _step(self):
        now = time.monotonic()
        el = now - self.t_phase
        if self.phase == "settle":
            if el >= self.SETTLE:
                base = [v for _t, v in self.lums] or [0.0]
                self.base = float(np.median(base))
                env = [float(e.max()) for _t, e in list(self.blocks)] or [0.0]
                self.blocks.clear()
                self.thr_a = max(0.05, 6.0 * float(np.median(env)))
                self.lums.clear()
                self._flash()
        elif self.phase == "flash":
            if self.t_v is None:
                for t, v in self.lums:
                    if t >= self.t_flash and v >= self.base + max(30.0, 0.35 * (255.0 - self.base)):
                        self.t_v = t
                        break
                self.lums = [x for x in self.lums if x[0] > now - 0.5]
            if self.t_a is None and self.beep_voice is not None and self.beep_voice.t_mix is not None:
                if self.t_beep is None:
                    lat = self.ctrl.audio.latency(self.beep_voice.out_key) if self.beep_voice.out_key else 0.0
                    self.t_beep = self.beep_voice.t_mix + float(lat or 0.0)
                self.t_a = self._audio_onset(self.t_beep - 0.02, self.thr_a)
            need_a = self.live is not None
            if (self.t_v is not None and (self.t_a is not None or not need_a)) or el >= self.FLASH:
                if self.t_v is not None:
                    self.res_v.append(self.t_v - self.t_flash)
                if self.t_a is not None:
                    self.res_a.append(self.t_a - self.t_beep)
                self.layer.image = self.black
                self.ctrl.comp.changed()
                self.rep += 1
                self.progress.emit(tr("Misura {0} di {1}…", self.rep, self.reps))
                self._phase("rest")
        elif self.phase == "rest":
            self.blocks.clear()
            if el >= self.REST:
                if self.rep >= self.reps:
                    self.stop()
                else:
                    self.lums.clear()
                    self._flash()

    def _flash(self):
        from .audio_engine import MarkVoice
        self.t_v = self.t_a = self.t_beep = None
        self.beep_voice = None
        if self.live is not None:
            v = MarkVoice(beep(), 0.0, 0.0, False, 0.0, 0.0, 0, 1.0, None, 0.0, 0.0)
            self.ctrl.audio.remove(self.KEY)
            self.ctrl.audio.play(self.KEY, v, None)
            self.beep_voice = v
        self.layer.image = self.white
        self.t_flash = time.monotonic()
        self.ctrl.comp.changed()
        self._phase("flash")

    def result(self):
        def med(v):
            return float(np.median(v)) * 1000.0 if v else None

        def spread(v):
            return (max(v) - min(v)) * 1000.0 if len(v) > 1 else 0.0
        vid, aud = med(self.res_v), med(self.res_a)
        queue = (self.tap.lag * 1000.0) if self.tap is not None else 0.0
        r = {"video_ms": vid, "audio_ms": aud, "queue_ms": queue, "n_video": len(self.res_v),
             "n_audio": len(self.res_a), "jitter_video_ms": spread(self.res_v), "jitter_audio_ms": spread(self.res_a),
             "at": time.strftime("%Y-%m-%d %H:%M")}
        if vid is not None and aud is not None:
            r["diff_ms"] = vid - (aud + queue)
        r["ok"] = vid is not None and (aud is not None or self.live is None)
        return r


def result_text(r):
    """Testo del risultato della calibrazione."""
    if not r:
        return ""
    parts = []
    if r.get("video_ms") is None:
        return tr("Lampo non visto dall'ingresso: collega l'uscita video all'ingresso e riprova.")
    parts.append(tr("Video: {0:.0f} ms (±{1:.0f})", r["video_ms"], r.get("jitter_video_ms", 0) / 2))
    if r.get("audio_ms") is not None:
        parts.append(tr("Audio: {0:.0f} ms (±{1:.0f}) + coda {2:.0f} ms", r["audio_ms"],
                        r.get("jitter_audio_ms", 0) / 2, r.get("queue_ms", 0)))
    elif r.get("n_audio", 0) == 0 and r.get("audio_ms") is None and "diff_ms" not in r:
        parts.append(tr("Audio: beep non sentito (o ingresso senza audio)"))
    if r.get("diff_ms") is not None:
        d = r["diff_ms"]
        if d >= 0:
            parts.append(tr("Il video arriva {0:.0f} ms dopo l'audio: ritardo audio consigliato {0:.0f} ms", d))
        else:
            parts.append(tr("L'audio arriva {0:.0f} ms dopo il video: non si può compensare ritardando l'audio",
                            -d))
    return "\n".join(parts)
