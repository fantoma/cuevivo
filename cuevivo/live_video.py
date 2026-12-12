"""Ingressi video dal vivo: schede di acquisizione UVC e webcam (Qt Multimedia: V4L2 su Linux, Media Foundation
su Windows, AVFoundation su macOS), flussi di rete (RTSP di telecamere IP ed encoder, SRT, RTMP, HTTP: letti con
ffmpeg a bassa latenza, audio del flusso compreso) e una sorgente di prova interna (barre e orologio) per
programmare senza scheda.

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
from PySide6.QtCore import QObject, Qt, QThread, QTimer, Signal

from .i18n import tr

TEST_ID = "__test__"           # sorgente di prova interna
NET_ID = "__net__"             # flusso di rete (indirizzo in spec["url"])
STREAM_AUDIO = "__stream__"    # audio dell'ingresso: quello del flusso di rete (non una scheda audio)
NET_SCHEMES = ("rtsp", "rtsps", "rtmp", "rtmps", "srt", "udp", "rtp", "http", "https", "tcp")
# l'uscita disegna con il processore (motore classico): ogni fotogramma serve come QImage, convertito nel thread
# dell'ingresso; con l'uscita su GPU solo i fotogrammi compressi (MJPEG) si decodificano lì (lo imposta make_output)
CPU_IMAGES = False
PREVIEW_EVERY = 0.1            # miniature per anteprime e pannelli al più ogni 100 ms (fuori dal thread della GUI)
THUMB_W = 640                  # larghezza delle miniature (anteprima dell'uscita, pannelli dell'ispettore)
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
            "formats": [{"w": w, "h": h, "fps": f, "pixel": "RGB"} for w, h, f in TEST_FORMATS]},
           {"id": NET_ID, "name": tr("Flusso di rete (RTSP, SRT, RTMP…)"), "formats": []}]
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


try:
    import PIL.Image as _PILImage          # decodifica MJPEG senza il GIL (vedi CameraSource.convert)
    HAVE_PIL = True
except Exception:  # noqa: BLE001
    _PILImage = None
    HAVE_PIL = False


def jpeg_bytes(f):
    """Dati JPEG di un fotogramma MJPEG (copia breve)."""
    from PySide6.QtMultimedia import QVideoFrame
    try:
        mode = QVideoFrame.MapMode.ReadOnly
    except AttributeError:
        mode = QVideoFrame.ReadOnly
    if not f.map(mode):
        return None
    try:
        n = f.mappedBytes(0)
        return bytes(f.bits(0))[:n] if n > 0 else None
    finally:
        f.unmap()


def decode_jpeg(data):
    """QImage (RGBX) da dati JPEG con Pillow: la decodifica lascia libero il GIL. None se non si riesce."""
    if not data or not HAVE_PIL:
        return None
    import io
    from PySide6.QtGui import QImage
    try:
        im = _PILImage.open(io.BytesIO(data))
        im.load()
        if im.mode != "RGB":
            im = im.convert("RGB")
        w, h = im.size
        raw = im.tobytes("raw", "RGBX")
        return QImage(raw, w, h, w * 4, QImage.Format_RGBX8888).copy()
    except Exception:  # noqa: BLE001 - fotogramma rovinato: si prova con Qt
        return None


def make_thumb(img, width=THUMB_W):
    """Miniatura per le anteprime (riduzione veloce: è piccola e si ridisegna spesso)."""
    from PySide6.QtCore import Qt as _Qt
    if img is None or img.isNull() or img.width() <= width:
        return img
    return img.scaledToWidth(width, _Qt.FastTransformation)


def best_format(dev, spec):
    """Formato della scheda (dall'elenco di list_devices) più vicino a quello dell'ingresso."""
    fmts = dev.get("formats") or [{"w": 1280, "h": 720, "fps": 30.0, "pixel": ""}]
    w, h = int(spec.get("width") or 0), int(spec.get("height") or 0)
    fps = float(spec.get("fps") or 0)
    pix = spec.get("pixel") or ""
    return min(fmts, key=lambda f: (abs(f["w"] * f["h"] - w * h), abs(float(f["fps"]) - fps),
                                    0 if f.get("pixel") == pix else 1))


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
    """Fotogrammi al secondo reali (contati su una finestra di 2 s, all'arrivo dalla scheda), fotogrammi persi
    (buchi più lunghi di 1,8 volte l'intervallo tipico), scartati (arrivati ma superati da uno più nuovo prima di
    essere mostrati), tempo di conversione, latenza interna (arrivo → a schermo)."""

    WINDOW = 2.0

    def __init__(self):
        self.frames = 0
        self.lost = 0
        self.dropped = 0              # scartati perché l'uscita o la decodifica non stavano al passo
        self.decode_ms = 0.0          # conversione / decodifica di un fotogramma (media, nel thread dell'ingresso)
        self.nominal = 0.0
        self.gui_thread = None        # i fotogrammi arrivano nel thread della GUI (dipende dal backend di Qt)
        self._times = collections.deque()
        self._shown = None
        self.disp = collections.deque(maxlen=240)
        self.lock = threading.Lock()

    def arrive(self, t):
        with self.lock:
            q = self._times
            if len(q) >= 8:
                iv = sorted(b - a for a, b in zip(list(q)[-9:], list(q)[-8:]))
                typical = iv[len(iv) // 2]
                gap = t - q[-1]
                if typical > 0 and gap > 1.8 * typical:
                    self.lost += max(0, int(round(gap / typical)) - 1)
            q.append(t)
            while q and t - q[0] > self.WINDOW:
                q.popleft()
            self.frames += 1

    @property
    def fps(self):
        with self.lock:
            q = self._times
            if len(q) < 2 or q[-1] - q[0] <= 0:
                return 0.0
            if time.monotonic() - q[-1] > 1.0:      # non arriva più niente
                return 0.0
            return (len(q) - 1) / (q[-1] - q[0])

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


class NetStats(Stats):
    """Statistiche di un flusso di rete: i fotogrammi arrivano a gruppi (pacchetti, buffer di ffmpeg), quindi un
    buco tra due arrivi non vuol dire un fotogramma perso. Persi = quelli che mancano rispetto agli fps del
    flusso, contati dall'inizio (o dall'ultimo azzeramento)."""

    def __init__(self):
        super().__init__()
        self._t0 = None
        self._n0 = 0

    def arrive(self, t):
        with self.lock:
            q = self._times
            q.append(t)
            while q and t - q[0] > self.WINDOW:
                q.popleft()
            self.frames += 1
            if self._t0 is None:
                self._t0, self._n0 = t, self.frames
            elif self.nominal > 0:
                expected = (t - self._t0) * self.nominal
                got = self.frames - self._n0
                self.lost = max(self.lost, int(expected - got - 2))      # 2 di tolleranza per il ritmo

    def restart(self):
        with self.lock:
            self._times.clear()
            self._t0 = None
            self.lost = 0
        self.dropped = 0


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

    counts_arrivals = False            # True: le statistiche contano gli arrivi già dove arrivano (altro thread)

    def _deliver(self, f, t=None, img=None):
        from .video_output import FrameRef
        ref = FrameRef(f)
        ref.t = t if t is not None else time.monotonic()
        ref.src = self
        if img is not None:
            ref._img = img                 # già convertito (thread dell'ingresso o sorgente di prova)
        if not self.counts_arrivals:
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


def quiet_jpeg():
    """Molte schede USB economiche mettono dei byte di riempimento in fondo a ogni fotogramma MJPEG: libjpeg li
    segnala («Corrupt JPEG data: N extraneous bytes before marker 0xd9») a ogni fotogramma, ma l'immagine è
    intera. Quegli avvisi si tacciono (le variabili QT_LOGGING_RULES dell'utente valgono comunque)."""
    from PySide6.QtCore import QLoggingCategory
    QLoggingCategory.setFilterRules("qt.gui.imageio.jpeg.warning=false")


class CameraSource(Source):
    """Scheda di acquisizione o webcam tramite Qt Multimedia (QCamera → QVideoSink).

    I fotogrammi arrivano nel thread di Qt Multimedia e non passano dalla coda degli eventi uno per uno: si tiene
    solo l'ultimo («casella»), la GUI lo prende quando può e quelli rimasti indietro si scartano. La decodifica dei
    fotogrammi compressi (MJPEG) e la conversione in QImage (uscita classica, anteprime) si fanno in un thread a
    parte, anche lì tenendo solo l'ultimo: se l'ingresso corre più dell'uscita si perdono fotogrammi
    dell'ingresso, mai la fluidità dell'uscita né l'interfaccia."""
    _wake = Signal()
    counts_arrivals = True

    def __init__(self, spec):
        super().__init__(spec)
        self.camera = self.session = self.sink = None
        self.thread = None
        self.threaded = False
        self.fallback = False          # il thread proprio non funzionava: scheda nel thread dell'interfaccia
        self._watch_frames = 0
        self.last_img = None           # ultimo QImage convertito (anteprime con l'uscita su GPU)
        self._last_img_t = 0.0
        self.thumb = None              # miniatura recente (anteprime: video_output.draw_layer con preview)
        self._thumb_t = 0.0
        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._pending = None           # (fotogramma, istante, QImage o None) per la GUI
        self._posted = False
        self._job = None               # (fotogramma, istante, da consegnare) per il thread di conversione
        self._worker = None
        self._stop = False
        self._wake.connect(self._drain, Qt.QueuedConnection)

    def open(self, threaded=None):
        """Apre la scheda. threaded: la scheda vive in un thread suo (con il suo ciclo di eventi), così i
        fotogrammi arrivano lì anche con i backend che leggono la scheda nel thread in cui è stata creata (Linux:
        V4L2 di Qt legge con un QSocketNotifier). Se lì non arriva nulla entro qualche secondo, si riapre nel
        thread dell'interfaccia (ripiego). CUEVIVO_CAMERA_GUI_THREAD=1: sempre nell'interfaccia."""
        from PySide6.QtMultimedia import QCamera, QMediaCaptureSession, QVideoSink
        quiet_jpeg()
        self.close()
        dev = _find_device(self.spec)
        if dev is None:
            self.error = tr("scheda «{0}» non collegata", self.spec.get("device_name") or self.spec.get("device"))
            return
        fmt = _pick_format(dev, self.spec)
        if fmt is not None:
            self.stats.nominal = float(fmt.maxFrameRate())
        self.error = ""
        self._start_worker()
        if threaded is None:
            from .appinfo import env
            threaded = str(env("CAMERA_GUI_THREAD", "") or "").strip() in ("", "0")
        self.threaded = bool(threaded)
        if self.threaded:
            th = _CamThread(self, dev, fmt)
            self.thread = th
            th.start()
            self._watch_frames = self.stats.frames
            QTimer.singleShot(4000, self._check_thread)
            return
        cam = QCamera(dev)
        if fmt is not None:
            cam.setCameraFormat(fmt)
        ses = QMediaCaptureSession()
        sink = QVideoSink()
        ses.setCamera(cam)
        ses.setVideoSink(sink)
        sink.videoFrameChanged.connect(self.incoming, Qt.DirectConnection)
        cam.errorOccurred.connect(self._on_error)
        self.camera, self.session, self.sink = cam, ses, sink
        cam.start()

    def _check_thread(self):
        """Scheda nel suo thread ma nessun fotogramma: si riprova nel thread dell'interfaccia."""
        th = getattr(self, "thread", None)
        if th is None or self.stats.frames > self._watch_frames:
            return
        self.fallback = True
        self.open(threaded=False)

    # ---- thread di Qt Multimedia (o delle prove)
    def incoming(self, f, t=None):
        if not f.isValid():
            return
        t = t if t is not None else time.monotonic()
        self.stats.arrive(t)
        self.stats.gui_thread = threading.current_thread() is threading.main_thread()
        from PySide6.QtMultimedia import QVideoFrameFormat
        compressed = f.pixelFormat() == QVideoFrameFormat.Format_Jpeg
        if compressed or CPU_IMAGES:
            self._submit(f, t, True)
            return
        if t - self._last_img_t >= PREVIEW_EVERY and self._job is None:
            self._last_img_t = t
            self._submit(f, t, False)          # solo per le anteprime: la GPU usa il fotogramma così com'è
        self.post(f, t, None)

    def _submit(self, f, t, deliver):
        with self._cond:
            if self._job is not None and self._job[2]:
                self.stats.dropped += 1        # il thread di conversione non sta al passo: vale l'ultimo
            self._job = (f, t, deliver)
            self._cond.notify()

    def post(self, f, t, img):
        """Fotogramma pronto per la GUI: resta solo l'ultimo."""
        with self._lock:
            if self._pending is not None:
                self.stats.dropped += 1
            self._pending = (f, t, img)
            wake = not self._posted
            self._posted = True
        if wake:
            try:
                self._wake.emit()
            except RuntimeError:
                pass

    # ---- thread di conversione
    def _start_worker(self):
        with self._cond:
            self._stop = False                   # anche se il thread stava per uscire (riapertura)
        if self._worker is not None and self._worker.is_alive():
            return
        self._worker = threading.Thread(target=self._work, name="live-video-decode", daemon=True)
        self._worker.start()

    def _work(self):
        while True:
            with self._cond:
                while self._job is None and not self._stop:
                    self._cond.wait(0.5)
                if self._stop:
                    return
                f, t, deliver = self._job
                self._job = None
            t0 = time.perf_counter()
            try:
                img = self.convert(f)
            except Exception:  # noqa: BLE001 - un fotogramma rovinato non ferma l'ingresso
                img = None
            dt = (time.perf_counter() - t0) * 1000.0
            self.stats.decode_ms = dt if self.stats.decode_ms <= 0 else self.stats.decode_ms * 0.9 + dt * 0.1
            if img is None or img.isNull():
                continue
            self.last_img = img
            if t - self._thumb_t >= PREVIEW_EVERY:
                self._thumb_t = t
                self.thumb = make_thumb(img)
            if deliver:
                out = f
                from PySide6.QtMultimedia import QVideoFrameFormat
                if f.pixelFormat() == QVideoFrameFormat.Format_Jpeg:
                    out = frame_from_image(img)          # la GPU riceve il fotogramma già decodificato
                self.post(out, t, img)

    def convert(self, f):
        """QImage del fotogramma. MJPEG con Pillow, che decodifica senza tenere il GIL di Python: con la
        decodifica di Qt (QVideoFrame.toImage) il thread audio resta fermo per tutta la decodifica (decine di ms
        a 1080p) e servirebbe un buffer audio più grande."""
        from PySide6.QtMultimedia import QVideoFrameFormat
        if f.pixelFormat() == QVideoFrameFormat.Format_Jpeg and HAVE_PIL:
            img = decode_jpeg(jpeg_bytes(f))
            if img is not None:
                self.decoder = "Pillow"
                return img
        self.decoder = "Qt"
        return f.toImage()

    # ---- GUI
    def _drain(self):
        with self._lock:
            p, self._pending = self._pending, None
            self._posted = False
        if p is not None:
            f, t, img = p
            self._deliver(f, t, img)

    def _on_error(self, _err, text):
        self.error = text or tr("errore della scheda")

    def active(self):
        th = getattr(self, "thread", None)
        if th is not None:
            return not self.error and th.isRunning() and th.active
        return self.camera is not None and not self.error and self.camera.isActive()

    def close(self):
        th = getattr(self, "thread", None)
        self.thread = None
        if th is not None:
            th.quit()
            if not th.wait(3000):
                self.error = tr("la scheda non si chiude")
        cam, ses, sink = self.camera, self.session, self.sink
        self.camera = self.session = self.sink = None
        with self._cond:
            self._stop = True
            self._job = None
            self._pending = None
            self._cond.notify()
        if cam is not None:
            try:
                sink.videoFrameChanged.disconnect(self.incoming)
            except (RuntimeError, TypeError):
                pass
            cam.stop()
            for o in (sink, ses, cam):
                QTimer.singleShot(1500, o.deleteLater)     # Qt Multimedia libera i suoi thread con calma


class _CamThread(QThread):
    """Thread della scheda: QCamera, sessione e QVideoSink creati qui, con il ciclo di eventi di questo thread
    (i backend che leggono la scheda con un QSocketNotifier lo fanno qui, non nell'interfaccia)."""

    def __init__(self, owner, dev, fmt):
        super().__init__()
        self.owner = owner
        self.dev = dev
        self.fmt = fmt
        self.active = False

    def run(self):
        from PySide6.QtMultimedia import QCamera, QMediaCaptureSession, QVideoSink
        owner = self.owner
        cam = QCamera(self.dev)
        if self.fmt is not None:
            cam.setCameraFormat(self.fmt)
        ses = QMediaCaptureSession()
        sink = QVideoSink()
        ses.setCamera(cam)
        ses.setVideoSink(sink)

        def frame(f):
            owner.incoming(f)

        def err(_e, text):
            owner.error = text or tr("errore della scheda")

        def act(on):
            self.active = bool(on)
        sink.videoFrameChanged.connect(frame, Qt.DirectConnection)
        cam.errorOccurred.connect(err, Qt.DirectConnection)
        cam.activeChanged.connect(act, Qt.DirectConnection)
        cam.start()
        self.exec()
        try:
            sink.videoFrameChanged.disconnect(frame)
        except (RuntimeError, TypeError):
            pass
        cam.stop()
        self.active = False
        ses.setVideoSink(None)
        ses.setCamera(None)
        import shiboken6
        for o in (ses, sink, cam):               # distrutti in questo thread, dove sono nati
            try:
                shiboken6.delete(o)
            except RuntimeError:
                pass

# ------------------------------------------------------------------ flussi di rete
def redact_url(url):
    """Indirizzo da mostrare (diagnostica, messaggi): senza la password."""
    import re
    return re.sub(r"(://[^:/@\s]+):[^@/\s]*@", r"\1:***@", str(url or ""))


def url_scheme(url):
    u = str(url or "").strip()
    return u.split("://", 1)[0].lower() if "://" in u else ""


def is_network_url(url):
    return url_scheme(url) in NET_SCHEMES


_FF_MAJOR = {}


def ffmpeg_major(ffmpeg):
    """Versione principale di ffmpeg (0 se non si capisce): le opzioni dei flussi sono cambiate con la 5."""
    if ffmpeg not in _FF_MAJOR:
        import re
        import subprocess
        from .system import subprocess_flags
        v = 0
        try:
            out = subprocess.run([ffmpeg, "-hide_banner", "-version"], capture_output=True, timeout=10,
                                 **subprocess_flags()).stdout.decode("utf-8", "replace")
            m = re.search(r"version\s+n?(\d+)\.", out)
            v = int(m.group(1)) if m else 0
        except Exception:  # noqa: BLE001
            v = 0
        _FF_MAJOR[ffmpeg] = v
    return _FF_MAJOR[ffmpeg]


def ffmpeg_args(ffmpeg, spec, audio_port=None, major=None):
    """Comando ffmpeg per un flusso: video grezzo (RGB0) sull'uscita standard, audio del flusso (f32, 48 kHz,
    stereo) su una connessione TCP locale. Buffer al minimo; un file locale (prove, riserva) va a velocità reale
    e in loop."""
    url = str(spec.get("url") or "").strip()
    a = ["-hide_banner", "-nostdin", "-loglevel", "info", "-nostats"]
    if is_network_url(url):
        a += ["-fflags", "nobuffer", "-flags", "low_delay", "-probesize", "500000", "-analyzeduration", "1000000"]
        sch = url_scheme(url)
        if sch in ("rtsp", "rtsps"):
            tr_ = str(spec.get("transport") or "tcp")
            if tr_ in ("tcp", "udp"):
                a += ["-rtsp_transport", tr_]
            major = ffmpeg_major(ffmpeg) if major is None else major
            # µs: un flusso fermo si chiude (e si riprova). Prima della 5 «-timeout» voleva dire «resta in
            # ascolto» (server): lì l'opzione era «-stimeout»; le versioni «master» non hanno un numero
            a += ["-stimeout" if 0 < major < 5 else "-timeout", "5000000"]
        elif sch in ("http", "https", "rtmp", "rtmps", "tcp"):
            a += ["-rw_timeout", "5000000"]
    else:
        a += ["-re", "-stream_loop", "-1"]
    a += ["-i", url, "-map", "0:v:0", "-an", "-sn", "-dn", "-pix_fmt", "rgb0", "-f", "rawvideo", "pipe:1"]
    if audio_port:
        a += ["-map", "0:a:0?", "-vn", "-sn", "-dn", "-ac", "2", "-ar", "48000", "-f", "f32le",
              f"tcp://127.0.0.1:{int(audio_port)}"]
    return [ffmpeg] + a


class NetworkSource(CameraSource):
    """Flusso di rete letto da ffmpeg (incluso nel pacchetto): i fotogrammi arrivano già decodificati
    sull'uscita standard e si leggono in un thread proprio, tenendo solo l'ultimo come per le schede. L'audio del
    flusso, se chiesto, arriva su una connessione TCP locale e va nell'ingresso audio (StreamAudio). Se il
    flusso cade si riprova da soli ogni pochi secondi.

    Con ffmpeg la latenza è quella della rete e della telecamera (decine di ms in locale): il lettore di Qt
    Multimedia ne aggiungeva quasi un secondo."""
    RETRY = 2.0
    START_TIMEOUT = 15.0

    def __init__(self, spec):
        super().__init__(spec)
        self.proc = None
        self.audio_sink = None           # StreamAudio dell'ingresso (InputManager.acquire_audio)
        self.state = ""
        self.size = None
        self.decoder = "ffmpeg"
        self.log = collections.deque(maxlen=30)
        self.stats = NetStats()
        self._settle = None
        self._net_stop = threading.Event()
        self._reader = None

    def wants_audio(self):
        a = self.spec.get("audio") or {}
        return bool(a.get("on")) and (a.get("device") or "") == STREAM_AUDIO

    def open(self, threaded=None):
        self.close()
        from .media import FFMPEG
        url = str(self.spec.get("url") or "").strip()
        if not FFMPEG:
            self.error = tr("ffmpeg non trovato: serve per i flussi di rete")
            return
        if not url or url.endswith("://"):
            self.error = tr("indirizzo del flusso mancante")
            return
        self.error = ""
        self.state = tr("collegamento…")
        self._start_worker()
        self._net_stop = threading.Event()
        self._reader = threading.Thread(target=self._run, args=(FFMPEG, self._net_stop), name="live-net",
                                        daemon=True)
        self._reader.start()

    # ---- thread del flusso
    def _run(self, ffmpeg, stop):
        while not stop.is_set():
            t0 = time.monotonic()
            try:
                self._once(ffmpeg, stop)
            except Exception as e:  # noqa: BLE001 - il thread non deve morire: si riprova
                self.log.append(str(e))
            if stop.is_set():
                break
            err = self._last_error() or tr("il flusso si è interrotto")
            self.error = tr("{0} — riprovo tra {1:.0f} s", err, self.RETRY)
            self.state = tr("interrotto")
            stop.wait(self.RETRY if time.monotonic() - t0 > 1.0 else self.RETRY * 2)

    def _last_error(self):
        keys = ("error", "Error", "failed", "refused", "timed out", "Unauthorized", "not found", "Invalid",
                "No route", "unreachable", "401", "404")
        for line in reversed(self.log):
            if any(k in line for k in keys):
                return redact_url(line.strip())[:200]
        return ""

    def _once(self, ffmpeg, stop):
        import re
        import socket
        import subprocess
        from .system import subprocess_flags
        srv = None
        port = None
        if self.wants_audio():
            srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            srv.bind(("127.0.0.1", 0))
            srv.listen(1)
            srv.settimeout(0.5)
            port = srv.getsockname()[1]
        args = ffmpeg_args(ffmpeg, self.spec, port)
        p = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             bufsize=0, **subprocess_flags())
        self.proc = p
        size_ev = threading.Event()

        def errs():
            try:
                _errs()
            except (ValueError, OSError):
                pass               # flusso chiuso mentre si leggeva (stop): niente da segnalare

        def _errs():
            out_sec = False
            for raw in iter(p.stderr.readline, b""):
                line = raw.decode("utf-8", "replace").rstrip()
                self.log.append(line)
                if line.startswith("Output #0"):
                    out_sec = True
                m = re.search(r"Video: .*?(\d+(?:\.\d+)?) fps", line)
                if m and not out_sec:
                    self.stats.nominal = float(m.group(1))
                if out_sec and self.size is None:
                    m = re.search(r"Video: rawvideo.*?\b(\d{2,5})x(\d{2,5})\b", line)
                    if m:
                        self.size = (int(m.group(1)), int(m.group(2)))
                        size_ev.set()
        self.size = None
        te = threading.Thread(target=errs, name="live-net-log", daemon=True)
        te.start()
        ta = None
        if srv is not None:
            ta = threading.Thread(target=self._audio, args=(srv, p, stop), name="live-net-audio", daemon=True)
            ta.start()
        try:
            t_end = time.monotonic() + self.START_TIMEOUT
            while not size_ev.wait(0.2):
                if stop.is_set() or p.poll() is not None:
                    return
                if time.monotonic() > t_end:
                    self.log.append(tr("nessuna immagine dal flusso entro {0:.0f} s", self.START_TIMEOUT))
                    return
            w, h = self.size
            self._settle = None
            n = w * h * 4
            buf = bytearray(n)
            mv = memoryview(buf)
            self.error = ""
            self.state = tr("in onda {0}×{1}", w, h)
            from PySide6.QtGui import QImage
            while not stop.is_set():
                got = 0
                while got < n:
                    k = p.stdout.readinto(mv[got:])
                    if not k:
                        return
                    got += k
                t = time.monotonic()
                t0 = time.perf_counter()
                img = QImage(bytes(buf), w, h, w * 4, QImage.Format_RGBX8888).copy()
                self.incoming_image(img, t)
                dt = (time.perf_counter() - t0) * 1000.0
                st = self.stats
                st.decode_ms = dt if st.decode_ms <= 0 else st.decode_ms * 0.9 + dt * 0.1
        finally:
            try:
                p.kill()
            except OSError:
                pass
            try:
                p.wait(2)
            except Exception:  # noqa: BLE001
                pass
            for f in (p.stdout, p.stderr):
                try:
                    f.close()
                except OSError:
                    pass
            if srv is not None:
                srv.close()
            if self.proc is p:
                self.proc = None

    SETTLE = 2.0

    def incoming_image(self, img, t):
        """Un fotogramma decodificato (thread del flusso; usato anche dalle prove). All'avvio ffmpeg consegna di
        fila quello che la telecamera aveva già mandato: i primi secondi non contano per persi e scartati."""
        if self._settle is None:
            self._settle = t + self.SETTLE
        elif self._settle and t >= self._settle:
            self._settle = 0.0
            self.stats.restart()                   # la raffica iniziale non conta
        self.stats.arrive(t)
        self.stats.gui_thread = False
        self.last_img = img
        if t - self._thumb_t >= PREVIEW_EVERY:
            self._thumb_t = t
            self.thumb = make_thumb(img)
        self.post(frame_from_image(img), t, img)

    def _audio(self, srv, p, stop):
        conn = None
        while conn is None and not stop.is_set() and p.poll() is None:
            try:
                conn, _ = srv.accept()
            except OSError:
                continue
        if conn is None:
            return
        conn.settimeout(1.0)
        rest = b""
        try:
            while not stop.is_set():
                try:
                    data = conn.recv(16384)
                except OSError:
                    if p.poll() is not None:
                        break
                    continue
                if not data:
                    break
                data = rest + data
                k = len(data) - len(data) % 8               # campioni stereo float32 interi
                rest = data[k:]
                sink = self.audio_sink
                if k and sink is not None:
                    sink.push(np.frombuffer(data[:k], np.float32).reshape(-1, 2).copy())
        finally:
            conn.close()

    def active(self):
        return self.proc is not None and self.proc.poll() is None and not self.error

    def close(self):
        stop = getattr(self, "_net_stop", None)
        if stop is not None:
            stop.set()
        p = getattr(self, "proc", None)
        if p is not None:
            try:
                p.kill()
            except OSError:
                pass
        r = getattr(self, "_reader", None)
        self._reader = None
        if r is not None and r is not threading.current_thread():
            r.join(3.0)
        self.state = ""
        super().close()


class StreamAudio:
    """Audio di un flusso di rete come ingresso audio dello show: stessa coda e stessi lettori (LiveTap) di un
    ingresso della scheda audio, ma i campioni arrivano da NetworkSource."""

    def __new__(cls, *a, **k):
        from .audio_input import LiveInput

        class _StreamAudio(LiveInput):
            def open(self):
                self.error = ""

            def close(self):
                with self.lock:
                    self.buf = np.zeros((0, 2), np.float32)
                    self.primed = False
        obj = _StreamAudio()
        obj.stream_audio = True
        return obj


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
        img = self._image(now)
        self.last_img = img
        if now - getattr(self, "_thumb_t", 0.0) >= PREVIEW_EVERY:
            self._thumb_t = now
            self.thumb = make_thumb(img)
        self._deliver(frame_from_image(img), now, img)


# ------------------------------------------------------------------ ingressi dello show
def default_input(n=1, device=None):
    d = device or {"id": TEST_ID, "name": tr("Barre di prova (senza scheda)"),
                   "formats": [{"w": 1280, "h": 720, "fps": 30.0, "pixel": "RGB"}]}
    f = (d.get("formats") or [{"w": 1280, "h": 720, "fps": 30.0, "pixel": ""}])[0]
    import uuid
    out = {"id": uuid.uuid4().hex[:10], "name": tr("Ingresso {0}", n), "device": d["id"], "device_name": d["name"],
           "width": f["w"], "height": f["h"], "fps": f["fps"], "pixel": f.get("pixel", ""),
           "audio": {"on": False, "device": "", "ch": 1, "ch2": 2},
           "audio_delay_ms": 0.0, "display_delay_ms": 0.0, "measured": {}}
    if d["id"] == NET_ID:
        out.update(url="rtsp://", transport="tcp", width=0, height=0, fps=0, pixel="")
        out["audio"] = {"on": True, "device": STREAM_AUDIO, "ch": 1, "ch2": 2}
    return out


def source_class(spec):
    dev = (spec or {}).get("device")
    return TestSource if dev == TEST_ID else NetworkSource if dev == NET_ID else CameraSource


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
            keys = ("device", "device_name", "width", "height", "fps", "pixel", "url", "transport")
            net_audio = new.get("device") == NET_ID and \
                self._net_audio(o) != self._net_audio(new)          # audio del flusso: ffmpeg da rifare
            if net_audio or any(o.get(k) != new.get(k) for k in keys):
                # formato o scheda cambiati: si riapre; le cue in corso si ricollegano (segnale changed)
                old_src = ent[0]
                old_src.close()
                if type(old_src) is source_class(new):
                    old_src.spec = dict(new)
                    old_src.stats.nominal = float(new.get("fps") or 0)
                    old_src.open()
                else:
                    src = self._make(new)
                    src.hooks = old_src.hooks
                    ent[0] = src
                self._link_audio(iid)
        for iid, ent in list(self.audio.items()):
            a = (self.specs.get(iid) or {}).get("audio") or {}
            if self._asig(a) != ent[2]:
                ent[0].close()
                want_stream = (a.get("device") or "") == STREAM_AUDIO
                if want_stream != bool(getattr(ent[0], "stream_audio", False)):
                    # da scheda audio ad audio del flusso (o il contrario): oggetto nuovo, stessi lettori
                    from .audio_input import LiveInput
                    new = StreamAudio() if want_stream else LiveInput()
                    new.taps, new.listeners = ent[0].taps, ent[0].listeners
                    ent[0] = new
                ent[0].device, ent[0].ch, ent[0].ch2 = a.get("device") or "", int(a.get("ch") or 1), \
                    int(a.get("ch2") or 0)
                ent[2] = self._asig(a)
                if a.get("on"):
                    ent[0].open()
                self._link_audio(iid)
        self.changed.emit()

    def spec(self, iid):
        return self.specs.get(str(iid or ""))

    @staticmethod
    def _net_audio(spec):
        a = (spec or {}).get("audio") or {}
        return bool(a.get("on")) and (a.get("device") or "") == STREAM_AUDIO

    def _make(self, spec):
        src = source_class(spec)(spec)
        ent = self.audio.get(str(spec.get("id")))
        if isinstance(src, NetworkSource) and ent is not None and getattr(ent[0], "stream_audio", False):
            src.audio_sink = ent[0]
        src.open()
        return src

    def _link_audio(self, iid):
        """L'audio del flusso va nell'ingresso audio dell'ingresso (se tutti e due sono aperti)."""
        ent, src = self.audio.get(iid), self.source(iid)
        if isinstance(src, NetworkSource):
            src.audio_sink = ent[0] if ent is not None and getattr(ent[0], "stream_audio", False) else None

    # ---- video
    def acquire(self, iid, who=""):
        """La sorgente dell'ingresso (aperta se serve). who: chi la usa (cue, anteprima…), per la diagnostica."""
        spec = self.spec(iid)
        if spec is None:
            raise LiveError(tr("ingresso video non trovato (Periferiche › Ingressi video…)"))
        ent = self.sources.get(spec["id"])
        if ent is None:
            ent = self.sources[spec["id"]] = [self._make(spec), 0, collections.Counter()]
        ent[1] += 1
        ent[2][who or "?"] += 1
        t = self._lingering.pop(spec["id"], None)
        if t is not None:
            t.stop()
        return ent[0]

    def source(self, iid):
        ent = self.sources.get(iid)
        return ent[0] if ent is not None else None

    def users(self, iid):
        """Chi usa l'ingresso: {descrizione: quante volte}."""
        ent = self.sources.get(iid)
        return {k: v for k, v in ent[2].items() if v > 0} if ent is not None else {}

    def release(self, iid, linger=0.0, who=""):
        """Una cue (o un'anteprima) non usa più l'ingresso. Con linger la scheda resta aperta ancora un po':
        riaprirla costa (fino a un secondo) e chi la rilascia spesso la richiede subito (ispettore ricostruito,
        cue fermata e ripartita)."""
        ent = self.sources.get(iid)
        if ent is None:
            return
        ent[1] -= 1
        ent[2][who or "?"] -= 1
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
            if (a.get("device") or "") == STREAM_AUDIO:
                if spec.get("device") != NET_ID:
                    return None, None
                live = StreamAudio()
            else:
                from .audio_input import LiveInput
                live = LiveInput(a.get("device"), a.get("ch"), a.get("ch2"))
            live.open()
            ent = self.audio[spec["id"]] = [live, 0, self._asig(a)]
            self._link_audio(spec["id"])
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
            self._link_audio(iid)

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
        if getattr(src, "state", ""):
            parts.append(src.state)
        st = src.stats
        parts.append(tr("{0:.1f} fps reali · {1} fotogrammi persi", st.fps, st.lost))
        if st.dropped:
            parts.append(tr("{0} scartati (l'uscita va al suo passo)", st.dropped))
        if st.decode_ms > 0:
            parts.append(tr("conversione {0:.1f} ms (fuori dalla GUI)", st.decode_ms))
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


def diagnostics(mgr):
    """Righe per Aiuto › Diagnostica: un elemento per ingresso aperto (o configurato)."""
    out = []
    if mgr is None:
        return out
    for iid, spec in mgr.specs.items():
        src = mgr.source(iid)
        d = {"name": spec.get("name") or iid, "device": spec.get("device_name") or spec.get("device"),
             "url": redact_url(spec.get("url")) if spec.get("device") == NET_ID else "",
             "format": format_label({"w": spec.get("width", 0), "h": spec.get("height", 0),
                                     "fps": spec.get("fps", 0), "pixel": spec.get("pixel")}),
             "open": src is not None, "error": getattr(src, "error", "") or ""}
        if src is not None:
            st = src.stats
            d.update(fps=st.fps, nominal=st.nominal, lost=st.lost, dropped=st.dropped, decode_ms=st.decode_ms,
                     display_ms=st.display_ms(), users=mgr.sources.get(iid, [None, 0])[1],
                     holders=mgr.users(iid), threaded=getattr(src, "threaded", None),
                     fallback=getattr(src, "fallback", False),
                     decoder=getattr(src, "decoder", ""), gui_thread=st.gui_thread,
                     state=getattr(src, "state", ""))
        ent = mgr.audio.get(iid)
        if ent is not None:
            live = ent[0]
            lags = [t.lag * 1000.0 for t in list(live.taps)]
            d.update(audio_queue_ms=max(lags) if lags else None, audio_error=live.error or "",
                     audio_in_ms=live.in_latency * 1000.0)
        d["audio_delay_ms"] = mgr.audio_delay(iid) * 1000.0
        out.append(d)
    return out


# ------------------------------------------------------------------ calibrazione in loop
def luma(ref):
    """Luminosità media (0…255) di un fotogramma, su una versione piccolissima."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QImage
    if hasattr(ref, "frame"):              # il fotogramma esatto (non l'ultima anteprima)
        img = ref._img if ref._img is not None else ref.frame.toImage()
    else:
        img = ref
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
        self.src = self.mgr.acquire(self.iid, who=tr("misura latenza"))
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
        self.mgr.release(self.iid, who=tr("misura latenza"))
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
