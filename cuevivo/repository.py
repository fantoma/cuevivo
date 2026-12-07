"""Profili e plugin dal sito: indice pubblicato su www.fantoma.it, stato di ciò che è installato, installazione.

L'indice (https://www.fantoma.it/cuevivo/repo-index.php) è un JSON:
  {"format": 1, "categories": {id: {title, singular, folder, ext}}, "items": [...], "request_url", "submit_url"}
con, per ogni voce: id («categoria/file»), category, folder (osc_profiles | plugins | mixer_plugins), file,
plugin_id, plugin_ids (tutti gli ID dei driver del file: behringer_x32.py → behringer_x32 e midas_m32), name, description, devices, status (complete | partial | unknown), status_note, version,
requires_version, author, builtin, updated, size, sha256, rating {avg, n}, url, page.

- L'ultimo indice letto resta in data_dir("repository_index.json") (con l'ETag: «304 non cambiato»), così la
  finestra si apre anche senza rete («elenco non aggiornato»).
- Ciò che è installato si riconosce dall'ID del plugin (classe) o del profilo, non dal nome del file.
- Le installazioni dal sito sono annotate in data_dir("repository_installed.json"):
  {"cartella:ID": {id, file, folder, plugin_ids, version, sha256, installed_at}}, per riconoscere i file
  modificati a mano.
- Installare: scarica, controlla dimensione e sha256, controlla il contenuto (profilo valido / sorgente Python
  che si compila e dichiara lo stesso ID, senza eseguirlo), copia di sicurezza del file che sostituisce
  (in _backup/, con un nome che non si carica), scrittura atomica, ricarica dei profili e dei plugin.
La rete si usa solo in un thread (mai nella GUI): qui le funzioni sono bloccanti.
"""
import hashlib
import json
import os
import re
import shutil
import time

from .i18n import tr

INDEX_URL = "https://www.fantoma.it/cuevivo/repo-index.php"
SITE_URL = "https://www.fantoma.it/cuevivo/repository.php"
TIMEOUT = 10.0
CHECK_EVERY = 24 * 3600            # controllo automatico all'avvio: al più una volta al giorno
MAX_INDEX = 4 * 1024 * 1024
MAX_FILE = 8 * 1024 * 1024

FOLDERS = ("osc_profiles", "plugins", "mixer_plugins")
CATEGORY_FOLDER = {"osc-profiles": "osc_profiles", "projector-plugins": "plugins", "switcher-plugins": "mixer_plugins",
                   "mixer-plugins": "mixer_plugins"}
DEFAULT_VERSION = "1.0"

# stati locali di una voce
MISSING, INSTALLED, BUILTIN, UPDATE, MODIFIED, REQUIRES, UNAVAILABLE = (
    "missing", "installed", "builtin", "update", "modified", "requires", "unavailable")


# ------------------------------------------------------------------ percorsi (sostituibili nelle prove)
def _data(name):
    from .system import data_dir
    return data_dir(name)


def index_cache_path():
    return _data("repository_index.json")


def manifest_path():
    return _data("repository_installed.json")


def user_dir(folder):
    """Cartella dei file dell'utente per la categoria (quella da cui Cuevivo carica)."""
    if folder == "osc_profiles":
        from . import osc_profiles
        return osc_profiles.USER_DIR
    if folder == "plugins":
        from . import projectors
        return projectors.USER_PLUGIN_DIR
    if folder == "mixer_plugins":
        from . import mixers
        return mixers.USER_MIXER_DIR
    raise ValueError(folder)


def builtin_dir(folder):
    if folder == "osc_profiles":
        from . import osc_profiles
        return osc_profiles.BUILTIN_DIR
    if folder == "plugins":
        from . import projectors
        return projectors.BUILTIN_PLUGIN_DIR
    if folder == "mixer_plugins":
        from . import mixers
        return mixers.BUILTIN_MIXER_DIR
    raise ValueError(folder)


# ------------------------------------------------------------------ indice
class RepoError(Exception):
    pass


