"""Istanze secondarie: master / slave e ridondanza.

Una istanza MASTER (Istanze › Istanze secondarie: «Abilita istanze secondarie») apre una porta TCP; un'istanza che
«diventa slave» si collega, il master chiede conferma, poi lo slave scarica lo show e i file multimediali
(tutti o solo quelli mancanti/diversi) e riceve subito ogni modifica del progetto.
Il master manda un heartbeat ogni 100 ms: se lo slave non lo sente più può essere promosso a master.
In modalità RIDONDANZA lo slave esegue gli stessi comandi del master (GO, stop, playhead, crossfade, livelli…)
con gli stessi semi casuali, così i gruppi random scelgono le stesse cue.

Protocollo: frame = 4 byte di lunghezza + JSON (UTF-8); un frame con "bin": n è seguito da n byte di dati.
Ricerca: datagramma UDP «CUESTAGE-MASTER?» sulla porta TCP+1 → risposta JSON del master.

Programmi collegati via OSC (es. Script Follower): si presentano con /cuestage/client/hello sulla porta OSC del
master, che li ricorda e li passa alle secondarie con lo stato. Se una secondaria viene promossa, manda a
ognuno /cuestage/master con il proprio indirizzo: il programma sposta lì i suoi comandi OSC.
Protocollo completo in OSC_CLIENTS.md.
"""
from .i18n import tr
import hashlib
import json
import os
import socket
import struct
import threading
from collections import deque
import time
import uuid

from PySide6.QtCore import QObject, QTimer, Signal

from .appinfo import PROTOCOL_ID
from .system import file_basename, local_path, portable_rel


def replace_file(src, dst, tries=40):
    """os.replace che regge Windows: se il file di destinazione è ancora aperto da un altro processo
    (es. ffmpeg che calcola la forma d'onda) riprova per qualche secondo invece di fallire subito."""
    for i in range(tries):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if i == tries - 1:
                raise
            time.sleep(0.1)

PROTO = 1
DEFAULT_PORT = 53900
HEARTBEAT_MS = 100
CHUNK = 64 * 1024               # blocchi piccoli: heartbeat e comandi passano tra un blocco e l'altro
CLIENT_TIMEOUT = 15.0           # (master) secondaria che non manda più nulla per tanto tempo: scollegata
DISCOVER_MSG = b"CUESTAGE-MASTER?"
OSC_CLIENT_TTL = 30.0           # programma OSC che non si presenta più da tanto: dimenticato
# metodi del controller che sulle istanze in ridondanza si ripetono identici
REPLICATED = ("go", "start_cue", "trigger", "stop_cue", "stop_all", "stop_list", "pause_cue", "pause_all",
              "resume_all", "set_playhead", "step_playhead", "playhead_to", "crossfade", "set_crossfader",
              "set_live_level", "set_live_opacity", "exit_captured_groups", "text_step", "text_goto",
              "group_tap", "set_blind", "start_at_marker")
GUARDED = ("_tick",)             # chiamate interne: quello che fanno non va ritrasmesso


# =========================================================================== rete
def send_frame(sock, lock, obj, payload=None):
    head = dict(obj)
    if payload is not None:
        head["bin"] = len(payload)
    data = json.dumps(head, ensure_ascii=False).encode("utf-8")
    with lock:
        sock.sendall(struct.pack(">I", len(data)) + data + (payload or b""))


def _recv_exact(sock, n):
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(min(n - len(buf), 1 << 20))
        if not chunk:
            raise ConnectionError(tr("connessione chiusa"))
        buf += chunk
    return bytes(buf)


def recv_frame(sock):
    (n,) = struct.unpack(">I", _recv_exact(sock, 4))
    if n > 64 * 1024 * 1024:
        raise ConnectionError(tr("frame troppo grande"))
    obj = json.loads(_recv_exact(sock, n).decode("utf-8"))
    payload = _recv_exact(sock, obj["bin"]) if obj.get("bin") else None
    return obj, payload


_fp_cache = {}


def fingerprint(path):
    """Impronta veloce: dimensione + SHA-1 del primo e dell'ultimo MB (con cache per data di modifica)."""
    try:
        st = os.stat(path)
    except OSError:
        return None
    key = (path, st.st_size, st.st_mtime)
    if key in _fp_cache:
        return _fp_cache[key]
    h = hashlib.sha1(str(st.st_size).encode())
    with open(path, "rb") as f:
        h.update(f.read(1 << 20))
        if st.st_size > 2 << 20:
            f.seek(-(1 << 20), os.SEEK_END)
            h.update(f.read(1 << 20))
    fp = f"{st.st_size}:{h.hexdigest()[:20]}"
    _fp_cache[key] = fp
    return fp


def media_files(show):
    """{percorso assoluto: [id cue]} dei file usati dallo show."""
    out = {}
    for c in show.every_cue():          # anche le cue delle altre versioni
        if getattr(c, "file", "") and os.path.isfile(c.file):
            out.setdefault(os.path.abspath(c.file), []).append(c.id)
    return out


def client_media(show, perms):
    """{percorso: [id cue]} dei file che servono a una secondaria: tutto lo show (perms con «*») oppure
    solo le liste di sua competenza (versione attiva)."""
    if "*" in (perms or {}):
        return media_files(show)
    out = {}
    for lst in show.lists:
        if lst.id in perms:
            for c in lst.cues:
                if getattr(c, "file", "") and os.path.isfile(c.file):
                    out.setdefault(os.path.abspath(c.file), []).append(c.id)
    return out


def filter_show_data(data, perms):
    """Dati dello show con le sole liste di competenza (MAIN vuota se non è tra queste) e la sola versione
    attiva: la secondaria non vede né riceve il resto del progetto."""
    from .model import MAIN_ID
    out = dict(data)
    if MAIN_ID not in perms:
        out["cues"] = []
    out["panels"] = [p for p in data.get("panels") or [] if p.get("id") in perms]
    out["versions"] = [v for v in data.get("versions") or [] if v.get("id") == data.get("active_version")]
    return out


def local_rel(path, base, fp):
    """Percorso relativo del file nella cartella dello slave."""
    if base:
        try:
            rel = os.path.relpath(path, base)
            if not rel.startswith(".."):
                return portable_rel(rel)
        except ValueError:
            pass
    return f"_esterni/{fp.split(':')[-1][:8]}_{file_basename(path)}"


