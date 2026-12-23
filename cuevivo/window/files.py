"""File dello show: nuovo, apri, salva, ultimo progetto, salvataggio automatico e recupero (parte di MainWindow)."""
from ..i18n import tr
import os
import time

from PySide6.QtWidgets import (
    QFileDialog, QMessageBox, )

from ..system import data_dir
from ..model import (
    Show, )

FILE_FILTER = "Show Cuevivo (*.cueshow);;JSON (*.json);;Tutti i file (*)"


class FilesMixin:
    @staticmethod
    def _autosave_path(show_path):
        """File nascosto di autosave: accanto allo show (".nome.cueshow.autosave") oppure, per uno
        show mai salvato, nella cartella dei dati (~/.local/share/cuevivo/ su Linux)."""
        if show_path:
            d, b = os.path.split(os.path.abspath(show_path))
            return os.path.join(d, f".{b}.autosave")
        d = data_dir()
        os.makedirs(d, exist_ok=True)
        return os.path.join(d, ".senza-titolo.cueshow.autosave")

    def _autosave(self):
        if not self.show_data.dirty:
            return
        try:
            self._corners_changed_silent()
            self.show_data.save(self._autosave_path(self.show_data.path), copy_only=True)
        except OSError as e:
            # cartella non scrivibile: ripiega sulla cartella dell'applicazione
            try:
                self.show_data.save(self._autosave_path(None), copy_only=True)
            except OSError:
                self.status(tr("Autosave non riuscito: {0}", e))

    def _remove_autosave(self, show_path="__current__"):
        paths = {self._autosave_path(None)}
        if show_path == "__current__":
            show_path = self.show_data.path
        if show_path:
            paths.add(self._autosave_path(show_path))
        for p in paths:
            try:
                os.remove(p)
            except OSError:
                pass

    def _startup_open(self, path=None):
        target = path or self.qs.value("last_show", "") or None
        if self._offer_recovery(target):
            return
        if target and os.path.exists(target):
            self.open_show(target)

    def _offer_recovery(self, show_path):
        """Se esiste un autosave (= l'ultima sessione non si è chiusa correttamente) propone il recupero."""
        cands = [p for p in ({self._autosave_path(show_path)} if show_path else set())
                 | {self._autosave_path(None)} if os.path.exists(p)]
        if not cands:
            return False
        auto = max(cands, key=os.path.getmtime)
        when = time.strftime("%d/%m/%Y %H:%M:%S", time.localtime(os.path.getmtime(auto)))
        try:
            rec = Show.load(auto)
        except Exception:
            self._discard_file(auto)
            return False
        orig = getattr(rec, "original_path", None)
        name = os.path.basename(orig) if orig else tr("show senza titolo")
        r = QMessageBox.question(
            self, tr("Recupero dopo chiusura imprevista"),
            tr("Cuevivo non è stato chiuso correttamente.\n\nÈ disponibile un salvataggio automatico di «{0}» del {1}, con modifiche non salvate.\n\nRecuperarlo?", name, when),
            QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes)
        if r != QMessageBox.Yes:
            self._discard_file(auto)
            return False
        rec.path = orig if orig and os.path.isdir(os.path.dirname(orig)) else None
        rec.dirty = True
        self._set_show(rec)
        self.status(tr("Show recuperato dal salvataggio automatico: salvalo per conservarlo"))
        return True

    @staticmethod
    def _discard_file(p):
        try:
            os.remove(p)
        except OSError:
            pass

    def _remember_last(self, path):
        if path:
            self.qs.setValue("last_show", os.path.abspath(path))

    def _confirm_discard(self):
        if not self.show_data.dirty or not self.show_data.cues:
            return True
        r = QMessageBox.question(self, tr("Modifiche non salvate"), tr("Salvare lo show corrente?"),
                                 QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel)
        if r == QMessageBox.Save:
            return self.save()
        if r == QMessageBox.Discard:
            self._remove_autosave()
            return True
        return False

    def new_show(self):
        if not self._confirm_discard():
            return
        self._set_show(Show())

    def _set_show(self, show):
        old = dict(self.show_data.settings)
        from ..mixers import migrate_switchers
        if migrate_switchers(show, self.switchers.registry):     # regie video salvate tra i mixer
            show.dirty = True
        self.ctrl.set_show(show)
        self.comp.blank, self.comp.frozen = False, None     # un altro show: uscita né nera né bloccata
        self.show_data = show
        if hasattr(self, "sync_play_range_bars"):
            self.sync_play_range_bars()                     # Start at / Stop at dello show
        self.model.set_show(show)
        self.inspector.set_cue(None)
        self._apply_settings(old=old)
        keep = set()
        for c in show.all_cues():
            self._preload(c)
            if c.file:
                keep.add(c.file)
        self.loader.forget(keep)
        self._open_cue_outputs()
        self._apply_collapse()
        self._select_row(0)
        self._update_standby()
        self._history_reset()
        self._update_title()
        self.ctrl.sync_buses(force=True)
        d = getattr(self, "_bus_dlg", None)
        if d is not None and d.isVisible():
            d.reload()
        # garbage collector: libera lo show precedente e congela il nuovo (raccolte brevi durante lo show)
        t = getattr(self, "_gc_timer", None)
        if t is None:
            from PySide6.QtCore import QTimer
            from ..rt import gc_settle
            t = self._gc_timer = QTimer(self)
            t.setSingleShot(True)
            t.setInterval(800)
            t.timeout.connect(gc_settle)
        t.start()

    def open_dialog(self):
        if not self._confirm_discard():
            return
        start = self.qs.value("last_show_dir", os.path.expanduser("~"))
        path, _ = QFileDialog.getOpenFileName(self, tr("Apri show"), start, FILE_FILTER)
        if path:
            self.open_show(path)

    # ------------------------------------------------------------------ bundle (ZIP con i file)
    def _bundle_progress(self, title):
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QApplication, QProgressDialog
        dlg = QProgressDialog(title, tr("Annulla"), 0, 1000, self)
        dlg.setWindowModality(Qt.WindowModal)
        dlg.setMinimumDuration(300)
        dlg.setValue(0)

        def cb(done, total, name):
            dlg.setLabelText(f"{title}\n{name}  ({done / 1e6:.1f} / {total / 1e6:.1f} MB)")
            dlg.setValue(int(done * 1000 / max(1, total)))
            QApplication.processEvents()
            return not dlg.wasCanceled()
        return dlg, cb

    def export_bundle(self, path=None):
        """File › Export bundle: lo show e tutti i suoi file in un unico ZIP (per un altro computer)."""
        from ..bundle import BundleError, export_bundle
        sh = self.show_data
        if not path:
            base = os.path.splitext(os.path.basename(sh.path))[0] if sh.path else tr("show")
            start = os.path.dirname(sh.path) if sh.path else self.qs.value("last_show_dir", os.path.expanduser("~"))
            path, _ = QFileDialog.getSaveFileName(self, tr("Export bundle"), os.path.join(start, base + "-bundle.zip"),
                                                  "ZIP (*.zip)")
            if not path:
                return None
        if not path.lower().endswith(".zip"):
            path += ".zip"
        self._corners_changed_silent()
        dlg, cb = self._bundle_progress(tr("Creazione del bundle…"))
        try:
            n, missing = export_bundle(sh, path, cb)
        except (OSError, BundleError) as e:
            dlg.close()
            QMessageBox.critical(self, tr("Export bundle"), tr("Bundle non creato:\n{0}", e))
            return None
        dlg.close()
        mb = os.path.getsize(path) / 1e6
        self.status(tr("Bundle creato: {0} ({1} file, {2:.1f} MB)", path, n, mb))
        if missing:
            QMessageBox.warning(self, tr("Export bundle"), tr("File non trovati (non inclusi nel bundle):\n")
                                + "\n".join(missing[:15]))
        if not getattr(self, "_bundle_quiet", False):
            from PySide6.QtCore import QUrl
            from PySide6.QtGui import QDesktopServices
            QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.dirname(os.path.abspath(path))))
        return path

    def import_bundle(self, zip_path=None, dest=None):
        """File › Import bundle: estrae lo ZIP in una cartella e apre lo show."""
        from ..bundle import BundleError, bundle_info, import_bundle
        if not self._confirm_discard():
            return None
        if not zip_path:
            zip_path, _ = QFileDialog.getOpenFileName(self, tr("Import bundle"),
                                                      self.qs.value("last_show_dir", os.path.expanduser("~")),
                                                      "ZIP (*.zip);;" + tr("Tutti i file (*)"))
            if not zip_path:
                return None
        try:
            info = bundle_info(zip_path)
        except BundleError as e:
            QMessageBox.critical(self, tr("Import bundle"), str(e))
            return None
        if not dest:
            parent = QFileDialog.getExistingDirectory(self, tr("Cartella in cui estrarre il progetto"),
                                                      os.path.expanduser("~"))
            if not parent:
                return None
            name = os.path.splitext(os.path.basename(zip_path))[0]
            if name.endswith("-bundle"):
                name = name[:-7]
            dest = os.path.join(parent, name)
            if os.path.isdir(dest) and os.listdir(dest) and QMessageBox.question(
                    self, tr("Import bundle"), tr("La cartella «{0}» esiste già: sovrascrivere i file con quelli del bundle?", dest)) \
                    != QMessageBox.Yes:
                return None
        dlg, cb = self._bundle_progress(tr("Estrazione del bundle…"))
        try:
            show_path = import_bundle(zip_path, dest, cb)
        except (OSError, BundleError) as e:
            dlg.close()
            QMessageBox.critical(self, tr("Import bundle"), tr("Bundle non estratto:\n{0}", e))
            return None
        dlg.close()
        self.show_data.dirty = False
        self.open_show(show_path)
        self.status(tr("Bundle importato in {0} ({1} file)", dest, info.get("files", "?")))
        return show_path

    def open_show(self, path):
        try:
            show = Show.load(path)
        except Exception as e:
            QMessageBox.critical(self, tr("Errore"), tr("Impossibile aprire lo show:\n{0}", e))
            return
        self.qs.setValue("last_show_dir", os.path.dirname(path))
        self._remember_last(path)
        self._set_show(show)
        self._warn_newer(show)
        from ..ui_missing import missing_cues
        if missing_cues(show):
            self.missing_files_dialog()            # elenco dei file mancanti, con la ricerca sul disco
        self.status(tr("Aperto {0}", path))

    def _warn_newer(self, show):
        """Show salvato da un Cuevivo più recente: avviso (le funzioni nuove qui non ci sono, i loro dati sì)."""
        from .. import __version__
        info = show.newer_info()
        if not info:
            return None
        parts = []
        if info["newer"]:
            parts.append(tr("Questo show è stato salvato con Cuevivo {0}, più recente di questa versione ({1}).",
                            info["app_version"] or "?", __version__))
        else:
            parts.append(tr("Questo show contiene dati che questa versione di Cuevivo ({0}) non conosce.",
                            __version__))
        if info["unknown_type_cues"]:
            parts.append(tr("{0} cue di tipo sconosciuto ({1}) sono mostrate come Memo e non partono.",
                            info["unknown_type_cues"], ", ".join(info["unknown_types"])))
        if info["unknown_fields"]:
            f = info["unknown_fields"]
            parts.append(tr("Impostazioni sconosciute: {0}.", ", ".join(f[:8]) + (" …" if len(f) > 8 else "")))
        parts.append(tr("Le funzioni nuove non sono disponibili qui, ma i loro dati vengono conservati quando "
                        "salvi. Per usarle aggiorna Cuevivo."))
        msg = "\n\n".join(parts)
        self.ctrl.message.emit(msg.replace("\n\n", " "))
        QMessageBox.warning(self, tr("Show di una versione più recente"), msg)
        return msg

    def missing_files_dialog(self):
        """File › Trova file mancanti: cerca sul disco i file delle cue che non ci sono più e li ricollega."""
        from ..ui_missing import MissingFilesDialog
        d = getattr(self, "_missing_dlg", None)
        if d is None or d.mw is not self:
            d = self._missing_dlg = MissingFilesDialog(self)
        else:
            d.reload()
        d.show()
        d.raise_()
        d.activateWindow()
        return d

    def save(self):
        if not self.show_data.path:
            return self.save_as()
        try:
            self._corners_changed()
            self._history_flush()
            snap = self._snapshot_before_save(self.show_data.path)   # copia datata di ciò che si sovrascrive
            self.show_data.save(self.show_data.path)
            self._snapshot_drop_same(snap, self.show_data.path)    # salvato senza cambiamenti: copia inutile
        except Exception as e:
            QMessageBox.critical(self, tr("Errore"), tr("Salvataggio fallito:\n{0}", e))
            return False
        self._history_saved()
        self._remove_autosave()        # salvato davvero: l'autosave non serve più
        self._remember_last(self.show_data.path)
        self.status(tr("Salvato {0}", self.show_data.path))
        self._update_title()
        return True

    def save_as(self):
        start = self.show_data.path or os.path.join(
            self.qs.value("last_show_dir", os.path.expanduser("~")), "show.cueshow")
        path, _ = QFileDialog.getSaveFileName(self, tr("Salva show"), start, FILE_FILTER)
        if not path:
            return False
        if not os.path.splitext(path)[1]:
            path += ".cueshow"
        self._remove_autosave()        # autosave legato al vecchio nome
        self.show_data.path = path
        self.qs.setValue("last_show_dir", os.path.dirname(path))
        return self.save()
