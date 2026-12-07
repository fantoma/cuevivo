"""Messaggi dell'autore dal sito: finestra non modale (SiteMessagesWindow) e chi la apre (SiteMessages).

I messaggi arrivano con il controllo della versione (update_check.UpdateChecker, segnale messages_found). Durante
uno spettacolo la finestra non si apre da sola: accanto ad «Aiuto» compare «✉ Messaggio (N)» e la finestra si apre
al clic o quando lo show si ferma. Non ruba mai la tastiera (si mostra senza attivarsi). Invio delle risposte e
conferme di lettura in un thread (site_messages fa il lavoro). Non c'entra con «Istanze e messaggi» (Ctrl+M).
"""
import html
import threading

from PySide6.QtCore import QEvent, QObject, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QDialog, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QPlainTextEdit, QPushButton, QSplitter,
    QTextBrowser, QVBoxLayout, QWidget,
)

from . import site_messages as sm
from .appinfo import settings as _app_settings
from .i18n import tr


def _when(s):
    """«2026-12-07T17:31:00» → «07/12/2026 17:31» (altrimenti com'è)."""
    s = str(s or "")
    try:
        d, t = s.replace(" ", "T").split("T", 1)
        y, mo, da = d.split("-")
        return f"{da}/{mo}/{y} {t[:5]}"
    except ValueError:
        return s


class _Relay(QObject):
    sent = Signal(object, str)                   # risposta del sito (dict) o None, errore


