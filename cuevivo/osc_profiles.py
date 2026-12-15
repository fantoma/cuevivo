"""Profili OSC: dispositivi (console luci, mixer, software…) con i loro comandi già pronti.

Un profilo è un file JSON in cuevivo/osc_profiles/ o in ~/.local/share/cuevivo/osc_profiles/:
  id, name, version (es. "1.0": da aumentare a ogni modifica, per gli aggiornamenti dal sito), port (porta OSC
  predefinita), discover (facoltativo: {"type": "artnet", "match": [...]}),
  notes, commands: [{id, label, address, args, params: [{id, label, type int|float|enum|text, …}], help}]
Indirizzo e argomenti usano i parametri tra graffe: "/pb/{pb}/go".
"""
from .i18n import tr
import json
import os
import socket
import struct
import time

from .system import data_dir

BUILTIN_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "osc_profiles")
USER_DIR = data_dir("osc_profiles")

_cache = None
_sources = {}


def sources():
    """{id: percorso del file da cui viene il profilo} (dopo profiles())."""
    profiles()
    return dict(_sources)


def profiles(reload=False):
    """{id: profilo}"""
    global _cache, _sources
    if _cache is not None and not reload:
        return _cache
    out = {}
    src = {}
    for d in (BUILTIN_DIR, USER_DIR):
        if not os.path.isdir(d):
            continue
        for fn in sorted(os.listdir(d)):
            if fn.endswith(".json"):
                try:
                    with open(os.path.join(d, fn), encoding="utf-8") as f:
                        p = json.load(f)
                    if p.get("id") and p.get("commands"):
                        out[p["id"]] = p
                        src[p["id"]] = os.path.join(d, fn)
                except (OSError, ValueError) as e:
                    print(tr("Profilo OSC {0} non valido: {1}", fn, e))
    _cache = out
    _sources = src
    return out


def is_builtin(profile_id):
    """Il profilo viene dai profili forniti con Cuevivo (e non è stato ridefinito dall'utente)."""
    return os.path.isfile(os.path.join(BUILTIN_DIR, f"{profile_id}.json")) and \
        not os.path.isfile(user_path(profile_id))


def user_path(profile_id):
    return os.path.join(USER_DIR, f"{profile_id}.json")


PARAM_TYPES = ("int", "float", "enum", "text")


def validate(p):
    """Errori di un profilo (lista vuota = valido): id, nome, comandi con id/etichetta/indirizzo, parametri usati
    negli indirizzi e negli argomenti che esistono, tipi noti, voci delle scelte."""
    import re
    errs = []
    if not re.fullmatch(r"[a-z0-9_]+", str(p.get("id") or "")):
        errs.append(tr("Id del profilo: solo lettere minuscole, cifre e «_»"))
    if not str(p.get("name") or "").strip():
        errs.append(tr("Il profilo non ha un nome"))
    cmds = p.get("commands") or []
    if not cmds:
        errs.append(tr("Il profilo non ha comandi"))
    seen = set()
    for c in cmds:
        cid = str(c.get("id") or "")
        lab = c.get("label") or cid or "?"
        if not re.fullmatch(r"[A-Za-z0-9_]+", cid):
            errs.append(tr("Comando «{0}»: id non valido (lettere, cifre, «_»)", lab))
        elif cid in seen:
            errs.append(tr("Comando «{0}»: id ripetuto", cid))
        seen.add(cid)
        if not str(c.get("label") or "").strip():
            errs.append(tr("Comando «{0}»: manca l'etichetta", cid))
        if not str(c.get("address") or "").startswith("/"):
            errs.append(tr("Comando «{0}»: l'indirizzo deve iniziare con /", lab))
        pids = set()
        for prm in c.get("params") or []:
            pid = str(prm.get("id") or "")
            if not re.fullmatch(r"[A-Za-z0-9_]+", pid):
                errs.append(tr("Comando «{0}»: parametro con id non valido", lab))
            if prm.get("type") not in PARAM_TYPES:
                errs.append(tr("Comando «{0}», parametro «{1}»: tipo non valido", lab, pid))
            if prm.get("type") == "enum" and not prm.get("items"):
                errs.append(tr("Comando «{0}», parametro «{1}»: una scelta senza voci", lab, pid))
            pids.add(pid)
        used = set(re.findall(r"{(\w+)}", " ".join([str(c.get("address") or "")] + [str(a) for a in c.get("args") or []])))
        for u in sorted(used - pids):
            errs.append(tr("Comando «{0}»: {{{1}}} non è un parametro", lab, u))
    return errs


def save_user(p):
    """Salva il profilo tra quelli dell'utente (sostituisce un profilo fornito con lo stesso id)."""
    os.makedirs(USER_DIR, exist_ok=True)
    with open(user_path(p["id"]), "w", encoding="utf-8") as f:
        json.dump(p, f, ensure_ascii=False, indent=2)
        f.write("\n")
    profiles(reload=True)


def delete_user(profile_id):
    try:
        os.remove(user_path(profile_id))
    except OSError:
        pass
    profiles(reload=True)