def parse_index(data):
    """Indice del sito (dict o testo JSON) → dict normalizzato; RepoError se non è un indice."""
    if isinstance(data, (bytes, str)):
        try:
            data = json.loads(data)
        except ValueError as e:
            raise RepoError(tr("l'indice del sito non è un JSON valido ({0})", e))
    if not isinstance(data, dict) or not isinstance(data.get("items"), list):
        raise RepoError(tr("l'indice del sito non ha l'elenco «items»"))
    try:
        fmt = int(data.get("format") or 1)
    except (TypeError, ValueError):
        fmt = 1
    if fmt > 1:
        raise RepoError(tr("indice del sito in un formato più recente ({0}): aggiorna Cuevivo", fmt))
    cats = data.get("categories") if isinstance(data.get("categories"), dict) else {}
    items = []
    for raw in data["items"]:
        if not isinstance(raw, dict):
            continue
        it = dict(raw)
        cat = str(it.get("category") or "")
        folder = str(it.get("folder") or (cats.get(cat) or {}).get("folder") or CATEGORY_FOLDER.get(cat) or "")
        fname = os.path.basename(str(it.get("file") or ""))
        if folder not in FOLDERS or not fname or fname != str(it.get("file") or "") or fname.startswith((".", "_")):
            continue                              # cartella sconosciuta o nome di file non sicuro: si ignora
        ext = os.path.splitext(fname)[1].lower()
        if (folder == "osc_profiles") != (ext == ".json") or ext not in (".json", ".py"):
            continue
        it["folder"] = folder
        it["file"] = fname
        ids = it.get("plugin_ids") if isinstance(it.get("plugin_ids"), list) else []
        ids = [str(x) for x in ids if x and isinstance(x, (str, int))]
        it["plugin_id"] = str(it.get("plugin_id") or (ids[0] if ids else "") or os.path.splitext(fname)[0])
        it["plugin_ids"] = list(dict.fromkeys(ids or [it["plugin_id"]]))   # tutti i driver del file (X32 e M32)
        pl = it.get("platforms")
        it["platforms"] = [str(x) for x in pl] if isinstance(pl, list) else []
        it["id"] = str(it.get("id") or f"{cat}/{fname}")
        it["version"] = str(it.get("version") or DEFAULT_VERSION)
        it["requires_version"] = str(it.get("requires_version") or "")
        it["sha256"] = str(it.get("sha256") or "").lower()
        try:
            it["size"] = int(it.get("size") or 0)
        except (TypeError, ValueError):
            it["size"] = 0
        r = it.get("rating") if isinstance(it.get("rating"), dict) else {}
        try:
            it["rating"] = {"avg": float(r.get("avg") or 0), "n": int(r.get("n") or 0)}
        except (TypeError, ValueError):
            it["rating"] = {"avg": 0.0, "n": 0}
        for k in ("name", "description", "devices", "status", "status_note", "author", "updated", "url", "page"):
            v = it.get(k)
            if isinstance(v, list):
                v = ", ".join(str(x) for x in v)
            it[k] = str(v or "")
        it["name"] = it["name"] or it["plugin_id"]
        it["status"] = it["status"] if it["status"] in ("complete", "partial") else "unknown"
        it["builtin"] = bool(it.get("builtin"))
        items.append(it)
    return {"format": fmt, "categories": cats, "items": items,
            "request_url": str(data.get("request_url") or SITE_URL),
            "submit_url": str(data.get("submit_url") or SITE_URL)}


def load_cache():
    """{"index", "etag", "fetched_at", "checked_at"} dell'ultimo indice letto (o None)."""
    try:
        with open(index_cache_path(), encoding="utf-8") as f:
            c = json.load(f)
        c["index"] = parse_index(c.get("index") or {})
        return c
    except (OSError, ValueError, RepoError, AttributeError):
        return None


def _save_cache(c):
    try:
        _atomic_write(index_cache_path(), json.dumps(c, ensure_ascii=False).encode("utf-8"))
    except OSError:
        pass


def _ssl_ctx():
    import ssl
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


def _headers():
    from .update_check import user_agent
    return {"User-Agent": user_agent(), "Accept": "application/json"}


