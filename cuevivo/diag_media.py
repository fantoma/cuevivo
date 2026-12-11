"""Diagnostica dei file: quelli in esecuzione (codec, formato, decodifica, sincronia) e quelli in memoria, con il
tipo di disco da cui arrivano (interno SSD/HDD, USB, rete…). Mai nomi né percorsi dei file: per ogni file solo il
numero della cue e le caratteristiche tecniche."""
import os
import subprocess
import sys
import time

from .i18n import tr

IS_WIN = sys.platform.startswith("win")
IS_MAC = sys.platform == "darwin"

_STORAGE = {}          # radice / punto di montaggio -> dict (calcolato una volta)
NET_FS = ("nfs", "nfs4", "cifs", "smb3", "smbfs", "fuse.sshfs", "9p", "fuse.rclone", "davfs", "afpfs",
          "webdav", "fuse.gvfsd-fuse")


# ---------------------------------------------------------------- tipo di disco
def storage_info(path):
    """{"kind": "ssd" | "hdd" | "usb" | "network" | "optical" | "removable" | "ram" | "", "fs": file system,
    "bus": collegamento} del disco che contiene il file. Best effort: "" se non si capisce."""
    try:
        path = os.path.abspath(path)
    except (TypeError, ValueError):
        return {"kind": "", "fs": "", "bus": ""}
    try:
        if IS_WIN:
            root = _win_root(path)
            if root not in _STORAGE:
                _STORAGE[root] = _win_storage(root)
            return _STORAGE[root]
        if IS_MAC:
            mnt = _mount_point(path)
            if mnt not in _STORAGE:
                _STORAGE[mnt] = _mac_storage(mnt)
            return _STORAGE[mnt]
        key = _linux_key(path)
        if key not in _STORAGE:
            _STORAGE[key] = _linux_storage(path)
        return _STORAGE[key]
    except Exception:  # noqa: BLE001 - la diagnostica non deve mai fermarsi qui
        return {"kind": "", "fs": "", "bus": ""}


def storage_label(st):
    k = st.get("kind", "")
    lab = {"ssd": tr("disco interno SSD"), "hdd": tr("disco interno meccanico (HDD)"),
           "usb": tr("USB (chiavetta o disco esterno)"), "network": tr("rete"), "optical": tr("CD / DVD"),
           "removable": tr("supporto rimovibile (scheda SD…)"), "ram": tr("disco in memoria"),
           "internal": tr("disco interno")}.get(k, tr("disco sconosciuto"))
    extra = [x for x in (st.get("bus", ""), st.get("fs", "")) if x]
    return lab + (f" ({', '.join(extra)})" if extra else "")


def _mount_point(path):
    p = os.path.abspath(path)
    while not os.path.ismount(p):
        parent = os.path.dirname(p)
        if parent == p:
            break
        p = parent
    return p


def _win_root(path):
    if path.startswith("\\\\"):
        parts = path.split("\\")
        return "\\\\" + "\\".join(parts[2:4]) + "\\"            # \\server\condivisione\
    drive = os.path.splitdrive(path)[0]
    return (drive or "C:") + "\\"


