"""Messaggi dell'autore ricevuti dal sito e risposte: archivio locale e coda di invio (senza interfaccia).

- data_dir("site_messages.json"): {"messages": {num: messaggio + "received_at", "read"}, "replies": [risposta]},
  così i messaggi e le risposte inviate restano visibili (Aiuto › Messaggi dall'autore…).
- data_dir("site_messages_outbox.json"): {"replies": [...], "read": [num]}: risposte e conferme di lettura non
  inviate per la rete; si inviano al controllo successivo (flush, in un thread).
Le funzioni che usano la rete sono bloccanti: vanno chiamate in un thread.
"""
import json
import os
import threading
import time

from . import site_api

_lock = threading.RLock()


def _path(name):
    from .system import data_dir
    return data_dir(name)


def store_path():
    return _path("site_messages.json")


def outbox_path():
    return _path("site_messages_outbox.json")


def _load(path, empty):
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        if isinstance(d, dict):
            for k, v in empty.items():
                if not isinstance(d.get(k), type(v)):
                    d[k] = type(v)()
            return d
    except (OSError, ValueError):
        pass
    return {k: type(v)() for k, v in empty.items()}


def _save(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def load_store():
    with _lock:
        return _load(store_path(), {"messages": {}, "replies": []})


def load_outbox():
    with _lock:
        return _load(outbox_path(), {"replies": [], "read": []})


def add_messages(msgs):
    """Archivia i messaggi ricevuti. Restituisce quelli nuovi o non ancora letti qui (da mostrare)."""
    with _lock:
        st = load_store()
        fresh = []
        for m in msgs or []:
            key = str(m["num"])
            old = st["messages"].get(key)
            if old is None:
                st["messages"][key] = dict(m, received_at=time.strftime("%Y-%m-%dT%H:%M:%S"), read=False)
                fresh.append(st["messages"][key])
            else:
                old.update({k: v for k, v in m.items() if k not in ("read", "received_at")})
                if not old.get("read"):
                    fresh.append(old)
        try:
            _save(store_path(), st)
        except OSError:
            pass
        return fresh


def unread():
    st = load_store()
    return sorted((m for m in st["messages"].values() if not m.get("read")), key=lambda m: m["num"])


def set_read(nums):
    """Segna come letti qui; la conferma al sito va in coda (inviata da flush)."""
    nums = [int(n) for n in nums]
    if not nums:
        return
    with _lock:
        st = load_store()
        for n in nums:
            m = st["messages"].get(str(n))
            if m is not None:
                m["read"] = True
        ob = load_outbox()
        ob["read"] = sorted(set(ob["read"]) | set(nums))
        try:
            _save(store_path(), st)
            _save(outbox_path(), ob)
        except OSError:
            pass


def record_reply(msg, text, name="", email="", num=None, queued=False, error=""):
    """Aggiunge la risposta allo storico (con il numero dato dal sito, oppure «in coda»)."""
    with _lock:
        st = load_store()
        st["replies"].append({"msg": int(msg), "text": text, "name": name, "email": email, "num": num,
                              "queued": bool(queued), "error": error,
                              "sent_at": time.strftime("%Y-%m-%dT%H:%M:%S")})
        try:
            _save(store_path(), st)
        except OSError:
            pass


def _mark_sent(msg, text, num):
    with _lock:
        st = load_store()
        for r in st["replies"]:
            if r.get("queued") and r.get("msg") == int(msg) and r.get("text") == text:
                r.update(queued=False, num=num, sent_at=time.strftime("%Y-%m-%dT%H:%M:%S"))
                break
        try:
            _save(store_path(), st)
        except OSError:
            pass


def queue_reply(msg, text, name="", email=""):
    with _lock:
        ob = load_outbox()
        ob["replies"].append({"msg": int(msg), "text": text, "name": name, "email": email,
                              "queued_at": time.strftime("%Y-%m-%dT%H:%M:%S")})
        _save(outbox_path(), ob)


def reply(msg, text, name="", email="", url=site_api.INBOX_URL, timeout=site_api.TIMEOUT):
    """Invia la risposta (bloccante). Senza rete la mette in coda e restituisce {"queued": True}; un errore del
    sito solleva SiteError (la risposta non si accoda)."""
    try:
        res = site_api.send_reply(msg, text, name, email, url=url, timeout=timeout)
    except site_api.SiteError as e:
        if not e.network:
            raise
        queue_reply(msg, text, name, email)
        record_reply(msg, text, name, email, queued=True)
        return {"ok": False, "queued": True, "error": str(e)}
    record_reply(msg, text, name, email, num=res.get("num"))
    return res


def flush(url=site_api.INBOX_URL, timeout=site_api.TIMEOUT):
    """Invia la coda (risposte e conferme di lettura). Bloccante. Restituisce (inviate, rimaste)."""
    with _lock:
        ob = load_outbox()
    sent, keep = 0, []
    for r in ob["replies"]:
        try:
            res = site_api.send_reply(r["msg"], r["text"], r.get("name", ""), r.get("email", ""), url=url,
                                      timeout=timeout)
        except site_api.SiteError as e:
            if e.network:
                keep.append(r)
            continue                             # rifiutata dal sito: non si riprova
        sent += 1
        _mark_sent(r["msg"], r["text"], res.get("num"))
    read = list(ob["read"])
    if read:
        try:
            site_api.mark_read(read, url=url, timeout=timeout)
            read = []
        except site_api.SiteError as e:
            if not e.network:
                read = []
    with _lock:
        cur = load_outbox()
        done_texts = {(r["msg"], r["text"]) for r in ob["replies"]} - {(r["msg"], r["text"]) for r in keep}
        cur["replies"] = [r for r in cur["replies"] if (r["msg"], r["text"]) not in done_texts]
        cur["read"] = sorted((set(cur["read"]) - set(ob["read"])) | set(read))
        try:
            _save(outbox_path(), cur)
        except OSError:
            pass
    return sent, len(cur["replies"])


def threads():
    """Storico per thread: [(thread, [voci in ordine])], voce = ("msg", messaggio) o ("reply", risposta), dal
    thread più recente."""
    st = load_store()
    by = {}
    owner = {}
    for m in st["messages"].values():
        by.setdefault(m.get("thread") or str(m["num"]), []).append(("msg", m))
        owner[m["num"]] = m.get("thread") or str(m["num"])
    for r in st["replies"]:
        t = owner.get(r.get("msg"))
        if t is not None:
            by[t].append(("reply", r))

    def when(entry):
        kind, x = entry
        return (x.get("created") or x.get("received_at") or "") if kind == "msg" else (x.get("sent_at") or "")
    out = []
    for t, entries in by.items():
        entries.sort(key=lambda e: (when(e), e[1].get("num") or 0))
        out.append((t, entries))
    out.sort(key=lambda te: max(when(e) for e in te[1]), reverse=True)
    return out