def fetch_index(url=INDEX_URL, timeout=TIMEOUT):
    """Scarica l'indice (con If-None-Match). Restituisce (cache, aggiornato): aggiornato è False con «304» o
    senza rete (allora la cache è quella di prima, se c'è). Solleva RepoError solo se non c'è nemmeno quella."""
    import urllib.error
    import urllib.request
    cache = load_cache()
    now = time.time()
    hdr = _headers()
    if cache and cache.get("etag"):
        hdr["If-None-Match"] = cache["etag"]
    try:
        req = urllib.request.Request(url, headers=hdr)
        with urllib.request.urlopen(req, timeout=timeout, context=_ssl_ctx()) as r:
            body = r.read(MAX_INDEX + 1)
            etag = r.headers.get("ETag") or ""
        if len(body) > MAX_INDEX:
            raise RepoError(tr("indice del sito troppo grande"))
        index = parse_index(body)
        cache = {"index": index, "etag": etag, "fetched_at": now, "checked_at": now, "url": url}
        _save_cache(cache)
        return cache, True
    except urllib.error.HTTPError as e:
        if e.code == 304 and cache:
            cache["checked_at"] = cache["fetched_at"] = now
            _save_cache(cache)
            return cache, True
        err = tr("il sito risponde {0}", e.code)
    except RepoError as e:
        err = str(e)
    except Exception as e:  # noqa: BLE001 - rete assente, DNS, certificati…
        err = str(getattr(e, "reason", None) or e)
    if cache:
        cache["error"] = err
        return cache, False
    raise RepoError(tr("Impossibile leggere l'elenco dal sito: {0}", err))


def due_check(now=None):
    """Il controllo automatico all'avvio va fatto (ultimo controllo più vecchio di 24 ore)."""
    c = load_cache()
    last = float((c or {}).get("checked_at") or 0)
    return (now or time.time()) - last >= CHECK_EVERY


def download(item, timeout=TIMEOUT):
    """Contenuto del file della voce, controllato (dimensione e sha256 dell'indice). Bloccante."""
    import urllib.request
    url = item.get("url") or ""
    if not url.lower().startswith(("https://", "http://")):
        raise RepoError(tr("«{0}»: indirizzo di download mancante", item.get("name")))
    try:
        req = urllib.request.Request(url, headers=_headers())
        with urllib.request.urlopen(req, timeout=timeout, context=_ssl_ctx()) as r:
            data = r.read(MAX_FILE + 1)
    except Exception as e:  # noqa: BLE001
        raise RepoError(tr("Download di «{0}» non riuscito: {1}", item.get("name"), getattr(e, "reason", None) or e))
    verify(item, data)
    return data


def verify(item, data):
    """Controlla dimensione e sha256 del file scaricato rispetto all'indice: RepoError se non corrispondono."""
    if len(data) > MAX_FILE:
        raise RepoError(tr("«{0}»: file troppo grande", item.get("name")))
    if item.get("size") and len(data) != int(item["size"]):
        raise RepoError(tr("«{0}»: dimensione diversa da quella dell'elenco ({1} invece di {2} byte): file non "
                           "installato", item.get("name"), len(data), item["size"]))
    want = (item.get("sha256") or "").lower()
    if not want:
        raise RepoError(tr("«{0}»: l'elenco non ha l'impronta sha256 del file: non installato", item.get("name")))
    got = hashlib.sha256(data).hexdigest()
    if got != want:
        raise RepoError(tr("«{0}»: impronta sha256 diversa da quella dell'elenco (file danneggiato o alterato): "
                           "non installato", item.get("name")))