def command(profile_id, cmd_id):
    p = profiles().get(profile_id)
    if not p:
        return None, None
    for c in p["commands"]:
        if c["id"] == cmd_id:
            return p, c
    return p, None


def fade_param(profile_id, cmd_id):
    """(indice dell'argomento, parametro) del parametro che può sfumare nel comando («fade»: true), o (None, None).
    Un profilo ridefinito dall'utente senza il segno prende quello del profilo fornito con Cuevivo."""
    _p, c = command(profile_id, cmd_id)
    if c is None:
        return None, None
    prm = next((x for x in c.get("params") or [] if x.get("fade")), None)
    if prm is None:
        try:
            with open(os.path.join(BUILTIN_DIR, f"{profile_id}.json"), encoding="utf-8") as f:
                b = json.load(f)
            bc = next((x for x in b.get("commands") or [] if x.get("id") == cmd_id), {})
            pid = next((x["id"] for x in bc.get("params") or [] if x.get("fade")), None)
            prm = next((x for x in c.get("params") or [] if x["id"] == pid), None) if pid else None
        except (OSError, ValueError):
            prm = None
    if prm is None:
        return None, None
    for i, a in enumerate(c.get("args") or []):
        if "{" + prm["id"] + "}" in a:
            return i, prm
    return None, None


def _fmt(v, param):
    t = param.get("type")
    if t == "int":
        return str(int(float(v)))
    if t == "float":
        s = f"{float(v):g}"
        if param.get("force_float") and not any(ch in s for ch in ".en"):
            s += ".0"                         # «1.0»: argomento OSC float anche per i valori interi
        return s
    return str(v)


def param_values(cmd, values):
    vals = {}
    for prm in cmd.get("params") or []:
        v = (values or {}).get(prm["id"], prm.get("default", ""))
        vals[prm["id"]] = _fmt(v, prm)
    return vals


def render(profile_id, cmd_id, values):
    """(indirizzo, testo degli argomenti) del comando con i valori dei parametri."""
    p, c = command(profile_id, cmd_id)
    if c is None:
        raise KeyError(tr("comando «{0}» non presente nel profilo «{1}»", cmd_id, profile_id))
    vals = param_values(c, values)
    import re
    address = re.sub(r"/{2,}", "/", c["address"].format(**vals))     # «/{path}» con un percorso che inizia con /
    args = " ".join(a.format(**vals) for a in c.get("args") or [])
    return address, args


def describe(profile_id, cmd_id, values):
    """Testo breve per la lista delle cue: «GO di un playback · Playback 3»."""
    p, c = command(profile_id, cmd_id)
    if c is None:
        return cmd_id or "—"
    vals = param_values(c, values)
    parts = []
    for prm in c.get("params") or []:
        v = vals[prm["id"]]
        if prm.get("type") == "enum":
            v = dict((str(a), b) for a, b in prm.get("items") or []).get(str(v), v)
        parts.append(f"{prm['label']} {v}")
    return c["label"] + (" · " + ", ".join(parts) if parts else "")


# ---------------------------------------------------------------------------- ricerca in rete
def _artpoll_packet():
    return b"Art-Net\x00" + struct.pack("<H", 0x2000) + bytes([0, 14, 0x06, 0x00])


def discover_artnet(match=(), timeout=1.5):
    """Nodi Art-Net che rispondono ad ArtPoll: [{host, name, long, match}] (prima quelli che corrispondono)."""
    from .mixers import broadcast_addresses
    from .webserver import local_addresses
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        s.bind(("0.0.0.0", 6454))           # le risposte ArtPollReply arrivano sulla porta 6454
    except OSError:
        s.bind(("0.0.0.0", 0))
    found = {}
    try:
        for b in broadcast_addresses(local_addresses()) + ["2.255.255.255", "10.255.255.255"]:
            try:
                s.sendto(_artpoll_packet(), (b, 6454))
            except OSError:
                pass
        end = time.monotonic() + timeout
        while True:
            left = end - time.monotonic()
            if left <= 0:
                break
            s.settimeout(left)
            try:
                data, (ip, _p) = s.recvfrom(2048)
            except (socket.timeout, OSError):
                break
            if len(data) < 108 or not data.startswith(b"Art-Net\x00") or struct.unpack("<H", data[8:10])[0] != 0x2100:
                continue
            node_ip = ".".join(str(x) for x in data[10:14])
            short = data[26:44].split(b"\x00")[0].decode("latin-1", "replace").strip()
            long = data[44:108].split(b"\x00")[0].decode("latin-1", "replace").strip()
            text = f"{short} {long}".lower()
            hit = any(m.lower() in text for m in match) if match else True
            host = node_ip if node_ip != "0.0.0.0" else ip
            found[host] = {"host": host, "name": short or long or host, "long": long, "match": hit}
    finally:
        s.close()
    return sorted(found.values(), key=lambda r: (not r["match"], r["host"]))


def discover(profile):
    d = (profile or {}).get("discover") or {}
    if d.get("type") == "artnet":
        return discover_artnet(d.get("match") or ())
    return []