def _win_storage(root):
    import ctypes
    from ctypes import wintypes
    out = {"kind": "", "fs": "", "bus": ""}
    if root.startswith("\\\\"):
        out["kind"] = "network"
        return out
    k32 = ctypes.windll.kernel32
    dtype = k32.GetDriveTypeW(ctypes.c_wchar_p(root))
    fsbuf = ctypes.create_unicode_buffer(64)
    if k32.GetVolumeInformationW(ctypes.c_wchar_p(root), None, 0, None, None, None, fsbuf, 64):
        out["fs"] = fsbuf.value
    if dtype == 4:
        out["kind"] = "network"
        return out
    if dtype == 5:
        out["kind"] = "optical"
        return out
    if dtype == 6:
        out["kind"] = "ram"
        return out
    # collegamento (USB, SATA, NVMe…) e «penalità di ricerca» (sì = disco meccanico) dal driver del disco:
    # IOCTL_STORAGE_QUERY_PROPERTY, che non chiede diritti di amministratore
    k32.CreateFileW.restype = ctypes.c_void_p
    k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                                wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p]
    k32.DeviceIoControl.argtypes = [ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                                    ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
    k32.CloseHandle.argtypes = [ctypes.c_void_p]
    h = k32.CreateFileW("\\\\.\\" + root.rstrip("\\"), 0, 3, None, 3, 0, None)
    bus = None
    seek = None
    if h and h != ctypes.c_void_p(-1).value:
        try:
            IOCTL = 0x002D1400

            def query(prop_id, size):
                q = (ctypes.c_uint32 * 3)(prop_id, 0, 0)          # PropertyId, PropertyStandardQuery, byte
                buf = ctypes.create_string_buffer(size)
                ret = wintypes.DWORD(0)
                ok = k32.DeviceIoControl(h, IOCTL, ctypes.byref(q), ctypes.sizeof(q), buf, size,
                                         ctypes.byref(ret), None)
                return buf.raw[:ret.value] if ok else None
            d = query(0, 1024)                                     # StorageDeviceProperty
            if d and len(d) >= 32:
                bus = int.from_bytes(d[28:32], "little")
            p = query(7, 16)                                       # StorageDeviceSeekPenaltyProperty
            if p and len(p) >= 9:
                seek = bool(p[8])
        finally:
            k32.CloseHandle(h)
    names = {1: "SCSI", 2: "ATAPI", 3: "ATA", 4: "FireWire", 6: "Fibre", 7: "USB", 8: "RAID", 9: "iSCSI",
             10: "SAS", 11: "SATA", 12: "SD", 13: "MMC", 14: "virtuale", 17: "NVMe", 18: "SCM", 19: "UFS"}
    if bus is not None:
        out["bus"] = names.get(bus, "")
    if bus == 7:
        out["kind"] = "usb"
    elif bus in (12, 13) or dtype == 2:
        out["kind"] = "removable"
    elif seek is True:
        out["kind"] = "hdd"
    elif seek is False:
        out["kind"] = "ssd"
    else:
        out["kind"] = "internal" if dtype == 3 else ""
    return out


def _proc_mounts():
    rows = []
    try:
        with open("/proc/mounts", encoding="utf-8", errors="replace") as f:
            for line in f:
                parts = line.split()
                if len(parts) >= 3:
                    rows.append((parts[0], parts[1].replace("\\040", " "), parts[2]))
    except OSError:
        pass
    return rows


def _linux_key(path):
    try:
        return os.stat(path).st_dev
    except OSError:
        return _mount_point(path)


def _linux_storage(path):
    out = {"kind": "", "fs": "", "bus": ""}
    best = None
    for dev, mnt, fs in _proc_mounts():
        if (path == mnt or path.startswith(mnt.rstrip("/") + "/")) and (best is None or len(mnt) > len(best[1])):
            best = (dev, mnt, fs)
    if best is not None:
        out["fs"] = best[2]
        if best[2] in NET_FS or best[2].startswith("nfs"):
            out["kind"] = "network"
            return out
        if best[2] in ("tmpfs", "ramfs"):
            out["kind"] = "ram"
            return out
    try:
        st = os.stat(path)
        sysdev = os.path.realpath(f"/sys/dev/block/{os.major(st.st_dev)}:{os.minor(st.st_dev)}")
    except OSError:
        return out
    if not os.path.isdir(sysdev):
        return out
    # partizione → disco; LVM / cifratura (dm-*) → il primo disco sotto
    for _ in range(4):
        slaves = os.path.join(sysdev, "slaves")
        if os.path.isdir(slaves) and os.listdir(slaves):
            sysdev = os.path.realpath(os.path.join(slaves, sorted(os.listdir(slaves))[0]))
            continue
        if not os.path.isdir(os.path.join(sysdev, "queue")):
            sysdev = os.path.dirname(sysdev)
            continue
        break

    def rd(name):
        try:
            with open(os.path.join(sysdev, name), encoding="ascii") as f:
                return f.read().strip()
        except OSError:
            return ""
    name = os.path.basename(sysdev)
    if "/usb" in sysdev:
        out["kind"], out["bus"] = "usb", "USB"
    elif name.startswith("mmcblk"):
        out["kind"], out["bus"] = "removable", "SD/MMC"
    elif name.startswith("sr"):
        out["kind"] = "optical"
    elif rd("removable") == "1":
        out["kind"] = "removable"
    else:
        rot = rd("queue/rotational")
        out["kind"] = "hdd" if rot == "1" else "ssd" if rot == "0" else ""
        if name.startswith("nvme"):
            out["bus"] = "NVMe"
    return out


def _mac_storage(mnt):
    import plistlib
    out = {"kind": "", "fs": "", "bus": ""}
    try:
        p = subprocess.run(["diskutil", "info", "-plist", mnt], capture_output=True, timeout=5)
        d = plistlib.loads(p.stdout) if p.stdout else {}
    except Exception:  # noqa: BLE001
        return out
    out["fs"] = str(d.get("FilesystemName") or d.get("FilesystemType") or "")
    proto = str(d.get("BusProtocol") or d.get("Protocol") or "")
    out["bus"] = proto
    if mnt != "/" and not d.get("Internal", True) and "USB" in proto:
        out["kind"] = "usb"
    elif proto in ("SMB", "AFP", "NFS") or str(d.get("FilesystemType", "")).lower() in ("smbfs", "nfs", "afpfs"):
        out["kind"] = "network"
    elif "USB" in proto:
        out["kind"] = "usb"
    elif d.get("RemovableMedia") or d.get("Removable"):
        out["kind"] = "removable"
    elif "SolidState" in d:
        out["kind"] = "ssd" if d.get("SolidState") else "hdd"
    return out


# ---------------------------------------------------------------- caratteristiche del file
def _mbps(bits):
    return f"{bits / 1e6:.1f} Mbit/s" if bits else ""


def file_summary(info):
    """Riga tecnica (senza nome) dal risultato di media.probe."""
    if not info:
        return tr("analisi non ancora fatta")
    parts = []
    if info.get("container"):
        parts.append(info["container"].split(",")[0].split(" / ")[0][:40])
    if info.get("duration"):
        m, s = divmod(int(round(info["duration"])), 60)
        parts.append(f"{m}:{s:02d}")
    if info.get("size"):
        parts.append(f"{info['size'] / 1e6:.0f} MB")
    if info.get("bitrate"):
        parts.append(_mbps(info["bitrate"]))
    return " · ".join(parts)


def video_summary(info):
    if not info or not info.get("has_video"):
        return ""
    parts = [f"{info.get('width', 0)}×{info.get('height', 0)}"]
    if info.get("fps"):
        parts.append(f"{info['fps']:.3g} fps")
    codec = (info.get("v_codec") or "").upper()
    if info.get("v_profile"):
        codec += f" ({info['v_profile']})"
    if codec:
        parts.append(codec)
    if info.get("v_pix_fmt"):
        parts.append(info["v_pix_fmt"])
    if info.get("v_bitrate"):
        parts.append(_mbps(info["v_bitrate"]))
    if info.get("v_transfer") in ("smpte2084", "arib-std-b67"):
        parts.append(tr("HDR"))
    if info.get("v_field") and info["v_field"] not in ("progressive", "unknown"):
        parts.append(tr("interlacciato"))
    if info.get("rotation"):
        parts.append(tr("ruotato {0}°", info["rotation"]))
    return " · ".join(parts)


def audio_summary(info):
    if not info or not info.get("has_audio"):
        return ""
    parts = []
    if info.get("a_codec"):
        parts.append(info["a_codec"].upper())
    if info.get("a_rate"):
        parts.append(f"{info['a_rate'] / 1000:g} kHz")
    if info.get("a_bits"):
        parts.append(f"{info['a_bits']} bit")
    ch = int(info.get("channels") or 0)
    if ch:
        parts.append(tr("mono") if ch == 1 else tr("stereo") if ch == 2 else tr("{0} canali", ch))
    return " · ".join(parts)


def hw_decode_hint(info):
    """Avviso se il video, per codec o formato, quasi sicuramente non si decodifica in hardware (o è pesante)."""
    if not info or not info.get("has_video"):
        return ""
    codec = (info.get("v_codec") or "").lower()
    pix = (info.get("v_pix_fmt") or "").lower()
    w, h = int(info.get("width") or 0), int(info.get("height") or 0)
    fps = float(info.get("fps") or 0)
    notes = []
    if codec in ("prores", "dnxhd", "cfhd", "mjpeg", "png", "qtrle", "hap", "ffv1", "rawvideo", "mpeg4",
                 "msmpeg4v3", "wmv3", "vc1", "huffyuv"):
        notes.append(tr("codec {0}: decodificato dal processore", codec.upper()))
    if "422" in pix or "444" in pix:
        notes.append(tr("croma {0}: di solito niente decodifica hardware", pix))
    if "10" in pix or "12" in pix:
        notes.append(tr("{0} bit: le grafiche più vecchie non lo decodificano in hardware",
                        "12" if "12" in pix else "10"))
    prof = (info.get("v_profile") or "").lower()
    if codec == "h264" and prof in ("baseline", "extended"):
        # VAAPI (Linux) e alcuni driver accettano solo il «Constrained Baseline»: per questi profili si va in
        # software. Ricodificare in Main o High risolve
        notes.append(tr("H.264 {0}: spesso decodificato dal processore (meglio Main o High)",
                        info.get("v_profile")))
    if codec == "av1":
        notes.append(tr("AV1: decodifica hardware solo sulle grafiche recenti"))
    if w * h > 1920 * 1080 * 1.2:
        notes.append(tr("più di Full HD"))
    if fps > 31 and w * h >= 1920 * 1080:
        notes.append(tr("più di 30 fps in Full HD"))
    br = int(info.get("v_bitrate") or info.get("bitrate") or 0)
    if br > 40e6:
        notes.append(tr("bitrate molto alto"))
    return " · ".join(notes)


def frame_kind(frame):
    """Dove sta il fotogramma decodificato: «hw» (texture sulla scheda video) o «cpu» (memoria normale)."""
    try:
        from PySide6.QtMultimedia import QVideoFrame
        ht = frame.handleType()
        if ht == QVideoFrame.HandleType.RhiTextureHandle:
            return "hw"
        return "cpu"
    except Exception:  # noqa: BLE001
        return ""


def pixel_format_name(frame):
    try:
        n = getattr(frame.pixelFormat(), "name", "") or str(frame.pixelFormat())
        return str(n).replace("Format_", "")
    except Exception:  # noqa: BLE001
        return ""


# ---------------------------------------------------------------- messaggi del lettore video (Qt Multimedia)
QT_MEDIA_LOG = []      # [(istante, testo)] ultimi messaggi di Qt Multimedia (decoder scelto, errori…)
_QT_HANDLER = []


def install_qt_log():
    """Raccoglie i messaggi di Qt Multimedia per la diagnostica (quale decoder hardware usa, o perché no),
    continuando a stamparli come prima. I messaggi di debug del codec si accendono ma non si stampano."""
    if _QT_HANDLER:
        return
    from PySide6.QtCore import QLoggingCategory, QtMsgType, qInstallMessageHandler
    QLoggingCategory.setFilterRules("qt.multimedia.playbackengine.codec.debug=true\n"
                                    "qt.multimedia.ffmpeg.hwaccel.debug=true")

    def handler(mode, ctx, msg):
        cat = ""
        try:
            cat = ctx.category or ""
        except Exception:  # noqa: BLE001
            pass
        if cat.startswith("qt.multimedia"):
            text = str(msg).strip().strip('"')
            if not QT_MEDIA_LOG or QT_MEDIA_LOG[-1][1] != text:
                QT_MEDIA_LOG.append((time.time(), text))
                del QT_MEDIA_LOG[:-30]
            if mode == QtMsgType.QtDebugMsg:
                return                                   # acceso solo per la diagnostica: non si stampa
        try:
            sys.stderr.write((f"{cat}: {msg}" if cat and cat != "default" else str(msg)) + "\n")
        except Exception:  # noqa: BLE001
            pass
    _QT_HANDLER.append(handler)
    qInstallMessageHandler(handler)


def hw_decoder_lines(limit=6):
    """Ultimi messaggi utili sul decoder (hardware trovato / non trovato, dispositivo usato)."""
    keys = ("HW", "hw device", "hardware", "d3d11", "D3D11", "dxva", "DXVA", "vaapi", "VAAPI", "videotoolbox",
            "VideoToolbox", "cuda", "CUDA", "qsv", "QSV")
    out = []
    for t, txt in QT_MEDIA_LOG:
        if any(k in txt for k in keys):
            out.append((t, txt[:160]))
    return out[-limit:]


# ---------------------------------------------------------------- sistema
_SYS = {}


def power_status():
    """Alimentazione (rete / batteria con %) e piano di risparmio energia (Windows), o ""."""
    parts = []
    try:
        if IS_WIN:
            import ctypes

            class SPS(ctypes.Structure):
                _fields_ = [("ac", ctypes.c_ubyte), ("flag", ctypes.c_ubyte), ("pct", ctypes.c_ubyte),
                            ("saver", ctypes.c_ubyte), ("life", ctypes.c_ulong), ("full", ctypes.c_ulong)]
            s = SPS()
            if ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(s)):
                if s.ac == 1:
                    parts.append(tr("alimentato da rete"))
                elif s.ac == 0:
                    parts.append(tr("a batteria ({0} %)", s.pct) if s.pct <= 100 else tr("a batteria"))
                if s.saver:
                    parts.append(tr("risparmio batteria attivo"))
            if "plan" not in _SYS:
                from .system import subprocess_flags
                try:
                    out = subprocess.run(["powercfg", "/getactivescheme"], capture_output=True, timeout=5,
                                         **subprocess_flags()).stdout.decode("utf-8", "replace")
                    _SYS["plan"] = out.split("(", 1)[1].rsplit(")", 1)[0].strip() if "(" in out else ""
                except Exception:  # noqa: BLE001
                    _SYS["plan"] = ""
            if _SYS.get("plan"):
                parts.append(tr("piano «{0}»", _SYS["plan"]))
        elif sys.platform.startswith("linux"):
            base = "/sys/class/power_supply"
            if os.path.isdir(base):
                for n in sorted(os.listdir(base)):
                    try:
                        with open(os.path.join(base, n, "type"), encoding="ascii") as f:
                            typ = f.read().strip()
                        if typ == "Mains":
                            with open(os.path.join(base, n, "online"), encoding="ascii") as f:
                                parts.append(tr("alimentato da rete") if f.read().strip() == "1"
                                             else tr("a batteria"))
                            break
                    except OSError:
                        continue
            try:
                with open("/sys/firmware/acpi/platform_profile", encoding="ascii") as f:
                    parts.append(tr("profilo «{0}»", f.read().strip()))
            except OSError:
                pass
    except Exception:  # noqa: BLE001
        pass
    return " · ".join(parts)


