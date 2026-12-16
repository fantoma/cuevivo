"""Periferiche › Ingressi video…: ingressi dal vivo dello show (scheda di acquisizione o webcam con il formato,
flusso di rete con indirizzo e trasporto; audio, ritardi per il lip sync), con anteprima, statistiche e misura della
latenza in loop."""
import copy

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout, QGroupBox, QHBoxLayout, QLabel,
    QLineEdit, QListWidget, QMessageBox, QPushButton, QSplitter, QVBoxLayout, QWidget,
)

from . import live_video as lv
from .i18n import tr


class LivePreview(QWidget):
    """Anteprima piccola dell'ingresso scelto (qualche fotogramma al secondo)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.src = None
        self.setMinimumSize(240, 135)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.update)
        self.timer.start(100)

    def paintEvent(self, _e):
        p = QPainter(self)
        p.fillRect(self.rect(), Qt.black)
        ref = getattr(self.src, "latest", None)
        if ref is not None:
            img = getattr(self.src, "thumb", None) or ref.qimage()      # miniatura: il fotogramma intero non serve
            if img is not None and not img.isNull():
                s = img.size().scaled(self.size(), Qt.KeepAspectRatio)
                x, y = (self.width() - s.width()) // 2, (self.height() - s.height()) // 2
                p.drawImage(self.rect().adjusted(x, y, -x, -y), img)
        else:
            p.setPen(Qt.gray)
            p.drawText(self.rect(), Qt.AlignCenter, (getattr(self.src, "error", "") or tr("Nessun segnale")))
        p.end()


class VideoInputsDialog(QDialog):
    def __init__(self, inputs, ctrl, parent=None, select=None):
        super().__init__(parent)
        self.setWindowTitle(tr("Ingressi video"))
        self.ctrl = ctrl
        self.mgr = ctrl.live_inputs
        self.orig = copy.deepcopy(inputs or [])
        self.items = copy.deepcopy(inputs or [])
        self.devices = lv.list_devices()
        self.cur = None
        self.held = None                 # id dell'ingresso aperto per l'anteprima
        self.cal = None
        self._loading = False
        v = QVBoxLayout(self)
        split = QSplitter(Qt.Horizontal)
        v.addWidget(split, 1)

        left = QWidget()
        lv_ = QVBoxLayout(left)
        self.list = QListWidget()
        self.list.currentRowChanged.connect(self._select)
        lv_.addWidget(self.list, 1)
        br = QHBoxLayout()
        for text, fn in ((tr("Aggiungi"), self._add), (tr("Duplica"), self._dup), (tr("Elimina"), self._del)):
            b = QPushButton(text)
            b.clicked.connect(lambda _c=False, fn=fn: fn())
            br.addWidget(b)
        lv_.addLayout(br)
        split.addWidget(left)

        right = QWidget()
        rv = QVBoxLayout(right)
        f = QFormLayout()
        self.name = QLineEdit()
        self.name.textEdited.connect(lambda t: self._set("name", t))
        f.addRow(tr("Nome"), self.name)
        dr = QHBoxLayout()
        self.dev = QComboBox()
        self.dev.currentIndexChanged.connect(self._dev_changed)
        dr.addWidget(self.dev, 1)
        rb = QPushButton("↻")
        rb.setToolTip(tr("Rileggi le schede collegate"))
        rb.clicked.connect(self._rescan)
        dr.addWidget(rb)
        f.addRow(tr("Scheda"), dr)
        self.fmt = QComboBox()
        self.fmt.setToolTip(tr("MJPEG: compresso (USB 2), costa processore e un po' di latenza per la decodifica. "
                               "YUYV / NV12: non compresso (USB 3 per l'alta risoluzione), nessuna decodifica."))
        self.fmt.currentIndexChanged.connect(self._fmt_changed)
        f.addRow(tr("Formato"), self.fmt)
        # flusso di rete: indirizzo e trasporto al posto del formato
        ur = QHBoxLayout()
        self.url = QLineEdit()
        self.url.setPlaceholderText("rtsp://utente:password@192.168.1.64:554/stream1")
        self.url.setToolTip(tr("Indirizzo del flusso: rtsp:// (telecamere IP, encoder, OBS, telefoni), srt://, "
                               "rtmp://, udp://, http(s)://. Un file video sul disco va in loop a velocità reale: "
                               "utile per le prove senza telecamera."))
        self.url.editingFinished.connect(self._url_changed)
        ur.addWidget(self.url, 1)
        ub = QPushButton("…")
        ub.setToolTip(tr("Scegli un file video (prova senza telecamera)"))
        ub.clicked.connect(self._url_file)
        ur.addWidget(ub)
        f.addRow(tr("Indirizzo"), ur)
        self.transport = QComboBox()
        for label, key in ((tr("TCP (consigliato: niente immagini rovinate)"), "tcp"),
                           (tr("UDP (latenza un po' più bassa, se la rete è pulita)"), "udp"),
                           (tr("Automatico (UDP, poi TCP)"), "auto")):
            self.transport.addItem(label, key)
        self.transport.setToolTip(tr("Solo per RTSP: come arrivano i pacchetti del flusso."))
        self.transport.currentIndexChanged.connect(
            lambda _i: self._set("transport", self.transport.currentData() or "tcp"))
        f.addRow(tr("Trasporto"), self.transport)
        self.form = f
        rv.addLayout(f)

        ab = QGroupBox(tr("Audio dell'ingresso"))
        af = QFormLayout(ab)
        self.a_on = QCheckBox(tr("Usa l'audio (scheda audio della scheda di acquisizione o un'altra)"))
        self.a_on.toggled.connect(lambda on: self._set_audio("on", bool(on)))
        af.addRow(self.a_on)
        self.a_dev = QComboBox()
        self.a_dev.currentIndexChanged.connect(self._a_dev_changed)
        af.addRow(tr("Scheda audio"), self.a_dev)
        chs = QHBoxLayout()
        self.a_ch = QDoubleSpinBox()
        self.a_ch2 = QDoubleSpinBox()
        for sp, key, lo in ((self.a_ch, "ch", 1), (self.a_ch2, "ch2", 0)):
            sp.setDecimals(0)
            sp.setRange(lo, 64)
            sp.valueChanged.connect(lambda val, key=key: self._set_audio(key, int(val)))
        chs.addWidget(QLabel(tr("Canale (L)")))
        chs.addWidget(self.a_ch)
        chs.addWidget(QLabel(tr("Canale R (0 = mono)")))
        chs.addWidget(self.a_ch2)
        chs.addStretch(1)
        af.addRow(chs)
        rv.addWidget(ab)

        sb = QGroupBox(tr("Sincronia audio / video (lip sync)"))
        sf = QFormLayout(sb)
        self.delay = QDoubleSpinBox()
        self.delay.setRange(0, 2000)
        self.delay.setDecimals(0)
        self.delay.setSuffix(" ms")
        self.delay.setToolTip(tr("Ritardo dato all'audio dell'ingresso perché arrivi insieme all'immagine (il video "
                                 "arriva quasi sempre dopo). «Misura latenza…» lo imposta in automatico."))
        self.delay.valueChanged.connect(lambda val: self._set("audio_delay_ms", float(val)))
        sf.addRow(tr("Ritardo audio"), self.delay)
        self.disp = QDoubleSpinBox()
        self.disp.setRange(0, 1000)
        self.disp.setDecimals(0)
        self.disp.setSuffix(" ms")
        self.disp.setToolTip(tr("Ritardo del proiettore o del display (elaborazione interna), che la misura in loop "
                                "non vede: si aggiunge al ritardo dell'audio. Dal manuale del proiettore o a "
                                "occhio."))
        self.disp.valueChanged.connect(lambda val: self._set("display_delay_ms", float(val)))
        sf.addRow(tr("Ritardo del display"), self.disp)
        mr = QHBoxLayout()
        self.cal_btn = QPushButton(tr("Misura latenza…"))
        self.cal_btn.clicked.connect(self._calibrate)
        mr.addWidget(self.cal_btn)
        mr.addStretch(1)
        sf.addRow(mr)
        self.cal_lab = QLabel()
        self.cal_lab.setWordWrap(True)
        sf.addRow(self.cal_lab)
        rv.addWidget(sb)

        pv = QHBoxLayout()
        self.preview = LivePreview()
        pv.addWidget(self.preview, 1)
        self.stats = QLabel()
        self.stats.setWordWrap(True)
        self.stats.setStyleSheet("color:#8ab;")
        self.stats.setMinimumWidth(220)
        pv.addWidget(self.stats, 1)
        rv.addLayout(pv, 1)
        split.addWidget(right)
        split.setStretchFactor(1, 1)

        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        v.addWidget(bb)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._stats)
        self.timer.start(500)
        self.resize(980, 640)
        self._fill_audio_devices()
        row = next((k for k, it in enumerate(self.items) if select is not None and it.get("id") == select), 0)
        self._fill_list(row)

    # ------------------------------------------------ elenco
    def _fill_list(self, row=0):
        self.list.blockSignals(True)
        self.list.clear()
        for it in self.items:
            self.list.addItem(self._item_text(it))
        self.list.blockSignals(False)
        if self.items:
            self.list.setCurrentRow(max(0, min(row, len(self.items) - 1)))
        else:
            self._select(-1)

    def _add(self):
        dev = next((d for d in self.devices if d["id"] not in (lv.TEST_ID, lv.NET_ID)), None) or self.devices[0]
        self.items.append(lv.default_input(len(self.items) + 1, dev))
        self._apply()
        self._fill_list(len(self.items) - 1)

    def _dup(self):
        if self.cur is None:
            return
        it = copy.deepcopy(self.cur)
        import uuid
        it["id"] = uuid.uuid4().hex[:10]
        it["name"] = (it.get("name") or "") + tr(" (copia)")
        self.items.append(it)
        self._apply()
        self._fill_list(len(self.items) - 1)

    def _del(self):
        row = self.list.currentRow()
        if 0 <= row < len(self.items):
            del self.items[row]
            self._apply()
            self._fill_list(row - 1)

    def _select(self, row):
        self._hold(None)
        self.cur = self.items[row] if 0 <= row < len(self.items) else None
        self._loading = True
        try:
            on = self.cur is not None
            for wdg in (self.name, self.dev, self.fmt, self.a_on, self.a_dev, self.a_ch, self.a_ch2, self.delay,
                        self.disp, self.cal_btn, self.url, self.transport):
                wdg.setEnabled(on)
            if not on:
                self.preview.src = None
                return
            c = self.cur
            self.name.setText(c.get("name") or "")
            self._fill_devices()
            self.url.setText(c.get("url") or "")
            i = self.transport.findData(c.get("transport") or "tcp")
            self.transport.setCurrentIndex(max(0, i))
            self._net_rows()
            a = c.get("audio") or {}
            self.a_on.setChecked(bool(a.get("on")))
            self._stream_audio_ui()                 # «Audio del flusso» tra le scelte, prima di cercarla
            i = self.a_dev.findData(a.get("device") or "")
            if i < 0:
                gone = (a.get("device") or "").split("|", 1)[-1]
                self.a_dev.addItem(tr("{0} (non collegata)", gone), a.get("device"))
                i = self.a_dev.count() - 1
            self.a_dev.setCurrentIndex(i)
            self._stream_audio_ui()
            self.a_ch.setValue(float(a.get("ch") or 1))
            self.a_ch2.setValue(float(a.get("ch2") if a.get("ch2") is not None else 2))
            self.delay.setValue(float(c.get("audio_delay_ms") or 0))
            self.disp.setValue(float(c.get("display_delay_ms") or 0))
            self.cal_lab.setText(lv.result_text(c.get("measured") or {}))
        finally:
            self._loading = False
        self._hold(self.cur["id"])

    # ------------------------------------------------ schede e formati
    def _fill_devices(self):
        c = self.cur
        self.dev.blockSignals(True)
        self.dev.clear()
        for d in self.devices:
            self.dev.addItem(d["name"], d["id"])
        i = self.dev.findData(c.get("device"))
        if i < 0:
            i = next((k for k, d in enumerate(self.devices) if d["name"] == c.get("device_name")), -1)
        if i < 0:
            self.dev.addItem(tr("{0} (non collegata)", c.get("device_name") or c.get("device")), c.get("device"))
            i = self.dev.count() - 1
        self.dev.setCurrentIndex(i)
        self.dev.blockSignals(False)
        self._fill_formats()

    def _device(self):
        did = self.dev.currentData()
        return next((d for d in self.devices if d["id"] == did), None)

    def _fill_formats(self):
        c = self.cur
        d = self._device()
        fmts = (d or {}).get("formats") or []
        self.fmt.blockSignals(True)
        self.fmt.clear()
        for f in fmts:
            self.fmt.addItem(lv.format_label(f), f)
        want = {"w": c.get("width"), "h": c.get("height"), "fps": c.get("fps"), "pixel": c.get("pixel")}
        i = next((k for k, f in enumerate(fmts) if (f["w"], f["h"], float(f["fps"]), f["pixel"]) ==
                  (want["w"], want["h"], float(want["fps"] or 0), want["pixel"])), -1)
        if i < 0:
            self.fmt.addItem(lv.format_label({"w": want["w"] or 0, "h": want["h"] or 0, "fps": want["fps"] or 0,
                                              "pixel": want["pixel"]}), want)
            i = self.fmt.count() - 1
        self.fmt.setCurrentIndex(i)
        self.fmt.blockSignals(False)

    def _rescan(self):
        self.devices = lv.list_devices()
        if self.cur is not None:
            self._loading = True
            self._fill_devices()
            self._loading = False

    def _dev_changed(self, _i):
        if self._loading or self.cur is None:
            return
        d = self._device()
        if d is None:
            return
        was_net = self.cur.get("device") == lv.NET_ID
        self.cur["device"], self.cur["device_name"] = d["id"], d["name"]
        net = d["id"] == lv.NET_ID
        a = dict(self.cur.get("audio") or {})
        if net and not was_net:
            self.cur.setdefault("transport", "tcp")
            if not self.cur.get("url"):
                self.cur["url"] = "rtsp://"
            self.cur.update(width=0, height=0, fps=0, pixel="")
            a.update(on=True, device=lv.STREAM_AUDIO)            # di solito l'audio arriva con il flusso
        elif was_net and not net and a.get("device") == lv.STREAM_AUDIO:
            a.update(on=False, device="")
        self.cur["audio"] = a
        self._loading = True
        try:
            self.url.setText(self.cur.get("url") or "")
            self._net_rows()
            self._stream_audio_ui()
            self.a_on.setChecked(bool(a.get("on")))
        finally:
            self._loading = False
        if net:
            self._apply()
        else:
            self._fill_formats()
            self._fmt_changed(self.fmt.currentIndex())
        self.list.currentItem().setText(self._item_text(self.cur))

    def _item_text(self, it):
        if it.get("device") == lv.NET_ID:
            return f"{it.get('name') or it.get('id')} — {lv.redact_url(it.get('url')) or tr('flusso di rete')}"
        return f"{it.get('name') or it.get('id')} — {it.get('device_name') or ''}"

    def _net_rows(self):
        """Righe del modulo secondo il tipo d'ingresso: formato per le schede, indirizzo per i flussi."""
        net = self.cur is not None and self.cur.get("device") == lv.NET_ID
        rtsp = net and lv.url_scheme(self.cur.get("url")) in ("rtsp", "rtsps")
        for wdg, show in ((self.fmt, not net), (self.url, net), (self.transport, rtsp)):
            self._row_visible(wdg, show)

    def _row_visible(self, wdg, show):
        f = self.form
        for r in range(f.rowCount()):
            fld = f.itemAt(r, QFormLayout.FieldRole)
            if fld is None:
                continue
            if fld.widget() is wdg or (fld.layout() is not None and fld.layout().indexOf(wdg) >= 0):
                f.setRowVisible(r, show)
                return

    def _stream_audio_ui(self):
        """«Audio del flusso» tra le schede audio solo per i flussi di rete; con quello i canali non servono."""
        net = self.cur is not None and self.cur.get("device") == lv.NET_ID
        i = self.a_dev.findData(lv.STREAM_AUDIO)
        if net and i < 0:
            self.a_dev.insertItem(0, tr("Audio del flusso"), lv.STREAM_AUDIO)
        elif not net and i >= 0:
            self.a_dev.removeItem(i)
        a = (self.cur or {}).get("audio") or {}
        j = self.a_dev.findData(a.get("device") or "")
        if j >= 0:
            self.a_dev.setCurrentIndex(j)
        stream = (a.get("device") or "") == lv.STREAM_AUDIO
        for wdg in (self.a_ch, self.a_ch2):
            wdg.setEnabled(self.cur is not None and not stream)
        self.a_on.setText(tr("Usa l'audio (quello del flusso o di una scheda audio)") if net else
                          tr("Usa l'audio (scheda audio della scheda di acquisizione o un'altra)"))

    def _url_changed(self):
        if self._loading or self.cur is None:
            return
        u = self.url.text().strip()
        if u == (self.cur.get("url") or ""):
            return
        self.cur["url"] = u
        self._net_rows()
        self.list.currentItem().setText(self._item_text(self.cur))
        self._apply()

    def _url_file(self):
        from PySide6.QtWidgets import QFileDialog
        path, _ = QFileDialog.getOpenFileName(self, tr("File video per la prova"), "",
                                              tr("Video") + " (*.mp4 *.mov *.mkv *.avi *.m4v *.webm *.ts)")
        if path:
            self.url.setText(path)
            self._url_changed()

    def _fmt_changed(self, _i):
        if self._loading or self.cur is None:
            return
        f = self.fmt.currentData() or {}
        self.cur.update(width=f.get("w"), height=f.get("h"), fps=f.get("fps"), pixel=f.get("pixel") or "")
        self._apply()

    def _fill_audio_devices(self):
        from .ducking import list_input_devices
        self.a_dev.clear()
        self.a_dev.addItem(tr("Predefinito di sistema"), "")
        from .audio_engine import device_label
        from .ui_devices import add_busy
        for d in list_input_devices():
            self.a_dev.addItem(f"{device_label(d)} — {d['max_ch']} " + tr("canali"), d["id"])
        add_busy(self.a_dev, "input")

    # ------------------------------------------------ valori
    def _set(self, key, val):
        if self._loading or self.cur is None:
            return
        self.cur[key] = val
        if key == "name":
            self.list.currentItem().setText(self._item_text(self.cur))
        self._apply()

    def _a_dev_changed(self, _i):
        self._set_audio("device", self.a_dev.currentData() or "")
        stream = (self.a_dev.currentData() or "") == lv.STREAM_AUDIO
        for wdg in (self.a_ch, self.a_ch2):
            wdg.setEnabled(self.cur is not None and not stream)

    def _set_audio(self, key, val):
        if self._loading or self.cur is None:
            return
        a = dict({"on": False, "device": "", "ch": 1, "ch2": 2}, **(self.cur.get("audio") or {}))
        a[key] = val
        self.cur["audio"] = a
        self._apply()

    def _apply(self):
        """Le modifiche valgono subito (anteprima, cue in corso); Annulla rimette gli ingressi di prima."""
        self.mgr.set_inputs(self.items)

    def _hold(self, iid):
        if self.held is not None:
            self.mgr.release(self.held, linger=2.0, who=tr("finestra Ingressi video"))
            self.held = None
            self.preview.src = None
        if iid is not None:
            try:
                self.preview.src = self.mgr.acquire(iid, who=tr("finestra Ingressi video"))
                self.held = iid
            except lv.LiveError:
                self.preview.src = None

    def _stats(self):
        if self.cur is None:
            self.stats.setText("")
            return
        if self.held is not None:
            self.preview.src = self.mgr.source(self.held)
        self.stats.setText(lv.status_text(self.mgr, self.cur["id"]).replace(" · ", "\n"))

    # ------------------------------------------------ misura della latenza
    def _calibrate(self):
        if self.cur is None or self.cal is not None:
            return
        msg = tr("Misura della latenza in loop:\n\n"
                 "1. Collega l'uscita video di Cuevivo (o del mixer video, come nello spettacolo) all'ingresso "
                 "della scheda di acquisizione.\n"
                 "2. Collega l'uscita audio all'ingresso audio scelto qui (cavo o microfono vicino alla cassa).\n"
                 "3. Apri l'uscita video (anche in finestra) e alza un po' il volume.\n\n"
                 "Cuevivo manda {0} lampi bianchi con un beep e misura quando tornano. Durante la misura l'uscita "
                 "mostra nero e bianco.", 6)
        if QMessageBox.question(self, tr("Misura latenza"), msg) != QMessageBox.Yes:
            return
        self.cal_btn.setEnabled(False)
        self.cal_lab.setText(tr("Misura in corso…"))
        vis = getattr(self.ctrl, "visual_started", None)
        if vis is not None:
            try:
                vis()                       # apre l'uscita video se è chiusa
            except Exception:  # noqa: BLE001
                pass
        self.cal = lv.Calibrator(self.ctrl, self.cur["id"])
        self.cal.progress.connect(self.cal_lab.setText)
        self.cal.finished.connect(self._cal_done)
        self.cal.start()

    def _cal_done(self, r):
        self.cal = None
        self.cal_btn.setEnabled(self.cur is not None)
        if self.cur is None:
            return
        self.cur["measured"] = r
        if r.get("diff_ms") is not None and r["diff_ms"] >= 0:
            self.cur["audio_delay_ms"] = round(float(r["diff_ms"]))
            self._loading = True
            self.delay.setValue(self.cur["audio_delay_ms"])
            self._loading = False
        self._apply()
        self.cal_lab.setText(lv.result_text(r))

    # ------------------------------------------------ chiusura
    def _close(self):
        if self.cal is not None:
            self.cal.stop()
            self.cal = None
        self._hold(None)

    def accept(self):
        self._close()
        super().accept()

    def reject(self):
        self._close()
        self.mgr.set_inputs(self.orig)
        super().reject()

    def result_inputs(self):
        return self.items
