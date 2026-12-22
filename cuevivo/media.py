"""Utility media: durata (ffprobe), decodifica audio (ffmpeg), forme d'onda, curve."""
from .i18n import tr
import json
import math
import os
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import numpy as np
from PySide6.QtCore import QObject, Signal

from .model import MIN_DB
from .system import find_tool, install_hint, subprocess_flags

SR = 48000
PEAK_RATE = 100  # colonne di forma d'onda al secondo

FFMPEG = find_tool("ffmpeg")
FFPROBE = find_tool("ffprobe")


def probe(path):
    """Restituisce dict con durata, presenza audio/video, dimensioni."""
    info = {"duration": 0.0, "has_audio": False, "has_video": False, "width": 0, "height": 0,
            "channels": 0, "layout": ""}
    global LAST_PROBE_ERROR
    if not path:
        return info
    if not FFPROBE:
        return _probe_wav(path) or info
    try:
        p = subprocess.run(
            [FFPROBE, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", path],
            capture_output=True, timeout=20, check=False, **subprocess_flags(),
        )
        out = p.stdout
        if p.returncode != 0 or not out:
            LAST_PROBE_ERROR = tr("ffprobe uscita {0}: {1}", p.returncode, p.stderr.decode(errors='replace').strip()[:300])
        data = json.loads(out or b"{}")
        fmt = data.get("format", {}) or {}
        info["duration"] = float(fmt.get("duration") or 0.0)
        # dettagli per la diagnostica (contenitore, codec, bitrate, formato dei pixel…)
        info["container"] = str(fmt.get("format_long_name") or fmt.get("format_name") or "")
        try:
            info["bitrate"] = int(fmt.get("bit_rate") or 0)
            info["size"] = int(fmt.get("size") or 0)
        except (TypeError, ValueError):
            info["bitrate"], info["size"] = 0, 0
        for st in data.get("streams", []):
            if st.get("codec_type") == "audio" and not info["has_audio"]:
                info["has_audio"] = True
                info["channels"] = int(st.get("channels") or 0)
                info["layout"] = st.get("channel_layout") or ""
                info["a_codec"] = str(st.get("codec_name") or "")
                try:
                    info["a_rate"] = int(st.get("sample_rate") or 0)
                except (TypeError, ValueError):
                    info["a_rate"] = 0
                try:
                    info["a_bits"] = int(st.get("bits_per_raw_sample") or st.get("bits_per_sample") or 0)
                except (TypeError, ValueError):
                    info["a_bits"] = 0
            elif st.get("codec_type") == "video" and st.get("disposition", {}).get("attached_pic", 0) == 0:
                info["has_video"] = True
                info["width"] = st.get("width", 0)
                info["height"] = st.get("height", 0)
                info["v_codec"] = str(st.get("codec_name") or "")
                info["v_profile"] = str(st.get("profile") or "")
                info["v_pix_fmt"] = str(st.get("pix_fmt") or "")
                info["v_transfer"] = str(st.get("color_transfer") or "")
                info["v_field"] = str(st.get("field_order") or "")
                try:
                    info["v_bitrate"] = int(st.get("bit_rate") or 0)
                except (TypeError, ValueError):
                    info["v_bitrate"] = 0
                for key in ("avg_frame_rate", "r_frame_rate"):
                    try:
                        num, _sl, den = str(st.get(key) or "0/1").partition("/")
                        fps = float(num) / float(den or 1)
                    except (ValueError, ZeroDivisionError):
                        fps = 0.0
                    if 0 < fps < 500:
                        info["fps"] = fps
                        break
                # video girato (telefono in verticale): rotazione nei metadati → dimensioni come si vede
                rot = 0
                for sd in st.get("side_data_list") or ():
                    if "rotation" in sd:
                        try:
                            rot = int(round(float(sd["rotation"])))
                        except (TypeError, ValueError):
                            pass
                if not rot:
                    try:
                        rot = int((st.get("tags") or {}).get("rotate") or 0)
                    except (TypeError, ValueError):
                        rot = 0
                if rot % 180 in (90, -90):
                    info["width"], info["height"] = info["height"], info["width"]
                info["rotation"] = rot
    except Exception as e:
        LAST_PROBE_ERROR = f"ffprobe: {type(e).__name__}: {e}"
    if not info["has_audio"] and not info["has_video"]:
        # ffprobe non ha risposto (o non c'è): i WAV si leggono anche senza
        info = _probe_wav(path) or info
    return info


LAST_PROBE_ERROR = ""      # ultimo errore di ffprobe (diagnostica)


def read_wav(path, frames=None):
    """Legge un WAV PCM o float senza ffmpeg: (canali, byte per campione, frequenza, float?, n. fotogrammi,
    dati grezzi) oppure None. Legge anche l'intestazione WAVE_FORMAT_EXTENSIBLE (più di 2 canali, molti file
    a 24 bit), che il modulo «wave» di Python prima della 3.12 rifiuta. frames=0: solo le informazioni."""
    import struct
    try:
        with open(path, "rb") as f:
            head = f.read(12)
            if len(head) < 12 or head[:4] not in (b"RIFF", b"RF64") or head[8:12] != b"WAVE":
                return None
            fmt = None
            while True:
                ck = f.read(8)
                if len(ck) < 8:
                    return None
                cid, size = ck[:4], struct.unpack("<I", ck[4:])[0]
                if cid == b"fmt ":
                    body = f.read(size + (size & 1))
                    tag, ch, rate = struct.unpack("<HHI", body[:8])
                    bits = struct.unpack("<H", body[14:16])[0]
                    if tag == 0xFFFE and len(body) >= 26:          # EXTENSIBLE: il formato vero è nel GUID
                        tag = struct.unpack("<H", body[24:26])[0]
                    if tag not in (1, 3) or ch <= 0 or rate <= 0 or bits % 8:
                        return None
                    fmt = (ch, bits // 8, rate, tag == 3)
                elif cid == b"data":
                    if fmt is None:
                        return None
                    ch, width, rate, is_float = fmt
                    if size in (0, 0xFFFFFFFF):                    # RF64 / scritto in diretta: fino alla fine
                        pos = f.tell()
                        f.seek(0, 2)
                        size = f.tell() - pos
                        f.seek(pos)
                    n = size // (ch * width)
                    if frames == 0:
                        return ch, width, rate, is_float, n, b""
                    want = n if frames is None else min(n, frames)
                    return ch, width, rate, is_float, n, f.read(want * ch * width)
                else:
                    f.seek(size + (size & 1), 1)
    except (OSError, struct.error):
        return None


def _probe_wav(path):
    """Informazioni di un WAV PCM letto senza ffmpeg (None se non è un WAV leggibile)."""
    w = read_wav(path, 0)
    if w is None:
        return None
    ch, _width, sr, _fl, n, _raw = w
    return {"duration": n / float(sr), "has_audio": True, "has_video": False, "width": 0, "height": 0,
            "channels": ch, "layout": "mono" if ch == 1 else ("stereo" if ch == 2 else "")}


def _decode_wav(path, sr=SR):
    """Decodifica un WAV PCM (8/16/24/32 bit) o float (32/64 bit) in int16 (n, canali), ricampionato a sr. None
    se non riesce."""
    w = read_wav(path)
    if w is None:
        return None
    ch, width, rate, is_float, _n, raw = w
    raw = raw[: len(raw) // (ch * width) * (ch * width)]      # solo fotogrammi interi
    if is_float:
        if width not in (4, 8):
            return None
        x = np.frombuffer(raw, "<f4" if width == 4 else "<f8").astype(np.float32)
    elif width == 1:
        x = (np.frombuffer(raw, np.uint8).astype(np.float32) - 128.0) / 128.0
    elif width == 2:
        x = np.frombuffer(raw, "<i2").astype(np.float32) / 32768.0
    elif width == 3:
        b = np.frombuffer(raw, np.uint8).reshape(-1, 3).astype(np.int32)
        v = b[:, 0] | (b[:, 1] << 8) | (b[:, 2] << 16)
        v = np.where(v & 0x800000, v - 0x1000000, v)
        x = v.astype(np.float32) / 8388608.0
    elif width == 4:
        x = np.frombuffer(raw, "<i4").astype(np.float32) / 2147483648.0
    else:
        return None
    x = x[: (len(x) // ch) * ch].reshape(-1, ch)
    if rate != sr and len(x):
        t_new = np.arange(int(round(len(x) * sr / rate))) * (rate / sr)
        idx = np.arange(len(x))
        x = np.stack([np.interp(t_new, idx, x[:, c]) for c in range(ch)], axis=1).astype(np.float32)
    return np.ascontiguousarray(np.clip(x * 32767.0, -32768, 32767).astype(np.int16))


MAX_SRC_CHANNELS = 32

LAYOUT_LABELS = {
    "mono": ["M"], "stereo": ["L", "R"], "2.1": ["L", "R", "LFE"],
    "quad": ["L", "R", "Ls", "Rs"], "4.0": ["L", "R", "C", "S"],
    "5.0": ["L", "R", "C", "Ls", "Rs"], "5.0(side)": ["L", "R", "C", "Ls", "Rs"],
    "5.1": ["L", "R", "C", "LFE", "Ls", "Rs"], "5.1(side)": ["L", "R", "C", "LFE", "Ls", "Rs"],
    "7.1": ["L", "R", "C", "LFE", "Lb", "Rb", "Ls", "Rs"],
}


def channel_labels(n, layout=""):
    lab = LAYOUT_LABELS.get(layout or "")
    if lab and len(lab) == n:
        return lab
    if n == 1:
        return ["M"]
    if n == 2:
        return ["L", "R"]
    return [str(i + 1) for i in range(n)]


def decode_audio(path, sr=SR, channels=None):
    """Decodifica l'intero file in int16 (n, canali) mantenendo i canali originali
    (int16: qualità CD e metà della memoria rispetto a float32).
    Restituisce un array (0, 2) se il file non ha audio."""
    if not FFMPEG:
        a = _decode_wav(path, sr)
        if a is not None:
            return a
        raise RuntimeError(tr("ffmpeg non trovato: {0}", install_hint('ffmpeg')))
    if channels is None:
        info = probe(path)
        if not info["has_audio"]:
            return np.zeros((0, 2), np.int16)
        channels = info["channels"]
    ch = int(channels or 0)
    args = [FFMPEG, "-v", "error", "-nostdin", "-i", path, "-vn", "-f", "s16le"]
    if not (1 <= ch <= MAX_SRC_CHANNELS):
        ch = 2
        args += ["-ac", "2"]
    args += ["-ar", str(sr), "-"]
    try:
        p = subprocess.run(args, capture_output=True, check=False, **subprocess_flags())
    except OSError as e:
        p = None
        err = str(e)
    if p is None or (p.returncode != 0 and not p.stdout):
        a = _decode_wav(path, sr)          # ffmpeg non risponde: i WAV si leggono anche senza
        if a is not None:
            return a
        raise RuntimeError((p.stderr.decode(errors="replace").strip() if p is not None else err)
                           or tr("decodifica fallita"))
    a = np.frombuffer(p.stdout, dtype=np.int16)
    a = a[: (len(a) // ch) * ch].reshape(-1, ch)
    return np.ascontiguousarray(a)


# ---------------------------------------------------------------- audio da disco (cache in float32)
# I file audio si decodificano una volta in una cache su disco (float32, nessuna perdita oltre i 16 bit) e si
# leggono con numpy.memmap: in memoria resta solo ciò che il sistema operativo tiene in cache, l'apertura è
# immediata dalla seconda volta e un'ora di audio non occupa più centinaia di MB di RAM.
AUDIO_CACHE_LIMIT = 20 * 1024 ** 3        # oltre questa dimensione si tolgono i file usati meno di recente


def audio_cache_dir():
    from .system import data_dir
    d = data_dir("audio_cache")
    os.makedirs(d, exist_ok=True)
    return d


def _cache_key(path, sr, ch):
    import hashlib
    st = os.stat(path)
    # «|2»: canali nell'ordine del file (prima «-ac» rimescolava per esempio un 6.0 in 5.1)
    raw = f"{os.path.abspath(path)}|{st.st_size}|{st.st_mtime_ns}|{sr}|{ch}|2"
    return hashlib.sha1(raw.encode("utf-8", "surrogatepass")).hexdigest()


def _warm(path):
    """Legge il file in sottofondo: dopo, le pagine sono nella cache del sistema e il mixer non aspetta il disco."""
    def job():
        try:
            fd = os.open(path, os.O_RDONLY | getattr(os, "O_BINARY", 0))
            try:
                if hasattr(os, "posix_fadvise"):
                    os.posix_fadvise(fd, 0, 0, os.POSIX_FADV_WILLNEED)
                while os.read(fd, 4 * 1024 * 1024):
                    pass
            finally:
                os.close(fd)
        except OSError:
            pass
    threading.Thread(target=job, daemon=True, name="audio-warm").start()


def _trim_cache(keep=()):
    """Tiene la cache sotto AUDIO_CACHE_LIMIT togliendo i file usati meno di recente (non quelli in uso)."""
    try:
        d = audio_cache_dir()
        files = []
        for n in os.listdir(d):
            if n.endswith(".f32"):
                p = os.path.join(d, n)
                st = os.stat(p)
                files.append((st.st_mtime, st.st_size, p))
        total = sum(f[1] for f in files)
        for _mt, size, p in sorted(files):
            if total <= AUDIO_CACHE_LIMIT:
                break
            if p in keep:
                continue
            try:
                os.remove(p)
                os.remove(p[:-4] + ".json")
                total -= size
            except OSError:
                pass                       # in uso (Windows): resta
    except OSError:
        pass


def decode_audio_cached(path, sr=SR, channels=None):
    """Audio del file come array (frames, canali) float32 letto dal disco (memmap). Se la cache non si può
    usare (niente ffmpeg, disco pieno…) si torna alla decodifica in memoria (decode_audio)."""
    if not FFMPEG or not path or not os.path.isfile(path):
        return decode_audio(path, sr, channels)
    if channels is None:
        info = probe(path)
        if not info["has_audio"]:
            return np.zeros((0, 2), np.int16)
        channels = info["channels"]
    ch = int(channels or 0)
    # i canali del file così come sono: «-ac» li rimescolerebbe secondo la disposizione surround (un 6.0
    # diventa 5.1: il canale 4 finiva nei canali 5 e 6); solo oltre MAX_SRC_CHANNELS si riduce a stereo
    remix = []
    if not (1 <= ch <= MAX_SRC_CHANNELS):
        ch = 2
        remix = ["-ac", "2"]
    try:
        key = _cache_key(path, sr, ch)
        d = audio_cache_dir()
        raw, meta = os.path.join(d, key + ".f32"), os.path.join(d, key + ".json")
        if not (os.path.isfile(raw) and os.path.isfile(meta)):
            tmp = raw + f".{os.getpid()}.tmp"
            args = [FFMPEG, "-v", "error", "-nostdin", "-y", "-i", path, "-vn"] + remix + ["-ar", str(sr),
                                                                                        "-f", "f32le", tmp]
            p = subprocess.run(args, capture_output=True, check=False, **subprocess_flags())
            if p.returncode != 0 or not os.path.isfile(tmp) or os.path.getsize(tmp) < 4 * ch:
                try:
                    os.remove(tmp)
                except OSError:
                    pass
                return decode_audio(path, sr, channels)
            os.replace(tmp, raw)
            with open(meta, "w", encoding="utf-8") as f:
                json.dump({"channels": ch, "sr": sr, "source": os.path.abspath(path)}, f)
            _trim_cache(keep=(raw,))
        frames = os.path.getsize(raw) // (4 * ch)
        if frames <= 0:
            return np.zeros((0, ch), np.float32)
        try:
            os.utime(raw)                  # usato adesso: ultimo a essere tolto dalla cache
        except OSError:
            pass
        a = np.memmap(raw, dtype=np.float32, mode="r", shape=(frames, ch))
        _warm(raw)
        return a
    except Exception:
        return decode_audio(path, sr, channels)


def audio_memory(arrays):
    """(MB in RAM, MB letti dal disco) degli array audio caricati."""
    ram = disk = 0
    for a in arrays:
        if isinstance(a, np.memmap):
            disk += a.nbytes
        elif a is not None:
            ram += a.nbytes
    return ram / 1e6, disk / 1e6


def compute_peaks(path):
    """Picchi min/max mono a PEAK_RATE colonne/secondo (per disegnare la forma d'onda)."""
    if not FFMPEG:
        return None
    rate = 8000
    p = subprocess.run(
        [FFMPEG, "-v", "error", "-nostdin", "-i", path, "-vn", "-f", "f32le",
         "-ac", "1", "-ar", str(rate), "-"],
        capture_output=True, check=False, **subprocess_flags(),
    )
    a = np.frombuffer(p.stdout, dtype=np.float32)
    if len(a) == 0:
        return None
    blk = rate // PEAK_RATE
    n = len(a) // blk
    if n == 0:
        return None
    a = a[: n * blk].reshape(n, blk)
    return np.stack([a.min(axis=1), a.max(axis=1)], axis=1)


def grab_frame(path, t, max_side=1280):
    """Fotogramma del video al tempo t (secondi) come PNG (bytes), ridotto se più grande di max_side.

    Restituisce anche la risoluzione originale, perché il crop è in pixel del sorgente."""
    if not FFMPEG:
        return None
    vf = f"scale='if(gt(iw,ih),min({max_side},iw),-2)':'if(gt(iw,ih),-2,min({max_side},ih))'"
    p = subprocess.run(
        [FFMPEG, "-v", "error", "-nostdin", "-ss", f"{max(0.0, t):.3f}", "-i", path,
         "-frames:v", "1", "-an", "-vf", vf, "-f", "image2pipe", "-vcodec", "png", "-"],
        capture_output=True, check=False, **subprocess_flags(), timeout=20,
    )
    return p.stdout or None


THUMB_H = 72          # altezza delle miniature dei video (pixel)
THUMB_COLS = 20       # miniature per riga nell'immagine della cache
THUMB_CACHE_FILES = 400


def thumb_count(duration):
    """Miniature per un video: una al secondo, da 8 a 600 (video lunghi: una ogni durata/600 s)."""
    return max(8, min(600, int(math.ceil(float(duration or 0)))))


def _thumb_cache_path(path, n, exact=True):
    import hashlib
    from .system import data_dir
    try:
        st = os.stat(path)
    except OSError:
        return None
    key = hashlib.sha1(f"{os.path.abspath(path)}|{st.st_size}|{st.st_mtime_ns}|{n}|{THUMB_H}|{THUMB_COLS}"
                       f"|{'exact' if exact else 'key'}".encode()).hexdigest()
    return os.path.join(data_dir("cache", "thumbs"), f"{key}.png")


def _prune_thumb_cache(folder):
    try:
        files = [os.path.join(folder, f) for f in os.listdir(folder) if f.endswith(".png")]
        if len(files) <= THUMB_CACHE_FILES:
            return
        files.sort(key=os.path.getmtime)
        for f in files[:len(files) - THUMB_CACHE_FILES]:
            os.remove(f)
    except OSError:
        pass


def cached_thumbs(path, duration):
    """Miniature già nella cache su disco: (png, n, colonne, esatte) oppure None (prima le esatte)."""
    n = thumb_count(duration)
    for exact in (True, False):
        cache = _thumb_cache_path(path, n, exact)
        if cache and os.path.isfile(cache):
            try:
                with open(cache, "rb") as f:
                    data = f.read()
                os.utime(cache)                     # usata di recente: resta in cache
                if data:
                    return data, n, THUMB_COLS, exact
            except OSError:
                pass
    return None


THUMB_PROGRESS = {}     # percorso -> (esatte, frazione 0…1) delle miniature in preparazione


def make_thumbs(path, duration, exact=True, progress=None):
    """Miniature del video: n immagini alte THUMB_H in una griglia di THUMB_COLS colonne; la i-esima è il
    fotogramma al tempo i·durata/n. exact=False usa solo i fotogrammi chiave (molto più veloce, ma su video
    con fotogrammi chiave radi le miniature sono in anticipo); exact=True decodifica tutto il video.
    Si conservano nella cache su disco (cartella dei dati › cache/thumbs). Restituisce (png, n, colonne, esatte)."""
    if not FFMPEG or not duration or duration <= 0:
        return None
    n = thumb_count(duration)
    cache = _thumb_cache_path(path, n, exact)
    if cache and os.path.isfile(cache):
        try:
            with open(cache, "rb") as f:
                data = f.read()
            os.utime(cache)
            if data:
                return data, n, THUMB_COLS, exact
        except OSError:
            pass
    rows = int(math.ceil(n / THUMB_COLS))
    vf = f"fps={n}/{float(duration):.3f}:round=near,scale=-2:{THUMB_H},tile={THUMB_COLS}x{rows}"
    extra = [] if exact else ["-skip_frame", "nokey"]
    # in sottofondo: priorità minima e un solo thread di decodifica, perché sui computer con pochi core la
    # decodifica di tutto il video non tolga tempo al video in onda; l'avanzamento arriva da -progress
    from .system import background_flags
    data = b""
    try:
        # showinfo (prima di tile) scrive il tempo di ogni miniatura presa: da lì l'avanzamento
        vf_p = vf.replace(",tile=", ",showinfo,tile=", 1)
        p = subprocess.Popen([FFMPEG, "-hide_banner", "-v", "info", "-nostats", "-nostdin", "-threads", "1",
                              *extra, "-i", path, "-an", "-vf", vf_p, "-frames:v", "1", "-f", "image2pipe",
                              "-vcodec", "png", "-"],
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, **background_flags())
    except (OSError, ValueError):
        p = None
    if p is not None:
        def _progress():
            for raw in iter(p.stderr.readline, b""):
                line = raw.decode("utf-8", "replace")
                k = line.find("pts_time:")
                if k >= 0:
                    try:
                        t = float(line[k + 9:].split()[0])
                    except (ValueError, IndexError):
                        continue
                    frac = max(0.0, min(1.0, t / float(duration)))
                    THUMB_PROGRESS[path] = (exact, frac)
                    if progress is not None:
                        progress(path, exact, frac)
        import threading as _th
        tp = _th.Thread(target=_progress, daemon=True)
        THUMB_PROGRESS[path] = (exact, 0.0)
        tp.start()
        try:
            data = p.stdout.read()
            p.wait(timeout=60)
        except (OSError, subprocess.SubprocessError):
            p.kill()
            data = b""
        tp.join(2.0)
        THUMB_PROGRESS.pop(path, None)
    data = data or b""
    if not data:
        return None
    if cache:
        try:
            os.makedirs(os.path.dirname(cache), exist_ok=True)
            with open(cache + ".tmp", "wb") as f:
                f.write(data)
            os.replace(cache + ".tmp", cache)
            _prune_thumb_cache(os.path.dirname(cache))
        except OSError:
            pass
    return data, n, THUMB_COLS, exact


# ---------------------------------------------------------------- curve / fade

def fade_shape(t, shape):
    """t in [0,1] (scalare o array) -> frazione di avanzamento della dissolvenza."""
    t = np.clip(t, 0.0, 1.0)
    if shape == "scurve":
        return 0.5 - 0.5 * np.cos(np.pi * t)
    return t


def fade_value(g0, g1, t, shape):
    """Valore di guadagno lineare durante un fade da g0 a g1."""
    if shape == "db":
        d0 = 20 * np.log10(max(g0, 1e-3))
        d1 = 20 * np.log10(max(g1, 1e-3))
        db = d0 + (d1 - d0) * np.clip(t, 0, 1)
        v = np.power(10.0, db / 20.0)
        return np.where(db <= MIN_DB + 0.01, 0.0, v) if isinstance(v, np.ndarray) else (0.0 if db <= MIN_DB + 0.01 else float(v))
    f = fade_shape(t, shape)
    return g0 + (g1 - g0) * f


IN_GAIN_MAX = 24.0          # gain d'ingresso: ±24 dB
IN_GAIN_MIN_RAMP = 0.001    # rampa minima ai bordi di una zona (s): niente click anche con fade a zero


def in_gain_zones(zones):
    """Zone del gain d'ingresso ripulite: [(t0, t1, dB, fade_in, fade_out, forma)] (fade ridotti se non ci stanno)."""
    out = []
    for z in zones or []:
        try:
            t0, t1 = sorted((float(z.get("t0", 0)), float(z.get("t1", 0))))
            db = max(-IN_GAIN_MAX, min(IN_GAIN_MAX, float(z.get("db", 0))))
            fi, fo = max(0.0, float(z.get("fade_in", 0) or 0)), max(0.0, float(z.get("fade_out", 0) or 0))
        except (TypeError, ValueError, AttributeError):
            continue
        span = t1 - t0
        if span < 2 * IN_GAIN_MIN_RAMP or abs(db) < 0.01:
            continue
        fi, fo = max(fi, IN_GAIN_MIN_RAMP), max(fo, IN_GAIN_MIN_RAMP)
        if fi + fo > span:
            k = span / (fi + fo)
            fi, fo = fi * k, fo * k
        shape = z.get("shape") if z.get("shape") in ("scurve", "linear", "db") else "scurve"
        out.append((max(0.0, t0), t1, db, fi, fo, shape))
    return out


def _zone_gain(z, t):
    t0, t1, db, fi, fo, shape = z
    g = 10.0 ** (db / 20.0)
    t = np.asarray(t, dtype=float)
    out = np.ones_like(t)
    a = (t > t0) & (t < t0 + fi)
    out[a] = fade_value(1.0, g, (t[a] - t0) / fi, shape)
    m = (t >= t0 + fi) & (t <= t1 - fo)
    out[m] = g
    b = (t > t1 - fo) & (t < t1) & ~a
    out[b] = fade_value(g, 1.0, (t[b] - (t1 - fo)) / fo, shape)
    return out


def in_gain_arrays(zones, n=24):
    """Gain d'ingresso come curva (tempi del file, guadagno lineare) da interpolare, o None senza zone. Le zone
    che si sovrappongono si moltiplicano; i fade a curva sono campionati in n punti."""
    zs = in_gain_zones(zones)
    if not zs:
        return None
    ts = set()
    for t0, t1, _db, fi, fo, shape in zs:
        k = 2 if shape == "linear" else n
        ts.update(np.linspace(t0, t0 + fi, k).tolist())
        ts.update(np.linspace(t1 - fo, t1, k).tolist())
    t = np.array(sorted(ts))
    g = np.ones_like(t)
    for z in zs:
        g *= _zone_gain(z, t)
    return t, g


def in_gain_at(arrays, t):
    """Guadagno lineare del gain d'ingresso al tempo t del file (scalare o array); 1 senza zone."""
    if arrays is None:
        return 1.0 if np.isscalar(t) else np.ones_like(np.asarray(t, dtype=float))
    return np.interp(t, arrays[0], arrays[1])


def curve_arrays(points):
    """Dalla lista [[t, db], ...] restituisce (tempi, dB) ordinati o None."""
    if not points:
        return None
    pts = sorted((float(t), float(d)) for t, d in points)
    return np.array([p[0] for p in pts]), np.array([p[1] for p in pts])


def curve_value(arrays, t, default=1.0):
    """Valore interpolato di una curva (tempi, valori) al tempo t; default se non c'è la curva."""
    if arrays is None:
        return default
    ct, cv = arrays
    return float(np.interp(t, ct, cv))


def curve_gain(arrays, t):
    """Guadagno lineare della curva di volume al tempo t (scalare o array)."""
    if arrays is None:
        return 1.0 if np.isscalar(t) else np.ones_like(t)
    ct, cd = arrays
    db = np.interp(t, ct, cd)
    g = np.power(10.0, db / 20.0)
    return np.where(db <= MIN_DB + 0.01, 0.0, g)


class Envelope:
    """Inviluppo di guadagno con rampe, basato su un orologio esterno (secondi)."""

    def __init__(self, value=1.0):
        self.value0 = value
        self.ramp = None  # (t0, dur, g0, g1, shape)
        self.on_done = None

    def set(self, value):
        self.value0 = value
        self.ramp = None

    def ramp_to(self, now, target, dur, shape="scurve", on_done=None):
        cur = self.get(now)
        if dur <= 0:
            self.set(target)
            if on_done:
                on_done()
            return
        self.ramp = (now, dur, cur, target, shape)
        self.on_done = on_done

    def get(self, now):
        if not self.ramp:
            return self.value0
        t0, dur, g0, g1, shape = self.ramp
        t = (now - t0) / dur
        if t >= 1.0:
            self.value0 = g1
            self.ramp = None
            cb, self.on_done = self.on_done, None
            if cb:
                cb()
            return g1
        return float(fade_value(g0, g1, t, shape))

class MediaLoader(QObject):
    """Carica in background durate, audio decodificato, forme d'onda e fotogrammi."""
    infoReady = Signal(str)
    peaksReady = Signal(str)
    audioReady = Signal(str)
    frameReady = Signal(str, float, bytes)
    thumbsReady = Signal(str)
    thumbsProgress = Signal(str)        # avanzamento delle miniature (THUMB_PROGRESS), al più ogni 2 %
    error = Signal(str, str)

    def __init__(self):
        super().__init__()
        self.pool = ThreadPoolExecutor(max_workers=3)
        self.frame_pool = ThreadPoolExecutor(max_workers=1)
        self.frame_wanted = None   # ultima richiesta: le precedenti ancora in coda si saltano
        self.frames = {}           # cache (percorso, tempo arrotondato) -> png
        self.lock = threading.Lock()
        self.info = {}
        self.peaks = {}
        self.audio = {}
        self.thumbs = {}           # percorso -> (png, n) miniature dei video (anche su disco)
        self.pending = set()

    def get_info(self, path):
        if not path:
            return None
        if path in self.info:
            return self.info[path]
        self._submit(("info", path), self._load_info, path)
        return None

    def duration(self, path):
        i = self.get_info(path)
        return i["duration"] if i else 0.0

    def get_peaks(self, path):
        if path in self.peaks:
            return self.peaks[path]
        self._submit(("peaks", path), self._load_peaks, path)
        return None

    def get_thumbs(self, path):
        """Miniature del video (png, n) oppure None: arrivano con thumbsReady."""
        if not path:
            return None
        if path in self.thumbs:
            return self.thumbs[path]
        if path in self.info:
            self._submit(("thumbs", path), self._load_thumbs, path)
        return None

    def _load_thumbs(self, path):
        """Prima le miniature in cache o quelle veloci (fotogrammi chiave), poi quelle esatte."""
        info = self.info.get(path) or probe(path)
        dur = info.get("duration")
        if not info.get("has_video"):
            self.thumbs[path] = None
            return
        last = [-1.0]

        def prog(p, _exact, frac):
            if frac - last[0] >= 0.02 or frac >= 1.0:
                last[0] = frac
                self.thumbsProgress.emit(p)
        res = cached_thumbs(path, dur)
        if res is None:
            res = make_thumbs(path, dur, exact=False, progress=prog)
        if res is not None:
            self.thumbs[path] = res
            self.thumbsReady.emit(path)
        if res is None or not res[3]:
            last[0] = -1.0
            exact = make_thumbs(path, dur, exact=True, progress=prog)
            if exact is not None or res is None:
                self.thumbs[path] = exact
                self.thumbsReady.emit(path)

    def preload_audio(self, path):
        if path and path not in self.audio:
            self._submit(("audio", path), self._load_audio, path)

    def audio_now(self, path):
        """Audio decodificato; se non ancora pronto lo decodifica subito (bloccante)."""
        with self.lock:
            a = self.audio.get(path)
        if a is None or not len(a):
            # anche se in cache risulta vuoto: un ffprobe/ffmpeg andato male una volta (computer molto
            # impegnato) non deve lasciare la cue muta per sempre
            a = self._decode_fresh(path, retry=a is not None)
        return a

    def _decode_fresh(self, path, retry=False):
        info = self.info.get(path)
        if retry or info is None or not info.get("has_audio"):
            info = probe(path)
            if not info["has_audio"] and os.path.exists(path):
                time.sleep(0.2)
                info = probe(path)
            self.info[path] = info
        a = np.zeros((0, 2), np.int16)
        if info["has_audio"]:
            a = decode_audio_cached(path, channels=info["channels"])
            if not len(a):
                time.sleep(0.2)
                a = decode_audio_cached(path, channels=info["channels"])
        with self.lock:
            self.audio[path] = a
        return a

    def info_now(self, path):
        """Informazioni sul file, subito (ffprobe sincrono se non ancora in cache)."""
        i = self.info.get(path)
        if i is None:
            i = self.info[path] = probe(path)
        return i

    def request_frame(self, path, t):
        """Chiede il fotogramma al tempo t; arriva con il segnale frameReady."""
        key = (path, round(float(t), 2))
        if key in self.frames:
            self.frameReady.emit(path, key[1], self.frames[key])
            return
        self.frame_wanted = key
        self.frame_pool.submit(self._load_frame, key)

    def _load_frame(self, key):
        if key != self.frame_wanted:
            return  # superata da una richiesta più recente
        try:
            data = grab_frame(key[0], key[1])
        except Exception as e:  # noqa
            self.error.emit(key[0], str(e))
            return
        if data:
            if len(self.frames) > 60:
                self.frames.pop(next(iter(self.frames)))
            self.frames[key] = data
            self.frameReady.emit(key[0], key[1], data)

    def forget(self, keep_paths):
        with self.lock:
            for p in list(self.audio):
                if p not in keep_paths:
                    del self.audio[p]

    # -- interni
    def _submit(self, key, fn, path):
        with self.lock:
            if key in self.pending:
                return
            self.pending.add(key)
        self.pool.submit(self._run, key, fn, path)

    def _run(self, key, fn, path):
        try:
            fn(path)
        except Exception as e:  # noqa
            self.error.emit(path, str(e))
        finally:
            with self.lock:
                self.pending.discard(key)

    def _load_info(self, path):
        self.info[path] = probe(path)
        self.infoReady.emit(path)

    def _load_peaks(self, path):
        self.peaks[path] = compute_peaks(path)
        self.peaksReady.emit(path)

    def _load_audio(self, path):
        self._decode_fresh(path)
        self.audioReady.emit(path)


def fmt_time(s, tenths=True):
    if s is None or (isinstance(s, float) and (math.isinf(s) or math.isnan(s))):
        return "∞"
    neg = s < 0
    s = abs(s)
    m = int(s // 60)
    r = s - m * 60
    txt = f"{m:02d}:{r:04.1f}" if tenths else f"{m:02d}:{int(r):02d}"
    return ("-" if neg else "") + txt