class SiteMessagesWindow(QDialog):
    """Elenco dei thread a sinistra, il thread a destra (messaggi dell'autore e risposte proprie), risposta."""

    def __init__(self, parent=None, url=None):
        super().__init__(parent)
        from .site_api import INBOX_URL
        self.url = url or INBOX_URL
        self.setWindowTitle(tr("Messaggi dall'autore"))
        self.setModal(False)
        self.setAttribute(Qt.WA_DeleteOnClose, False)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setWindowFlag(Qt.WindowStaysOnTopHint, False)
        self.shown = set()                       # numeri dei messaggi mostrati (letti alla chiusura)
        self.last = None
        self.relay = _Relay(self)
        self.relay.sent.connect(self._sent)
        v = QVBoxLayout(self)
        split = QSplitter(Qt.Horizontal)
        self.list = QListWidget()
        self.list.currentRowChanged.connect(lambda _r: self._show_thread())
        split.addWidget(self.list)
        right = QWidget()
        rv = QVBoxLayout(right)
        rv.setContentsMargins(0, 0, 0, 0)
        self.view = QTextBrowser()
        self.view.setOpenExternalLinks(True)
        rv.addWidget(self.view, 1)
        self.reply_box = QWidget()
        bv = QVBoxLayout(self.reply_box)
        bv.setContentsMargins(0, 0, 0, 0)
        bv.addWidget(QLabel(tr("Rispondi:")))
        self.reply = QPlainTextEdit()
        self.reply.setMaximumHeight(120)
        bv.addWidget(self.reply)
        row = QHBoxLayout()
        st = _app_settings()
        self.name = QLineEdit(str(st.value("site/name", "") or ""))
        self.name.setPlaceholderText(tr("Nome (facoltativo)"))
        self.email = QLineEdit(str(st.value("site/email", "") or ""))
        self.email.setPlaceholderText(tr("Email (facoltativa, per la risposta)"))
        row.addWidget(self.name, 1)
        row.addWidget(self.email, 1)
        self.send_btn = QPushButton(tr("Invia risposta"))
        self.send_btn.clicked.connect(self.send)
        row.addWidget(self.send_btn)
        bv.addLayout(row)
        rv.addWidget(self.reply_box)
        split.addWidget(right)
        split.setSizes([230, 560])
        v.addWidget(split, 1)
        self.status = QLabel()
        self.status.setWordWrap(True)
        v.addWidget(self.status)
        h = QHBoxLayout()
        h.addStretch(1)
        self.close_btn = QPushButton(tr("Segna come letto / Chiudi"))
        self.close_btn.clicked.connect(self.close)
        h.addWidget(self.close_btn)
        v.addLayout(h)
        self.resize(820, 560)
        self.reload()

    # ------------------------------------------------ elenco
    def reload(self, select=None):
        """Rilegge lo storico. select: numero di un messaggio da mostrare (il primo non letto, se None)."""
        self.threads = sm.threads()
        if select is None:
            un = sm.unread()
            select = un[0]["num"] if un else None
        self.list.blockSignals(True)
        self.list.clear()
        row = 0
        for i, (_t, entries) in enumerate(self.threads):
            msgs = [x for k, x in entries if k == "msg"]
            first = msgs[0] if msgs else {}
            new = any(not m.get("read") for m in msgs)
            it = QListWidgetItem(("● " if new else "") + (first.get("title") or tr("(senza titolo)")) + "\n   "
                                 + _when(first.get("created") or first.get("received_at")))
            if new:
                f = it.font()
                f.setBold(True)
                it.setFont(f)
            self.list.addItem(it)
            if select is not None and any(m["num"] == select for m in msgs):
                row = i
        self.list.blockSignals(False)
        if self.threads:
            self.list.setCurrentRow(row)
        self._show_thread()

    def current_thread(self):
        r = self.list.currentRow()
        return self.threads[r][1] if 0 <= r < len(self.threads) else []

    def _target(self):
        """Messaggio a cui si risponde: l'ultimo dell'autore nel thread che accetta risposte."""
        for kind, x in reversed(self.current_thread()):
            if kind == "msg" and x.get("allow_reply"):
                return x
        return None

    def _show_thread(self):
        e = html.escape
        parts = []
        for kind, x in self.current_thread():
            if kind == "msg":
                self.shown.add(x["num"])
                who = tr("da {0}", x.get("from")) if x.get("from") else ""
                parts.append(f"<h3 style='margin-bottom:0'>{e(x.get('title') or tr('(senza titolo)'))}</h3>"
                             f"<p style='color:#888;margin-top:2px'>{e(_when(x.get('created')))} {e(who)}</p>"
                             f"<div>{x.get('html') or ''}</div>")
            else:
                state = (tr("in coda: verrà inviata al prossimo controllo") if x.get("queued")
                         else tr("inviata il {0}", _when(x.get("sent_at"))))
                body = e(x.get("text") or "").replace("\n", "<br>")
                parts.append(f"<div style='margin:10px 0 10px 24px;padding:6px 10px;border-left:3px solid #4aa3ff'>"
                             f"<p style='color:#888;margin:0'>{e(tr('La tua risposta'))} · {e(state)}</p>"
                             f"<p style='margin:4px 0 0 0'>{body}</p></div>")
        self.view.setHtml("<hr>".join(parts) if parts else e(tr("Nessun messaggio.")))
        self.reply_box.setVisible(self._target() is not None)

    # ------------------------------------------------ risposta
    def send(self):
        target = self._target()
        text = self.reply.toPlainText().strip()
        if target is None or not text or not self.send_btn.isEnabled():
            return False
        st = _app_settings()
        st.setValue("site/name", self.name.text().strip())
        st.setValue("site/email", self.email.text().strip())
        args = (target["num"], text, self.name.text().strip(), self.email.text().strip())
        url = self.url
        self.send_btn.setEnabled(False)
        self.status.setStyleSheet("")
        self.status.setText(tr("Invio in corso…"))

        def run():
            try:
                res, err = sm.reply(*args, url=url), ""
            except Exception as e:  # noqa: BLE001 - errore del sito: mostrato
                res, err = None, str(e)
            try:
                self.relay.sent.emit(res, err)
            except RuntimeError:
                pass
        threading.Thread(target=run, name="site-reply", daemon=True).start()
        return True

    def _sent(self, res, err):
        self.last = (res, err)
        self.send_btn.setEnabled(True)
        if res is None:
            self.status.setStyleSheet("color:#e05050;")
            self.status.setText("✘ " + tr("Risposta non inviata: {0}", err))
            return
        self.reply.clear()
        if res.get("queued"):
            self.status.setStyleSheet("color:#e0a030;")
            self.status.setText(tr("Sito non raggiungibile: la risposta resta in coda e verrà inviata al prossimo "
                                   "controllo."))
        else:
            self.status.setStyleSheet("color:#3fae5a;")
            self.status.setText("✔ " + tr("Risposta inviata"))
        r = self.list.currentRow()
        self.reload()
        if 0 <= r < self.list.count():
            self.list.setCurrentRow(r)

    # ------------------------------------------------ chiusura: letti
    def closeEvent(self, ev):
        self.mark_shown_read()
        super().closeEvent(ev)

    def mark_shown_read(self):
        """Segna letti i messaggi mostrati e manda la conferma al sito in un thread (in coda senza rete)."""
        nums = [n for n in self.shown if any(m["num"] == n for m in sm.unread())]
        if not nums:
            return []
        sm.set_read(nums)
        url = self.url
        threading.Thread(target=lambda: sm.flush(url=url), name="site-read", daemon=True).start()
        par = self.parent()
        ctl = getattr(par, "site_messages", None) if par is not None else None
        if ctl is not None:
            ctl.refresh_label()
        return nums


