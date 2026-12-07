"""Richieste al sito dell'autore (www.fantoma.it/cuevivo/inbox.php): invio della diagnostica, e in seguito
messaggi e risposte. Funzioni bloccanti: vanno usate in un thread, mai in quello dell'interfaccia.

Ogni richiesta porta lo stesso User-Agent del controllo della versione (update_check.user_agent(), altrimenti il
sito la tratta come un robot) e il codice anonimo dell'installazione (id). Il sito risponde in JSON:
{"ok": true, ...} oppure {"error": "..."} con HTTP 400/403/404/413/429.
"""
import json

from .i18n import tr

INBOX_URL = "https://www.fantoma.it/cuevivo/inbox.php"
TIMEOUT = 10.0
MAX_REPLY = 1024 * 1024
MAX_DIAG = 400 * 1024              # testo della diagnostica (il sito accetta fino a 512 KB)


class SiteError(Exception):
    """Errore del sito (il messaggio è quello del sito) o della rete (network=True: si può riprovare)."""

    def __init__(self, msg, network=False, status=0):
        super().__init__(msg)
        self.network = network
        self.status = status


def _ctx():
    import ssl
    try:
        import certifi                       # i Python di python.org su macOS non hanno i certificati di sistema
        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


def base_fields():
    """Campi comuni: codice dell'installazione, versione, sistema."""
    from . import __version__
    from .update_check import arch, install_id, os_family, os_version
    return {"id": install_id(), "v": __version__, "os": os_version(), "osfam": os_family(), "arch": arch()}


def _parse(body, status=200):
    try:
        data = json.loads(body.decode("utf-8", errors="replace") or "{}")
    except ValueError:
        raise SiteError(tr("risposta del sito non valida (HTTP {0})", status), network=status >= 500,
                        status=status)
    if not isinstance(data, dict):
        raise SiteError(tr("risposta del sito non valida (HTTP {0})", status), status=status)
    if data.get("error"):
        raise SiteError(str(data["error"]), status=status)
    return data


def post(fields, url=INBOX_URL, timeout=TIMEOUT):
    """POST (form) al sito con i campi comuni più fields. Restituisce il JSON della risposta (dict con "ok");
    SiteError con il messaggio del sito o della rete."""
    import urllib.error
    import urllib.parse
    import urllib.request
    from .update_check import user_agent
    data = dict(base_fields())
    data.update({k: v for k, v in fields.items() if v is not None})
    body = urllib.parse.urlencode(data).encode("utf-8")
    req = urllib.request.Request(url, data=body, method="POST", headers={
        "User-Agent": user_agent(), "Accept": "application/json",
        "Content-Type": "application/x-www-form-urlencoded; charset=utf-8"})
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=_ctx()) as r:
            res = _parse(r.read(MAX_REPLY), r.status)
    except urllib.error.HTTPError as e:
        msg = ""
        try:
            data = json.loads(e.read(MAX_REPLY).decode("utf-8", errors="replace"))
            msg = str(data.get("error") or "") if isinstance(data, dict) else ""
        except Exception:  # noqa: BLE001
            pass
        raise SiteError(msg or tr("il sito risponde {0}", e.code), network=e.code >= 500 and not msg, status=e.code)
    except SiteError:
        raise
    except Exception as e:  # noqa: BLE001 - rete assente, DNS, certificati, timeout…
        raise SiteError(tr("sito non raggiungibile: {0}", getattr(e, "reason", None) or e), network=True)
    if not res.get("ok"):
        raise SiteError(tr("risposta del sito non valida (HTTP {0})", 200))
    return res


