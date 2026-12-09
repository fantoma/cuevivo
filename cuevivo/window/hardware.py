"""Proiettori, mixer e schede audio: pannelli e configurazione (parte di MainWindow)."""
from ..i18n import tr
import traceback

from PySide6.QtCore import QTimer


FILE_FILTER = "Show Cuevivo (*.cueshow);;JSON (*.json);;Tutti i file (*)"


class HardwareMixin:
    def _set_mixers(self, lst):
        self.mixers.set_mixers(lst)
        note = getattr(self, "plugin_updates", None)
        if note is not None:
            note.recount()                 # gli aggiornamenti dei plugin mixer contano solo per i driver usati
        self.mixers.load_names(self.show_data.settings.get("mixer_names") or {})
        if not hasattr(self, "mix_panel"):
            return
        has = bool(self.mixers.mixers)
        self.mix_btn.setVisible(has)
        try:
            self.mix_panel.rebuild()
        except Exception as e:
            traceback.print_exc()
            self.status(tr("✘ Pannello mixer: {0}", e))
        if not has:
            self.mix_panel.hide()

    def _mixer_names_changed(self, mid):
        """Nomi dei canali letti dal mixer: salvati nello show (visibili anche a mixer spento)."""
        names = self.show_data.settings.setdefault("mixer_names", {})
        if names.get(mid) != self.mixers.names.get(mid):
            names[mid] = self.mixers.names.get(mid)
            self.show_data.dirty = True
        cue = getattr(self.inspector, "cue", None)
        if cue is not None and cue.type == "mixer" and cue.mix_target == mid:
            self.inspector.rebuild()

    def _mixer_controls_changed(self, mid):
        self.model.refresh()
        cue = getattr(self.inspector, "cue", None)
        if cue is not None and cue.type == "mixer" and cue.mix_target == mid and cue.mix_action == "control":
            QTimer.singleShot(0, self.inspector.rebuild)   # può arrivare mentre l'ispettore si sta costruendo

    def mixers_dialog(self):
        from ..ui_mixers import MixersDialog
        d = MixersDialog(self.show_data.settings.get("mixers", []), self.mixers, self)
        if d.exec():
            self.show_data.settings["mixers"] = d.result_mixers()
            self._set_mixers(self.show_data.settings["mixers"])
            self.show_data.dirty = True
            self.model.refresh()
            self.inspector.rebuild()

    # ------------------------------------------------------------- regie video
    def _set_switchers(self, lst):
        self.switchers.set_mixers(lst)
        note = getattr(self, "plugin_updates", None)
        if note is not None:
            note.recount()                 # gli aggiornamenti dei plugin mixer contano solo per i driver usati
        if not hasattr(self, "sw_panel"):
            return
        has = bool(self.switchers.mixers)
        self.sw_btn.setVisible(has)
        try:
            self.sw_panel.rebuild()
        except Exception as e:
            traceback.print_exc()
            self.status(tr("✘ Pannello regie video: {0}", e))
        if not has:
            self.sw_panel.hide()

    def _switcher_controls_changed(self, mid):
        self.model.refresh()
        cue = getattr(self.inspector, "cue", None)
        if cue is not None and cue.type == "switcher" and cue.sw_target == mid:
            QTimer.singleShot(0, self.inspector.rebuild)   # può arrivare mentre l'ispettore si sta costruendo

    def switchers_dialog(self):
        from ..ui_mixers import MixersDialog
        d = MixersDialog(self.show_data.settings.get("switchers", []), self.switchers, self, switchers=True)
        if d.exec():
            self.show_data.settings["switchers"] = d.result_mixers()
            self._set_switchers(self.show_data.settings["switchers"])
            self.show_data.dirty = True
            self.model.refresh()
            self.inspector.rebuild()

    def toggle_switcher_panel(self):
        if not self.switchers.mixers:
            self.switchers_dialog()
            return
        self.sw_btn.setVisible(True)
        self.sw_btn.setChecked(not self.sw_panel.isVisible())

    def _toggle_sw_panel(self, on):
        if on and not self.sw_panel.isVisible():
            self.sw_panel.popup_under(self.sw_btn)
        elif not on and self.sw_panel.isVisible():
            self.sw_panel.hide()

    def toggle_mixer_panel(self):
        if not self.mixers.mixers:
            self.mixers_dialog()
            return
        self.mix_btn.setVisible(True)
        self.mix_btn.setChecked(not self.mix_panel.isVisible())

    def _toggle_mix_panel(self, on):
        if on and not self.mix_panel.isVisible():
            self.mix_panel.popup_under(self.mix_btn)
        elif not on and self.mix_panel.isVisible():
            self.mix_panel.hide()

    def _mixer_done(self, name, action, ok, msg):
        if not action:
            return
        text = tr("Mixer «{0}» – {1}: {2}", name, action, msg)
        self.status(("✔ " if ok else "✘ ") + text)
        if not ok:
            print(text)

    def _fill_inputs_menu(self, menu):
        """Periferiche › Ingressi video: la finestra, la scheda di ogni ingresso dello show (si cambia da qui) e
        un ingresso nuovo per ogni scheda collegata."""
        from PySide6.QtGui import QAction, QActionGroup
        from .. import live_video as lv
        menu.clear()
        a = menu.addAction(tr("Ingressi video…"))
        a.triggered.connect(lambda _c=False: self.video_inputs_dialog())
        specs = self.show_data.settings.get("video_inputs") or []
        devs = lv.list_devices()                 # schede collegate adesso (il menu si riempie a ogni apertura)
        if specs:
            menu.addSeparator()
        for s in specs:
            where = lv.redact_url(s.get("url")) if s.get("device") == lv.NET_ID else \
                (s.get("device_name") or s.get("device"))
            sub = menu.addMenu(f"{s.get('name') or s.get('id')} — {where}")
            grp = QActionGroup(sub)
            found = False
            for d in devs:
                act = QAction(d["name"], sub, checkable=True)
                on = d["id"] == s.get("device") or (not found and d["name"] == s.get("device_name"))
                act.setChecked(on)
                found = found or on
                act.triggered.connect(lambda _c=False, iid=s.get("id"), d=d: self.set_input_device(iid, d))
                grp.addAction(act)
                sub.addAction(act)
            if not found:
                act = QAction(tr("{0} (non collegata)", s.get("device_name") or s.get("device")), sub,
                              checkable=True)
                act.setChecked(True)
                act.setEnabled(False)
                sub.addAction(act)
        menu.addSeparator()
        new = menu.addMenu(tr("Nuovo ingresso"))
        for d in devs:
            act = new.addAction(d["name"] + ("…" if d["id"] == lv.NET_ID else ""))
            act.triggered.connect(lambda _c=False, d=d: self._new_input_from_menu(d))
        return menu

    def _new_input_from_menu(self, dev):
        """Nuovo ingresso dal menu; per un flusso di rete si apre subito la finestra (manca l'indirizzo)."""
        from ..live_video import NET_ID
        spec = self.add_video_input(dev)
        if dev["id"] == NET_ID:
            self.video_inputs_dialog(select=spec["id"])
        return spec

    def set_input_device(self, iid, dev):
        """Cambia la scheda di un ingresso (dal menu): formato con la stessa risoluzione se c'è."""
        from ..live_video import NET_ID, STREAM_AUDIO, best_format
        for s in self.show_data.settings.get("video_inputs") or []:
            if s.get("id") == iid:
                if dev["id"] == NET_ID:
                    s.update(device=dev["id"], device_name=dev["name"], width=0, height=0, fps=0, pixel="")
                    s.setdefault("transport", "tcp")
                    s.setdefault("url", "rtsp://")
                else:
                    f = best_format(dev, s)
                    s.update(device=dev["id"], device_name=dev["name"], width=f["w"], height=f["h"],
                             fps=f["fps"], pixel=f.get("pixel", ""))
                    a = s.get("audio") or {}
                    if a.get("device") == STREAM_AUDIO:          # l'audio del flusso non c'è più
                        s["audio"] = dict(a, on=False, device="")
                self.show_data.dirty = True
                self.ctrl.sync_live_inputs()
                self.status(tr("Ingresso «{0}»: {1}", s.get("name"), dev["name"]))
                if self.inspector.cue is not None and self.inspector.cue.type == "live":
                    self.inspector.rebuild()
                return True
        return False

    def add_video_input(self, dev):
        from ..live_video import default_input
        lst = self.show_data.settings.setdefault("video_inputs", [])
        spec = default_input(len(lst) + 1, dev)
        lst.append(spec)
        self.show_data.dirty = True
        self.ctrl.sync_live_inputs()
        self.status(tr("Nuovo ingresso video «{0}»: {1}", spec["name"], dev["name"]))
        return spec

    def video_inputs_dialog(self, select=None):
        """Periferiche › Ingressi video…: schede di acquisizione, webcam e flussi di rete dello show, lip sync,
        misura latenza. select: id dell'ingresso da mostrare."""
        from ..ui_live import VideoInputsDialog
        d = VideoInputsDialog(self.show_data.settings.get("video_inputs", []), self.ctrl, self, select=select)
        ok = d.exec()
        if ok:
            self.show_data.settings["video_inputs"] = d.result_inputs()
            self.show_data.dirty = True
            self.ctrl.sync_live_inputs()
            self.model.refresh()
            self.inspector.rebuild()
        return ok

    def projectors_dialog(self):
        from ..ui_projectors import ProjectorsDialog
        d = ProjectorsDialog(self.show_data.settings.get("projectors", []), self.projectors, self)
        if d.exec():
            self.show_data.settings["projectors"] = d.result_projectors()
            self._set_projectors(self.show_data.settings["projectors"])
            self.show_data.dirty = True
            self.model.refresh()
            self.inspector.rebuild()

    def _set_projectors(self, lst):
        self.projectors.set_projectors(lst)
        if not hasattr(self, "proj_panel"):
            return
        has = bool(self.projectors.projectors)
        self.proj_btn.setVisible(has)          # prima di costruire il pannello: un errore non lo nasconde
        try:
            self.proj_panel.rebuild()
        except Exception as e:
            traceback.print_exc()
            self.status(tr("✘ Pannello proiettori: errore nella costruzione ({0})", e))
        if not has:
            self.proj_panel.hide()

    def toggle_projector_panel(self):
        """Menu / F9: apre o chiude il pannello; senza proiettori apre la configurazione."""
        if not self.projectors.projectors:
            self.projectors_dialog()
            return
        self.proj_btn.setVisible(True)
        self.proj_btn.setChecked(not self.proj_panel.isVisible())

    def _toggle_proj_panel(self, on):
        try:
            if on and not self.proj_panel.isVisible():
                self.proj_panel.popup_under(self.proj_btn if self.proj_btn.isVisible() else self.go_btn)
            elif not on and self.proj_panel.isVisible():
                self.proj_panel.hide()
        except Exception as e:
            traceback.print_exc()
            self.status(tr("✘ Pannello proiettori: {0}", e))

    def _projector_done(self, name, action, ok, msg):
        text = tr("Proiettore «{0}» – {1}: {2}", name, action, msg)
        self.status(("✔ " if ok else "✘ ") + text)
        if not ok:
            print(text)