def check_content(item, data):
    """Controllo del contenuto senza eseguirlo: profilo JSON valido con lo stesso id; sorgente Python che si
    compila e dichiara ID uguale all'ID del plugin."""
    pid = item["plugin_id"]
    if item["folder"] == "osc_profiles":
        from . import osc_profiles
        try:
            p = json.loads(data.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as e:
            raise RepoError(tr("«{0}»: il profilo non è un JSON valido ({1})", item["name"], e))
        if not isinstance(p, dict):
            raise RepoError(tr("«{0}»: il file non è un profilo OSC", item["name"]))
        errs = osc_profiles.validate(p)
        if errs:
            raise RepoError(tr("«{0}»: profilo non valido: {1}", item["name"], "; ".join(errs[:5])))
        if p.get("id") != pid:
            raise RepoError(tr("«{0}»: il profilo ha id «{1}» invece di «{2}»", item["name"], p.get("id"), pid))
        return
    try:
        src = data.decode("utf-8")
    except UnicodeDecodeError:
        raise RepoError(tr("«{0}»: il plugin non è testo UTF-8", item["name"]))
    try:
        compile(src, item["file"], "exec")
    except SyntaxError as e:
        raise RepoError(tr("«{0}»: errore di sintassi nel plugin (riga {1}): {2}", item["name"], e.lineno, e.msg))
    for one in item.get("plugin_ids") or [pid]:
        if not re.search(r"^\s+ID\s*=\s*[\"']" + re.escape(one) + r"[\"']", src, re.M):
            raise RepoError(tr("«{0}»: il plugin non dichiara ID = \"{1}\"", item["name"], one))
    if item["folder"] == "mixer_plugins" and not platform_ok(src):
        raise RepoError(tr("«{0}»: non disponibile su questo sistema", item["name"]))


def source_platforms(src):
    """Piattaforme dichiarate nel sorgente (PLATFORMS = ("linux", …)), senza eseguirlo: [] se non ne dichiara
    o se una classe le azzera (PLATFORMS = (): vale ovunque). Le sottoclassi ereditano PLATFORMS, quindi basta
    l'unione di quelle scritte nel file."""
    found = set()
    for m in re.finditer(r"^\s+PLATFORMS\s*=\s*([\(\[][^\)\]]*[\)\]])", src, re.M):
        vals = re.findall(r"[\"']([^\"']+)[\"']", m.group(1))
        if not vals:
            return []
        found.update(vals)
    return sorted(found)


def platform_ok(src=None, platforms=None):
    """Il plugin (sorgente o elenco di piattaforme) si carica su questo sistema."""
    from .mixers import PLATFORM_KEY
    pl = platforms if platforms is not None else source_platforms(src or "")
    return not pl or PLATFORM_KEY in pl


# ------------------------------------------------------------------ registro di ciò che è installato
def load_manifest():
    try:
        with open(manifest_path(), encoding="utf-8") as f:
            m = json.load(f)
        return m if isinstance(m, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_manifest(m):
    _atomic_write(manifest_path(), (json.dumps(m, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))


def _mkey(item):
    """Chiave nel manifest: la categoria e l'ID (un profilo e un plugin possono avere lo stesso ID)."""
    return f"{item['folder']}:{item['plugin_id']}"


def sha256_file(path):
    h = hashlib.sha256()
    try:
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 16), b""):
                h.update(chunk)
    except OSError:
        return ""
    return h.hexdigest()


def _same_path(a, b):
    try:
        return os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))
    except (OSError, TypeError, ValueError):
        return False


def _inside(path, folder):
    try:
        return os.path.commonpath([os.path.realpath(path), os.path.realpath(folder)]) == os.path.realpath(folder)
    except (ValueError, OSError):
        return False


