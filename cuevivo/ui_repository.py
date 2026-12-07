"""Finestra «Profili e plugin dal sito»: elenco dei profili OSC e dei plugin (proiettori, regie video) pubblicati
sul sito, con lo stato di ciò che è installato, installazione e aggiornamenti; avviso «Aggiornamenti plugin (N)»
accanto ad «Aiuto». Rete solo nei thread (repository.py fa il lavoro)."""
import os
import threading
import time

from PySide6.QtCore import QEvent, QObject, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDialog, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMessageBox,
    QPushButton, QSplitter, QTableWidget, QTableWidgetItem, QTextBrowser, QVBoxLayout,
)

from . import repository as repo
from .i18n import tr

STATUS_LABELS = {"complete": tr("Completo"), "partial": tr("Parziale"), "unknown": tr("Da verificare")}
STATUS_COLORS = {"complete": "#3fae5a", "partial": "#d9a030", "unknown": "#8a8a8a"}
STATE_COLORS = {repo.UPDATE: "#4aa3ff", repo.MODIFIED: "#e08a2c", repo.REQUIRES: "#e05050",
                repo.INSTALLED: "#3fae5a", repo.BUILTIN: "#7fbf8f", repo.UNAVAILABLE: "#8a8a8a"}


def _main_window(w):
    while w is not None:
        if hasattr(w, "projectors") and hasattr(w, "switchers"):
            return w
        w = w.parent()
    return None


def registries(widget=None):
    """Registri dei plugin in uso (quelli della finestra principale, così si ricaricano davvero); senza finestra
    principale (prove, strumenti) registri nuovi."""
    mw = _main_window(widget)
    if mw is not None:
        regs = {"plugins": mw.projectors.registry,
                "mixer_plugins": [mw.switchers.registry] + ([mw.mixers.registry] if hasattr(mw, "mixers") else [])}
        return regs
    from .mixers import MixerRegistry
    from .projectors import PluginRegistry
    return {"plugins": PluginRegistry().load(), "mixer_plugins": MixerRegistry().load()}


def show_running(w):
    """C'è una cue in corso (o in pre-wait) nella finestra principale."""
    mw = _main_window(w)
    ctrl = getattr(mw, "ctrl", None) if mw is not None else None
    return bool(ctrl is not None and (getattr(ctrl, "instances", None) or getattr(ctrl, "pending", None)))


def used_drivers(w):
    """ID dei driver usati dai mixer e dalle regie configurati (show e impostazioni); None senza finestra."""
    mw = _main_window(w)
    if mw is None:
        return None
    ids = set()
    for name in ("mixers", "switchers"):
        for m in getattr(getattr(mw, name, None), "mixers", None) or []:
            if m.get("driver"):
                ids.add(m["driver"])
    return ids


def hot_reload(w, plugin_ids):
    """Dopo l'aggiornamento di un plugin mixer/regia: i mixer che lo usano chiudono la connessione (si riapre
    con la classe nuova), i pannelli si ricostruiscono. Restituisce gli ID dei mixer toccati."""
    mw = _main_window(w)
    if mw is None or not plugin_ids:
        return []
    hit = []
    for mgr, panel in (("mixers", "mix_panel"), ("switchers", "sw_panel")):
        m = getattr(mw, mgr, None)
        if m is None or not hasattr(m, "refresh_drivers"):
            continue
        touched = m.refresh_drivers(plugin_ids)
        hit += touched
        p = getattr(mw, panel, None)
        if p is not None:
            try:
                p.rebuild()
            except Exception:  # noqa: BLE001
                import traceback
                traceback.print_exc()
    return hit


def _open_url(url):
    if url:
        QDesktopServices.openUrl(QUrl(url))


class _Relay(QObject):
    fetched = Signal(object, bool, str)          # cache, aggiornata, errore
    downloaded = Signal(object, object)          # [(voce, dati)], [errori]


