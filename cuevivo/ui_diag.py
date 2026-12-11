"""Aiuto › Diagnostica: carico del processore, tempi del buffer audio per ogni scheda, uscita video e registro
degli errori del motore audio e video (aggiornati due volte al secondo)."""
import os
import sys
import time

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit, QProgressBar, QPushButton,
                               QTabWidget, QVBoxLayout, QWidget)

from .i18n import tr
from .appinfo import APP_NAME, settings as _app_settings


def _proc_stat():
    """(tempo occupato, tempo totale) di tutti i processori, da /proc/stat (solo Linux)."""
    try:
        with open("/proc/stat", encoding="ascii") as f:
            parts = [float(x) for x in f.readline().split()[1:]]
        idle = parts[3] + (parts[4] if len(parts) > 4 else 0.0)
        return sum(parts) - idle, sum(parts)
    except (OSError, ValueError, IndexError):
        return None


def _memory_mb():
    try:
        import resource
        rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return rss / (1024 * 1024) if sys.platform == "darwin" else rss / 1024
    except Exception:
        return None


def _color(frac):
    return "#e05050" if frac >= 0.8 else "#e0b040" if frac >= 0.5 else "#50c070"


class DiagnosticsDialog(QDialog):
    def __init__(self, mw):
        super().__init__(mw)
        self.mw = mw
        self.setWindowTitle(tr("Diagnostica"))
        self.resize(780, 680)
        outer = QVBoxLayout(self)
        self.tabs = QTabWidget()
        outer.addWidget(self.tabs)
        page = QWidget()
        self.tabs.addTab(page, tr("Stato"))
        self.tabs.addTab(self._perf_page(), tr("Prestazioni"))
        v = QVBoxLayout(page)
        self.info = QLabel()
        self.info.setTextFormat(Qt.RichText)
        self.info.setWordWrap(True)
        v.addWidget(self.info)
        v.addWidget(QLabel(tr("Errori e messaggi del motore audio e video (più recenti in basso):")))
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        v.addWidget(self.log, 1)
        h = QHBoxLayout()
        for text, fn in ((tr("Azzera i massimi"), self.reset), (tr("Azzera XRUN"), self.reset_xrun),
                         (tr("Copia negli appunti"), self.copy), (tr("Invia all'autore…"), self.send_to_site),
                         (tr("Chiudi"), self.close)):
            b = QPushButton(text)
            b.clicked.connect(fn)
            h.addWidget(b)
            if fn == self.reset_xrun:
                b.setToolTip(tr("Riporta a zero i buchi audio (underrun) di tutte le schede e toglie l'avviso dalla "
                                "barra di stato: utile dopo aver cambiato buffer o scheda"))
                self.xrun_btn = b
            if fn == self.send_to_site:
                b.setToolTip(tr("Invia questo riepilogo all'autore di Cuevivo sul sito, con una tua descrizione "
                                "del problema"))
                self.send_btn = b
        h.insertStretch(3, 1)
        outer.addLayout(h)
        self._cpu0 = (time.process_time(), time.monotonic())
        self._sys0 = _proc_stat()
        self._cpu = 0.0
        self._sys = None
        self._log_sig = None
        self.timer = QTimer(self)
        self.timer.setInterval(500)
        self.timer.timeout.connect(self.refresh)
        self.timer.start()
        self.refresh()

    # ---------------------------------------------------------------- valutazione delle prestazioni
    def _perf_page(self):
        w = QWidget()
        v = QVBoxLayout(w)
        lab = QLabel(tr("Prove brevi su questo computer: puntualità del sistema, costo del mixer audio e degli "
                        "effetti, video con il motore classico, lettura dal disco. Alla fine c'è il buffer audio "
                        "consigliato. Meglio farla con lo show aperto e senza cue in riproduzione."))
        lab.setWordWrap(True)
        v.addWidget(lab)
        h = QHBoxLayout()
        self.perf_btn = QPushButton(tr("Esegui la valutazione"))
        self.perf_btn.clicked.connect(self.run_perf)
        h.addWidget(self.perf_btn)
        self.perf_bar = QProgressBar()
        self.perf_bar.setVisible(False)
        h.addWidget(self.perf_bar, 1)
        v.addLayout(h)
        self.perf_out = QPlainTextEdit()
        self.perf_out.setReadOnly(True)
        v.addWidget(self.perf_out, 1)
        last = _app_settings().value("perf/last", "")
        if last:
            self.perf_out.setPlainText(tr("Ultima valutazione:") + "\n" + str(last))
        return w

    def run_perf(self):
        from .perf import steps
        self._perf_steps = steps()
        self._perf_res = {}
        self._perf_i = 0
        self.perf_btn.setEnabled(False)
        self.perf_bar.setVisible(True)
        self.perf_bar.setRange(0, len(self._perf_steps))
        self.perf_bar.setValue(0)
        self.perf_out.setPlainText("")
        QTimer.singleShot(50, self._perf_next)

    def _perf_next(self):
        r = self._perf_res
        wait = r.get("_wait")
        if wait is not None:                      # passo in corso in un thread: si aspetta senza bloccare
            if not wait.done():
                QTimer.singleShot(100, self._perf_next)
                return
            r.pop("_wait")
            after = r.pop("_after", None)
            if after:
                after()
        if self._perf_i >= len(self._perf_steps):
            self._perf_done()
            return
        desc, fn = self._perf_steps[self._perf_i]
        self.perf_out.appendPlainText(desc)
        self._perf_i += 1
        self.perf_bar.setValue(self._perf_i)
        try:
            fn(r)
        except Exception as e:
            self.perf_out.appendPlainText(tr("  errore: {0}", e))
        QTimer.singleShot(30, self._perf_next)

    def _perf_done(self):
        from .perf import summary
        self.perf_btn.setEnabled(True)
        self.perf_bar.setVisible(False)
        try:                               # picco reale del mixer (schede vere, dopo qualche blocco)
            peaks = [d["max_ms"] for d in self.mw.ctrl.audio.diagnostics() if not d["null"] and d["blocks"] > 50]
            if peaks:
                self._perf_res["live_peak_ms"] = max(peaks)
        except Exception:
            pass
        lines = summary(self._perf_res)
        text = time.strftime("%Y-%m-%d %H:%M") + "\n" + "\n".join(lines)
        self.perf_out.setPlainText(text)
        _app_settings().setValue("perf/last", text)
        self.perf_result = self._perf_res

    def reset(self):
        self.mw.ctrl.audio.reset_diagnostics()
        from .rt import reset_gc_stats
        reset_gc_stats()
        out = getattr(self.mw, "output", None)
        st = getattr(out, "_diag", None) if out is not None else None
        if st:
            st["max"] = 0.0
        self.refresh()

    def reset_xrun(self):
        if hasattr(self.mw, "reset_underruns"):
            self.mw.reset_underruns()
        else:
            self.mw.ctrl.audio.reset_underruns()
        self.refresh()

    def _sample_cpu(self):
        p, t = time.process_time(), time.monotonic()
        p0, t0 = self._cpu0
        if t - t0 > 0.2:
            self._cpu = (p - p0) / (t - t0)
            self._cpu0 = (p, t)
            s = _proc_stat()
            if s is not None and self._sys0 is not None and s[1] > self._sys0[1]:
                self._sys = (s[0] - self._sys0[0]) / (s[1] - self._sys0[1])
            self._sys0 = s

    def send_to_site(self):
        """«Invia all'autore…»: finestra con il testo (modificabile) e la descrizione del problema."""
        d = getattr(self, "_send_dlg", None)
        if d is None:
            d = self._send_dlg = SendDiagnosticsDialog(self, self.text())
        d.show()
        d.raise_()
        d.activateWindow()
        return d

    def text(self):
        """Riepilogo in testo semplice (per «Copia negli appunti»)."""
        perf = self.perf_out.toPlainText().strip()
        return self._summary(html=False) + "\n\n" + (("== " + tr("Prestazioni") + "\n" + perf + "\n\n")
                                                     if perf else "") + self.log.toPlainText()

    def _about(self):
        """Versione di Cuevivo, sistema operativo (nome e versione), Python e Qt: calcolati una volta."""
        if getattr(self, "_about_rows", None) is None:
            import platform
            from . import __version__
            from .system import IS_LINUX
            from .update_check import arch, install_id, os_version
            import PySide6
            from PySide6.QtCore import qVersion
            osv = os_version() + (f" ({arch()})" if arch() else "")
            if IS_LINUX and platform.release():
                osv += " · " + tr("kernel {0}", platform.release())
            self._about_rows = [(APP_NAME, __version__), (tr("Sistema operativo"), osv),
                                ("Python", platform.python_version()),
                                ("Qt", f"{qVersion()} (PySide6 {PySide6.__version__})"),
                                (tr("Codice dell'installazione"), install_id())]
        return self._about_rows

    def _summary(self, html=True):
        from .audio_engine import BUFFER_LABELS
        mw = self.mw
        eng = mw.ctrl.audio
        ncpu = os.cpu_count() or 1
        lines = []

        def head(t):
            lines.append(f"<b>{t}</b>" if html else f"== {t}")

        def row(label, val, color=None):
            if html and color:
                val = f"<span style='color:{color};font-weight:bold'>{val}</span>"
            lines.append(f"{label}: {val}")
        head(tr("Programma e sistema"))
        for label, val in self._about():
            row(label, val)
        from .diag_media import cpu_name, power_status
        pw = power_status()
        if pw:
            row(tr("Alimentazione"), pw)
        head(tr("Processore"))
        cn = cpu_name()
        if cn:
            row(tr("Modello"), cn)
        row(APP_NAME, tr("{0:.0f} % di un core ({1:.0f} % del totale, {2} core)",
                               self._cpu * 100, self._cpu * 100 / ncpu, ncpu), _color(self._cpu / ncpu))
        if self._sys is not None:
            row(tr("Sistema"), f"{self._sys * 100:.0f} %", _color(self._sys))
        if hasattr(os, "getloadavg"):
            try:
                la = os.getloadavg()
                row(tr("Carico medio (1/5/15 min)"), f"{la[0]:.2f} / {la[1]:.2f} / {la[2]:.2f}")
            except OSError:
                pass
        mem = _memory_mb()
        if mem:
            row(tr("Memoria (picco)"), f"{mem:.0f} MB")
        head(tr("Audio"))
        row(tr("Buffer"), BUFFER_LABELS.get(eng.buffer, eng.buffer))
        row(tr("Voci attive"), str(len(eng.voices)))
        if eng.buses:
            busy = sum(1 for b in eng.buses.values() if b.silent <= b.IDLE)
            row(tr("Bus effetti"), tr("{0} ({1} in elaborazione)", len(eng.buses), busy))
        for d in eng.diagnostics():
            kind = tr(" (senza scheda: simulata)") if d["null"] else ""
            lines.append(("&nbsp;&nbsp;• " if html else "  - ") + f"{d['name']}{kind} — {d['channels']} " + tr("canali"))
            row("&nbsp;&nbsp;&nbsp;&nbsp;" + tr("Blocco") if html else "    " + tr("Blocco"),
                tr("{0} campioni = {1:.1f} ms · latenza della scheda {2:.0f} ms", d["frames"], d["block_ms"],
                   d["latency_ms"]))
            row("&nbsp;&nbsp;&nbsp;&nbsp;" + tr("Calcolo del blocco") if html else "    " + tr("Calcolo del blocco"),
                tr("medio {0:.2f} ms ({1:.0f} %) · massimo {2:.2f} ms ({3:.0f} %)", d["avg_ms"], d["load"] * 100,
                   d["max_ms"], d["peak_load"] * 100), _color(d["peak_load"]))
            row("&nbsp;&nbsp;&nbsp;&nbsp;" + tr("Buchi audio (underrun)") if html else "    " + tr("Buchi audio (underrun)"),
                str(d["underruns"]), "#e05050" if d["underruns"] else None)
            if not d["null"]:
                pr = d.get("prio")
                row("&nbsp;&nbsp;&nbsp;&nbsp;" + tr("Thread audio") if html else "    " + tr("Thread audio"),
                    tr("in attesa del primo blocco") if pr is None else pr[1],
                    None if pr is None else ("#50c070" if pr[0] else "#e0b040"))
        from .rt import gc_stats
        g = gc_stats()
        # una pausa più lunga della latenza della scheda (l'audio già pronto) può causare un buco
        blk = min([d["latency_ms"] or d["block_ms"] for d in eng.diagnostics() if not d["null"]] or [0.0])
        gmax = g["max"] * 1000
        row(tr("Garbage collector"),
            tr("{0} oggetti congelati · {1} raccolte, pausa massima {2:.1f} ms (gen. {3}), ultima "
               "{4:.2f} ms", g["frozen"], g["count"], gmax, g["max_gen"], g["last"] * 1000),
            _color(gmax / blk) if blk else None)
        try:
            from .media import audio_memory
            with mw.loader.lock:
                arrays = list(mw.loader.audio.values())
            ram, disk = audio_memory(arrays)
            row(tr("File audio caricati"), tr("{0} · in memoria {1:.0f} MB · letti dal disco (cache) {2:.0f} MB",
                                               len(arrays), ram, disk))
        except Exception:
            pass
        head(tr("Video"))
        out = getattr(mw, "output", None)
        if out is not None:
            from .video_output import engine_labels
            eng_name = getattr(out, "engine_name", "")
            label = {"quick": tr("GPU (Qt Quick)"), "gl": tr("classico con OpenGL"),
                     "raster": tr("raster (solo processore)")}.get(eng_name, eng_name)
            api = out.api_name() if hasattr(out, "api_name") else ""
            row(tr("Motore video"), label + (f" · {api}" if api else "") + " · " + tr("scelto: {0}",
                engine_labels().get(mw.video_engine_setting(), "")))
        try:
            from .video_output import gpu_status
            import html as _html
            gtxt, glev = gpu_status(out)
            row(tr("GPU"), _html.escape(gtxt) if html else gtxt, _color((0.3, 0.75, 1.0)[glev]))
        except Exception:
            pass
        if out is None or not out.isVisible():
            row(tr("Finestra di uscita"), tr("chiusa"))
        else:
            st = getattr(out, "_diag", None) or {}
            mode = tr("schermo intero") if out.isFullScreen() else tr("ridotta a icona") if out.isMinimized() \
                else tr("in finestra")
            small = out.width() < 320 or out.height() < 180 or out.isMinimized()
            try:
                scr = out.screen()
                hz = float(scr.refreshRate()) if scr is not None else 0.0
            except RuntimeError:
                hz = 0.0
            row(tr("Finestra di uscita"), tr("{0}×{1}, {2}", out.width(), out.height(), mode)
                + (" · " + tr("{0:g} fps nominali (frequenza dello schermo)", round(hz, 2)) if hz > 0 else ""),
                _color(0.6) if small else None)
            ms_max = st.get("max", 0.0) * 1000
            row(tr("Disegno"), tr("{0:.0f} fotogrammi/s · medio {1:.1f} ms · massimo {2:.1f} ms", st.get("fps", 0.0),
                                  st.get("avg", 0.0) * 1000, ms_max), _color(ms_max / 40.0))
        row(tr("Livelli visibili"), str(len(mw.comp.layers)))
        mgr = getattr(mw.ctrl, "__dict__", {}).get("_live_inputs")
        if mgr is not None and mgr.specs:
            from .live_video import diagnostics as live_diag
            head(tr("Ingressi video"))
            sp = "&nbsp;&nbsp;&nbsp;&nbsp;" if html else "    "
            for d in live_diag(mgr):
                if d.get("url"):        # flusso di rete: indirizzo (senza password) al posto del formato
                    from html import escape
                    u = escape(d["url"]) if html else d["url"]
                    lines.append(("&nbsp;&nbsp;• " if html else "  - ") + f"{d['name']} — {u}")
                else:
                    lines.append(("&nbsp;&nbsp;• " if html else "  - ") +
                                 f"{d['name']} — {d['device']} · {d['format']}")
                if d.get("state") and not d["error"]:
                    row(sp + tr("Stato"), d["state"])
                if d["error"]:
                    row(sp + tr("Stato"), d["error"], "#e05050")
                if not d["open"]:
                    row(sp + tr("Stato"), tr("chiuso (nessuna cue lo usa)"))
                    continue
                ratio = (d["fps"] / d["nominal"]) if d.get("nominal") else 1.0
                fr = tr("{0:.1f} fps reali su {1:g} · persi {2} · scartati {3}",
                        d["fps"], d["nominal"] or 0, d["lost"], d["dropped"])
                row(sp + tr("Fotogrammi"), fr, _color(max(0.0, 1.0 - ratio) * 4))
                hold = d.get("holders") or {}
                if hold:
                    row(sp + tr("In uso da"), ", ".join(k + (f" ×{v}" if v > 1 else "") for k, v in hold.items()))
                if d.get("gui_thread") is not None:
                    if d["gui_thread"]:
                        txt = tr("nel thread dell'interfaccia: se l'interfaccia è impegnata la scheda perde "
                                 "fotogrammi (chiudi anteprime e pannelli che non servono)")
                        if d.get("fallback"):
                            txt += " · " + tr("il thread proprio della scheda non riceveva nulla: ripiego")
                    elif d.get("decoder") == "ffmpeg":
                        txt = tr("ffmpeg in un processo a parte, letto da un thread proprio")
                    elif d.get("threaded"):
                        txt = tr("nel thread proprio della scheda (l'interfaccia non la rallenta)")
                    else:
                        txt = tr("in un thread di Qt Multimedia")
                    row(sp + tr("Arrivo dei fotogrammi"), txt)
                if d["decode_ms"] > 0:
                    per = 1000.0 / d["nominal"] if d.get("nominal") else 33.3
                    dec = tr("{0:.1f} ms per fotogramma (thread dell'ingresso)", d["decode_ms"])
                    if d.get("decoder") == "ffmpeg":
                        dec = tr("{0:.1f} ms per fotogramma (copia dell'immagine decodificata da ffmpeg)",
                                 d["decode_ms"])
                    elif d.get("decoder") == "Pillow":
                        dec += " · " + tr("MJPEG con Pillow (l'audio non aspetta)")
                    elif d.get("decoder") == "Qt" and "MJPEG" in d["format"]:
                        dec += " · " + tr("MJPEG con Qt: l'audio aspetta la decodifica (installa Pillow)")
                    row(sp + tr("Conversione / decodifica"), dec, _color(d["decode_ms"] / per))
                if d.get("display_ms") is not None:
                    row(sp + tr("Latenza interna (arrivo → a schermo)"), f"{d['display_ms']:.0f} ms",
                        _color(d["display_ms"] / 100.0))
                if d.get("audio_queue_ms") is not None:
                    row(sp + tr("Buffer audio dell'ingresso"),
                        tr("coda {0:.0f} ms · latenza della scheda {1:.0f} ms · ritardo lip sync {2:.0f} ms",
                           d["audio_queue_ms"], d["audio_in_ms"], d["audio_delay_ms"]))
                if d.get("audio_error"):
                    row(sp + tr("Audio"), d["audio_error"], "#e05050")
        dk = getattr(mw.ctrl, "video_decks", None)
        if dk is not None:
            row(tr("Video precaricati"), str(len(getattr(dk, "decks", {}) or {})))
        from .video_output import CONVERSIONS
        cv = CONVERSIONS.snapshot()
        if cv["per_s"] > 0:
            # fotogrammi video convertiti in immagini nella GUI (anteprime, motore classico): ognuno costa
            row(tr("Conversioni di fotogrammi nella GUI"),
                tr("{0:.1f} al secondo · media {1:.1f} ms · massimo {2:.1f} ms", cv["per_s"], cv["avg_ms"],
                   cv["max_ms"]), _color(cv["per_s"] * cv["avg_ms"] / 500.0))
        # file in esecuzione e in memoria: caratteristiche tecniche e disco, mai nomi né percorsi
        import html as _html
        sp = "&nbsp;&nbsp;&nbsp;&nbsp;" if html else "    "

        def esc(t):
            return _html.escape(t) if html else t
        md = getattr(self, "_media", None)
        if md is None:
            from .diag_media import MediaDiag
            md = self._media = MediaDiag()
        try:
            running = md.running(mw)
        except Exception as e:  # noqa: BLE001 - la diagnostica non deve fermarsi
            running = [(tr("errore"), [(tr("Analisi"), str(e), None)])]
        from .diag_media import hw_decoder_lines
        hl = hw_decoder_lines()
        if hl:
            row(tr("Decoder video (messaggi di Qt)"), esc(" · ".join(
                time.strftime("%H:%M:%S", time.localtime(t)) + " " + txt for t, txt in hl[-3:])))
        head(tr("File in esecuzione"))
        if not running:
            lines.append(sp + tr("nessuno"))
        for title, rws in running:
            lines.append(("&nbsp;&nbsp;• " if html else "  - ") + esc(title))
            for label, val, lev in rws:
                row(sp + esc(label.strip()), esc(val), None if lev is None else _color(lev))
        head(tr("File in memoria"))
        try:
            for label, val, lev in md.memory(mw):
                pre = sp if label.startswith("    ") else ""
                row(pre + esc(label.strip()), esc(val), None if lev is None else _color(lev))
        except Exception as e:  # noqa: BLE001
            row(tr("Analisi"), esc(str(e)))
        return "<br>".join(lines) if html else "\n".join(lines)

    def refresh(self):
        self._sample_cpu()
        self.info.setText(self._summary())
        eng = self.mw.ctrl.audio
        items = [(t, tr("[audio] ") + m) for t, m in list(eng.errors)] + list(self.mw.ctrl.log)
        sig = (len(items), items[-1] if items else None)
        if sig != self._log_sig:
            self._log_sig = sig
            items.sort(key=lambda x: x[0])
            self.log.setPlainText("\n".join(time.strftime("%H:%M:%S", time.localtime(t)) + "  " + m
                                            for t, m in items[-300:]))
            self.log.verticalScrollBar().setValue(self.log.verticalScrollBar().maximum())

    def copy(self):
        QGuiApplication.clipboard().setText(self.text())