class Local:
    """Dove e come si trova una voce dell'indice su questo computer."""

    def __init__(self, item, registries=None, manifest=None):
        from . import __version__
        self.item = item
        self.path = None              # file locale (None: non c'è, o integrato senza file)
        self.where = None             # "user" | "builtin" | None
        self.version = None
        self.sha = ""
        self.manifest = (manifest if manifest is not None else load_manifest()).get(_mkey(item))
        self._find(registries or {})
        if self.where is not None:
            self.version = self._own_version() or (self.manifest or {}).get("version") or DEFAULT_VERSION
            self.sha = sha256_file(self.path) if self.path else ""
        site = item["version"]
        self.newer = self.where is not None and _newer(site, self.version)
        self.too_old = bool(item.get("requires_version")) and _newer(item["requires_version"], __version__)
        self.state = self._state()

    # -- ricerca per ID (poi per nome del file)
    def _find(self, registries):
        it = self.item
        folder, pid = it["folder"], it["plugin_id"]
        ids = it.get("plugin_ids") or [pid]
        src = None
        self._cls = None
        self._profile = None
        self._versions = []               # versioni dei driver caricati dal file (la più alta è quella del file)
        self.unavailable = False          # driver per un altro sistema (PLATFORMS): non si caricano qui
        if folder == "osc_profiles":
            from . import osc_profiles
            prof = osc_profiles.profiles()
            if pid in prof:
                self._profile = prof[pid]
                src = osc_profiles.sources().get(pid)
        else:
            regs = registries.get(folder)
            regs = [r for r in (regs if isinstance(regs, (list, tuple)) else [regs]) if r is not None]
            skipped = None
            for reg in regs:
                for one in ids:
                    if src is None and one in reg.drivers:
                        self._cls = reg.drivers[one]
                        src = reg.sources.get(one)
                    if skipped is None:
                        skipped = (getattr(reg, "skipped", None) or {}).get(one)
                if src is not None:
                    vers = getattr(reg, "versions", None) or {}
                    self._versions = [vers.get(one) or str(getattr(reg.drivers[one], "VERSION", "") or "")
                                      for one in ids if one in reg.drivers and _same_path(reg.sources.get(one), src)]
                    break
            if src is None and skipped is not None:
                src = skipped
                self.unavailable = True
            elif src is None and it.get("platforms") and folder == "mixer_plugins" \
                    and not platform_ok(platforms=it["platforms"]):
                self.unavailable = True
        if src is not None and not os.path.isfile(str(src)):
            self.where, self.path = "builtin", None          # integrato nel programma (es. PJLink)
            return
        if src is None:                                      # non caricato: lo stesso nome di file
            for where, d in (("user", user_dir(folder)), ("builtin", builtin_dir(folder))):
                p = os.path.join(d, it["file"])
                if os.path.isfile(p):
                    src = p
                    break
        if src is None:
            return
        self.path = src
        self.where = "user" if _inside(src, user_dir(folder)) else "builtin"
        if not self.unavailable and folder == "mixer_plugins" and self._cls is None:
            try:
                with open(src, encoding="utf-8", errors="replace") as f:
                    self.unavailable = not platform_ok(f.read())
            except OSError:
                pass

    @property
    def builtin_file(self):
        """File incluso in Cuevivo con lo stesso nome (quello che torna togliendo la copia dell'utente)."""
        p = os.path.join(builtin_dir(self.item["folder"]), self.item["file"])
        return p if os.path.isfile(p) else None

    def can_restore_builtin(self):
        return self.where == "user" and self.builtin_file is not None

    def _own_version(self):
        if self._profile is not None:
            return str(self._profile.get("version") or "")
        if self._versions:
            from .update_check import vtuple
            return max((v for v in self._versions if v), key=vtuple, default="")
        if self._cls is not None:
            return str(getattr(self._cls, "VERSION", "") or "")
        if self.path and self.path.endswith(".json"):
            try:
                with open(self.path, encoding="utf-8") as f:
                    return str(json.load(f).get("version") or "")
            except (OSError, ValueError, AttributeError):
                return ""
        if self.path and self.path.endswith(".py"):
            try:
                with open(self.path, encoding="utf-8", errors="replace") as f:
                    m = re.search(r"^\s+VERSION\s*=\s*[\"']([^\"']+)[\"']", f.read(), re.M)
                return m.group(1) if m else ""
            except OSError:
                return ""
        return ""

    def _state(self):
        it = self.item
        if self.unavailable:
            return UNAVAILABLE
        if self.where is None:
            return REQUIRES if self.too_old else MISSING
        if self.where == "builtin":
            if self.newer:
                return REQUIRES if self.too_old else UPDATE
            return BUILTIN
        # file dell'utente
        if self.manifest and self.manifest.get("sha256") and self.sha and self.sha != self.manifest["sha256"]:
            return MODIFIED                                   # cambiato a mano dopo l'installazione dal sito
        if self.sha and self.sha == it.get("sha256"):
            return INSTALLED
        if self.newer:
            return REQUIRES if self.too_old else UPDATE
        return INSTALLED

    # -- per la finestra
    @property
    def from_site(self):
        return self.manifest is not None

    def can_install(self):
        return not self.too_old and not self.unavailable

    def label(self):
        it = self.item
        if self.state == UNAVAILABLE:
            return tr("Non disponibile su questo sistema")
        if self.state == MISSING:
            return tr("Non installato")
        if self.state == INSTALLED:
            return tr("Installato")
        if self.state == BUILTIN:
            return tr("Incluso in Cuevivo")
        if self.state == UPDATE:
            return tr("Aggiornamento disponibile {0} → {1}", self.version, it["version"])
        if self.state == MODIFIED:
            return tr("Modificato localmente") + (f" ({tr('sul sito {0}', it['version'])})" if self.newer else "")
        return tr("Richiede Cuevivo ≥ {0}", it["requires_version"])

    def action(self):
        """Testo del pulsante: Installa / Aggiorna / Reinstalla (None: non installabile)."""
        if self.too_old or self.unavailable:
            return None
        if self.where is None:
            return tr("Installa")
        if self.newer:
            return tr("Aggiorna")
        return tr("Reinstalla")

    def counts_as_update(self):
        """Per «Aggiornamenti plugin (N)»: installato dal sito o integrato, con una versione più recente."""
        return self.newer and not self.too_old and not self.unavailable and (self.from_site or self.where == "builtin")