class RepositoryDialog(QDialog):
    installed = Signal()                         # qualcosa è stato installato (le finestre aperte si aggiornano)

    def __init__(self, parent=None, category=None, updates_only=False, url=None):
        super().__init__(parent)
        self.setWindowTitle(tr("Profili e plugin dal sito"))
        self.url = url or repo.INDEX_URL
        self.regs = registries(parent)
        self.cache = None
        self.rows = []                           # [(voce, Local)] mostrate
        self.busy = False
        self.relay = _Relay(self)
        self.relay.fetched.connect(self._fetched)
        self.relay.downloaded.connect(self._downloaded)
        v = QVBoxLayout(self)

        top = QHBoxLayout()
        self.cat_cb = QComboBox()
        self.cat_cb.addItem(tr("Tutte le categorie"), "")
        self._want_cat = category or ""             # categoria da scegliere quando arriva l'elenco
        self.cat_cb.currentIndexChanged.connect(lambda _i: self._fill())
        top.addWidget(self.cat_cb)
        self.search = QLineEdit()
        self.search.setPlaceholderText(tr("Cerca per nome, dispositivi, descrizione…"))
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(lambda _t: self._fill())
        top.addWidget(self.search, 1)
        self.only_upd = QCheckBox(tr("Solo aggiornamenti"))
        self.only_upd.setChecked(bool(updates_only))
        self.only_upd.toggled.connect(lambda _on: self._fill())
        top.addWidget(self.only_upd)
        self.refresh_btn = QPushButton(tr("Aggiorna elenco"))
        self.refresh_btn.clicked.connect(lambda: self.refresh())
        top.addWidget(self.refresh_btn)
        v.addLayout(top)
        self.info = QLabel()
        self.info.setWordWrap(True)
        v.addWidget(self.info)

        split = QSplitter(Qt.Vertical)
        self.table = QTableWidget(0, 8)
        self.table.setHorizontalHeaderLabels([tr("Nome"), tr("Dispositivi"), tr("Completezza"), tr("Sul sito"),
                                              tr("Installata"), tr("Stato"), tr("Voto"), tr("Autore")])
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.setSortingEnabled(False)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(QHeaderView.Interactive)
        hh.setStretchLastSection(False)
        hh.setSectionResizeMode(1, QHeaderView.Stretch)
        self.table.itemSelectionChanged.connect(self._selected)
        self.table.itemDoubleClicked.connect(lambda *_: self._install_selected())
        split.addWidget(self.table)
        self.details = QTextBrowser()
        self.details.setOpenExternalLinks(True)
        split.addWidget(self.details)
        split.setSizes([380, 160])
        v.addWidget(split, 1)

        bar = QHBoxLayout()
        self.act_btn = QPushButton(tr("Installa"))
        self.act_btn.clicked.connect(lambda: self._install_selected())
        bar.addWidget(self.act_btn)
        self.all_btn = QPushButton(tr("Aggiorna tutti"))
        self.all_btn.clicked.connect(lambda: self.update_all())
        bar.addWidget(self.all_btn)
        self.restore_btn = QPushButton(tr("Ripristina l'integrato"))
        self.restore_btn.setToolTip(tr("Toglie la tua copia (che passa in _backup) e torna a usare il file "
                                       "incluso in Cuevivo"))
        self.restore_btn.clicked.connect(lambda: self.restore_selected())
        bar.addWidget(self.restore_btn)
        self.dir_btn = QPushButton(tr("Apri cartella"))
        self.dir_btn.clicked.connect(lambda: self._open_dir())
        bar.addWidget(self.dir_btn)
        bar.addStretch(1)
        self.req_btn = QPushButton(tr("Richiedi un plugin…"))
        self.req_btn.clicked.connect(lambda: _open_url(self._index().get("request_url") or repo.SITE_URL))
        bar.addWidget(self.req_btn)
        self.sub_btn = QPushButton(tr("Invia il tuo…"))
        self.sub_btn.clicked.connect(lambda: _open_url(self._index().get("submit_url") or repo.SITE_URL))
        bar.addWidget(self.sub_btn)
        close = QPushButton(tr("Chiudi"))
        close.clicked.connect(self.close)
        bar.addWidget(close)
        v.addLayout(bar)
        self.resize(1060, 640)

        cache = repo.load_cache()
        if cache:
            self._show_cache(cache, False, "", initial=True)
        else:
            self.info.setText(tr("Lettura dell'elenco dal sito…"))
            self._fill()
        QTimer.singleShot(0, self.refresh)

    # ------------------------------------------------ dati
    def _index(self):
        return (self.cache or {}).get("index") or {}

    def refresh(self):
        """Rilegge l'indice dal sito in un thread."""
        if self.busy:
            return
        self.busy = True
        self.refresh_btn.setEnabled(False)
        url = self.url

        def run():
            try:
                c, fresh = repo.fetch_index(url)
                err = "" if fresh else (c.get("error") or "")
            except repo.RepoError as e:
                c, fresh, err = None, False, str(e)
            try:
                self.relay.fetched.emit(c, fresh, err)
            except RuntimeError:
                pass
        threading.Thread(target=run, name="repo-index", daemon=True).start()

    def _fetched(self, cache, fresh, err):
        self.busy = False
        self.refresh_btn.setEnabled(True)
        if cache is None:
            self.info.setText(f'<span style="color:#e05050;">{err}</span>')
            self._fill()
            return
        self._show_cache(cache, fresh, err)

    def _show_cache(self, cache, fresh, err, initial=False):
        self.cache = cache
        when = time.strftime("%d/%m/%Y %H:%M", time.localtime(float(cache.get("fetched_at") or 0)))
        if fresh:
            self.info.setText(tr("Elenco letto dal sito ({0}).", when))
        elif initial:
            self.info.setText(tr("Elenco del {0}: lettura dal sito in corso…", when))
        else:
            msg = tr("Elenco non aggiornato (ultima lettura {0}): {1}", when, err or tr("sito non raggiungibile"))
            self.info.setText(f'<span style="color:#e0a030;">{msg}</span>')
        cats = self._index().get("categories") or {}
        cur = self.cat_cb.currentData() if self._want_cat is None else self._want_cat
        if self._index().get("items"):
            self._want_cat = None                    # categoria chiesta all'apertura: applicata una volta
        self.cat_cb.blockSignals(True)
        self.cat_cb.clear()
        self.cat_cb.addItem(tr("Tutte le categorie"), "")
        present = {it.get("category") for it in self._index().get("items") or []}
        for cid in list(cats) + sorted(present - set(cats)):
            if not cid:
                continue
            title = (cats.get(cid) or {}).get("title") or cid
            self.cat_cb.addItem(str(title), cid)
        i = self.cat_cb.findData(cur)
        self.cat_cb.setCurrentIndex(i if i >= 0 else 0)
        self.cat_cb.blockSignals(False)
        self._fill()

    def _fill(self):
        keep = self._current()
        keep_id = keep[0]["id"] if keep else None
        cat = self.cat_cb.currentData() or ""
        q = self.search.text().strip().lower()
        only = self.only_upd.isChecked()
        rows = []
        for it, loc in repo.states(self._index(), self.regs):
            if cat and it.get("category") != cat:
                continue
            if q and q not in " ".join((it["name"], it["devices"], it["description"], it["plugin_id"])).lower():
                continue
            if only and not (loc.newer or loc.state == repo.UPDATE):
                continue
            rows.append((it, loc))
        rows.sort(key=lambda r: (0 if r[1].newer else 1, r[0]["name"].lower()))
        self.rows = rows
        t = self.table
        t.setRowCount(len(rows))
        sel = -1
        for r, (it, loc) in enumerate(rows):
            rt = it["rating"]
            stars = (f"★ {rt['avg']:.1f} ({rt['n']})" if rt["n"] else "—")
            cells = [it["name"], it["devices"], STATUS_LABELS.get(it["status"], it["status"]), it["version"],
                     loc.version or "—", loc.label(), stars, it["author"]]
            for c, text in enumerate(cells):
                cell = QTableWidgetItem(str(text))
                if c == 2:
                    cell.setForeground(QColor(STATUS_COLORS.get(it["status"], "#888")))
                    if it["status_note"]:
                        cell.setToolTip(it["status_note"])
                if c == 5 and loc.state in STATE_COLORS:
                    cell.setForeground(QColor(STATE_COLORS[loc.state]))
                if c == 0:
                    cell.setToolTip(it["description"])
                t.setItem(r, c, cell)
            if it["id"] == keep_id:
                sel = r
        t.resizeColumnsToContents()
        t.setColumnWidth(1, max(160, t.columnWidth(1)))
        if rows:
            t.selectRow(sel if sel >= 0 else 0)
        self._selected()
        n = sum(1 for _it, loc in repo.states(self._index(), self.regs)
                if loc.newer and not loc.too_old and loc.state != repo.MODIFIED)
        self.all_btn.setText(tr("Aggiorna tutti ({0})", n) if n else tr("Aggiorna tutti"))
        self.all_btn.setEnabled(bool(n) and not self.busy)

    def _current(self):
        r = self.table.currentRow() if hasattr(self, "table") else -1
        return self.rows[r] if 0 <= r < len(self.rows) else None

    def _selected(self):
        cur = self._current()
        if cur is None:
            self.details.setHtml("" if self._index().get("items") else tr("Nessuna voce."))
            self.act_btn.setEnabled(False)
            self.restore_btn.setEnabled(False)
            return
        it, loc = cur
        import html
        e = html.escape
        parts = [f"<h3 style='margin:0'>{e(it['name'])} <span style='color:#888;font-weight:normal'>"
                 f"{e(it['version'])}</span></h3>"]
        if it["devices"]:
            parts.append(f"<p><b>{e(tr('Dispositivi'))}:</b> {e(it['devices'])}</p>")
        if len(it.get("plugin_ids") or []) > 1:
            parts.append(f"<p><b>{e(tr('Driver nel file'))}:</b> {e(', '.join(it['plugin_ids']))}</p>")
        if it["description"]:
            parts.append(f"<p>{e(it['description'])}</p>")
        st = STATUS_LABELS.get(it["status"], it["status"])
        parts.append(f"<p><b>{e(tr('Completezza'))}:</b> <span style='color:{STATUS_COLORS.get(it['status'])}'>"
                     f"{e(st)}</span>" + (f" — {e(it['status_note'])}" if it["status_note"] else "") + "</p>")
        parts.append(f"<p><b>{e(tr('Stato'))}:</b> {e(loc.label())}"
                     + (f" · <code>{e(loc.path)}</code>" if loc.path else "") + "</p>")
        if loc.too_old:
            from .update_check import PAGE_URL
            parts.append(f"<p style='color:#e05050'>{e(tr('Serve una versione più recente di Cuevivo.'))} "
                         f"<a href='{PAGE_URL}'>{e(tr('Aggiorna Cuevivo'))}</a></p>")
        meta = [x for x in (it["author"] and tr("Autore: {0}", it["author"]),
                            it["updated"] and tr("Aggiornato: {0}", it["updated"]),
                            it["file"]) if x]
        parts.append(f"<p style='color:#888'>{e(' · '.join(meta))}</p>")
        if it["page"]:
            parts.append(f"<p><a href='{e(it['page'])}'>{e(tr('Apri sul sito'))}</a></p>")
        self.details.setHtml("".join(parts))
        act = loc.action()
        self.act_btn.setText(act or tr("Installa"))
        self.act_btn.setEnabled(bool(act) and not self.busy)
        self.restore_btn.setEnabled(loc.can_restore_builtin() and not self.busy)

    def _open_dir(self):
        cur = self._current()
        folder = cur[0]["folder"] if cur else "plugins"
        cat = self.cat_cb.currentData()
        if not cur and cat:
            folder = repo.CATEGORY_FOLDER.get(cat, folder)
        d = repo.user_dir(folder)
        os.makedirs(d, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(d))

    # ------------------------------------------------ installazione
    def _install_selected(self):
        cur = self._current()
        if cur is None or not cur[1].action():
            return
        self.install([cur])

    def update_all(self):
        todo = [(it, loc) for it, loc in repo.states(self._index(), self.regs)
                if loc.newer and not loc.too_old and loc.state != repo.MODIFIED]
        if todo:
            self.install(todo)

    def confirm_text(self, todo):
        """Testo della conferma: cosa si installa, cosa sostituisce, avvisi."""
        lines = []
        for it, loc in todo:
            what = loc.action() or tr("Installa")
            line = f"• {what}: {it['name']} {it['version']}"
            if loc.version and loc.where is not None:
                line += f" ({tr('ora {0}', loc.version)})"
            if loc.where == "builtin":
                line += " — " + tr("sostituisce quello incluso in Cuevivo (che torna togliendo il file)")
            if loc.state == repo.MODIFIED:
                line += " — " + tr("il tuo file è stato modificato: prima ne viene fatta una copia in _backup")
            lines.append(line)
        text = "\n".join(lines)
        if show_running(self) and any(it["folder"] == "mixer_plugins" and loc.where is not None for it, loc in todo):
            text += "\n\n⚠ " + tr("Aggiornare durante lo spettacolo chiude e riapre la connessione al mixer per "
                                   "qualche istante.")
        if any(it["file"].endswith(".py") and not loc.from_site for it, loc in todo):
            text += "\n\n" + tr("I plugin sono codice Python eseguito da Cuevivo con i tuoi permessi. "
                                "Installa solo plugin di cui ti fidi.")
        return text

    def install(self, todo, confirm=True):
        """Scarica (thread), controlla e installa le voci [(voce, Local)], dopo la conferma."""
        todo = [(it, loc) for it, loc in todo if loc.action()]
        if not todo or self.busy:
            return False
        modified = [it["name"] for it, loc in todo if loc.state == repo.MODIFIED]
        if confirm:
            title = tr("Installa dal sito")
            text = self.confirm_text(todo)
            if modified:
                text += "\n\n" + tr("Modificati localmente: {0}. Le tue modifiche andranno perse (resta la copia).",
                                    ", ".join(modified))
            if QMessageBox.question(self, title, text) != QMessageBox.Yes:
                return False
        self.busy = True
        self.act_btn.setEnabled(False)
        self.all_btn.setEnabled(False)
        self.info.setText(tr("Download in corso…"))
        self._todo = todo

        def run():
            got, errs = [], []
            for it, _loc in todo:
                try:
                    got.append((it, repo.download(it)))
                except repo.RepoError as e:
                    errs.append(str(e))
            try:
                self.relay.downloaded.emit(got, errs)
            except RuntimeError:
                pass
        threading.Thread(target=run, name="repo-download", daemon=True).start()
        return True

    def _downloaded(self, got, errs):
        msgs = []
        done = 0
        todo = {it["id"]: loc for it, loc in getattr(self, "_todo", [])}
        for it, data in got:
            try:
                res = repo.install(it, data, self.regs, todo.get(it["id"]))
            except (repo.RepoError, OSError) as e:
                errs.append(str(e))
                continue
            done += 1
            m = tr("✔ {0} {1} installato in {2}", it["name"], it["version"], res["path"])
            if res["replaces_builtin"]:
                m += "\n   " + tr("sostituisce quello incluso in Cuevivo")
            if res["backups"]:
                m += "\n   " + tr("copia del file precedente: {0}", ", ".join(res["backups"]))
            for e in res["errors"]:
                m += "\n   ✘ " + tr("errore di caricamento: {0}", e)
            if it["folder"] == "mixer_plugins":
                hit = hot_reload(self.parent(), res.get("plugin_ids") or [it["plugin_id"]])
                if hit:
                    m += "\n   " + tr("riconnessione dei mixer che lo usano ({0})", len(hit))
            msgs.append(m)
        self.busy = False
        self.last_result = (msgs, errs)
        if done:
            self.installed.emit()
            mw = _main_window(self.parent())
            note = getattr(mw, "plugin_updates", None) if mw is not None else None
            if note is not None:
                note.recount()
        self._show_cache(self.cache, True, "") if self.cache else self._fill()
        text = "\n".join(msgs + ["✘ " + e for e in errs])
        if text and not getattr(self, "quiet", False):
            (QMessageBox.warning if errs else QMessageBox.information)(self, tr("Profili e plugin dal sito"), text)

    def restore_selected(self):
        """«Ripristina l'integrato» sulla voce selezionata, dopo la conferma."""
        cur = self._current()
        if cur is None or self.busy:
            return False
        it, loc = cur
        if not loc.can_restore_builtin():
            return False
        if getattr(self, "confirm_restore", True):
            text = tr("Togliere la tua copia di «{0}» e tornare a quella inclusa in Cuevivo?\nLa copia resta in "
                      "_backup.", it["name"])
            if show_running(self) and it["folder"] == "mixer_plugins":
                text += "\n\n⚠ " + tr("Aggiornare durante lo spettacolo chiude e riapre la connessione al mixer per "
                                       "qualche istante.")
            if QMessageBox.question(self, tr("Ripristina l'integrato"), text) != QMessageBox.Yes:
                return False
        try:
            res = repo.restore_builtin(it, self.regs, loc)
        except (repo.RepoError, OSError) as e:
            self.last_result = ([], [str(e)])
            if not getattr(self, "quiet", False):
                QMessageBox.warning(self, tr("Ripristina l'integrato"), str(e))
            return False
        if it["folder"] == "mixer_plugins":
            hot_reload(self.parent(), res.get("plugin_ids") or [it["plugin_id"]])
        self.last_result = ([tr("✔ {0}: torna quello incluso in Cuevivo (copia: {1})", it["name"], res["backup"])], [])
        self.installed.emit()
        mw = _main_window(self.parent())
        note = getattr(mw, "plugin_updates", None) if mw is not None else None
        if note is not None:
            note.recount()
        self._show_cache(self.cache, True, "") if self.cache else self._fill()
        return True