def cpu_name():
    if "cpu" not in _SYS:
        name = ""
        try:
            if IS_WIN:
                import winreg
                with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                                    r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as k:
                    name = str(winreg.QueryValueEx(k, "ProcessorNameString")[0]).strip()
            elif IS_MAC:
                name = subprocess.run(["sysctl", "-n", "machdep.cpu.brand_string"], capture_output=True,
                                      timeout=5).stdout.decode().strip()
            else:
                with open("/proc/cpuinfo", encoding="utf-8", errors="replace") as f:
                    for line in f:
                        if line.lower().startswith("model name"):
                            name = line.split(":", 1)[1].strip()
                            break
        except Exception:  # noqa: BLE001
            name = ""
        _SYS["cpu"] = " ".join(name.split())
    return _SYS["cpu"]


# ---------------------------------------------------------------- file in esecuzione e in memoria
class MediaDiag:
    """Righe della diagnostica per i file (tiene i contatori tra un aggiornamento e l'altro: fps reali)."""

    def __init__(self):
        self._frames = {}           # chiave istanza -> (istante, fotogrammi ricevuti)

    def running(self, mw):
        """[(titolo, [(etichetta, valore, colore 0…1 o None)])] per ogni cue con un file in esecuzione."""
        from .engine import AudioInstance, ImageInstance, VideoInstance
        ctrl = mw.ctrl
        out = []
        now = time.monotonic()
        seen = set()
        for inst in list(ctrl.instances.values()):
            if inst.done or not isinstance(inst, (AudioInstance, VideoInstance, ImageInstance)):
                continue
            c = inst.cue
            path = getattr(c, "file", "") or ""
            if not path:
                continue
            info = mw.loader.info.get(path)
            rows = []
            kind = {"audio": tr("Audio"), "video": tr("Video"), "image": tr("Immagine"),
                    "pdf": "PDF"}.get(c.type, c.type)
            title = tr("{0} · cue {1}", kind, c.number or "—")
            rows.append((tr("File"), file_summary(info), None))
            rows.append((tr("Disco"), storage_label(storage_info(path)), None))
            vs = video_summary(info) if c.type == "video" else ""
            if vs:
                rows.append((tr("Video"), vs, None))
            aus = audio_summary(info)
            if aus and c.type in ("audio", "video"):
                rows.append((tr("Audio"), aus, None))
            if isinstance(inst, VideoInstance):
                seen.add(inst.key)
                rows += self._video_rows(inst, info, now)
            out.append((title, rows))
        for k in list(self._frames):
            if k not in seen:
                self._frames.pop(k, None)
        return out

    def _video_rows(self, inst, info, now):
        rows = []
        deck = getattr(inst, "deck", None)
        img = getattr(deck, "image", None)
        frame = getattr(img, "frame", None)
        # fotogrammi ricevuti dal lettore e quanti sulla scheda video, misurati su almeno 1 s: un fotogramma solo
        # (l'ultimo) può essere l'eccezione, la quota su tutti quelli arrivati no
        n = int(getattr(deck, "frames", 0) or 0)
        nh = int(getattr(deck, "hw_frames", 0) or 0)
        anchor = self._frames.get(inst.key)
        fps = hwq = None
        if anchor is None or anchor[2] != id(deck) or inst.paused or inst.ctrl.paused_all:
            self._frames[inst.key] = (now, n, id(deck), None, nh, None)
        else:
            fps, hwq = anchor[3], anchor[5]
            if now - anchor[0] >= 1.0:
                fps = (n - anchor[1]) / (now - anchor[0])
                hwq = (nh - anchor[4]) / (n - anchor[1]) if n > anchor[1] else None
                self._frames[inst.key] = (now, n, id(deck), fps, nh, hwq)
        if frame is not None:
            pf = pixel_format_name(frame)
            if hwq is None:
                fk = frame_kind(frame)
                hwq = 1.0 if fk == "hw" else 0.0 if fk == "cpu" else None
            if hwq is None:
                txt, lev = tr("non determinato"), 0.6
            elif hwq >= 0.995:
                txt, lev = tr("fotogrammi sulla scheda video (decodifica hardware)"), None
            elif hwq <= 0.005:
                txt, lev = tr("fotogrammi in memoria normale (decodifica software, o hardware con copia)"), 0.6
            else:
                txt = tr("decodifica hardware · {0:.0f} % dei fotogrammi copiati in memoria normale",
                         (1.0 - hwq) * 100)
                lev = 0.3 if hwq >= 0.9 else 0.6
            rows.append((tr("Decodifica"), txt + (f" · {pf}" if pf else ""), lev))
        hint = hw_decode_hint(info)
        if hint:
            rows.append((tr("Attenzione"), hint, 0.6))
        if fps is not None:
            want = float((info or {}).get("fps") or 0) * float(getattr(inst, "sync_rate", 1.0) or 1.0)
            frac = (1.0 - fps / want) * 3 if want > 0 else None
            rows.append((tr("Fotogrammi ricevuti"),
                         tr("{0:.1f} fps su {1:.3g}", fps, want) if want else tr("{0:.1f} fps", fps),
                         None if frac is None else max(0.0, min(1.0, frac))))
        if getattr(inst, "voice", None) is not None:
            d = float(getattr(inst, "sync_drift", 0.0)) * 1000
            seeks = int(getattr(inst, "sync_seeks", 0))
            rate = float(getattr(inst, "sync_rate", 1.0))
            txt = tr("audio nel motore (fa da orologio) · scarto {0:+.0f} ms · salti {1} · velocità {2:.2f}",
                     d, seeks, rate)
            if getattr(inst, "sync_giveups", 0):
                txt += " · " + tr("decodifica lenta: salti sospesi {0} volte", inst.sync_giveups)
            rows.append((tr("Sincronia video / audio"), txt, min(1.0, abs(d) / 300.0 + (0.6 if seeks > 3 else 0))))
        else:
            rows.append((tr("Sincronia video / audio"), tr("audio del lettore di sistema"), None))
        if getattr(inst, "preloaded", False):
            rows.append((tr("Precaricato"), tr("sì (partito senza attesa)"), None))
        return rows

    def memory(self, mw):
        """Righe per i file in memoria: audio decodificato, video precaricati, miniature."""
        from .media import THUMB_PROGRESS
        rows = []
        ld = mw.loader
        with ld.lock:
            audio = [(p, a) for p, a in ld.audio.items() if a is not None]
        try:
            import numpy as np
        except ImportError:                                  # pragma: no cover
            np = None
        kinds = {}
        for p, a in audio:
            lab = storage_label(storage_info(p))
            ram = not (np is not None and isinstance(a, np.memmap))
            k = kinds.setdefault(lab, [0, 0.0, 0.0])
            k[0] += 1
            k[1 if ram else 2] += a.nbytes / 1e6
        for lab, (n, ram, disk) in sorted(kinds.items()):
            rows.append((tr("Audio decodificato"), tr("{0} file da {1} · {2:.0f} MB in memoria · {3:.0f} MB dalla "
                                                    "cache su disco", n, lab, ram, disk), None))
        dk = getattr(mw.ctrl, "video_decks", None)
        decks = list((getattr(dk, "decks", {}) or {}).values()) if dk is not None else []
        if decks:
            ready = sum(1 for d in decks if d.ready)
            hw = sum(1 for d in decks if getattr(d, "frames", 0) and getattr(d, "hw_frames", 0) * 2 >= d.frames)
            rows.append((tr("Video precaricati"), tr("{0} ({1} pronti, {2} con decodifica hardware)",
                                                    len(decks), ready, hw), None))
            for d in decks:
                info = ld.info.get(d.path)
                vs = video_summary(info)
                if vs:
                    hint = hw_decode_hint(info)
                    rows.append(("    " + tr("precaricato"), vs + " · " + storage_label(storage_info(d.path))
                                 + (" · ⚠ " + hint if hint else ""), 0.6 if hint else None))
        thumbs = sum(1 for v in ld.thumbs.values() if v)
        busy = [(ex, f) for ex, f in list(THUMB_PROGRESS.values())]
        txt = tr("{0} video con le miniature pronte", thumbs)
        if busy:
            txt += " · " + tr("in preparazione: {0}", ", ".join(
                f"{f * 100:.0f} % ({tr('esatte') if ex else tr('rapide')})" for ex, f in busy))
        rows.append((tr("Miniature dei video"), txt, None))
        return rows