def _newer(a, b):
    from .update_check import is_newer
    return is_newer(a or "", b or DEFAULT_VERSION)


def states(index, registries=None):
    """[(voce, Local)] per tutte le voci dell'indice."""
    man = load_manifest()
    return [(it, Local(it, registries, man)) for it in index.get("items") or []]


def updates(index, registries=None, used=None):
    """Aggiornamenti da proporre. used: ID dei driver usati dai mixer configurati (show e impostazioni); se dato,
    per i plugin dei mixer conta solo l'aggiornamento di un plugin usato."""
    out = []
    for it, loc in states(index, registries):
        if not loc.counts_as_update():
            continue
        if used is not None and it.get("category") == "mixer-plugins" \
                and not set(it.get("plugin_ids") or [it["plugin_id"]]) & set(used):
            continue
        out.append((it, loc))
    return out


# ------------------------------------------------------------------ installazione
def _atomic_write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "wb") as f:
        f.write(data)
        f.flush()
        try:
            os.fsync(f.fileno())
        except OSError:
            pass
    os.replace(tmp, path)


def _drop_bytecode(path):
    """Toglie il .pyc del plugin: con un file nuovo della stessa dimensione scritto nello stesso secondo Python
    userebbe ancora quello vecchio."""
    if not path.endswith(".py"):
        return
    import importlib
    import importlib.util
    try:
        os.remove(importlib.util.cache_from_source(path))
    except (OSError, NotImplementedError, ValueError):
        pass
    importlib.invalidate_caches()


def backup(path, folder):
    """Copia di sicurezza in <cartella dell'utente>/_backup/<nome>.<AAAAMMGG-HHMMSS>.bak: la cartella che inizia
    con «_» e l'estensione .bak non vengono caricate. Restituisce il percorso della copia."""
    d = os.path.join(user_dir(folder), "_backup")
    os.makedirs(d, exist_ok=True)
    stamp = time.strftime('%Y%m%d-%H%M%S')
    dst = os.path.join(d, f"{os.path.basename(path)}.{stamp}.bak")
    n = 1
    while os.path.exists(dst):
        n += 1
        dst = os.path.join(d, f"{os.path.basename(path)}.{stamp}-{n}.bak")
    shutil.copy2(path, dst)
    return dst