def open_repository(widget, category=None, updates_only=False, modal=None):
    """Apre la finestra. Dal menu: una sola finestra, non modale. Da un dialogo modale (Proiettori…, Regie
    video…, profili OSC): modale sopra quel dialogo, che si aggiorna dopo le installazioni."""
    mw = _main_window(widget)
    if modal is None:
        modal = widget is not None and widget is not mw
    if modal:
        d = RepositoryDialog(widget, category, updates_only)
        refresh = getattr(widget, "_repo_installed", None)
        if refresh is not None:
            d.installed.connect(refresh)
        d.exec()
        return d
    d = getattr(mw, "_repo_dlg", None) if mw is not None else None
    if d is None:
        d = RepositoryDialog(mw, category, updates_only)
        if mw is not None:
            mw._repo_dlg = d
    else:
        if category is not None:
            i = d.cat_cb.findData(category)
            if i >= 0:
                d.cat_cb.setCurrentIndex(i)
            else:
                d._want_cat = category
        d.only_upd.setChecked(bool(updates_only))
        d.refresh()
    d.show()
    d.raise_()
    d.activateWindow()
    return d


class PluginUpdates(QObject):
    """All'avvio (al più una volta al giorno) legge l'indice in un thread; se ci sono aggiornamenti per voci
    installate dal sito o incluse, accanto ad «Aiuto» compare «Aggiornamenti plugin (N)»."""
    fetched = Signal(object)

    def __init__(self, window, url=None):
        super().__init__(window)
        self.window = window
        self.url = url or repo.INDEX_URL
        self.label = None
        self.menu = None
        self.count = 0
        self.mixer_only = False                  # solo plugin dei mixer: «Aggiornamenti plugin mixer (N)»
        self.fetched.connect(self._done)

    def start(self, force=False):
        cache = repo.load_cache()
        if cache:
            self._done(cache)                     # subito quanto già noto (senza rete)
        if not force and not repo.due_check():
            return False

        def run():
            try:
                c, _fresh = repo.fetch_index(self.url)
            except repo.RepoError:
                return
            try:
                self.fetched.emit(c)
            except RuntimeError:
                pass
        threading.Thread(target=run, name="repo-check", daemon=True).start()
        return True

    def recount(self):
        c = repo.load_cache()
        if c:
            self._done(c)

    def _done(self, cache):
        try:
            ups = repo.updates((cache or {}).get("index") or {}, registries(self.window), used_drivers(self.window))
        except Exception:  # noqa: BLE001 - mai un errore all'avvio per questo
            ups = []
        self.count = len(ups)
        self.mixer_only = bool(ups) and all(it.get("category") == "mixer-plugins" for it, _loc in ups)
        self._show()

    def _show(self):
        mb = self.window.menuBar()
        text = (tr("Aggiornamenti plugin mixer ({0})", self.count) if self.mixer_only
                else tr("Aggiornamenti plugin ({0})", self.count))
        if mb.isNativeMenuBar():
            if self.count and self.menu is None:
                self.menu = mb.addMenu(text)
                act = self.menu.addAction(tr("Apri «Profili e plugin dal sito»"))
                act.triggered.connect(self.open)
            elif self.menu is not None:
                self.menu.setTitle(text)
                self.menu.menuAction().setVisible(bool(self.count))
            return
        if not self.count:
            if self.label is not None:
                self.label.hide()
            return
        if self.label is None:
            lab = QLabel(mb)
            lab.setTextFormat(Qt.RichText)
            lab.setCursor(Qt.PointingHandCursor)
            lab.linkActivated.connect(lambda _l: self.open())
            self.label = lab
            mb.installEventFilter(self)
        self.label.setText(f'<a href="#" style="color:#4aa3ff; font-weight:bold; text-decoration:none;">{text}</a>')
        self.label.setToolTip(tr("Ci sono versioni più recenti di profili o plugin installati: apre l'elenco"))
        self.label.adjustSize()
        self.label.show()
        self._place()
        QTimer.singleShot(0, self._place)

    def open(self):
        return open_repository(self.window, "mixer-plugins" if self.mixer_only else None, updates_only=True,
                               modal=False)

    def _place(self):
        lab = self.label
        if lab is None:
            return
        try:
            from shiboken6 import isValid
        except ImportError:  # pragma: no cover
            def isValid(_o):
                return True
        if not (isValid(lab) and isValid(self.window)):
            self.label = None
            return
        mb = self.window.menuBar()
        x = 8
        help_menu = getattr(self.window, "help_menu", None)
        if help_menu is not None:
            g = mb.actionGeometry(help_menu.menuAction())
            if g.width() > 0:
                x = g.right() + 12
        uc = getattr(getattr(self.window, "update_checker", None), "label", None)
        if uc is not None and isValid(uc) and uc.isVisible():          # dopo «Vedi la nuova versione»
            x = max(x, uc.geometry().right() + 14)
        lab.move(x, max(0, (mb.height() - lab.height()) // 2))
        lab.raise_()

    def eventFilter(self, obj, ev):
        if ev.type() in (QEvent.Resize, QEvent.LayoutRequest, QEvent.Show, QEvent.FontChange):
            QTimer.singleShot(0, self._place)
        return False