class SiteMessages(QObject):
    """Riceve i messaggi dal controllo della versione e decide quando mostrarli."""

    def __init__(self, window, url=None):
        super().__init__(window)
        self.window = window
        self.url = url
        self.win = None
        self.label = None
        self.menu = None
        self.waiting = False                     # messaggi arrivati durante lo show: si apre quando si ferma
        self.timer = QTimer(self)
        self.timer.setInterval(1000)
        self.timer.timeout.connect(self._poll)

    def running(self):
        from .ui_repository import show_running
        return show_running(self.window)

    def received(self, msgs):
        """Messaggi letti dal sito (nel thread di Qt). Archivia; se ce ne sono di nuovi li mostra."""
        fresh = sm.add_messages(msgs)
        if not fresh:
            self.refresh_label()
            return False
        if self.running():
            self.waiting = True
            self.refresh_label()
            self.timer.start()
            return False
        self.open(fresh[0]["num"])
        return True

    def _poll(self):
        if not self.waiting:
            self.timer.stop()
            return
        if not self.running():
            self.waiting = False
            self.timer.stop()
            self.open()

    def open(self, num=None, activate=False):
        if self.win is None:
            self.win = SiteMessagesWindow(self.window, self.url)
        else:
            self.win.reload(num)
        self.waiting = False
        self.timer.stop()
        self.win.show()
        if activate:
            self.win.raise_()
            self.win.activateWindow()
        self.refresh_label()
        return self.win

    # ------------------------------------------------ «✉ Messaggio (N)» accanto ad Aiuto
    def refresh_label(self):
        n = len(sm.unread())
        visible_win = self.win is not None and self.win.isVisible()
        show = bool(n) and not visible_win
        mb = self.window.menuBar()
        text = tr("✉ Messaggio ({0})", n)
        if mb.isNativeMenuBar():
            if show and self.menu is None:
                self.menu = mb.addMenu(text)
                act = self.menu.addAction(tr("Messaggi dall'autore…"))
                act.triggered.connect(lambda: self.open(activate=True))
            elif self.menu is not None:
                self.menu.setTitle(text)
                self.menu.menuAction().setVisible(show)
            return
        if not show:
            if self.label is not None:
                self.label.hide()
            return
        if self.label is None:
            lab = QLabel(mb)
            lab.setTextFormat(Qt.RichText)
            lab.setCursor(Qt.PointingHandCursor)
            lab.linkActivated.connect(lambda _l: self.open(activate=True))
            self.label = lab
            mb.installEventFilter(self)
        self.label.setText(f'<a href="#" style="color:#e0a030; font-weight:bold; text-decoration:none;">{text}</a>')
        self.label.setToolTip(tr("Messaggi dall'autore di Cuevivo: clic per leggerli"))
        self.label.adjustSize()
        self.label.show()
        self._place()
        QTimer.singleShot(0, self._place)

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
        for other in (getattr(getattr(self.window, "update_checker", None), "label", None),
                      getattr(getattr(self.window, "plugin_updates", None), "label", None)):
            if other is not None and isValid(other) and other.isVisible():
                x = max(x, other.geometry().right() + 14)
        lab.move(x, max(0, (mb.height() - lab.height()) // 2))
        lab.raise_()

    def eventFilter(self, obj, ev):
        if ev.type() in (QEvent.Resize, QEvent.LayoutRequest, QEvent.Show, QEvent.FontChange):
            QTimer.singleShot(0, self._place)
        return False