def route_ip(host):
    """Indirizzo IPv4 di questa macchina verso «host» (quello che l'altro vede), senza inviare nulla."""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect((host, 9))
            return s.getsockname()[0]
        finally:
            s.close()
    except OSError:
        return ""


def discover_masters(port=DEFAULT_PORT, timeout=1.2):
    """[{name, host, port, show}] dei master in rete (broadcast UDP sulla porta+1)."""
    from .mixers import broadcast_addresses
    from .webserver import local_addresses
    found = {}
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        s.bind(("0.0.0.0", 0))
        ips = local_addresses()
        for b in broadcast_addresses(ips) + ["127.0.0.1"]:
            try:
                s.sendto(DISCOVER_MSG, (b, port + 1))
            except OSError:
                pass
        end = time.monotonic() + timeout
        while True:
            left = end - time.monotonic()
            if left <= 0:
                break
            s.settimeout(left)
            try:
                data, (ip, _p) = s.recvfrom(4096)
            except socket.timeout:
                break
            except OSError:
                break
            try:
                info = json.loads(data.decode("utf-8"))
            except ValueError:
                continue
            if info.get("app") == PROTOCOL_ID:
                host = ip if ip != "127.0.0.1" or not ips else ip
                found[(info.get("id"), host)] = dict(info, host=host)
    finally:
        s.close()
    # la stessa istanza vista da più interfacce: una sola riga (preferisce l'indirizzo non locale)
    by_id = {}
    for (iid, host), info in found.items():
        if iid not in by_id or by_id[iid]["host"].startswith("127."):
            by_id[iid] = info
    return list(by_id.values())


