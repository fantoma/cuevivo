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