def trim_diagnostics(text, limit=MAX_DIAG):
    """Testo entro il limite: se è troppo lungo si tagliano le righe più vecchie del registro (in fondo ci sono le
    più recenti), tenendo l'inizio con lo stato."""
    raw = text.encode("utf-8")
    if len(raw) <= limit:
        return text
    head = raw[:limit // 4].decode("utf-8", errors="ignore")
    tail = raw[-(limit - len(head.encode("utf-8")) - 200):].decode("utf-8", errors="ignore")
    tail = tail.split("\n", 1)[-1]
    return head.rstrip() + "\n\n[… " + tr("tagliato: {0} KB in tutto", len(raw) // 1024) + " …]\n\n" + tail


def send_diagnostics(text, note="", name="", email="", url=INBOX_URL, timeout=TIMEOUT):
    """Invia la diagnostica all'autore: {"ok": true, "num": N} (N: numero del messaggio sul sito)."""
    from .i18n import language
    return post({"action": "diagnostics", "text": trim_diagnostics(text), "note": note.strip(),
                 "name": name.strip(), "email": email.strip(), "lang": language()},
                url=url, timeout=timeout)


# ------------------------------------------------------------------ messaggi dell'autore
INBOX_TIMEOUT = 8.0
MIN_CHECK_AGAIN = 3600                  # il sito può chiedere di ricontrollare: non prima di un'ora


def parse_inbox(data):
    """Risposta di inbox.php (dict o testo JSON) → (messaggi normalizzati, check_again in secondi o None).
    I messaggi senza numero si ignorano; "html" arriva già sicuro dal sito (link, grassetto, a capo)."""
    if isinstance(data, (bytes, str)):
        try:
            data = json.loads(data)
        except ValueError:
            raise SiteError(tr("risposta del sito non valida (HTTP {0})", 200))
    if not isinstance(data, dict):
        raise SiteError(tr("risposta del sito non valida (HTTP {0})", 200))
    if data.get("error"):
        raise SiteError(str(data["error"]))
    out = []
    for m in data.get("messages") or []:
        if not isinstance(m, dict):
            continue
        try:
            num = int(m.get("num"))
        except (TypeError, ValueError):
            continue
        msg = {"num": num}
        for k in ("title", "text", "html", "from", "created", "thread"):
            v = m.get(k)
            msg[k] = "" if v is None else str(v)
        try:
            msg["reply_to"] = int(m.get("reply_to")) if m.get("reply_to") not in (None, "", 0, "0") else None
        except (TypeError, ValueError):
            msg["reply_to"] = None
        msg["allow_reply"] = bool(m.get("allow_reply")) and m.get("allow_reply") not in ("0", "false")
        msg["thread"] = msg["thread"] or str(msg["reply_to"] or num)
        if not msg["html"]:
            import html as _html
            msg["html"] = _html.escape(msg["text"]).replace("\n", "<br>")
        out.append(msg)
    again = data.get("check_again")
    try:
        again = max(MIN_CHECK_AGAIN, int(again)) if again not in (None, "") else None
    except (TypeError, ValueError):
        again = None
    return out, again


def inbox_url(url=INBOX_URL):
    import urllib.parse
    from . import __version__
    from .update_check import install_id, os_version
    q = urllib.parse.urlencode({"id": install_id(), "v": __version__, "os": os_version()})
    return url + ("&" if "?" in url else "?") + q


def fetch_inbox(url=INBOX_URL, timeout=INBOX_TIMEOUT):
    """Messaggi non ancora letti da questa installazione: (messaggi, check_again). SiteError se non si riesce."""
    import urllib.error
    import urllib.request
    from .update_check import user_agent
    req = urllib.request.Request(inbox_url(url), headers={"User-Agent": user_agent(), "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=_ctx()) as r:
            body = r.read(MAX_REPLY)
    except urllib.error.HTTPError as e:
        raise SiteError(tr("il sito risponde {0}", e.code), network=e.code >= 500, status=e.code)
    except Exception as e:  # noqa: BLE001
        raise SiteError(tr("sito non raggiungibile: {0}", getattr(e, "reason", None) or e), network=True)
    return parse_inbox(body)


def mark_read(nums, url=INBOX_URL, timeout=TIMEOUT):
    nums = [int(n) for n in nums]
    if not nums:
        return {"ok": True}
    return post({"action": "read", "nums": ",".join(str(n) for n in nums)}, url=url, timeout=timeout)


def send_reply(msg, text, name="", email="", url=INBOX_URL, timeout=TIMEOUT):
    """Risposta a un messaggio dell'autore: {"ok": true, "num": N}."""
    return post({"action": "reply", "msg": str(int(msg)), "text": text, "name": name.strip(),
                 "email": email.strip()}, url=url, timeout=timeout)