# =========================================================================== hub
class ClusterHub(QObject):
    """Ruolo di questa istanza nella rete: master (server), slave (client) o nessuno."""
    joinRequest = Signal(str, str, str, str)       # id client, nome, indirizzo, modalità
    clientsChanged = Signal()
    showReceived = Signal(object, object)          # dati dello show (rimappati), info hardware del master
    commandReceived = Signal(str, object, object, object)   # metodo, args, kwargs, seme
    syncProgress = Signal(str, int, int)           # testo, fatti, totale
    syncDone = Signal(bool, str)
    masterLost = Signal()
    masterBack = Signal()
    status = Signal(str)
    slaveShow = Signal(object, str, object)        # (master) show modificato da una secondaria: dati, nome, permessi
    roleChanged = Signal()                         # master / slave / nessuno (anche dal thread di rete)
    chatReceived = Signal(object)                  # messaggio tra istanze: {from, from_id, to, text, ts}
    rosterChanged = Signal()                       # elenco delle istanze collegate (per i messaggi)
    kicked = Signal(str)                           # (slave) il master ci ha disconnesso: motivo
    stateReceived = Signal(object)                 # (slave) cosa sta facendo il master: playhead e cue attive
    _startWatch = Signal()

    def __init__(self, ctrl, parent=None):
        super().__init__(parent)
        self.ctrl = ctrl
        self.role = None             # None | "master" | "slave"
        self.instance_id = uuid.uuid4().hex[:8]
        self.name = socket.gethostname()
        self.allow_slave_edit = False   # (master) le secondarie possono aggiornare il progetto
        self.upload_dir_fn = None    # (master) () -> cartella per i file inviati dalle secondarie
        self.can_edit = False        # (slave) il master accetta le nostre modifiche
        self.perms = {"*": "control"}  # (slave) liste di competenza: {"*" | id lista: "control" | "edit"}
        self.chat = []               # messaggi tra istanze (ricevuti e inviati), il più recente in fondo
        self.roster = []             # [{id, name, role}] istanze della rete (master compreso)
        self._kicked = False
        self.state_fn = None         # (master) () -> {"ph": {lista: indice}, "run": {cue: secondi}, …}
        self._last_state = None
        self._state_at = 0.0
        self.web_info = {"on": False, "port": 0}   # interfaccia web di questa istanza (per la riserva web)
        self.osc_clients = {}        # programmi OSC che si sono presentati: id -> {app, version, name, host, port, …}
        self.master_osc_clients = []  # (slave) quelli del master, da avvisare se questa istanza viene promossa
        self.to_master = {}          # (slave) percorso locale -> percorso sul master
        self._put_wait = {}          # (slave) percorso locale -> [Event, percorso sul master | errore]
        self.show_fn = None          # () -> Show (master)
        self.hw_fn = None            # () -> dict hardware (master)
        # master
        self.server = None
        self.udp = None
        self.port = 0
        self.clients = {}            # id -> dict(sock, lock, name, addr, mode, accepted, last)
        self._pending = {}           # id -> threading.Event / risposta
        self._last_hash = None
        self._depth = 0
        self._applying = False
        self._wrapped = False
        # slave
        self.sock = None
        self.slock = threading.Lock()
        self.mode = "slave"          # "slave" | "redundancy"
        self.sync_mode = "diff"      # "full" | "diff"
        self.copy_settings = True
        self.media_dir = ""
        self.master_info = {}
        self.last_hb = 0.0
        self.lost = False
        self.lost_ms = 500
        self.hb_timer = QTimer(self)
        self.hb_timer.setInterval(HEARTBEAT_MS)
        self.hb_timer.timeout.connect(self._heartbeat)
        self.watch = QTimer(self)
        self.watch.setInterval(50)
        self.watch.timeout.connect(self._watchdog)
        self.change_timer = QTimer(self)
        self.change_timer.setInterval(200)
        self.change_timer.timeout.connect(self._check_changes)
        self._startWatch.connect(self.watch.start)          # il thread di rete avvia il timer nel thread di Qt
        self._wrap_controller()

    # ------------------------------------------------------------------ controller
    def _wrap_controller(self):
        """I metodi «REPLICATED» del controller passano dall'hub: sul master si ritrasmettono (solo la
        chiamata esterna, non quelle che fa al suo interno); sullo slave in ridondanza i comandi locali sono
        bloccati (tranne lo stop di emergenza) perché comanda il master."""
        if self._wrapped:
            return
        self._wrapped = True
        ctrl = self.ctrl
        for name in REPLICATED + GUARDED:
            orig = getattr(ctrl, name)

            def w(*a, _orig=orig, _name=name, **k):
                if self._depth == 0 and _name not in GUARDED:
                    if self.role == "slave" and self.mode == "redundancy" and not self._applying \
                            and _name not in ("stop_all",) and not self.lost:
                        self.status.emit(tr("Ridondanza: i comandi arrivano dal master"))
                        return None
                    if self.role == "master" and self.clients:
                        self._broadcast_cmd(_name, a, k)
                self._depth += 1
                try:
                    return _orig(*a, **k)
                finally:
                    self._depth -= 1
            setattr(ctrl, name, w)
        try:                                   # il timer del motore chiama _tick: va ricollegato al wrapper
            ctrl.timer.timeout.disconnect()
        except (RuntimeError, TypeError):
            pass
        ctrl.timer.timeout.connect(ctrl._tick)

    @staticmethod
    def _enc(v):
        from .model import Cue, CueList
        if isinstance(v, Cue):
            return {"$cue": v.id}
        if isinstance(v, CueList):
            return {"$list": v.id}
        if isinstance(v, (list, tuple)):
            return [ClusterHub._enc(x) for x in v]
        if isinstance(v, (int, float, str, bool)) or v is None:
            return v
        return None

    def _dec(self, v):
        show = self.ctrl.show
        if isinstance(v, dict) and "$cue" in v:
            for c in show.all_cues():
                if c.id == v["$cue"]:
                    return c
            raise KeyError(v["$cue"])
        if isinstance(v, dict) and "$list" in v:
            lst = show.list_by_id(v["$list"])
            if lst is None:
                raise KeyError(v["$list"])
            return lst
        if isinstance(v, list):
            return [self._dec(x) for x in v]
        return v

    def _broadcast_cmd(self, name, a, k):
        msg = {"t": "cmd", "fn": name, "args": [self._enc(x) for x in a],
               "kw": {kk: self._enc(vv) for kk, vv in k.items()},
               "seed": [self.ctrl.seed_base, self.ctrl.seed_count],
               "view": self.ctrl.show.current.id}        # i comandi senza lista agiscono su quella visualizzata
        for cid, c in list(self.clients.items()):
            if c.get("accepted") and c.get("mode") == "redundancy":
                self._send_client(cid, msg)

    def apply_command(self, fn, args, kw, extra):
        """Sullo slave: esegue il comando del master (nel thread di Qt), con la stessa lista visualizzata
        del master (i comandi senza lista, come il clic su una riga, agiscono su quella)."""
        if fn not in REPLICATED:
            return
        seed, view = extra if isinstance(extra, list) and len(extra) == 2 else (None, None)   # [seme, lista]
        show = self.ctrl.show
        old_view = show.view
        if view:
            for i, lst in enumerate(show.lists):
                if lst.id == view:
                    show.view = i
                    break
        try:
            self._apply_command(fn, args, kw, seed)
        finally:
            show.view = old_view

    def _apply_command(self, fn, args, kw, seed):
        try:
            a = [self._dec(x) for x in args or []]
            k = {kk: self._dec(vv) for kk, vv in (kw or {}).items()}
        except KeyError:
            return                    # cue non (ancora) presente
        if seed:
            self.ctrl.seed_base, self.ctrl.seed_count = str(seed[0]), int(seed[1])
        self._applying = True
        try:
            getattr(self.ctrl, fn)(*a, **k)
        except Exception as e:
            self.status.emit(tr("Comando del master «{0}» non eseguito: {1}", fn, e))
        finally:
            self._applying = False

    # ================================================================== MASTER
    def start_master(self, port, show_fn, hw_fn):
        self.stop_master()
        self.show_fn, self.hw_fn = show_fn, hw_fn
        try:
            srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            srv.bind(("0.0.0.0", int(port)))
            srv.listen(8)
        except OSError as e:
            self.status.emit(tr("Istanze secondarie: porta {0} non disponibile ({1})", port, e))
            return False
        self.server, self.port, self.role = srv, int(port), "master"
        threading.Thread(target=self._accept_loop, args=(srv,), daemon=True, name="cluster-accept").start()
        try:
            u = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            u.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            u.bind(("0.0.0.0", int(port) + 1))
            self.udp = u
            threading.Thread(target=self._udp_loop, args=(u,), daemon=True, name="cluster-udp").start()
        except OSError:
            self.udp = None
        self._last_hash = None
        self.roster = self._roster_items()
        self.hb_timer.start()
        self.change_timer.start()
        self.clientsChanged.emit()
        self.roleChanged.emit()
        return True

    def stop_master(self):
        for cid in list(self.clients):
            self._drop(cid)
        for s in (self.server, self.udp):
            try:
                if s is not None:
                    s.close()
            except OSError:
                pass
        self.server = self.udp = None
        self.roster = []
        if self.role == "master":
            self.role = None
            self.roleChanged.emit()
        self.hb_timer.stop()
        self.change_timer.stop()
        self.clientsChanged.emit()

    def _udp_loop(self, u):
        while self.udp is u:
            try:
                data, addr = u.recvfrom(1024)
            except OSError:
                return
            if data.strip() == DISCOVER_MSG:
                sh = self.show_fn() if self.show_fn else None
                info = {"app": PROTOCOL_ID, "id": self.instance_id, "name": self.name, "port": self.port,
                        "show": os.path.basename(sh.path) if sh is not None and sh.path else tr("senza titolo"),
                        "slaves": sum(1 for c in self.clients.values() if c.get("accepted"))}
                try:
                    u.sendto(json.dumps(info).encode("utf-8"), addr)
                except OSError:
                    pass

    def _accept_loop(self, srv):
        while self.server is srv:
            try:
                sock, addr = srv.accept()
            except OSError:
                return
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            cid = uuid.uuid4().hex[:8]
            self.clients[cid] = {"sock": sock, "lock": threading.Lock(), "addr": addr[0], "name": "?",
                                 "mode": "slave", "accepted": False, "last": time.monotonic(),
                                 "q": deque(), "files": deque(), "cond": threading.Condition(), "closed": False}
            threading.Thread(target=self._client_loop, args=(cid,), daemon=True, name=f"cluster-{cid}").start()
            threading.Thread(target=self._writer_loop, args=(cid,), daemon=True, name=f"cluster-w-{cid}").start()

    def _send_client(self, cid, obj, payload=None):
        """Mette il messaggio in coda: lo spedisce il thread di scrittura del client (l'interfaccia e il
        thread di lettura non restano mai bloccati da una rete lenta). Heartbeat e comandi passano
        sempre davanti ai file in trasferimento."""
        c = self.clients.get(cid)
        if c is None or c["closed"]:
            return False
        with c["cond"]:
            c["q"].append((obj, payload))
            c["cond"].notify()
        return True

    def _writer_loop(self, cid):
        c = self.clients.get(cid)
        if c is None:
            return
        cond = c["cond"]
        try:
            while not c["closed"]:
                with cond:
                    while not c["closed"] and not c["q"] and not c["files"]:
                        cond.wait(1.0)
                    if c["closed"]:
                        return
                    item = c["q"].popleft() if c["q"] else None
                    job = c["files"][0] if item is None else None
                if item is not None:
                    send_frame(c["sock"], c["lock"], *item)
                    continue
                try:
                    frame = next(job)              # un blocco per volta: poi di nuovo i messaggi urgenti
                except StopIteration:
                    with cond:
                        if c["files"] and c["files"][0] is job:
                            c["files"].popleft()
                    continue
                send_frame(c["sock"], c["lock"], *frame)
        except OSError:
            self._drop(cid)

    def _drop(self, cid):
        c = self.clients.pop(cid, None)
        if c is not None and c.get("accepted"):
            threading.Thread(target=self._send_roster, daemon=True).start()
        if c is not None:
            with c["cond"]:
                c["closed"] = True
                c["q"].clear()
                c["files"].clear()
                c["cond"].notify_all()
            try:
                c["sock"].shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                c["sock"].close()
            except OSError:
                pass
            if c.get("accepted"):
                self.status.emit(tr("Istanza secondaria «{0}» scollegata", c['name']))
            self.clientsChanged.emit()

    def answer(self, cid, ok, perms=None):
        """Risposta della finestra di conferma (thread di Qt). perms: {"*": "control"|"edit"} per tutto il
        progetto oppure {id lista: "control"|"edit"} solo per alcuni MAIN / PANEL / GRID."""
        ev = self._pending.get(cid)
        if ev is not None:
            ev["ok"] = ok
            ev["perms"] = perms
            ev["ev"].set()

    def default_perms(self):
        return {"*": "edit" if self.allow_slave_edit else "control"}

    def client_perms(self, cid):
        c = self.clients.get(cid) or {}
        return c.get("perms") or self.default_perms()

    def client_can_edit(self, cid):
        return "edit" in self.client_perms(cid).values()

    def _client_loop(self, cid):
        c = self.clients.get(cid)
        sock = c["sock"]
        try:
            hello, _ = recv_frame(sock)
            if hello.get("t") != "hello" or hello.get("proto") != PROTO:
                send_frame(sock, c["lock"], {"t": "reject", "why": tr("versione del protocollo diversa")})
                raise ConnectionError(tr("hello non valido"))
            c.update(name=str(hello.get("name") or c["addr"]), mode=hello.get("mode") or "slave",
                     iid=str(hello.get("id") or cid))
            ev = {"ev": threading.Event(), "ok": False, "perms": None}
            self._pending[cid] = ev
            self.joinRequest.emit(cid, c["name"], c["addr"], c["mode"])
            ev["ev"].wait(120)
            self._pending.pop(cid, None)
            if not ev["ok"]:
                send_frame(sock, c["lock"], {"t": "reject", "why": tr("richiesta rifiutata dal master")})
                raise ConnectionError("rifiutato")
            perms = ev.get("perms") or self.default_perms()
            if c["mode"] == "redundancy":              # la ridondanza esegue tutto lo show
                perms = {"*": perms.get("*", "control") if "*" in perms else self.default_perms()["*"]}
            c["perms"] = perms
            c["accepted"] = True
            self._send_client(cid, {"t": "welcome", "name": self.name, "id": self.instance_id,
                                    "edit": self.client_can_edit(cid), "perms": perms})
            self.clientsChanged.emit()
            self._send_roster()
            self.status.emit(tr("Istanza secondaria «{0}» collegata ({1})", c['name'], c['mode']))
            while cid in self.clients:
                msg, _ = recv_frame(sock)
                c["last"] = time.monotonic()
                t = msg.get("t")
                if t == "get_show":
                    self._send_show(cid)
                elif t == "get_file":
                    self._send_file(cid, msg.get("path"))
                elif t == "put_begin":
                    self._receive_upload(cid, sock, msg)
                elif t == "show_up":
                    if self.client_can_edit(cid):
                        perms = dict(self.client_perms(cid))
                        self.slaveShow.emit(msg.get("data"), c["name"], perms)
                        if "*" not in perms:
                            # accesso limitato: le modifiche alle liste non consentite non entrano; si rimanda
                            # alla secondaria lo show del master (anche se qui non è cambiato) per riportarle
                            # indietro, appena il master ha applicato la parte consentita
                            threading.Timer(0.4, self._resend_show, args=(cid,)).start()
                    else:
                        self._send_client(cid, {"t": "edit_refused"})
                elif t == "web_info":
                    c["web"] = {"on": bool(msg.get("on")), "port": int(msg.get("port") or 0)}
                    self.clientsChanged.emit()
                elif t == "chat":
                    self._route_chat(dict(msg, from_id=c.get("iid"), **{"from": msg.get("from") or c["name"]}), cid)
        except (OSError, ConnectionError, ValueError, struct.error):
            pass
        finally:
            self._drop(cid)

    def _receive_upload(self, cid, sock, msg):
        """File nuovo aggiunto su una secondaria: si salva nella cartella dello show del master."""
        name = file_basename(msg.get("name") or "file")
        local = msg.get("local")
        ok = self.client_can_edit(cid) and self.upload_dir_fn is not None
        dest = None
        out = None
        if ok:
            d = self.upload_dir_fn()
            os.makedirs(d, exist_ok=True)
            dest = os.path.join(d, name)
            k = 1
            while os.path.exists(dest):          # mai sovrascrivere un file del master
                root, ext = os.path.splitext(name)
                dest = os.path.join(d, f"{root}_{k}{ext}")
                k += 1
            out = open(dest + ".part", "wb")
        try:
            while True:
                m, payload = recv_frame(sock)
                self.clients.get(cid, {})["last"] = time.monotonic()     # upload lungo: la secondaria è viva
                t = m.get("t")
                if t == "put_chunk":
                    if out is not None:
                        out.write(payload or b"")
                elif t == "put_end":
                    break
                elif t == "hb":
                    pass
        finally:
            if out is not None:
                out.close()
        if ok:
            replace_file(dest + ".part", dest)
            self._send_client(cid, {"t": "put_ok", "local": local, "path": dest})
        else:
            self._send_client(cid, {"t": "put_err", "local": local, "why": tr("aggiornamento del progetto non consentito")})

    def _show_message(self, cid=None):
        sh = self.show_fn()
        base = os.path.dirname(os.path.abspath(sh.path)) if sh.path else ""
        data = sh.to_data(base or None)
        perms = self.client_perms(cid) if cid is not None else {"*": "edit"}
        if "*" not in perms:
            data = filter_show_data(data, perms)
        files = []
        for path, ids in client_media(sh, perms).items():
            fp = fingerprint(path)
            if fp:
                files.append({"path": path, "rel": local_rel(path, base, fp), "fp": fp,
                              "size": int(fp.split(":")[0]), "cues": ids})
        try:
            self._last_hash = hashlib.sha1(json.dumps(sh.to_data(None), sort_keys=True, default=str)
                                           .encode()).hexdigest()
        except Exception:
            pass
        return {"t": "show", "data": data, "base": base, "files": files, "edit": "edit" in perms.values(),
                "perms": perms,
                "name": os.path.basename(sh.path) if sh.path else "senza-titolo.cueshow",
                "playheads": dict(self.ctrl.playheads), "hw": self.hw_fn() if self.hw_fn else {},
                "seed": [self.ctrl.seed_base, self.ctrl.seed_count]}

    def _resend_show(self, cid):
        c = self.clients.get(cid)
        if c is None or not c.get("accepted"):
            return
        try:
            msg = self._show_message(cid)
            msg["update"] = True
            self._send_client(cid, msg)
        except (OSError, RuntimeError):
            pass

    def _send_show(self, cid):
        self._send_client(cid, self._show_message(cid))

    def _send_file(self, cid, path):
        """Richiesta di un file: lo spedisce il thread di scrittura, a blocchi (il thread di lettura resta
        libero di ricevere gli heartbeat della secondaria, che altrimenti verrebbe scollegata)."""
        sh = self.show_fn()
        allowed = client_media(sh, self.client_perms(cid))
        if path not in allowed:
            self._send_client(cid, {"t": "file_err", "path": path, "why": tr("file non usato dallo show")})
            return
        c = self.clients.get(cid)
        if c is None:
            return
        with c["cond"]:
            c["files"].append(self._file_frames(path))
            c["cond"].notify()

    @staticmethod
    def _file_frames(path):
        try:
            f = open(path, "rb")
        except OSError as e:
            yield {"t": "file_err", "path": path, "why": str(e)}, None
            return
        try:
            yield {"t": "file_begin", "path": path, "size": os.fstat(f.fileno()).st_size}, None
            while True:
                try:
                    block = f.read(CHUNK)
                except OSError as e:
                    yield {"t": "file_err", "path": path, "why": str(e)}, None
                    return
                if not block:
                    break
                yield {"t": "chunk"}, block
        finally:
            f.close()
        yield {"t": "file_end", "path": path, "fp": fingerprint(path)}, None

    def _heartbeat(self):
        now = time.monotonic()
        msg = {"t": "hb", "ts": time.time()}
        for cid, c in list(self.clients.items()):
            if not c.get("accepted"):
                continue
            if now - c["last"] > CLIENT_TIMEOUT:  # lo slave non risponde più
                self._drop(cid)
                continue
            self._send_client(cid, msg)
        self._send_state(now)

    def _send_state(self, now):
        """(master) Cosa sta facendo: playhead di ogni lista e cue attive. Parte quando cambia (e comunque
        ogni secondo, così la ridondanza si riallinea se ha perso qualcosa)."""
        if self.state_fn is None or not any(c.get("accepted") for c in self.clients.values()):
            self._last_state = None
            return
        try:
            st = self.state_fn()
        except Exception:
            return
        key = json.dumps({"ph": st.get("ph"), "run": sorted(st.get("run") or {}), "view": st.get("view"),
                          "paused": st.get("paused"), "paused_all": st.get("paused_all"),
                          "texts": {k: [v.get("i"), v.get("go")] for k, v in (st.get("texts") or {}).items()}},
                         sort_keys=True)
        if key == self._last_state and now - self._state_at < 1.0:
            return
        self._last_state, self._state_at = key, now
        msg = dict(st, t="state", osc_clients=self.osc_client_rows())
        for cid, c in list(self.clients.items()):
            if c.get("accepted"):
                self._send_client(cid, msg)

    def failover_web(self):
        """(master) Interfacce web delle istanze in ridondanza: la pagina web le usa se il master cade."""
        out = []
        for c in list(self.clients.values()):
            w = c.get("web") or {}
            if c.get("accepted") and c.get("mode") == "redundancy" and w.get("on") and w.get("port"):
                out.append({"name": c["name"], "url": f"http://{c['addr']}:{w['port']}/"})
        return out

    def set_web_info(self, on, port):
        """Interfaccia web di questa istanza accesa/spenta: lo slave lo comunica al master."""
        self.web_info = {"on": bool(on), "port": int(port or 0)}
        if self.role == "slave" and self.sock is not None:
            try:
                self._send(dict(self.web_info, t="web_info"))
            except OSError:
                pass

    def _check_changes(self):
        """Modifiche del progetto sul master → subito alle secondarie."""
        if not any(c.get("accepted") for c in self.clients.values()) or self.show_fn is None:
            self._last_hash = None
            return
        sh = self.show_fn()
        try:
            blob = json.dumps(sh.to_data(None), sort_keys=True, default=str)
        except Exception:
            return
        h = hashlib.sha1(blob.encode()).hexdigest()
        if h == self._last_hash:
            return
        if self._last_hash is None:
            self._last_hash = h
            return
        for cid, c in list(self.clients.items()):
            if c.get("accepted"):
                msg = self._show_message(cid)          # ognuna riceve solo le liste di sua competenza
                msg["update"] = True
                self._send_client(cid, msg)

    def client_list(self):
        return [(c["name"], c["addr"], c["mode"]) for c in self.clients.values() if c.get("accepted")]

    def client_rows(self):
        """(master) [(cid, nome, indirizzo, modalità, permessi)] delle istanze accettate."""
        return [(cid, c["name"], c["addr"], c["mode"], c.get("perms") or self.default_perms())
                for cid, c in list(self.clients.items()) if c.get("accepted")]

    def kick(self, cid, why=""):
        """(master) Disconnette un'istanza: riceve il motivo e non si considera «master perso»."""
        c = self.clients.get(cid)
        if c is None:
            return
        self._send_client(cid, {"t": "kicked", "why": why or tr("disconnessa dal master")})
        name = c["name"]
        threading.Timer(0.4, self._drop, args=(cid,)).start()     # il messaggio parte prima della chiusura
        self.status.emit(tr("Istanza «{0}» disconnessa", name))

    # ------------------------------------------------------------------ messaggi tra istanze
    def _roster_items(self):
        items = [{"id": self.instance_id, "name": self.name, "role": "master"}]
        items += [{"id": c.get("iid"), "name": c["name"], "role": c["mode"]}
                  for c in list(self.clients.values()) if c.get("accepted")]
        return items

    def _send_roster(self):
        if self.role != "master":
            return
        self.roster = self._roster_items()
        self.rosterChanged.emit()
        for cid, c in list(self.clients.items()):
            if c.get("accepted"):
                self._send_client(cid, {"t": "roster", "items": self.roster})

    def send_chat(self, text, to="*", sender=None):
        """Messaggio a tutte le istanze collegate (to="*") o a una sola (id istanza). sender: nome di chi
        scrive se non è l'operatore di questa istanza (es. «Marco (web · Regia)»). Senza collegamenti il
        messaggio resta qui (operatore e interfaccia web di questa istanza)."""
        text = str(text or "").strip()[:2000]
        if not text:
            return False
        msg = {"t": "chat", "from": sender or self.name, "from_id": self.instance_id, "to": to or "*",
               "text": text, "ts": time.time()}
        if self.role == "master":
            self._route_chat(msg, None)
        elif self.role == "slave" and self.sock is not None and not self.lost:
            try:
                self._send(msg)
            except OSError:
                pass                     # master irraggiungibile: il messaggio resta qui
            self._store_chat(msg)
        else:
            self._store_chat(msg)
        return True

    def recipients(self):
        """[(id, nome)] a cui si può scrivere: tutte le istanze della rete, questa compresa."""
        if self.role is None or not self.roster:
            return [(self.instance_id, self.name)]
        return [(r.get("id"), r.get("name")) for r in self.roster if r.get("id")]

    def _store_chat(self, msg):
        self.chat_seq = getattr(self, "chat_seq", 0) + 1
        self.chat.append(dict({k: msg.get(k) for k in ("from", "from_id", "to", "text", "ts")}, seq=self.chat_seq))
        del self.chat[:-500]
        self.chatReceived.emit(self.chat[-1])

    def _route_chat(self, msg, from_cid):
        """(master) Consegna un messaggio: a tutti, al master o a una secondaria."""
        to = msg.get("to") or "*"
        if to in ("*", self.instance_id) or from_cid is None:
            self._store_chat(msg)
        for cid, c in list(self.clients.items()):
            if cid == from_cid or not c.get("accepted"):
                continue
            if to == "*" or c.get("iid") == to:
                self._send_client(cid, msg)

    # ================================================================== SLAVE
    def connect_slave(self, host, port, mode, sync_mode, copy_settings, media_dir, lost_ms=500):
        """Avvia il collegamento (thread); l'esito arriva con syncDone / showReceived."""
        self.disconnect_slave()
        self.stop_master()
        self.mode, self.sync_mode, self.copy_settings = mode, sync_mode, copy_settings
        self.media_dir = media_dir
        self.lost_ms = max(200, int(lost_ms))
        self.master_info = {"host": host, "port": int(port)}
        threading.Thread(target=self._slave_loop, args=(host, int(port)), daemon=True, name="cluster-slave").start()

    def can_edit_list(self, list_id):
        """(slave) Si possono modificare le cue di questa lista?"""
        if self.role != "slave":
            return True
        mode = self.perms.get("*") or self.perms.get(list_id)
        return self.can_edit and mode == "edit"

    def disconnect_slave(self):
        s, self.sock = self.sock, None
        self.roster = []
        self.watch.stop()
        if s is not None:
            try:
                s.close()
            except OSError:
                pass
        if self.role == "slave":
            self.role = None
            self.roleChanged.emit()
        self.lost = False

    def _send(self, obj):
        if self.sock is not None:
            send_frame(self.sock, self.slock, obj)

    def _slave_loop(self, host, port):
        sock = None
        try:
            self.syncProgress.emit(tr("Collegamento a {0}:{1}…", host, port), 0, 0)
            sock = socket.create_connection((host, port), timeout=5)
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            self.sock = sock
            send_frame(sock, self.slock, {"t": "hello", "proto": PROTO, "name": self.name, "mode": self.mode,
                                          "id": self.instance_id})
            self.syncProgress.emit(tr("In attesa della conferma sul master…"), 0, 0)
            sock.settimeout(130)
            msg, _ = recv_frame(sock)
            if msg.get("t") != "welcome":
                raise ConnectionError(msg.get("why") or "rifiutato")
            self.master_info.update(name=msg.get("name"), id=msg.get("id"))
            self.can_edit = bool(msg.get("edit"))
            self.perms = msg.get("perms") or {"*": "edit" if self.can_edit else "control"}
            self._kicked = False
            sock.settimeout(None)
            self.role = "slave"
            self.last_hb = time.monotonic()
            self.lost = False
            self._synced = False
            self.roleChanged.emit()               # «Esci dalla modalità slave» subito, anche durante il download
            self._startWatch.emit()
            self._send(dict(self.web_info, t="web_info"))
            self._send({"t": "get_show"})
            first = True
            self._queue = []
            while self.sock is sock:
                msg, payload = self._next(sock)
                if msg.get("t") == "show":
                    self._sync_show(sock, msg, full=first and self.sync_mode == "full", first=first)
                    first = False
        except (OSError, ConnectionError, ValueError, struct.error) as e:
            if self._kicked and self.sock is sock:         # disconnessa dal master: non è un master perso
                if not getattr(self, "_synced", True):
                    self.syncDone.emit(False, str(e))
                self.kicked.emit(str(e))
            elif self.role != "slave":
                self.syncDone.emit(False, str(e))
            elif self.sock is sock:
                if not getattr(self, "_synced", True):     # interrotto durante la prima sincronizzazione
                    self.syncDone.emit(False, tr("trasferimento interrotto: {0}", e))
                self.status.emit(tr("Collegamento al master interrotto: {0}", e))
                if not self.lost:                          # connessione chiusa = master perso subito
                    self.lost = True
                    self.masterLost.emit()
        finally:
            if self.sock is sock and sock is not None:
                try:
                    sock.close()
                except OSError:
                    pass

    def _next(self, sock):
        """Messaggio successivo; heartbeat e comandi si smistano subito (anche durante un download)."""
        if self._queue:
            return self._queue.pop(0), None
        while True:
            msg, payload = recv_frame(sock)
            self.last_hb = time.monotonic()           # qualsiasi dato dal master: il master è vivo
            t = msg.get("t")
            if t == "hb":
                if self.lost:
                    self.lost = False
                    self.masterBack.emit()
                try:
                    self._send({"t": "hb"})
                except OSError:
                    pass
                continue
            if t == "cmd":
                self.last_hb = time.monotonic()
                self.commandReceived.emit(msg.get("fn"), msg.get("args"), msg.get("kw"),
                                          [msg.get("seed"), msg.get("view")])
                continue
            if self._dispatch_upload_reply(msg):
                continue
            return msg, payload

    def _dispatch_upload_reply(self, msg):
        """Messaggi del master che si gestiscono subito (anche durante un download)."""
        t = msg.get("t")
        if t == "chat":
            self._store_chat(msg)
            return True
        if t == "state":
            if isinstance(msg.get("osc_clients"), list):
                self.master_osc_clients = list(msg["osc_clients"])
            self.stateReceived.emit(msg)
            return True
        if t == "roster":
            self.roster = list(msg.get("items") or [])
            self.rosterChanged.emit()
            return True
        if t == "kicked":
            self._kicked = True
            raise ConnectionError(msg.get("why") or tr("disconnessa dal master"))
        if t in ("put_ok", "put_err"):
            w = self._put_wait.get(msg.get("local"))
            if w is not None:
                w[1] = msg.get("path") if t == "put_ok" else RuntimeError(msg.get("why") or "rifiutato")
                w[0].set()
            return True
        if t == "edit_refused":
            self.can_edit = False
            self.status.emit(tr("Il master non accetta modifiche dalle secondarie"))
            return True
        return False

    def _sync_show(self, sock, msg, full, first):
        files = msg.get("files") or []
        for f in files:                          # «/» dal master (anche Windows ↔ Linux/macOS), mai fuori cartella
            f["rel"] = local_path(f.get("rel") or file_basename(f.get("path", "")))
        os.makedirs(self.media_dir, exist_ok=True)
        need = []
        for f in files:
            local = os.path.join(self.media_dir, f["rel"])
            if full or not os.path.isfile(local) or fingerprint(local) != f["fp"]:
                need.append(f)
        total = sum(f["size"] for f in need)
        done = 0
        errors = []
        from_here = {m: l for l, m in self.to_master.items()}     # file caricati da qui: copia locale
        for f in list(need):
            src = from_here.get(f["path"])
            local = os.path.join(self.media_dir, f["rel"])
            if src and os.path.isfile(src) and fingerprint(src) == f["fp"]:
                import shutil
                os.makedirs(os.path.dirname(local), exist_ok=True)
                if os.path.abspath(src) != os.path.abspath(local):
                    shutil.copy2(src, local)
                need.remove(f)
        total = sum(f["size"] for f in need)
        for i, f in enumerate(need, 1):
            local = os.path.join(self.media_dir, f["rel"])
            os.makedirs(os.path.dirname(local), exist_ok=True)
            tmp = local + ".part"
            self.syncProgress.emit(tr("File {0}/{1}: {2}", i, len(need), os.path.basename(f['rel'])), done, total)
            self._send({"t": "get_file", "path": f["path"]})
            out = None
            while True:
                m, payload = recv_frame(sock)
                self.last_hb = time.monotonic()       # i blocchi del file valgono come heartbeat
                if self.lost:
                    self.lost = False
                    self.masterBack.emit()
                t = m.get("t")
                if t == "hb":
                    self._send({"t": "hb"})
                elif t == "cmd":
                    self.commandReceived.emit(m.get("fn"), m.get("args"), m.get("kw"), [m.get("seed"), m.get("view")])
                elif t == "show":
                    self._queue.append(m)          # aggiornamento arrivato durante il download
                elif self._dispatch_upload_reply(m):
                    pass
                elif t == "file_begin":
                    out = open(tmp, "wb")
                elif t == "chunk" and out is not None:
                    out.write(payload or b"")
                    done += len(payload or b"")
                    self.syncProgress.emit(tr("File {0}/{1}: {2}", i, len(need), os.path.basename(f['rel'])), done, total)
                elif t == "file_end":
                    if out is not None:
                        out.close()
                        replace_file(tmp, local)
                    break
                elif t == "file_err":
                    if out is not None:
                        out.close()
                        try:
                            os.remove(tmp)
                        except OSError:
                            pass
                    errors.append(f"{f['rel']}: {m.get('why')}")
                    break
        # percorsi dello show rimappati sulla cartella locale
        remap = {f["path"]: os.path.join(self.media_dir, f["rel"]) for f in files}
        self.to_master.update({v: k for k, v in remap.items()})
        self.can_edit = bool(msg.get("edit", self.can_edit))
        if msg.get("perms"):
            self.perms = msg["perms"]
        info = {"remap": remap, "base": msg.get("base"), "name": msg.get("name"), "hw": msg.get("hw") or {},
                "playheads": msg.get("playheads") or {}, "seed": msg.get("seed"), "first": first,
                "errors": errors, "downloaded": len(need), "files": len(files), "update": bool(msg.get("update"))}
        self.showReceived.emit(msg.get("data"), info)
        if first:
            self._synced = True
            self.syncDone.emit(True, tr("{0} file scaricati su {1}", len(need), len(files))
                                     + (tr(", {0} errori", len(errors)) if errors else ""))

    # ------------------------------------------------------------------ slave → master
    def push_show(self, show, settings=None):
        """Modifiche fatte sulla secondaria (se il master lo consente): carica i file nuovi e manda lo show
        con i percorsi del master. Gira in un thread: l'interfaccia non aspetta. «settings»: impostazioni da
        mandare al posto di quelle dello show (senza quelle rimaste locali)."""
        if self.role != "slave" or not self.can_edit or self.sock is None or self.lost:
            return
        data = show.to_data(None)
        if settings is not None:
            data["settings"] = settings
        threading.Thread(target=self._push_job, args=(data,), daemon=True, name="cluster-push").start()

    def _push_job(self, data):
        try:
            cues = list(data.get("cues") or [])
            for p in data.get("panels") or []:
                cues += p.get("cues") or []
            for v in data.get("versions") or []:        # cue delle altre versioni
                cues += v.get("cues") or []
                for p in v.get("panels") or []:
                    cues += p.get("cues") or []
            from .masks import file_shapes
            for d in [s for cd in cues for s in [cd] + list(file_shapes(cd))]:     # anche i PNG delle maschere
                f = d.get("file") or ""
                d.pop("file_rel", None)
                if not f:
                    continue
                if f in self.to_master:
                    d["file"] = self.to_master[f]
                elif os.path.isfile(f):
                    d["file"] = self._upload(f)
                    self.to_master[f] = d["file"]
            if not self.copy_settings:
                data.pop("settings", None)
            self._send({"t": "show_up", "data": data})
            self.status.emit(tr("Modifiche inviate al master"))
        except (OSError, RuntimeError) as e:
            self.status.emit(tr("Modifiche non inviate al master: {0}", e))

    def _upload(self, path):
        ev = [threading.Event(), None]
        self._put_wait[path] = ev
        self.status.emit(tr("Invio al master: {0}…", os.path.basename(path)))
        self._send({"t": "put_begin", "name": os.path.basename(path), "local": path,
                    "size": os.path.getsize(path)})
        with open(path, "rb") as f:
            while True:
                block = f.read(CHUNK)
                if not block:
                    break
                send_frame(self.sock, self.slock, {"t": "put_chunk"}, block)
        self._send({"t": "put_end", "local": path})
        if not ev[0].wait(60):
            raise RuntimeError(tr("il master non conferma {0}", os.path.basename(path)))
        self._put_wait.pop(path, None)
        if isinstance(ev[1], Exception):
            raise ev[1]
        return ev[1]

    def _watchdog(self):
        if self.role != "slave" or self.lost:
            return
        if (time.monotonic() - self.last_hb) * 1000 > self.lost_ms:
            self.lost = True
            self.masterLost.emit()

    # ------------------------------------------------------------------ programmi collegati via OSC
    def osc_hello(self, sender, args):
        """/cuestage/client/hello app versione nome porta_di_ritorno id [profilo]. Ritorna (client, nuovo)."""
        try:
            port = int(args[3])
        except (IndexError, TypeError, ValueError):
            return None, False
        cid = str(args[4]) if len(args) > 4 and str(args[4]) else f"{sender}:{port}"
        old = self.osc_clients.get(cid)
        c = {"id": cid, "app": str(args[0]) if args else "", "version": str(args[1]) if len(args) > 1 else "",
             "name": str(args[2]) if len(args) > 2 else sender, "host": sender, "port": port,
             "profiles": sorted(set((old or {}).get("profiles") or []) | ({str(args[5])} if len(args) > 5 else set())),
             "last": time.monotonic()}
        if old is not None and old.get("active") and old.get("host") == sender:
            c["active"] = old["active"]          # abbonamento alle cue attive: resta finché il programma è vivo
        self.osc_clients[cid] = c
        return c, old is None or old.get("host") != sender

    def osc_bye(self, cid):
        return self.osc_clients.pop(str(cid), None)

    def osc_client_rows(self):
        """Programmi OSC ancora vivi (senza i campi interni), per le secondarie e per la finestra Istanze."""
        now = time.monotonic()
        for k in [k for k, c in self.osc_clients.items() if now - c["last"] > OSC_CLIENT_TTL]:
            del self.osc_clients[k]
        return [{k: v for k, v in c.items() if k not in ("last", "active")} for c in self.osc_clients.values()]

    def osc_members(self):
        """IP delle istanze del gruppo (le secondarie collegate): un programma OSC accetta il cambio di master
        solo da queste."""
        return sorted({c["addr"] for c in self.clients.values() if c.get("accepted") and c.get("addr")})

    def announce_master(self, osc_port, old_host=""):
        """(appena promossa) Dice ai programmi OSC del vecchio master di mandare i comandi qui. Ritorna quanti."""
        from .remote import osc_send_args
        n = 0
        for c in self.master_osc_clients:
            host, port = c.get("host"), c.get("port")
            if not host or not port:
                continue
            try:
                osc_send_args(host, int(port), (c.get("ns") or "/cuestage") + "/master",
                              [route_ip(host), int(osc_port), self.name, old_host or ""])
            except Exception:  # noqa: BLE001
                continue
            self.osc_clients[c["id"]] = dict(c, last=time.monotonic())
            n += 1
        return n

    def promote(self):
        """Lo slave diventa indipendente (e master, se le istanze secondarie sono abilitate)."""
        self.disconnect_slave()
        self.role = None
        self.lost = False
        self.roleChanged.emit()