def install(item, data, registries=None, local=None):
    """Installa il file (già scaricato e controllato con verify) nella cartella dell'utente. Restituisce
    {"path", "backups", "errors", "replaces_builtin", "plugin_ids"}. Ricarica profili e plugin (registries:
    {cartella: registro con load(), drivers, sources, errors}). Se il file nuovo non si carica, rimette subito
    quello di prima (o lo toglie), ricarica e solleva RepoError con l'errore."""
    verify(item, data)
    check_content(item, data)
    folder = item["folder"]
    local = local or Local(item, registries)
    dst = os.path.join(user_dir(folder), item["file"])
    backups = {}                                     # file originale -> copia
    old_user = local.path if local.where == "user" and local.path else None
    for p in {x for x in (old_user, dst if os.path.isfile(dst) else None) if x}:
        backups[p] = backup(p, folder)
    if old_user and not _same_path(old_user, dst):
        os.remove(old_user)               # stesso ID in un file con un altro nome: due copie si darebbero noia
    _atomic_write(dst, data)
    _drop_bytecode(dst)
    man = load_manifest()
    before = man.get(_mkey(item))
    man[_mkey(item)] = {"id": item["id"], "item_id": item["id"], "file": item["file"], "folder": folder,
                        "plugin_ids": list(item.get("plugin_ids") or [item["plugin_id"]]),
                        "version": item["version"], "sha256": hashlib.sha256(data).hexdigest(),
                        "installed_at": time.strftime("%Y-%m-%dT%H:%M:%S")}
    _save_manifest(man)
    errors = reload_all(folder, registries, item["file"])
    if folder != "osc_profiles" and not _loaded_from(registries, folder, item, dst):
        # il file nuovo non si carica: si torna subito a prima
        for orig, copy in backups.items():
            shutil.copy2(copy, orig)
            _drop_bytecode(orig)
        if dst not in backups:
            os.remove(dst)
            _drop_bytecode(dst)
        man = load_manifest()
        if before is None:
            man.pop(_mkey(item), None)
        else:
            man[_mkey(item)] = before
        _save_manifest(man)
        reload_all(folder, registries)
        raise RepoError(tr("«{0}» {1} non si carica ({2}): rimesso il file di prima", item["name"],
                           item["version"], "; ".join(errors) or tr("ID dei driver non trovati")))
    return {"path": dst, "backups": list(backups.values()), "errors": errors,
            "replaces_builtin": local.where == "builtin", "plugin_ids": list(item.get("plugin_ids") or [])}


def _loaded_from(registries, folder, item, path):
    """Dopo la ricarica tutti gli ID del file vengono da path (o sono di un altro sistema). Senza registri
    (strumenti, prove) non si può dire: True."""
    regs = (registries or {}).get(folder)
    regs = [r for r in (regs if isinstance(regs, (list, tuple)) else [regs]) if r is not None]
    if not regs:
        return True
    for reg in regs:
        for one in item.get("plugin_ids") or [item["plugin_id"]]:
            if one in (getattr(reg, "skipped", None) or {}):
                continue
            if one not in reg.drivers or not _same_path(reg.sources.get(one), path):
                return False
    return True


def restore_builtin(item, registries=None, local=None):
    """«Ripristina l'integrato»: la copia dell'utente passa nei backup e torna il file incluso in Cuevivo.
    Restituisce {"backup", "errors", "plugin_ids"}."""
    folder = item["folder"]
    local = local or Local(item, registries)
    if not local.can_restore_builtin():
        raise RepoError(tr("«{0}»: non c'è una copia da togliere o non è incluso in Cuevivo", item["name"]))
    copy = backup(local.path, folder)
    os.remove(local.path)
    _drop_bytecode(local.path)
    man = load_manifest()
    if man.pop(_mkey(item), None) is not None:
        _save_manifest(man)
    errors = reload_all(folder, registries, item["file"])
    return {"backup": copy, "errors": errors, "plugin_ids": list(item.get("plugin_ids") or [])}


def reload_all(folder, registries=None, fname=None):
    """Ricarica profili o plugin della categoria; restituisce gli errori di caricamento (del file, se dato)."""
    errors = []
    if folder == "osc_profiles":
        from . import osc_profiles
        osc_profiles.profiles(reload=True)
        return errors
    regs = (registries or {}).get(folder)
    for reg in (regs if isinstance(regs, (list, tuple)) else [regs] if regs is not None else []):
        try:
            reg.load()
        except Exception as e:  # noqa: BLE001
            errors.append(str(e))
            continue
        errors += [e for e in getattr(reg, "errors", []) if fname is None or str(e).startswith(fname)]
    return list(dict.fromkeys(errors))