class _SendRelay(QObject):
    done = Signal(object, str)                   # risposta del sito (dict) o None, errore


class SendDiagnosticsDialog(QDialog):
    """Invio della diagnostica al sito (inbox.php, action=diagnostics) in un thread: il testo mostrato è
    esattamente quello inviato e si può correggere; nome ed email facoltativi (ricordati)."""

    def __init__(self, parent, text, url=None):
        super().__init__(parent)
        from .site_api import INBOX_URL
        self.url = url or INBOX_URL
        self.setWindowTitle(tr("Invia la diagnostica all'autore"))
        self.resize(720, 620)
        self.result = None
        self.relay = _SendRelay(self)
        self.relay.done.connect(self._done)
        v = QVBoxLayout(self)
        lab = QLabel(tr("Il riepilogo va all'autore di Cuevivo (www.fantoma.it) insieme al codice anonimo "
                        "dell'installazione. Il testo qui sotto è esattamente quello che viene inviato: puoi togliere "
                        "ciò che non vuoi condividere (per esempio nomi di file e cartelle). La risposta arriva nei "
                        "messaggi dell'autore (menu Aiuto) o all'email, se la indichi."))
        lab.setWordWrap(True)
        v.addWidget(lab)
        v.addWidget(QLabel(tr("Descrivi il problema:")))
        self.note = QPlainTextEdit()
        self.note.setPlaceholderText(tr("Cosa stavi facendo, cosa è successo, cosa ti aspettavi…"))
        self.note.setMaximumHeight(110)
        v.addWidget(self.note)
        form = QHBoxLayout()
        st = _app_settings()
        self.name = QLineEdit(str(st.value("site/name", "") or ""))
        self.name.setPlaceholderText(tr("Nome (facoltativo)"))
        self.email = QLineEdit(str(st.value("site/email", "") or ""))
        self.email.setPlaceholderText(tr("Email (facoltativa, per la risposta)"))
        form.addWidget(self.name, 1)
        form.addWidget(self.email, 1)
        v.addLayout(form)
        v.addWidget(QLabel(tr("Diagnostica inviata:")))
        self.body = QPlainTextEdit()
        self.body.setPlainText(text)
        self.body.setLineWrapMode(QPlainTextEdit.NoWrap)
        v.addWidget(self.body, 1)
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setTextInteractionFlags(Qt.TextSelectableByMouse)
        v.addWidget(self.status)
        h = QHBoxLayout()
        h.addStretch(1)
        self.send_btn = QPushButton(tr("Invia"))
        self.send_btn.setDefault(True)
        self.send_btn.clicked.connect(self.send)
        h.addWidget(self.send_btn)
        close = QPushButton(tr("Chiudi"))
        close.clicked.connect(self.close)
        h.addWidget(close)
        v.addLayout(h)

    def send(self):
        """Avvia l'invio in un thread (mai nella GUI). False se è già in corso o il testo è vuoto."""
        import threading
        from . import site_api
        text = self.body.toPlainText()
        if not self.send_btn.isEnabled() or not text.strip():
            return False
        st = _app_settings()
        st.setValue("site/name", self.name.text().strip())
        st.setValue("site/email", self.email.text().strip())
        args = (text, self.note.toPlainText(), self.name.text(), self.email.text())
        url = self.url
        self.send_btn.setEnabled(False)
        self.status.setStyleSheet("")
        self.status.setText(tr("Invio in corso…"))

        def run():
            try:
                res, err = site_api.send_diagnostics(*args, url=url), ""
            except site_api.SiteError as e:
                res, err = None, str(e)
            except Exception as e:  # noqa: BLE001
                res, err = None, str(e)
            try:
                self.relay.done.emit(res, err)
            except RuntimeError:
                pass
        threading.Thread(target=run, name="diag-send", daemon=True).start()
        return True

    def _done(self, res, err):
        self.result = (res, err)
        self.send_btn.setEnabled(True)
        if res is None:
            self.status.setStyleSheet("color:#e05050;")
            self.status.setText("✘ " + tr("Diagnostica non inviata: {0}", err))
            return
        num = res.get("num")
        self.status.setStyleSheet("color:#3fae5a;")
        self.status.setText("✔ " + (tr("Diagnostica inviata (n. {0}). Grazie!", num) if num
                                    else tr("Diagnostica inviata. Grazie!")))
        self.note.clear()
