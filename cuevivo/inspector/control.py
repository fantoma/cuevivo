"""Schede dell'ispettore per cue di controllo: comandi, MIDI out, gruppi, OSC, attesa (parte di Inspector)."""

from ..i18n import tr
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout,
    QGroupBox, QSpinBox,
    QWidget,
)

from ..model import (
    CONTROL_ACTIONS, CONTROL_LABELS, )


class ControlTabsMixin:
    def _tab_control(self):
        w = QWidget()
        f = QFormLayout(w)
        from PySide6.QtCore import QTimer
        from ..engine import SCOPE_ACTIONS, scope_applies
        cue = self.cue
        act = self._combo("action", CONTROL_ACTIONS, CONTROL_LABELS)
        f.addRow(tr("Azione"), act)
        scope_lab = QLabel(tr("Vale per"))
        scope = self._combo("target_scope", ["group", "current"],
                            {"group": tr("Tutto il gruppo"), "current": tr("Solo la cue corrente del gruppo")})
        scope.setToolTip(tr("Target gruppo: «Tutto il gruppo» ferma (o mette in pausa, riprende…) il gruppo con "
                            "tutte le sue cue; «Solo la cue corrente» solo la cue del gruppo che sta suonando in quel "
                            "momento (in un Loop o in una Playlist il gruppo passa alla successiva)."))

        # Play: da un marker del target (audio o video) invece che dall'inizio
        mk_lab = QLabel(tr("Dal marker"))
        mk = QComboBox()
        mk.setToolTip(tr("Play del target da questo marker in poi (se suona salta lì, se è in pausa salta e "
                         "riparte, se è fermo parte da lì)"))

        def fill_markers(tg):
            from ..markers import marker_id
            from ..ui_markers import fmt_hms
            mk.blockSignals(True)
            mk.clear()
            mk.addItem(tr("— dall'inizio —"), "")
            ms = sorted((m for m in (getattr(tg, "markers", None) or []) if isinstance(m, dict)),
                        key=lambda m: float(m.get("t", 0) or 0)) if tg is not None else []
            for m in ms:
                mk.addItem(f"{m.get('name') or 'M'} · {fmt_hms(float(m.get('t', 0) or 0))}", marker_id(m))
            j = mk.findData(cue.target_marker or "")
            if j < 0 and cue.target_marker:
                mk.addItem(tr("⚠ marker non trovato"), cue.target_marker)
                j = mk.count() - 1
            mk.setCurrentIndex(max(0, j))
            mk.blockSignals(False)

        def mk_changed(i):
            cue.target_marker = mk.itemData(i) or ""
            self._emit()
        mk.currentIndexChanged.connect(mk_changed)

        def sync():
            try:
                tg = self.show_fn().resolve_target(cue.target) if cue.target else None
                on = cue.action in SCOPE_ACTIONS and scope_applies(tg)
                scope.setVisible(on)
                scope_lab.setVisible(on)
                mon = cue.action == "start" and tg is not None and tg.type in ("audio", "video")
                mk.setVisible(mon)
                mk_lab.setVisible(mon)
                if mon:
                    fill_markers(tg)
            except RuntimeError:
                pass
        f.addRow(tr("Cue target"), self._target_combo(on_change=sync))
        f.addRow(scope_lab, scope)
        f.addRow(mk_lab, mk)
        self.control_marker_combo = mk                       # per le prove
        f.addRow(tr("Fade sullo stop"), self._dspin("stop_fade", 0, 600, 0.1, 2))
        act.currentIndexChanged.connect(lambda _i: QTimer.singleShot(0, sync))
        sync()
        return w

    # ------------------------------------------------------------------ MIDI out
    def _tab_midiout(self):
        from PySide6.QtWidgets import QPlainTextEdit as _PTE
        from ..remote import MIDI_OUT_HELP, midi_out, parse_midi_script
        cue = self.cue
        w = QWidget()
        f = QFormLayout(w)
        pc = QComboBox()
        pc.setEditable(True)
        default = self.show_fn().settings.get("midi_out_port", "")
        pc.addItem(tr("(predefinita: {0})", default or tr('non impostata')), "")
        for n in midi_out.list_ports():
            pc.addItem(n, n)
        j = pc.findData(cue.mo_port)
        if j < 0 and cue.mo_port:
            pc.addItem(cue.mo_port, cue.mo_port)
            j = pc.count() - 1
        pc.setCurrentIndex(max(0, j))
        pc.currentIndexChanged.connect(lambda k: (setattr(cue, "mo_port", pc.itemData(k) or ""), self._emit()))
        f.addRow(tr("Uscita MIDI"), pc)
        ed = _PTE(cue.mo_msgs)
        ed.setPlaceholderText("es.\nnote 1 C4 100\nwait 0.5\noff 1 C4\ncc 1 7 100\nmsc all go 12")
        mono = QFontDatabase.systemFont(QFontDatabase.FixedFont)
        ed.setFont(mono)
        ed.setMinimumHeight(140)
        f.addRow(tr("Messaggi"), ed)
        self._midi_profile_rows(f, ed)
        res = QLabel()
        res.setWordWrap(True)
        f.addRow(res)

        def check():
            cue.mo_msgs = ed.toPlainText()
            self.show_fn().dirty = True
            try:
                items = parse_midi_script(cue.mo_msgs)
                n = sum(1 for _w, m in items if m is not None)
                tot = sum(wt for wt, _m in items)
                res.setText(tr("✔ {0} messaggi", n) + (tr(" in {0:.2f} s", tot) if tot else ""))
                res.setStyleSheet("color:#6c6;")
            except ValueError as err:
                res.setText(f"✘ {err}")
                res.setStyleSheet("color:#e66;")
        ed.textChanged.connect(check)
        check()
        b = QPushButton(tr("Invia ora"))

        def send():
            try:
                n = midi_out.send_script(cue.mo_port or self.show_fn().settings.get("midi_out_port", ""), cue.mo_msgs)
                res.setText(tr("✔ Inviati {0} messaggi", n))
                res.setStyleSheet("color:#6c6;")
            except Exception as err:
                res.setText(f"✘ {err}")
                res.setStyleSheet("color:#e66;")
        b.clicked.connect(send)
        f.addRow(b)
        h = QLabel(MIDI_OUT_HELP)
        h.setStyleSheet("color:#999; font-family:monospace; font-size:11px;")
        h.setTextInteractionFlags(Qt.TextSelectableByMouse)
        f.addRow(h)
        return w

    def _midi_profile_rows(self, f, ed):
        """Comandi pronti dei profili MIDI (es. Akai MPC): scelti e aggiunti come testo in fondo ai messaggi."""
        from ..midi_profiles import profiles, render
        profs = profiles()
        if not profs:
            return
        box = QWidget()
        v = QVBoxLayout(box)
        v.setContentsMargins(0, 0, 0, 0)
        top = QHBoxLayout()
        pc, cc = QComboBox(), QComboBox()
        for pid, p in profs.items():
            pc.addItem(p.get("name", pid), pid)
        top.addWidget(pc, 1)
        top.addWidget(cc, 1)
        v.addLayout(top)
        params = QWidget()
        pf = QFormLayout(params)
        pf.setContentsMargins(0, 0, 0, 0)
        v.addWidget(params)
        info = QLabel()
        info.setWordWrap(True)
        info.setStyleSheet("color:#999;")
        v.addWidget(info)
        add = QPushButton(tr("＋ Aggiungi ai messaggi"))
        v.addWidget(add)
        vals = {}

        def cur_cmd():
            p = profs.get(pc.currentData()) or {}
            return p, next((c for c in p.get("commands") or [] if c["id"] == cc.currentData()), None)

        def fill_cmds():
            cc.blockSignals(True)
            cc.clear()
            for c in (profs.get(pc.currentData()) or {}).get("commands") or []:
                cc.addItem(c.get("label", c["id"]), c["id"])
            cc.blockSignals(False)
            fill_params()

        def fill_params():
            while pf.rowCount():
                pf.removeRow(0)
            vals.clear()
            p, c = cur_cmd()
            info.setText((c or {}).get("help", "") + ("\n" + p["notes"] if p.get("notes") else ""))
            for prm in (c or {}).get("params") or []:
                pid, typ, dflt = prm["id"], prm.get("type"), prm.get("default", "")
                vals[pid] = dflt
                if typ == "int":
                    w = QSpinBox()
                    w.setRange(int(prm.get("min", 0)), int(prm.get("max", 9999)))
                    w.setValue(int(float(dflt or 0)))
                    w.valueChanged.connect(lambda x, pid=pid: vals.__setitem__(pid, x))
                elif typ == "float":
                    w = QDoubleSpinBox()
                    w.setDecimals(int(prm.get("decimals", 2)))
                    w.setRange(float(prm.get("min", 0)), float(prm.get("max", 9999)))
                    w.setValue(float(dflt or 0))
                    w.valueChanged.connect(lambda x, pid=pid: vals.__setitem__(pid, x))
                else:
                    w = QLineEdit(str(dflt))
                    w.textChanged.connect(lambda x, pid=pid: vals.__setitem__(pid, x))
                w.setObjectName("midiprm_" + pid)
                pf.addRow(prm.get("label", pid), w)

        def append():
            text = render(pc.currentData(), cc.currentData(), vals)
            old = ed.toPlainText().rstrip("\n")
            ed.setPlainText((old + "\n" if old else "") + text)
        pc.currentIndexChanged.connect(lambda _i: fill_cmds())
        cc.currentIndexChanged.connect(lambda _i: fill_params())
        add.clicked.connect(append)
        fill_cmds()
        self._midi_prof = (pc, cc, add)
        f.addRow(tr("Comandi pronti"), box)

    def _tab_group(self):
        from ..groups import GROUP_MODES, block_end
        cue = self.cue
        w = QWidget()
        f = QFormLayout(w)
        mc = QComboBox()
        for k, text in GROUP_MODES.items():
            mc.addItem(text, k)
        mc.setCurrentIndex(max(0, mc.findData(cue.group_mode)))

        def mode_changed(j):
            new = mc.itemData(j)
            if new in ("playlist", "rplaylist") and cue.group_mode not in ("playlist", "rplaylist"):
                cue.group_xfade = 0.0          # playlist: di serie una dopo l'altra, senza crossfade
            cue.group_mode = new
            self._emit()
            QTimer.singleShot(0, self.rebuild)
        mc.currentIndexChanged.connect(mode_changed)
        f.addRow(tr("Tipo"), mc)
        m = cue.group_mode
        if m == "stinger":
            self._stinger_rows(f, cue)
        if m in ("sequence", "stinger"):
            gx = self._check("group_go_xfade", tr("GO esegue crossfade"))
            gx.setToolTip(tr("Ogni cue del gruppo che parte col GO ferma quelle del gruppo ancora attive, sfumandole "
                             "con il proprio tempo di ingresso (fade in; per i video il più lungo tra audio e "
                             "immagine). Le cue «con la precedente» partono insieme e non fermano nulla."))
            f.addRow(tr("Crossfade"), gx)
        if m == "rloop":
            ac = QComboBox()
            ac.addItem(tr("A tempo (attesa + crossfade); il GO successivo esce"), "time")
            ac.addItem(tr("Col GO: ogni GO passa a un'altra cue a caso; si esce con ESC o con la cue «Esci»"), "go")
            ac.setCurrentIndex(max(0, ac.findData(cue.group_advance)))

            def adv_changed(j):
                cue.group_advance = ac.itemData(j)
                self._emit()
                QTimer.singleShot(0, self.rebuild)
            ac.currentIndexChanged.connect(adv_changed)
            f.addRow(tr("Avanzamento"), ac)
        from ..engine import tap_active
        if (m == "loop" or (m == "rloop" and cue.group_advance != "go")) and not tap_active(cue):
            hs = self._dspin("group_hold", 0, 36000, 0.5, 1)
            hs.setSpecialValueText(tr("durata di ogni cue"))
            f.addRow(tr("Attesa su ogni cue"), hs)
        if m in ("loop", "rloop", "playlist", "rplaylist"):
            xs = self._dspin("group_xfade", 0, 600, 0.1, 1)
            if m in ("playlist", "rplaylist"):
                xs.setSpecialValueText(tr("nessuno: una dopo l'altra"))
                lp = self._check("group_loop", tr("Ricomincia dopo l'ultima cue (loop della playlist)"))
                lp.setToolTip(tr("Il loop impostato sulle singole cue è ignorato: nella playlist ognuna suona una volta "
                              "per giro.") + (tr(" A ogni giro l'ordine viene rimescolato.") if m == "rplaylist" else ""))
                f.addRow(tr("Loop"), lp)
            f.addRow(tr("Crossfade"), xs)
            ec = QComboBox()
            ec.addItem(tr("Sfuma la cue corrente (con il tempo di crossfade)"), "fade")
            ec.addItem(tr("Lascia finire la cue corrente"), "finish")
            ec.setCurrentIndex(max(0, ec.findData(cue.group_exit)))
            ec.currentIndexChanged.connect(lambda j: (setattr(cue, "group_exit", ec.itemData(j)), self._emit()))
            f.addRow(tr("All'uscita"), ec)
        f.addRow(self._tap_box(cue))
        f.addRow(tr("Ducking"), self._duck_row())
        sh = self.show_fn()
        lst, i = sh.list_of(cue.id)
        n = (block_end(lst.cues, i) - i - 1) if lst is not None else 0
        info = QLabel(tr("Cue nel gruppo: {0}. Per aggiungerne: selezionale e «Raggruppa», trascinale dentro il gruppo, oppure inseriscile con il gruppo (o una sua cue) selezionato.", n))
        info.setWordWrap(True)
        info.setStyleSheet("color:#999;")
        f.addRow(info)
        help_ = {"sequence": tr("GO sul gruppo avvia la prima cue; i GO successivi le altre (rispettando «con la "
                             "precedente» e «dopo la precedente»). Dopo l'ultima si esce dal gruppo."),
                 "random": tr("GO avvia una cue a caso (mai la stessa due volte di seguito). Il GO successivo esce."),
                 "loop": tr("Le cue si susseguono da sole, all'infinito, con il crossfade indicato. Il GO successivo "
                         "esce dal gruppo; STOP lo ferma."),
                 "rloop": tr("Come il Loop ma in ordine casuale. «Col GO»: il GO resta al gruppo e passa a un'altra cue; "
                          "si esce con ESC o con la cue «Esci dal gruppo» (creata in coda: si può richiamare da "
                          "altri PANEL, via MIDI o OSC)."),
                 "all": tr("GO avvia tutte le cue insieme; il pre-wait di ognuna è rispettato. Il GO successivo esce."),
                 "stinger": tr("Come Sequence, ma ogni cue del gruppo è preceduta da un collegamento alla cue PRE e "
                            "seguita da un collegamento alla cue POST, inseriti da soli (anche per le cue aggiunte "
                            "dopo) e segnati PRE e POST. La partenza della cue e della POST la decide il gruppo: "
                            "assieme, alla fine o con un GO. Il GO sul gruppo avvia la PRE della prima cue (o la "
                            "cue, se quella PRE è esclusa). Il GO successivo all'ultima cue esce dal gruppo."),
                 "playlist": tr("GO avvia la prima cue; le altre partono da sole, ognuna appena finisce la precedente "
                             "(o in crossfade), nell'ordine della lista. Pre-wait e «con/dopo la precedente» delle "
                             "cue del gruppo non contano. Ogni cue suona una volta (il suo loop è ignorato): dopo "
                             "l'ultima il gruppo finisce, oppure ricomincia se è attivo il loop della playlist. "
                             "Il GO successivo esce dal gruppo; STOP lo ferma."),
                 "rplaylist": tr("Come Playlist, ma in ordine casuale: ogni cue suona una volta, in un ordine diverso a "
                              "ogni avvio. Dopo l'ultima il gruppo finisce, oppure, con il loop, "
                              "rimescola e ricomincia. Il GO successivo esce; STOP lo ferma.")}
        h = QLabel(help_.get(m, ""))
        h.setWordWrap(True)
        f.addRow(h)
        return w

    def _stinger_rows(self, f, cue):
        """Gruppo Stinger: cue PRE e POST (collegamenti attorno a ogni cue), loro partenza, eccezioni."""
        from ..model import TYPE_LABELS, link_target_ok
        sh = self.show_fn()
        starts = ("with", "after", "go")

        def target_combo(field):
            cb = QComboBox()
            cb.addItem(tr("— nessuna —"), "")
            for lst in sh.lists:
                for c in lst.cues:
                    if link_target_ok(c) and c.group != cue.id:
                        cb.addItem(f"{lst.name} · {c.number or '·'} – {c.name or TYPE_LABELS.get(c.type, c.type)}",
                                   c.id)
            cb.setCurrentIndex(max(0, cb.findData(getattr(cue, field))))

            def changed(j):
                setattr(cue, field, cb.itemData(j) or "")
                self._emit()
                QTimer.singleShot(0, self.rebuild)
            cb.currentIndexChanged.connect(changed)
            return cb

        def start_combo(field, texts):
            cb = QComboBox()
            for k in starts:
                cb.addItem(texts[k], k)
            cb.setCurrentIndex(max(0, cb.findData(getattr(cue, field))))

            def changed(j):
                setattr(cue, field, cb.itemData(j))
                self._emit()
                QTimer.singleShot(0, self.rebuild)
            cb.currentIndexChanged.connect(changed)
            return cb
        self.st_pre_combo = target_combo("st_pre")
        f.addRow(tr("Cue PRE"), self.st_pre_combo)
        f.addRow(tr("La cue dopo la PRE"), start_combo("st_pre_start", {
            "with": tr("parte assieme alla PRE"), "after": tr("parte alla fine della PRE"),
            "go": tr("parte con un GO")}))
        self.st_post_combo = target_combo("st_post")
        f.addRow(tr("Cue POST"), self.st_post_combo)
        f.addRow(tr("La POST"), start_combo("st_post_start", {
            "with": tr("parte assieme alla cue"), "after": tr("parte alla fine della cue"),
            "go": tr("parte con un GO")}))
        f.addRow(self._check("st_skip_first_pre", tr("Non eseguire la PRE della prima cue")))
        f.addRow(self._check("st_skip_last_post", tr("Non eseguire la POST dell'ultima cue")))
        pre = sh.by_id(cue.st_pre) if cue.st_pre else None
        if pre is not None and cue.st_pre_start == "after" and pre.type in ("audio", "video") and pre.loop \
                and int(pre.loop_count or 0) == 0:
            warn = QLabel(tr("⚠ La cue PRE «{0}» è in loop infinito: qui, con «alla fine», suona una volta sola "
                             "(loop disattivato), altrimenti la cue non partirebbe mai.", pre.label()))
            warn.setWordWrap(True)
            warn.setStyleSheet("color:#e0b040;")
            f.addRow(warn)

    def _tap_box(self, cue):
        """Tap Tempo del gruppo: BPM battuti a mano (tasto, MIDI, OSC o pulsante) e divisore."""
        from PySide6.QtGui import QKeySequence
        from PySide6.QtWidgets import QGroupBox
        from ..engine import TAP_DIVS, TAP_MIN_INTERVAL, TAP_MODES, fmt_div, tap_interval
        box = QGroupBox(tr("Tap Tempo"))
        f = QFormLayout(box)
        m = cue.group_mode
        ok_mode = m in TAP_MODES
        on = QCheckBox(tr("Una cue a ogni battito, come se si premesse GO"))
        on.setChecked(bool(cue.group_tap) and ok_mode)
        on.setEnabled(ok_mode)

        def toggled(v):
            cue.group_tap = bool(v)
            self._emit()
            QTimer.singleShot(0, self.rebuild)
        on.toggled.connect(toggled)
        f.addRow(on)
        if not ok_mode:
            why = {"random": tr("Random avvia una sola cue: non c'è nulla da scandire a tempo (usa Random loop)."),
                   "all": tr("All avvia tutte le cue insieme: non c'è una sequenza da scandire."),
                   "playlist": tr("La Playlist segue la durata naturale di ogni cue: a tempo diventerebbe un Loop "
                               "(usa Loop o Random loop)."),
                   "rplaylist": tr("La Random playlist segue la durata naturale di ogni cue: a tempo diventerebbe "
                                "un Random loop.")}.get(m, "")
            lab = QLabel(tr("Non disponibile con questo tipo di gruppo. ") + why)
            lab.setWordWrap(True)
            lab.setStyleSheet("color:#999;")
            f.addRow(lab)
            return box
        if not cue.group_tap:
            return box
        # BPM + TAP
        row = QHBoxLayout()
        bpm = QDoubleSpinBox()
        bpm.setRange(20, 300)
        bpm.setDecimals(1)
        bpm.setSuffix(" BPM")
        bpm.setKeyboardTracking(False)
        bpm.setValue(float(cue.group_bpm or 120))
        row.addWidget(bpm)
        tap = QPushButton("TAP")
        tap.setMinimumSize(110, 40)
        tap.setStyleSheet("QPushButton{background:#6a3fb0;color:white;font-size:16px;font-weight:bold;"
                          "border-radius:6px;}QPushButton:pressed{background:#9a6af0;}")
        tap.setToolTip(tr("Batti il tempo: almeno due colpi (si usa la media degli ultimi 8; dopo 2,5 s di "
                       "pausa si ricomincia). Ogni colpo rimette anche in fase il battito."))
        row.addWidget(tap)
        row.addStretch(1)
        f.addRow(tr("Tempo"), row)
        dc = QComboBox()
        for d in TAP_DIVS:
            dc.addItem((tr("{0} battito", fmt_div(d)) if d <= 1 else tr("{0} battiti", fmt_div(d))), d)
        cur = min(range(len(TAP_DIVS)), key=lambda j: abs(TAP_DIVS[j] - float(cue.group_tap_div or 1)))
        dc.setCurrentIndex(cur)
        f.addRow(tr("Una cue ogni"), dc)
        iv_lab = QLabel()
        f.addRow("", iv_lab)

        def refresh_iv():
            iv = tap_interval(cue)
            raw = 60.0 / max(20.0, float(cue.group_bpm or 120)) * float(cue.group_tap_div or 1)
            if raw < 0.1:
                iv_lab.setText(tr("⚠ {0:.0f} ms tra una cue e l'altra: troppo veloce (minimo {1:.0f} ms; video e immagini non stanno al passo)", raw * 1000, TAP_MIN_INTERVAL * 1000))
                iv_lab.setStyleSheet("color:#e0a030;")
            else:
                iv_lab.setText(tr("= una cue ogni {0:.3g} s", iv))
                iv_lab.setStyleSheet("color:#999;")

        def bpm_set(v):
            cue.group_bpm = round(float(v), 1)
            self._emit()
            refresh_iv()
        bpm.valueChanged.connect(bpm_set)

        def div_set(j):
            cue.group_tap_div = float(dc.itemData(j))
            self._emit()
            refresh_iv()
        dc.currentIndexChanged.connect(div_set)

        def do_tap():
            self.ctrl.group_tap(cue.id)
            sync()
        tap.clicked.connect(do_tap)

        def sync():
            if not bpm.hasFocus() and abs(bpm.value() - float(cue.group_bpm or 120)) > 0.05:
                bpm.blockSignals(True)
                bpm.setValue(float(cue.group_bpm or 120))
                bpm.blockSignals(False)
            refresh_iv()
        t = QTimer(box)                      # battute da tastiera, MIDI o OSC: il valore si aggiorna da solo
        t.timeout.connect(sync)
        t.start(250)
        refresh_iv()
        # ingressi del tap
        kr = QHBoxLayout()
        ktxt = QKeySequence.fromString(cue.group_tap_key, QKeySequence.PortableText).toString(
            QKeySequence.NativeText) if cue.group_tap_key else tr("— nessuno —")
        kr.addWidget(QLabel(ktxt))
        kb = QPushButton(tr("Impara…"))
        kb.setToolTip(tr("Il tasto da premere a tempo (anche un pedale o una pulsantiera USB che si presenta "
                      "come tastiera)"))
        kb.clicked.connect(lambda: self.hotkey_fn and self.hotkey_fn(cue, "group_tap_key"))
        kr.addWidget(kb)
        kx = QPushButton("✕")
        kx.setFixedWidth(28)
        kx.setEnabled(bool(cue.group_tap_key))
        kx.clicked.connect(lambda: self.set_hotkey_fn and self.set_hotkey_fn(cue, "", "group_tap_key"))
        kr.addWidget(kx)
        kr.addStretch(1)
        f.addRow(tr("Tasto TAP"), kr)
        mr = QHBoxLayout()
        ml = self._line("group_tap_midi", tr("es. note 1 36  /  cc 1 64  (pedale, pad, controller)"))
        mr.addWidget(ml)
        mb = QPushButton(tr("Impara"))

        def learned(spec):
            cue.group_tap_midi = spec
            ml.setText(spec)
            self._emit()
        mb.clicked.connect(lambda: self.learnMidi.emit(learned))
        mr.addWidget(mb)
        f.addRow(tr("MIDI TAP"), mr)
        f.addRow(tr("OSC TAP"), self._line("group_tap_osc", tr("es. /tap  (sempre valido: /cue/{0}/tap)", cue.number or tr('<numero>'))))
        note = {
            "sequence": tr("A ogni battito il gruppo avanza come con un GO; dopo l'ultima cue il tempo si ferma. "
                        "Una cue con pre-wait parte in ritardo rispetto al battito; quelle «con la precedente» "
                        "partono insieme alla loro; un GO dato a mano avanza in più."),
            "loop": tr("Il battito sostituisce l'«attesa»: una cue più lunga dell'intervallo viene tagliata (con il "
                    "crossfade, al massimo metà intervallo), una più corta lascia silenzio fino al battito."),
            "rloop": tr("Il battito sostituisce l'attesa (o il GO, se l'avanzamento è «col GO»): una cue più lunga "
                     "dell'intervallo viene tagliata, una più corta lascia silenzio fino al battito. Il GO "
                     "esce dal gruppo."),
        }.get(m, "")
        nl = QLabel(note + tr(" Il tempo si può battere anche mentre il gruppo non suona."))
        nl.setWordWrap(True)
        nl.setStyleSheet("color:#999;")
        f.addRow(nl)
        return box

    def _tab_groupexit(self):
        cue = self.cue
        w = QWidget()
        f = QFormLayout(w)
        gc = QComboBox()
        gc.addItem(tr("— scegli —"), "")
        sh = self.show_fn()
        for lst in sh.lists:
            for c in lst.cues:
                if c.type == "group":
                    where = "" if lst.is_main else f"[{lst.name}] "
                    gc.addItem(f"{where}{c.number or '·'} – {c.name or tr('Gruppo')}", c.number or c.id)
        tg = sh.resolve_target(cue.target) if cue.target else None
        if tg is not None:
            gc.setCurrentIndex(max(0, gc.findData(tg.number or tg.id)))
        gc.currentIndexChanged.connect(lambda j: (setattr(cue, "target", gc.itemData(j) or ""), self._emit()))
        f.addRow(tr("Gruppo"), gc)
        lab = QLabel(tr("Chiude il gruppo: niente più avanzamenti, la cue corrente sfuma (o finisce, secondo il "
                     "gruppo) e il playhead esce dal gruppo. Si può richiamare da un'altra lista (cue Comando › "
                     "Avvia), con il suo trigger MIDI/OSC (scheda «Base») o con /cue/<numero>/start."))
        lab.setWordWrap(True)
        lab.setStyleSheet("color:#999;")
        f.addRow(lab)
        return w

    def _tab_stoppanel(self):
        cue = self.cue
        w = QWidget()
        f = QFormLayout(w)
        sh = self.show_fn()
        box = QWidget()
        v = QVBoxLayout(box)
        v.setContentsMargins(0, 0, 0, 0)
        main_cb = QCheckBox(tr("{0}   (lista principale)", sh.main.name))
        main_cb.setChecked(sh.main.id in (cue.sp_panels or []))
        v.addWidget(main_cb)
        every = QCheckBox(tr("Tutti i PANEL (anche quelli creati in seguito)"))
        every.setChecked("*" in (cue.sp_panels or []))
        v.addWidget(every)
        checks = []
        for lst in sh.panels:
            cb = QCheckBox(f"{lst.name}" + ("   (GRID)" if getattr(lst, "kind", "") == "grid" else ""))
            cb.setChecked(lst.id in (cue.sp_panels or []))
            checks.append((cb, lst.id))
            v.addWidget(cb)
        if not sh.panels:
            nl = QLabel(tr("Non ci sono ancora PANEL: «Tutti» fermerà quelli che creerai."))
            nl.setStyleSheet("color:#999;")
            v.addWidget(nl)

        def refresh():
            for cb, _ in checks:
                cb.setEnabled(not every.isChecked())

        def save(*_a):
            sel = [sh.main.id] if main_cb.isChecked() else []
            if every.isChecked():
                sel.append("*")
            else:
                sel += [pid for cb, pid in checks if cb.isChecked()]
            cue.sp_panels = sel
            refresh()
            self._emit()
        main_cb.toggled.connect(save)
        every.toggled.connect(save)
        for cb, _ in checks:
            cb.toggled.connect(save)
        refresh()
        f.addRow(tr("Liste da fermare"), box)
        f.addRow(tr("Fade"), self._dspin("stop_fade", 0, 600, 0.1, 2, special=tr("nessuno (stop immediato)")))
        lab = QLabel(tr("Ferma le cue in esecuzione (e i pre-wait) delle liste scelte, sfumandole nel tempo indicato; "
                     "le altre liste continuano. Con «Tutti i PANEL» vale anche per i PANEL aggiunti dopo; la MAIN "
                     "si sceglie a parte. La cue «Stop panel» non ferma sé stessa."))
        lab.setWordWrap(True)
        lab.setStyleSheet("color:#999;")
        f.addRow(lab)
        return w

    def _tab_osc(self):
        from ..osc_profiles import command, param_values, profiles, render
        cue = self.cue
        w = QWidget()
        f = QFormLayout(w)
        settings = self.show_fn().settings if self.show_fn else {}
        devs = settings.get("osc_devices") or []
        dc = QComboBox()
        dc.addItem(tr("— manuale (IP, indirizzo e argomenti scritti a mano) —"), "")
        for d in devs:
            p = profiles().get(d.get("profile")) or {}
            dc.addItem(f"{d.get('name')}  ({p.get('name', '?')} · {d.get('host')})", d.get("id"))
        j = dc.findData(cue.osc_device)
        if j < 0 and cue.osc_device:
            dc.addItem(tr("{0} (non configurato)", cue.osc_device), cue.osc_device)
            j = dc.count() - 1
        dc.setCurrentIndex(max(0, j))

        def dev_changed(i):
            cue.osc_device = dc.itemData(i) or ""
            self._emit()
            QTimer.singleShot(0, self.rebuild)
        dc.currentIndexChanged.connect(dev_changed)
        f.addRow(tr("Dispositivo"), dc)
        dev = next((d for d in devs if d.get("id") == cue.osc_device), None)
        if cue.osc_device and dev is not None:
            prof = profiles().get(dev.get("profile")) or {}
            cc = QComboBox()
            for cmd in prof.get("commands") or []:
                cc.addItem(cmd["label"], cmd["id"])
            if cc.findData(cue.osc_cmd) < 0 and cc.count():
                cue.osc_cmd = cc.itemData(0)
                cue.osc_params = {}
            cc.setCurrentIndex(max(0, cc.findData(cue.osc_cmd)))

            def cmd_changed(i):
                cue.osc_cmd = cc.itemData(i)
                old = dict(cue.osc_params or {})
                _p, newc = command(dev.get("profile"), cue.osc_cmd)
                ids = {prm["id"] for prm in (newc or {}).get("params") or []}
                cue.osc_params = {k: v for k, v in old.items() if k in ids}   # tiene es. il n. di playback
                self._emit()
                QTimer.singleShot(0, self.rebuild)
            cc.currentIndexChanged.connect(cmd_changed)
            f.addRow(tr("Comando"), cc)
            _p, cmd = command(dev.get("profile"), cue.osc_cmd)
            prev = QLabel()
            prev.setStyleSheet("color:#9a9aa5;font-family:monospace;")

            def refresh_preview():
                try:
                    a, args = render(dev.get("profile"), cue.osc_cmd, cue.osc_params or {})
                    prev.setText(f"{dev.get('host')}:{dev.get('port')}  {a}  {args}")
                except (KeyError, ValueError) as e:
                    prev.setText(f"✘ {e}")
            if cmd is not None:
                if not isinstance(cue.osc_params, dict):
                    cue.osc_params = {}
                cur = param_values(cmd, cue.osc_params)
                for prm in cmd.get("params") or []:
                    pid, typ = prm["id"], prm.get("type")

                    def store(val, pid=pid):
                        cue.osc_params = dict(cue.osc_params or {}, **{pid: val})
                        refresh_preview()
                        self._emit()
                    if typ == "int":
                        ed = QSpinBox()
                        ed.setRange(int(prm.get("min", 0)), int(prm.get("max", 9999)))
                        ed.setValue(int(float(cur[pid] or 0)))
                        ed.valueChanged.connect(store)
                    elif typ == "float":
                        ed = QDoubleSpinBox()
                        ed.setDecimals(int(prm.get("decimals", 2)))
                        ed.setRange(float(prm.get("min", 0)), float(prm.get("max", 9999)))
                        ed.setValue(float(cur[pid] or 0))
                        ed.valueChanged.connect(store)
                    elif typ == "enum":
                        ed = QComboBox()
                        for val, lab in prm.get("items") or []:
                            ed.addItem(lab, str(val))
                        ed.setCurrentIndex(max(0, ed.findData(str(cur[pid]))))
                        ed.currentIndexChanged.connect(lambda i, ed=ed, store=store: store(ed.itemData(i)))
                    else:
                        ed = QLineEdit(str(cur[pid]))
                        ed.textEdited.connect(store)
                    f.addRow(prm["label"], ed)
                if cmd.get("help"):
                    hl = QLabel(cmd["help"])
                    hl.setWordWrap(True)
                    hl.setStyleSheet("color:#e0b040;")
                    f.addRow(hl)
            refresh_preview()
            f.addRow(tr("Messaggio"), prev)
            if prof.get("notes"):
                n = QLabel(prof["notes"])
                n.setWordWrap(True)
                n.setStyleSheet("color:#888; font-size:10px;")
                f.addRow(n)
        else:
            if not devs:
                tip = QLabel(tr("Per console e software con profilo (es. ChamSys MagicQ, QLC+): Audio › Audio, OSC e MIDI › OSC › "
                             "Dispositivi OSC in uscita › Aggiungi da profilo…"))
                tip.setWordWrap(True)
                tip.setStyleSheet("color:#888;")
                f.addRow(tip)
            f.addRow(tr("Host / IP"), self._line("osc_host"))
            f.addRow(tr("Porta"), self._ispin("osc_port", 1, 65535))
            f.addRow(tr("Indirizzo"), self._line("osc_address", "/esempio/comando"))
            f.addRow(tr("Argomenti"), self._line("osc_args", tr('es.  1 0.5 "testo" true')))
        self._osc_fade_rows(f, settings)
        b = QPushButton(tr("Invia ora"))
        b.clicked.connect(lambda: self.oscSend.emit(self.cue.id))
        f.addRow(b)
        return w

    def _osc_fade_rows(self, f, settings):
        """Fade del valore: dal valore di prima («da», o l'ultimo mandato a quell'indirizzo, o 0) a quello della
        cue in «Tempo di fade»."""
        from ..engine import osc_fade_index_for
        cue = self.cue
        if cue.osc_device and osc_fade_index_for(cue, settings) is None:
            n = QLabel(tr("Fade: questo comando non ha un valore che può sfumare."))
            n.setStyleSheet("color:#888;")
            f.addRow(n)
            return
        f.addRow(tr("Tempo di fade"), self._dspin("osc_fade", 0, 3600, 0.1, 2, " s", special=tr("subito")))
        if not cue.osc_device:
            f.addRow(tr("Argomento che sfuma"), self._ispin("osc_fade_arg", 1, 32))
        f.addRow(tr("Curva"), self._combo("osc_fade_shape", ["linear", "scurve"],
                                          {"linear": tr("Lineare"), "scurve": tr("Curva S")}))
        f.addRow(tr("Messaggi al secondo"), self._ispin("osc_fade_rate", 1, 120))
        da = QHBoxLayout()
        da.addWidget(self._check("osc_fade_from_on", tr("Da")))
        sp = self._dspin("osc_fade_from", -100000, 100000, 0.01, 3, suffix="")
        da.addWidget(sp)
        da.addStretch(1)
        f.addRow(tr("Partenza"), da)
        hl = QLabel(tr("Con un tempo di fade il valore va da quello di prima a quello della cue: da «Da» se è "
                       "spuntato, se no dall'ultimo valore che Cuevivo ha mandato a questo indirizzo (anche da "
                       "un'altra cue), se no da 0. Stop lo ferma dov'è; un'altra cue sullo stesso indirizzo "
                       "riparte dal valore a cui è arrivato."))
        hl.setWordWrap(True)
        hl.setStyleSheet("color:#888; font-size:10px;")
        f.addRow(hl)

    def _tab_buscontrol(self):
        """Cue «Controllo bus»: bus, durata e forma della transizione, cosa cambiare (volume, mute, ingresso
        fisico, effetti acceso/spento e loro parametri)."""
        from ..buses import buses, bus_by_id, bus_input, control_params
        from .. import dsp
        from ..model import FADE_SHAPES, FADE_SHAPE_LABELS
        from ..ui_fx import _ParamRow
        cue = self.cue
        sh = self.show_fn()
        w = QWidget()
        v = QVBoxLayout(w)
        f = QFormLayout()
        bc = QComboBox()
        bc.addItem(tr("— scegli un bus —"), "")
        for b in buses(sh):
            bc.addItem(b.get("name") or tr("Bus"), b["id"])
        bc.setCurrentIndex(max(0, bc.findData(cue.bus_target or "")))

        def bus_changed(_i):
            cue.bus_target = bc.currentData() or ""
            cue.bus_set = {}
            self._emit()
            QTimer.singleShot(0, self.rebuild)
        bc.currentIndexChanged.connect(bus_changed)
        f.addRow(tr("Bus"), bc)
        f.addRow(tr("Durata transizione"), self._dspin("fade_duration", 0, 3600, 0.1, 2))
        f.addRow(tr("Forma"), self._combo("fade_shape", FADE_SHAPES, FADE_SHAPE_LABELS))
        v.addLayout(f)
        b = bus_by_id(sh, cue.bus_target)
        if b is None:
            lab = QLabel(tr("Scegli il bus da controllare (i bus si creano in Audio › Bus effetti)."))
            lab.setWordWrap(True)
            lab.setStyleSheet("color:#e0b040;")
            v.addWidget(lab)
            v.addStretch(1)
            return w
        if not isinstance(cue.bus_set, dict):
            cue.bus_set = {}
        bs = cue.bus_set

        def set_key(path, val):
            """path = ("level_db",) oppure ("fx", id, parametro); val None = non cambiare."""
            d = bs
            for k in path[:-1]:
                d = d.setdefault(k, {})
            if val is None:
                d.pop(path[-1], None)
            else:
                d[path[-1]] = val
            if path[0] == "fx":
                fxd = bs.get("fx") or {}
                for k in [k for k, x in fxd.items() if not x]:
                    del fxd[k]
            self._emit()

        def get_key(path):
            d = bs
            for k in path[:-1]:
                d = d.get(k) or {}
            return d.get(path[-1])

        def num_row(path, lo, hi, step, dec, unit, log, cur):
            row = QWidget()
            h = QHBoxLayout(row)
            h.setContentsMargins(0, 0, 0, 0)
            chk = QCheckBox(tr("cambia"))
            val = get_key(path)
            chk.setChecked(val is not None)
            pr = _ParamRow(lo, hi, step, dec, unit, log, cur if val is None else val)
            pr.setEnabled(val is not None)
            chk.toggled.connect(lambda on: (pr.setEnabled(on), set_key(path, float(pr.sp.value()) if on else None)))
            pr.changed.connect(lambda x: set_key(path, float(x)) if chk.isChecked() else None)
            h.addWidget(chk)
            h.addWidget(pr, 1)
            return row

        def tri_combo(path, on_text, off_text):
            cb = QComboBox()
            cb.addItem(tr("non cambiare"), None)
            cb.addItem(on_text, True)
            cb.addItem(off_text, False)
            cur = get_key(path)
            cb.setCurrentIndex(0 if cur is None else (1 if cur else 2))
            cb.currentIndexChanged.connect(lambda _i: set_key(path, cb.currentData()))
            return cb
        ids = {fx.get("id") for fx in b.get("fx") or []}
        orphans = [k for k in (bs.get("fx") or {}) if k not in ids]
        if orphans:                       # effetti tolti o ricreati dopo aver preparato la cue: valori senza effetto
            ow = QHBoxLayout()
            lab = QLabel(tr("⚠ Questa cue cambia {0} effetti che il bus non ha più (tolti o ricreati): quei valori "
                            "non fanno nulla. Scegli di nuovo i parametri qui sotto.", len(orphans)))
            lab.setWordWrap(True)
            lab.setStyleSheet("color:#e0b040;")
            ow.addWidget(lab, 1)
            clean = QPushButton(tr("Togli"))

            def drop_orphans():
                for k in orphans:
                    (bs.get("fx") or {}).pop(k, None)
                if not bs.get("fx"):
                    bs.pop("fx", None)
                self._emit()
                QTimer.singleShot(0, self.rebuild)
            clean.clicked.connect(drop_orphans)
            ow.addWidget(clean)
            v.addLayout(ow)
        live = self.ctrl.bus_spec(b) if hasattr(self.ctrl, "bus_spec") else b
        g = QGroupBox(tr("Bus «{0}»", b.get("name") or ""))
        gf = QFormLayout(g)
        gf.addRow(tr("Volume del ritorno"), num_row(("level_db",), -60, 12, 0.5, 1, " dB", False,
                                                    float(live.get("level_db", 0.0) or 0.0)))
        gf.addRow(tr("Mute"), tri_combo(("mute",), tr("mute"), tr("attivo (senza mute)")))
        gf.addRow(tr("Ingresso fisico"), tri_combo(("input_on",), tr("acceso"), tr("spento")))
        gf.addRow(tr("Trim dell'ingresso"), num_row(("input_trim",), -60, 24, 0.5, 1, " dB", False,
                                                    float(bus_input(live).get("trim", 0.0))))
        v.addWidget(g)
        live_fx = {fx.get("id"): fx for fx in live.get("fx") or []}
        for fx in b.get("fx") or []:
            fid = fx.get("id")
            cur = dsp.params(live_fx.get(fid, fx))
            fg = QGroupBox(f"{dsp.FX_LABELS.get(fx.get('type'), fx.get('type'))}")
            ff = QFormLayout(fg)
            ff.addRow(tr("Acceso"), tri_combo(("fx", fid, "on"), tr("acceso"), tr("spento")))
            for key, label, lo, hi, step, dec, unit, log in control_params(fx.get("type")):
                if key.startswith("band"):
                    cv = cur["bands"][int(key[4:-2]) - 1]["g"]
                else:
                    cv = cur.get(key, lo)
                ff.addRow(label, num_row(("fx", fid, key), lo, hi, step, dec, unit, log, float(cv)))
            v.addWidget(fg)
        hint = QLabel(tr("Solo le voci con «cambia» (o diverse da «non cambiare») vengono modificate: i valori numerici "
                         "sfumano nella durata della transizione, gli altri cambiano subito. I valori restano finché "
                         "un'altra cue li cambia, si ricarica lo show o si sceglie «Ripristina» nella finestra dei bus."))
        hint.setWordWrap(True)
        hint.setStyleSheet("color:#888; font-size:10px;")
        v.addWidget(hint)
        v.addStretch(1)
        return w

    def _tab_fullscreen(self):
        w = QWidget()
        f = QFormLayout(w)
        cue = self.cue
        act = self._combo("fs_action", ["open", "front", "close", "blank", "unblank", "freeze", "unfreeze"],
                          {"open": tr("Apri"), "front": tr("Apri e porta in primo piano"), "close": tr("Chiudi"),
                           "blank": tr("Blank (tutto nero)"), "unblank": tr("Togli blank"),
                           "freeze": tr("Freeze (blocca l'immagine)"), "unfreeze": tr("Unfreeze")})
        f.addRow(tr("Azione"), act)
        hide = self._check("fs_window", tr("Lascia aperta la finestra di uscita (in finestra)"))
        f.addRow(hide)
        lab = QLabel()
        lab.setWordWrap(True)
        lab.setStyleSheet("color:#999;")
        f.addRow(lab)
        texts = {
            "open": tr("Al GO la finestra di uscita video si apre a schermo intero sullo schermo scelto nel menu "
                       "Uscita video (con un solo schermo resta in finestra, per non coprire la regia). "
                       "L'impostazione «Schermo intero» del menu non cambia."),
            "front": tr("Come «Apri», e in più la finestra di uscita va davanti anche alle finestre degli altri "
                        "programmi aperti su quello schermo (presentazioni, browser…). La tastiera resta alla regia."),
            "close": tr("Al GO la finestra di uscita video esce dallo schermo intero e si nasconde: sul proiettore "
                        "non resta nessuna finestra (con la spunta resta aperta in finestra sullo stesso schermo). "
                        "Se l'uscita non è visibile non succede nulla. L'impostazione «Schermo intero» del menu "
                        "Uscita video non cambia: «Mostra finestra di uscita» la riporta a schermo intero."),
            "blank": tr("Al GO l'uscita diventa tutta nera; le cue continuano sotto (le vedi nell'anteprima, "
                        "segnata «USCITA: BLANK»). «Togli blank» (o il menu Uscita video) la riporta visibile."),
            "unblank": tr("Al GO l'uscita torna a mostrare le cue dopo un «Blank»."),
            "freeze": tr("Al GO l'immagine in uscita si blocca così com'è: qualunque cue parta o finisca dopo non "
                         "si vede sull'uscita finché una cue «Unfreeze» (o il menu Uscita video) non la sblocca. "
                         "L'anteprima continua a mostrare le cue, segnata «USCITA: FREEZE»."),
            "unfreeze": tr("Al GO l'uscita si sblocca e mostra di nuovo le cue in corso.")}

        def sync(_i=None):
            a = getattr(cue, "fs_action", "open") or "open"
            hide.setVisible(a == "close")
            lab.setText(texts.get(a, ""))
        act.currentIndexChanged.connect(sync)
        sync()
        return w

    def _tab_wait(self):
        w = QWidget()
        f = QFormLayout(w)
        f.addRow(tr("Durata"), self._dspin("duration", 0, 360000, 0.5, 2))
        return w
