"""Test di regressione rapidi di Cuevivo (senza schede audio né rete esterna).

    python3 tests/test_smoke.py          (dalla cartella del progetto)

Ogni prova stampa ✔ o ✘; il codice di uscita è il numero di prove fallite.
"""
import glob
import json
import os
import sys
import tempfile
import time
import traceback
import wave

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

# Preferenze e dati del programma in una cartella provvisoria: i test non leggono (né cambiano) quelli di
# chi li esegue — larghezze delle colonne, pannelli, lingua, autosalvataggi… (Linux; su macOS e Windows le
# preferenze native restano quelle del sistema)
_REAL_HOME = os.path.expanduser("~")
_TEST_HOME = tempfile.mkdtemp(prefix="cuestage-test-home-")
os.environ["HOME"] = _TEST_HOME
for _k, _sub in (("XDG_CONFIG_HOME", ".config"), ("XDG_DATA_HOME", ".local/share"), ("XDG_CACHE_HOME", ".cache")):
    os.environ[_k] = os.path.join(_TEST_HOME, _sub)
    os.makedirs(os.environ[_k], exist_ok=True)
import atexit  # noqa: E402
import shutil  # noqa: E402
atexit.register(shutil.rmtree, _TEST_HOME, True)

import numpy as np  # noqa: E402
from cuevivo.appinfo import settings as _app_settings  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

app = QApplication.instance() or QApplication([])
_app_settings().remove("last_show")
from cuevivo.system import data_dir  # noqa: E402

for f in glob.glob(os.path.join(data_dir(), ".*.autosave")):
    os.remove(f)
QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.Yes)
QMessageBox.warning = staticmethod(lambda *a, **k: QMessageBox.Ok)
QMessageBox.information = staticmethod(lambda *a, **k: QMessageBox.Ok)

import cuevivo.audio_engine as ae  # noqa: E402
ae.sd = None                                   # audio «silenzioso»: nessuna scheda richiesta
from cuevivo.main_window import MainWindow  # noqa: E402
from cuevivo.model import Cue, Show  # noqa: E402

TMP = tempfile.mkdtemp(prefix="cuestage-test-")
FAILED = []

# richiesta di collegamento di una secondaria: accettata con i permessi scelti dalla prova (JOIN["perms"])
import cuevivo.ui_cluster as _uc  # noqa: E402
JOIN = {"perms": None}


def _join_exec(self):
    perms = JOIN.get("perms")
    if perms and "*" not in perms:
        self.some_rb.setChecked(True)
        for lid, cb in self.combos.items():
            cb.setCurrentIndex(max(0, cb.findData(perms.get(lid, ""))))
    elif perms:
        self.all_mode.setCurrentIndex(self.all_mode.findData(perms["*"]))
    return _uc.JoinDialog.Accepted


_uc.JoinDialog.exec = _join_exec


def run(sec):
    end = time.monotonic() + sec
    while time.monotonic() < end:
        app.processEvents()
        time.sleep(0.003)


def wait_until(cond, timeout=5.0):
    """Aspetta che cond() sia vera (le macchine lente, come i Mac di GitHub, hanno tempi più lunghi)."""
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        run(0.02)
    return cond()


def tone(name, sec=5.0, freq=440):
    path = os.path.join(TMP, name)
    t = np.arange(int(48000 * sec)) / 48000
    data = (np.sin(2 * np.pi * freq * t) * 0.25 * 32767).astype(np.int16)
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(48000)
        w.writeframes(data.tobytes())
    return path


def check(name, fn):
    try:
        fn()
        print(f"✔ {name}")
    except Exception:
        FAILED.append(name)
        print(f"✘ {name}")
        traceback.print_exc()


def names(w):
    return sorted(w.show_data.by_id(k).name for k in w.ctrl.instances)


# ----------------------------------------------------------------------------- prove
def t_save_load():
    sh = Show()
    sh.cues = [Cue("audio", number="1", name="A", file=tone("a.wav")), Cue("wait", number="2", duration=3)]
    sh.add_panel("Regia").cues.append(Cue("memo", number="R1", name="Nota"))
    p = os.path.join(TMP, "show.cueshow")
    sh.save(p)
    s2 = Show.load(p)
    assert [c.name for c in s2.main.cues] == ["A", ""] or len(s2.main.cues) == 2
    assert s2.panels[0].name == "Regia" and s2.panels[0].cues[0].name == "Nota"


def t_portable_paths():
    """Show salvato su un altro sistema (percorsi Windows) e percorsi ricevuti dal master."""
    from cuevivo.system import data_dir, local_path, portable_rel
    os.makedirs(os.path.join(TMP, "media"), exist_ok=True)
    f = tone(os.path.join("media", "win.wav"), sec=0.5)
    sh = Show()
    sh.cues = [Cue("audio", number="1", name="Da Windows", file=f)]
    p = os.path.join(TMP, "portabile.cueshow")
    sh.save(p)
    data = json.load(open(p, encoding="utf-8"))
    cues = data["cues"]
    assert cues[0]["file_rel"] == "media/win.wav", cues[0]["file_rel"]
    cues[0]["file"] = "C:\\Users\\Regia\\Show\\media\\win.wav"     # come lo salverebbe Windows
    cues[0]["file_rel"] = "media\\win.wav"
    json.dump(data, open(p, "w", encoding="utf-8"))
    s2 = Show.load(p)
    got = s2.main.cues[0].file
    assert os.path.samefile(got, f), got
    assert local_path("../../x/../y.wav") == os.path.join("x", "y.wav")
    assert local_path("C:\\a\\b.wav") == os.path.join("a", "b.wav")
    assert portable_rel(os.path.join("a", "b")) == "a/b"
    assert os.path.isabs(data_dir())


def t_go_and_groups(w):
    sh = Show()
    sh.settings["output_fullscreen"] = False
    g = Cue("group", number="2", name="Gruppo", group_mode="all")
    m = [Cue("audio", number=f"2.{i}", name=f"M{i}", file=tone(f"m{i}.wav", freq=300 + 50 * i), group=g.id)
         for i in (1, 2)]
    sh.cues = [Cue("audio", number="1", name="Uno", file=tone("uno.wav")), g, *m,
               Cue("wait", number="3", name="Attesa", duration=10)]
    w._set_show(sh)
    run(0.5)
    w.go()
    run(0.3)
    assert names(w) == ["Uno"], names(w)
    w.go()
    run(0.3)
    assert {"Gruppo", "M1", "M2"} <= set(names(w)), names(w)
    w.ctrl.stop_all(0)
    run(0.3)
    assert not w.ctrl.instances


def t_playlist(w):
    """Playlist e Random playlist: da sole, senza pre-wait, una volta ciascuna, poi il gruppo finisce."""
    for mode in ("playlist", "rplaylist"):
        sh = Show()
        sh.settings["output_fullscreen"] = False
        g = Cue("group", number="5", name="PL", group_mode=mode)
        ms = [Cue("audio", number=f"5.{i}", name=f"P{i}", file=tone(f"p{i}.wav", sec=0.6, freq=500 + 50 * i),
                  group=g.id, delay=5.0) for i in (1, 2, 3)]
        sh.cues = [g, *ms]
        w._set_show(sh)
        run(0.4)
        w.go()
        seen = []
        t0 = time.monotonic()
        while time.monotonic() - t0 < 3.5:
            run(0.02)
            for k, inst in w.ctrl.instances.items():
                n = w.show_data.by_id(k).name
                if n in ("P1", "P2", "P3") and not inst.done and n not in seen:
                    seen.append(n)
        assert sorted(seen) == ["P1", "P2", "P3"], (mode, seen)
        if mode == "playlist":
            assert seen == ["P1", "P2", "P3"], seen
        assert g.id not in w.ctrl.instances or w.ctrl.instances[g.id].done, "il gruppo non è finito"
        w.ctrl.stop_all(0)
        run(0.2)


def t_grid_and_stop_panel(w):
    """PANEL GRID (caselle, ordine del GO, clic, scorciatoia, salvataggio) e cue «Stop panel»."""
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest
    sh = Show()
    sh.settings["output_fullscreen"] = False
    sh.cues = [Cue("audio", number="1", name="Main", file=tone("gm.wav", sec=6)),
               Cue("stoppanel", number="2", name="Stop", sp_panels=["*"], stop_fade=0.2)]
    w._set_show(sh)
    run(0.2)
    w.add_panel("grid")
    run(0.2)
    lst = w.show_data.current
    assert lst.is_grid and w.view_stack.currentWidget() is w.grid
    w.grid_add_files([tone(f"gg{i}.wav", sec=4, freq=300 + 40 * i) for i in range(3)], [0, 1, 1])
    run(0.2)
    assert [tuple(c.grid_pos) for c in lst.cues] == [(0, 1, 1), (0, 1, 2), (0, 1, 3)]
    c0 = lst.cues[0]
    w.set_hotkey(c0, "F4")
    w.grid_set_color(c0, "#7a2730")
    can = w.grid.canvas
    r = can.cell_rect(1, 2).center()
    QTest.mouseClick(can, Qt.LeftButton, Qt.NoModifier, QPoint(int(r.x()), int(r.y())))
    wait_until(lambda: lst.cues[1].id in w.ctrl.instances)
    assert lst.cues[1].id in w.ctrl.instances, "il clic sulla casella non avvia"
    QTest.keyClick(w, Qt.Key_F4)
    wait_until(lambda: c0.id in w.ctrl.instances)
    assert c0.id in w.ctrl.instances, "la scorciatoia non avvia"
    w.ctrl.trigger(sh.main.cues[0], cascade=False)
    run(0.2)
    w.ctrl.start_cue(sh.main.cues[1], cascade=False)       # Stop panel «Tutti» (fade 0,2 s)

    def alive():
        return sorted(w.show_data.by_id(k).name for k, i in w.ctrl.instances.items() if not i.done)
    wait_until(lambda: alive() == ["Main"])
    assert alive() == ["Main"], alive()
    # Stop panel nel GRID che ferma solo la MAIN (il GRID continua)
    sp_main = Cue("stoppanel", number="99", name="Ferma MAIN", sp_panels=[sh.main.id], stop_fade=0.1)
    lst.cues.append(sp_main)
    w.ctrl.trigger(sh.main.cues[0], cascade=False)
    w.ctrl.trigger(lst.cues[0], cascade=False)
    wait_until(lambda: alive() == ["Main", "gg0"])
    w.ctrl.start_cue(sp_main, cascade=False)
    wait_until(lambda: alive() == ["gg0"])
    assert alive() == ["gg0"], alive()
    sp_main.sp_panels = [sh.main.id, "*"]                     # MAIN + tutti i PANEL
    w.ctrl.trigger(sh.main.cues[0], cascade=False)
    wait_until(lambda: alive() == ["Main", "gg0"])
    w.ctrl.start_cue(sp_main, cascade=False)
    wait_until(lambda: alive() == [])
    assert alive() == [], alive()
    p = os.path.join(TMP, "grid.cueshow")
    w.show_data.save(p)
    l2 = Show.load(p).lists[1]
    k = next((c for c in l2.cues if c.hotkey == "F4"), None)
    assert l2.is_grid and k is not None and k.color == "#7a2730"
    s3 = next(c for c in l2.cues if c.type == "stoppanel")
    assert s3.sp_panels == ["main", "*"], s3.sp_panels
    w.ctrl.stop_all(0)
    run(0.2)


def t_grid_solo_blind_groups(w):
    """GRID: Solo con fade, BLIND (vumeter sì, uscita no), gruppo aperto, rilascio sopra un gruppo."""
    from PySide6.QtCore import Qt
    sh = Show()
    sh.settings["output_fullscreen"] = False
    w._set_show(sh)
    run(0.2)
    w.add_panel("grid")
    run(0.2)
    lst = w.show_data.current
    w.grid_add_files([tone(f"so{i}.wav", sec=5, freq=350 + 70 * i) for i in range(2)], [0, 0, 0])
    run(0.2)
    a, b = lst.cues[:2]

    def alive():
        return sorted(w.show_data.by_id(k).name for k, i in w.ctrl.instances.items() if not i.done)
    # SOLO nella barra, usabile con le Opzioni chiuse
    w.grid.set_editing(False)
    assert not w.grid.solo.isHidden() and w.grid.solo.parent() is not w.grid.size_box
    w.grid.solo.setChecked(True)
    assert lst.grid_solo is True
    lst.grid_fade = 0.3
    w.grid_activate(a)
    wait_until(lambda: alive() == ["so0"])
    w.grid_activate(b)
    wait_until(lambda: alive() == ["so1"])
    assert alive() == ["so1"], alive()
    w.ctrl.stop_all(0)
    run(0.2)
    def out_level():
        return max((float(o.meter.max()) for o in w.audio.outputs.values() if len(o.meter)), default=0.0)
    wait_until(lambda: out_level() < 1e-4)                   # la coda del vumeter delle cue appena fermate
    w.ctrl.set_blind(lst.id, True)
    w.grid_activate(a)
    wait_until(lambda: a.id in w.ctrl.instances and w.ctrl.instances[a.id].voice is not None
               and float(w.ctrl.instances[a.id].voice.meter.max()) > 0.01)
    inst = w.ctrl.instances[a.id]
    run(0.3)
    out = out_level()
    assert inst.blind and float(inst.voice.meter.max()) > 0.01 and out < 1e-4, (inst.blind, out)
    w.ctrl.set_blind(lst.id, False)
    w.ctrl.stop_all(0)
    run(0.2)
    g = Cue("group", number="30", name="Gruppo")
    lst.cues.append(g)
    w._grid_sync(force=True)
    w.grid.open_group(g)
    w.grid_group_add_cue("memo", g, 0)
    w.grid_group_add_cue("wait", g, 0)
    assert [c.type for c in lst.cues if c.group == g.id] == ["wait", "memo"]
    w.grid.close_group()
    w.grid_add_to_group(b, g)
    assert b.group == g.id and not b.grid_pos
    w.show_list(0)
    run(0.1)
    sh.main.cues[:] = [Cue("group", number="1", name="G"), Cue("memo", number="2", name="x")]
    w.model.beginResetModel()
    w.model.endResetModel()
    md = w.model.mimeData([w.model.index(1, 0)])
    w.model.dropMimeData(md, Qt.MoveAction, -1, -1, w.model.index(0, 0))
    run(0.1)
    assert sh.main.cues[1].group == sh.main.cues[0].id


def t_history_versions(w):
    """Annulla / ripeti, ritorno a un punto della cronologia, versioni dello show con annotazioni."""
    from PySide6.QtWidgets import QInputDialog
    from cuevivo.history import MAX_STEPS
    from cuevivo.i18n import tr
    sh = Show()
    sh.settings["output_fullscreen"] = False
    w._set_show(sh)
    run(0.1)
    h = w.history
    assert not w.act_undo.isEnabled() and len(h.steps) == 1
    w.add_cue("memo")
    w._history_flush()
    c = sh.main.cues[0]
    c.name = "Prima"
    sh.dirty = True
    run(0.7)                                                # la modifica si fissa da sola dopo una pausa
    assert len(h.steps) == 3, [s.desc for s in h.steps]
    assert "Prima" in h.steps[-1].desc, h.steps[-1].desc
    a = Cue("audio", number="9", file=tone("hist.wav", sec=6))
    sh.main.cues.append(a)
    w.model.set_show(sh)
    sh.dirty = True
    w._history_flush()
    w.ctrl.start_cue(a)
    run(0.3)
    playing = a.id in w.ctrl.instances
    sh.settings["master_db"] = -6.0                         # comandi dal vivo: non entrano nella cronologia
    sh.dirty = True
    w._history_flush()
    n = len(h.steps)
    w.act_undo.trigger()
    assert [x.id for x in sh.main.cues] == [c.id], [x.name for x in sh.main.cues]
    assert sh.settings["master_db"] == -6.0
    if playing:
        assert a.id in w.ctrl.instances                     # annullare non ferma le cue in corso
    w.act_undo.trigger()
    assert sh.main.cues[0].name == "", sh.main.cues[0].name
    assert w.inspector.cue is None or w.inspector.cue in sh.main.cues
    w.act_redo.trigger()
    w.act_redo.trigger()
    assert [x.name for x in sh.main.cues] == ["Prima", ""] and len(h.steps) == n
    w.history_go(0)                                         # torna al punto di partenza
    assert sh.main.cues == [] and h.can_redo()
    w.history_go(n - 1)
    assert len(sh.main.cues) == 2
    # una nuova modifica dopo un annulla cancella i passi «ripeti»
    w.act_undo.trigger()
    sh.main.cues[0].notes = "nota"
    sh.dirty = True
    w._history_flush()
    assert not h.can_redo() and len(h.steps) == n
    w.ctrl.stop_all(0)
    run(0.2)
    # PANEL creato e annullato: sparisce anche il tab
    w.add_panel()
    w._history_flush()
    assert len(sh.lists) == 2
    w.undo()
    assert len(sh.lists) == 1 and sh.view == 0
    # versioni
    orig_text = QInputDialog.getText
    QInputDialog.getText = staticmethod(lambda *a, **k: ("Tournée", True))
    try:
        v = w.new_version()                                 # copia della versione attiva e passa a quella
    finally:
        QInputDialog.getText = orig_text
    assert v is not None and sh.active_version == v.id and len(sh.versions) == 2
    assert "Tournée" in w.windowTitle() and "Tournée" in w.version_btn.text()
    first = sh.versions[0]
    sh.main.cues[0].name = "Solo in tournée"
    sh.active.notes = "Teatro piccolo: niente video"
    sh.dirty = True
    w._history_flush()
    assert first.lists[0].cues[0].name == "Prima"           # l'altra versione non cambia
    w.versions_dialog()
    run(0.1)
    d = w._ver_dialog
    d.list.setCurrentRow(0)
    run(0.05)
    assert tr("{0} cue diverse", 1) in d.meta.text(), d.meta.text()
    d.notes.setPlainText("Versione per i teatri grandi")
    w._history_flush()
    assert first.notes == "Versione per i teatri grandi"
    w.switch_version(first.id)
    assert sh.main.cues[0].name == "Prima" and sh.active is first
    w.undo()                                                # il cambio di versione si annulla
    assert sh.active.name == "Tournée" and sh.main.cues[0].name == "Solo in tournée"
    w.redo()
    assert sh.active is first
    d.close()
    # salvataggio e riapertura con le versioni e le annotazioni
    path = os.path.join(TMP, "versioni.cueshow")
    sh.path = path
    assert w.save()
    _app_settings().remove("last_show")   # le finestre aperte dopo non devono riaprirlo
    assert not sh.dirty
    data = json.load(open(path, encoding="utf-8"))
    assert data["active_version"] == first.id and len(data["versions"]) == 2
    assert [x.get("name") for x in data["cues"]] == ["Prima"]          # le versioni precedenti aprono l'attiva
    back = Show.load(path)
    tour = next(x for x in back.versions if x.name == "Tournée")
    assert tour.notes == "Teatro piccolo: niente video" and tour.lists[0].cues[0].name == "Solo in tournée"
    assert back.active.notes == "Versione per i teatri grandi"
    # dopo il salvataggio: annulla → modificato, ripeti → di nuovo come il file salvato
    w.undo()
    assert sh.dirty
    w.redo()
    assert not sh.dirty
    # cronologia dalla finestra e versione creata da un passo vecchio
    w.history_dialog()
    run(0.1)
    hd = w._hist_dialog
    assert hd.list.count() == len(h.steps)
    QInputDialog.getText = staticmethod(lambda *a, **k: ("Dal passo 1", True))
    try:
        w.history_to_version(1)
    finally:
        QInputDialog.getText = orig_text
    newv = sh.versions[-1]
    assert newv.name == "Dal passo 1" and sh.active is first
    assert [x.name for x in newv.lists[0].cues] == [""], [x.name for x in newv.lists[0].cues]
    hd.close()
    # show di una versione precedente (senza versioni): una sola versione
    old = Show.from_data({"cues": [Cue("memo", name="x").to_dict()]}, None)
    assert len(old.versions) == 1 and old.main.cues[0].name == "x"
    # i passi più vecchi si perdono oltre il limite
    assert len(h.steps) <= MAX_STEPS


def t_notice_and_addresses():
    """Avviso iniziale in tutte le lingue (con l'autore) e indirizzi di tutte le interfacce per il web."""
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QDialog, QLabel
    from cuevivo.ui_disclaimer import AUTHOR, NOTICE, DisclaimerDialog
    from cuevivo.webserver import local_addresses, local_interfaces
    d = DisclaimerDialog("en", "1.2.3")
    text = " ".join(lab.text() for lab in d.findChildren(QLabel))
    assert AUTHOR == "Designed by Diego Fantoma" and AUTHOR in text and "1.2.3" in text
    for code, _name, title, _body, ok, quit_ in NOTICE:
        assert d.findChild(QLabel, f"notice_{code}") is not None and title in text, code
        assert ok in d.ok_btn.text() and quit_ in d.quit_btn.text()
    assert d.ok_btn.text().startswith("I understand")             # prima la lingua dell'interfaccia
    QTimer.singleShot(50, d.ok_btn.click)
    assert d.exec() == QDialog.Accepted
    d2 = DisclaimerDialog("sl")
    QTimer.singleShot(50, d2.quit_btn.click)
    assert d2.exec() == QDialog.Rejected
    ifs = local_interfaces()
    assert all(not ip.startswith("127.") for ip, _n in ifs)
    assert local_addresses() == ([ip for ip, _n in ifs] or ["127.0.0.1"])
    # impostazioni: tutte le interfacce nella tendina, le altre sotto il QR code
    import cuevivo.webserver as ws
    from cuevivo.ui_dialogs import SettingsDialog
    from cuevivo.model import DEFAULT_SETTINGS
    import copy
    orig = ws.local_interfaces
    ws.local_interfaces = lambda: [("192.168.1.20", "eth0"), ("10.0.0.5", "wlan0")]
    try:
        sd = SettingsDialog(copy.deepcopy(DEFAULT_SETTINGS), lambda *a, **k: None, None)
    finally:
        ws.local_interfaces = orig
    items = [sd.web_ip.itemData(i) for i in range(sd.web_ip.count())]
    assert items == ["192.168.1.20", "10.0.0.5", "127.0.0.1"], items
    assert "wlan0" in sd.web_ip.itemText(1)
    assert sd.web_address(False) == "http://192.168.1.20:8080/"
    assert "http://10.0.0.5:8080/" in sd.web_url.text(), sd.web_url.text()
    sd.web_ip.setCurrentIndex(1)
    assert sd.web_address(False) == "http://10.0.0.5:8080/" and "http://192.168.1.20:8080/" in sd.web_url.text()
    sd.deleteLater()


def t_inspector_layout(w):
    """Ispettore: tab Base/Trigger/Tempi e loop/Audio/Video, preset audio+video insieme, «Solo trigger»,
    file modificabile, dimensione e zoom della vista del crop."""
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtWidgets import QDoubleSpinBox, QInputDialog, QLineEdit
    from cuevivo.i18n import tr
    from cuevivo.inspector.presets import CuePresetBar
    from cuevivo.ui_cuelist import C_PLAYHEAD
    sh = Show()
    sh.settings["output_fullscreen"] = False
    vid = make_video("insp.mp4", sec=3)
    a = Cue("audio", number="1", name="A", file=tone("insp.wav", sec=3))
    t = Cue("audio", number="2", name="Solo T", file=tone("insp2.wav", sec=3), trigger="trigger")
    b = Cue("memo", number="3", name="B")
    v = Cue("video", number="4", name="V", file=vid)
    sh.main.cues[:] = [a, t, b, v]
    w._set_show(sh)
    wait_until(lambda: w.loader.get_info(vid) is not None and w.loader.get_info(a.file) is not None, 10)
    ins = w.inspector
    tabs = lambda: [ins.tabs.tabText(i) for i in range(ins.tabs.count())]
    ins.set_cue(v)
    run(0.3)
    assert tabs() == [tr("Base"), tr("Trigger"), tr("Tempi e loop"), tr("Audio"), tr("Effetti"), tr("Video / Immagine"),
                      tr("Maschera")], tabs()
    assert isinstance(ins.tabs.cornerWidget(Qt.TopRightCorner), CuePresetBar)
    ins.set_cue(b)
    assert tabs() == [tr("Base"), tr("Trigger")] and ins.tabs.cornerWidget(Qt.TopRightCorner) is None
    # l'ultima scheda scelta si ricorda: anche passando per una cue che non ce l'ha, e al riavvio
    ins.set_cue(v)
    ins.tabs.setCurrentIndex(3)                                # Audio
    ins.set_cue(b)
    assert ins.tabs.currentIndex() == 0
    ins.set_cue(v)
    assert ins.tabs.tabText(ins.tabs.currentIndex()) == tr("Audio")
    assert _app_settings().value("inspector_tab") == "Audio"
    ins.tabs.setCurrentIndex(0)
    ins.set_cue(b)
    # «Solo trigger»: «T» nella prima colonna, il GO la salta
    assert w.model.data(w.model.index(1, C_PLAYHEAD)) == "T"
    w.ctrl.set_playhead(0)
    w.go()
    run(0.2)
    assert a.id in w.ctrl.instances and t.id not in w.ctrl.instances
    assert w.ctrl.playhead == 3, w.ctrl.playhead              # dopo «A» il Memo «B» si salta: tocca a «V»
    w.ctrl.set_playhead(1)                                     # in standby la «Solo trigger»: GO avvia «V»
    w.go()
    run(0.2)
    assert t.id not in w.ctrl.instances and v.id in w.ctrl.instances and w.ctrl.playhead == 4
    w.ctrl.trigger(t, cascade=True)                            # parte con un trigger
    run(0.2)
    assert t.id in w.ctrl.instances
    w.ctrl.stop_all(0)
    run(0.2)
    # preset unico: salva audio e video insieme, li applica insieme
    ins.set_cue(v)
    run(0.3)
    bar = ins.preset_bar
    v.level_db, v.scale = -6.0, 150.0
    QInputDialog.getText = staticmethod(lambda *a_, **k: ("scena", True))
    bar.save_new()
    assert v.preset_dict("audio")["scena"]["level_db"] == -6.0 and v.preset_dict("visual")["scena"]["scale"] == 150.0
    v.level_db, v.scale = 0.0, 100.0
    bar.combo.setCurrentText("scena")
    bar.apply()
    assert v.level_db == -6.0 and v.scale == 150.0
    QInputDialog.getText = staticmethod(lambda *a_, **k: ("scena 2", True))
    v.preset_points = [{"t": 1.0, "kind": "visual", "preset": "scena"}]
    bar.rename()
    assert "scena 2" in v.preset_dict("audio") and "scena 2" in v.preset_dict("visual")
    assert v.preset_points[0]["preset"] == "scena 2"
    # dimensione nel tab Video / Immagine
    from PySide6.QtWidgets import QSlider
    ins.tabs.setCurrentIndex(ins._tab_keys.index("Video / Immagine"))
    run(0.3)
    sl = [x for x in ins.findChildren(QSlider) if x.isVisible() and x.maximum() == 400][0]
    sl.setValue(200)
    assert v.scale == 200.0
    v.scale_x = 150.0                                          # deformazione: larghezza al 150%
    from cuevivo.video_output import layer_geometry
    class _L:
        cue = v
        fit = v.fit
    class _I:
        width = staticmethod(lambda: 640)
        height = staticmethod(lambda: 360)
    dst = layer_geometry(_L, _I, 1920, 1080, (1920, 1080))[1]
    assert abs(dst.width() / dst.height() - 16 / 9 * 1.5) < 0.01, dst
    v.scale_x = 100.0
    # vista «Sorgente · crop»: rotella = dimensione; quadratini = dimensione, Ctrl = crop, Maiusc = simmetrico
    from PySide6.QtCore import QEvent
    from PySide6.QtGui import QMouseEvent, QWheelEvent
    from PySide6.QtCore import QPoint
    cv = ins.crop_panel.view
    v.scale, v.off_x, v.off_y = 100.0, 0, 0
    v.preset_points = []
    run(0.2)

    def mouse(kind, pos, mods=Qt.NoModifier):
        t = {"press": QEvent.MouseButtonPress, "move": QEvent.MouseMove, "release": QEvent.MouseButtonRelease}[kind]
        btn = Qt.NoButton if kind == "move" else Qt.LeftButton
        ev = QMouseEvent(t, QPointF(pos), QPointF(cv.mapToGlobal(pos.toPoint())), btn,
                         Qt.LeftButton if kind != "release" else Qt.NoButton, mods)
        app.sendEvent(cv, ev)

    def drag(p0, p1, mods=Qt.NoModifier):
        mouse("press", p0, mods)
        mouse("move", QPointF((p0.x() + p1.x()) / 2, (p0.y() + p1.y()) / 2), mods)
        mouse("move", p1, mods)
        mouse("release", p1, mods)

    ev = QWheelEvent(QPointF(cv.width() / 2, cv.height() / 2), QPointF(0, 0), QPoint(0, 0), QPoint(0, 120),
                     Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False)
    app.sendEvent(cv, ev)
    assert v.scale > 100.0 and v.crop_l == 0, v.scale
    v.scale = 100.0
    cr = cv._crop_rect(cv._img_rect())
    right = QPointF(cr.right(), cr.center().y())
    before = cv._out_rect()
    drag(right, right + QPointF(cr.width() / 2, 0))            # lato destro: dimensione, sinistro fermo
    after = cv._out_rect()
    assert v.scale > 140 and v.crop_r == 0 and v.scale_x == 100.0, (v.scale, v.crop_r)
    assert abs(after.left() - before.left()) < 2 and v.off_x > 0, (before, after, v.off_x)
    v.scale, v.off_x = 100.0, 0
    run(0.05)
    cr = cv._crop_rect(cv._img_rect())
    right = QPointF(cr.right(), cr.center().y())
    drag(right, right + QPointF(cr.width() / 4, 0), Qt.ShiftModifier)    # simmetrico: centro fermo
    assert v.scale > 140 and v.off_x == 0, (v.scale, v.off_x)
    v.scale = 100.0
    ins.crop_panel.keep.setChecked(False)                      # deformazione: solo la larghezza
    run(0.05)
    cr = cv._crop_rect(cv._img_rect())
    right = QPointF(cr.right(), cr.center().y())
    drag(right, right + QPointF(cr.width() / 2, 0))
    assert v.scale == 100.0 and v.scale_x > 140 and v.scale_y == 100.0, (v.scale, v.scale_x, v.scale_y)
    ins.crop_panel.keep.setChecked(True)
    v.scale_x, v.off_x = 100.0, 0
    run(0.05)
    cr = cv._crop_rect(cv._img_rect())
    bottom = QPointF(cr.center().x(), cr.bottom())
    drag(bottom, bottom + QPointF(0, cr.height() / 2), Qt.AltModifier)    # Alt: proporzioni (solo l'altezza)
    assert v.scale == 100.0 and v.scale_y > 140 and v.scale_x == 100.0, (v.scale, v.scale_x, v.scale_y)
    ins.crop_panel.ratio_btn.click()                           # ⟲ Proporzioni
    assert v.scale_x == 100.0 and v.scale_y == 100.0
    v.off_y = 0
    run(0.05)
    cr = cv._crop_rect(cv._img_rect())
    left = QPointF(cr.left(), cr.center().y())
    drag(left, left + QPointF(cr.width() / 4, 0), Qt.ControlModifier)     # Ctrl: crop
    assert v.crop_l > 0 and v.crop_r == 0 and v.scale == 100.0, (v.crop_l, v.crop_r)
    v.crop_l = 0
    run(0.05)
    cr = cv._crop_rect(cv._img_rect())
    left = QPointF(cr.left(), cr.center().y())
    drag(left, left + QPointF(cr.width() / 4, 0), Qt.ControlModifier | Qt.ShiftModifier)   # crop simmetrico
    assert v.crop_l > 0 and abs(v.crop_l - v.crop_r) <= 1, (v.crop_l, v.crop_r)
    v.crop_l = v.crop_r = 0
    # «Tempi e loop»: grafico basso, miniature del video sotto la forma d'onda, conservate su disco
    import cuevivo.media as md
    ins.tabs.setCurrentIndex(2)
    run(0.2)
    assert ins.timeline.height() == 114
    assert wait_until(lambda: (w.loader.thumbs.get(vid) or (0, 0, 0, False))[3], 30), "miniature esatte non create"
    run(0.2)
    assert ins.timeline.thumbs is not None and ins.timeline.thumbs[1] == md.thumb_count(3.0)
    # video: niente timeline dei keyframe nella scheda; fade e opacità si trascinano sulle miniature
    from cuevivo.ui_keyframes import KeyframeBar
    page = ins.tabs.widget(2)
    assert not [k for k in page.findChildren(KeyframeBar) if k.isVisible()], "timeline dei keyframe ancora visibile"
    tl = ins.timeline
    v.start = v.end = 0.0
    v.fade_in = v.fade_out = 0.0
    v.opacity = 1.0
    tl.zoom_all()
    tl.update()
    xs, xfi, xfo, xe, y = tl._env_points()
    assert tl._hit(QPointF(xfi, y)) == ("fade_in",)
    tl.drag = ("fade_in",)
    tl.mouseMoveEvent(QMouseEvent(QEvent.MouseMove, QPointF(tl.t2x(1.0), y), QPointF(0, 0), Qt.NoButton,
                                  Qt.LeftButton, Qt.NoModifier))
    tl.drag = None
    assert abs(v.fade_in - 1.0) < 0.05, v.fade_in
    xs, xfi, xfo, xe, y = tl._env_points()
    mid = QPointF((xfi + xfo) / 2, y)
    assert tl._hit(mid) == ("opacity",), tl._hit(mid)
    r = tl._plot()
    tl.drag = ("opacity",)
    tl.mouseMoveEvent(QMouseEvent(QEvent.MouseMove, QPointF(mid.x(), r.top() + r.height() / 2), QPointF(0, 0),
                                  Qt.NoButton, Qt.LeftButton, Qt.NoModifier))
    tl.drag = None
    assert abs(v.opacity - 0.5) < 0.03, v.opacity
    v.fade_in, v.opacity = 0.0, 1.0
    # video: il doppio clic aggiunge punti di opacità (anche sulla linea arancione), come i punti di volume
    assert tl.point_mode == "opacity"
    r = tl._plot()
    tl.mouseDoubleClickEvent(QMouseEvent(QEvent.MouseButtonDblClick, QPointF(tl.t2x(0.8), r.top() + r.height() * 0.6),
                                         QPointF(0, 0), Qt.LeftButton, Qt.LeftButton, Qt.NoModifier))
    tl.drag = None
    xs, xfi, xfo, xe, y = tl._env_points()
    tl.mouseDoubleClickEvent(QMouseEvent(QEvent.MouseButtonDblClick, QPointF((xfi + xfo) / 2, y), QPointF(0, 0),
                                         Qt.LeftButton, Qt.LeftButton, Qt.NoModifier))
    tl.drag = None
    assert len(v.op_curve) == 2 and v.curve == [], (v.op_curve, v.curve)
    v.op_curve = []
    # punti di opacità (come quelli di volume), scelti con «◐ Opacità»
    btn = [b for b in ins._pts_group.buttons() if b.property("mode") == "opacity"][0]
    btn.click()
    assert tl.point_mode == "opacity"
    r = tl._plot()
    tl._add_point(QPointF(tl.t2x(1.0), r.top() + r.height() * 0.75))
    tl.drag = None
    assert len(v.op_curve) == 1 and abs(v.op_curve[0][1] - 0.25) < 0.03 and v.curve == [], (v.op_curve, v.curve)
    assert tl._hit(QPointF(tl.t2x(1.0), tl.op2y(v.op_curve[0][1]))) == ("opoint", 0)
    from cuevivo.media import curve_arrays, curve_value
    assert abs(curve_value(curve_arrays(v.op_curve + [[2.0, 1.0]]), 1.5) - 0.625) < 0.01
    # la linea arancione segue la curva dei punti; l'anteprima del cursore usa la stessa opacità
    from cuevivo.engine import opacity_at
    v.op_curve = [[0.0, 0.2], [2.0, 0.8]]
    tl.update()
    assert tl._hit(QPointF((tl._env_points()[1] + tl._env_points()[2]) / 2, tl._env_points()[4])) != ("opacity",)
    assert abs(opacity_at(v, v, 1.0, 3.0) - 0.5) < 0.01
    v.fade_out = 1.0
    assert abs(opacity_at(v, v, 2.5, 3.0) - 0.8 * 0.5) < 0.01
    v.fade_out = 0.0
    # il campo «Opacità» della riga dei tempi mostra la curva al cursore; modificandolo si crea il punto
    page = ins.tabs.widget(2)
    ops = [x for x in page.findChildren(QDoubleSpinBox) if x.suffix() == " %" and x.maximum() == 100]
    assert len(ops) == 1, ops
    tl._move_cursor(tl.t2x(1.0))
    assert abs(ops[0].value() - 50.0) < 1.5, ops[0].value()
    tl._move_cursor(tl.t2x(1.5))
    ops[0].setValue(30.0)
    assert any(abs(t_ - tl.cursor_t) < 0.01 and abs(v_ - 0.3) < 0.001 for t_, v_ in v.op_curve), v.op_curve
    assert abs(v.opacity - 1.0) < 1e-6                         # il valore della cue non cambia
    v.op_curve = [[0.0, 0.3]]                                  # in riproduzione l'opacità segue la curva
    v.fade_in = 0.0
    w.ctrl.start_cue(v, cascade=False)
    assert wait_until(lambda: v.id in w.ctrl.instances and abs(w.ctrl.instances[v.id].layer.opacity - 0.3) < 0.02, 6), \
        getattr(w.ctrl.instances.get(v.id), "layer", None) and w.ctrl.instances[v.id].layer.opacity
    w.ctrl.stop_all(0)
    run(0.3)
    v.op_curve = []
    [b for b in ins._pts_group.buttons() if b.property("mode") == "volume"][0].click()
    # nella scheda Video / Immagine la timeline dei keyframe non si vede
    assert not ins.crop_panel.kbar.isVisible()
    cache = md._thumb_cache_path(vid, md.thumb_count(3.0))
    assert cache and os.path.isfile(cache)
    orig_ff = md.FFMPEG
    real_run = md.subprocess.run
    md.subprocess.run = lambda *a_, **k: (_ for _ in ()).throw(AssertionError("ffmpeg rilanciato"))
    try:
        assert md.make_thumbs(vid, 3.0)[1] == md.thumb_count(3.0)       # dalla cache, senza ffmpeg
    finally:
        md.subprocess.run = real_run
        md.FFMPEG = orig_ff
    # cue solo audio: stessa interfaccia (niente timeline dei keyframe), niente linea arancione: la linea rosa è
    # il volume con i fade, il volume della cue si regola con il fader della scheda Audio; marker, keyframe e
    # cursore sulla forma d'onda
    ins.set_cue(a)
    ins.tabs.setCurrentIndex(2)
    run(0.3)
    page = ins.tabs.widget(2)
    assert not [k for k in page.findChildren(KeyframeBar) if k.isVisible()]
    tl = ins.timeline
    tl.zoom_all()
    a.level_db, a.fade_in, a.fade_out, a.start, a.end = 0.0, 1.0, 0.5, 0.0, 0.0
    xs, xfi, xfo, xe, y = tl._env_points()
    mid = QPointF((xfi + xfo) / 2, tl._vol_y(tl.x2t((xfi + xfo) / 2)))
    assert tl._hit(mid) == ("seg", ()), tl._hit(mid)                # senza punti: il tratto è il volume della cue
    assert tl._hit(QPointF(xfi, tl._vol_y(tl.x2t(xfi)))) == ("fade_in",)   # i fade stanno sulla linea rosa
    a.fade_in = a.fade_out = 0.0
    ins.tabs.setCurrentIndex(ins._tab_keys.index("Audio"))
    run(0.2)
    # fader a sinistra della matrice: sposta in proporzione gli incroci accesi (−∞ e ritorno senza perdere
    # le proporzioni), alto quanto la matrice
    from PySide6.QtWidgets import QScrollArea, QSlider
    fader = [f_ for f_ in ins.findChildren(QSlider, "matrix_fader") if f_.isVisible()][-1]
    box = fader.parentWidget()
    sa = [x for x in ins.findChildren(QScrollArea) if x.isVisible() and x.height() == box.height()]
    assert sa and box.mapTo(ins, box.rect().topLeft()).x() < sa[0].mapTo(ins, sa[0].rect().topLeft()).x()
    a.matrix = [[0.0, -50.0]]                                       # file mono: una riga
    ins.refresh_fields()
    assert fader.value() == 0
    fader.setValue(-200)
    assert a.matrix == [[-20.0, -60.0]] and a.level_db == 0.0, a.matrix
    fader.setValue(0)
    assert a.matrix == [[0.0, -50.0]], a.matrix
    a.matrix = []
    ins.tabs.setCurrentIndex(2)
    run(0.1)
    m = tl.add_marker(1.0)
    assert a.markers == [m] and m["name"] == "M1"
    run(0.1)
    tl.repaint()
    hit = tl._hit(QPointF(tl.t2x(1.0), tl._plot().center().y()))
    assert hit == ("umark", 0), hit
    tl.drag = hit
    tl.mouseMoveEvent(QMouseEvent(QEvent.MouseMove, QPointF(tl.t2x(1.5), 40), QPointF(0, 0), Qt.NoButton,
                                  Qt.LeftButton, Qt.NoModifier))
    tl.mouseReleaseEvent(QMouseEvent(QEvent.MouseButtonRelease, QPointF(tl.t2x(1.5), 40), QPointF(0, 0),
                                     Qt.LeftButton, Qt.NoButton, Qt.NoModifier))
    assert abs(a.markers[0]["t"] - 1.5) < 0.05, a.markers
    a.preset_dict("audio")["piano"] = a.preset_values("audio")
    tl.add_keyframe("audio", 2.0, "piano")
    assert any(p_.get("preset") == "piano" and abs(p_["t"] - 2.0) < 0.01 for p_ in a.preset_points), a.preset_points
    # clic (senza trascinare) = cursore, che arriva anche alla timeline dei keyframe nascosta
    px = tl.t2x(2.0)
    tl.mousePressEvent(QMouseEvent(QEvent.MouseButtonPress, QPointF(px, tl._plot().bottom() - 3), QPointF(0, 0),
                                   Qt.LeftButton, Qt.LeftButton, Qt.NoModifier))
    tl.mouseReleaseEvent(QMouseEvent(QEvent.MouseButtonRelease, QPointF(px, tl._plot().bottom() - 3), QPointF(0, 0),
                                     Qt.LeftButton, Qt.NoButton, Qt.NoModifier))
    assert abs(ins.audio_kbar.cue_time() - 2.0) < 0.15, ins.audio_kbar.cue_time()
    # trascinando, il cursore segue il mouse
    y0 = tl._plot().bottom() - 3
    tl.mousePressEvent(QMouseEvent(QEvent.MouseButtonPress, QPointF(tl.t2x(0.5), y0), QPointF(0, 0),
                                   Qt.LeftButton, Qt.LeftButton, Qt.NoModifier))
    tl.mouseMoveEvent(QMouseEvent(QEvent.MouseMove, QPointF(tl.t2x(1.2), y0), QPointF(0, 0), Qt.NoButton,
                                  Qt.LeftButton, Qt.NoModifier))
    assert abs(tl.cursor_t - 1.2) < 0.05 and abs(ins.audio_kbar.cue_time() - 1.2) < 0.15, tl.cursor_t
    tl.mouseReleaseEvent(QMouseEvent(QEvent.MouseButtonRelease, QPointF(tl.t2x(1.2), y0), QPointF(0, 0),
                                     Qt.LeftButton, Qt.NoButton, Qt.NoModifier))
    # snap: trascinando un punto di volume vicino a un marker si aggancia al suo tempo
    tl.set_snap(True)
    saved_markers = a.markers
    a.markers = [{"t": 1.0, "name": "S"}]
    a.curve = [[0.5, 0.0]]
    tl.update()
    run(0.05)
    tl.drag = ("point", 0)
    tl.mouseMoveEvent(QMouseEvent(QEvent.MouseMove, QPointF(tl.t2x(1.0) + 3, tl.db2y(-3)), QPointF(0, 0),
                                  Qt.NoButton, Qt.LeftButton, Qt.NoModifier))
    tl.drag = None
    assert abs(a.curve[0][0] - 1.0) < 1e-6, a.curve
    tl.drag = ("point", 0)
    tl.mouseMoveEvent(QMouseEvent(QEvent.MouseMove, QPointF(tl.t2x(1.0) + 3, tl.db2y(-3)), QPointF(0, 0),
                                  Qt.NoButton, Qt.LeftButton, Qt.AltModifier))           # Alt: niente snap
    tl.drag = None
    assert abs(a.curve[0][0] - 1.0) > 1e-4, a.curve
    a.markers, a.curve = saved_markers, []
    ins.markers_panel.reload()
    run(0.1)
    # fade delle azioni: dopo / prima del marker, dal precedente, fino al successivo (o IN / OUT)
    from cuevivo.markers import marker_window
    ms_ = [{"t": 1.0, "action": "preset", "fade": 0.4}, {"t": 2.0, "action": "stop"}]
    assert marker_window(ms_, ms_[0], 0.0, 3.0) == (1.0, 0.4)
    ms_[0]["fade_mode"] = "before"
    assert marker_window(ms_, ms_[0], 0.0, 3.0) == (0.6, 0.4)
    ms_[0]["fade_mode"] = "prev"
    assert marker_window(ms_, ms_[0], 0.25, 3.0) == (0.25, 0.75)      # nessun marker prima: dall'IN
    ms_[0]["fade_mode"] = "next"
    assert marker_window(ms_, ms_[0], 0.0, 3.0) == (1.0, 1.0)
    ms_[1]["fade_mode"] = "next"
    assert marker_window(ms_, ms_[1], 0.0, 3.0) == (2.0, 1.0)         # nessun marker dopo: fino all'OUT
    # campo «Volume»: con la curva mostra livello + curva al cursore e crea il punto al cursore
    page = ins.tabs.widget(2)
    vols = [x for x in page.findChildren(QDoubleSpinBox) if x.suffix() == " dB" and x.minimum() < -50]
    a.curve = [[0.0, -6.0], [2.0, 0.0]]
    a.level_db = -3.0
    tl.update()
    tl._move_cursor(tl.t2x(1.0))
    vol = [x for x in vols if x.isVisible()][0]
    assert abs(vol.value() + 6.0) < 0.3, vol.value()
    vol.setValue(-10.0)
    assert any(abs(t_ - tl.cursor_t) < 0.01 and abs(d_ + 7.0) < 0.05 for t_, d_ in a.curve), a.curve
    assert a.level_db == -3.0
    a.curve, a.level_db = [], 0.0
    sh2 = Show.from_data(sh.to_data(None), None)
    assert sh2.by_id(a.id).markers[0]["name"] == "M1"         # i marker si salvano con lo show
    # tabella dei marker sotto la riga di IN/OUT/fade/loop: nome, tempo, note, azione
    from cuevivo.ui_markers import MarkersPanel
    from PySide6.QtWidgets import QComboBox, QDoubleSpinBox
    mp = ins.markers_panel
    assert isinstance(mp, MarkersPanel) and len(mp._rows) == 1
    names = [x for x in mp.findChildren(QLineEdit) if x.isVisible() and x.text() == "M1"]
    assert names, "nome del marker non modificabile"
    names[0].setText("Tuono")
    names[0].editingFinished.emit()
    assert a.markers[0]["name"] == "Tuono"
    from cuevivo.ui_markers import TimeSpin
    spins = [x for x in mp.findChildren(TimeSpin) if x.isVisible()]
    spins[0].setValue(0.4)                                     # colonna del tempo (minuti:secondi)
    assert spins[0].text() == "00:00.40"
    assert abs(a.markers[0]["t"] - 0.4) < 1e-6
    combos = [x for x in mp.findChildren(QComboBox) if x.isVisible() and x.findData("cue") >= 0]
    combos[0].setCurrentIndex(combos[0].findData("cue"))
    assert a.markers[0]["action"] == "cue"
    # in riproduzione: «Call Cue» al marker avvia l'altra cue, «Recall Preset» porta la cue al preset
    a.markers[0]["target"] = t.id
    a.markers.append({"t": 0.6, "name": "P", "action": "preset", "preset": "piano", "fade": 0.0})
    a.markers.append({"t": 1.6, "name": "S", "action": "stop", "target": "", "fade": 0.6,
                      "fade_mode": "before"})                   # Stop Cue con fade che finisce sul marker
    a.preset_dict("audio")["piano"] = dict(a.preset_values("audio"), level_db=-20.0)
    a.preset_points = []
    w.ctrl.start_cue(a, cascade=False)
    assert wait_until(lambda: t.id in w.ctrl.instances, 3), "Call Cue non eseguita"
    inst = w.ctrl.instances.get(a.id)
    assert wait_until(lambda: inst._aud_override is not None, 3), "Recall Preset non eseguito"
    assert wait_until(lambda: a.id not in w.ctrl.instances, 4), "Stop Cue non eseguito"
    assert t.id in w.ctrl.instances                            # lo stop riguarda solo questa cue
    w.ctrl.stop_all(0)
    run(0.2)
    a.markers, a.preset_points, a.level_db = [], [], 0.0
    a.presets = {"audio": {}, "visual": {}}
    # percorso del file modificabile nel tab Base (IN/OUT restano)
    ins.set_cue(a)
    ins.tabs.setCurrentIndex(0)
    run(0.2)
    a.start = 0.5
    le = ins.file_edit
    assert isinstance(le, QLineEdit) and le.text() == a.file
    le.setText(t.file)
    le.editingFinished.emit()
    run(0.2)
    assert a.file == t.file and a.start == 0.5
    sh.dirty = False


def t_languages():
    """File di lingua: completi, con gli stessi segnaposto {0}… dell'italiano; cambio di lingua e ritorno."""
    import importlib.util
    import cuevivo.i18n as i18n
    spec = importlib.util.spec_from_file_location("lang_update", os.path.join(ROOT, "tools", "lang_update.py"))
    lu = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(lu)
    src = lu.source_strings()
    langs = i18n.available()
    assert {"it", "en", "sl"} <= set(langs), langs
    for code in ("en", "sl"):
        cat = i18n.load(code)
        missing = [k for k in src if k not in cat]
        assert not missing, (code, len(missing), missing[:5])
        wrong = [k for k in src if lu.placeholders(k) != lu.placeholders(cat[k])]
        assert not wrong, (code, wrong[:5])
    try:
        assert i18n.set_language("en") == "en"
        assert i18n.tr("Pagina {0}", 2) == "Page 2"
        assert i18n.tr("testo che non esiste") == "testo che non esiste"
        assert i18n.set_language("sl") == "sl" and i18n.tr("Salva") == "Shrani"
        assert i18n.set_language("xx") == "it"
    finally:
        i18n.set_language("it")
    assert i18n.tr("Pagina {0}", 2) == "Pagina 2"


def t_wav_without_ffmpeg():
    """I WAV si leggono anche se ffprobe/ffmpeg non rispondono (lettura diretta del file)."""
    import cuevivo.media as media
    path = tone("noff.wav", sec=1, freq=440)
    ref = media.decode_audio(path, channels=1)
    old = media.FFPROBE, media.FFMPEG
    media.FFPROBE = media.FFMPEG = os.path.join(TMP, "manca-ffmpeg")
    try:
        info = media.probe(path)
        assert info["has_audio"] and info["channels"] == 1 and abs(info["duration"] - 1.0) < 0.01, info
        a = media.decode_audio(path, channels=1)
        assert a.shape == ref.shape and int(np.abs(a.astype(int) - ref.astype(int)).max()) <= 1
        assert "manca-ffmpeg" in media.LAST_PROBE_ERROR or "FileNotFound" in media.LAST_PROBE_ERROR, \
            media.LAST_PROBE_ERROR
    finally:
        media.FFPROBE, media.FFMPEG = old
        media.LAST_PROBE_ERROR = ""


def t_ducking(w):
    """Ducking: gate/attacco/rilascio, riduzione della cue e del gruppo, Master ducking, finestra, icona."""
    from cuevivo.ducking import Ducker, duck_settings
    from cuevivo.ui_duckicon import duck_state
    d = Ducker()
    d.cfg = duck_settings({"ducking": {"threshold_db": -30, "attack_ms": 100, "hold_ms": 200,
                                         "release_ms": 500}})
    d.feed(0.5, 4800)                       # 100 ms sopra soglia: riduzione piena
    assert d.gate and abs(d.env - 1.0) < 1e-6, d.env
    d.feed(0.0, 4800)                       # 100 ms di silenzio: ancora in hold
    assert not d.gate and d.env == 1.0, d.env
    d.feed(0.0, 9600)                       # finito l'hold (200 ms), 100 ms di rilascio: 80%
    assert abs(d.env - 0.8) < 1e-6, d.env
    d.feed(0.01, 48000)                     # −40 dB: sotto soglia
    assert not d.gate and d.env == 0.0

    class FakeStream:
        def stop(self):
            pass

        def close(self):
            pass
    sh = Show()
    sh.settings["output_fullscreen"] = False
    w._set_show(sh)
    run(0.2)
    duck = w.audio.duck
    duck.open = lambda: False               # niente schede in ingresso nei test: ascolto simulato
    w.set_ducking({"enabled": True, "threshold_db": -30, "attack_ms": 0, "hold_ms": 0, "release_ms": 0})
    duck.stream = FakeStream()
    msgs = []
    w.ctrl.message.connect(msgs.append)
    # tono lungo: sui Mac di GitHub i tempi si allungano e la cue non deve finire durante la prova
    c = Cue("audio", number="1", file=tone("duck.wav", sec=30, freq=500), duck_db=20.0)
    g = Cue("group", number="2", group_mode="all", duck_db=12.0)
    m = Cue("audio", number="3", file=c.file, group=g.id)
    sh.main.cues[:] = [c, g, m]
    w.ctrl.trigger(c, cascade=False)

    def vmeter():
        i = w.ctrl.instances.get(c.id)
        return float(i.voice.meter.max()) if i is not None and i.voice is not None else -1.0
    import cuevivo.media as media
    if not wait_until(lambda: vmeter() > 0.02, 15):
        raise AssertionError((vmeter(), msgs, duck.error, w.audio.status, os.path.getsize(c.file),
                              media.probe(c.file), media.FFMPEG, media.FFPROBE, media.LAST_PROBE_ERROR))
    if media.LAST_PROBE_ERROR:
        print("AVVISO (diagnostica): " + media.LAST_PROBE_ERROR)
    run(0.3)
    inst = w.ctrl.instances[c.id]
    m0 = vmeter()
    assert duck_state(inst, w.ctrl) == "on"
    duck.feed(0.5, 256)                     # parla il microfono (attacco 0: riduzione subito piena)
    assert wait_until(lambda: 0.07 < vmeter() / m0 < 0.14, 10), (m0, vmeter())   # −20 dB
    assert duck_state(inst, w.ctrl) == "duck"
    duck.feed(0.0, 256)
    assert wait_until(lambda: abs(vmeter() / m0 - 1) < 0.1, 10), (m0, vmeter())
    assert duck_state(inst, w.ctrl) == "on"
    w.ctrl.trigger(m, cascade=False)
    wait_until(lambda: m.id in w.ctrl.instances)
    assert w.ctrl.instances[m.id].duck_db == 12.0          # ereditato dal gruppo
    w.ctrl.stop_cue(m.id, 0)
    # Master ducking col tasto Duck
    c.duck_db = 0.0

    def out_level():
        return max((float(o.meter.max()) for o in w.audio.outputs.values() if len(o.meter)), default=0.0)
    run(0.4)
    wait_until(lambda: abs(vmeter() / m0 - 1) < 0.1, 10)
    o0 = out_level()
    w.set_ducking(dict(duck_settings(sh.settings), master_db=6.0))
    w.duck_btn.setChecked(True)
    assert duck.master_active and duck_settings(sh.settings)["master_on"]
    duck.feed(0.5, 256)
    w._update_duck_btn()
    assert w._duck_look == "red"
    assert wait_until(lambda: 0.42 < out_level() / o0 < 0.6, 10), (o0, out_level())  # −6 dB
    duck.feed(0.0, 256)
    w.duck_btn.setChecked(False)
    # DIM: master fisso a −6 dB, anche senza microfono; da OSC e da MIDI
    assert wait_until(lambda: abs(out_level() / o0 - 1) < 0.1, 10), (o0, out_level())
    w.dim_btn.click()
    assert duck_settings(sh.settings)["dim_on"] and duck.dim_active and w._dim_look == "on"
    assert wait_until(lambda: 0.42 < out_level() / o0 < 0.6, 10), (o0, out_level())
    duck.feed(0.5, 256)                     # Duck spento: il microfono non cambia nulla
    run(0.2)
    assert 0.42 < out_level() / o0 < 0.6, (o0, out_level())
    duck.feed(0.0, 256)
    w._osc_message("/dim", [0])
    assert not w.dim_btn.isChecked() and not duck_settings(sh.settings)["dim_on"]
    assert wait_until(lambda: abs(out_level() / o0 - 1) < 0.1, 10), (o0, out_level())
    w._osc_message("/dim", [])
    assert w.dim_btn.isChecked()
    sh.settings["midi_map"]["dim"] = "note 1 60"
    w._midi_message("note 1 60")
    assert not w.dim_btn.isChecked() and not duck.dim_active
    w._osc_message("/duck", [1])
    assert w.duck_btn.isChecked()
    w._osc_message("/duck", [0])
    assert not w.duck_btn.isChecked()
    # finestra: le modifiche valgono subito, «Annulla» le toglie
    w.ducking_dialog()
    dlg = w._duck_dlg
    assert duck.monitor
    dlg.thr.setValue(-20)
    assert duck_settings(sh.settings)["threshold_db"] == -20
    dlg.reject()
    assert duck_settings(sh.settings)["threshold_db"] == -30 and not duck.monitor
    w.ctrl.stop_all(0)
    w.set_ducking({"enabled": False})
    assert duck.stream is None
    run(0.2)


def t_pfl_buttons(w):
    """Pulsante PFL: colonna della lista e pulsante nella casella del GRID (non avvia la cue)."""
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest
    from cuevivo.ui_cuelist import C_PFL
    sh = Show()
    sh.settings["output_fullscreen"] = False
    w._set_show(sh)
    w._apply_settings()
    run(0.1)
    assert w.table.isColumnHidden(C_PFL)               # preascolto non configurato: niente colonna
    sh.settings["preview"] = {"enabled": True}
    w._apply_settings()
    a = Cue("audio", number="1", file=tone("pflb.wav", sec=4))
    m = Cue("memo", number="2")
    sh.main.cues[:] = [a, m]
    w.model.beginResetModel()
    w.model.endResetModel()
    run(0.1)
    assert not w.table.isColumnHidden(C_PFL)
    w.ctrl.set_playhead(1)

    def click_pfl(row):
        w.table.scrollTo(w.model.index(row, C_PFL))
        run(0.05)
        r = w.table.visualRect(w.model.index(row, C_PFL))
        QTest.mouseClick(w.table.viewport(), Qt.LeftButton, Qt.NoModifier, r.center())
        run(0.05)
    click_pfl(0)
    assert a.pfl, (w.table.visualRect(w.model.index(0, C_PFL)), w.table.viewport().size(), w.show_data.current.name)
    assert w.ctrl.playhead == 1, w.ctrl.playhead       # acceso, il playhead non si sposta
    click_pfl(1)
    assert not getattr(m, "pfl", False)                 # i memo non hanno PFL
    click_pfl(0)
    assert not a.pfl
    # GRID: il pulsante dentro la casella
    w.add_panel("grid")
    run(0.2)
    lst = w.show_data.current
    w.grid_add_files([tone("pflg.wav", sec=4)], [0, 0, 0])
    run(0.2)
    gc = lst.cues[0]
    w.grid.canvas.update()
    run(0.1)
    hit = w.grid.canvas.pfl_hits.get(gc.id)
    assert hit is not None, w.grid.canvas.pfl_hits
    QTest.mouseClick(w.grid.canvas, Qt.LeftButton, Qt.NoModifier, hit.center().toPoint())
    run(0.2)
    assert gc.pfl and gc.id not in w.ctrl.instances      # PFL acceso, la cue non è partita
    r = w.grid.canvas.cell_rect(0, 0)
    # in basso a sinistra: fuori dal pulsante PFL anche se la casella è bassa (finestra piccola)
    QTest.mouseClick(w.grid.canvas, Qt.LeftButton, Qt.NoModifier, QPoint(int(r.left() + 10), int(r.bottom() - 5)))
    wait_until(lambda: gc.id in w.ctrl.instances)
    assert gc.id in w.ctrl.instances and w.ctrl.instances[gc.id].pfl   # il resto della casella la avvia
    w.ctrl.stop_all(0)
    run(0.2)


def t_preview_and_mixer_duck(w):
    """Preascolto (cue e gruppi, fuori dal master, col suo volume) e fader del mixer agganciati al ducking."""
    from cuevivo.model import db_to_lin
    sh = Show()
    sh.settings["output_fullscreen"] = False
    sh.settings["preview"] = {"enabled": True, "device": "", "ch_l": 1, "ch_r": 2, "db": 0.0}
    w._set_show(sh)
    w._apply_settings()
    run(0.2)
    assert w.pfl_box.isVisibleTo(w)
    f = tone("pfl.wav", sec=6, freq=600)
    c = Cue("audio", number="1", file=f, pfl=True)
    g = Cue("group", number="2", group_mode="all", pfl=True)
    m = Cue("audio", number="3", file=f, group=g.id)
    sh.main.cues[:] = [c, g, m]

    def out_level():
        return max((float(o.meter.max()) for o in w.audio.outputs.values() if len(o.meter)), default=0.0)
    w.master_slider.setValue(-600)          # master a −60 dB: il preascolto non ne risente
    w.ctrl.trigger(c, cascade=False)
    wait_until(lambda: c.id in w.ctrl.instances and w.ctrl.instances[c.id].voice is not None
               and out_level() > 0.1)
    inst = w.ctrl.instances[c.id]
    assert inst.pfl and inst.voice.pfl
    run(0.3)
    lv = out_level()
    assert lv > 0.1, lv
    w.pfl_slider.setValue(-200)             # volume del preascolto −20 dB
    run(0.4)
    assert 0.07 < out_level() / lv < 0.14, (lv, out_level())
    assert abs(w.audio.preview_gain - db_to_lin(-20)) < 1e-6
    c.pfl = False                            # tolto dal vivo: torna sulle uscite, col master a −60 dB
    run(0.4)
    assert not inst.voice.pfl and out_level() < 0.01, out_level()
    w.ctrl.trigger(m, cascade=False)
    wait_until(lambda: m.id in w.ctrl.instances)
    assert w.ctrl.instances[m.id].pfl          # preascolto ereditato dal gruppo
    w.ctrl.stop_all(0)
    w.master_slider.setValue(0)
    w.pfl_slider.setValue(0)
    run(0.2)

    # Mixer: fader agganciati alla curva del ducking
    class FakeMixers:
        mixers = [{"id": "mx", "name": "Banco"}]

        def __init__(self):
            self.sent = []

        def find(self, mid):
            return self.mixers[0] if mid == "mx" else None

        def fader(self, mid, kind, n, db, fade=0.0, report=True):
            self.sent.append((kind, n, db))

        def __getattr__(self, k):
            return lambda *a, **kw: None
    old_mm = w.ctrl.mixers
    fm = w.ctrl.mixers = FakeMixers()
    duck = w.audio.duck

    class FakeStream:
        def stop(self):
            pass

        def close(self):
            pass
    duck.open = lambda: setattr(duck, "stream", FakeStream()) or True
    w.set_ducking({"enabled": False, "attack_ms": 0, "hold_ms": 0, "release_ms": 0, "threshold_db": -30})
    mc = Cue("mixer", number="9", mix_target="mx", mix_action="duck", mix_kind="ch", mix_channels="1-2",
             mix_level=-5.0, mix_duck_db=15.0)
    sh.main.cues.append(mc)
    try:
        w.ctrl.trigger(mc, cascade=False)
        run(0.1)
        assert mc.id in w.ctrl.instances and duck.listening and mc.id in duck.hooks
        assert fm.sent[-2:] == [("ch", 1, -5.0), ("ch", 2, -5.0)], fm.sent
        duck.feed(0.5, 256)
        run(0.2)
        assert fm.sent[-1] == ("ch", 2, -20.0), fm.sent[-3:]
        duck.feed(0.0, 256)
        run(0.2)
        assert fm.sent[-1] == ("ch", 2, -5.0), fm.sent[-3:]
        duck.feed(0.5, 256)
        run(0.2)
        w.ctrl.stop_cue(mc.id, 0)
        run(0.1)
        assert mc.id not in duck.hooks and not duck.listening
        assert fm.sent[-1] == ("ch", 2, -5.0), fm.sent[-3:]   # sganciato: livello normale
        # ingresso del ducking dopo il gate nella cuffia del preascolto (fuori dal master)
        w.master_slider.setValue(-600)
        w.set_ducking({"to_preview": True, "threshold_db": -30, "attack_ms": 0, "hold_ms": 0, "release_ms": 0})
        assert duck.listening

        def pump(level, cond, timeout=10.0):
            """Simula il microfono (blocchi da 512 campioni) finché cond() è vera."""
            t_end = time.monotonic() + timeout
            while time.monotonic() < t_end:
                duck.process(np.full(512, level, np.float32))
                run(0.01)
                if cond():
                    return True
            return cond()
        assert pump(0.5, lambda: out_level() > 0.3), out_level()
        assert pump(0.01, lambda: out_level() < 0.02), out_level()   # −40 dB: sotto la soglia, il gate chiude
        w.set_ducking({"to_preview": False})
        w.master_slider.setValue(0)
        assert not duck.listening
    finally:
        w.ctrl.mixers = old_mm
        del duck.open
    sh.settings["preview"] = {}
    w._apply_settings()


def make_video(name, sec=4):
    import subprocess
    from cuevivo.media import FFMPEG
    path = os.path.join(TMP, name)
    subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=320x240:rate=25",
                    "-f", "lavfi", "-i", "sine=frequency=500:sample_rate=48000", "-t", str(sec),
                    "-c:v", "libx264", "-g", "25", "-pix_fmt", "yuv420p", "-c:a", "aac", path],
                   check=True, capture_output=True)
    return path


def t_video_preload(w):
    """Video precaricato: parte con il primo fotogramma già pronto; nel loop si passa al secondo lettore."""
    sh = Show()
    sh.settings["output_fullscreen"] = False
    path = make_video("pre.mp4", sec=4)
    v = Cue("video", number="1", file=path, start=0.5, loop=True, loop_start=0.5, loop_end=2.0)
    n = Cue("video", number="2", file=path, preload=False)
    sh.main.cues[:] = [v, n]
    w._set_show(sh)
    w._apply_settings()
    w.ctrl.set_playhead(0)
    w.loader.audio_now(path)
    pre = w.ctrl.video_decks
    assert wait_until(lambda: v.id in pre.decks and pre.decks[v.id].ready, 20), list(pre.decks)
    assert wait_until(lambda: len(pre.decks) == 1, 5), list(pre.decks)   # «Precarica» spento: niente deck
    w.ctrl.trigger(v, cascade=False)
    inst = w.ctrl.instances[v.id]
    assert inst.preloaded and inst.layer.image is not None and inst.frames >= 1
    assert v.id not in pre.decks                               # il deck è passato alla cue
    decks = {id(inst.deck)}

    def swapped():
        decks.add(id(inst.deck))
        return len(decks) >= 2
    assert wait_until(swapped, 20), "il loop non è passato al secondo lettore"
    assert not inst.done
    w.ctrl.stop_all(0)
    run(0.3)
    w.ctrl.trigger(n, cascade=False)
    assert not w.ctrl.instances[n.id].preloaded
    w.ctrl.stop_all(0)
    run(0.3)


def t_tap_tempo(w):
    """Tap Tempo: BPM dalle battute; Loop e Sequence avanzano sul battito; i modi non adatti lo ignorano."""
    from cuevivo.engine import tap_active
    for mode in ("loop", "sequence"):
        sh = Show()
        sh.settings["output_fullscreen"] = False
        g = Cue("group", number="7", name="T", group_mode=mode, group_tap=True, group_xfade=0.0)
        ms = [Cue("audio", number=f"7.{i}", name=f"t{i}", group=g.id, file=tone(f"tt{i}.wav", sec=2.0))
              for i in range(3)]
        sh.cues = [g, *ms]
        w._set_show(sh)
        run(0.3)
        for k in range(4):                       # 4 battute a 0,25 s = 240 BPM
            w.ctrl.clock = 50.0 + k * 0.25
            w.ctrl.group_tap(g.id)
        assert g.group_bpm == 240.0, g.group_bpm
        w.go()
        seen, t0 = [], time.monotonic()
        while time.monotonic() - t0 < 3.0 and len(seen) < 3:
            run(0.01)
            for k2, inst in w.ctrl.instances.items():
                n = w.show_data.by_id(k2).name
                if n.startswith("t") and not inst.done and n not in seen:
                    seen.append(n)
        assert seen == ["t0", "t1", "t2"], (mode, seen)
        w.ctrl.stop_all(0)
        run(0.2)
    for mode in ("random", "all", "playlist", "rplaylist"):
        assert not tap_active(Cue("group", group_mode=mode, group_tap=True))


def t_text_sequence(w):
    sh = Show()
    sh.settings["output_fullscreen"] = False
    sh.cues = [Cue("text", number="1", name="Sopratitoli", text_content="Uno\n\nDue\n\nTre")]
    w._set_show(sh)
    run(0.2)
    w.go()
    run(0.2)
    ti = w.ctrl.instances[sh.cues[0].id]
    w.go()
    run(0.1)
    assert ti.idx == 1, ti.idx
    w.ctrl.stop_all(0)
    run(0.2)


def t_mixer_x32(w):
    from sims import X32Sim
    x = X32Sim(port=0)
    sh = Show()
    sh.settings["output_fullscreen"] = False
    sh.settings["mixers"] = [dict(id="m", name="X32", driver="behringer_x32", host="127.0.0.1", port=x.port)]
    sh.cues = [Cue("mixer", number="1", name="Scena", mix_target="m", mix_action="mute",
                   mix_states={"ch": {"mute": "1-2", "on": "3"}}),
               Cue("mixer", number="2", name="Fader", mix_target="m", mix_action="fader", mix_kind="ch",
                   mix_channels="5", mix_level=-10.0)]
    w._set_show(sh)
    run(0.2)
    w.go()
    w.go()
    run(0.8)
    sent = {a: v for a, v in x.log if v}
    assert sent.get("/ch/01/mix/on") == [0] and sent.get("/ch/03/mix/on") == [1], sent
    assert abs(sent["/ch/05/mix/fader"][0] - 0.5) < 0.01, sent
    # azione «Ducking»: il livello normale si legge dal mixer come per l'azione Fader
    from PySide6.QtWidgets import QDoubleSpinBox, QPushButton
    from cuevivo.i18n import tr
    d = Cue("mixer", number="3", name="Duck", mix_target="m", mix_action="duck", mix_kind="ch",
            mix_channels="5", mix_level=0.0, mix_duck_db=12.0)
    sh.cues.append(d)
    w.inspector.set_cue(d)
    w.inspector.tabs.setCurrentIndex(w.inspector._tab_keys.index("Mixer"))   # l'ispettore ricorda l'ultima scheda
    run(0.2)
    rb = next(b for b in w.inspector.findChildren(QPushButton) if tr("⟲ Leggi dal mixer") == b.text() and b.isVisible())
    rb.click()
    wait_until(lambda: abs(d.mix_level + 10.0) < 0.2)
    assert abs(d.mix_level + 10.0) < 0.2, d.mix_level
    spins = [sp for sp in w.inspector.findChildren(QDoubleSpinBox)
             if sp.isVisible() and abs(sp.value() + 10.0) < 0.2]
    assert spins, "il livello letto non compare nell'ispettore"


def t_roland_video(w):
    """Regie video Roland V-8HD / V-1HD: impostazioni proprie, cue «Regia video», byte MIDI esatti (porta finta)."""
    import mido
    from PySide6.QtWidgets import QComboBox, QPushButton, QToolButton
    from cuevivo.i18n import tr
    from cuevivo.ui_mixers import ControlsBox, MixersDialog, _ctl_text
    sent = []

    class FakeOut:
        name = "V-8HD MIDI"

        def send(self, msg):
            sent.append(msg.hex() if msg.type == "sysex" else (msg.type, msg.channel, *msg.bytes()[1:]))

        def close(self):
            pass
    old = mido.get_output_names, mido.open_output
    mido.get_output_names = lambda: ["V-8HD MIDI", "V-1HD MIDI"]
    mido.open_output = lambda name: FakeOut()
    try:
        sh = Show()
        sh.settings["output_fullscreen"] = False
        # show salvato quando le regie stavano tra i mixer: regia e cue vengono spostate
        sh.settings["mixers"] = [dict(id="v8", name="V-8HD", driver="roland_v8hd", midi_out="V-8HD")]
        sh.settings["switchers"] = [dict(id="v1", name="V-1HD", driver="roland_v1hd", midi_out="V-1HD", midi_ch=2)]
        sh.cues = [Cue("mixer", number="1", name="PGM 3", mix_target="v8", mix_action="control",
                       mix_ctl="pgm", mix_ctl_value=2),
                   Cue("switcher", number="2", name="AUTO 6 + CUT", sw_target="v8",
                       sw_cmds=[{"key": "auto_to", "value": 5}, {"key": "cut", "value": 1}]),
                   Cue("switcher", number="3", name="V1 CUT 4", sw_target="v1",
                       sw_cmds=[{"key": "cut_to", "value": 3}])]
        w._set_show(sh)
        run(0.2)
        assert sh.settings["mixers"] == [] and [m["id"] for m in sh.settings["switchers"]] == ["v1", "v8"]
        assert sh.cues[0].type == "switcher" and sh.cues[0].sw_cmds == [{"key": "pgm", "value": 2}]
        assert not w.mixers.mixers and w.sw_btn.isVisibleTo(w) and not w.mix_btn.isVisibleTo(w)
        for _ in range(3):
            w.go()
        wait_until(lambda: len(sent) >= 8)
        # ogni regia ha il suo thread: l'ordine vale per regia, non tra le due (V-8HD canale 1, V-1HD canale 2)
        v8 = [m for m in sent if isinstance(m, str) or m[1] == 0]
        v1 = [m for m in sent if not isinstance(m, str) and m[1] == 1]
        assert v8 == ["F0 41 10 00 00 00 68 12 00 12 00 02 6C F7", "F0 41 10 00 00 00 68 12 00 12 01 05 68 F7",
                      ("control_change", 0, 55, 127), ("control_change", 0, 54, 127)], sent
        # V-1HD sul canale 2: ingresso 4 sul bus B (fuori onda) e fader tutto su B
        assert v1 == [("control_change", 1, 0, 1), ("control_change", 1, 32, 0), ("program_change", 1, 3),
                      ("control_change", 1, 17, 127)], sent
        sm = w.switchers
        done = []
        sm.read_controls("v8", lambda ok, res: done.append(ok))
        wait_until(lambda: done)
        assert sm.control_info("v8", "pgm")["value"] == 2 and sm.control_info("v8", "pst")["value"] == 5
        assert _ctl_text(sm.control_info("v8", "trans_time"), 15) == "1.5 s"
        assert _ctl_text(sm.control_info("v8", "lvl_9"), 97) == "+0.0 dB"
        # audio della regia: livello e mute come comandi
        del sent[:]
        sm.set_control("v8", "lvl_9", 97)
        sm.set_control("v8", "mute_out", 1)
        wait_until(lambda: len(sent) >= 2)
        assert sent == [("control_change", 0, 44, 97), ("control_change", 0, 65, 1)], sent
        # elenco: comandi della cue in chiaro
        txt = w.model.data(w.model.index(1, 0), 0)
        for col in range(w.model.columnCount()):
            t = w.model.data(w.model.index(1, col), 0) or ""
            if "AUTO" in t and "V-8HD:" in t:
                txt = t
        assert tr("AUTO a") in txt and "HDMI 6" in txt, txt
        # pannello delle regie: i comandi hanno il pulsante «Esegui»
        box = ControlsBox(sm, "v8", title="")
        for tb in box.findChildren(QToolButton):
            tb.setChecked(True)
        ex = [b for b in box.findChildren(QPushButton) if b.text() == tr("▶ Esegui")]
        assert len(ex) == 2, len(ex)
        del sent[:]
        ex[0].click()
        wait_until(lambda: sent)
        assert sent == [("control_change", 0, 54, 127)], sent
        box.deleteLater()
        w.toggle_switcher_panel()
        run(0.2)
        assert w.sw_panel.isVisible() and w.sw_panel.tabs.count() == 2
        w.sw_panel.hide()
        # le regie non compaiono tra i driver dei mixer, e viceversa
        d = MixersDialog([], w.mixers, w)
        drv = [d.driver.itemData(i) for i in range(d.driver.count())]
        assert "roland_v8hd" not in drv and "behringer_x32" in drv
        d2 = MixersDialog([], w.switchers, w, switchers=True)
        drv2 = [d2.driver.itemData(i) for i in range(d2.driver.count())]
        assert set(drv2) == {"roland_v8hd", "roland_v1hd", "obs_studio", "blackmagic_atem"}, drv2
        d.deleteLater()
        d2.deleteLater()
        # ispettore: elenco dei comandi, aggiunta di un comando
        c = sh.cues[1]
        w.inspector.set_cue(c)
        w.inspector.tabs.setCurrentIndex(w.inspector._tab_keys.index("Regia video"))
        run(0.2)
        combos = [cb for cb in w.inspector.findChildren(QComboBox) if cb.isVisible()
                  and cb.findData("auto_to") >= 0]
        assert len(combos) == 2 and combos[0].currentData() == "auto_to", [cb.currentData() for cb in combos]
        addb = next(b for b in w.inspector.findChildren(QPushButton) if b.text() == tr("+ Aggiungi comando")
                    and b.isVisible())
        addb.click()
        run(0.2)
        assert len(c.sw_cmds) == 3
        combos = [cb for cb in w.inspector.findChildren(QComboBox) if cb.isVisible() and cb.findData("memory") >= 0]
        combos[-1].setCurrentIndex(combos[-1].findData("memory"))
        run(0.2)
        assert c.sw_cmds[2]["key"] == "memory"
    finally:
        mido.get_output_names, mido.open_output = old


def t_obs_studio(w):
    """OBS Studio come regia video, protocollo 5 (OBS 28+) e 4.x (OBS 27), simulato con password: scene, Studio
    sì/no, taglio, sorgenti, audio, registrazione; riconoscimento nella ricerca in rete."""
    for proto in (5, 4):
        _obs_run(w, proto)


def _obs_run(w, proto):
    from sims import OBSSim
    from cuevivo.mixers import MixerRegistry
    from cuevivo.i18n import tr
    obs = OBSSim(password="segreta", protocol=proto)
    try:
        cls = MixerRegistry().load().get("obs_studio")
        assert cls is not None and cls.SWITCHER
        assert cls.probe("127.0.0.1", obs.port) == {"version": "5.5.0" if proto == 5 else "4.9.1", "auth": True}
        # ricerca: trovato anche su questo computer (localhost), pure senza nessuna rete
        g = cls.discover.__func__.__globals__
        old_port = g["PORT"]
        g["PORT"] = obs.port
        try:
            for ips in ([], ["192.0.2.250"]):
                found = cls.discover(ips)
                assert [(f["host"], f["port"]) for f in found] == [("localhost", obs.port)], found
        finally:
            g["PORT"] = old_port
        bad = cls({"host": "127.0.0.1", "port": obs.port, "password": "sbagliata"})
        try:
            bad.status()
            raise AssertionError("password sbagliata accettata")
        except Exception as e:
            assert str(e) == (tr("OBS ha chiuso il collegamento: password sbagliata?") if proto == 5
                              else tr("OBS ha rifiutato la password")), e
        sh = Show()
        sh.settings["output_fullscreen"] = False
        sh.settings["switchers"] = [dict(id="obs", name="OBS", driver="obs_studio", host="127.0.0.1", port=obs.port,
                                         password="segreta")]
        sh.cues = [Cue("switcher", number="1", name="B", sw_target="obs",
                       sw_cmds=[{"key": "go:Scena B", "value": 1}, {"key": "item:Scena A\x1fLogo", "value": 1},
                                {"key": "mute:Mic", "value": 1}, {"key": "vol:Video", "value": -120},
                                {"key": "record", "value": 1}]),
                   Cue("switcher", number="2", name="Taglio", sw_target="obs", sw_cmds=[{"key": "cut:Titoli", "value": 1}]),
                   Cue("switcher", number="3", name="Studio", sw_target="obs",
                       sw_cmds=[{"key": "studio", "value": 1}, {"key": "go:Scena A", "value": 1}])]
        w._set_show(sh)
        run(0.2)
        sm = w.switchers
        done = []
        sm.read_controls("obs", lambda ok, res: done.append((ok, res)))
        wait_until(lambda: done)
        assert done[0][0], done
        keys = {c["key"] for c in sm.controls["obs"]}
        assert {"go:Scena A", "cut:Titoli", "pvw:Titoli", "item:Scena A\x1fLogo", "mute:Mic", "vol:Video",
                "media:Video\x1f0", "record", "trans_ms"} <= keys, keys
        assert "mute:Camera" not in keys                              # ingresso senza audio
        assert sm.control_info("obs", "on_air")["items"] == ["Scena A", "Scena B", "Titoli"]
        w.go()
        wait_until(lambda: obs.record)
        assert obs.program == "Scena B" and obs.program_log[-1] == ("Scena B", "Dissolvenza")
        assert obs.items["Scena A"][1]["sceneItemEnabled"] and obs.mute["Mic"] and obs.vol["Video"] == -12.0
        w.go()
        wait_until(lambda: obs.program == "Titoli")
        run(0.2)
        assert obs.program_log[-1] == ("Titoli", "Taglio") and obs.transition == "Dissolvenza"   # poi rimessa
        w.go()
        wait_until(lambda: obs.studio and obs.program == "Scena A")
        assert ("TriggerStudioModeTransition" if proto == 5 else "TransitionToProgram", {}) in obs.log
        assert obs.program_log[-1] == ("Scena A", "Dissolvenza")
        # Pannello: i comandi «Vai a» sono pulsanti
        done.clear()
        sm.read_controls("obs", lambda ok, res: done.append(ok))
        wait_until(lambda: done)
        assert sm.control_info("obs", "take") is not None and sm.control_info("obs", "on_air")["value"] == 0
    finally:
        obs.close()
        w.show_data.dirty = False


def t_atem(w):
    """Blackmagic ATEM Mini Pro simulato (UDP 9910): stato iniziale, cue «Regia video», conferma persa e
    ritrasmessa, ATEM occupato, ricerca in rete; Mini ed Extreme con i loro comandi."""
    from sims import ATEMSim
    from cuevivo.mixers import MixerRegistry
    from cuevivo.i18n import tr
    cls = MixerRegistry().load().get("blackmagic_atem")
    assert cls is not None and cls.SWITCHER
    atem = ATEMSim(product="ATEM Mini Pro")
    busy = ATEMSim(busy=True)
    try:
        try:
            cls({"host": "127.0.0.1", "port": busy.port}).status()
            raise AssertionError("ATEM occupato accettato")
        except Exception as e:
            assert str(e) == tr("l'ATEM rifiuta il collegamento: troppi programmi già collegati"), e
        g = cls.discover.__func__.__globals__
        old_port = g["PORT"]
        g["PORT"] = atem.port
        try:
            found = cls.discover(["192.0.2.250"])
        finally:
            g["PORT"] = old_port
        assert [(f["host"], f["model"], f["name"]) for f in found] == [("127.0.0.1", "pro", "ATEM Mini Pro")], found
        sh = Show()
        sh.settings["output_fullscreen"] = False
        sh.settings["switchers"] = [dict(id="atem", name="ATEM", driver="blackmagic_atem", host="127.0.0.1",
                                         port=atem.port, model="auto")]
        sh.cues = [Cue("switcher", number="1", name="Camera 3", sw_target="atem",
                       sw_cmds=[{"key": "go:3", "value": 1}, {"key": "dsk:1", "value": 1},
                                {"key": "record", "value": 1}, {"key": "vol:1301", "value": -100},
                                {"key": "macro:2", "value": 1}]),
                   Cue("switcher", number="2", name="Taglio", sw_target="atem",
                       sw_cmds=[{"key": "pgm:4", "value": 1}, {"key": "style", "value": 2},
                                {"key": "mix_rate", "value": 50}, {"key": "ftb", "value": 1}])]
        w._set_show(sh)
        run(0.2)
        sm = w.switchers
        done = []
        sm.read_controls("atem", lambda ok, res: done.append((ok, res)))
        wait_until(lambda: done)
        assert done[0][0], done
        keys = {c["key"] for c in sm.controls["atem"]}
        assert {"go:1", "pgm:3010", "pvw:2001", "cut", "auto", "usk:0", "dsk:1", "dsk_auto:0", "vol:1301",
                "mix:2", "master_vol", "macro:0", "macro:2", "record", "stream", "ftb"} <= keys, keys
        assert "usk:1" not in keys and "go:6000" not in keys and "macro:1" not in keys
        info = sm.control_info("atem", "on_air")
        assert info["items"][info["value"]] == "Camera 1" and "Color Bars" in info["items"], info
        atem.lose_acks = 1                                  # la prima conferma si perde: il comando è ritrasmesso
        w.go()
        wait_until(lambda: atem.recording and any(n == "MAct" for n, _d in atem.log))
        assert atem.program == 3 and atem.dsk[1] and len(atem.pids) > len(set(atem.pids))
        names = [n for n, _d in atem.log]
        assert names[:2] == ["CPvI", "DAut"] and names.count("CPvI") == 1, names     # ritrasmesso, non rieseguito
        cfsp = [d for n, d in atem.log if n == "CFSP"][0]
        assert cfsp[2:4] == (1301).to_bytes(2, "big") and int.from_bytes(cfsp[40:44], "big", signed=True) == -1000
        w.go()
        wait_until(lambda: atem.ftb)
        assert atem.program == 4 and atem.style == 2 and atem.mix_rate == 50
        done.clear()
        sm.read_controls("atem", lambda ok, res: done.append(ok))
        wait_until(lambda: done)
        assert sm.control_info("atem", "record")["value"] == 1 and sm.control_info("atem", "ftb_on")["value"] == 1
        assert sm.control_info("atem", "style")["value"] == 2
    finally:
        atem.close()
        busy.close()
        w.show_data.dirty = False
    # modelli: Mini (niente registrazione), Extreme (8 ingressi, 4 chiavi, SuperSource)
    for product, inputs, has, hasnt in (("ATEM Mini", 4, {"go:4"}, {"record", "go:6000", "usk:1"}),
                                        ("ATEM Mini Extreme ISO", 8, {"go:8", "usk:3", "record"}, set())):
        sim = ATEMSim(product=product, inputs=inputs)
        d = cls({"host": "127.0.0.1", "port": sim.port, "model": "auto"})
        try:
            keys = {c["key"] for c in d.list_controls()}
            assert has <= keys and not (hasnt & keys), (product, keys)
        finally:
            d.close()
            sim.close()


def t_midi_profiles(w):
    """MIDI out: MMC, clock (start/continue/stop), Song Position; profilo Akai MPC nell'ispettore: il comando
    scelto si aggiunge come testo in fondo ai messaggi."""
    from PySide6.QtWidgets import QSpinBox
    from cuevivo.midi_profiles import profiles, render
    from cuevivo.remote import parse_midi_script
    msgs = [m for _w, m in parse_midi_script("mmc all deferred_play\nmmc 3 locate 0 2 5 1\nstart\ncontinue\nstop\n"
                                              "spp 300\nmmc all record")]
    assert msgs == [[0xF0, 0x7F, 0x7F, 0x06, 0x03, 0xF7], [0xF0, 0x7F, 3, 0x06, 0x44, 0x06, 0x01, 0, 2, 5, 1, 0, 0xF7],
                    [0xFA], [0xFB], [0xFC], [0xF2, 44, 2], [0xF0, 0x7F, 0x7F, 0x06, 0x06, 0xF7]], msgs
    for bad in ("mmc all salta", "mmc all locate 0 61 0 0", "spp 20000"):
        try:
            parse_midi_script(bad)
            raise AssertionError(bad)
        except ValueError:
            pass
    p = profiles(reload=True)["akai_mpc"]
    for c in p["commands"]:                                  # ogni comando del profilo è valido
        assert parse_midi_script(render("akai_mpc", c["id"])), c["id"]
    assert render("akai_mpc", "locate_play", {"min": 1, "sec": 30}).splitlines()[1:] == \
        ["mmc all locate 0 1 30 0", "mmc all deferred_play"]
    sh = Show()
    sh.settings["output_fullscreen"] = False
    c = Cue("midiout", number="1", name="MPC", mo_msgs="cc 1 7 100")
    sh.cues = [c]
    w._set_show(sh)
    ins = w.inspector
    ins.set_cue(c)
    ins.tabs.setCurrentIndex(ins._tab_keys.index("MIDI out"))
    run(0.1)
    pc, cc, add = ins._midi_prof
    assert pc.currentData() == "akai_mpc"
    cc.setCurrentIndex(cc.findData("locate_play"))
    run(0.05)
    ins.findChild(QSpinBox, "midiprm_sec").setValue(42)
    add.click()
    run(0.05)
    lines = c.mo_msgs.splitlines()
    assert lines[0] == "cc 1 7 100" and lines[-2:] == ["mmc all locate 0 0 42 0", "mmc all deferred_play"], lines
    assert len(parse_midi_script(c.mo_msgs)) == 3
    w.show_data.dirty = False


def t_live_curve(w):
    """Curva di volume e volume cambiati nell'ispettore mentre la cue suona: valgono subito (audio e video);
    un Fade in corso non viene sovrascritto da una modifica alla sola curva."""
    import copy
    import numpy as np
    from PySide6.QtCore import QPoint, QPointF, Qt
    from PySide6.QtTest import QTest
    sh = Show()
    sh.settings["output_fullscreen"] = False
    a = Cue("audio", number="1", name="A", file=tone("live.wav", sec=20))
    v = Cue("video", number="2", name="V", file=make_video("live.mp4", sec=4))
    sh.cues = [a, v]
    w._set_show(sh)
    wait_until(lambda: w.loader.get_info(a.file) is not None and w.loader.get_info(v.file) is not None, 10)

    def peak():
        vv = copy.copy(w.ctrl.instances[a.id].voice)
        vv.ramp = None
        out = np.zeros((1024, 8), np.float32)
        w.audio._mix_voice(vv, out, 1024, out.shape[1])
        return float(np.abs(out).max())
    w.ctrl.start_cue(a)
    run(0.3)
    p0 = peak()
    assert p0 > 0.01, p0
    ins = w.inspector
    ins.set_cue(a)
    ins.tabs.setCurrentIndex(ins._tab_keys.index("Tempi e loop"))
    run(0.2)
    tl = ins.timeline
    a.curve = [[0.0, 0.0]]
    tl.update()
    x, y = int(tl.t2x(0.0)) + 2, int(tl.db2y(0.0))
    QTest.mousePress(tl, Qt.LeftButton, Qt.NoModifier, QPoint(x, y))      # punto trascinato in giù: più piano
    QTest.mouseMove(tl, QPoint(x, int(tl.db2y(-20.0))))
    QTest.mouseRelease(tl, Qt.LeftButton, Qt.NoModifier, QPoint(x, int(tl.db2y(-20.0))))
    run(0.1)
    assert -21.5 < a.curve[0][1] < -18.5, a.curve
    assert abs(peak() / p0 - 10 ** (a.curve[0][1] / 20)) < 0.02, (peak(), p0, a.curve)
    # i punti rosa stanno sul volume effettivo (volume della cue + curva): il fader sposta tutto in proporzione
    a.level_db = -10.0
    a.curve = [[2.0, 0.0], [6.0, -10.0]]
    tl.update()
    assert abs(tl.pt2y(0.0) - tl.db2y(-10.0)) < 0.5 and tl._hit(QPointF(tl.t2x(2.0), tl.db2y(-10.0))) == ("point", 0)
    assert abs(tl._vol_y(4.0) - tl.db2y(-15.0)) < 0.5
    xp = int(round(tl.t2x(6.0)))
    QTest.mousePress(tl, Qt.LeftButton, Qt.NoModifier, QPoint(xp, int(round(tl.pt2y(-10.0)))))
    QTest.mouseMove(tl, QPoint(xp, int(round(tl.db2y(-30.0)))))                  # punto trascinato in giù
    QTest.mouseRelease(tl, Qt.LeftButton, Qt.NoModifier, QPoint(xp, int(round(tl.db2y(-30.0)))))
    assert -21.5 < a.curve[1][1] < -18.5, a.curve                                # −30 effettivi = −10 −20
    # clic sul tratto rettilineo della linea rosa: i due punti che lo definiscono si spostano insieme
    a.curve = [[2.0, 0.0], [6.0, -10.0]]
    tl.update()
    x4 = int(round(tl.t2x(4.0)))
    assert tl._hit(QPointF(x4, tl._vol_draw_y(x4))) == ("seg", (0, 1)), tl._hit(QPointF(x4, tl._vol_draw_y(x4)))
    y4 = int(round(tl._vol_draw_y(x4)))
    QTest.mousePress(tl, Qt.LeftButton, Qt.NoModifier, QPoint(x4, y4))
    QTest.mouseMove(tl, QPoint(x4, int(round(tl.db2y(tl.y2db(y4) - 10)))))
    QTest.mouseRelease(tl, Qt.LeftButton, Qt.NoModifier, QPoint(x4, int(round(tl.db2y(tl.y2db(y4) - 10)))))
    assert abs(a.curve[0][1] + 10) < 0.6 and abs(a.curve[1][1] + 20) < 0.6 and a.curve[0][0] == 2.0, a.curve
    x1 = int(round(tl.t2x(1.0)))
    assert tl._hit(QPointF(x1, tl._vol_draw_y(x1))) == ("seg", (0,))           # prima del primo punto: solo lui
    a.curve = []
    tl.update()
    y1 = int(round(tl._vol_draw_y(x4)))
    QTest.mousePress(tl, Qt.LeftButton, Qt.NoModifier, QPoint(x4, y1))           # senza punti: volume della cue
    QTest.mouseMove(tl, QPoint(x4, int(round(tl.db2y(tl.y2db(y1) + 6)))))
    QTest.mouseRelease(tl, Qt.LeftButton, Qt.NoModifier, QPoint(x4, int(round(tl.db2y(tl.y2db(y1) + 6)))))
    assert abs(a.level_db + 4.0) < 0.6, a.level_db
    a.level_db = -10.0
    a.curve = [[2.0, 0.0], [6.0, -20.0]]
    ins.tabs.setCurrentIndex(ins._tab_keys.index("Audio"))
    run(0.1)
    from PySide6.QtWidgets import QSlider
    vo = w.ctrl.instances[a.id].voice
    m0 = vo.mtx.copy()
    from cuevivo.inspector.media import CueMeter
    meter = [m_ for m_ in ins.findChildren(CueMeter) if m_.isVisible()][-1]
    vo.meter[:] = 0.5                                       # il vumeter accanto al fader legge la voce della cue
    meter.poll()
    assert meter.levels and max(meter.levels) > 0.1, meter.levels
    [f_ for f_ in ins.findChildren(QSlider, "matrix_fader") if f_.isVisible()][-1].setValue(-200)   # mentre suona
    run(0.2)
    assert m0.max() > 0 and abs(vo.mtx.max() / m0.max() - 0.1) < 1e-3, (m0, vo.mtx)          # matrice −20 dB
    a.matrix = []
    run(0.2)
    ins.tabs.setCurrentIndex(ins._tab_keys.index("Tempi e loop"))
    # la curva di volume si salva nei preset audio: cancellarla dalla cue non la toglie dal preset
    a.presets = {"audio": {}, "visual": {}}
    a.preset_dict("audio")["Piano"] = a.preset_values("audio")
    a.curve = []
    saved = a.preset_dict("audio")["Piano"]["curve"]
    assert len(saved) == 2 and saved[0] == [2.0, 0.0], saved
    assert a.apply_preset("audio", "Piano") and len(a.curve) == 2
    # volume della cue cambiato mentre suona
    a.curve = [[0.0, -20.0]]
    a.level_db = -6.0
    ins._emit()
    run(0.05)
    vo = w.ctrl.instances[a.id].voice
    assert abs((vo.ramp[1] if vo.ramp else vo.env) - 10 ** (-6 / 20)) < 1e-3       # con una rampa breve
    # un Fade in corso (rampa con stop) non viene toccato da una modifica alla sola curva
    w.ctrl.instances[a.id].voice.ramp = [0.5, 0.0, 0, 48000, "scurve", True]
    a.curve = [[0.0, -3.0]]
    ins._emit()
    assert w.ctrl.instances[a.id].voice.ramp[1] == 0.0
    w.ctrl.stop_all(0)
    a.curve, a.level_db = [], 0.0
    # video: curve di volume e opacità
    w.ctrl.start_cue(v)
    wait_until(lambda: v.id in w.ctrl.instances, 5)
    ins.set_cue(v)
    v.curve = [[0.0, -12.0]]
    v.op_curve = [[0.0, 0.5]]
    ins._emit()
    vi = w.ctrl.instances[v.id]
    assert vi.curve is not None and float(vi.curve[1][0]) == -12.0 and float(vi.op_curve[1][0]) == 0.5
    if vi.voice is not None:
        assert float(vi.voice.curve[1][0]) == -12.0
    w.ctrl.stop_all(0)
    run(0.2)
    w.show_data.dirty = False


def t_loop_edit(w):
    """Loop: marcatori in basso (separati da IN/OUT anche quando coincidono), caselle rispetto a IN e OUT,
    spostamenti in riproduzione recepiti subito, crossfade del loop."""
    import numpy as np
    from PySide6.QtCore import QPointF
    from PySide6.QtWidgets import QDoubleSpinBox
    from cuevivo.audio_engine import SR, Voice
    from cuevivo.media import curve_arrays
    # crossfade nel mixer: coda e inizio del loop si sommano a potenza costante, poi si riparte da ls + xf
    data = np.zeros((SR * 4, 1), np.float32)
    data[:SR] = 1.0                                           # 1 nel primo secondo (inizio del loop), 0 dopo
    v = Voice(data, 0.0, 0.0, True, 0.0, 2.0, 0, 1.0, curve_arrays([]), 0.0, 0.0)
    v.loop_xf = SR // 2
    v.fit_matrix(1)
    v.pos = int(1.5 * SR) - 1000                               # poco prima dell'inizio del crossfade
    out = np.zeros((4000, 1), np.float32)
    w.audio._mix_voice(v, out, 4000, 1)
    blk = out[:, 0] / max(1e-9, float(w.audio.master))
    assert abs(blk[500]) < 1e-3 and blk[1500] > 0.03 and blk[-1] > blk[1500], (blk[500], blk[1500], blk[-1])
    v.pos = 2 * SR - 10
    w.audio._mix_voice(v, np.zeros((100, 1), np.float32), 100, 1)
    assert v.wraps == 1 and v.pos == SR // 2 + 90, (v.wraps, v.pos)       # loop da IN: niente prima, ls + xf
    # l'inizio del loop parte quando il cursore è a fine loop − crossfade; poi si continua da ls + xf
    v2 = Voice(data, 0.0, 0.0, True, 1.0, 3.0, 0, 1.0, curve_arrays([]), 0.0, 0.0)
    v2.loop_xf = SR // 2
    v2.fit_matrix(1)
    v2.pos = int(2.5 * SR)                             # inizio del crossfade
    w.audio._mix_voice(v2, np.zeros((100, 1), np.float32), 100, 1)
    assert v2.wraps == 0 and v2.pos == int(2.5 * SR) + 100
    v2.pos = 3 * SR - 10
    w.audio._mix_voice(v2, np.zeros((100, 1), np.float32), 100, 1)
    assert v2.wraps == 1 and v2.pos == int(1.5 * SR) + 90 and v2.lap_len() == int(1.5 * SR), (v2.pos, v2.lap_len())
    v2.loops_left = -1
    v2.wraps = 0
    v2.seek(5.0)                                       # 3 s fino a fine loop, poi giri da 1,5 s (1,5–3)
    assert v2.pos == 2 * SR and v2.wraps == 2, (v2.pos / SR, v2.wraps)
    # «Ferma alla fine»: finite le ripetizioni la voce si ferma a fine loop, senza andare fino a OUT
    def run_voice(vv, frames=4 * SR):
        blk = 4096
        for _i in range(frames // blk + 2):
            if vv.done:
                break
            w.audio._mix_voice(vv, np.zeros((blk, 1), np.float32), blk, 1)
    v3 = Voice(data, 0.0, 0.0, True, 1.0, 2.0, 2, 1.0, curve_arrays([]), 0.0, 0.0)
    v3.fit_matrix(1)
    v3.stop_after_loop = True
    run_voice(v3)
    assert v3.done and v3.wraps == 1 and v3.pos == 2 * SR, (v3.done, v3.wraps, v3.pos / SR)
    v4 = Voice(data, 0.0, 0.0, True, 1.0, 2.0, 2, 1.0, curve_arrays([]), 0.0, 0.0)
    v4.fit_matrix(1)
    run_voice(v4, 6 * SR)
    assert v4.done and v4.pos == 4 * SR                                  # senza: prosegue fino a OUT
    # marcatori: loop alla fine (= OUT): in basso si prende il loop, in alto OUT, sulla linea il loop
    sh = Show()
    sh.settings["output_fullscreen"] = False
    a = Cue("audio", number="1", name="L", file=tone("loopedit.wav", sec=8), loop=True)
    sh.cues = [a]
    w._set_show(sh)
    wait_until(lambda: w.loader.get_info(a.file) is not None, 10)
    ins = w.inspector
    ins.set_cue(a)
    ins.tabs.setCurrentIndex(ins._tab_keys.index("Tempi e loop"))
    run(0.3)
    tl = ins.timeline
    tl.zoom_all()
    xo = tl.t2x(8.0) - 1
    r = tl._plot()
    assert tl._hit(QPointF(xo - 10, 5)) == ("marker", "end"), tl._hit(QPointF(xo - 10, 5))
    assert tl._hit(QPointF(xo - 10, r.bottom() - 4)) == ("marker", "loop_end")
    assert tl._hit(QPointF(xo, r.bottom() - 30)) == ("marker", "loop_end")       # sovrapposti: vince il loop
    # caselle del loop rispetto a IN e OUT
    a.start = 1.0
    sps = [x for x in ins.findChildren(QDoubleSpinBox) if x.isVisible() and x.specialValueText() in ("IN", "OUT")]
    ls_sp = next(x for x in sps if x.specialValueText() == "IN")
    le_sp = next(x for x in sps if x.specialValueText() == "OUT")
    ls_sp.setValue(0.5)
    assert abs(a.loop_start - 1.5) < 1e-6, a.loop_start
    le_sp.setValue(2.0)
    assert abs(a.loop_end - 6.0) < 1e-6, a.loop_end                      # 8 s (fine file) − 2
    a.loop_start, a.loop_end = 3.0, 5.0
    ins.refresh_fields()
    assert abs(ls_sp.value() - 2.0) < 1e-6 and abs(le_sp.value() - 3.0) < 1e-6
    # in riproduzione: lo spostamento del loop vale subito
    w.ctrl.start_cue(a)
    run(0.3)
    vo = w.ctrl.instances[a.id].voice
    assert vo.ls == 3 * SR and vo.le == 5 * SR, (vo.ls, vo.le)
    le_sp.setValue(4.0)                                                    # fine del loop a 4 s
    run(0.05)
    assert vo.le == 4 * SR, vo.le
    a.loop_xfade = 0.5
    ins._emit()
    assert vo.loop_xf == SR // 2
    # «Ferma alla fine» in riproduzione e durata totale
    a.loop_count, a.loop_stop = 3, True
    inst = w.ctrl.instances[a.id]
    ins._emit()
    assert vo.stop_after_loop and vo.out_end() == vo.le
    # cue di comando «Esci dal loop»: finito il giro prosegue fino a OUT (anche con «Ferma alla fine»)
    ex = Cue("control", number="2", name="Esci", action="exit_loop", target=a.id)
    sh.cues.append(ex)
    w.ctrl.start_cue(ex)
    run(0.1)
    assert vo.loops_left == 0 and not vo.stop_after_loop and vo.out_end() == vo.end
    assert inst.total() is not None
    msgs = []
    w.ctrl.message.connect(msgs.append)
    w.ctrl.stop_all(0)
    run(0.2)
    w.ctrl.start_cue(ex)                                                   # target fermo: avviso
    run(0.1)
    from cuevivo.i18n import tr
    assert tr("Esci dal loop: la cue «{0}» non sta suonando in loop", a.label()) in msgs, msgs
    w.ctrl.message.disconnect(msgs.append)
    w.ctrl.stop_all(0)
    run(0.2)
    w.show_data.dirty = False


def t_volume_field(w):
    """Campo Volume sotto il grafico: segue la linea rosa al cursore (curva e fade); cliccando un tratto o
    trascinando un punto il cursore va lì; scrivendo un valore nel fade si tiene conto del fade."""
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QDoubleSpinBox
    sh = Show()
    sh.settings["output_fullscreen"] = False
    a = Cue("audio", number="1", name="V", file=tone("volfield.wav", sec=8))
    a.level_db, a.curve, a.fade_out = -6.0, [[2.0, 0.0], [6.0, -12.0]], 1.0
    sh.cues = [a]
    w._set_show(sh)
    wait_until(lambda: w.loader.get_info(a.file) is not None, 10)
    ins = w.inspector
    ins.set_cue(a)
    ins.tabs.setCurrentIndex(ins._tab_keys.index("Tempi e loop"))
    # l'ispettore si ricostruisce quando arrivano le informazioni del file (su Windows anche più tardi):
    # si aspetta il grafico con la durata e si prendono i campi ogni volta da capo
    assert wait_until(lambda: ins.timeline is not None and ins.timeline.duration > 0, 10)
    run(0.5)
    tl = ins.timeline
    tl.zoom_all()

    class _Spin:
        def __getattr__(self, k):
            sb = [x for x in ins.findChildren(QDoubleSpinBox) if x.isVisible() and x.suffix() == " dB"][0]
            return getattr(sb, k)
    sp = _Spin()
    for t_, exp in ((1.0, -6.0), (4.0, -12.0), (6.5, -18.0)):
        tl = ins.timeline                     # sempre il grafico attuale: su Windows l'ispettore si ricostruisce tardi
        tl._move_cursor(tl.t2x(t_))
        assert wait_until(lambda: abs(sp.value() - exp) < 0.2, 3), (t_, sp.value(), exp)
    tl = ins.timeline
    tl._move_cursor(tl.t2x(7.5))                                       # metà del fade out: −6 dB in più
    assert wait_until(lambda: abs(sp.value() - (-18.0 - 6.02)) < 0.3, 3), sp.value()
    assert abs(tl._vol_draw_y(tl.t2x(7.5)) - tl.db2y(sp.value())) < 1.0   # uguale alla linea rosa
    sp.setValue(-20.0)                                                 # scritto nel fade: il punto tiene conto
    assert abs(tl.vol_db_at(7.5) + 20.0) < 0.3, (tl.vol_db_at(7.5), a.curve)
    a.curve = [[2.0, 0.0], [6.0, -12.0]]
    tl = ins.timeline                         # sempre il grafico attuale (l'ispettore si può ricostruire)
    tl.update()
    run(0.05)
    x4 = int(round(tl.t2x(4.0)))
    QTest.mousePress(tl, Qt.LeftButton, Qt.NoModifier, QPoint(x4, int(round(tl._vol_draw_y(x4)))))
    QTest.mouseRelease(tl, Qt.LeftButton, Qt.NoModifier, QPoint(x4, int(round(tl._vol_draw_y(x4)))))
    assert wait_until(lambda: abs(tl.cursor_t - 4.0) < 0.05 and abs(sp.value() + 12.0) < 0.3, 3), \
        (tl.cursor_t, sp.value())
    tl = ins.timeline
    x2 = int(round(tl.t2x(2.0)))
    QTest.mousePress(tl, Qt.LeftButton, Qt.NoModifier, QPoint(x2, int(round(tl.pt2y(0.0)))))
    QTest.mouseMove(tl, QPoint(x2, int(round(tl.db2y(-16.0)))))
    assert wait_until(lambda: abs(tl.cursor_t - 2.0) < 0.05 and abs(sp.value() + 16.0) < 0.6, 3), \
        (tl.cursor_t, sp.value())
    QTest.mouseRelease(tl, Qt.LeftButton, Qt.NoModifier, QPoint(x2, int(round(tl.db2y(-16.0)))))
    # durante il play il campo segue la posizione in riproduzione, poi torna al cursore
    a.curve = [[0.0, 0.0], [8.0, -24.0]]
    a.fade_out = 0.0
    w.ctrl.start_cue(a)
    run(0.1)
    w.ctrl.instances[a.id].seek_to(4.0)
    ins._update_playhead()
    assert abs(sp.value() - tl.vol_db_at(tl.playhead)) < 0.2 and abs(tl.playhead - 4.0) < 0.3, (sp.value(), tl.playhead)
    w.ctrl.stop_all(0)
    run(0.2)
    ins._update_playhead()
    assert tl.playhead is None and abs(sp.value() - tl.vol_db_at(tl.cursor_t)) < 0.2
    w.show_data.dirty = False


def t_column_widths(w):
    """Colonne della lista ridimensionabili (anche # , Tipo, Nome) e larghezze ricordate al riavvio."""
    from PySide6.QtWidgets import QHeaderView
    from cuevivo.ui_cuelist import C_NAME, C_NUM, C_STATE, C_TYPE
    hh = w.table.horizontalHeader()
    for c in (C_NUM, C_TYPE, C_NAME):
        assert hh.sectionResizeMode(c) == QHeaderView.Interactive, c
    hh.resizeSection(C_NAME, 333)
    hh.resizeSection(C_NUM, 77)
    run(0.6)
    w._save_col_timer.stop()
    w._save_col_timer.timeout.emit()                 # salvataggio adesso (le macchine lente di GitHub)
    raw = _app_settings().value("cuelist_widths")
    saved = [int(x) for x in (raw or [])]
    assert len(saved) > C_NAME and saved[C_NUM] == 77 and saved[C_NAME] == 333, ("salvate", raw)
    w2 = MainWindow()
    try:
        assert w2.table.columnWidth(C_NUM) == 77 and w2.table.columnWidth(C_NAME) == 333, \
            ("riprese", w2.table.columnWidth(C_NUM), w2.table.columnWidth(C_NAME), raw)
    finally:
        w2.show_data.dirty = False
        w2.close()
    # finestra stretta: Nome si stringe solo nella vista, la larghezza scelta resta (e torna con più spazio)
    old = w.size()
    w.resize(700, w.height())
    run(0.6)
    assert w.table.columnWidth(C_NAME) < 333, w.table.columnWidth(C_NAME)
    assert [int(x) for x in _app_settings().value("cuelist_widths")][C_NAME] == 333
    assert w.table.preferred_widths(C_NAME + 1)[C_NAME] == 333
    # di nuovo spazio sufficiente per tutte le colonne (quanto dipende dai caratteri del sistema)
    t = w.table
    need = sum(t.preferred_widths(t.horizontalHeader().count())[c] for c in range(t.horizontalHeader().count())
               if c != C_STATE and not t.isColumnHidden(c)) + t.STATE_MIN + 40
    w.resize(max(1600, old.width()), w.height())
    run(0.6)
    for _ in range(6):            # lo spazio in più si divide con gli altri pannelli: si allarga a passi
        if t.viewport().width() >= need:
            break
        w.resize(w.width() + need - t.viewport().width() + 100, w.height())
        run(0.4)
    assert t.columnWidth(C_NAME) == 333, (t.columnWidth(C_NAME), t.viewport().width(), need)
    w.resize(old)
    run(0.3)
    hh.resizeSection(C_NUM, 50)
    hh.resizeSection(C_NAME, 300)
    run(0.6)


def t_ducking_open_nonblocking():
    """Ingresso del ducking che non risponde (es. scheda bloccata): l'apertura non blocca l'interfaccia oltre
    pochi secondi; se poi si apre entra in funzione, se nel frattempo è stato chiuso non resta aperto."""
    from cuevivo.ducking import Ducker
    d = Ducker()
    d.OPEN_TIMEOUT = 0.3
    d.cfg = {"device": "", "channel": 1}

    class FakeStream:
        closed = False

        def stop(self):
            pass

        def close(self):
            FakeStream.closed = True

    def slow(gen):
        time.sleep(0.8)
        if gen != d._gen:
            FakeStream.closed = True
            return False
        d.stream = FakeStream()
        return True
    d._open_now = slow
    t0 = time.monotonic()
    assert d.open() is False and time.monotonic() - t0 < 0.6 and d.error
    assert not d.listening
    time.sleep(0.8)
    assert d.listening                                     # aperto in sottofondo
    d.close()
    assert not d.listening
    d.open()
    d.close()                                              # chiuso mentre si apriva: non resta aperto
    time.sleep(1.0)
    assert not d.listening and FakeStream.closed


def t_video_xfade_fades(w):
    """Barra di scorrimento del grafico ingrandito; video: fade e crossfade del loop dell'immagine separati
    dall'audio (di serie uguali), crossfade dell'immagine a fine loop con il deck di riserva."""
    from PySide6.QtCore import QPointF
    from PySide6.QtWidgets import QScrollBar
    sh = Show()
    sh.settings["output_fullscreen"] = False
    v = Cue("video", number="1", name="V", file=make_video("vxf.mp4", sec=6), loop=True, preload=True)
    v.loop_start, v.loop_end, v.loop_count = 1.0, 3.0, 3
    sh.cues = [v]
    w._set_show(sh)
    wait_until(lambda: w.loader.get_info(v.file) is not None, 10)
    ins = w.inspector
    ins.set_cue(v)
    ins.tabs.setCurrentIndex(ins._tab_keys.index("Tempi e loop"))
    assert wait_until(lambda: ins.timeline is not None and ins.timeline.duration > 0, 10)
    run(0.5)                                                      # (l'ispettore si ricostruisce con le info)
    tl = ins.timeline
    tl.zoom_all()
    run(0.05)

    class _Bar:
        def __getattr__(self, k):
            sbs = [x for x in ins.findChildren(QScrollBar, "timeline_scroll") if x.parent() is not None
                   and x.parentWidget().isVisible()]
            return getattr(sbs[-1], k)
    sb = _Bar()
    tl.repaint()
    run(0.05)
    assert not sb.isVisible()
    tl.v0, tl.v1 = 0.0, 2.0                                       # ingrandito: compare la barra
    tl.repaint()
    run(0.05)
    assert sb.isVisible() and sb.maximum() > 0
    sb.setValue(sb.maximum())
    assert abs(tl.v1 - tl.duration) < 0.05 and abs((tl.v1 - tl.v0) - 2.0) < 1e-6, (tl.v0, tl.v1)
    tl.zoom_all()
    tl.repaint()
    run(0.05)
    assert not sb.isVisible()
    # fade dell'immagine: di serie uguali all'audio, poi separati (quadratini arancioni sui fade video)
    v.fade_in = 0.4
    assert v.video_fades() == (0.4, 0.0)
    v.fade_link, v.v_fade_in, v.v_fade_out = False, 1.5, 0.0
    assert v.video_fades() == (1.5, 0.0)
    xs, xfi, xfo, xe, y = tl._env_points()
    assert abs(tl.x2t(xfi) - (v.start + 1.5)) < 0.05
    yi, _yo = tl._handle_ys()
    tl.drag = ("fade_in",)
    from PySide6.QtCore import QEvent, Qt
    from PySide6.QtGui import QMouseEvent
    tl.mouseMoveEvent(QMouseEvent(QEvent.MouseMove, QPointF(tl.t2x(1.0), yi), QPointF(0, 0), Qt.NoButton,
                                  Qt.LeftButton, Qt.NoModifier))
    tl.drag = None
    assert abs(v.v_fade_in - 1.0) < 0.05 and v.fade_in == 0.4, (v.v_fade_in, v.fade_in)
    # quadratini rosa: i fade dell'audio del video
    (axi, ayi), _o = tl._audio_handles()
    assert tl._hit(QPointF(axi, ayi)) == ("afade_in",), tl._hit(QPointF(axi, ayi))
    tl.drag = ("afade_in",)
    tl.mouseMoveEvent(QMouseEvent(QEvent.MouseMove, QPointF(tl.t2x(0.8), ayi), QPointF(0, 0), Qt.NoButton,
                                  Qt.LeftButton, Qt.NoModifier))
    tl.drag = None
    assert abs(v.fade_in - 0.8) < 0.05 and abs(v.v_fade_in - 1.0) < 0.05, (v.fade_in, v.v_fade_in)
    v.fade_in = 0.4
    # linea arancione con i punti di opacità: trascinando un tratto si spostano insieme i due punti
    from PySide6.QtCore import QPoint
    from PySide6.QtTest import QTest
    v.op_curve = [[2.0, 0.8], [4.0, 0.6]]
    tl.update()
    x3 = int(round(tl.t2x(3.0)))
    y3 = int(round(tl._op_draw_y(x3)))
    assert tl._hit(QPointF(x3, y3)) == ("oseg", (0, 1)), tl._hit(QPointF(x3, y3))
    QTest.mousePress(tl, Qt.LeftButton, Qt.NoModifier, QPoint(x3, y3))
    QTest.mouseMove(tl, QPoint(x3, int(round(tl.op2y(0.7 - 0.2)))))
    QTest.mouseRelease(tl, Qt.LeftButton, Qt.NoModifier, QPoint(x3, int(round(tl.op2y(0.5)))))
    assert abs(v.op_curve[0][1] - 0.6) < 0.03 and abs(v.op_curve[1][1] - 0.4) < 0.03, v.op_curve
    v.op_curve = []
    # in riproduzione: audio e immagine con i loro fade
    v.loop_xfade_link, v.loop_xfade_video = False, 0.5
    w.ctrl.start_cue(v)
    assert wait_until(lambda: v.id in w.ctrl.instances, 5)
    inst = w.ctrl.instances[v.id]
    assert inst.env_op.ramp is not None and abs(inst.env_op.ramp[1] - 1.0) < 1e-6, inst.env_op.ramp
    # crossfade dell'immagine a fine loop: parte prima di fine loop, poi il deck entrato diventa quello della cue
    seen = []
    t_end = time.monotonic() + 15
    while time.monotonic() < t_end and not (seen and inst._xf is None and inst._xf_layer is None):
        run(0.03)
        if inst._xf is not None:
            seen.append(inst._xf_layer is not None)
        if inst.done:
            break
    assert seen and all(seen), "crossfade dell'immagine non partito"
    assert inst._xf is None and inst._xf_layer is None
    w.ctrl.stop_all(0)
    run(0.3)
    w.show_data.dirty = False


def t_levels_zero(w):
    """«Volumi uscite a 0 dB»: volume della cue e volumi delle uscite a 0 dB (anche mentre suona)."""
    from PySide6.QtWidgets import QPushButton
    from cuevivo.i18n import tr
    sh = Show()
    sh.settings["output_fullscreen"] = False
    a = Cue("audio", number="1", name="Z", file=tone("zero.wav", sec=10))
    a.level_db, a.out_levels, a.matrix = -8.0, [-10.0, -12.0], [[-20.0, None]]
    sh.cues = [a]
    w._set_show(sh)
    wait_until(lambda: w.loader.get_info(a.file) is not None, 10)
    ins = w.inspector
    ins.set_cue(a)
    ins.tabs.setCurrentIndex(ins._tab_keys.index("Audio"))
    run(0.3)
    w.ctrl.start_cue(a)
    run(0.2)
    vo = w.ctrl.instances[a.id].voice
    m0 = vo.mtx.max()
    b = [x for x in ins.findChildren(QPushButton) if x.text() == tr("Volumi uscite a 0 dB") and x.isVisible()][-1]
    b.click()
    run(0.3)
    assert a.level_db == 0.0 and all(x == 0.0 for x in a.out_levels), (a.level_db, a.out_levels)
    assert a.matrix == [[0.0, None]], a.matrix                         # incroci accesi a 0, routing invariato
    assert vo.mtx.max() > m0 * 20, (m0, vo.mtx.max())                # incrocio +20 dB e uscita +10 dB
    assert abs((vo.ramp[1] if vo.ramp else vo.env) - 1.0) < 1e-3       # volume della cue a 0 dB
    w.ctrl.stop_all(0)
    run(0.2)
    w.show_data.dirty = False


def t_fsclose(w):
    """Cue «Schermo intero»: Apri (finestra di uscita a schermo intero), Apri e porta in primo piano e Chiudi (la nasconde, o con «lascia
    aperta» esce dallo schermo intero; non apre mai l'uscita); le vecchie cue «Chiudi schermo intero» diventano
    Schermo intero › Chiudi."""
    from PySide6.QtWidgets import QApplication, QComboBox
    from cuevivo.i18n import tr
    old = Cue.from_dict({"type": "fsclose", "number": "9", "fs_hide": True})
    assert old.type == "fullscreen" and old.fs_action == "close" and old.fs_hide
    assert Cue("fullscreen").fs_action == "open"
    sh = Show()
    sh.settings["output_fullscreen"] = False
    c1 = Cue("fullscreen", number="1", name="In finestra", fs_action="close", fs_window=True)
    c2 = Cue("fullscreen", number="2", name="Chiudi", fs_action="close")
    assert not Cue("fullscreen", fs_action="close").fs_window          # di serie Chiudi nasconde
    c3 = Cue("fullscreen", number="3", name="Apri")
    sh.cues = [c1, c2, c3]
    w._set_show(sh)
    ins = w.inspector
    ins.set_cue(c3)
    ins.tabs.setCurrentIndex(ins._tab_keys.index("Schermo intero"))
    run(0.1)
    cb = [x for x in w.inspector.findChildren(QComboBox) if x.isVisible() and x.findData("close") >= 0][-1]
    cb.setCurrentIndex(cb.findData("close"))
    assert c3.fs_action == "close"
    cb.setCurrentIndex(cb.findData("front"))
    assert c3.fs_action == "front" and cb.currentText() == tr("Apri e porta in primo piano")
    # «Apri e porta in primo piano»: come Apri, più la finestra davanti agli altri programmi (senza la tastiera)
    from cuevivo import video_output as vout
    fronts = []
    orig_front = vout.bring_to_front
    vout.bring_to_front = lambda win: fronts.append(win) or orig_front(win)
    try:
        w.ctrl.start_cue(c3)
        run(0.5)
    finally:
        vout.bring_to_front = orig_front
    assert w.output is not None and w.output.isVisible() and len(fronts) == 2 and fronts[0] is w.output
    assert w.output.isFullScreen() == (len(QApplication.screens()) > 1)
    assert orig_front(w.output) in ("qt", "win32", "cocoa")
    w.output.hide()
    cb.setCurrentIndex(cb.findData("open"))
    assert c3.fs_action == "open"
    w.ctrl.start_cue(c3)                         # Apri: la finestra di uscita compare (a schermo intero se c'è un 2° schermo)
    run(0.3)
    assert w.output is not None and w.output.isVisible()
    assert w.output.isFullScreen() == (len(QApplication.screens()) > 1)
    assert sh.settings["output_fullscreen"] is False
    w.output.hide()
    w._create_output()
    w.output.place_on_screen(None, True)
    run(0.2)
    assert w.output.isVisible()
    w.ctrl.start_cue(c1)
    run(0.2)
    assert w.output.isVisible() and not w.output.isFullScreen()
    assert sh.settings["output_fullscreen"] is False                    # l'impostazione non cambia
    w.ctrl.start_cue(c2)
    run(0.2)
    assert not w.output.isVisible()
    w.ctrl.start_cue(c2)                         # uscita nascosta: Chiudi non la riapre
    w.ctrl.start_cue(c1)
    run(0.2)
    assert not w.output.isVisible()
    w.output.place_on_screen(None, True)         # a schermo intero: Chiudi la nasconde, nessuna finestra resta
    run(0.2)
    w.ctrl.start_cue(c2)
    run(0.2)
    assert not w.output.isVisible() and not w.output.isFullScreen()
    w._drop_output()                             # uscita mai creata: Chiudi non la crea
    w.ctrl.start_cue(c2)
    run(0.2)
    assert w.output is None or not w.output.isVisible()
    w.show_data.dirty = False


def t_rotation(w):
    """Rotazione di video e immagini: campo dopo il crop, pulsanti ±90°, angoli ruotati attorno al centro,
    disegno in uscita, preset e keyframe."""
    from PySide6.QtCore import QRectF
    from PySide6.QtGui import QColor, QImage, QPainter
    from PySide6.QtWidgets import QDoubleSpinBox, QPushButton
    from cuevivo import keyframes as kfm
    from cuevivo.video_output import Layer, layer_quad, draw_layer
    sh = Show()
    sh.settings["output_fullscreen"] = False
    c = Cue("image", number="1", name="R")
    sh.cues = [c]
    w._set_show(sh)
    ins = w.inspector
    ins.set_cue(c)
    ins.tabs.setCurrentIndex(ins._tab_keys.index("Video / Immagine"))
    run(0.2)
    sp = [x for x in ins.findChildren(QDoubleSpinBox, "rotation_spin") if x.isVisible()][-1]
    b = [x for x in ins.findChildren(QPushButton) if x.text() == "↻ 90°"][-1]
    b.click()
    assert c.rotation == 90.0, c.rotation
    sp.setValue(45.0)
    assert c.rotation == 45.0
    # angoli: ruotati attorno al centro
    c.rotation = 90.0
    lay = Layer(c.id, 1, 0, "fit", c)
    q = layer_quad(lay, QRectF(0, 0, 200, 100), 400, 300)
    tl = q[0]
    assert abs(tl.x() - 150) < 1e-6 and abs(tl.y() - (-50)) < 1e-6, (tl.x(), tl.y())   # alto-sx → in alto a destra
    # disegno: immagine larga ruotata di 90° diventa alta
    img = QImage(200, 100, QImage.Format_ARGB32)
    img.fill(QColor(255, 0, 0))
    out = QImage(400, 400, QImage.Format_ARGB32)
    out.fill(QColor(0, 0, 0))
    c.fit, c.rotation = "native", 90.0
    lay = Layer(c.id, 1, 0, "native", c)
    p = QPainter(out)
    draw_layer(p, lay, img, 400, 400, (400, 400))
    p.end()
    assert QColor(out.pixel(200, 120)).red() > 200 and QColor(out.pixel(120, 200)).red() < 50
    # preset e keyframe
    assert "rotation" in c.preset_values("visual") and "rotation" in kfm.VIS_NUM
    a = kfm.visual_values(c, kfm.BASE)
    b2 = dict(a, rotation=180.0)
    assert abs(kfm.interp_visual(a, b2, 0.5)["rotation"] - 135.0) < 1e-6
    c.rotation = 0.0
    w.show_data.dirty = False


def t_grid_push_toggle(w):
    """Pulsanti del GRID: Pushbutton (attiva finché premuto, al rilascio stop con il fade out e cue «al rilascio»,
    anche da scorciatoia) e Toggle; etichetta sulla casella e scelta nell'ispettore."""
    from PySide6.QtCore import QEvent, Qt
    from PySide6.QtGui import QKeyEvent
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
    sh = Show()
    sh.settings["output_fullscreen"] = False
    w._set_show(sh)
    run(0.2)
    w.add_panel("grid")
    run(0.2)
    lst = w.show_data.current
    w.grid_add_files([tone(f"push{i}.wav", sec=8, freq=300 + 80 * i) for i in range(3)], [0, 0, 0])
    run(0.2)
    a, b, c = lst.cues[:3]
    w.grid.set_editing(False)

    def alive(cue):
        i = w.ctrl.instances.get(cue.id)
        return i is not None and not i.done and not getattr(i, "user_stopped", False)
    a.fade_out = 0.4
    w.grid_set_button(a, "push")
    a.grid_release = b.id
    cv = w.grid.canvas
    r = cv.cell_rect(*a.grid_pos[1:]).center().toPoint()
    QTest.mousePress(cv, Qt.LeftButton, Qt.NoModifier, r)
    run(0.3)
    assert alive(a) and not alive(b)
    QTest.mousePress(cv, Qt.LeftButton, Qt.NoModifier, r)          # ripetizione mentre è premuto: niente
    run(0.1)
    assert alive(a)
    QTest.mouseRelease(cv, Qt.LeftButton, Qt.NoModifier, r)
    run(0.1)
    ia = w.ctrl.instances.get(a.id)
    assert ia is not None and ia.user_stopped                          # si ferma con il fade out
    assert wait_until(lambda: alive(b), 3)                              # e parte la cue «al rilascio»
    assert wait_until(lambda: a.id not in w.ctrl.instances or w.ctrl.instances[a.id].done, 3)
    w.ctrl.stop_all(0)
    run(0.3)
    # da scorciatoia: premuto = attiva, rilasciato = stop
    w.set_hotkey(a, "Q")
    run(0.1)
    w._hotkey_fired(a.id)
    run(0.2)
    assert alive(a)
    QApplication.sendEvent(w, QKeyEvent(QEvent.KeyRelease, Qt.Key_Q, Qt.NoModifier))
    run(0.1)
    assert w.ctrl.instances[a.id].user_stopped
    w.ctrl.stop_all(0)
    run(0.3)
    # da MIDI: il Note On avvia, il Note Off della stessa nota (o Note On a velocità 0) ferma, senza configurare altro
    try:
        import mido
    except ImportError:
        mido = None
    if mido is not None:
        a.grid_release = ""
        a.midi = "note 1 60"
        for off in (mido.Message("note_off", channel=0, note=60),
                    mido.Message("note_on", channel=0, note=60, velocity=0)):
            w.midi._cb(mido.Message("note_on", channel=0, note=60, velocity=100), "")
            run(0.2)
            assert alive(a)
            w.midi._cb(mido.Message("note_off", channel=0, note=61), "")        # altra nota: niente
            run(0.1)
            assert alive(a)
            w.midi._cb(off, "")
            run(0.1)
            assert w.ctrl.instances[a.id].user_stopped
            w.ctrl.stop_all(0)
            run(0.3)
        # con un CC: valore > 0 = premuto, 0 = rilasciato
        a.midi = "cc 1 20"
        w.midi._cb(mido.Message("control_change", channel=0, control=20, value=127), "")
        run(0.2)
        assert alive(a)
        w.midi._cb(mido.Message("control_change", channel=0, control=20, value=0), "")
        run(0.1)
        assert w.ctrl.instances[a.id].user_stopped
        w.ctrl.stop_all(0)
        run(0.3)
        a.midi = ""
    # gruppo Pushbutton: al rilascio ogni sua cue sfuma con il proprio fade out
    grp = Cue("group", number="90", name="PG", group_mode="all")
    mem = Cue("audio", number="91", name="PM", file=tone("push_g.wav", sec=8), group=grp.id, fade_out=1.5)
    lst.cues.extend([grp, mem])
    w._grid_sync(force=True)
    run(0.2)
    w.grid_set_button(grp, "push")
    w.grid_activate(grp)
    assert wait_until(lambda: alive(mem), 3)
    w.grid_release(grp)
    run(0.5)
    im = w.ctrl.instances.get(mem.id)
    assert im is not None and im.user_stopped and not im.done           # sta ancora sfumando (1,5 s)
    assert wait_until(lambda: mem.id not in w.ctrl.instances or w.ctrl.instances[mem.id].done, 4)
    w.ctrl.stop_all(0)
    run(0.3)
    # «Al rilascio avvia» con attesa: parte solo dopo il fade out delle cue del gruppo; ripremendo prima, non parte
    grp.grid_release = b.id
    grp.grid_release_wait = True
    w.grid_activate(grp)
    assert wait_until(lambda: alive(mem), 3)
    w.grid_release(grp)
    run(0.6)
    playing = lambda c: c.id in w.ctrl.instances and not w.ctrl.instances[c.id].done   # noqa: E731
    assert not alive(b) and playing(mem)                                # sta ancora sfumando
    assert wait_until(lambda: alive(b), 4)
    assert not playing(mem)
    w.ctrl.stop_all(0)
    run(0.3)
    w.grid_activate(grp)
    assert wait_until(lambda: alive(mem), 3)
    w.grid_release(grp)
    run(0.3)
    w.grid_activate(grp)                                               # ripremuto durante il fade: niente B
    run(2.0)
    assert not alive(b)
    w.grid_release(grp)
    grp.grid_release_wait = False
    w.ctrl.stop_all(0)
    run(0.3)
    # Toggle: premi = avvia, premi di nuovo = ferma
    lst.grid_click = "start"
    w.grid_set_button(c, "toggle")
    w.grid_activate(c)
    run(0.2)
    assert alive(c)
    w.grid_activate(c)
    run(0.1)
    assert not alive(c)
    w.ctrl.stop_all(0)
    run(0.2)
    w.show_data.dirty = False


def t_grid_move_between(w):
    """GRID: «Sposta in» (altro PANEL, MAIN, gruppo di questo o di un altro PANEL) e trascinamento sul tab di
    un'altra lista o sulla barra del gruppo aperto; un gruppo si sposta con tutte le sue cue."""
    from PySide6.QtCore import QEvent, QPointF, Qt
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtWidgets import QMenu
    sh = Show()
    sh.settings["output_fullscreen"] = False
    main_a = Cue("audio", number="1", name="A")
    sh.cues = [main_a]
    w._set_show(sh)
    run(0.1)
    w.add_panel("grid")
    w.add_panel("grid")
    run(0.1)
    p1, p2 = sh.lists[1], sh.lists[2]
    x = Cue("memo", number="10", name="X")
    y = Cue("memo", number="11", name="Y")
    g = Cue("group", number="12", name="G")
    m1 = Cue("memo", number="13", name="M1", group=g.id)
    m2 = Cue("memo", number="14", name="M2", group=g.id)
    p1.cues[:] = [x, y, g, m1, m2]
    h = Cue("group", number="20", name="H")
    hm = Cue("memo", number="21", name="HM", group=h.id)
    p2.cues[:] = [h, hm]
    w.show_list(2)
    w._grid_sync(force=True)
    w.show_list(1)
    w._grid_sync(force=True)
    run(0.1)
    # menu «Sposta in»: gruppi di questo PANEL, le altre liste, i gruppi delle altre liste
    m = QMenu()
    w.grid._fill_move(m, x)
    texts = [a.text() for a in m.actions()] + [a.text() for a in m.actions() if a.menu() for a in a.menu().actions()]
    assert any("G" in t and "◫" in t for t in texts) and any(p2.name in t for t in texts) and any(sh.lists[0].name in t for t in texts), texts
    m = QMenu()
    w.grid._fill_move(m, g)                                       # un gruppo: niente gruppi di destinazione
    assert not any("◫" in a.text() for a in m.actions()), [a.text() for a in m.actions()]
    # in un altro PANEL GRID: prende una casella libera
    assert w.move_cue_to(x, 2)
    assert x in p2.cues and x not in p1.cues and len(x.grid_pos) == 3
    # un gruppo si porta dietro le sue cue
    assert w.move_cue_to(g, 2)
    assert [c.id for c in p2.cues if c.group == g.id] == [m1.id, m2.id] and g in p2.cues
    assert not any(c in p1.cues for c in (g, m1, m2))
    i = p2.cues.index(g)
    assert p2.cues[i + 1:i + 3] == [m1, m2]
    # nel gruppo di un'altra lista; un gruppo non entra in un gruppo
    assert w.move_cue_to(y, group=h)
    assert y in p2.cues and y.group == h.id and y.grid_pos == []
    assert not w.move_cue_to(g, group=h)
    # nella MAIN: in fondo, fuori dal gruppo
    assert w.move_cue_to(y, 0)
    assert sh.lists[0].cues[-1] is y and y.group == ""
    # trascinamento (in ⚙ Opzioni) sul tab della MAIN
    w.show_list(2)
    w._grid_sync(force=True)
    run(0.1)
    w.grid.set_editing(True)
    cv = w.grid.canvas
    bar = w.list_tabs.bar

    def drag(cue, gpos):
        r = cv.cell_rect(*cue.grid_pos[1:]).center()
        cv.mousePressEvent(QMouseEvent(QEvent.MouseButtonPress, r, cv.mapToGlobal(r), Qt.LeftButton, Qt.LeftButton, Qt.NoModifier))
        lp = QPointF(cv.mapFromGlobal(gpos))
        cv.mouseMoveEvent(QMouseEvent(QEvent.MouseMove, lp, QPointF(gpos), Qt.NoButton, Qt.LeftButton, Qt.NoModifier))
        cv.mouseReleaseEvent(QMouseEvent(QEvent.MouseButtonRelease, lp, QPointF(gpos), Qt.LeftButton, Qt.NoButton, Qt.NoModifier))
        run(0.1)
    # finestra larga: il tab della MAIN deve essere visibile nella barra (con caratteri larghi la barra scorre)
    _old_size = w.size()
    w.resize(max(w.width(), 1700), w.height())
    run(0.2)
    w._update_tabs()
    run(0.1)
    if not bar.rect().contains(bar.tabRect(0).center()):
        bar.setUsesScrollButtons(False)
        bar.setElideMode(Qt.ElideRight)
        run(0.1)
    info = (bar.isVisible(), bar.rect(), bar.tabRect(0), bar.count(), sh.view, w.width())
    assert bar.rect().contains(bar.tabRect(0).center()), info
    drag(x, bar.mapToGlobal(bar.tabRect(0).center()))
    assert x in sh.lists[0].cues and x not in p2.cues, info
    # gruppo aperto: la casella trascinata sulla barra del gruppo esce dal gruppo
    w.grid.open_group(h)
    run(0.1)
    hm_cell = next(k for k, v in w.grid.cue_map().items() if v is hm)
    r = cv.cell_rect(*hm_cell[1:]).center()
    gb = w.grid.group_bar
    gpos = gb.mapToGlobal(gb.rect().center())
    cv.mousePressEvent(QMouseEvent(QEvent.MouseButtonPress, r, cv.mapToGlobal(r), Qt.LeftButton, Qt.LeftButton, Qt.NoModifier))
    lp = QPointF(cv.mapFromGlobal(gpos))
    cv.mouseMoveEvent(QMouseEvent(QEvent.MouseMove, lp, QPointF(gpos), Qt.NoButton, Qt.LeftButton, Qt.NoModifier))
    cv.mouseReleaseEvent(QMouseEvent(QEvent.MouseButtonRelease, lp, QPointF(gpos), Qt.LeftButton, Qt.NoButton, Qt.NoModifier))
    run(0.1)
    assert hm.group == "" and hm in p2.cues
    w.grid.close_group()
    run(0.1)
    # tenuta sul tab di un altro GRID: lo apre, e la si lascia in una casella libera (il gruppo con le sue cue)
    r = cv.cell_rect(*g.grid_pos[1:]).center()
    cv.mousePressEvent(QMouseEvent(QEvent.MouseButtonPress, r, cv.mapToGlobal(r), Qt.LeftButton, Qt.LeftButton, Qt.NoModifier))
    gpos = bar.mapToGlobal(bar.tabRect(1).center())
    lp = QPointF(cv.mapFromGlobal(gpos))
    cv.mouseMoveEvent(QMouseEvent(QEvent.MouseMove, lp, QPointF(gpos), Qt.NoButton, Qt.LeftButton, Qt.NoModifier))
    assert wait_until(lambda: sh.view == 1, 3)
    assert w.grid.lst is p1
    free = next((0, rr, cc) for rr in range(p1.grid_rows) for cc in range(p1.grid_cols)
                if (0, rr, cc) not in w.grid.cue_map())
    lp = cv.cell_rect(*free[1:]).center()
    cv.mouseMoveEvent(QMouseEvent(QEvent.MouseMove, lp, cv.mapToGlobal(lp), Qt.NoButton, Qt.LeftButton, Qt.NoModifier))
    cv.mouseReleaseEvent(QMouseEvent(QEvent.MouseButtonRelease, lp, cv.mapToGlobal(lp), Qt.LeftButton, Qt.NoButton, Qt.NoModifier))
    run(0.1)
    assert g in p1.cues and list(g.grid_pos) == list(free) and m1.group == g.id and m1 in p1.cues, (g.grid_pos, free)
    w.move_cue_to(g, 2)
    w.show_list(2)
    w._grid_sync(force=True)
    # Ctrl + trascina = duplica: la copia va nella lista di arrivo, l'originale resta (un gruppo con le sue cue)
    run(0.1)
    n2 = len(p2.cues)
    r = cv.cell_rect(*g.grid_pos[1:]).center()
    cv.mousePressEvent(QMouseEvent(QEvent.MouseButtonPress, r, cv.mapToGlobal(r), Qt.LeftButton, Qt.LeftButton, Qt.ControlModifier))
    gpos = bar.mapToGlobal(bar.tabRect(0).center())
    lp = QPointF(cv.mapFromGlobal(gpos))
    cv.mouseMoveEvent(QMouseEvent(QEvent.MouseMove, lp, QPointF(gpos), Qt.NoButton, Qt.LeftButton, Qt.ControlModifier))
    cv.mouseReleaseEvent(QMouseEvent(QEvent.MouseButtonRelease, lp, QPointF(gpos), Qt.LeftButton, Qt.NoButton, Qt.ControlModifier))
    run(0.1)
    assert len(p2.cues) == n2 and g in p2.cues
    main = sh.lists[0].cues
    gc = [c for c in main if c.type == "group" and c.name == "G"]
    assert len(gc) == 1 and gc[0] is not g and gc[0].id != g.id
    kids = [c for c in main if c.group == gc[0].id]
    assert [c.name for c in kids] == ["M1", "M2"] and all(k.id not in (m1.id, m2.id) for k in kids)
    # Ctrl + trascina su una casella libera dello stesso GRID: copia lì
    free = next((0, rr, cc) for rr in range(p2.grid_rows) for cc in range(p2.grid_cols)
                if (0, rr, cc) not in w.grid.cue_map())
    r = cv.cell_rect(*hm.grid_pos[1:]).center()
    lp = cv.cell_rect(*free[1:]).center()
    cv.mousePressEvent(QMouseEvent(QEvent.MouseButtonPress, r, cv.mapToGlobal(r), Qt.LeftButton, Qt.LeftButton, Qt.ControlModifier))
    cv.mouseMoveEvent(QMouseEvent(QEvent.MouseMove, lp, cv.mapToGlobal(lp), Qt.NoButton, Qt.LeftButton, Qt.ControlModifier))
    cv.mouseReleaseEvent(QMouseEvent(QEvent.MouseButtonRelease, lp, cv.mapToGlobal(lp), Qt.LeftButton, Qt.NoButton, Qt.ControlModifier))
    run(0.1)
    cp = w.grid.cell_cue(free)
    assert cp is not None and cp is not hm and cp.name == "HM" and hm in p2.cues
    w.grid.set_editing(False)
    # fuori da Opzioni: trascina = sposta (la cue parte al rilascio del clic); Pushbutton solo con Shift
    w.show_list(2)
    w._grid_sync(force=True)
    run(0.1)

    def press_move_release(cue, lp, mods=Qt.NoModifier):
        r = cv.cell_rect(*cue.grid_pos[1:]).center()
        cv.mousePressEvent(QMouseEvent(QEvent.MouseButtonPress, r, cv.mapToGlobal(r), Qt.LeftButton, Qt.LeftButton, mods))
        cv.mouseMoveEvent(QMouseEvent(QEvent.MouseMove, lp, cv.mapToGlobal(lp), Qt.NoButton, Qt.LeftButton, mods))
        cv.mouseReleaseEvent(QMouseEvent(QEvent.MouseButtonRelease, lp, cv.mapToGlobal(lp), Qt.LeftButton, Qt.NoButton, mods))
        run(0.1)

    def free_cell():
        return next((0, rr, cc) for rr in range(p2.grid_rows) for cc in range(p2.grid_cols)
                    if (0, rr, cc) not in w.grid.cue_map())
    f = free_cell()
    press_move_release(hm, cv.cell_rect(*f[1:]).center())
    assert list(hm.grid_pos) == list(f)
    hm.grid_button = "push"
    before = list(hm.grid_pos)
    f = free_cell()
    press_move_release(hm, cv.cell_rect(*f[1:]).center())
    assert list(hm.grid_pos) == before                              # Pushbutton: senza Shift non si sposta
    w.grid_release(hm)
    press_move_release(hm, cv.cell_rect(*f[1:]).center(), Qt.ShiftModifier)
    assert list(hm.grid_pos) == list(f)
    hm.grid_button = ""
    w.ctrl.stop_all(0)
    run(0.2)
    # lista: «Sposta in» con il solo gruppo selezionato porta con sé le sue cue
    w.show_list(2)
    w.grid_set_kind = None
    w.set_panel_kind(2, "list")
    run(0.1)
    w._select_rows([p2.cues.index(g)])
    w.move_cues_to(1)
    assert g in p1.cues and m1 in p1.cues and m2 in p1.cues and m1.group == g.id
    w.show_data.dirty = False
    w.resize(_old_size)
    run(0.1)


def t_list_ctrl_copy(w):
    """Lista: Ctrl + trascina duplica (un gruppo con le sue cue; dentro un gruppo la copia ne diventa membro)."""
    import json
    from PySide6.QtCore import QMimeData, QModelIndex, Qt
    from cuevivo.ui_cuelist import ROW_MIME
    sh = Show()
    sh.settings["output_fullscreen"] = False
    a = Cue("memo", number="1", name="A")
    g = Cue("group", number="2", name="G")
    m1 = Cue("memo", number="3", name="M1", group=g.id)
    b = Cue("memo", number="4", name="B")
    sh.cues = [a, g, m1, b]
    w._set_show(sh)
    run(0.1)
    md = QMimeData()
    md.setData(ROW_MIME, json.dumps([0]).encode())
    w.model.dropMimeData(md, Qt.CopyAction, 4, 0, QModelIndex())      # A copiata in fondo
    names = [c.name for c in sh.cues]
    assert names == ["A", "G", "M1", "B", "A"], names
    assert sh.cues[4] is not a and sh.cues[4].number not in ("1", "2", "3", "4")
    md = QMimeData()
    md.setData(ROW_MIME, json.dumps([1]).encode())
    w.model.dropMimeData(md, Qt.CopyAction, 0, 0, QModelIndex())      # il gruppo copiato in cima, con le sue cue
    assert [c.name for c in sh.cues[:3]] == ["G", "M1", "A"], [c.name for c in sh.cues]
    assert sh.cues[0] is not g and sh.cues[1].group == sh.cues[0].id and sh.cues[1] is not m1
    md = QMimeData()
    md.setData(ROW_MIME, json.dumps([5]).encode())                     # B dentro il gruppo originale
    gi = sh.cues.index(g)
    w.model.dropMimeData(md, Qt.CopyAction, gi + 2, 0, QModelIndex())
    assert sh.cues[gi + 2].name == "B" and sh.cues[gi + 2].group == g.id and b.group == ""
    md = QMimeData()
    md.setData(ROW_MIME, json.dumps([2]).encode())                     # senza Ctrl: si sposta (come prima)
    n = len(sh.cues)
    w.model.dropMimeData(md, Qt.MoveAction, n, 0, QModelIndex())
    assert len(sh.cues) == n
    w.show_data.dirty = False


def t_list_drop_other_lists(w):
    """Lista: cue trascinate sui tab di altri PANEL / GRID (anche aperti tenendole sopra), manina durante il
    trascinamento; Opzioni e BLIND non allargano il GRID."""
    import json
    from PySide6.QtCore import QMimeData, QModelIndex, Qt
    from cuevivo.ui_cuelist import CUES_MIME, hand_pixmap
    assert not hand_pixmap().isNull() and not hand_pixmap(True).isNull()
    from cuevivo.ui_cuelist import drag_image
    pm, hot = drag_image(3, with_hand=True)                         # Wayland: la manina segue il puntatore
    assert not pm.isNull() and pm.width() > 32 and (hot.x(), hot.y()) == (14, 14)
    pm2, _hot2 = drag_image(1, copy=True)
    assert pm2.width() < pm.width()
    sh = Show()
    sh.settings["output_fullscreen"] = False
    a = Cue("memo", number="1", name="A")
    g = Cue("group", number="2", name="G")
    gm = Cue("memo", number="3", name="GM", group=g.id)
    b = Cue("memo", number="4", name="B")
    sh.cues = [a, g, gm, b]
    w._set_show(sh)
    run(0.1)
    w.add_panel("grid")
    w.add_panel("list")
    run(0.1)
    grid, pl = sh.lists[1], sh.lists[2]
    pl.cues[:] = [Cue("memo", number="10", name="P1"), Cue("memo", number="11", name="P2")]
    w.show_list(0)
    run(0.1)
    md = w.model.mimeData([w.model.index(1, 0)])
    info = json.loads(bytes(md.data(CUES_MIME)).decode())
    assert info["list"] == sh.lists[0].id and info["ids"] == [g.id]
    w.list_tabs.cuesDropped.emit(1, [g.id], False)                     # gruppo sul tab del GRID
    run(0.1)
    assert g in grid.cues and gm in grid.cues and gm.group == g.id and g not in sh.lists[0].cues
    assert len(g.grid_pos) == 3
    w.list_tabs.cuesDropped.emit(2, [a.id], True)                      # Ctrl: copia sul tab del PANEL
    run(0.1)
    assert a in sh.lists[0].cues and [c.name for c in pl.cues] == ["P1", "P2", "A"]
    # tenute sopra il tab: il PANEL si apre e la cue va alla riga di rilascio
    w.show_list(2)
    run(0.1)
    md = QMimeData()
    md.setData(CUES_MIME, json.dumps({"list": sh.lists[0].id, "ids": [b.id]}).encode())
    w.model.dropMimeData(md, Qt.MoveAction, 1, 0, QModelIndex())
    run(0.1)
    assert [c.name for c in pl.cues] == ["P1", "B", "P2", "A"], [c.name for c in pl.cues]
    assert b not in sh.lists[0].cues
    # Opzioni e BLIND non cambiano la larghezza del GRID
    w.show_list(1)
    run(0.2)
    gp = w.grid
    old_size = w.size()
    w.resize(1600, 900)
    run(0.3)
    w0, m0 = gp.width(), gp.minimumSizeHint().width()
    gp.set_editing(True)
    run(0.2)
    # la larghezza minima delle Opzioni dipende dai font del sistema: conta che il GRID non si allarghi
    assert gp.minimumSizeHint().width() < w0 and abs(gp.width() - w0) <= 2, (w0, gp.width(), gp.minimumSizeHint().width())
    gp.set_editing(False)
    gp.blind.setChecked(True)
    run(0.2)
    assert abs(gp.width() - w0) <= 2 and gp.minimumSizeHint().width() <= m0 + 60, (w0, gp.width(), m0, gp.minimumSizeHint().width())
    gp.blind.setChecked(False)
    w.resize(old_size)
    w.show_data.dirty = False


def t_fx_dsp():
    """Effetti interni: EQ (banda, passa-alto 24 dB/oct, curva), compressore, gate, delay, riverbero; il rack
    conserva lo stato quando cambiano i parametri e rispetta ordine e bypass."""
    import numpy as _np
    from cuevivo import dsp
    SR = dsp.SR

    def sine(f, db, sec=1.0):
        t = _np.arange(int(SR * sec)) / SR
        s = (10 ** (db / 20) * _np.sin(2 * _np.pi * f * t)).astype(_np.float32)
        return _np.repeat(s[:, None], 2, axis=1)

    def run_rack(r, x, blk=512):
        return _np.concatenate([r.process(x[i:i + blk]) for i in range(0, len(x), blk)])

    def rms(y):
        y = y[len(y) // 2:]
        return 20 * _np.log10(_np.sqrt((y ** 2).mean()) + 1e-12)
    assert dsp.available()
    eq = dsp.new_fx("eq")
    eq["bands"][2]["g"] = 6.0
    x = sine(1000, -20)
    assert abs(rms(run_rack(dsp.Rack([eq], 2), x)) - rms(x) - 6.0) < 0.2
    eq = dsp.new_fx("eq")
    eq.update(hpf_on=True, hpf_slope=24, hpf_f=200)
    x = sine(50, -20)
    assert rms(run_rack(dsp.Rack([eq], 2), x)) - rms(x) < -40
    resp = dsp.eq_response(dsp.params(eq), [200, 2000])
    assert abs(resp[0] + 3.0) < 0.2 and abs(resp[1]) < 0.2, resp
    comp = dsp.new_fx("comp")
    comp.update(thr=-20, ratio=4, knee=0)
    r = dsp.Rack([comp], 2)
    x = sine(1000, -8)
    y = run_rack(r, x)
    assert abs((rms(x) - rms(y)) - 9.0) < 0.5 and abs(r.meter(comp["id"])["gr"] + 9.0) < 0.5
    gate = dsp.new_fx("gate")
    gate.update(thr=-40, range=-60)
    r = dsp.Rack([gate], 2)
    assert rms(run_rack(r, sine(1000, -60))) < -110 and not r.meter(gate["id"])["open"]
    x = sine(1000, -20)
    assert abs(rms(run_rack(r, x)) - rms(x)) < 0.1 and r.meter(gate["id"])["open"]
    dl = dsp.new_fx("delay")
    dl.update(time=100, feedback=50, lp=20000, hp=10)
    x = _np.zeros((SR, 2), _np.float32)
    x[0] = 1.0
    y = run_rack(dsp.Rack([dl], 2), x)
    pk = sorted(_np.argsort(-_np.abs(y[:, 0]))[:3])
    assert pk == [4800, 9600, 14400], pk
    rv = dsp.new_fx("reverb")
    rv.update(decay=1.5, predelay=0)
    x = _np.zeros((SR * 3, 2), _np.float32)
    x[:480] = _np.random.default_rng(1).standard_normal((480, 2)) * 0.5
    y = run_rack(dsp.Rack([rv], 2), x)
    lv = [20 * _np.log10(_np.sqrt((y[int(t * SR):int(t * SR) + 2400] ** 2).mean()) + 1e-12) for t in (0.1, 1.0, 2.0)]
    assert lv[0] > -40 and lv[0] > lv[1] > lv[2] and lv[0] - lv[2] > 50, lv
    # rack: stato conservato, ordine e bypass, tipi non ammessi ignorati
    r = dsp.Rack([gate, comp, rv], 2, dsp.CUE_FX)
    assert [f for f, _on in r.order] == [gate["id"], comp["id"]]
    p_comp = r.procs[comp["id"]]
    comp2 = dict(comp, thr=-10.0)
    r.update([dict(comp2, on=False), gate])
    assert r.procs[comp["id"]] is p_comp and p_comp.p["thr"] == -10.0
    assert [o for o in r.order] == [(comp["id"], False), (gate["id"], True)]


def t_fx_engine(w):
    """Rack della cue e bus effetti nel motore: mandata al bus con riverbero, coda che continua dopo la fine
    della cue, secondo STOP che spegne le code, preset audio con rack e mandate, preset del bus, scheda
    Effetti e finestre dei parametri."""
    from cuevivo import dsp
    from cuevivo.buses import BusView, new_bus
    from cuevivo.ui_fx import _WINDOWS, BusDialog, RackEditor
    sh = Show()
    sh.settings["output_fullscreen"] = False
    c = Cue("audio", number="1", name="FX", file=tone("fx.wav", sec=1.0))
    sh.cues = [c]
    w._set_show(sh)
    run(0.2)
    b = new_bus(sh, "Rev", ("reverb",))
    b["fx"][0]["decay"] = 3.0
    c.fx = [dsp.new_fx("comp")]
    c.fx[0]["thr"] = -30.0
    c.sends = [{"bus": b["id"], "db": 0.0, "pre": False}]
    sh.dirty = True
    assert wait_until(lambda: b["id"] in w.ctrl.audio.buses, 5)
    w.ctrl.start_cue(c)
    run(0.5)
    inst = w.ctrl.instances[c.id]
    assert inst.voice.fx is not None and inst.voice.sends and inst.voice.sends[0][0] == b["id"]
    assert inst.voice.fx.meter(c.fx[0]["id"])["gr"] < -3.0            # il compressore lavora
    assert max(w.ctrl.audio.bus_meter(b["id"])) > 0.01                   # il bus riceve la mandata
    # parametri cambiati mentre suona: valgono subito, senza ricreare il rack
    rk = inst.voice.fx
    c.fx[0]["thr"] = -6.0
    run(0.3)
    assert inst.voice.fx is rk and rk.procs[c.fx[0]["id"]].p["thr"] == -6.0
    assert wait_until(lambda: c.id not in w.ctrl.instances, 3)
    run(0.2)
    rt = w.ctrl.audio.buses[b["id"]]
    assert rt.silent < rt.IDLE and max(w.ctrl.audio.bus_meter(b["id"])) > 0.003   # la coda del riverbero continua
    w.ctrl.stop_all(0)                                                    # STOP senza cue: si spengono le code
    assert wait_until(lambda: max(w.ctrl.audio.bus_meter(b["id"])) < 0.003, 4)
    # preset audio della cue: rack e mandate
    c.preset_dict("audio")["Secco"] = c.preset_values("audio")
    c.preset_dict("audio")["Secco"]["fx"] = []
    c.preset_dict("audio")["Secco"]["sends"] = []
    assert c.apply_preset("audio", "Secco") and c.fx == [] and c.sends == []
    # preset del bus
    bv = BusView(b)
    bv.preset_dict("bus")["Lungo"] = bv.preset_values("bus")
    b["fx"][0]["decay"] = 0.5
    b["level_db"] = -6.0
    assert bv.apply_preset("bus", "Lungo") and b["fx"][0]["decay"] == 3.0 and b["level_db"] == 0.0
    # interfaccia: scheda Effetti, rack, finestra in sovrimpressione, finestra dei bus
    ins = w.inspector
    ins.set_cue(None)
    ins.set_cue(c)
    ins.tabs.setCurrentIndex(ins._tab_keys.index("Effetti"))
    run(0.2)
    rack = [x for x in ins.findChildren(RackEditor) if x.isVisible()][-1]
    rack.add("gate")
    run(0.1)
    assert [f["type"] for f in c.fx] == ["gate"]
    win = _WINDOWS.get((("cue", c.id), c.fx[0]["id"]))
    assert win is not None and win.isVisible()
    win._set("thr", -33.0)
    assert c.fx[0]["thr"] == -33.0
    win.close()
    run(0.1)
    d = w.bus_dialog()
    run(0.2)
    assert isinstance(d, BusDialog) and d.list.count() == 1
    d.add(("delay",), "Delay")
    run(0.1)
    assert len(sh.settings["buses"]) == 2 and sh.settings["buses"][1]["fx"][0]["type"] == "delay"
    run(0.3)
    assert sh.settings["buses"][1]["id"] in w.ctrl.audio.buses
    d.close()
    # salvato e riaperto
    path = os.path.join(TMP, "fx.cueshow")
    sh.save(path)
    sh2 = Show.load(path)
    assert len(sh2.settings["buses"]) == 2 and sh2.cues[0].fx[0]["type"] == "gate"
    w.show_data.dirty = False


def t_fx_gui_diag(w):
    """EQ: punti delle bande trascinabili e Q con la rotella; gate e compressore con curva e vumeter
    d'ingresso e uscita; Aiuto › Diagnostica con carico, buffer audio ed errori del motore."""
    from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
    from PySide6.QtGui import QMouseEvent, QWheelEvent
    from cuevivo import dsp
    from cuevivo.i18n import tr
    from cuevivo.ui_fx import DynGraph, EqCurve, LevelMeter, open_fx_window
    sh = Show()
    sh.settings["output_fullscreen"] = False
    c = Cue("audio", number="1", name="Dyn", file=tone("dyn.wav", sec=5))
    sh.cues = [c]
    w._set_show(sh)
    run(0.2)
    c.fx = [dsp.new_fx("eq"), dsp.new_fx("comp")]
    c.fx[1].update(thr=-30.0, ratio=4.0)
    changes = []
    eqw = open_fx_window(("cue", c.id), c.fx[0]["id"], "t", lambda: c.fx, lambda: changes.append(1), None, w)
    run(0.2)
    cv = eqw.findChild(EqCurve)
    b = dsp.params(c.fx[0])["bands"][2]
    p0 = QPointF(cv._x(float(b["f"])), cv._y(float(b["g"])))
    p1 = QPointF(cv._x(2000.0), cv._y(6.0))
    cv.mousePressEvent(QMouseEvent(QEvent.MouseButtonPress, p0, cv.mapToGlobal(p0), Qt.LeftButton, Qt.LeftButton, Qt.NoModifier))
    cv.mouseMoveEvent(QMouseEvent(QEvent.MouseMove, p1, cv.mapToGlobal(p1), Qt.NoButton, Qt.LeftButton, Qt.NoModifier))
    cv.mouseReleaseEvent(QMouseEvent(QEvent.MouseButtonRelease, p1, cv.mapToGlobal(p1), Qt.LeftButton, Qt.NoButton, Qt.NoModifier))
    nb = c.fx[0]["bands"][2]
    assert abs(nb["f"] - 2000) < 60 and abs(nb["g"] - 6.0) < 0.3 and changes, nb
    assert abs(eqw.band_rows[2]["g"].sp.value() - nb["g"]) < 0.01      # le caselle seguono il punto
    q0 = nb["q"]
    p2 = QPointF(cv._x(float(nb["f"])), cv._y(float(nb["g"])))
    cv.wheelEvent(QWheelEvent(p2, cv.mapToGlobal(p2), QPoint(0, 0), QPoint(0, 120), Qt.NoButton, Qt.NoModifier,
                              Qt.NoScrollPhase, False))
    assert c.fx[0]["bands"][2]["q"] > q0
    eqw.close()
    # RTA dell'ingresso nella finestra dell'EQ mentre la cue suona (tono a 440 Hz)
    w.ctrl.start_cue(c)
    run(0.5)

    def eq_meter(fid):
        inst = w.ctrl.instances.get(c.id)
        return inst.voice.fx.meter(fid) if inst is not None and inst.voice.fx is not None else {}
    eqw = open_fx_window(("cue", c.id), c.fx[0]["id"], "t", lambda: c.fx, lambda: None, eq_meter, w)
    assert wait_until(lambda: eqw.curve.rta is not None, 2)
    import numpy as _np
    fr, db = eqw.curve.rta
    assert 380 < fr[int(_np.argmax(db))] < 520, fr[int(_np.argmax(db))]
    eqw.close()
    w.ctrl.stop_all(0)
    run(0.2)
    # gate e compressore: curva, punto di lavoro e vumeter mentre suona
    w.ctrl.start_cue(c)
    run(0.6)

    def meter(fid):
        inst = w.ctrl.instances.get(c.id)
        return inst.voice.fx.meter(fid) if inst is not None and inst.voice.fx is not None else {}
    cw = open_fx_window(("cue", c.id), c.fx[1]["id"], "t", lambda: c.fx, lambda: None, meter, w)
    run(0.5)
    g = cw.findChild(DynGraph)
    ms = {m.label: m for m in cw.findChildren(LevelMeter)}
    assert g is not None and g.point is not None and g.point > -40
    assert ms[tr("In")].db > ms[tr("Out")].db and ms[tr("Rid.")].db < -3
    cw.close()
    w.ctrl.stop_all(0)
    run(0.2)
    # diagnostica
    w.ctrl.audio.note_error("prova", RuntimeError("errore di prova"))
    w.ctrl.message.emit("messaggio di prova")
    d = w.diagnostics_dialog()
    run(0.7)
    txt = d.text()
    assert tr("Processore") in txt and tr("Calcolo del blocco") in txt and "errore di prova" in txt \
        and "messaggio di prova" in txt, txt
    d.reset()
    d.close()
    w.show_data.dirty = False


def t_bus_sources_control(w):
    """Bus: trim di ogni cue sorgente, ingresso fisico con trim, cue «Controllo bus» (sfuma volume e parametri),
    Cambia preset con un bus come target, sorgenti nella finestra dei bus."""
    import numpy as _np
    from cuevivo.buses import BusView, new_bus
    from cuevivo.i18n import tr
    from cuevivo.ui_cuelist import C_TARGET
    from cuevivo.ui_fx import BusDialog
    sh = Show()
    sh.settings["output_fullscreen"] = False
    c = Cue("audio", number="1", name="Src", file=tone("bsrc.wav", sec=4))
    bc = Cue("buscontrol", number="2", name="BC")
    pc = Cue("preset", number="3", name="PC")
    sh.cues = [c, bc, pc]
    w._set_show(sh)
    run(0.2)
    b = new_bus(sh, "Rev", ("reverb",))
    c.sends = [{"bus": b["id"], "db": 0.0, "pre": False}]
    sh.dirty = True
    run(0.2)
    w.ctrl.start_cue(c)
    run(0.4)
    g0 = float(w.ctrl.instances[c.id].voice.sends[0][1].max())
    b["trims"][c.id] = -20.0                                             # trim della sorgente nel bus
    run(0.3)
    g1 = float(w.ctrl.instances[c.id].voice.sends[0][1].max())
    assert abs(g1 / g0 - 0.1) < 1e-3, (g0, g1)
    # vumeter delle sorgenti: livello mandato al bus da ogni cue (dopo il trim), anche nella finestra dei bus
    assert wait_until(lambda: max(w.ctrl.audio.bus_source_meters(b["id"]).get(c.id, [0])) > 0.01, 3)
    lvl_trim = max(w.ctrl.audio.bus_source_meters(b["id"])[c.id])
    b["trims"].pop(c.id)
    run(0.4)
    lvl_full = max(w.ctrl.audio.bus_source_meters(b["id"])[c.id])
    assert 0.05 < lvl_trim / lvl_full < 0.2, (lvl_trim, lvl_full)
    d = w.bus_dialog()
    run(0.5)
    assert c.id in d.src_meters and d.in_hmeter is not None
    assert wait_until(lambda: d.src_meters[c.id].dbs and max(d.src_meters[c.id].dbs) > -40, 3)
    assert d.in_hmeter.text() == "—"                        # ingresso fisico spento
    d.close()
    b["trims"][c.id] = -20.0
    w.ctrl.stop_all(0)
    run(0.2)
    w.ctrl.stop_all(0)
    run(0.3)
    # ingresso fisico (simulato: i campioni arrivano con push)
    b["input"] = {"on": True, "device": "", "ch": 1, "ch2": 0, "trim": -6.0}
    sh.dirty = True
    run(0.3)
    rt = w.ctrl.audio.buses[b["id"]]
    assert rt.live is not None and abs(rt.in_gain - 10 ** (-6 / 20)) < 1e-4
    for _ in range(30):
        rt.live.push(_np.full((512, 2), 0.5, _np.float32))
        run(0.011)
    assert max(w.ctrl.audio.bus_meter(b["id"])) > 0.05
    pk, _err = w.ctrl.audio.bus_input_meter(b["id"])
    assert pk is not None and max(pk) > 0.4
    d = w.bus_dialog()
    for _ in range(20):
        rt.live.push(_np.full((512, 2), 0.5, _np.float32))
        run(0.011)
    d._meter()
    assert d.in_hmeter.dbs and max(d.in_hmeter.dbs) > -12, d.in_hmeter.dbs     # 0,5 × trim −6 dB ≈ −12 dBFS
    assert not d.src_meters[c.id].dbs                       # la cue non suona: nessun livello
    d.close()
    b["input"]["on"] = False
    sh.dirty = True
    run(0.3)
    assert w.ctrl.audio.buses[b["id"]].live is None
    # cue Controllo bus: volume e decadimento del riverbero sfumano nella durata
    bc.bus_target = b["id"]
    bc.bus_set = {"level_db": -20.0, "fx": {b["fx"][0]["id"]: {"decay": 5.0}}}
    bc.fade_duration = 0.6
    w.ctrl.start_cue(bc)
    run(0.3)
    mid = w.ctrl.bus_spec(b)
    assert -20.0 < mid["level_db"] < 0.0 and 1.8 < mid["fx"][0]["decay"] < 5.0, mid["level_db"]
    assert wait_until(lambda: bc.id not in w.ctrl.instances, 2)
    run(0.1)
    end = w.ctrl.bus_spec(b)
    assert end["level_db"] == -20.0 and end["fx"][0]["decay"] == 5.0 and b["level_db"] == 0.0   # lo show non cambia
    assert wait_until(lambda: abs(w.ctrl.audio.buses[b["id"]].level - 0.1) < 1e-3
                      and w.ctrl.audio.buses[b["id"]].rack.procs[b["fx"][0]["id"]].p["decay"] == 5.0, 3)
    # Cambia preset con un bus come target
    bv = BusView(b)
    bv.preset_dict("bus")["Secco"] = dict(bv.preset_values("bus"), level_db=-6.0, mute=True)
    pc.target, pc.preset_audio, pc.fade_duration = "bus:" + b["id"], "Secco", 0.0
    w.ctrl.start_cue(pc)
    run(0.2)
    sp = w.ctrl.bus_spec(b)
    assert sp["level_db"] == -6.0 and sp["mute"] is True and w.ctrl.audio.buses[b["id"]].level == 0.0
    assert w.model.data(w.model.index(2, C_TARGET)) == tr("→ bus «{0}»", "Rev")
    assert w.model.data(w.model.index(1, C_TARGET)) == tr("→ bus «{0}»", "Rev")
    # finestra dei bus: sorgenti, «Ripristina»
    d = w.bus_dialog()
    run(0.3)
    assert isinstance(d, BusDialog)
    from PySide6.QtWidgets import QLabel, QPushButton
    assert any(lab.text() == c.label() for lab in d.findChildren(QLabel))
    rb = [x for x in d.findChildren(QPushButton) if x.text() == tr("Ripristina")]
    assert rb
    rb[0].click()
    run(0.3)
    assert b["id"] not in w.ctrl.bus_over and w.ctrl.audio.buses[b["id"]].level == 1.0
    d.close()
    # ispettore: scheda Controllo bus e bus tra i target di Cambia preset
    ins = w.inspector
    ins.set_cue(None)
    ins.set_cue(bc)
    run(0.2)
    assert "Controllo bus" in ins._tab_keys
    ins.set_cue(pc)
    run(0.2)
    w.show_data.dirty = False


def t_audio_cache():
    """Audio letto dal disco: la cache float32 (memmap) contiene lo stesso suono della decodifica in memoria, si
    riusa alla seconda apertura e conserva i dettagli sotto i 16 bit di un WAV a 24 bit."""
    import wave
    import numpy as _np
    from cuevivo import media
    path = tone("cache.wav", sec=2)
    a = media.decode_audio_cached(path, channels=1)
    ref = media.decode_audio(path, channels=1)
    assert isinstance(a, _np.memmap) and a.dtype == _np.float32 and a.shape == ref.shape, (type(a), a.shape, ref.shape)
    assert _np.abs(a[:, 0] - ref[:, 0] / 32768.0).max() < 2e-4
    key = media._cache_key(path, media.SR, 1)
    raw = os.path.join(media.audio_cache_dir(), key + ".f32")
    t0 = os.path.getmtime(raw)
    time.sleep(0.05)
    b = media.decode_audio_cached(path, channels=1)
    assert b.shape == a.shape and os.path.getsize(raw) == a.nbytes and os.path.getmtime(raw) >= t0
    # WAV a 24 bit con un segnale di ampiezza 1/2^20: a 16 bit sparirebbe, nella cache float32 resta
    p24 = os.path.join(TMP, "q24.wav")
    n = media.SR
    sig = (_np.sin(_np.arange(n) * 2 * _np.pi * 440 / media.SR) * 8).astype(_np.int32)   # ±8 su 2^23
    raw24 = b"".join(int(x & 0xFFFFFF).to_bytes(3, "little") for x in sig[:4800])
    with wave.open(p24, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(3)
        wf.setframerate(media.SR)
        wf.writeframes(raw24)
    c = media.decode_audio_cached(p24, channels=1)
    assert float(_np.abs(c).max()) > 0 and float(_np.abs(c).max()) < 1e-5, float(_np.abs(c).max())
    assert media.audio_memory([a, ref])[1] > 0


def t_video_engines(w):
    """Motori video: scelta automatica (senza GPU si usa il classico), fotogrammi del decoder convertiti solo
    quando servono (FrameRef), stessa geometria della GPU e del classico (crop, prospettiva, 4 angoli)."""
    from PySide6.QtCore import QPointF, QRectF
    from PySide6.QtGui import QImage
    from cuevivo import video_output as vo
    from cuevivo.video_quick import layer_matrix, quick_possible
    eng = vo.resolve_engine("auto")
    if not quick_possible():
        assert eng in ("gl", "raster")
    assert vo.resolve_engine("raster") == "raster"
    out = vo.make_output(w.comp, "raster")
    assert out.engine_name == "raster"
    txt, lev = vo.gpu_status(out)
    info = vo.gpu_info()
    assert lev == (2 if info is None or info["software"] else 1) and txt, (txt, lev)
    if info is not None:
        assert info["renderer"] in txt
    assert vo.gpu_record(("NVIDIA Corporation", "NVIDIA GeForce RTX 3060/PCIe/SSE2", "4.6"))["software"] is False
    assert vo.gpu_record(("Mesa", "llvmpipe (LLVM 20.1.2, 256 bits)", "4.5"))["software"] is True
    d = w.diagnostics_dialog()
    from cuevivo.i18n import tr
    assert tr("GPU") + ":" in d.text()
    d.close()
    out.detach()
    assert out.update not in w.comp.listeners
    out.close()
    out.deleteLater()
    # geometria: la matrice della GPU porta gli angoli del riquadro (dopo il crop) dove li porta il QPainter
    c = Cue("image", number="9")
    c.crop_l, c.crop_t, c.scale, c.rotation, c.off_x = 40, 20, 70.0, 12.0, 80
    c.warp = [[20, 0], [0, 10], [-15, 0], [0, 0]]
    lay = vo.Layer("k", 1, 1, "fit", c)
    img = QImage(400, 300, QImage.Format_RGB32)
    corners = [[0.05, 0.0], [0.95, 0.05], [1.0, 1.0], [0.0, 0.9]]
    W, H = 960, 540
    src, m = layer_matrix(lay, img, W, H, (1920, 1080), corners)
    _s, dst = vo.layer_geometry(lay, img, W, H, (1920, 1080))
    from PySide6.QtGui import QPolygonF, QTransform
    lt = QTransform()
    QTransform.quadToQuad(QPolygonF([dst.topLeft(), dst.topRight(), dst.bottomRight(), dst.bottomLeft()]),
                          vo.layer_quad(lay, dst, W, H, (1920, 1080)), lt)
    t = lt * vo.corner_transform(W, H, corners)
    for u, v_ in ((0, 0), (1, 0), (1, 1), (0, 1), (0.3, 0.7)):
        a = m.map(QPointF(u * src.width(), v_ * src.height()))
        b = t.map(QPointF(dst.x() + u * dst.width(), dst.y() + v_ * dst.height()))
        assert abs(a.x() - b.x()) < 0.01 and abs(a.y() - b.y()) < 0.01, (a, b)
    # fotogrammi del decoder: niente conversione finché nessuno li disegna
    from PySide6.QtCore import QSize
    from PySide6.QtMultimedia import QVideoFrame, QVideoFrameFormat
    fr = vo.FrameRef(QVideoFrame(QVideoFrameFormat(QSize(64, 48), QVideoFrameFormat.Format_NV12)))
    assert fr.width() == 64 and fr._img is None
    canvas = QImage(160, 90, QImage.Format_RGB32)
    from PySide6.QtGui import QPainter
    p = QPainter(canvas)
    vo.draw_layer(p, vo.Layer("f", 1, 1, "fit", Cue("video", number="8")), fr, 160, 90, (160, 90))
    p.end()
    assert fr._img is not None and vo.as_qimage(fr) is fr._img
    _ = QRectF


def t_perf_eval(w):
    """Valutazione delle prestazioni: i passi girano senza bloccare e danno un buffer consigliato."""
    from cuevivo import perf
    j = perf.Jitter(period=0.002, dur=0.3)
    j.start()
    assert wait_until(j.done, 3)
    r = {"jitter": j.result(), "mixer": perf.bench_mixer(), "video": perf.bench_video(), "disk": perf.bench_disk(4)}
    assert r["jitter"]["n"] > 50 and r["mixer"]["voice_ms"] > 0 and r["video"]["draw_ms"] > 0
    n, need = perf.recommend(r)
    assert n in perf.BUFFERS and need > 0
    txt = "\n".join(perf.summary(r))
    assert str(n) in txt
    d = w.diagnostics_dialog()
    outs = list(w.ctrl.audio.outputs.values())
    assert outs
    if outs:                                   # «Azzera XRUN»: contatori e avviso nella barra di stato a zero
        outs[0].underruns = 5
        w._update_engine_label()
        d.xrun_btn.click()
        assert w.ctrl.audio.underruns() == 0 and not w._underrun_note()
    d.run_perf()
    assert wait_until(lambda: d.perf_btn.isEnabled(), 30)
    assert "perf_result" in d.__dict__ and "mixer" in d.perf_result
    d.close()


def t_small_buffers(w):
    """Buffer da 128 e 256 campioni: tra le impostazioni, consigliati dalla valutazione quando il computer li regge
    (non se il mixer vero ha avuto un picco più lungo della coda) e con lo stesso suono dei blocchi grandi, effetti
    compresi (rack della cue e bus con riverbero e delay)."""
    import numpy as _np
    from cuevivo import dsp, perf
    from cuevivo.audio_engine import BUFFER_LABELS, BUFFERS, AudioEngine, BusRuntime, Voice
    assert BUFFERS["minima"][0] == 128 and BUFFERS["molto_bassa"][0] == 256 and list(BUFFERS)[0] == "minima"
    r = {"jitter": {"p50_ms": 0.15, "p99_ms": 0.3, "max_ms": 0.6, "n": 1000},
         "mixer": {"voice_ms": 0.05, "voice_fx_ms": 0.2, "bus_reverb_ms": 0.25}}
    assert perf.recommend(r)[0] == 256
    r["live_peak_ms"] = 24.6                       # picco da 24,6 ms: serve una coda di almeno 37 ms (512 → 50 ms)
    assert perf.recommend(r)[0] == 512, perf.recommend(r)
    r["live_peak_ms"] = 60.0
    assert perf.recommend(r)[0] == 1024, perf.recommend(r)
    assert BUFFER_LABELS[perf.buffer_key(1024)[0]] in "\n".join(perf.summary(r))
    if dsp.available():
        eng = AudioEngine()
        data = (_np.random.default_rng(3).standard_normal((48000, 2)) * 0.2).astype(_np.float32)
        def run_blocks(block, total=4096):
            v = Voice(data, 0.0, 0.0, True, 0.0, 0.0, 0, 1.0, None, 0.0, 0.0)
            v.fit_matrix(2)
            v.fx = dsp.Rack([dsp.new_fx(k) for k in ("gate", "eq", "comp")], 2, dsp.CUE_FX)
            b = BusRuntime({"id": "x", "fx": [dsp.new_fx("delay"), dsp.new_fx("reverb")], "level_db": 0.0}, "x")
            outs = []
            for _ in range(total // block):
                out = _np.zeros((block, 2), _np.float32)
                eng._mix_voice(v, out, block, 2)
                y = b.process(out.copy(), block, 2)
                outs.append(out + (y if y is not None else 0))
            return _np.concatenate(outs)
        a, b_ = run_blocks(512), run_blocks(128)
        assert _np.abs(a).max() > 0.01 and _np.abs(a - b_).max() < 1e-3, float(_np.abs(a - b_).max())
    from PySide6.QtWidgets import QComboBox
    from cuevivo.ui_dialogs import SettingsDialog
    d = SettingsDialog(dict(w.show_data.settings), None, w)
    assert d.abuf.findData("minima") >= 0 and d.abuf.findData("molto_bassa") >= 0 and isinstance(d.abuf, QComboBox)
    d.close()
    # finestra di uscita: mai più piccola di 160×90
    w.show_output()
    run(0.2)
    w.output.resize(1, 1)
    run(0.1)
    assert w.output.width() >= 160 and w.output.height() >= 90
    w.output.hide()


def t_delay_pitch(w):
    """Delay con pitch: nel feedback ogni ripetizione sale di «pitch» semitoni rispetto alla precedente (anche in
    giù), solo sull'uscita tutte le ripetizioni hanno lo stesso spostamento; il tempo delle ripetizioni non
    cambia, il risultato non dipende dal buffer; il pitch si sfuma con la cue Controllo bus."""
    import numpy as _np
    from cuevivo import dsp
    from cuevivo.buses import control_params, new_bus
    if not dsp.available():
        return
    SR = dsp.SR

    def echoes(pitch, out_mode=False, block=512):
        fx = dsp.new_fx("delay")
        fx.update(time=300.0, feedback=70.0, mix=100.0, pitch=pitch, pitch_out=out_mode, lp=12000, hp=50)
        r = dsp.Rack([fx], 2, dsp.BUS_FX)
        n = int(SR * 1.6)
        x = _np.zeros((n, 2), _np.float32)
        t = _np.arange(int(SR * 0.1)) / SR
        x[:len(t), 0] = x[:len(t), 1] = 0.5 * _np.sin(2 * _np.pi * 440 * t) * _np.hanning(len(t))
        y = _np.concatenate([r.process(x[i:i + block]) for i in range(0, n, block)])
        res = []
        for k in range(1, 5):
            s0 = int(SR * 0.3 * k)
            seg = y[s0:s0 + int(SR * 0.1), 0]
            sp = _np.abs(_np.fft.rfft(seg * _np.hanning(len(seg)), 8 * len(seg)))
            res.append(_np.argmax(sp) * SR / (8 * len(seg)))
        return _np.array(res), y
    f, y = echoes(2.0)
    exp = 440 * 2 ** (2 * _np.arange(1, 5) / 12)
    assert _np.all(_np.abs(f / exp - 1) < 0.02), (f, exp)
    # la prima ripetizione arriva a 300 ms come senza pitch (la latenza dello shifter è compensata)
    on = int(_np.argmax(_np.abs(y[int(SR * 0.2):, 0]) > 0.05)) + int(SR * 0.2)
    assert abs(on / SR - 0.3) < 0.02, on / SR
    f128, _y = echoes(2.0, block=128)
    assert _np.allclose(f, f128)
    f, _y = echoes(-3.0)
    exp = 440 * 2 ** (-3 * _np.arange(1, 5) / 12)
    assert _np.all(_np.abs(f / exp - 1) < 0.02), (f, exp)
    f, _y = echoes(2.0, True)                        # solo uscita: tutte a +2 semitoni
    assert _np.all(_np.abs(f / (440 * 2 ** (2 / 12)) - 1) < 0.02), f
    f, _y = echoes(0.0)
    assert _np.all(_np.abs(f - 440) < 3), f
    # parametro tra quelli della cue Controllo bus (sfumabile)
    assert "pitch" in [r[0] for r in control_params("delay")]
    sh = Show()
    sh.settings["output_fullscreen"] = False
    bc = Cue("buscontrol", number="1", name="Gliss")
    sh.cues = [bc]
    w._set_show(sh)
    run(0.2)
    b = new_bus(sh, "Eco", ("delay",))
    sh.dirty = True
    assert wait_until(lambda: b["id"] in w.ctrl.audio.buses, 5)
    bc.bus_target = b["id"]
    bc.bus_set = {"fx": {b["fx"][0]["id"]: {"pitch": 12.0}}}
    bc.fade_duration = 0.6
    w.ctrl.start_cue(bc)
    run(0.3)
    mid = w.ctrl.bus_spec(b)["fx"][0]["pitch"]
    assert 0.5 < mid < 12.0, mid
    assert wait_until(lambda: abs(w.ctrl.audio.buses[b["id"]].rack.procs[b["fx"][0]["id"]].pitch - 12.0) < 1e-6, 3)
    w.ctrl.stop_all(0)
    run(0.2)


def t_bus_live_edit(w):
    """Bus cambiato dal vivo (Controllo bus): la finestra dei bus e quella dell'effetto mostrano i valori in uso,
    e le modifiche fatte lì valgono subito (e restano nello show) senza perdere le altre voci della cue.
    Ispettore: un bus creato con la cue selezionata compare subito nell'elenco. Preset della cue: «Applica»
    aggiorna le mandate e il rack mostrati nella scheda Effetti."""
    from PySide6.QtWidgets import QComboBox, QDoubleSpinBox
    from cuevivo.inspector.presets import PresetBar
    from cuevivo.ui_fx import _WINDOWS, RackEditor, SendsEditor
    sh = Show()
    sh.settings["output_fullscreen"] = False
    c = Cue("audio", number="1", name="Src", file=tone("ble.wav", sec=3))
    bc = Cue("buscontrol", number="2", name="BC")
    sh.cues = [c, bc]
    w._set_show(sh)
    run(0.2)
    ins = w.inspector
    ins.set_cue(None)
    ins.set_cue(bc)
    run(0.2)
    d = w.bus_dialog()
    d.add(("delay",), "Eco")                        # bus creato con la cue Controllo bus selezionata
    run(0.4)
    b = sh.settings["buses"][0]
    ins.tabs.setCurrentIndex(ins._tab_keys.index("Controllo bus"))
    run(0.1)
    assert any(cb.findData(b["id"]) >= 0 for cb in ins.findChildren(QComboBox)), "bus non nell'elenco"
    fid = b["fx"][0]["id"]
    bc.bus_target = b["id"]
    bc.bus_set = {"level_db": -20.0, "fx": {fid: {"feedback": 80.0}}}
    bc.fade_duration = 0.0
    assert wait_until(lambda: b["id"] in w.ctrl.audio.buses, 5)
    w.ctrl.start_cue(bc)
    run(0.3)
    rt = lambda: w.ctrl.audio.buses[b["id"]]
    assert abs(rt().level - 0.1) < 1e-3 and rt().rack.procs[fid].p["feedback"] == 80.0
    logs = [m for _t, m in list(w.ctrl.log)]             # Diagnostica: cosa ha cambiato la cue
    assert any("feedback 35 → 80" in m and "Eco" in m for m in logs), logs[-3:]
    # effetto ricreato dopo aver preparato la cue: avviso nel registro e nell'ispettore
    from PySide6.QtWidgets import QLabel
    bc2 = Cue("buscontrol", number="3", name="Orfana")
    bc2.bus_target, bc2.bus_set = b["id"], {"fx": {"nonce": {"feedback": 10.0}}}
    bc2.fade_duration = 0.0
    sh.cues.append(bc2)
    w.ctrl.start_cue(bc2)
    run(0.2)
    from cuevivo.i18n import tr as _tr                   # (il messaggio è tradotto: si cerca nella lingua in uso)
    gone = _tr("Controllo bus '{0}': {1} effetti indicati nella cue non ci sono più nel bus (tolti o ricreati dopo "
               "aver preparato la cue): riapri la cue e scegli di nuovo i parametri").split("{1}")[1][:20]
    assert any("Orfana" in m and gone in m for _t, m in list(w.ctrl.log)), gone
    ins.set_cue(None)
    ins.set_cue(bc2)
    ins.tabs.setCurrentIndex(ins._tab_keys.index("Controllo bus"))
    run(0.2)
    warn = _tr("⚠ Questa cue cambia {0} effetti che il bus non ha più (tolti o ricreati): quei valori "
               "non fanno nulla. Scegli di nuovo i parametri qui sotto.", 1)
    assert any(x.text() == warn for x in ins.findChildren(QLabel) if x.isVisible())
    sh.cues.remove(bc2)
    ins.set_cue(None)
    w.ctrl.bus_over[b["id"]]["fx"][0]["feedback"] = 80.0
    d.close()
    d = w.bus_dialog()
    run(0.4)
    assert abs(d.level_spin.value() + 20.0) < 1e-6           # la finestra mostra il volume in uso
    rack = [r for r in d.findChildren(RackEditor)][0]
    fw = rack.open(fid)
    run(0.2)
    assert fw.shown()["feedback"] == 80.0 and b["fx"][0]["feedback"] == 35.0
    fw._set("time", 500.0)                                     # modifica dalla finestra dell'effetto
    run(0.3)
    assert b["fx"][0]["time"] == 500.0                         # resta nello show
    assert wait_until(lambda: rt().rack.procs[fid].p["time"] == 500.0, 3)          # vale subito
    assert rt().rack.procs[fid].p["feedback"] == 80.0          # il feedback della cue resta
    d.level_spin.setValue(-6.0)                                # volume dalla finestra dei bus
    assert wait_until(lambda: abs(rt().level - 10 ** (-6 / 20)) < 1e-3, 3) and b["level_db"] == -6.0
    bc.bus_set = {"fx": {fid: {"feedback": 50.0}}}          # un'altra cue cambia il feedback: la finestra segue
    w.ctrl.start_cue(bc)
    run(0.5)
    assert fw._shown_sig == fw._sig() and abs(fw.rows["feedback"].sp.value() - 50.0) < 1e-6
    # durante una sfumatura la finestra dell'effetto segue i valori (senza ricostruirsi)
    bc.bus_set = {"fx": {fid: {"feedback": 10.0}}}
    bc.fade_duration = 1.0
    row = fw.rows["feedback"]
    w.ctrl.start_cue(bc)
    run(0.5)
    mid = row.sp.value()
    assert 10.0 < mid < 50.0 and fw.rows["feedback"] is row, mid
    assert wait_until(lambda: abs(row.sp.value() - 10.0) < 1e-6, 3)
    d._meter()
    assert any("fb 10 %" in rack.list.item(i).text() for i in range(rack.list.count()))    # testo del rack
    # Spazio con la finestra dell'effetto in primo piano: è il GO (anche col fuoco su «Acceso»), l'effetto resta acceso
    from PySide6.QtCore import Qt as _Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QLineEdit
    bc.bus_set = {"fx": {fid: {"feedback": 20.0}}}
    bc.fade_duration = 0.0
    w.ctrl.playhead_to(bc) if hasattr(w.ctrl, "playhead_to") else None
    fw.show()
    fw.activateWindow()
    fw.on_cb.setFocus()
    run(0.2)
    if QApplication.activeWindow() is fw:          # con la piattaforma «offscreen» il fuoco non sempre si sposta
        QTest.keyClick(fw.on_cb, _Qt.Key_Space)
        run(0.3)
        assert fw.on_cb.isChecked() and b["fx"][0].get("on", True)
        assert wait_until(lambda: rt().rack.procs[fid].p["feedback"] == 20.0, 3), "lo Spazio non ha dato il GO"
        name = [x for x in d.findChildren(QLineEdit) if x.text() == b["name"]]
        if name:                                   # nel nome del bus lo Spazio resta uno spazio
            d.activateWindow()
            name[0].setFocus()
            run(0.2)
            if QApplication.activeWindow() is d:
                before = len(w.ctrl.instances)
                QTest.keyClick(name[0], _Qt.Key_Space)
                run(0.1)
                assert name[0].text().endswith(" ")
                _ = before
    fw.close()
    _WINDOWS.clear()
    d.close()
    # preset della cue: «Applica» aggiorna le mandate mostrate
    ins.set_cue(None)
    ins.set_cue(c)
    run(0.2)
    ins.tabs.setCurrentIndex(ins._tab_keys.index("Effetti"))
    run(0.1)
    se = [x for x in ins.findChildren(SendsEditor) if b["id"] in x.rows and x.isVisible()][0]
    se.rows[b["id"]][0].setValue(-6.0)
    # mandata con fader orizzontale: 0 dB a tre quarti della corsa, in fondo «spenta», doppio clic = 0 dB
    from cuevivo.ui_fx import SendFader
    fd = se.rows[b["id"]][0]
    assert isinstance(fd, SendFader) and c.sends[0]["db"] == -6.0
    for db in (-60.0, -30.0, -6.0, 0.0, 6.0, 12.0):
        assert abs(SendFader.to_db(SendFader.to_pos(db)) - db) < 0.15, db
    assert SendFader.to_pos(0.0) == 750 and SendFader.to_pos(-60.0) == 0
    fd.sl.setValue(1000)
    assert c.sends[0]["db"] == 12.0
    fd.sl.setValue(0)
    assert not c.sends                                       # in fondo: mandata spenta
    fd.sl.setValue(SendFader.to_pos(-6.0))
    assert abs(c.sends[0]["db"] + 6.0) < 0.1
    fd.setValue(-6.0)
    bar = [x for x in ins.findChildren(PresetBar) if x.cue is c][0]
    bar._store("A")
    bar.reload("A")
    se.rows[b["id"]][0].setValue(-30.0)
    bar.combo.setCurrentText("A")
    bar.apply()
    run(0.2)
    assert c.sends[0]["db"] == -6.0
    shown = [x.rows[b["id"]][0].value() for x in ins.findChildren(SendsEditor) if b["id"] in x.rows and x.isVisible()]
    assert shown and all(abs(v + 6.0) < 1e-6 for v in shown), shown
    # Cambia preset sulla cue in esecuzione: il fader della mandata mostra quella in uso e la si può regolare
    c.sends = [{"bus": b["id"], "db": -30.0, "pre": False}]
    w.ctrl.start_cue(c)
    run(0.3)
    pc = Cue("preset", number="9", name="PC")
    pc.target, pc.preset_audio, pc.fade_duration = c.id, "A", 0.0
    sh.cues.append(pc)
    w.ctrl.start_cue(pc)
    run(0.5)
    se = [x for x in ins.findChildren(SendsEditor) if b["id"] in x.rows and x.isVisible()][0]
    assert abs(se.rows[b["id"]][0].value() + 6.0) < 0.05, se.rows[b["id"]][0].value()   # in uso: −6 (preset A)
    assert c.sends[0]["db"] == -30.0                                       # salvato: invariato
    se.rows[b["id"]][0].setValue(-12.0)
    inst = w.ctrl.instances[c.id]
    assert inst._fx_override[1][0]["db"] == -12.0                          # vale subito per la cue in esecuzione
    assert wait_until(lambda: abs(float(inst.voice.sends[0][1].max()) - 10 ** (-12 / 20)) < 1e-3, 3)
    w.ctrl.stop_all(0)
    run(0.2)
    sh.cues.remove(pc)
    # keyframe audio con preset: le mandate seguono il preset in uso (e sfumano tra due keyframe)
    from cuevivo import keyframes as kf
    c.sends = [{"bus": b["id"], "db": -30.0, "pre": False}]
    bar._store("B")
    c.sends = []
    c.preset_points = [{"t": 0.0, "kind": "audio", "preset": "A"}, {"t": 1.0, "kind": "audio", "preset": "B"}]
    assert kf.fx_sends_state(c, 0.0)[1][0]["db"] == -6.0 and kf.fx_sends_state(c, 2.0)[1][0]["db"] == -30.0
    mid = kf.fx_sends_state(c, 0.5)[1][0]["db"]
    assert -30.0 < mid < -6.0, mid
    w.ctrl.start_cue(c)
    run(0.3)
    inst = w.ctrl.instances[c.id]
    g_early = float(inst.voice.sends[0][1].max())
    assert wait_until(lambda: abs(float(inst.voice.sends[0][1].max()) - 10 ** (-30 / 20)) < 1e-3, 3)
    assert g_early > 10 ** (-29 / 20), g_early                # all'inizio più alta (preset A)
    w.ctrl.stop_all(0)
    run(0.2)
    _ = QDoubleSpinBox


def t_bus_control_overlap(w):
    """Cue Controllo bus sullo stesso bus: ognuna tocca solo le sue voci (due cue con voci diverse non si
    disturbano), la più recente prende in carico le voci che un'altra sta ancora sfumando; −60 dB = effetto
    spento. Cambia preset con mandate: le mandate sfumano nella durata. Come lo show d'esempio: livello del delay
    a −60 in 3 s, poi (dopo 3,5 s) di nuovo a 0 dB in 5 s."""
    from cuevivo import dsp
    from cuevivo.buses import new_bus
    sh = Show()
    sh.settings["output_fullscreen"] = False
    b = new_bus(sh, "Bus 1", ("delay",))
    fid = b["fx"][0]["id"]
    src = Cue("audio", number="1", name="Src", file=tone("ov.wav", sec=15))
    c7 = Cue("buscontrol", number="7", name="Giù")
    # dissolvenze lunghe: su un computer lento (CI Windows) un giro di attesa può durare quasi un secondo
    c7.bus_target, c7.bus_set, c7.fade_duration = b["id"], {"fx": {fid: {"level": -60.0}}}, 2.0
    c8 = Cue("buscontrol", number="8", name="Su")
    c8.bus_target, c8.bus_set, c8.fade_duration = b["id"], {"fx": {fid: {"level": 0.0}}}, 1.5
    c8.trigger, c8.delay = "with_prev", 4.0
    cf = Cue("buscontrol", number="9", name="Feedback")
    cf.bus_target, cf.bus_set, cf.fade_duration = b["id"], {"fx": {fid: {"feedback": 80.0}}}, 0.8
    sh.cues = [src, c7, c8, cf]
    w._set_show(sh)
    assert wait_until(lambda: b["id"] in w.ctrl.audio.buses, 5)
    lvl = lambda: w.ctrl.bus_spec(b)["fx"][0]["level"]
    w.ctrl.start_cue(c7)                         # (c8 parte da sola 2 s dopo: «insieme alla precedente» + ritardo)
    w.ctrl.start_cue(cf)                         # un'altra voce dello stesso bus, insieme
    proc = w.ctrl.audio.buses[b["id"]].rack.procs[fid]
    seen, wet_off, t0 = [], False, time.monotonic()
    while time.monotonic() - t0 < 9.0:
        run(0.05)
        seen.append(lvl())
        if abs(lvl() + 60.0) < 1e-6 and w.ctrl.audio.buses[b["id"]].rack.procs[fid].wet == 0.0:
            wet_off = True                       # −60 dB = effetto spento del tutto
        if seen[-1] == 0.0 and min(seen) <= -59.99 and len(seen) > 5:
            break
    # arriva a −60 e sfuma (un valore intermedio in discesa o nella risalita di c8), con cf insieme
    assert min(seen) <= -59.99 and any(-59.5 < x < -0.01 for x in seen), seen[:12]
    assert wet_off, "a −60 dB l'effetto non si è spento"
    assert wait_until(lambda: w.ctrl.bus_spec(b)["fx"][0]["feedback"] == 80.0, 3), w.ctrl.bus_spec(b)["fx"][0]
    assert wait_until(lambda: abs(lvl()) < 1e-6, 4)               # c8 lo riporta a 0 dB
    _ = proc
    # due cue insieme sulla stessa voce: vince la più recente (anche se il valore d'arrivo è quello attuale)
    w.ctrl.start_cue(c7)
    run(0.3)
    w.ctrl.start_cue(c8)
    v0 = lvl()
    assert v0 < -1.0 and wait_until(lambda: abs(lvl()) < 1e-6, 6), (v0, lvl())   # vince c8 (dissolvenze lunghe)
    w.ctrl.stop_all(0)
    run(0.2)
    # Cambia preset con mandate: sfumano nella durata del cambio
    src.sends = []
    src.presets = {"audio": {"eco": {"sends": [{"bus": b["id"], "db": -4.0, "pre": False}]}}}
    pc = Cue("preset", number="11", name="PC")
    pc.target, pc.preset_audio, pc.fade_duration, pc.fade_shape = src.id, "eco", 1.0, "linear"
    sh.cues.append(pc)
    w.ctrl.start_cue(src)
    run(0.3)
    w.ctrl.start_cue(pc)
    run(0.5)
    inst = w.ctrl.instances[src.id]
    mid = inst._sends_spec()[0]["db"]
    assert -30.0 < mid < -4.5, mid
    assert wait_until(lambda: abs(inst._sends_spec()[0]["db"] + 4.0) < 1e-6, 3)
    w.ctrl.stop_all(0)
    run(0.2)
    _ = dsp


def t_small_screen(w):
    """Schermo 1366×768: la finestra principale (anche con una cue video nell'ispettore) non deve chiedere più
    spazio dello schermo; sugli schermi stretti i pulsanti di trasporto mostrano solo il simbolo."""
    sh = Show()
    sh.settings["output_fullscreen"] = False
    vc = Cue("video", number="1", name="V", file=make_video("small.mp4"))
    sh.cues = [vc, Cue("audio", number="2", name="A", file=tone("small.wav", sec=1))]
    w._set_show(sh)
    # come su uno schermo 1366×768, qualunque sia lo schermo (virtuale) della macchina di prova
    w.force_compact = w.inspector.force_compact = True
    w._update_compact()
    run(0.2)
    fb = w.list_tabs.follow_btn                   # «Playhead segue la selezione» in breve (testo intero nel suggerimento)
    assert fb.text() == "Segui" and "Playhead segue la selezione" in fb.toolTip(), fb.text()
    for c in sh.cues:
        w.inspector.set_cue(None)
        w.inspector.set_cue(c)
        run(0.3)
        for i in range(w.inspector.tabs.count()):
            w.inspector.tabs.setCurrentIndex(i)
            run(0.05)
            m = w.minimumSizeHint()
            # soglie per caratteri da 9 punti a 96 dpi (12 pixel); con caratteri più grandi (es. Windows del CI a
            # 144 dpi) crescono in proporzione
            from PySide6.QtGui import QFontInfo
            k = max(1.0, QFontInfo(w.font()).pixelSize() / 12.0)
            if not (m.width() <= 1000 * k and m.height() <= 640 * k):    # per capire chi allarga (es. su Windows)
                from PySide6.QtCore import Qt as _Qt
                tw = w.inspector.tabs
                cw = tw.cornerWidget(_Qt.TopRightCorner)
                bw = w._bar_widget
                bl = bw.layout()
                items = []
                for j in range(bl.count()):              # (non «k»: è la scala dei caratteri)
                    it = bl.itemAt(j)
                    x = it.widget()
                    if x is not None and x.isVisible():
                        items.append((type(x).__name__, getattr(x, "text", lambda: "")()[:12],
                                      max(x.minimumSizeHint().width(), x.minimumWidth())))
                    elif it.layout() is not None:
                        items.append(("L", it.layout().minimumSize().width()))
                parts = {"barra": bw.minimumSizeHint().width(), "elementi": items,
                         "ispettore": w.inspector.minimumSizeHint().width(),
                         "schede": tw.tabBar().minimumSizeHint().width(),
                         "frecce": tw.usesScrollButtons(),
                         "angolo": cw.minimumSizeHint().width() if cw is not None else 0,
                         "pagina": tw.currentWidget().minimumSizeHint().width(),
                         "liste": w.list_tabs.minimumSizeHint().width()}
                parts["scala"] = round(k, 2)
                raise AssertionError((c.type, w.inspector._tab_keys[i], m, parts))
    w.inspector.set_cue(None)
    w.inspector.set_cue(vc)
    run(0.2)
    pb = w.inspector.preset_bar                    # schermo stretto: barra dei preset compatta, comandi nel menu
    assert pb.compact and not pb._btns[0].isVisible() and pb._compact_acts[0].isVisible()
    pb.set_compact(False)
    assert pb._btns[0].isVisible() and not pb._compact_acts[0].isVisible()
    pb.set_compact(True)
    w.resize(1200, 700)
    run(0.1)
    texts = [b.text() for b, _f, _s in w._transport_btns]
    assert texts[0] == "❚❚" and texts[2].endswith("STOP") and not w.clock.isVisible(), texts
    w.force_compact = False
    w.COMPACT_W = 0                               # schermo largo: testi completi
    scr_wide = w.screen() is not None and w.screen().availableGeometry().width() >= 1500
    if scr_wide:
        w.resize(1600, 900)
        run(0.1)
        assert w._transport_btns[0][0].text() == w._transport_btns[0][1]
    del w.COMPACT_W
    w.force_compact = w.inspector.force_compact = False
    w._update_compact()
    if scr_wide:
        assert fb.text() == "Playhead segue la selezione", fb.text()


def t_markers_live(w):
    """Durante il play: l'ispettore resta sulla cue selezionata anche se il GO sposta il playhead; marker creati
    (tasto M al punto che suona) e spostati mentre la cue suona; «Ricomincia da qui» da un marker: salta se suona,
    riparte se è in pausa, parte se è ferma (anche con altre cue che suonano)."""
    from PySide6.QtCore import QPoint, Qt as _Qt
    from PySide6.QtTest import QTest
    sh = Show()
    sh.settings["output_fullscreen"] = False
    a = Cue("audio", number="1", name="Lunga", file=tone("mlive.wav", sec=12))
    b = Cue("audio", number="2", name="Altra", file=tone("mlive2.wav", sec=12))
    sh.cues = [a, b]
    w._set_show(sh)
    run(0.3)
    w._select_rows([0])
    run(0.2)
    w.go()
    run(0.5)
    assert w.ctrl.playhead == 1 and w.inspector.cue is a and w._current_cue() is a   # l'ispettore resta su «Lunga»
    w.inspector.tabs.setCurrentIndex(w.inspector._tab_keys.index("Tempi e loop"))
    run(0.2)
    tl = w.inspector.timeline
    assert wait_until(lambda: tl.playhead is not None and tl.playhead > 0.2, 3)
    tl.setFocus()
    QTest.keyClick(tl, _Qt.Key_M)                     # marker al punto che suona
    assert len(a.markers) == 1 and abs(a.markers[0]["t"] - tl.playhead) < 0.6, (a.markers, tl.playhead)
    # spostato con il mouse mentre suona
    tl.repaint()
    i, x, box = tl._umark_hits[0]
    y = int(box.center().y())
    QTest.mousePress(tl, _Qt.LeftButton, _Qt.NoModifier, QPoint(int(x), y))
    QTest.mouseMove(tl, QPoint(int(tl.t2x(6.0)), y))
    QTest.mouseRelease(tl, _Qt.LeftButton, _Qt.NoModifier, QPoint(int(tl.t2x(6.0)), y))
    run(0.2)
    assert abs(a.markers[0]["t"] - 6.0) < 0.3, a.markers
    assert w.inspector.cue is a
    mt = a.markers[0]["t"]
    pos = lambda: w.ctrl.instances[a.id].position()
    run(0.5)                                           # (le modifiche della cue in riproduzione si applicano dopo)
    tl.restart_fn(mt)                                  # suona: salta al marker
    assert wait_until(lambda: abs(pos() - mt) < 0.5, 2), (pos(), mt)
    w.ctrl.pause_cue(a.id, True)
    run(0.2)
    tl.restart_fn(mt - 3.0)                            # in pausa: salta e riparte
    run(0.4)
    inst = w.ctrl.instances[a.id]
    assert not inst.paused and mt - 3.0 < pos() < mt - 2.0, (inst.paused, pos())
    w.ctrl.stop_cue(a.id, 0)
    run(0.2)
    w.ctrl.start_cue(b)
    run(0.2)
    tl.restart_fn(mt)                                  # ferma, con un'altra cue che suona: parte dal marker
    assert wait_until(lambda: a.id in w.ctrl.instances and b.id in w.ctrl.instances, 3)
    # (su un computer lento la cue può partire da capo un istante prima del salto: si aspetta il marker)
    assert wait_until(lambda: mt - 0.1 < pos() < mt + 1.0, 3), (pos(), mt)
    w.ctrl.stop_all(0)
    run(0.2)


def t_normalize(w):
    """Menu Normalizza: analisi LUFS delle cue con audio (BS.1770, come ffmpeg ebur128), correzioni rispetto al
    riferimento, la correzione va nell'OUT TRIM (il Volume resta) solo sulle cue spuntate, ritocco con la rotella,
    niente doppia applicazione; manopola OUT TRIM nell'inspector, OUT TRIM nel mixer (anche dal vivo); misuratore in
    tempo reale della cue scelta."""
    import math as _m
    import wave as _wave
    import numpy as _np
    from cuevivo import loudness

    def wav(name, amp, sec=6):
        path = os.path.join(TMP, name)
        t = _np.arange(int(48000 * sec)) / 48000
        x = (_np.sin(2 * _np.pi * 997 * t) * amp * 32767).astype(_np.int16)
        with _wave.open(path, "wb") as wf:
            wf.setnchannels(2)
            wf.setsampwidth(2)
            wf.setframerate(48000)
            wf.writeframes(_np.repeat(x[:, None], 2, axis=1).tobytes())
        return path
    # riferimento: seno 997 Hz a −20 dBFS su due canali = −20 LUFS
    sr = 48000
    tt = _np.arange(sr * 5) / sr
    s1 = (0.1 * _np.sin(2 * _np.pi * 997 * tt)).astype(_np.float32)
    lufs, peak = loudness.measure(_np.stack([s1, s1], 1))
    assert abs(lufs + 20.0) < 0.05 and abs(peak + 20.0) < 0.05, (lufs, peak)
    assert abs(loudness.measure(s1[:, None])[0] + 20.0) < 0.05          # mono = doppio mono
    sh = Show()
    sh.settings["output_fullscreen"] = False
    a = Cue("audio", number="1", name="Forte", file=wav("nloud.wav", 0.5))      # ≈ −6 LUFS
    b = Cue("audio", number="2", name="Piano", file=wav("nsoft.wav", 0.05))     # ≈ −26 LUFS
    b.level_db = -3.0
    b.presets = {"audio": {"P": {"level_db": -10.0}}}
    m = Cue("memo", number="3", name="Nota")
    sh.cues = [a, b, m]
    w._set_show(sh)
    run(0.2)
    d = w.normalize_dialog()
    assert [c.id for _l, c in d.cues] == [a.id, b.id]                   # solo le cue con audio
    d.target.setValue(-14.0)
    d.analyze()
    d.wait()
    ra, rb = d.results[a.id], d.results[b.id]
    assert abs(ra["lufs"] - (-20 + 20 * _m.log10(5))) < 0.1, ra           # 0,5 = −6 dBFS → −6 LUFS
    assert abs(rb["lufs"] - (-20 + 20 * _m.log10(0.5))) < 0.1, rb
    pa, pb = d.pending(a), d.pending(b)
    assert abs(pa - (-14 - ra["lufs"])) < 0.11 and 11 < pb < 13, (pa, pb)
    d.set_checked([b.id])                                                  # solo «Piano»
    assert d.apply_btn.isEnabled()
    d.apply_btn.click()                                                    # come l'utente: il pulsante
    assert a.out_trim_db == 0.0 and a.level_db == 0.0
    assert abs(b.out_trim_db - pb) < 0.06 and b.level_db == -3.0, (b.out_trim_db, b.level_db)  # il Volume resta
    assert b.presets["audio"]["P"]["level_db"] == -10.0                   # i preset non si toccano
    assert d.pending(b) == 0.0 and not d.apply_btn.isEnabled()            # niente doppia applicazione
    trim = b.out_trim_db
    d.apply()
    assert b.out_trim_db == trim
    d.target.setValue(-16.0)                                               # nuovo riferimento: −2 dB
    assert abs(d.pending(b) + 2.0) < 0.05 and abs(d.new_trim(b) - (trim - 2.0)) < 0.06
    # rotella sul «Nuovo OUT TRIM» della riga di «Piano»: +0,5 dB per scatto, Maiusc +0,1; doppio clic azzera
    from PySide6.QtCore import QPoint, QPointF, Qt
    from PySide6.QtGui import QMouseEvent, QWheelEvent
    rb_ = [c.id for _l, c in d.cues].index(b.id)
    run(0.1)
    rect = d.table.visualItemRect(d.table.item(rb_, d.C_NEW))
    pt = QPointF(rect.center())

    def wheel(mods=Qt.NoModifier, dy=120):
        app.sendEvent(d.table.viewport(), QWheelEvent(pt, QPointF(0, 0), QPoint(0, 0), QPoint(0, dy), Qt.NoButton,
                                                      mods, Qt.NoScrollPhase, False))
    wheel()
    wheel()
    wheel(Qt.ShiftModifier, -120)
    assert abs(d.adjust[b.id] - 0.9) < 1e-6, d.adjust
    assert abs(d.new_trim(b) - round(trim - 2.0 + 0.9, 1)) < 0.06
    assert "ritocco" in d.table.item(rb_, d.C_NEW).text() or "+0.9" in d.table.item(rb_, d.C_NEW).text()
    app.sendEvent(d.table.viewport(), QMouseEvent(QMouseEvent.MouseButtonDblClick, pt, pt, Qt.LeftButton,
                                                  Qt.LeftButton, Qt.NoModifier))
    assert b.id not in d.adjust
    wheel()
    d.apply_btn.click()
    assert abs(b.out_trim_db - (trim - 1.5)) < 0.06, (b.out_trim_db, trim)
    # la manopola OUT TRIM nell'inspector (scheda Audio) mostra il valore e si gira con la rotella
    w.inspector.set_cue(b)
    w.inspector.tabs.setCurrentIndex(w.inspector._tab_keys.index("Audio"))
    run(0.2)
    dial = w.inspector.trim_dial
    assert dial.value() == int(round(b.out_trim_db * 10)), (dial.value(), b.out_trim_db)
    t0 = b.out_trim_db
    c_ = QPointF(dial.width() / 2, dial.height() / 2)
    app.sendEvent(dial, QWheelEvent(c_, c_, QPoint(0, 0), QPoint(0, 120), Qt.NoButton, Qt.NoModifier,
                                    Qt.NoScrollPhase, False))
    assert abs(b.out_trim_db - (t0 + 0.5)) < 1e-6 and dial.value() == int(round(b.out_trim_db * 10))
    app.sendEvent(dial, QWheelEvent(c_, c_, QPoint(0, 0), QPoint(0, -120), Qt.NoButton, Qt.NoModifier,
                                    Qt.NoScrollPhase, False))
    assert abs(b.out_trim_db - t0) < 1e-6
    from cuevivo.ui_matrix import MatrixEditor
    mxs = [x for x in w.inspector.findChildren(MatrixEditor) if x.isVisible()]
    assert mxs                                               # la manopola sta a destra della matrice
    mr = mxs[0].mapTo(w.inspector, QPoint(mxs[0].width(), 0)).x()
    assert dial.mapTo(w.inspector, QPoint(0, 0)).x() >= mr - 2, (dial.mapTo(w.inspector, QPoint(0, 0)).x(), mr)
    # doppio clic vero (pressione, rilascio, doppio clic, rilascio) fuori centro: torna a zero, in mezzo
    off = QPointF(dial.width() * 0.85, dial.height() * 0.3)
    for typ in (QMouseEvent.MouseButtonPress, QMouseEvent.MouseButtonRelease, QMouseEvent.MouseButtonDblClick,
                QMouseEvent.MouseButtonRelease):
        btns = Qt.NoButton if typ == QMouseEvent.MouseButtonRelease else Qt.LeftButton
        app.sendEvent(dial, QMouseEvent(typ, off, dial.mapToGlobal(off), Qt.LeftButton, btns, Qt.NoModifier))
    assert b.out_trim_db == 0.0 and dial.value() == 0, (b.out_trim_db, dial.value())
    b.out_trim_db = t0
    w.inspector.refresh_fields()
    assert dial.value() == int(round(t0 * 10))
    d._refresh()
    assert abs(d.pending(b) - (d.new_trim(b) - t0)) < 0.06
    d.close()
    # misuratore in tempo reale: la cue «Forte» suona a ≈ −6 LUFS (volume 0 dB)
    mw_ = w.loudness_meter()
    mw_.select_cue(a)
    w.ctrl.start_cue(a)
    assert wait_until(lambda: mw_.meter.seconds() > 1.5, 6)
    assert abs(mw_.meter.momentary() - ra["lufs"]) < 1.0, mw_.meter.momentary()
    assert abs(mw_.meter.integrated() - ra["lufs"]) < 1.0
    assert "LUFS" in mw_.vals["int"].text()
    w.ctrl.stop_all(0)
    run(0.2)
    w.ctrl.start_cue(b)                                  # «Forte» ferma, suona «Piano»: il misuratore passa a quella
    assert wait_until(lambda: mw_.combo.currentData() == b.id, 3)
    ib = w.ctrl.instances[b.id]
    assert abs(ib.voice.trim_t - 10 ** (b.out_trim_db / 20)) < 1e-3, ib.voice.trim_t  # l'OUT TRIM arriva al mixer
    assert wait_until(lambda: mw_.meter.seconds() > 1.5, 4)
    want = -16.0 - 3.0 + 0.5                             # riferimento + Volume della cue + ritocco
    assert abs(mw_.meter.momentary() - want) < 1.0, (mw_.meter.momentary(), want)
    b.out_trim_db -= 6.0                                 # in diretta: subito più piano (rampa nel mixer)
    assert wait_until(lambda: abs(ib.voice.trim_g - 10 ** (b.out_trim_db / 20)) < 1e-3, 2), ib.voice.trim_g
    w.ctrl.stop_all(0)
    run(0.2)
    mw_.close()
    assert w.ctrl.instances.get(a.id) is None or w.ctrl.instances[a.id].voice.loud_tap is None


def t_missing_files(w):
    """File › Trova file mancanti: all'apertura compare l'elenco; ricerca per nome in una cartella (vince il
    percorso più simile), file indicato a mano con lo stesso spostamento provato sugli altri, ricollegamento."""
    import wave as _wave
    from cuevivo.ui_missing import best_match, default_roots, missing_cues, relocate

    def wav(path):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with _wave.open(path, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(48000)
            wf.writeframes(b"\0\0" * 4800)
        return path
    base = os.path.join(TMP, "missing")
    old = os.path.join(base, "vecchio", "Suoni")
    new = os.path.join(base, "nuovo", "Suoni")
    wav(os.path.join(new, "Tuono.wav"))
    wav(os.path.join(base, "nuovo", "Altro", "tuono.wav"))       # stesso nome, percorso meno simile
    wav(os.path.join(new, "Pioggia.wav"))
    wav(os.path.join(base, "spostati", "Musica", "Intro.wav"))
    wav(os.path.join(base, "spostati", "Musica", "Finale.wav"))
    assert best_match(os.path.join(old, "Tuono.wav"), [os.path.join(base, "nuovo", "Altro", "tuono.wav"),
                                                       os.path.join(new, "Tuono.wav")]) == os.path.join(new, "Tuono.wav")
    assert best_match("D:\\Show\\Suoni\\Tuono.wav", [os.path.join(new, "Tuono.wav")])   # percorsi Windows
    assert default_roots(os.path.join(base, "show.cueshow"))
    sh = Show()
    sh.settings["output_fullscreen"] = False
    a = Cue("audio", number="1", name="Tuono", file=os.path.join(old, "Tuono.wav"))
    a2 = Cue("audio", number="1.5", name="Tuono bis", file=os.path.join(old, "Tuono.wav"))   # stesso file
    b = Cue("audio", number="2", name="Pioggia", file=os.path.join(old, "pioggia.WAV"))
    c = Cue("audio", number="3", name="Intro", file=os.path.join(base, "vecchio", "Musica", "Intro.wav"))
    d = Cue("audio", number="4", name="Finale", file=os.path.join(base, "vecchio", "Musica", "Finale.wav"))
    sh.cues = [a, a2, b, c, d]
    path = os.path.join(base, "show.cueshow")
    sh.save(path)
    w.show_data.dirty = False
    w.open_show(path)
    run(0.2)
    dlg = w._missing_dlg
    assert dlg.isVisible() and len(dlg.paths) == 4, dlg.paths                # 5 cue, 4 file diversi
    assert len(missing_cues(w.show_data)) == 5
    dlg.start_search([os.path.join(base, "nuovo")])
    dlg.wait()
    f = dlg.found
    ca = w.show_data.by_id(a.id)
    assert f[ca.file] == os.path.join(new, "Tuono.wav"), f                   # il percorso più simile
    cb = w.show_data.by_id(b.id)
    assert f[cb.file] == os.path.join(new, "Pioggia.wav")                    # maiuscole indifferenti
    cc, cd = w.show_data.by_id(c.id), w.show_data.by_id(d.id)
    assert cc.file not in f and cd.file not in f
    dlg.locate(dlg.paths.index(cc.file), os.path.join(base, "spostati", "Musica", "Intro.wav"))
    assert f[cd.file] == os.path.join(base, "spostati", "Musica", "Finale.wav")   # stesso spostamento
    assert relocate(os.path.join(base, "vecchio", "Musica", "Intro.wav"),
                    os.path.join(base, "spostati", "Musica", "Intro.wav"),
                    os.path.join(base, "vecchio", "Musica", "Manca.wav")) is None   # non c'è: niente
    assert dlg.apply_btn.isEnabled()
    dlg.apply_btn.click()
    assert w.show_data.by_id(a2.id).file == os.path.join(new, "Tuono.wav")
    assert cd.file == os.path.join(base, "spostati", "Musica", "Finale.wav")
    assert not missing_cues(w.show_data) and w.show_data.dirty and dlg.paths == []
    assert "Nessun" in dlg.state.text() or dlg.state.text()
    w.undo()                                                                 # si annulla come ogni modifica
    run(0.3)
    assert missing_cues(w.show_data)
    w.redo()
    run(0.3)
    assert not missing_cues(w.show_data)
    dlg.close()
    w.show_data.dirty = False


def t_rt_gc(w):
    """Tempo reale: lo show aperto viene congelato nel garbage collector, le pause del collector sono misurate,
    il thread audio prova ad alzare la priorità; tutto in Diagnostica."""
    import gc as _gc
    import threading as _th
    from cuevivo import rt
    sh = Show()
    sh.settings["output_fullscreen"] = False
    sh.cues = [Cue("memo", number=str(i), name=f"Nota {i}") for i in range(300)]
    w._set_show(sh)
    assert wait_until(lambda: rt.gc_stats()["frozen"] > 0, 3)
    if hasattr(_gc, "freeze"):
        assert _gc.get_freeze_count() > 0
    rt.reset_gc_stats()
    junk = [[i] for i in range(20000)]
    junk.append(junk)
    del junk
    _gc.collect()
    st = rt.gc_stats()
    assert st["count"] >= 1 and st["max"] > 0, st
    res = []
    t = _th.Thread(target=lambda: res.append(rt.raise_thread_priority()))
    t.start()
    t.join(5)
    ok, desc = res[0]
    assert isinstance(ok, bool) and desc, res
    assert 0 < sys.getswitchinterval() <= 0.0021
    from cuevivo.ui_diag import DiagnosticsDialog
    d = DiagnosticsDialog(w)
    d.refresh()
    from cuevivo.i18n import tr as _tr
    assert _tr("Garbage collector") in d.info.text()
    assert _tr("Schede audio") in d.text() and _tr("Ingressi") in d.text()     # in fondo: tutte le schede
    # scheda Stato: versione di Cuevivo, sistema operativo con la sua versione (anche nel testo copiato)
    import cuevivo
    from cuevivo.appinfo import APP_NAME
    from cuevivo.update_check import os_version
    info = d.info.text()
    assert f"{APP_NAME}: {cuevivo.__version__}" in info and _tr("Sistema operativo") in info, info[:400]
    assert os_version() in info and len(os_version()) > 2
    assert f"{APP_NAME}: {cuevivo.__version__}" in d.text() and os_version() in d.text()
    from cuevivo.update_check import install_id
    assert install_id() in info and _tr("Codice dell'installazione") in info, info[-300:]
    d.reset()
    assert rt.gc_stats()["count"] == 0
    d.close()


def t_marker_jumps(w):
    """Salti nella cue (Ricomincia da qui): i marker saltati non scattano, né in avanti né indietro; un marker
    proprio sul punto d'arrivo sì; lo stato dei Recall Preset si ricostruisce (e si toglie tornando prima)."""
    import wave as _wave
    import numpy as _np
    path = os.path.join(TMP, "jumps.wav")
    x = (_np.sin(_np.arange(48000 * 20) / 48000 * 2 * _np.pi * 440) * 6000).astype(_np.int16)
    with _wave.open(path, "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(48000)
        wf.writeframes(_np.repeat(x[:, None], 2, axis=1).tobytes())
    sh = Show()
    sh.settings["output_fullscreen"] = False
    a = Cue("audio", number="1", name="Base", file=path)
    a.presets = {"audio": {"Basso": {"level_db": -20.0}}}
    m1, m2 = Cue("memo", number="10", name="M1"), Cue("memo", number="11", name="M2")
    a.markers = [{"t": 0.5, "name": "A", "action": "cue", "target": "10"},
                 {"t": 2.0, "name": "P", "action": "preset", "preset": "Basso", "fade": 0.0},
                 {"t": 8.0, "name": "B", "action": "cue", "target": "11"}]
    sh.cues = [a, m1, m2]
    w._set_show(sh)
    run(0.3)
    fired = []
    orig = w.ctrl.trigger

    def trig(c, *k, **kw):
        fired.append(c.number)
        return orig(c, *k, **kw)
    w.ctrl.trigger = trig
    try:
        w.ctrl.start_cue(a)
        inst = w.ctrl.instances[a.id]
        lvl = lambda: inst._aud_override(inst.voice.n_out())[0] if inst._aud_override else a.level_db
        assert wait_until(lambda: inst.position() > 2.3, 5)
        assert fired == ["10"] and abs(lvl() + 20.0) < 0.1, (fired, lvl())   # marker eseguiti suonando
        fired.clear()
        w.ctrl.restart_from(a, 12.0)                     # avanti oltre il marker a 8 s: non scatta
        run(0.4)
        assert fired == [] and abs(lvl() + 20.0) < 0.1, (fired, lvl())
        w.ctrl.restart_from(a, 1.0)                      # indietro: il marker a 0,5 s non riparte, il preset si toglie
        # subito, senza aspettare il ciclo del motore (su un sistema lento il primo ciclo arriva tardi)
        assert abs(lvl() - a.level_db) < 0.1 and "audio" not in inst._mk_applied, lvl()
        run(0.3)
        assert fired == [] and abs(lvl() - a.level_db) < 0.1 and "audio" not in inst._mk_applied, (fired, lvl())
        assert wait_until(lambda: inst.position() > 2.3, 3)
        assert abs(lvl() + 20.0) < 0.1                   # suonando ripassa dal marker: si riapplica
        w.ctrl.restart_from(a, 5.0)                      # da fermo/avanti: stato ricostruito, nessuna cue
        run(0.3)
        assert fired == [] and abs(lvl() + 20.0) < 0.1, (fired, lvl(), inst.position(), inst._mk_applied)
        w.ctrl.restart_from(a, 8.0)                      # proprio sul marker: quello scatta
        assert wait_until(lambda: fired == ["11"], 2), fired
        fired.clear()
        w.ctrl.stop_all(0)
        run(0.2)
        w.ctrl.restart_from(a, 9.0)                      # cue ferma: parte da 9 s senza i marker precedenti
        run(0.4)
        inst = w.ctrl.instances[a.id]
        assert fired == [] and abs(lvl() + 20.0) < 0.1, (fired, lvl())
        w.ctrl.stop_all(0)
        run(0.2)
        # video: preset d'immagine dal marker, tolto tornando prima del marker
        v = Cue("video", number="5", name="Video", file=make_video("jumps.mp4", sec=6))
        v.presets = {"visual": {"Piccolo": {"scale": 40.0}}}
        v.markers = [{"t": 1.0, "name": "P", "action": "preset", "preset": "Piccolo", "fade": 0.0}]
        w.show_data.cues.append(v)
        w.ctrl.restart_from(v, 3.0)
        iv = w.ctrl.instances[v.id]
        assert wait_until(lambda: abs(float(iv.view.scale) - 40.0) < 0.5, 5), iv.view.scale
        w.ctrl.restart_from(v, 0.3)
        assert wait_until(lambda: abs(float(iv.view.scale) - float(v.scale)) < 0.5, 5), iv.view.scale
        assert "visual" not in iv._mk_applied
    finally:
        w.ctrl.trigger = orig
        w.ctrl.stop_all(0)
        run(0.2)


def t_newer_show(w):
    """Show salvato da una versione più recente: avviso all'apertura; cue di tipo sconosciuto come Memo (non
    partono); campi sconosciuti di show, impostazioni, cue, PANEL e versioni conservati quando si salva."""
    import json as _json
    from cuevivo import __version__
    from cuevivo.model import _ver_tuple
    assert _ver_tuple("1.0.13") < _ver_tuple("1.0.14") < _ver_tuple("1.1") and _ver_tuple("2.0b1") > _ver_tuple("1.9")
    sh = Show()
    sh.settings["output_fullscreen"] = False
    sh.cues = [Cue("memo", number="1", name="Nota")]
    sh.add_panel("Effetti")
    sh.add_version("Ridotta") if hasattr(sh, "add_version") else None
    path = os.path.join(TMP, "newer.cueshow")
    sh.save(path)
    data = _json.load(open(path, encoding="utf-8"))
    assert data["app_version"] == __version__
    assert Show.load(path).newer_info() is None                         # stessa versione: nessun avviso
    data["app_version"] = "99.0"
    data["futuro"] = {"timecode": True}
    data["settings"]["impostazione_futura"] = 7
    data["cues"][0]["campo_futuro"] = [1, 2]
    data["cues"].append({"id": "holo1", "type": "ologramma", "number": "2", "name": "Ologramma",
                         "raggio": 3.5, "trigger": "manual"})
    data["panels"][0]["colore_futuro"] = "blu"
    data["versions"][0]["etichetta_futura"] = "x"
    _json.dump(data, open(path, "w", encoding="utf-8"))
    msgs = []
    orig = QMessageBox.warning
    QMessageBox.warning = staticmethod(lambda *a, **k: msgs.append(a[2]) or QMessageBox.Ok)
    try:
        w.show_data.dirty = False
        w.open_show(path)
        run(0.2)
    finally:
        QMessageBox.warning = orig
    assert msgs and "99.0" in msgs[0] and "ologramma" in msgs[0], msgs
    holo = w.show_data.by_id("holo1")
    assert holo.type == "memo" and holo._orig_type == "ologramma"
    w.ctrl.start_cue(holo)                                              # non parte e non dà errori
    run(0.2)
    w.inspector.set_cue(holo)
    run(0.1)
    w.inspector.set_cue(None)
    out = os.path.join(TMP, "newer_saved.cueshow")
    w.show_data.save(out)
    d2 = _json.load(open(out, encoding="utf-8"))
    assert d2["app_version"] == __version__ and d2["futuro"] == {"timecode": True}
    assert d2["settings"]["impostazione_futura"] == 7
    assert d2["cues"][0]["campo_futuro"] == [1, 2]
    h = next(c for c in d2["cues"] if c["id"] == "holo1")
    assert h["type"] == "ologramma" and h["raggio"] == 3.5 and h["name"] == "Ologramma"
    assert d2["panels"][0]["colore_futuro"] == "blu" and d2["versions"][0]["etichetta_futura"] == "x"
    info = Show.load(out).newer_info()
    assert info and not info["newer"] and info["unknown_type_cues"] == 1   # ancora sconosciuti, ma non più nuovo
    w.show_data.dirty = False


def t_screen_identity(w):
    """Schermo di uscita riconosciuto per identità (produttore, modello, n. di serie, porta) anche se cambia
    l'ordine; schermo non collegato: ultimo schermo e avviso; schermi collegati e staccati nel registro."""
    from PySide6.QtCore import QRect
    from cuevivo import screens as scr

    class Fake:
        def __init__(self, name, man, model, serial, x=0, w=1920, h=1080):
            self._d = (name, man, model, serial)
            self._g = QRect(x, 0, w, h)

        def name(self):
            return self._d[0]

        def manufacturer(self):
            return self._d[1]

        def model(self):
            return self._d[2]

        def serialNumber(self):
            return self._d[3]

        def geometry(self):
            return self._g
    lap = Fake("eDP-1", "BOE", "0x0BCA", "", 0, 1366, 768)
    epson = Fake("HDMI-1", "Epson", "EB-X41", "X5KK123", 1366, 1024, 768)
    led = Fake("DP-2", "Samsung", "LED", "", 2390)
    ident = scr.identity(epson)
    assert "Epson EB-X41" in scr.describe(ident) and "1024×768" in scr.describe(ident)
    st = {"output_screen": 1, "output_screen_id": ident}
    assert scr.resolve(st, [lap, epson, led]) == (1, "ok")
    assert scr.resolve(st, [lap, led, Fake("HDMI-2", "Epson", "EB-X41", "X5KK123", 3000, 1024, 768)]) == (2, "ok")
    assert scr.resolve(st, [lap, led, Fake("HDMI-1", "Epson", "EB-X41", "ALTRO", 1366, 1024, 768)])[1] == "missing"
    assert scr.resolve(st, [lap, led]) == (None, "missing")
    # due proiettori uguali senza numero di serie: decide la porta
    p1, p2 = Fake("HDMI-1", "NEC", "P502", ""), Fake("HDMI-2", "NEC", "P502", "", 1920)
    st2 = {"output_screen": 0, "output_screen_id": scr.identity(p2)}
    assert scr.resolve(st2, [p1, p2]) == (1, "ok") and scr.resolve(st2, [p2, p1]) == (0, "ok")
    assert scr.resolve({"output_screen": 1}, [lap, epson]) == (1, "index")        # show precedenti
    assert scr.resolve({"output_screen": -1}, [lap, epson]) == (None, "auto")
    assert scr.score(scr.identity(Fake("", "", "", "", 0, 1920, 1080)), led) == 0   # la sola misura non basta
    # nella finestra (offscreen: un solo schermo)
    sh = Show()
    sh.settings["output_fullscreen"] = False
    w._set_show(sh)
    w._set_screen(0)
    assert w.show_data.settings["output_screen_id"]["name"] == QApplication.screens()[0].name()
    assert w._out_screen()[0] == 0          # («index» se lo schermo non dà la sua identità, come offscreen)
    w._set_screen(-1)
    assert "output_screen_id" not in w.show_data.settings and w._out_screen() == (None, "auto")
    w.show_data.settings["output_screen"] = 1
    w.show_data.settings["output_screen_id"] = ident                  # il proiettore non è collegato
    n0 = len(w.ctrl.log)
    w.show_output()
    run(0.2)
    assert w.output.isVisible()
    logs = [m for _t, m in list(w.ctrl.log)[n0:]]
    assert sum("Epson" in m for m in logs) == 1, logs
    w.show_output()                                                   # l'avviso non si ripete
    run(0.1)
    assert sum("Epson" in m for m in [m for _t, m in list(w.ctrl.log)[n0:]]) == 1
    w._fill_screens()
    texts = [a.text() for a in w.screens_menu.actions()]
    assert any("Epson" in t and "⚠" in t for t in texts), texts
    w._screens_seen = w._screen_names() + ["Epson EB-X41 · HDMI-1"]   # come se fosse appena stato staccato
    n1 = len(w.ctrl.log)
    w._screens_changed()
    assert any("Epson EB-X41 · HDMI-1" in m for _t, m in list(w.ctrl.log)[n1:])
    w.toggle_output()
    run(0.1)
    w.show_data.settings.pop("output_screen_id", None)
    w.show_data.settings["output_screen"] = -1
    w.show_data.dirty = False


def t_rename_compat(w):
    """Cambio di nome del programma: variabili d'ambiente, preferenze e cartella dei dati riprese dal nome
    precedente; programmi OSC con lo spazio dei nomi vecchio o nuovo; PIN web con l'intestazione vecchia."""
    from cuevivo import appinfo
    from PySide6.QtCore import QSettings
    os.environ[f"{appinfo.LEGACY[0][2]}_PROVA_NOME"] = "1"
    try:
        assert appinfo.env("PROVA_NOME") == "1"
    finally:
        del os.environ[f"{appinfo.LEGACY[0][2]}_PROVA_NOME"]
    legacy = (("ProvaVecchio", "provavecchio", "PROVAVECCHIO"),)
    old_qs, new_qs = QSettings("ProvaVecchio", "ProvaVecchio"), QSettings("ProvaNuovo", "ProvaNuovo")
    old_qs.clear()
    new_qs.clear()
    old_qs.setValue("language", "sl")
    old_qs.setValue("cluster/dir", "/tmp/x")
    old_qs.sync()
    try:
        assert appinfo.migrate_settings("ProvaNuovo", legacy) == "ProvaVecchio"
        n = QSettings("ProvaNuovo", "ProvaNuovo")
        assert n.value("language") == "sl" and n.value("cluster/dir") == "/tmp/x"
        assert appinfo.migrate_settings("ProvaNuovo", legacy) is None          # una volta sola
    finally:
        old_qs.clear()
        new_qs.clear()
        QSettings("ProvaNuovo", "ProvaNuovo").clear()
    home = os.path.join(TMP, "home_rename")
    old_home = os.environ.get("HOME")
    os.environ["HOME"] = home
    try:
        old = appinfo.data_base("ProvaVecchio", "provavecchio")
        os.makedirs(os.path.join(old, "plugins"))
        os.makedirs(os.path.join(old, ".venv", "bin"))
        open(os.path.join(old, "plugins", "mio.py"), "w").write("# plugin")
        open(os.path.join(old, ".senza-titolo.cueshow.autosave"), "w").write("{}")
        new = appinfo.data_base("ProvaNuovo", "provanuovo")
        assert appinfo.migrate_data("ProvaNuovo", "provanuovo", legacy) == old
        assert os.path.exists(os.path.join(new, "plugins", "mio.py"))
        assert os.path.exists(os.path.join(new, ".senza-titolo.cueshow.autosave"))
        assert not os.path.exists(os.path.join(new, ".venv"))                  # l'ambiente Python no
        assert os.path.exists(os.path.join(new, appinfo.MIGRATED_MARK)) and os.path.isdir(old)
        assert appinfo.migrate_data("ProvaNuovo", "provanuovo", legacy) is None
    finally:
        if old_home is None:
            del os.environ["HOME"]
        else:
            os.environ["HOME"] = old_home
    # programmi OSC: anche con lo spazio dei nomi del nome nuovo; le risposte usano il loro
    from cuevivo import remote as _remote
    sent = []
    orig_ns, orig_send = appinfo.OSC_NAMESPACES, _remote.osc_send_args
    appinfo.OSC_NAMESPACES = ("/cuestage", "/nuovonome")
    _remote.osc_send_args = lambda host, port, addr, args: sent.append(addr)
    try:
        w._osc_client("127.0.0.1", "/nuovonome/client/hello", ["prova", "1.0", "regia", 39999, "pr1"])
        assert sent == ["/nuovonome/client/ack"], sent
        assert w.cluster.osc_clients["pr1"]["ns"] == "/nuovonome"
        w._osc_client("127.0.0.1", "/cuestage/client/hello", ["prova", "1.0", "regia", 39998, "pr2"])
        assert sent[-1] == "/cuestage/client/ack"
        w._osc_client("127.0.0.1", "/nuovonome/client/bye", ["pr1"])
        w._osc_client("127.0.0.1", "/cuestage/client/bye", ["pr2"])
        assert "pr1" not in w.cluster.osc_clients and "pr2" not in w.cluster.osc_clients
    finally:
        appinfo.OSC_NAMESPACES = orig_ns
        _remote.osc_send_args = orig_send
    assert "X-CueStage-Pin" in appinfo.PIN_HEADERS and appinfo.PIN_HEADER in appinfo.PIN_HEADERS
    if appinfo.APP_NAME != appinfo.LEGACY[0][0]:            # dopo il cambio di nome: i due spazi OSC
        assert appinfo.OSC_NAMESPACES == ("/cuestage", "/" + appinfo.APP_SLUG)
        assert appinfo.data_base() != appinfo.data_base(*appinfo.LEGACY[0][:2])


def t_group_go_xfade(w):
    """Gruppo Sequence con «GO esegue crossfade»: la cue che parte col GO sfuma le altre del gruppo con il suo
    fade in; quelle «con la precedente» non fermano nulla; senza l'opzione le cue continuano."""
    import wave as _wave
    import numpy as _np
    path = os.path.join(TMP, "goxf.wav")
    x = (_np.sin(_np.arange(48000 * 20) / 48000 * 2 * _np.pi * 330) * 6000).astype(_np.int16)
    with _wave.open(path, "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(48000)
        wf.writeframes(_np.repeat(x[:, None], 2, axis=1).tobytes())
    from cuevivo.engine import go_xfade_time
    for on in (True, False):
        sh = Show()
        sh.settings["output_fullscreen"] = False
        g = Cue("group", number="1", name="Scene", group_mode="sequence")
        g.group_go_xfade = on
        a = Cue("audio", number="1.1", name="A", file=path, group=g.id)
        b = Cue("audio", number="1.2", name="B", file=path, group=g.id, fade_in=1.0)
        c = Cue("audio", number="1.3", name="C", file=path, group=g.id, trigger="with_prev", fade_in=0.2)
        d = Cue("audio", number="1.4", name="D", file=path, group=g.id, fade_in=0.0)
        sh.cues = [g, a, b, c, d]
        w._set_show(sh)
        run(0.2)
        assert go_xfade_time(b) == 1.0
        alive = lambda cue: (w.ctrl.instances.get(cue.id) is not None and not w.ctrl.instances[cue.id].done
                             and not w.ctrl.instances[cue.id].user_stopped)
        w.go()                                    # il gruppo: parte A
        assert wait_until(lambda: alive(a), 2)
        run(0.3)
        w.go()                                    # B (e C con la precedente)
        assert wait_until(lambda: alive(b) and alive(c), 2)
        if on:
            ia = w.ctrl.instances.get(a.id)
            assert ia is not None and ia.user_stopped           # A sfuma con il fade in di B (1 s)
            run(0.4)
            assert w.ctrl.instances.get(a.id) is not None       # ancora in dissolvenza
            assert wait_until(lambda: w.ctrl.instances.get(a.id) is None, 2.5)
            assert alive(b) and alive(c)                         # C «con la precedente» non ferma B
            w.go()                                               # D, fade in 0: B e C si fermano subito
            assert wait_until(lambda: alive(d), 2)
            assert wait_until(lambda: w.ctrl.instances.get(b.id) is None and w.ctrl.instances.get(c.id) is None, 1.0)
        else:
            run(0.6)
            assert alive(a) and alive(b) and alive(c)            # senza l'opzione: continuano tutte
        w.ctrl.stop_all(0)
        run(0.2)


def t_link_cue(w):
    """Cue Collegamento: esegue l'originale com'è (con una sua esecuzione), non si modifica, niente gruppi né
    collegamenti come originale; salvataggio; cancellazione dell'originale: elimina o ricollega i collegamenti."""
    import wave as _wave
    import numpy as _np
    from PySide6.QtCore import Qt
    from cuevivo.model import LinkCue, link_target_ok
    path = os.path.join(TMP, "link.wav")
    x = (_np.sin(_np.arange(48000 * 10) / 48000 * 2 * _np.pi * 440) * 6000).astype(_np.int16)
    with _wave.open(path, "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(48000)
        wf.writeframes(_np.repeat(x[:, None], 2, axis=1).tobytes())
    sh = Show()
    sh.settings["output_fullscreen"] = False
    a = Cue("audio", number="1", name="Tuono", file=path, level_db=-6.0, midi="note 1 60")
    b = Cue("audio", number="2", name="Pioggia", file=path)
    g = Cue("group", number="3", name="Gruppo")
    sh.cues = [a, b, g]
    pan = sh.add_panel("Effetti")
    w._set_show(sh)
    run(0.2)
    w._select_row(0)
    w.add_cue("link")                                     # collegamento alla cue selezionata, subito dopo
    l1 = w.show_data.cues[1]
    assert isinstance(l1, LinkCue) and l1.link_target == a.id and l1.number == "4"
    assert l1.type == "audio" and l1.name == "↪ Tuono" and l1.level_db == -6.0 and l1.file == path
    assert l1.midi == "" and l1.trigger == a.trigger      # i comandi esterni restano all'originale
    l1.level_db = 0.0
    l1.name = "altro"
    assert l1.level_db == -6.0 and a.level_db == -6.0 and l1.name == "↪ Tuono"    # non si modifica
    a.level_db = -3.0
    assert l1.level_db == -3.0                            # segue l'originale
    assert not link_target_ok(g) and not link_target_ok(l1) and link_target_ok(b)
    w._select_row(w.show_data.cues.index(g))
    n = len(w.show_data.cues)
    w.create_link()                                       # su un gruppo: niente
    assert len(w.show_data.cues) == n
    # in un PANEL
    l2 = LinkCue(link_target=a.id, number="5")
    pan.cues.append(l2)
    w._structure_changed()
    assert l2.name == "↪ Tuono" and len(w.show_data.links_to([a.id])) == 2
    # ispettore: solo la scheda Collegamento; scelta dell'originale senza gruppi né collegamenti
    w.inspector.set_cue(l1)
    run(0.1)
    ins = w.inspector
    assert ins.tabs.count() == 1 and ins._tab_keys == ["Collegamento"]
    ids = [ins.link_combo.itemData(i) for i in range(ins.link_combo.count())]
    assert a.id in ids and b.id in ids and g.id not in ids and l1.id not in ids and l2.id not in ids
    assert not (w.model.flags(w.model.index(1, 1)) & Qt.ItemIsEditable)
    # originale e collegamento suonano insieme, ognuno con la sua esecuzione
    w.ctrl.start_cue(a)
    w.ctrl.start_cue(l1)
    run(0.3)
    ia, il = w.ctrl.instances.get(a.id), w.ctrl.instances.get(l1.id)
    assert ia is not None and il is not None and ia is not il and il.cue is l1
    w.ctrl.stop_cue(l1.id, 0)
    run(0.2)
    assert w.ctrl.instances.get(a.id) is not None and w.ctrl.instances.get(l1.id) is None
    w.ctrl.stop_all(0)
    run(0.2)
    w.ctrl.set_playhead(1)                               # GO sulla riga del collegamento
    w.go()
    assert wait_until(lambda: w.ctrl.instances.get(l1.id) is not None, 2) and w.ctrl.instances.get(a.id) is None
    w.ctrl.stop_all(0)
    run(0.2)
    # salvataggio: il collegamento salva solo il riferimento
    p = os.path.join(TMP, "links.cueshow")
    w.show_data.save(p)
    s2 = Show.load(p)
    k = s2.cues[1]
    assert isinstance(k, LinkCue) and k.link_target == a.id and k.level_db == -3.0
    d = k.to_dict()
    assert set(d) == {"id", "type", "number", "group", "grid_pos", "link_target"} and d["type"] == "link"
    # duplicare un collegamento: un altro collegamento allo stesso originale
    w._select_row(1)
    w.duplicate()
    l3 = w.show_data.cues[2]
    assert isinstance(l3, LinkCue) and l3.link_target == a.id and l3.id != l1.id
    # cancellare l'originale: «ricollega» a un'altra cue
    asked = []
    w.ask_links_on_delete = lambda origs, links: asked.append(len(links)) or ("retarget", b)
    w._select_row(0)
    w.delete_cues()
    assert asked == [3] and a not in w.show_data.cues
    assert all(x.link_target == b.id and x.name == "↪ Pioggia" for x in (l1, l2, l3))
    w._history_flush()                                    # (un passo di cronologia per ogni cancellazione)
    # cancellare l'originale: «elimina anche i collegamenti» (anche nel PANEL)
    w.ask_links_on_delete = lambda origs, links: ("delete", None)
    w._select_row(w.show_data.cues.index(b))
    w.delete_cues()
    assert not any(isinstance(c, LinkCue) for c in w.show_data.all_cues())
    w.undo()                                              # si annulla come ogni modifica
    run(0.3)
    assert any(isinstance(c, LinkCue) and c.name == "↪ Pioggia" for c in w.show_data.all_cues())
    # annulla nella domanda: niente cancellato
    w.ask_links_on_delete = lambda origs, links: None
    bb = next(c for c in w.show_data.cues if c.name == "Pioggia")
    w._select_row(w.show_data.cues.index(bb))
    w.delete_cues()
    assert bb in w.show_data.cues
    # collegamento rotto: non parte
    lk = next(c for c in w.show_data.all_cues() if isinstance(c, LinkCue))
    lk.set_target(None)
    lk.link_target = "inesistente"
    lk.forget_original()
    n0 = len(w.ctrl.log)
    assert w.ctrl.start_cue(lk) is None and lk.is_broken() and "⚠" in lk.name
    from cuevivo.i18n import tr as _tr
    want = _tr("Collegamento '{0}': la cue originale non c'è più", lk.number or lk.id)
    assert any(m == want for _t, m in list(w.ctrl.log)[n0:])
    del w.ask_links_on_delete
    w.show_data.dirty = False


def t_stinger(w):
    """Gruppo Stinger: PRE prima e POST dopo ogni cue (collegamenti inseriti da soli, anche per le cue nuove),
    partenze assieme / alla fine / con GO, PRE della prima e POST dell'ultima escluse, PRE «alla fine» senza
    loop, crossfade tra blocchi, cambio di tipo, cancellazione della cue PRE."""
    import wave as _wave
    import numpy as _np
    from cuevivo.model import LinkCue

    def wav(name, sec):
        path = os.path.join(TMP, name)
        x = (_np.sin(_np.arange(int(48000 * sec)) / 48000 * 2 * _np.pi * 440) * 6000).astype(_np.int16)
        with _wave.open(path, "wb") as wf:
            wf.setnchannels(2)
            wf.setsampwidth(2)
            wf.setframerate(48000)
            wf.writeframes(_np.repeat(x[:, None], 2, axis=1).tobytes())
        return path
    sh = Show()
    sh.settings["output_fullscreen"] = False
    g = Cue("group", number="1", name="Scena", group_mode="stinger")
    a = Cue("audio", number="2", name="A", file=wav("st_a.wav", 1.0), group=g.id)
    b = Cue("audio", number="3", name="B", file=wav("st_b.wav", 1.0), group=g.id)
    sh.cues = [g, a, b]
    pan = sh.add_panel("Stinger")
    jin = Cue("audio", number="90", name="In", file=wav("st_in.wav", 0.6), loop=True)
    jout = Cue("audio", number="91", name="Out", file=wav("st_out.wav", 0.6))
    pan.cues = [jin, jout]
    w._set_show(sh)
    run(0.2)
    cues = w.show_data.cues
    roles = lambda: [(getattr(c, "st_role", "") or c.name, c.trigger) for c in cues[1:]]
    g.st_pre, g.st_post = jin.id, jout.id
    g.st_pre_start, g.st_post_start = "with", "after"
    w._structure_changed()
    assert roles() == [("pre", "manual"), ("A", "with_prev"), ("post", "after_prev"),
                       ("pre", "manual"), ("B", "with_prev"), ("post", "after_prev")], roles()
    assert all(isinstance(c, LinkCue) and c.group == g.id for c in cues[1:] if getattr(c, "st_role", ""))
    assert cues[1].name.startswith("↪ PRE") and cues[1].link_target == jin.id and cues[3].link_target == jout.id
    nums = [c.number for c in cues]
    assert len(set(nums)) == len(nums), nums                              # numeri nuovi, unici
    # nuova cue nel gruppo: PRE e POST attorno (la sua partenza di prima si ricorda)
    w._select_row(cues.index(b))
    c = Cue("audio", number="", name="C", file=wav("st_c.wav", 1.0), trigger="after_prev")
    w._insert_cues([c], cues.index(b) + 1)
    assert w._current_cue() is c and c.group == g.id
    assert [x.name for x in cues[1:] if not getattr(x, "st_role", "")] == ["A", "B", "C"]
    k = cues.index(c)
    assert cues[k - 1].st_role == "pre" and cues[k + 1].st_role == "post" and c.trigger == "with_prev"
    assert c.st_saved_trigger == "after_prev"
    # escludere la PRE della prima e la POST dell'ultima
    g.st_skip_first_pre = g.st_skip_last_post = True
    w._structure_changed()
    assert cues[1] is a and a.trigger == "manual" and not getattr(cues[-1], "st_role", "")
    assert cues[-1] is c
    # GO: PRE assieme, POST alla fine; il playhead si ferma solo sulle righe con GO
    g.st_skip_first_pre = g.st_skip_last_post = False
    w._structure_changed()
    alive = lambda x: x is not None and w.ctrl.instances.get(x.id) is not None
    w.ctrl.set_playhead(0)
    w.go()                                                                 # gruppo: PRE + A
    pre1, post1 = cues[1], cues[3]
    assert wait_until(lambda: alive(pre1) and alive(a), 2)
    assert cues[w.ctrl.playhead].st_role == "pre" and w.ctrl.playhead == 4  # prossima riga con GO
    assert wait_until(lambda: alive(post1), 3)                            # A finita: parte la POST
    w.ctrl.stop_all(0)
    run(0.2)
    # PRE alla fine (in loop: suona una volta), POST con GO
    g.st_pre_start, g.st_post_start = "after", "go"
    w._structure_changed()
    assert a.trigger == "after_prev" and cues[3].trigger == "manual"
    w.ctrl.set_playhead(0)
    w.go()
    assert wait_until(lambda: alive(pre1), 2) and not alive(a)
    assert w.ctrl.instances[pre1.id].no_loop                              # loop della PRE disattivato
    assert wait_until(lambda: alive(a), 3)                                # PRE finita: parte A
    assert w.ctrl.playhead == 3 and cues[3].st_role == "post"             # la POST aspetta il GO
    w.ctrl.stop_all(0)
    run(0.2)
    # crossfade: la PRE del blocco 2 sfuma il blocco 1, non il proprio
    g.st_pre_start, g.st_post_start, g.group_go_xfade = "with", "with", True
    w._structure_changed()
    w.ctrl.set_playhead(0)
    w.go()
    assert wait_until(lambda: alive(a) and alive(cues[3]), 2)
    w.go()                                                                 # blocco 2: PRE + B + POST
    assert wait_until(lambda: alive(b), 2)
    run(0.3)
    assert not alive(a) and alive(b) and alive(cues[cues.index(b) - 1])
    w.ctrl.stop_all(0)
    run(0.2)
    # cancellare la cue PRE originale: ricollegare a un'altra cue
    w.show_list(1)
    w.ask_links_on_delete = lambda origs, links: ("retarget", jout)
    w._select_row(0)
    w.delete_cues()
    del w.ask_links_on_delete
    assert g.st_pre == jout.id and all(x.link_target == jout.id for x in cues if getattr(x, "st_role", ""))
    w.show_list(0)
    # cue disabilitata: la sua PRE e la sua POST anche
    w._select_rows([cues.index(b)])
    w.toggle_disabled()
    kb = cues.index(b)
    assert b.disabled and cues[kb - 1].disabled and cues[kb + 1].disabled and not cues[1].disabled
    w.toggle_disabled()
    assert not cues[kb - 1].disabled
    # torna Sequence: righe PRE/POST tolte, partenze di prima
    g.group_mode = "sequence"
    w._structure_changed()
    assert [x.name for x in cues[1:]] == ["A", "B", "C"]
    assert a.trigger == "manual" and c.trigger == "after_prev" and not c.st_saved_trigger
    w.show_data.dirty = False


def t_disable(w):
    """Cue, gruppi e PANEL disabilitati: non partono in nessun modo, il GO li salta, chi li segue «con/dopo la
    precedente» parte come se non ci fossero; testo grigio e barrato; salvataggio; collegamenti."""
    from PySide6.QtCore import Qt
    from cuevivo.model import LinkCue
    sh = Show()
    sh.settings["output_fullscreen"] = False
    a = Cue("wait", number="1", name="A", duration=5.0)
    b = Cue("wait", number="2", name="B", duration=5.0, trigger="with_prev")
    c = Cue("wait", number="3", name="C", duration=5.0, trigger="with_prev")
    d = Cue("wait", number="4", name="D", duration=5.0)
    g = Cue("group", number="5", name="G")
    m1 = Cue("wait", number="6", name="M1", duration=5.0, group=g.id)
    e = Cue("wait", number="7", name="E", duration=5.0)
    sh.cues = [a, b, c, d, g, m1, e]
    pan = sh.add_panel("Effetti")
    p1 = Cue("wait", number="8", name="P1", duration=5.0)
    pan.cues = [p1]
    w._set_show(sh)
    run(0.2)
    alive = lambda x: w.ctrl.instances.get(x.id) is not None
    w._select_rows([1])
    w.toggle_disabled()                                    # B disabilitata
    assert b.disabled and sh.cue_disabled(b) and not sh.cue_disabled(a)
    idx = w.model.index(1, 2)
    assert w.model.data(idx, Qt.FontRole).strikeOut() and w.model.data(idx, Qt.ForegroundRole) is not None
    assert w.model.data(w.model.index(0, 2), Qt.FontRole) is None
    w.ctrl.set_playhead(0)
    w.go()                                                 # A; B saltata; C «con la precedente» parte lo stesso
    run(0.2)
    assert alive(a) and not alive(b) and alive(c)
    assert w.ctrl.playhead == 3                            # prossima con GO: D
    assert w.ctrl.start_cue(b) is None and not alive(b)    # in nessun modo
    w.ctrl.stop_all(0)
    run(0.1)
    d.disabled = True                                      # il GO salta anche una cue manuale disabilitata
    g.disabled = True                                      # e un gruppo intero
    w.ctrl.set_playhead(3)
    w.go()
    run(0.2)
    assert alive(e) and not alive(d) and not alive(g) and not alive(m1)
    assert sh.cue_disabled(m1)                             # le cue del gruppo disabilitato
    w.ctrl.trigger(m1)
    run(0.1)
    assert not alive(m1)
    w.ctrl.stop_all(0)
    run(0.1)
    # PANEL disabilitato
    w.set_panel_disabled(1, True)
    assert pan.disabled and sh.cue_disabled(p1)
    tab = w.list_tabs.bar.tabText(1)
    assert "\u0336" in tab
    assert w.ctrl.start_cue(p1) is None
    w.set_panel_disabled(1, False)
    assert not sh.cue_disabled(p1) and "\u0336" not in w.list_tabs.bar.tabText(1)
    w.ctrl.start_cue(p1)
    assert alive(p1)
    w.ctrl.stop_all(0)
    run(0.1)
    # collegamento a un originale disabilitato: suona; collegamento disabilitato: no
    lk = LinkCue(link_target=e.id, number="9")
    e.disabled = True
    sh.cues.append(lk)
    w._structure_changed()
    assert w.ctrl.start_cue(lk) is not None
    w.ctrl.stop_all(0)
    lk.disabled = True
    assert w.ctrl.start_cue(lk) is None
    # salvataggio
    pan.disabled = True
    path = os.path.join(TMP, "disabled.cueshow")
    sh.save(path)
    s2 = Show.load(path)
    assert [x.disabled for x in s2.cues] == [False, True, False, True, True, False, True, True]
    assert s2.lists[1].disabled and not s2.lists[0].disabled
    w._select_rows([1, 2])                                 # B disabilitata, C no: le disabilita tutte
    w.toggle_disabled()
    assert b.disabled and c.disabled
    w.toggle_disabled()                                    # tutte disabilitate: le riabilita
    assert not b.disabled and not c.disabled
    w.show_data.dirty = False


def t_text_srt(w):
    """Cue Testo SRT: sottotitoli trovati nel video all'inserimento (importati in una cue e esportati in .srt),
    più lingue con la lingua dello show cambiata dal vivo, tempi seguiti dalla posizione del video, controllo
    dei tempi rispetto alla durata del file."""
    import subprocess
    from cuevivo import srt
    from cuevivo.media import FFMPEG
    base = make_video("srt_base.mp4", sec=4)
    subs = {"ita": "1\n00:00:00,300 --> 00:00:01,500\nUno\n\n2\n00:00:02,000 --> 00:00:03,500\n<i>Due</i>\n",
            "eng": "1\n00:00:00,300 --> 00:00:01,500\nOne\n\n2\n00:00:02,000 --> 00:00:03,500\nTwo\n"}
    files = []
    for k, txt in subs.items():
        fp = os.path.join(TMP, f"srt_in_{k}.srt")
        with open(fp, "w", encoding="utf-8") as f:
            f.write(txt)
        files.append(fp)
    path = os.path.join(TMP, "srt_film.mp4")
    for old in os.listdir(TMP):
        if old.startswith("srt_film.") and old.endswith(".srt"):
            os.remove(os.path.join(TMP, old))
    subprocess.run([FFMPEG, "-v", "error", "-y", "-i", base, "-i", files[0], "-i", files[1],
                    "-map", "0", "-map", "1", "-map", "2", "-c:v", "copy", "-c:a", "copy", "-c:s", "mov_text",
                    "-metadata:s:s:0", "language=ita", "-metadata:s:s:1", "language=eng", path],
                   check=True, capture_output=True)
    st = srt.probe_subs(path)
    assert [(x["lang"], x["text"]) for x in st] == [("it", True), ("en", True)], st
    # lettura e controllo dei tempi
    p = srt.parse("1\n00:00:01,000 --> 00:00:02,000\nA\n\n2\n00:00:01,500 --> 00:00:01,600\nB\n\n"
                  "3\n00:00:09,000 --> 00:00:08,000\nC\n\nx\n\n4\n00:00:12,000 --> 00:00:13,000\nD\n")
    codes = {i[1] for i in p.issues} | {i[1] for i in srt.check_media(p, 10.0, 0.0, 0.0)}
    assert {"overlap", "short", "end_before", "syntax", "beyond"} <= codes, codes
    assert p.text_at(1.55) == "A\nB" and p.text_at(0.5) == "" and p.text_at(12.5) == "D"
    assert srt.lang_from_name("/x/Film.ITA.srt") == "it" and srt.lang_from_name("f_en.vtt") == "en"
    assert srt.decode("perché".encode("cp1252")) == ("perché", "cp1252")
    vtt = srt.parse("WEBVTT\n\n00:01.000 --> 00:02.500 align:start\nCiao\n")
    assert vtt.entries == [(1.0, 2.5, "Ciao", 1)] and not vtt.issues, (vtt.entries, vtt.issues)
    # inserimento del video: i sottotitoli trovati vanno in una cue SRT e in file .srt accanto al video
    sh = Show()
    sh.settings["output_fullscreen"] = False
    w._set_show(sh)
    run(0.2)
    asked = []
    w._ask_subtitles = lambda cue, streams: (asked.append(len(streams)) or ([0, 1], "both"))
    try:
        w._files_dropped([path], 0)
    finally:
        del w._ask_subtitles
    assert asked == [2], asked
    v = next(c for c in sh.cues if c.type == "video")
    sc = next(c for c in sh.cues if c.type == "text")
    assert sc.text_mode == "srt" and sc.srt_target == v.id and sc.srt_auto and sc.trigger == "trigger"
    assert [t["lang"] for t in sc.srt_tracks] == ["it", "en"], sc.srt_tracks
    assert os.path.isfile(os.path.join(TMP, "srt_film.it.srt")) and os.path.isfile(os.path.join(TMP, "srt_film.en.srt"))
    assert "Two" in open(os.path.join(TMP, "srt_film.en.srt"), encoding="utf-8").read()
    # l'ispettore mostra la cue agganciata e il controllo dei tempi
    from PySide6.QtWidgets import QComboBox, QTableWidget
    w.inspector.set_cue(sc)
    run(0.2)
    tbl = next(t for t in w.inspector.findChildren(QTableWidget) if t.columnCount() == 4)
    assert tbl.rowCount() == 2 and tbl.item(1, 0).text() == "en"
    assert any(cb.currentData() == v.id for cb in w.inspector.findChildren(QComboBox))
    # riproduzione: la cue SRT parte con il video e segue la sua posizione; la lingua si cambia dal vivo
    sh.settings["sub_lang"] = "en"
    w.ctrl.start_cue(v)
    assert wait_until(lambda: sc.id in w.ctrl.instances, 5)
    ti = w.ctrl.instances[sc.id]
    assert wait_until(lambda: ti._srt_text == "One", 8), ti._srt_text
    assert wait_until(lambda: ti._srt_text == "Two", 8), ti._srt_text
    w.ctrl.pause_cue(v.id, True)                 # fermo dentro il sottotitolo 2: niente gara con le macchine lente
    run(0.1)
    w._osc_message("/text/lang", ["ita"])
    assert wait_until(lambda: ti._srt_text == "Due", 3), (ti._srt_text, w.ctrl.instances[v.id].position())
    w.ctrl.pause_cue(v.id, False)
    assert ti.status_text().startswith("SRT it")
    w.ctrl.stop_cue(v.id, 0.0)
    assert wait_until(lambda: ti.done, 3), "la cue SRT non finisce con il video"
    # la lingua della cue vince su quella dello show; una lingua che non c'è usa la prima traccia
    sc.srt_lang = "en"
    assert srt.pick_track(sc, sh)["lang"] == "en"
    sc.srt_lang = "de"
    assert srt.pick_track(sc, sh)["lang"] == "it"
    w.ctrl.stop_all(0)
    run(0.2)


def t_text_rec(w):
    """Sequenza di frasi con «Memorizza i tempi»: ogni GO registra i tempi sul file del video agganciato;
    la finestra Tempi e SRT li sposta, li esporta e trasforma la cue in sottotitoli a tempo."""
    from cuevivo import srt
    from cuevivo.ui_subs import TimesDialog
    path = make_video("rec.mp4", sec=6)
    sh = Show()
    sh.settings["output_fullscreen"] = False
    v = Cue("video", number="1", name="Film", file=path)
    t = Cue("text", number="2", name="Frasi", text_content="Uno\n\nDue\n\n_\n\nTre", trigger="with_prev",
            text_rec=True, srt_target=v.id)
    sh.cues[:] = [v, t]
    w._set_show(sh)
    w.ctrl.set_playhead(0)
    run(0.3)
    w.go()
    assert wait_until(lambda: t.id in w.ctrl.instances and v.id in w.ctrl.instances, 5)
    vi = w.ctrl.instances[v.id]
    marks = []
    for at in (1.0, 2.0, 2.5):
        assert wait_until(lambda: vi.position() >= at, 8), vi.position()
        marks.append(vi.position())
        w.go()
        run(0.05)
    assert wait_until(lambda: vi.position() >= 3.0, 8)
    w.ctrl.stop_all(0)
    run(0.3)
    assert t.text_times_ref == v.id, t.text_times_ref
    tm = t.text_times
    assert len(tm) == 4 and all(x[0] is not None and x[1] is not None for x in tm), tm
    assert tm[0][0] < 0.5 and all(abs(tm[k + 1][0] - marks[k]) < 0.3 for k in range(3)), (tm, marks)
    assert all(abs(tm[k][1] - tm[k + 1][0]) < 0.001 for k in range(3)) and tm[3][1] >= 2.9, tm
    # finestra: la frase vuota «_» non diventa un sottotitolo; spostamento, poi trasformazione
    dlg = TimesDialog(w, t, sh)
    p = srt.parse(dlg.srt_text())
    assert [e[2] for e in p.entries] == ["Uno", "Due", "Tre"], p.entries
    # marker sul video: per una riga, poi per tutti i tempi (senza doppioni; la riga «_» non ne crea)
    assert dlg.add_markers(v.id, [1]) == 1 and [m["name"] for m in v.markers] == ["Due"]
    assert dlg.add_markers(v.id) == 2 and [m["name"] for m in v.markers] == ["Uno", "Due", "Tre"], v.markers
    assert abs(v.markers[1]["t"] - round(tm[1][0], 3)) < 0.002
    dlg.shift_all(0.5)
    dlg.convert(v.id, "ita")
    dlg.deleteLater()
    assert t.text_mode == "srt" and t.srt_target == v.id and t.trigger == "trigger" and t.srt_auto
    assert [k["lang"] for k in t.srt_tracks] == ["it"]
    p2 = srt.parse(t.srt_tracks[0]["srt"])
    assert abs(p2.entries[1][0] - (round(tm[1][0], 3) + 0.5)) < 0.002, (p2.entries, tm)
    assert "Uno" in t.text_content                 # il testo della sequenza resta
    # tempi mancanti: la fine è l'inizio della frase dopo (al massimo 3 s)
    txt = srt.phrases_to_srt(["A", "B", "C"], [[1.0, None], [2.0, None], [None, None]])
    assert [(e[0], e[1], e[2]) for e in srt.parse(txt).entries] == [(1.0, 2.0, "A"), (2.0, 5.0, "B")]
    assert srt.parse_time("00:01:02,500") == 62.5 and srt.parse_time("1:02.5") == 62.5 and srt.parse_time("x") is None


def t_text_no_master(w):
    """Testo «non inviare allo schermo master»: solo nell'anteprima sul master e su uno slave di ridondanza,
    sullo schermo di uno slave normale."""
    from PySide6.QtGui import QImage, QPainter
    from cuevivo.outputs import secondary
    from cuevivo.video_output import render
    sh = Show()
    sh.settings["output_fullscreen"] = False
    t = Cue("text", number="1", name="Sopratitoli", text_content="Uno\n\nDue", text_no_master=True,
            text_bg="#ffffff", text_bg_opacity=100.0)
    sh.cues[:] = [t]
    w._set_show(sh)
    run(0.2)
    w.ctrl.start_cue(t)
    run(0.2)

    def lit(output):
        img = QImage(192, 108, QImage.Format_ARGB32)
        img.fill(0)
        p = QPainter(img)
        render(p, w.comp, 192, 108, output=output)
        p.end()
        return sum(1 for x in range(0, 192, 4) for y in range(0, 108, 4) if img.pixelColor(x, y).value() > 128)
    hub = w.cluster
    old = hub.role, hub.mode
    try:
        assert lit(False) > 0 and lit(True) == 0, (lit(False), lit(True))     # anteprima sì, uscita no
        hub.role, hub.mode = "slave", "redundancy"
        w._cluster_indicator()
        assert not secondary() and lit(True) == 0                             # ridondanza: come il master
        hub.role, hub.mode = "slave", "slave"
        w._cluster_indicator()
        assert secondary() and lit(True) > 0                                  # slave normale: sullo schermo
        hub.role, hub.mode = old
        w._cluster_indicator()
        assert not secondary()
        assert w._mirror_texts_info() == {t.id: {"i": 0}}                     # il master lo passa agli slave
        t.text_no_master = False                                              # cambiato dal vivo
        w.ctrl.instances[t.id].refresh()
        assert lit(True) > 0
        assert w._mirror_texts_info() == {}
        t.text_no_master = True
        w.ctrl.stop_all(0)
        run(0.2)
        # slave normale: mostra le frasi (e i sottotitoli SRT) in corso sul master, senza il video
        s = Cue("text", number="2", name="SRT", text_mode="srt", srt_target="nessun-video", text_no_master=True,
                srt_tracks=[{"lang": "it", "srt": "1\n00:00:01,000 --> 00:00:03,000\nPrimo\n"}])
        sh.cues.append(s)
        hub.role, hub.mode, hub.lost = "slave", "slave", False
        w._cluster_indicator()
        w._cluster_state({"ph": {}, "run": {}, "texts": {t.id: {"i": 1}, s.id: {"i": 1, "p": 1.5, "go": True}}})
        run(0.2)
        ti, si = w.ctrl.instances.get(t.id), w.ctrl.instances.get(s.id)
        assert ti is not None and ti.idx == 1 and not ti.captures_go and lit(True) > 0
        assert si is not None and si._srt_text == "Primo", getattr(si, "_srt_text", None)
        w._cluster_state({"ph": {}, "run": {}, "texts": {}})                  # finiti sul master
        assert wait_until(lambda: ti.done and si.done, 3)
    finally:
        hub.role, hub.mode = old
        w._cluster_indicator()
        w.ctrl.stop_all(0)
        run(0.2)


def t_text_local_lang(w):
    """Lingua dei sottotitoli di questa istanza (es. uno slave): vince sulla lingua dello show, non su quella
    fissata nella cue; resta nelle preferenze; menu e OSC /text/lang/local."""
    from cuevivo import srt
    sh = Show()
    sh.settings["output_fullscreen"] = False
    sh.settings["sub_lang"] = "it"
    c = Cue("text", number="1", text_mode="srt", srt_tracks=[{"lang": "it", "srt": ""}, {"lang": "en", "srt": ""},
                                                             {"lang": "sl", "srt": ""}])
    sh.cues[:] = [c]
    w._set_show(sh)
    run(0.1)
    try:
        assert srt.pick_track(c, sh)["lang"] == "it"
        w.set_local_sub_lang("ENG")
        assert srt.local_lang() == "en" and w.qs.value("sub_lang_local") == "en"
        assert srt.pick_track(c, sh)["lang"] == "en"
        c.srt_lang = "sl"
        assert srt.pick_track(c, sh)["lang"] == "sl"             # la lingua fissata nella cue resta
        c.srt_lang = ""
        w._fill_sublang()
        checked = [a.text() for a in w.sublang_menu.actions() if a.isChecked()]
        assert checked == [srt.lang_label("en")], checked
        w._osc_message("/text/lang/local", ["sl"])
        assert srt.pick_track(c, sh)["lang"] == "sl"
        w._osc_message("/text/lang/local", [])
        assert srt.local_lang() == "" and srt.pick_track(c, sh)["lang"] == "it"
    finally:
        w.set_local_sub_lang("")


def t_update_check(w):
    """Controllo della nuova versione in un thread: se il sito ne ha una più recente, accanto ad «Aiuto» compare
    la scritta rossa che apre la pagina; con una versione uguale o più vecchia (o senza rete) niente."""
    import http.server
    import threading
    from cuevivo.i18n import tr
    from cuevivo.update_check import PAGE_URL, UpdateChecker, is_newer, parse_version
    assert parse_version("1.0.32\n") == "1.0.32" and parse_version('{"version": "v1.1.0"}') == "1.1.0"
    assert parse_version("<html>errore</html>") is None
    assert is_newer("1.0.32", "1.0.31") and is_newer("1.1", "1.0.31") and not is_newer("1.0.31", "1.0.31")
    assert not is_newer("1.0.9", "1.0.31")
    answer = {"text": "1.0.32"}
    seen = []

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append((self.path, self.headers.get("User-Agent", "")))
            b = answer["text"].encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)

        def log_message(self, *a):
            pass
    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_port}/version.php"
    try:
        old = UpdateChecker(w, "1.0.32", url=url)          # stessa versione: niente
        old.start()
        run(0.8)
        assert old.label is None
        up = UpdateChecker(w, "1.0.31", url=url)
        up.start()
        assert wait_until(lambda: up.label is not None and up.label.isVisible(), 5)
        assert tr("Vedi la nuova versione") in up.label.text() and PAGE_URL in up.label.text()
        assert "#ff4040" in up.label.text() and up.label.openExternalLinks()
        run(0.1)
        g = w.menuBar().actionGeometry(w.help_menu.menuAction())
        assert up.label.x() > g.right(), (up.label.x(), g.right())
        # statistiche d'uso: versione, sistema, architettura, codice anonimo stabile
        import urllib.parse as _up
        from cuevivo import __version__
        from cuevivo.update_check import arch, os_family
        qs = [_up.parse_qs(_up.urlparse(p).query) for p, _ua in seen]
        assert len(qs) >= 2 and all(q["v"] == [__version__] and q["os"] == [os_family()] and q["arch"] == [arch()]
                                    and q["osver"][0] and len(q["id"][0]) >= 16 for q in qs), seen
        assert len({q["id"][0] for q in qs}) == 1 and seen[0][1].startswith("Cuevivo/" + __version__ + " (")
        none = UpdateChecker(w, "1.0.31", url="http://127.0.0.1:9/nessuno")   # senza risposta: niente
        none.start()
        run(0.5)
        assert none.label is None
    finally:
        srv.shutdown()
        for c in (locals().get("up"), locals().get("old")):
            if c is not None and c.label is not None:
                c.label.deleteLater()


def t_active_view(w):
    """Cue attive: dimensione delle righe, filtri (niente gruppi, solo media), finestra separata e riaggancio."""
    from cuevivo.ui_cuelist import ActivePanel
    sh = Show()
    sh.settings["output_fullscreen"] = False
    a = tone("act.wav", 4)
    g = Cue("group", number="1", name="Gruppo", group_mode="all")
    c1 = Cue("audio", number="2", name="Suono", file=a, group=g.id)
    o = Cue("wait", number="3", name="Attesa", duration=10.0)
    sh.cues[:] = [g, c1, o]
    w._set_show(sh)
    run(0.2)
    try:
        w.ctrl.start_cue(g)
        w.ctrl.start_cue(o)
        assert wait_until(lambda: c1.id in w.ctrl.instances, 3)
        names = lambda p: [c.name for _k, c, _x in p._items()]
        assert set(names(w.active)) == {"Gruppo", "Suono", "Attesa"}, names(w.active)
        w.set_active_view(hide_groups=True)
        assert set(names(w.active)) == {"Suono", "Attesa"}
        w.set_active_view(only_media=True)
        assert names(w.active) == ["Suono"]
        w.set_active_view(scale_index=3)
        assert w.active.scale == ActivePanel.SCALES[3]
        w.active.repaint()
        assert w.active.minimumHeight() >= int(ActivePanel.ROW_H * 1.9)
        win = w.float_active()
        run(0.2)
        assert win.isVisible() and not w.active_dock.isVisible() and w.active_placeholder.isVisible()
        assert win.panel.scale == ActivePanel.SCALES[3] and names(win.panel) == ["Suono"]
        assert str(w.qs.value("active_floating")).lower() in ("true", "1")
        win.close()                                     # chiudere la finestra la riaggancia
        run(0.2)
        assert w.active_window is None and w.active_dock.isVisible() and not w.active_placeholder.isVisible()
        assert str(w.qs.value("active_floating")).lower() in ("false", "0")
    finally:
        w.set_active_view(scale_index=1, hide_groups=False, only_media=False)
        if getattr(w, "active_window", None) is not None:
            w.dock_active()
        w.ctrl.stop_all(0)
        run(0.2)


def t_find_edit(w):
    """Trova e modifica: ricerca in tutte le liste, volume ±dB, fade, IN/OUT (e toglierli), abilita/disabilita,
    annulla."""
    sh = Show()
    sh.settings["output_fullscreen"] = False
    a = tone("fe.wav", 2)
    v = make_video("fe.mp4", 2)
    sh.cues[:] = [Cue("audio", number="1", name="Pioggia", file=a, level_db=-2.0),
                  Cue("audio", number="2", name="Tuono", file=a),
                  Cue("video", number="3", name="Pioggia video", file=v, fade_link=True),
                  Cue("osc", number="4", name="Pioggia OSC")]
    sh.add_panel("Effetti").cues.append(Cue("audio", number="E1", name="pioggia forte", file=a, notes="AD"))
    w._set_show(sh)
    run(0.2)
    d = w.find_edit_dialog()
    try:
        d.text.setText("pioggia")
        assert len(d.found) == 4 and len(d.checked_cues()) == 4, [c.name for _l, c in d.found]
        d.type.setCurrentIndex(d.type.findData("audio"))
        assert [c.name for _l, c in d.found] == ["Pioggia", "pioggia forte"]
        assert d.apply("level", -3.0) == 2
        cues = {c.name: c for c in w.show_data.all_cues()}
        assert cues["Pioggia"].level_db == -5.0 and cues["pioggia forte"].level_db == -3.0
        assert cues["Tuono"].level_db == 0.0
        w.undo()                                        # un solo passo per tutta la modifica
        cues = {c.name: c for c in w.show_data.all_cues()}
        assert cues["Pioggia"].level_db == -2.0 and cues["pioggia forte"].level_db == 0.0
        d.type.setCurrentIndex(d.type.findData("video"))
        d.search()
        assert d.apply("fade_in", 1.5) == 1
        vc = next(c for c in w.show_data.all_cues() if c.type == "video")
        assert vc.fade_in == 1.5 and vc.v_fade_in == 1.5
        # IN / OUT con i fade (audio e video; l'OSC no), poi tolti
        d.type.setCurrentIndex(0)
        d.text.setText("pioggia")
        d.sp_in.setValue(0.5)
        d.sp_out.setValue(1.5)
        d.sp_io_fin.setValue(0.2)
        d.sp_io_fout.setValue(0.3)
        assert d.apply_inout() == 3
        cues = {c.name: c for c in w.show_data.all_cues()}
        for nm in ("Pioggia", "Pioggia video", "pioggia forte"):
            c = cues[nm]
            assert (c.start, c.end, c.fade_in, c.fade_out) == (0.5, 1.5, 0.2, 0.3), (nm, c.start, c.end)
        assert cues["Pioggia video"].v_fade_out == 0.3 and cues["Tuono"].start == 0.0
        w.undo()
        assert {c.name: c for c in w.show_data.all_cues()}["Pioggia"].start == 0.0
        w.redo()
        cues = {c.name: c for c in w.show_data.all_cues()}
        assert cues["Pioggia"].start == 0.5
        # senza i fade: i fade restano; OUT prima di IN: nessuna modifica
        d.ck_io_fades.setChecked(False)
        d.sp_in.setValue(0.8)
        d.sp_out.setValue(1.2)
        assert d.apply_inout() == 3
        cues = {c.name: c for c in w.show_data.all_cues()}
        assert (cues["Pioggia"].start, cues["Pioggia"].end, cues["Pioggia"].fade_in) == (0.8, 1.2, 0.2)
        d.sp_out.setValue(0.4)
        assert d.apply_inout() == 0 and cues["Pioggia"].end == 1.2
        # OUT oltre la fine del file (durata nota): fine file
        w.loader.info[a] = dict(w.loader.info.get(a) or {}, duration=2.0)
        d.sp_in.setValue(0.0)
        d.sp_out.setValue(9.0)
        d.apply_inout()
        assert cues["Pioggia"].end == 0.0 and cues["Pioggia"].start == 0.0
        # togli IN/OUT: tutto il file
        d.sp_in.setValue(0.5)
        d.sp_out.setValue(1.5)
        d.apply_inout()
        assert d.apply("inout_off") == 3
        cues = {c.name: c for c in w.show_data.all_cues()}
        assert all((cues[n].start, cues[n].end) == (0.0, 0.0) for n in ("Pioggia", "Pioggia video", "pioggia forte"))
        assert d.apply("inout_off") == 0
        d.ck_io_fades.setChecked(True)
        # abilita / disabilita in blocco: le «varianti» (es. tutte le cue con «AD» nelle note)
        d.type.setCurrentIndex(0)
        d.text.setText("AD")
        assert [c.name for _l, c in d.found] == ["pioggia forte"]
        assert d.apply("disable") == 1
        assert next(c for c in w.show_data.all_cues() if c.name == "pioggia forte").disabled
        d.text.setText("")
        d.state.setCurrentIndex(d.state.findData("off"))
        assert [c.name for _l, c in d.found] == ["pioggia forte"]
        assert d.apply("enable") == 1 and not d.found
    finally:
        d.close()


def t_cue_sheet(w):
    """Cue sheet: CSV (separatore «;») e PDF con tutte le liste, note, marker, cue disabilitate."""
    import csv as _csv
    sh = Show()
    sh.settings["output_fullscreen"] = False
    a = tone("cs.wav", 3)
    sh.cues[:] = [Cue("audio", number="1", name="Apertura", file=a, notes="Al buio",
                      markers=[{"t": 1.0, "name": "entra attore"}]),
                  Cue("memo", number="2", name="Cambio scena", disabled=True)]
    sh.add_panel("Effetti").cues.append(Cue("wait", number="E1", name="Pausa", duration=4.0))
    w._set_show(sh)
    run(0.3)
    p = w.export_cue_sheet(os.path.join(TMP, "sheet.csv"))
    with open(p, encoding="utf-8-sig") as f:
        rows = list(_csv.reader(f, delimiter=";"))
    assert len(rows) == 6, rows                                        # + una riga di durata totale per PANEL
    assert rows[1][0] == sh.main.name and rows[1][1] == "1" and "Apertura" in rows[1]
    assert "Al buio" in rows[1] and any("entra attore" in x for x in rows[1])
    assert rows[2][-1] == "✕" and rows[4][0] == "Effetti" and "Pausa" in rows[4]
    assert "Durata totale" in rows[3][3] and rows[5][0] == "Effetti" and "Durata totale" in rows[5][3]
    # durata totale dai punti IN/OUT delle cue audio e video abilitate
    assert wait_until(lambda: w.loader.duration(a) > 2.9, 5)
    c1 = sh.main.cues[0]
    c1.start, c1.end = 0.5, 2.5
    sh.main.cues.append(Cue("audio", number="3", name="Altra", file=a))           # 3 s intera
    sh.main.cues.append(Cue("audio", number="4", name="Spenta", file=a, disabled=True))
    sh.main.cues.append(Cue("audio", number="5", name="Insieme", file=a, trigger="with_prev"))
    tot, miss = w.list_total(sh.main)
    assert abs(tot - 8.0) < 0.05 and miss == 0, (tot, miss)
    # opzioni: solo alcuni PANEL, solo le cue che partono con il GO
    head, lists = w.cue_sheet_rows(lists=[0], go_only=True)
    assert [l.name for l, _r in lists] == [sh.main.name]
    assert [r[0] for r in lists[0][1]] == ["1", "2", "3", "4"], lists[0][1]          # niente «Insieme»
    p = w.export_cue_sheet(os.path.join(TMP, "sheet_opt.csv"), options={"lists": [1], "go_only": False})
    with open(p, encoding="utf-8-sig") as f:
        rows = list(_csv.reader(f, delimiter=";"))
    assert {r[0] for r in rows[1:]} == {"Effetti"}, rows
    htm = w._cue_sheet_html(*w.cue_sheet_rows())
    assert "Durata totale (IN–OUT delle cue audio e video): 00:08" in htm, htm[:600]
    # carta Letter e A4 (orizzontali)
    import re as _re0
    for paper, size in (("Letter", (792, 612)), ("A4", (842, 595))):
        p = w.export_cue_sheet(os.path.join(TMP, f"sheet_{paper}.pdf"), options={"paper": paper})
        with open(p, "rb") as f:
            box = _re0.search(rb"/MediaBox\s*\[\s*0\s+0\s+([\d.]+)\s+([\d.]+)", f.read())
        assert box and (round(float(box.group(1))), round(float(box.group(2)))) == size, (paper, box)
    # finestra delle opzioni: tutti i PANEL spuntati, almeno uno per andare avanti
    from cuevivo.window.tools import CueSheetOptionsDialog
    dlg = CueSheetOptionsDialog(sh, w.qs, w)
    assert dlg.options()["lists"] == [0, 1]
    for _i, cb in dlg.lists:
        cb.setChecked(False)
    from PySide6.QtWidgets import QDialogButtonBox
    assert not dlg.bb.button(QDialogButtonBox.Ok).isEnabled()
    dlg.lists[1][1].setChecked(True)
    dlg.go_only.setChecked(True)
    dlg.paper.setCurrentIndex(dlg.paper.findData("Letter"))
    assert dlg.options() == {"paper": "Letter", "go_only": True, "lists": [1]}
    dlg.reject()
    # testo nero anche col tema scuro (la tavolozza dell'app ha il testo grigio chiaro)
    from PySide6.QtCore import QSizeF
    from PySide6.QtGui import QColor, QImage, QPainter, QPalette, QTextDocument
    old_pal = QApplication.palette()
    dark = QPalette(old_pal)
    for role in (QPalette.Text, QPalette.WindowText):
        dark.setColor(role, QColor(220, 220, 220))
    QApplication.setPalette(dark)
    try:
        doc = QTextDocument()
        doc.setHtml(w._cue_sheet_html(*w.cue_sheet_rows()))
        body = QSizeF(900, 600)
        doc.setPageSize(body)
        img = QImage(900, 600, QImage.Format_RGB32)
        img.fill(QColor(255, 255, 255))
        pp = QPainter(img)
        w._draw_sheet_page(pp, doc, 0, body)
        pp.end()
        darkest = min(QColor(img.pixel(x, y)).lightness() for x in range(0, 900, 2) for y in range(0, 200, 2))
        assert darkest < 40, darkest
    finally:
        QApplication.setPalette(old_pal)
    del sh.main.cues[2:]
    c1.start, c1.end = 0.0, 0.0
    p = w.export_cue_sheet(os.path.join(TMP, "sheet.pdf"))
    with open(p, "rb") as f:
        assert f.read(5) == b"%PDF-"
    assert os.path.getsize(p) > 1000
    # PDF: niente colonna Marker (resta nel CSV), note più larghe; nei GRID il tipo di pulsante
    head, lists = w.cue_sheet_rows()
    htm = w._cue_sheet_html(head, lists)
    assert "Marker" not in htm and "entra attore" not in htm and "Al buio" in htm and "Pulsante" not in htm
    assert "width='46%'" in htm
    g = sh.add_panel("Pad", kind="grid")
    g.grid_click = "toggle"
    rel = Cue("memo", number="G9", name="Dopo")
    g.cues += [Cue("memo", number="G1", name="Di serie"), Cue("memo", number="G2", name="Normale", grid_button=""),
               Cue("memo", number="G3", name="Spinta", grid_button="push", grid_release=rel.id),
               Cue("memo", number="G4", name="Tog", grid_button="toggle"), rel]
    w._set_show(sh)
    run(0.2)
    head, lists = w.cue_sheet_rows()
    ib = head.index("Pulsante")
    rows = dict((l.name, r) for l, r in lists)
    assert [r[ib] for r in rows["Pad"]][:4] == ["Toggle", "Toggle", "Pushbutton (al rilascio: G9)", "Toggle"], rows["Pad"]
    assert all(r[ib] == "" for r in rows["Effetti"])
    g.grid_click = "restart"                                    # clic del PANEL «riavvia»: Normale
    head, lists = w.cue_sheet_rows()
    rows = dict((l.name, r) for l, r in lists)
    assert [r[ib] for r in rows["Pad"]][:2] == ["Normale", "Normale"]
    htm = w._cue_sheet_html(head, lists)
    assert htm.count("Pulsante") == 1 and "Pushbutton (al rilascio: G9)" in htm and "width='40%'" in htm
    sh.lists.remove(g)
    # leggibile: con 120 cue il testo a grandezza normale occupa più pagine (rimpicciolito stava tutto in una)
    import re as _re
    sh.main.cues[:] = [Cue("memo", number=str(i), name=f"Cue {i}") for i in range(120)]
    w._set_show(sh)
    run(0.2)
    p = w.export_cue_sheet(os.path.join(TMP, "sheet_long.pdf"))
    with open(p, "rb") as f:
        pages = len(_re.findall(rb"/Type\s*/Page(?!s)", f.read()))
    assert 3 <= pages <= 8, pages


def t_snapshots(w):
    """Copie precedenti: ogni salvataggio tiene la versione sovrascritta (non i doppioni), al massimo
    SNAP_KEEP; si riprende una copia e lo show resta da salvare."""
    import shutil as _sh
    from cuevivo.window import tools
    path = os.path.join(TMP, "snap.cueshow")
    _sh.rmtree(w.snapshot_dir(path), ignore_errors=True)
    if os.path.exists(path):
        os.remove(path)
    sh = Show()
    sh.settings["output_fullscreen"] = False
    sh.cues[:] = [Cue("memo", number="1", name="Prima")]
    sh.path = path
    w._set_show(sh)
    assert w.save() and w.snapshots() == []              # primo salvataggio: niente da conservare
    assert w.save() and w.snapshots() == []              # nessun cambiamento: nessuna copia
    w.show_data.cues[0].name = "Seconda"
    w.show_data.dirty = True
    assert w.save() and len(w.snapshots()) == 1
    w.show_data.cues[0].name = "Terza"
    w.show_data.dirty = True
    time.sleep(1.05)
    assert w.save() and len(w.snapshots()) == 2
    old = tools.SNAP_KEEP
    tools.SNAP_KEEP = 2
    try:
        for k in range(2):
            w.show_data.cues[0].name = f"Altra {k}"
            w.show_data.dirty = True
            time.sleep(1.05)
            w.save()
        assert len(w.snapshots()) == 2                   # le più vecchie si tolgono
    finally:
        tools.SNAP_KEEP = old
    from cuevivo.ui_batch import SnapshotsDialog
    d = SnapshotsDialog(w)
    assert d.list.count() == 2 and d.b_restore.isEnabled()
    d.close()
    assert w.restore_snapshot(w.snapshots()[0][0])
    assert w.show_data.cues[0].name == "Altra 0" and w.show_data.dirty and w.show_data.path == path
    w.show_data.dirty = False


def t_active_feed(w):
    """Cue attive per i programmi OSC (Script Follower): abbonamento dopo l'hello, stato in JSON a ogni
    cambiamento e mentre le cue vanno, filtri, stop e pausa dal programma, l'hello non perde l'abbonamento."""
    import json as _json
    import threading
    from pythonosc.dispatcher import Dispatcher
    from pythonosc.osc_server import ThreadingOSCUDPServer
    got = []
    disp = Dispatcher()
    disp.map("/cuestage/active", lambda addr, *a: got.append(_json.loads(a[0])))
    srv = ThreadingOSCUDPServer(("127.0.0.1", 0), disp)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]
    sh = Show()
    sh.settings["output_fullscreen"] = False
    a = tone("feed.wav", 6)
    g = Cue("group", number="1", name="Gruppo", group_mode="all")
    c1 = Cue("audio", number="2", name="Pioggia", file=a, group=g.id)
    o = Cue("wait", number="3", name="Attesa", duration=20.0)
    sh.cues[:] = [g, c1, o]
    w._set_show(sh)
    run(0.2)
    hello = ["Script Follower", "1.0", "regia", port, "sf-test"]
    try:
        w._osc_client("127.0.0.1", "/cuestage/client/hello", hello)
        w._osc_client("127.0.0.1", "/cuestage/client/active/subscribe", ["sf-test", 10.0])
        assert wait_until(lambda: got, 3) and got[-1]["cues"] == [] and got[-1]["v"] == 1
        assert got[-1]["standby"]["number"] == "1"
        w.ctrl.start_cue(g)
        w.ctrl.start_cue(o)
        assert wait_until(lambda: {g.id, c1.id, o.id} <= {x["id"] for x in got[-1]["cues"]}, 3), got[-1]
        snap = {x["id"]: x for x in got[-1]["cues"]}
        p = snap[c1.id]
        assert p["state"] == "run" and p["type"] == "audio" and p["list"] == sh.main.name and p["color"].startswith("#")
        assert p["total"] and abs(p["total"] - 6.0) < 0.2 and p["in_group"] and snap[g.id]["group"]
        n0, e0 = len(got), p["elapsed"]
        # mentre suona: ~10 al secondo, tempo che avanza (attesa: su un computer lento possono servire più di 0,6 s)
        assert wait_until(lambda: len(got) - n0 >= 3 and {x["id"]: x for x in got[-1]["cues"]}.get(
            c1.id, {}).get("elapsed", 0) > e0, 4), (len(got) - n0, e0)
        w._osc_client("127.0.0.1", "/cuestage/client/hello", hello)       # l'hello periodico non lo cancella
        w._osc_client("127.0.0.1", "/cuestage/client/active/subscribe", ["sf-test", 10.0, "nogroups,media"])
        assert wait_until(lambda: [x["id"] for x in got[-1]["cues"]] == [c1.id], 3), got[-1]["cues"]
        w._osc_client("127.0.0.1", "/cuestage/client/active/pause", [c1.id])
        assert wait_until(lambda: got[-1]["cues"] and got[-1]["cues"][0]["state"] == "paused", 3)
        w._osc_client("127.0.0.1", "/cuestage/client/active/stop", [c1.id, 0.0])
        assert wait_until(lambda: got[-1]["cues"] == [], 3), got[-1]
        w._osc_client("127.0.0.1", "/cuestage/client/active/unsubscribe", ["sf-test"])
        run(0.2)
        n1 = len(got)
        run(2.5)
        assert len(got) == n1                              # disdetto: più niente
        from cuevivo.active_feed import MAX_BYTES, encode
        big = {"v": 1, "cues": [{"id": str(i), "name": "x" * 200} for i in range(1000)]}
        out = _json.loads(encode(big))
        assert len(encode(big).encode()) <= MAX_BYTES and out["more"] == 1000 - len(out["cues"]) > 0
    finally:
        w._osc_client("127.0.0.1", "/cuestage/client/bye", ["sf-test"])
        srv.shutdown()
        w.ctrl.stop_all(0)
        run(0.2)


def t_long_names(w):
    """Nomi di cue, file e PANEL lunghissimi a 1366 px di larghezza: la finestra non si allarga, la barra in alto
    non scorre, standby e tab con i puntini (testo intero nel suggerimento), menu dell'ispettore stretti."""
    from PySide6.QtWidgets import QLabel
    from cuevivo.i18n import tr
    from cuevivo.main_window import _BarScroll
    long = "Nome di cue lunghissimo " * 8
    a = tone("Un file con un nome davvero molto ma molto lungo per provare la larghezza della finestra.wav", 1)
    sh = Show()
    sh.settings["output_fullscreen"] = False
    sh.cues[:] = [Cue("audio", number="1", name=long, file=a), Cue("fade", number="2", name=long, target="1"),
                  Cue("text", number="3", name=long, text_content="x")]
    sh.add_panel("PANEL " + long).cues.append(Cue("audio", number="P1", name=long, file=a))
    old = w.size()
    w.resize(1366, 740)
    w._set_show(sh)
    run(0.3)
    try:
        for r in range(3):
            w._select_row(r)
            w.ctrl.set_playhead(r)
            run(0.2)
            ins = w.inspector
            for i in range(ins.tabs.count()):
                ins.tabs.setCurrentIndex(i)
                run(0.05)
                page = ins.tabs.currentWidget()
                page = page.widget() if hasattr(page, "widget") and page.widget() is not None else page
                assert page.minimumSizeHint().width() < 1200, (r, ins._tab_keys[i], page.minimumSizeHint().width())
            assert w.minimumSizeHint().width() <= 1366 and w.width() <= 1366, (w.minimumSizeHint(), w.width())
        # menu dell'ispettore larghi quanto il loro testo, non quanto la riga
        from PySide6.QtWidgets import QComboBox
        w._select_row(1)
        run(0.2)
        ins = w.inspector
        ins.tabs.setCurrentIndex(ins._tab_keys.index("Fade"))
        run(0.2)
        cbs = [c for c in ins.tabs.currentWidget().findChildren(QComboBox) if c.isVisible()]
        fits = lambda c: c.width() <= min(c.fontMetrics().horizontalAdvance(c.currentText()),
                                          c.fontMetrics().averageCharWidth() * 32) + 70
        assert cbs and all(fits(c) for c in cbs), [(c.width(), c.currentText()) for c in cbs]
        assert all(c.width() < 500 for c in cbs)
        # larghezza dinamica: segue la voce scelta
        shape = next(c for c in cbs if c.count() > 1 and not c.isEditable())
        widths = set()
        for k in range(shape.count()):
            shape.setCurrentIndex(k)
            assert fits(shape), (shape.width(), shape.currentText())
            widths.add(shape.width())
        assert len(widths) > 1
        # raggruppate a sinistra: nella scheda Base «Ritardo» sta subito dopo la tendina «Avvio»
        ins.tabs.setCurrentIndex(ins._tab_keys.index("Base"))
        run(0.2)
        base = ins.tabs.currentWidget()
        trig = next(c for c in base.findChildren(QComboBox) if c.isVisible() and c.findData("with_prev") >= 0)
        lab = next(l for l in base.findChildren(QLabel) if l.isVisible() and l.text() == tr("Ritardo"))
        gap = lab.mapTo(base, lab.rect().topLeft()).x() - trig.mapTo(base, trig.rect().topRight()).x()
        assert 0 <= gap < 40 and lab.width() < 120, (gap, lab.width())
        # campi di testo non più larghi del contenuto (anche nome e file), raggruppati a sinistra
        from PySide6.QtWidgets import QLineEdit
        les = [e for e in base.findChildren(QLineEdit) if e.isVisible() and not isinstance(e.parentWidget(), QComboBox)]
        assert les and all(e.width() <= 600 for e in les), [(e.width(), e.text()[:30]) for e in les]
        ins.tabs.setCurrentIndex(ins._tab_keys.index("Trigger"))
        run(0.2)
        les = [e for e in ins.tabs.currentWidget().findChildren(QLineEdit)
               if e.isVisible() and not isinstance(e.parentWidget(), QComboBox)]
        assert les and all(e.width() <= 600 for e in les), [e.width() for e in les]
        # lista: la colonna Stato riempie lo spazio che resta, senza barra di scorrimento orizzontale
        run(0.2)
        assert w.table.horizontalScrollBar().maximum() == 0, w.table.horizontalScrollBar().maximum()
        bar = w.findChildren(_BarScroll)[0]
        assert bar.horizontalScrollBar().maximum() == 0, bar.horizontalScrollBar().maximum()
        shown = QLabel.text(w.standby)
        assert shown.endswith("…") and long.strip() in w.standby.text() and w.standby.toolTip()
        tab = w.list_tabs.bar.tabText(1)
        assert "…" in tab and len(tab) < 40 and long.strip() in w.list_tabs.bar.tabToolTip(1)
        # cue attive (nel pannello e nella finestra separata): nomi con i puntini, larghezza invariata
        w.ctrl.start_cue(sh.cues[0])
        w.ctrl.start_cue(sh.lists[1].cues[0])
        run(0.3)
        win = w.float_active()
        win.resize(420, 400)
        run(0.3)
        for panel in (w.active, win.panel):
            panel.repaint()
            # su un computer lento le due cue possono comparire dopo qualche decimo di secondo
            assert wait_until(lambda: (panel.repaint(), len(panel.labels) == 2)[1], 3), panel.labels
            assert all(l.endswith("…") for l in panel.labels), panel.labels
            assert panel.minimumSizeHint().width() < 300
        assert win.minimumSizeHint().width() < 420 and w.minimumSizeHint().width() <= 1366
    finally:
        if getattr(w, "active_window", None) is not None:
            w.dock_active()
        w.ctrl.stop_all(0)
        run(0.2)
        w.resize(old)
        w.show_data.dirty = False


def t_active_scrub(w):
    """Cue attive: trascinando il cursore della barra la cue si sospende, al rilascio riprende dal punto scelto
    (se era in pausa resta in pausa)."""
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest
    sh = Show()
    sh.settings["output_fullscreen"] = False
    a = tone("scrub.wav", 8)
    c = Cue("audio", number="1", name="Scrub", file=a)
    sh.cues[:] = [c]
    w._set_show(sh)
    w.loader.audio_now(a)
    run(0.2)
    w.set_active_view(scale_index=1)
    try:
        w.ctrl.start_cue(c)
        inst = w.ctrl.instances[c.id]
        assert wait_until(lambda: inst.position() > 0.3, 5)
        w.active.repaint()
        bar = w.active.bars[0][0]
        at = lambda f: QPoint(int(bar.left() + bar.width() * f), int(bar.center().y()))
        QTest.mousePress(w.active, Qt.LeftButton, Qt.NoModifier, at(0.5))
        run(0.1)
        assert inst.paused, "durante il trascinamento la cue è sospesa"
        p0 = inst.position()
        QTest.mouseMove(w.active, at(0.75))
        run(0.3)
        assert inst.paused and abs(inst.position() - p0) < 0.05 and abs(w.active._scrub["t"] - 6.0) < 0.2
        QTest.mouseRelease(w.active, Qt.LeftButton, Qt.NoModifier, at(0.75))
        run(0.3)
        assert not inst.paused and inst.position() > 5.7, inst.position()
        w.ctrl.pause_cue(c.id, True)                        # già in pausa: dopo il salto resta in pausa
        w.active.repaint()
        QTest.mousePress(w.active, Qt.LeftButton, Qt.NoModifier, at(0.25))
        QTest.mouseRelease(w.active, Qt.LeftButton, Qt.NoModifier, at(0.25))
        run(0.3)
        assert inst.paused and abs(inst.position() - 2.0) < 0.3, inst.position()
        # il tempo mostrato trascinando ha anche quello assoluto del file (qui IN = 0: coincidono)
        from cuevivo.i18n import tr
        sc = {"ax": w.active.bars[0][1], "t": 3.0}
        assert w.active._scrub_text(sc) == "⇥ 00:03.0" + tr(" · file {0}", "00:03.00")
        # anche la linea di riproduzione della forma d'onda nell'ispettore si trascina
        w.ctrl.pause_cue(c.id, False)
        w._select_row(0)
        ins = w.inspector
        ins.tabs.setCurrentIndex(ins._tab_keys.index("Tempi e loop"))
        run(0.4)
        tl = ins.timeline
        x0 = int(tl.t2x(tl.playhead))
        y = tl.height() // 2
        QTest.mousePress(tl, Qt.LeftButton, Qt.NoModifier, QPoint(x0, y))
        run(0.1)
        assert inst.paused
        QTest.mouseMove(tl, QPoint(int(tl.t2x(6.0)), y))
        run(0.2)
        assert inst.paused and abs(tl.playhead - 6.0) < 0.1
        QTest.mouseRelease(tl, Qt.LeftButton, Qt.NoModifier, QPoint(int(tl.t2x(6.0)), y))
        run(0.3)
        assert not inst.paused and inst.position() > 5.8, inst.position()
    finally:
        w.ctrl.stop_all(0)
        run(0.2)


def t_marker_pause(w):
    """Marker «Pause Cue» (riprende col ▶ delle cue attive) e «Pause Cue e vai al marker» (riprende col GO
    principale): la cue si ferma, il marker di destinazione esegue la sua azione quando la cue riparte (una
    volta sola), il GO la fa ripartire invece di mandare la cue successiva; poi il GO torna normale."""
    from PySide6.QtCore import Qt
    from cuevivo.i18n import tr
    from cuevivo.markers import due_markers
    # salto arrivato mentre il mixer calcola il blocco della voce: il salto vince (prima il blocco lo annullava)
    import numpy as _np
    from cuevivo.audio_engine import SR as _SR, Voice as _Voice
    vv = _Voice(_np.zeros((_SR * 20, 2), _np.float32), 0.0, 0.0, False, 0.0, 0.0, 0, 1.0, None, 0.0, 0.0)
    vv.seek(12.0)
    _oe = vv.out_end
    hit = []

    def _out_end():
        if not hit:
            hit.append(1)
            vv.seek(1.0)                         # «Ricomincia da qui» dal thread della regia, a metà blocco
        return _oe()
    vv.out_end = _out_end
    w.ctrl.audio._mix_voice(vv, _np.zeros((512, 2), _np.float32), 512, 2)
    assert hit and abs(vv.position() - 1.0) < 0.01 and not vv.done, vv.position()
    its = [(1.0, 0, {"name": "A"}), (2.0, 0, {"name": "B"}), (5.0, 0, {"name": "C"})]
    assert due_markers(its, 5.0005, 5.0) == []                     # appena indietro: nessun marker
    assert [m["name"] for m, _d in due_markers(its, 6.0, 1.5)] == ["A"]    # giro del loop: sì
    assert [m["name"] for m, _d in due_markers(its, 1.5, 2.5)] == ["B"]
    sh = Show()
    sh.settings["output_fullscreen"] = False
    a = tone("mpause.wav", 9)
    c = Cue("audio", number="1", name="Brano", file=a, markers=[
        {"t": 1.0, "name": "A", "action": "pause", "resume": "active"},
        {"t": 2.0, "name": "B", "action": "pause_goto", "goto": "mC", "resume": "go"},
        {"t": 5.0, "name": "C", "id": "mC", "action": "cue", "target": "2"}])
    nxt = Cue("wait", number="2", name="Chiamata", duration=10.0, trigger="trigger")
    after = Cue("wait", number="3", name="Dopo", duration=10.0)
    sh.cues[:] = [c, nxt, after]
    w._set_show(sh)
    w.loader.audio_now(a)
    run(0.2)
    try:
        w.ctrl.start_cue(c)
        w.ctrl.set_playhead(2)
        inst = w.ctrl.instances[c.id]
        assert wait_until(lambda: inst.paused, 4) and inst.marker_hold == "active"
        # riportata esattamente sul marker (su Windows il marker si vede anche 0,2 s dopo: riparte da lì)
        assert wait_until(lambda: abs(inst.position() - 1.0) < 0.05, 2), inst.position()
        assert w.ctrl.marker_held() is None                  # ▶ delle cue attive: il GO non c'entra
        w.ctrl.pause_cue(c.id, False)                        # ▶ nel pannello delle cue attive
        assert wait_until(lambda: inst.paused and inst.marker_hold == "go", 4)
        assert abs(inst.position() - 5.0) < 0.2, inst.position()           # spostata sul marker C
        run(0.3)
        assert nxt.id not in w.ctrl.instances                # l'azione della destinazione aspetta la ripresa
        w._update_standby()
        assert w.standby.text() == tr("⏸ {0}: GO = riprendi", c.label())
        # scheda audio reale (Windows, macOS): al primo controllo dopo il GO l'audio può non essere ancora andato
        # avanti (posizione = punto d'arrivo, appena prima di quella ricordata): niente marker che riscattano
        w.ctrl.audio.paused_all = True
        w.go()                                               # il GO riprende la cue, non manda la successiva
        run(0.3)
        assert not inst.paused and inst.marker_hold is None, (inst.paused, inst.marker_hold, inst.position())
        w.ctrl.audio.paused_all = False
        # (wait_until: le macchine lente di GitHub, es. Windows, hanno tempi più lunghi)
        assert wait_until(lambda: not inst.paused and inst.marker_hold is None, 4), (inst.paused, inst.marker_hold)
        assert after.id not in w.ctrl.instances
        v_ = inst.voice
        assert wait_until(lambda: inst.position() > 5.1 and nxt.id in w.ctrl.instances, 6), \
            (inst.position(), nxt.id in w.ctrl.instances, "voce:", v_.paused, v_.done, v_.pos, v_.played,
             "motore:", w.ctrl.audio.paused_all, w.ctrl.paused_all,
             [(k, o.null, o.cb_count) for k, o in w.ctrl.audio.outputs.items()],
             [m for _t, m in list(w.ctrl.audio.errors)[-3:]])               # alla ripresa C esegue la sua azione
        w.ctrl.stop_cue(nxt.id, 0.0)
        assert wait_until(lambda: nxt.id not in w.ctrl.instances, 4)
        run(0.3)
        assert nxt.id not in w.ctrl.instances                # una volta sola
        w.go()                                               # mentre suona: GO normale
        assert wait_until(lambda: after.id in w.ctrl.instances, 4)
        # «riprende col GO principale»: riparte anche col ▶ delle cue attive
        w.ctrl.restart_from(c, 1.6)
        assert wait_until(lambda: inst.paused and inst.marker_hold == "go", 4)
        w._toggle_pause_cue(c.id)                            # ▶ nel pannello delle cue attive
        assert wait_until(lambda: not inst.paused and inst.marker_hold is None and w.ctrl.marker_held() is None,
                          4), (inst.paused, inst.marker_hold, w.ctrl.marker_held())
        assert wait_until(lambda: nxt.id in w.ctrl.instances, 4)   # anche così la destinazione esegue la sua azione
        # editor dei marker con le nuove azioni
        w._select_row(0)
        ins = w.inspector
        ins.tabs.setCurrentIndex(ins._tab_keys.index("Tempi e loop"))
        run(0.3)
        from PySide6.QtWidgets import QComboBox
        gotos = [cb for cb in ins.findChildren(QComboBox) if cb.isVisible() and cb.findData("mC") >= 0]
        assert gotos and gotos[0].currentData() == "mC"
        assert all(o.get("id") for o in c.markers if o["name"] != "B")
        # pallini azzurri dei marker sulle barre, tempi in minuti e secondi, niente menu della lista dalla forma d'onda
        from cuevivo.markers import cue_axis, cue_marks
        ax = cue_axis(c, w.loader.duration(a))
        assert sorted(m.t for m in cue_marks(c, ax) if m.kind == "user") == [1.0, 2.0, 5.0]
        from cuevivo.ui_markers import TimeSpin
        ts = TimeSpin()
        ts.setRange(0, 36000)
        assert ts.textFromValue(83.5) == "01:23.50" and ts.valueFromText("1:23,5") == 83.5
        assert ts.valueFromText("83.25") == 83.25 and ts.textFromValue(3725.0) == "1:02:05.00"
        assert ins.timeline.contextMenuPolicy() == Qt.PreventContextMenu
    finally:
        w.ctrl.stop_all(0)
        run(0.2)
        w.show_data.dirty = False


def t_menus_osc_profiles(w):
    """Menu Audio / Istanze / Periferiche / Lingue al posto di Impostazioni; Audio, OSC e MIDI con tre schede;
    profilo QLC+; editor dei profili OSC (nuovo, modifica di un fornito, duplica, elimina, importa/esporta JSON);
    dispositivi OSC esportati e importati; ricerca dei proiettori PJLink."""
    import json as _json
    import socket as _so
    import threading
    from cuevivo import osc_profiles as op
    from cuevivo.i18n import tr
    titles = [a.text().replace("&", "") for a in w.menuBar().actions()]
    for t in ("Au&dio", "I&stanze", "&Periferiche"):
        assert tr(t).replace("&", "") in titles, (t, titles)
    assert tr("&Impostazioni").replace("&", "") not in titles
    lang = next(a.menu() for a in w.menuBar().actions() if a.text().replace("&", "").startswith(tr("&Lingue").replace("&", "")))
    assert [a.text() for a in lang.actions()] == ["Italiano", "English", "Slovenščina"]
    per = next(a.menu() for a in w.menuBar().actions() if a.text().replace("&", "") == tr("&Periferiche").replace("&", ""))
    assert [a.text() for a in per.actions() if a.text()][:2] == [tr("Proiettori…"), tr("Pannello proiettori")]
    from cuevivo.ui_dialogs import SettingsDialog
    d = SettingsDialog(w.show_data.settings, w.learn_midi, w, only=("audio", "osc", "midi"))
    assert [d.tabs.tabText(i) for i in range(d.tabs.count())] == [tr("Audio"), "OSC", "MIDI"]
    d.ctl_edits["master"].setText("cc 1 7")              # MIDI › Comandi: Volume master, subito dopo il GO
    s2 = d.result_settings()
    assert s2["web_port"] == w.show_data.settings.get("web_port", s2["web_port"])     # schede nascoste: invariate
    assert s2["midi_controls"]["master"] == "cc 1 7", s2["midi_controls"]
    d.close()
    dw = SettingsDialog(w.show_data.settings, w.learn_midi, w, only=("web",))
    assert dw.tabs.count() == 1 and dw.tabs.tabBar().isHidden()
    # dal menu (segnale triggered(bool)): solo Audio, OSC e MIDI, senza Interfaccia web e Istanze
    seen = []
    _exec = SettingsDialog.exec
    SettingsDialog.exec = lambda self: (seen.append([self.tabs.tabText(i) for i in range(self.tabs.count())]), 0)[1]
    try:
        audio_m = next(a.menu() for a in w.menuBar().actions() if a.text() == tr("Au&dio"))
        next(a for a in audio_m.actions() if a.text() == tr("Audio, OSC e MIDI…")).trigger()
        ist_m = next(a.menu() for a in w.menuBar().actions() if a.text() == tr("I&stanze"))
        next(a for a in ist_m.actions() if a.text() == tr("WEB control…")).trigger()
        next(a for a in ist_m.actions() if a.text() == tr("Istanze secondarie…")).trigger()
    finally:
        SettingsDialog.exec = _exec
    assert seen == [[tr("Audio"), "OSC", "MIDI"], [tr("Interfaccia web")], [tr("Istanze")]], seen
    dw.close()
    # profilo QLC+
    assert op.render("qlcplus", "slider", {"path": "/vc/f1", "level": 1}) == ("/vc/f1", "1.0")
    assert op.render("qlcplus", "cuelist_next", {}) == ("/cuelist1/next", "1.0")
    assert not op.validate(op.profiles(reload=True)["qlcplus"])
    # editor dei profili
    from cuevivo.ui_oscprof import OscProfileEditor, OscProfilesBox
    for pid in ("prova_cv", "qlcplus_2"):
        op.delete_user(pid)
    try:
        e = OscProfileEditor(w, None)
        e.pid.setText("prova_cv")
        e.name.setText("Prova")
        e._add_cmd()
        e.cid.setText("go")
        e.clabel.setText("GO")
        e.caddr.setText("/go/{n}")
        e._add_param()
        e.params.item(0, 0).setText("n")
        e._store()
        p = e.profile()
        assert not op.validate(p), op.validate(p)
        e._save()
        assert op.profiles()["prova_cv"]["commands"][0]["params"][0]["id"] == "n"
        assert op.render("prova_cv", "go", {"n": 3}) == ("/go/3", "")
        # un profilo fornito modificato conserva i campi che l'editor non mostra (es. force_float)
        e2 = OscProfileEditor(w, op.profiles()["qlcplus"])
        e2.cmds.setCurrentRow(2)
        q = e2.profile()
        assert q["commands"][2]["params"][1].get("force_float") is True
        assert q["commands"][2]["params"][1].get("fade") is True                       # colonna «Sfuma»
        from PySide6.QtCore import Qt as _Qt
        e2.params.item(1, 6).setCheckState(_Qt.Unchecked)
        e2._store()
        assert "fade" not in e2.profile()["commands"][2]["params"][1]
        e2.params.item(1, 6).setCheckState(_Qt.Checked)
        e2._store()
        assert e2.profile()["commands"][2]["params"][1]["fade"] is True
        box = OscProfilesBox()
        box.reload("qlcplus")
        path = box.export_json(os.path.join(TMP, "qlc.json"))
        data = _json.load(open(path, encoding="utf-8"))
        data["id"], data["name"] = "qlcplus_2", "QLC+ 2"
        _json.dump(data, open(path, "w", encoding="utf-8"))
        assert box.import_json(path) == "qlcplus_2" and "qlcplus_2" in op.profiles()
        assert not op.is_builtin("qlcplus_2") and op.is_builtin("qlcplus")
        bad = os.path.join(TMP, "bad.json")
        _json.dump({"id": "X"}, open(bad, "w"))
        from PySide6.QtWidgets import QMessageBox
        old = QMessageBox.warning
        QMessageBox.warning = staticmethod(lambda *a, **k: None)
        try:
            assert box.import_json(bad) is None
        finally:
            QMessageBox.warning = old
    finally:
        for pid in ("prova_cv", "qlcplus_2"):
            op.delete_user(pid)
    # dispositivi OSC in uscita: esporta / importa
    d = SettingsDialog(dict(w.show_data.settings, osc_devices=[{"id": "d1", "name": "QLC", "profile": "qlcplus",
                                                                  "host": "10.0.0.5", "port": 7700}]), w.learn_midi, w)
    pth = d._export_osc_devs(os.path.join(TMP, "devs.json"))
    d.osc_devs = []
    assert d._import_osc_devs(pth) == 1 and d.osc_devs[0]["host"] == "10.0.0.5"
    assert d.result_settings()["osc_devices"][0]["profile"] == "qlcplus"
    # i pulsanti veri (il segnale clicked passa un bool: non deve finire come percorso del file)
    from PySide6.QtWidgets import QFileDialog, QPushButton

    def press(parent, text):
        next(b for b in parent.findChildren(QPushButton) if b.text() == tr(text)).click()
    _gs, _go = QFileDialog.getSaveFileName, QFileDialog.getOpenFileName
    out = os.path.join(TMP, "devs_btn.json")
    out_p = os.path.join(TMP, "prof_btn.json")
    QFileDialog.getSaveFileName = staticmethod(lambda *a, **k: (out, ""))
    QFileDialog.getOpenFileName = staticmethod(lambda *a, **k: (out, ""))
    try:
        press(d, "Esporta JSON…")
        assert _json.load(open(out, encoding="utf-8"))["osc_devices"][0]["id"] == "d1"
        d.osc_devs = []
        press(d, "Importa JSON…")
        assert [x["id"] for x in d.osc_devs] == ["d1"] and d.dev_list.count() == 1
        box = d.osc_profiles_box
        box.reload("qlcplus")
        QFileDialog.getSaveFileName = staticmethod(lambda *a, **k: (out_p, ""))
        press(box, "Esporta JSON…")
        data = _json.load(open(out_p, encoding="utf-8"))
        assert data["id"] == "qlcplus"
        data["id"], data["name"] = "qlcplus_btn", "QLC+ btn"
        _json.dump(data, open(out_p, "w", encoding="utf-8"))
        QFileDialog.getOpenFileName = staticmethod(lambda *a, **k: (out_p, ""))
        press(box, "Importa JSON…")
        assert "qlcplus_btn" in op.profiles()
    finally:
        QFileDialog.getSaveFileName, QFileDialog.getOpenFileName = _gs, _go
        op.delete_user("qlcplus_btn")
    d.close()
    # proiettori PJLink: saluto senza password con il nome, e ricerca nella finestra
    from cuevivo.projectors import pjlink_info
    srv = _so.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(2)

    def serve():
        for _ in range(2):
            try:
                c, _a = srv.accept()
            except OSError:
                return
            c.sendall(b"PJLINK 0\r")
            try:
                if c.recv(64).startswith(b"%1NAME"):
                    c.sendall(b"%1NAME=Sala grande\r")
            except OSError:
                pass
            c.close()
    threading.Thread(target=serve, daemon=True).start()
    try:
        assert pjlink_info("127.0.0.1", srv.getsockname()[1]) == {"auth": False, "name": "Sala grande"}
    finally:
        srv.close()
    from cuevivo.ui_projectors import ProjectorsDialog
    pd = ProjectorsDialog([], w.projectors, w)
    pd._discover_fn = lambda: [{"host": "10.1.1.20", "mac": "aa:bb", "name": "Sala", "auth": False}]
    pd._auto_pick = lambda r: True
    added = pd._search()
    assert [r["host"] for r in added] == ["10.1.1.20"]
    assert pd.result_projectors()[0]["host"] == "10.1.1.20" and pd.result_projectors()[0]["driver"] == "pjlink"
    assert pd._search() == []                            # già in elenco: non si ripete
    # la funzione vera (import del modulo) con la ricerca di rete sostituita; un errore non blocca la finestra
    from cuevivo import projectors as _pj
    _orig = _pj.discover_pjlink
    _pj.discover_pjlink = lambda: [{"host": "10.1.1.21", "mac": "", "name": "", "auth": True}]
    try:
        del pd._discover_fn
        assert [r["host"] for r in pd._search()] == ["10.1.1.21"]
        pd._discover_fn = lambda: 1 / 0
        assert pd._search() == [] and pd.search_btn.isEnabled()
        assert "ZeroDivisionError" in pd.result.toPlainText() or "division" in pd.result.toPlainText()
    finally:
        _pj.discover_pjlink = _orig
    pd.close()


def t_legacy_package_name():
    """Cartella del codice «cuevivo»: i plugin scritti per «cuestage» (from cuestage.… import …) si caricano ancora."""
    import cuevivo
    from cuevivo.projectors import PluginRegistry, ProjectorDriver
    from cuevivo.mixers import MixerDriver
    d = os.path.join(TMP, "plugin_vecchio")
    os.makedirs(d, exist_ok=True)
    pp = os.path.join(d, "vecchio.py")
    with open(pp, "w", encoding="utf-8") as f:
        f.write("from cuestage.projectors import ProjectorDriver\nfrom cuestage.i18n import tr\n\n"
                "class Vecchio(ProjectorDriver):\n    ID = 'vecchio_test'\n    NAME = 'Vecchio'\n")
    reg = PluginRegistry()
    reg._load_file(pp)
    assert "vecchio_test" in reg.drivers and issubclass(reg.drivers["vecchio_test"], ProjectorDriver)
    import cuestage.mixers
    assert cuestage.mixers.MixerDriver is MixerDriver and sys.modules["cuestage"] is cuevivo
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    assert os.path.isfile(os.path.join(here, "cuevivo", "__init__.py"))
    assert not os.path.exists(os.path.join(here, "cuestage"))
    assert "-m cuevivo" in open(os.path.join(here, "run.sh"), encoding="utf-8").read()


def t_warp_follows_scale():
    """Prospettiva della cue (4 angoli): gli spostamenti valgono alla dimensione 100% e crescono con la
    dimensione, così ingrandendo la forma resta uguale (prima sembrava ruotare); gli show salvati prima
    si convertono all'apertura e l'uscita resta identica."""
    from PySide6.QtCore import QRectF
    from cuevivo.model import Show
    from cuevivo.video_output import layer_quad

    class _L:
        pass
    c = Cue("image", name="I")
    c.warp = [[100, 40], [0, 0], [-60, 0], [0, 0]]
    lay = _L()
    lay.cue = c
    W, H = 1920, 1080

    def shape(scale):
        c.scale = scale
        k = scale / 100
        dst = QRectF(960 - 480 * k, 540 - 270 * k, 960 * k, 540 * k)
        q = layer_quad(lay, dst, W, H, (W, H))
        return [((q.at(i).x() - dst.x()) / dst.width(), (q.at(i).y() - dst.y()) / dst.height()) for i in range(4)]
    a, b = shape(100.0), shape(250.0)
    assert all(abs(x0 - x1) < 1e-6 and abs(y0 - y1) < 1e-6 for (x0, y0), (x1, y1) in zip(a, b)), (a, b)
    # 100%: come prima (px d'uscita)
    c.scale = 100.0
    q = layer_quad(lay, QRectF(0, 0, 960, 540), W, H, (W, H))
    assert (q.at(0).x(), q.at(0).y()) == (100.0, 40.0)
    # show della versione 1: angoli divisi per la dimensione salvata (anche nei preset)
    old = Cue("image", name="Vecchia")
    old.scale, old.scale_x = 200.0, 150.0
    old.warp = [[300, 100], [0, 0], [0, 0], [0, 0]]
    old.presets = {"visual": {"zoom": {"scale": 50.0, "warp": [[30, 20], [0, 0], [0, 0], [0, 0]]}}}
    data = Show().to_data(None)
    data["cues"] = [old.to_dict()]
    data["version"] = 1
    sh = Show.from_data(data, None)
    c2 = sh.main.cues[0]
    assert c2.warp[0] == [100, 50], c2.warp
    assert c2.presets["visual"]["zoom"]["warp"][0] == [40, 40], c2.presets
    # salvato e riaperto (versione 2): nessuna seconda conversione
    d2 = sh.to_data(None)
    assert d2["version"] == Show.VERSION >= 2
    assert Show.from_data(d2, None).main.cues[0].warp[0] == [100, 50]


def t_crop_snap(w):
    """Uscita · rendering: «Snap» a destra di «Mantieni proporzioni» con 1/2…1/8; le maniglie degli angoli si
    agganciano alle intersezioni (agli angoli del quadro sempre), anche con l'immagine ruotata."""
    from PySide6.QtCore import QEvent, QPointF, Qt
    from PySide6.QtGui import QImage, QMouseEvent
    from cuevivo.i18n import tr
    from cuevivo.ui_crop import SNAP_DIVS
    from cuevivo.video_output import corner_transform, layer_geometry, layer_quad
    img_path = os.path.join(TMP, "snap.png")
    im = QImage(640, 360, QImage.Format_RGB32)
    im.fill(0x336699)
    im.save(img_path)
    sh = Show()
    sh.settings["output_fullscreen"] = False
    c = Cue("image", number="1", name="Img", file=img_path)
    c.scale = 50.0
    sh.main.cues[:] = [c]
    w._set_show(sh)
    run(0.3)
    ins = w.inspector
    ins.set_cue(c)
    ins.tabs.setCurrentIndex(ins._tab_keys.index("Video / Immagine"))
    run(0.5)
    cp = ins.crop_panel
    ov = cp.out_view
    top = cp.layout().itemAt(0).layout()
    order = [top.itemAt(i).widget() for i in range(top.count()) if top.itemAt(i).widget()]
    assert order.index(cp.snap) == order.index(cp.keep) + 1 and order.index(cp.snap_div) == order.index(cp.snap) + 1
    assert cp.snap.text() == tr("Snap") and [cp.snap_div.itemText(i) for i in range(cp.snap_div.count())] == \
        [f"1/{n}" for n in SNAP_DIVS] == ["1/2", "1/3", "1/4", "1/5", "1/6", "1/8"]
    wait_until(lambda: ov._layer() is not None, 5)

    def corner_canvas(i):
        lay = ov._layer()
        ox, oy, cw, ch = ov._area()
        _, dst = layer_geometry(lay, lay.image, cw, ch, w.comp.out_size)
        return layer_quad(lay, dst, cw, ch, w.comp.out_size).at(i)

    def drag_corner(i, target):
        ox, oy, cw, ch = ov._area()
        t = corner_transform(cw, ch, w.comp.corners, ox, oy)
        start = t.map(corner_canvas(i))
        end = t.map(target)
        for kind, pos, btn, btns in ((QEvent.MouseButtonPress, start, Qt.LeftButton, Qt.LeftButton),
                                     (QEvent.MouseMove, end, Qt.NoButton, Qt.LeftButton),
                                     (QEvent.MouseButtonRelease, end, Qt.LeftButton, Qt.NoButton)):
            app.sendEvent(ov, QMouseEvent(kind, QPointF(pos), QPointF(ov.mapToGlobal(pos.toPoint())), btn, btns,
                                          Qt.NoModifier))
        run(0.05)
        return ov._area()

    def close(a, x, y, tol=1.0):
        return abs(a.x() - x) <= tol and abs(a.y() - y) <= tol
    # Snap spento: l'angolo del quadro aggancia sempre; lontano da tutto nessun aggancio
    cp.snap.setChecked(False)
    _, _, cw, ch = drag_corner(0, QPointF(5, 4))
    assert close(corner_canvas(0), 0, 0), corner_canvas(0)
    _, _, cw, ch = drag_corner(0, QPointF(cw / 4 + 3, ch / 4 - 3))
    assert not close(corner_canvas(0), cw / 4, ch / 4, 0.5), corner_canvas(0)     # 1/4 non attivo
    # Snap 1/4: intersezioni della griglia
    cp.snap.setChecked(True)
    cp.snap_div.setCurrentIndex(SNAP_DIVS.index(4))
    assert ov.snap_fn() == 4 and sh.settings["edit_snap"] is True and sh.settings["edit_snap_div"] == 4
    _, _, cw, ch = drag_corner(2, QPointF(cw * 3 / 4 - 4, ch * 3 / 4 + 3))
    assert close(corner_canvas(2), cw * 3 / 4, ch * 3 / 4), corner_canvas(2)
    # anche con l'immagine ruotata la maniglia va dove la si porta
    c.rotation = 30.0
    run(0.1)
    _, _, cw, ch = drag_corner(1, QPointF(cw * 3 / 4 + 2, ch / 4 + 2))
    assert close(corner_canvas(1), cw * 3 / 4, ch / 4), corner_canvas(1)
    cp.snap_div.setCurrentIndex(SNAP_DIVS.index(3))
    assert ov.snap_fn() == 3 and sh.settings["edit_snap_div"] == 3
    ov.grab()                                                  # disegna le guide senza errori
    cp.snap.setChecked(False)
    assert ov.snap_fn() == 0 and not cp.snap_div.isEnabled()


def t_inputs_presenter(w):
    """Periferiche › Tastiera, presenter e mouse: mappatura standard / presenter (PagGiù = GO anche da un campo
    numerico, non da un campo di testo; PagSu = cue precedente; F5 = schermo intero; ripetizione ignorata),
    tasti laterali del mouse, blocco del doppio GO, scorciatoie delle cue sui tasti del presenter ignorate."""
    from PySide6.QtCore import QEvent, QPointF, Qt
    from PySide6.QtGui import QKeyEvent, QMouseEvent
    from PySide6.QtWidgets import QAbstractSpinBox, QLineEdit
    from cuevivo import ui_inputs

    def press(wd, key):
        """Tasto mandato al widget (come fa il sistema al widget col fuoco), senza dipendere dalla finestra attiva."""
        for typ in (QEvent.ShortcutOverride, QEvent.KeyPress, QEvent.KeyRelease):
            app.sendEvent(wd, QKeyEvent(typ, key, Qt.NoModifier))
    sh = Show()
    sh.settings["output_fullscreen"] = False
    cues = [Cue("wait", number=str(i + 1), name=f"W{i + 1}", duration=30.0) for i in range(4)]
    cues[3].hotkey = "F5"
    sh.cues[:] = cues
    w._set_show(sh)
    run(0.2)
    try:
        ui_inputs.save_prefs({"mode": "standard", "arrows": False, "mouse_side": False, "guard_ms": 0})
        w.input_filter.reload()
        w.ctrl.set_playhead(0)
        w.table.setFocus()
        run(0.1)
        press(w.table, Qt.Key_PageDown)
        run(0.1)
        assert cues[0].id not in w.ctrl.instances                  # standard: PagGiù non è GO
        assert "PgDown" not in w._reserved_keys()
        assert not w.input_filter._installed                        # standard: nessun filtro sugli eventi
        # presenter
        ui_inputs.save_prefs({"mode": "presenter", "arrows": False, "mouse_side": True, "guard_ms": 0})
        w.input_filter.reload()
        assert w._reserved_keys().get("F5") and w._reserved_keys().get("PgDown")
        w.ctrl.set_playhead(0)
        press(w.table, Qt.Key_PageDown)
        run(0.1)
        assert cues[0].id in w.ctrl.instances and w.ctrl.playhead == 1, w.ctrl.playhead
        # dal campo numerico dell'ispettore: GO lo stesso
        w._select_row(0)
        run(0.2)
        spin = next(x for x in w.inspector.findChildren(QAbstractSpinBox) if x.isVisible())
        w.ctrl.set_playhead(1)                                      # (la selezione sposta lo standby)
        spin.setFocus()
        run(0.05)
        v0 = spin.value()
        press(spin, Qt.Key_PageDown)
        run(0.1)
        assert cues[1].id in w.ctrl.instances and w.ctrl.playhead == 2, w.ctrl.playhead
        assert spin.value() == v0                                   # il campo non è cambiato
        # da un campo di testo: il tasto resta al campo
        w.inspector.tabs.setCurrentIndex(0)                         # Base (nome della cue)
        run(0.1)
        ed = next(x for x in w.inspector.findChildren(QLineEdit) if x.isVisible() and not x.isReadOnly()
                  and not isinstance(x.parent(), QAbstractSpinBox))
        ed.setFocus()
        run(0.05)
        press(ed, Qt.Key_PageDown)
        run(0.1)
        assert cues[2].id not in w.ctrl.instances and w.ctrl.playhead == 2
        # ripetizione automatica del tasto: ignorata
        w.table.setFocus()
        app.sendEvent(w.table, QKeyEvent(QEvent.KeyPress, Qt.Key_PageDown, Qt.NoModifier, "", True))
        run(0.1)
        assert cues[2].id not in w.ctrl.instances
        # Indietro: cue precedente in standby
        w.ctrl.set_playhead(2)                                      # (il fuoco sulla lista sposta lo standby)
        press(w.table, Qt.Key_PageUp)
        run(0.1)
        assert w.ctrl.playhead == 1, w.ctrl.playhead
        # F5: schermo intero dell'uscita (con un solo schermo resta in finestra); la scorciatoia della cue è ignorata
        press(w.table, Qt.Key_F5)
        run(0.3)
        assert w.output is not None and w.output.isVisible() and cues[3].id not in w.ctrl.instances
        # tasti laterali del mouse
        w.ctrl.set_playhead(2)
        vp = w.table.viewport()
        for kind in (QEvent.MouseButtonPress, QEvent.MouseButtonRelease):
            app.sendEvent(vp, QMouseEvent(kind, QPointF(5, 5), QPointF(vp.mapToGlobal(QPointF(5, 5).toPoint())),
                                          Qt.ForwardButton, Qt.ForwardButton if kind == QEvent.MouseButtonPress
                                          else Qt.NoButton, Qt.NoModifier))
        run(0.1)
        assert cues[2].id in w.ctrl.instances, w.ctrl.playhead
        # pulsanti STD / PRES nella barra in alto; in PRES il tasto destro del mouse è GO (Ctrl + destro = menu)
        from PySide6.QtGui import QContextMenuEvent

        def right(mods=Qt.NoModifier):
            p0 = QPointF(5, 5)
            gp = QPointF(vp.mapToGlobal(p0.toPoint()))
            app.sendEvent(vp, QMouseEvent(QEvent.MouseButtonPress, p0, gp, Qt.RightButton, Qt.RightButton, mods))
            app.sendEvent(vp, QMouseEvent(QEvent.MouseButtonRelease, p0, gp, Qt.RightButton, Qt.NoButton, mods))
            # il menu del tasto destro: il filtro lo blocca (True) o lo lascia aprire (False); non lo si apre davvero
            ev = QContextMenuEvent(QContextMenuEvent.Mouse, p0.toPoint(), gp.toPoint(), mods)
            return w.input_filter._installed and w.input_filter.eventFilter(vp, ev)
        w.ctrl.stop_all(0)
        run(0.2)
        w.keys_mode.btns["standard"].click()
        assert ui_inputs.prefs()["mode"] == "standard" and w.keys_mode.value() == "standard"
        w.ctrl.set_playhead(0)
        assert not right()                                          # standard: il menu si apre
        run(0.1)
        assert cues[0].id not in w.ctrl.instances                  # standard: il destro non è GO
        w.keys_mode.btns["presenter"].click()
        assert ui_inputs.prefs()["mode"] == "presenter" and w.input_filter.right_go
        w.ctrl.set_playhead(0)
        assert right()                                              # presenter: niente menu
        run(0.1)
        assert cues[0].id in w.ctrl.instances and w.ctrl.playhead == 1, w.ctrl.playhead
        assert not right(Qt.ControlModifier)                        # Ctrl + destro: menu, niente GO
        run(0.1)
        assert cues[1].id not in w.ctrl.instances and w.ctrl.playhead == 1
        # blocco del doppio GO
        ui_inputs.save_prefs({"mode": "presenter", "arrows": False, "mouse_side": False, "guard_ms": 400})
        w.input_filter.reload()
        w.ctrl.set_playhead(3)
        w._last_input_go = None
        assert w.input_action("go") is True
        assert w.input_action("go") is False                       # subito dopo: ignorato
        run(0.5)
        assert w.input_action("go") is not False
        # finestra delle impostazioni
        d = ui_inputs.InputsDialog(w)
        assert d.pres.isChecked() and d.guard.value() == 400 and d.arrows.isEnabled()
        d.std.setChecked(True)
        assert not d.arrows.isEnabled() and not d.right.isEnabled() and d.result_prefs()["mode"] == "standard"
        d.close()
    finally:
        ui_inputs.save_prefs({"mode": "standard", "arrows": False, "mouse_side": False, "guard_ms": 0})
        w.input_filter.reload()
        w.keys_mode.set_value("standard")
        w.ctrl.stop_all(0)
        run(0.2)
        if w.output is not None:
            w.output.hide()


def t_loop_xfade_outgoing(w):
    """Gruppo Loop / Random loop con crossfade: l'immagine che esce sfuma anche lei se quella che entra non la
    copre del tutto (forme o misure diverse, trasparenza); resta piena sotto solo se è coperta (niente «buco»)."""
    from PySide6.QtGui import QImage
    from cuevivo.video_output import layer_covers

    def img(name, wd, ht, alpha=False):
        p = os.path.join(TMP, name)
        im = QImage(wd, ht, QImage.Format_ARGB32 if alpha else QImage.Format_RGB32)
        im.fill(0x80336699 if alpha else 0x336699)
        im.save(p)
        return p
    # (nome, file A, file B, fit, copre se entra A, copre se entra B)
    # (None: dipende dalla forma dello schermo d'uscita: si controlla solo che sia coerente)
    cases = (("diverse", img("lx_land.png", 640, 360), img("lx_port.png", 200, 400), "fit", None, False),
             ("coperta", img("lx_a.png", 640, 360), img("lx_b.png", 640, 360), "fill", True, True),
             ("trasparente", img("lx_c.png", 640, 360), img("lx_d.png", 640, 360, alpha=True), "fill", True, False))
    for mode in ("loop", "rloop"):
        for name, fa, fb, fit, cov_a, cov_b in cases:
            sh = Show()
            sh.settings["output_fullscreen"] = False
            g = Cue("group", number="9", name="L", group_mode=mode, group_xfade=1.2, group_hold=3.0)
            a = Cue("image", number="9.1", name="A", group=g.id, file=fa, fit=fit)
            b = Cue("image", number="9.2", name="B", group=g.id, file=fb, fit=fit)
            sh.cues = [g, a, b]
            w._set_show(sh)
            run(0.2)
            w.go()
            assert wait_until(lambda: getattr(w.ctrl.instances.get(g.id), "xf", None) is not None, 6), (mode, name)
            gi = w.ctrl.instances[g.id]
            out_i = gi.xf["A"][0]
            in_i = gi.xf["B"][0]
            covered = cov_a if in_i.cue.id == a.id else cov_b     # (random loop: l'ordine è casuale)
            run(0.5)                                       # a metà del crossfade
            lo, li = out_i.layer, in_i.layer
            assert lo is not None and li is not None
            if covered is None:
                covered = layer_covers(li, lo, w.comp.out_size)
            assert layer_covers(li, lo, w.comp.out_size) is covered, (mode, name, w.comp.out_size)
            if covered:
                assert out_i.xf_op == 1.0, (mode, name, out_i.xf_op)        # coperta: resta piena sotto
            else:
                assert out_i.xf_op < 0.8 and lo.opacity < 0.8, (mode, name, out_i.xf_op, lo.opacity)
            assert 0.1 < in_i.xf_op < 1.0, (mode, name, in_i.xf_op)        # quella che entra sfuma in entrata
            w.ctrl.stop_all(0)
            run(0.2)


def t_image_exif(w):
    """Foto con orientamento EXIF (telefono tenuto in verticale): l'immagine si mostra ruotata come va, con le
    dimensioni giuste (crop, ispettore); senza EXIF resta com'è."""
    import struct
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice
    from PySide6.QtGui import QColor, QImage

    def jpeg(name, orientation):
        im = QImage(400, 200, QImage.Format_RGB32)
        im.fill(QColor(200, 50, 50))
        for x in range(100):
            for y in range(50):
                im.setPixelColor(x, y, QColor(0, 0, 255))   # blu in alto a sinistra nei dati grezzi
        ba = QByteArray()
        buf = QBuffer(ba)
        buf.open(QIODevice.WriteOnly)
        im.save(buf, "JPG", 95)
        data = bytes(ba)
        if orientation:
            # segmento APP1 EXIF minimo: TIFF little endian, un IFD con Orientation (0x0112, SHORT)
            tiff = b"II*\x00" + struct.pack("<I", 8) + struct.pack("<H", 1) + \
                struct.pack("<HHIHH", 0x0112, 3, 1, orientation, 0) + struct.pack("<I", 0)
            body = b"Exif\x00\x00" + tiff
            data = data[:2] + b"\xff\xe1" + struct.pack(">H", len(body) + 2) + body + data[2:]
        p = os.path.join(TMP, name)
        with open(p, "wb") as f:
            f.write(data)
        return p
    p6, p1 = jpeg("exif6.jpg", 6), jpeg("exif0.jpg", 0)
    img = w.ctrl.image(p6)
    assert (img.width(), img.height()) == (200, 400), (img.width(), img.height())
    c = img.pixelColor(img.width() - 10, 10)                    # ruotata di 90° in senso orario: blu in alto a dx
    assert c.blue() > 150 and c.red() < 100, c.name()
    plain = w.ctrl.image(p1)
    assert (plain.width(), plain.height()) == (400, 200)
    cue = Cue("image", number="1", name="Foto", file=p6)
    assert w._visual_size(cue) == (200, 400)


def t_video_rotation(w):
    """Video del telefono girato (rotazione nei metadati): dimensioni come si vede (info del file, fotogramma),
    immagine disegnata in verticale senza schiacciarla."""
    import subprocess
    from PySide6.QtCore import QUrl
    from PySide6.QtGui import QImage, QPainter
    from PySide6.QtMultimedia import QMediaPlayer, QVideoSink
    from cuevivo.media import FFMPEG, FFPROBE, probe
    from cuevivo.video_output import Compositor, FrameRef, render
    base = os.path.join(TMP, "rot_base.mp4")
    subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=white:size=320x180:rate=25",
                    "-t", "1", "-c:v", "libx264", "-pix_fmt", "yuv420p", base], check=True, capture_output=True)
    path = os.path.join(TMP, "rot_90.mp4")
    for args in (["-display_rotation", "90", "-i", base, "-c", "copy"],          # ffmpeg 6+
                 ["-i", base, "-c", "copy", "-metadata:s:v:0", "rotate=270"]):   # ffmpeg più vecchi
        r = subprocess.run([FFMPEG, "-v", "error", "-y", *args, path], capture_output=True)
        if r.returncode != 0:
            continue
        q = subprocess.run([FFPROBE, "-v", "error", "-show_streams", "-show_entries", "stream_side_data=rotation:"
                            "stream_tags=rotate", "-of", "json", path], capture_output=True, text=True)
        if any(k in q.stdout for k in ('"rotation": 90', '"rotation": -90', '"rotate": "270"', '"rotate": "90"')):
            break
    else:
        print("   (ffmpeg non sa scrivere la rotazione: prova del video ruotato saltata)")
        return
    info = probe(path)
    assert (info["width"], info["height"]) == (180, 320), info
    assert (probe(base)["width"], probe(base)["height"]) == (320, 180)
    # fotogramma dal decoder come lo riceve Cuevivo
    pl = QMediaPlayer()
    sink = QVideoSink()
    pl.setVideoSink(sink)
    got = []
    sink.videoFrameChanged.connect(lambda fr: got.append(fr) if fr.isValid() and not got else None)
    pl.setSource(QUrl.fromLocalFile(path))
    pl.play()
    assert wait_until(lambda: bool(got), 10)
    pl.stop()
    fr = FrameRef(got[0])
    assert (fr.width(), fr.height()) == (180, 320), (fr.width(), fr.height())
    qi = fr.qimage()
    assert (qi.width(), qi.height()) == (fr.width(), fr.height()), (qi.width(), qi.height())
    # disegnata in un'uscita 16:9 «fit»: una striscia verticale bianca al centro, bande nere ai lati
    comp = Compositor()
    comp.out_size = (640, 360)
    lay = comp.add("v", 1, "fit", Cue("video", name="R"))
    lay.image = fr
    out = QImage(640, 360, QImage.Format_RGB32)
    out.fill(0)
    p = QPainter(out)
    render(p, comp, 640, 360, output=True)
    p.end()
    white = [x for x in range(640) if out.pixelColor(x, 180).lightness() > 200]
    assert white and abs((white[-1] - white[0] + 1) - 360 * 180 / 320) < 6, (white[:1], white[-1:])
    assert out.pixelColor(320, 5).lightness() > 200 and out.pixelColor(320, 354).lightness() > 200  # alta come l'uscita


def t_group_correction(w):
    """Correzione dell'immagine dei gruppi: dopo quella di ogni cue; dimensione, posizione, ritaglio, opacità,
    gruppi dentro gruppi, preset con «Cambia preset» (la cue del gruppo non cambia), stessa geometria su GPU
    (catena di ritagli), scheda Video / Immagine del gruppo con anteprima e preset."""
    from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
    from PySide6.QtGui import QColor, QImage, QMouseEvent, QPainter, QWheelEvent
    from cuevivo.video_output import layer_groups, render
    p = os.path.join(TMP, "grp_white.png")
    im = QImage(640, 360, QImage.Format_RGB32)
    im.fill(QColor(255, 255, 255))
    im.save(p)
    sh = Show()
    sh.settings["output_fullscreen"] = False
    outer = Cue("group", number="1", name="Esterno", group_mode="all")
    inner = Cue("group", number="1.1", name="Interno", group_mode="all", group=outer.id)
    a = Cue("image", number="1.1.1", name="A", group=inner.id, file=p, fit="fill")
    sh.cues = [outer, inner, a]
    w._set_show(sh)
    run(0.2)
    W, H = 960, 540

    def shot():
        w.comp.out_size = (1920, 1080)
        out = QImage(W, H, QImage.Format_RGB32)
        out.fill(0)
        pa = QPainter(out)
        render(pa, w.comp, W, H, output=True)
        pa.end()
        xs = [x for x in range(W) if out.pixelColor(x, H // 2).lightness() > 100]
        return out, (xs[0], xs[-1]) if xs else None

    def ys(out, x):
        v = [y for y in range(H) if out.pixelColor(x, y).lightness() > 100]
        return (v[0], v[-1]) if v else None
    w.go()
    assert wait_until(lambda: a.id in w.ctrl.instances and w.ctrl.instances[a.id].layer.image is not None, 5)
    run(0.3)
    out, xr = shot()
    assert xr == (0, 959), xr                                   # nessuna correzione: tutto lo schermo
    inner.scale, inner.off_x = 50.0, 480                        # metà, spostato a destra (px d'uscita)
    run(0.1)
    out, xr = shot()
    assert abs(xr[0] - 480) <= 2 and abs(xr[1] - 959) <= 2, xr
    assert ys(out, 720) and abs(ys(out, 720)[0] - 135) <= 2 and abs(ys(out, 720)[1] - 404) <= 2, ys(out, 720)
    outer.off_y = -270                                          # gruppo esterno: dopo quello interno
    run(0.1)
    out, xr = shot()
    assert abs(ys(out, 720)[0] - 0) <= 2 and abs(ys(out, 720)[1] - 269) <= 2, ys(out, 720)
    outer.off_y = 0
    inner.crop_l = 960                                          # ritaglio: resta la metà destra del quadro
    run(0.1)
    out, xr = shot()
    assert abs(xr[0] - 720) <= 2 and abs(xr[1] - 959) <= 2, xr
    inner.crop_l = 0
    outer.opacity = 0.5
    run(0.1)
    out, xr = shot()
    assert 100 < out.pixelColor(720, 270).lightness() < 160, out.pixelColor(720, 270).lightness()
    outer.opacity = 1.0
    # stessa geometria sull'uscita GPU: matrice del layer × catena dei ritagli = trasformazione del disegno
    try:
        from cuevivo.video_quick import layer_chain, layer_matrix
    except Exception:   # noqa: BLE001 - Qt Quick non disponibile qui
        layer_chain = None
    if layer_chain is not None:
        inner.crop_l = 300
        outer.rotation = 10.0
        lay = w.ctrl.instances[a.id].layer
        src, m, clips = layer_chain(lay, lay.image, W, H, (1920, 1080), w.comp.corners)
        assert len(clips) == 1
        tot = m
        for _k, _r, t, _o in clips:
            tot = tot * t
        from cuevivo.video_output import corner_transform, groups_transform
        ref = layer_matrix(lay, lay.image, W, H, (1920, 1080), None)[1] * \
            groups_transform(layer_groups(lay), W, H, (1920, 1080)) * corner_transform(W, H, w.comp.corners)
        for pt in (QPointF(0, 0), QPointF(src.width(), src.height()), QPointF(37, 211)):
            p1, p2 = tot.map(pt), ref.map(pt)
            assert abs(p1.x() - p2.x()) < 0.01 and abs(p1.y() - p2.y()) < 0.01, (p1, p2)
        inner.crop_l = 0
        outer.rotation = 0.0
    # preset del gruppo con «Cambia preset»: vale per l'esecuzione, la cue del gruppo resta com'è
    inner.preset_dict("visual")["pieno"] = {"scale": 100.0, "off_x": 0, "off_y": 0}
    rp = Cue("preset", number="2", name="Pieno", target=inner.id, preset_visual="pieno", fade_duration=0.0)
    sh.cues.append(rp)
    w.ctrl.start_cue(rp)
    run(0.3)
    out, xr = shot()
    assert xr == (0, 959), xr
    assert inner.scale == 50.0 and inner.off_x == 480
    # scheda Video / Immagine del gruppo
    w.ctrl.stop_all(0)
    run(0.3)
    w._select_row(1)
    run(0.3)
    ins = w.inspector
    assert ins.cue is inner and "Video / Immagine" in ins._tab_keys
    ins.tabs.setCurrentIndex(ins._tab_keys.index("Video / Immagine"))
    run(0.3)
    assert ins.preset_bar is not None and ins.preset_bar.isVisible()
    gv = ins.group_frame
    gv.resize(480, 300)
    run(0.1)
    s0 = inner.scale
    ctr = gv._quad().boundingRect().center()
    app.sendEvent(gv, QWheelEvent(ctr, QPointF(gv.mapToGlobal(ctr.toPoint())), QPoint(0, 0), QPoint(0, 120),
                                  Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False))
    assert inner.scale > s0
    x0 = inner.off_x
    for kind, pos, btn, btns in ((QEvent.MouseButtonPress, ctr, Qt.LeftButton, Qt.LeftButton),
                                 (QEvent.MouseMove, ctr + QPointF(30, 0), Qt.NoButton, Qt.LeftButton),
                                 (QEvent.MouseButtonRelease, ctr + QPointF(30, 0), Qt.LeftButton, Qt.NoButton)):
        app.sendEvent(gv, QMouseEvent(kind, pos, QPointF(gv.mapToGlobal(pos.toPoint())), btn, btns,
                                      Qt.NoModifier))
    assert inner.off_x > x0, (x0, inner.off_x)

    def drag(a_pt, b_pt, mods):
        for kind, pos, btn, btns in ((QEvent.MouseButtonPress, a_pt, Qt.LeftButton, Qt.LeftButton),
                                     (QEvent.MouseMove, b_pt, Qt.NoButton, Qt.LeftButton),
                                     (QEvent.MouseButtonRelease, b_pt, Qt.LeftButton, Qt.NoButton)):
            app.sendEvent(gv, QMouseEvent(kind, pos, QPointF(gv.mapToGlobal(pos.toPoint())), btn, btns, mods))
    # Ctrl+trascina sul perimetro = ritaglio (lato sinistro verso destra; poi l'angolo in basso a destra)
    inner.rotation = 15.0                                       # anche col quadro ruotato
    gv.update()
    ft, r = gv._frame_t(), gv._crop_rect()
    assert inner.crop_l == 0
    drag(ft.map(QPointF(r.left(), r.center().y())), ft.map(QPointF(r.left() + r.width() * 0.25, r.center().y())),
         Qt.ControlModifier)
    q = w.comp.out_size[0] / 4                                  # un quarto della larghezza d'uscita
    assert abs(inner.crop_l - q) <= max(8, q * 0.06), (inner.crop_l, w.comp.out_size)
    assert inner.crop_t == 0 and inner.crop_r == 0 and inner.crop_b == 0
    ft, r = gv._frame_t(), gv._crop_rect()
    drag(ft.map(r.bottomRight()), ft.map(QPointF(r.right() - r.width() * 0.1, r.bottom() - r.height() * 0.2)),
         Qt.ControlModifier)
    assert inner.crop_r > 50 and inner.crop_b > 100, (inner.crop_r, inner.crop_b)
    c0 = (inner.crop_l, inner.crop_t, inner.crop_r, inner.crop_b)
    ctr = gv._quad().boundingRect().center()
    drag(ctr, ctr + QPointF(10, 0), Qt.NoModifier)              # senza Ctrl: sposta, il ritaglio resta
    assert (inner.crop_l, inner.crop_t, inner.crop_r, inner.crop_b) == c0
    inner.rotation = 0.0
    # salvata e riaperta: la correzione del gruppo resta
    d = Show.from_data(sh.to_data(None), None)
    g2 = d.by_id(inner.id)
    assert g2.scale == inner.scale and g2.off_x == inner.off_x and "pieno" in g2.preset_dict("visual")


def t_masks(w):
    """Maschere vettoriali: forme, operazioni, sfumatura, uscita classica nei due riferimenti, preset, catena
    GPU, salvataggio e editor con il mouse."""
    from PySide6.QtCore import QPoint, QPointF, Qt
    from PySide6.QtGui import QColor, QImage, QPainter
    from PySide6.QtTest import QTest
    from cuevivo import masks
    from cuevivo.masks import default_shape, render_array
    from cuevivo.video_output import layer_covers, render
    # --- calcolo della maschera
    r = default_shape("rect")
    r.update(x=0.25, y=0.25, w=0.5, h=0.5, gray=0.5)
    a = render_array([r], False, 200, 100, 200)
    assert abs(int(a[50, 100]) - 128) <= 1 and a[5, 5] == 0, (a[50, 100], a[5, 5])
    assert render_array([r], True, 200, 100, 200)[5, 5] == 255
    full = default_shape("rect")
    full.update(x=0, y=0, w=1, h=1)
    hole = default_shape("ellipse")
    hole.update(x=0.4, y=0.4, w=0.2, h=0.2, op="sub")
    a = render_array([full, hole], False, 200, 100, 200)
    assert a[50, 100] == 0 and a[5, 5] == 255
    for op, want in (("inter", 128), ("xor", 127), ("max", 255), ("min", 128)):
        r2 = dict(r, op=op, gray=0.5)
        v = int(render_array([full, r2], False, 200, 100, 200)[50, 100])
        assert abs(v - want) <= 2, (op, v)
    soft = default_shape("rect")
    soft.update(x=0.5, y=0, w=0.5, h=1, feather=20)
    row = render_array([soft], False, 400, 100, 400)[50]
    assert row[150] < 10 and row[250] > 245 and 90 < row[200] < 165, (row[150], row[200], row[250])
    assert all(int(row[i]) <= int(row[i + 1]) + 1 for i in range(150, 250))          # sale senza salti
    # la sfumatura è in px del riferimento: a metà risoluzione è larga la metà (in px), uguale in proporzione
    half = render_array([soft], False, 200, 50, 400)[25]
    assert abs(int(half[100]) - int(row[200])) <= 12, (half[100], row[200])
    lg = default_shape("lgrad")
    a = render_array([lg], False, 200, 10, 200)
    assert a[5, 1] > 245 and a[5, 198] < 10 and 100 < a[5, 100] < 155, (a[5, 1], a[5, 100], a[5, 198])
    pg = os.path.join(TMP, "mask_png.png")
    im = QImage(40, 20, QImage.Format_Grayscale8)
    im.fill(QColor(0, 0, 0))
    pa = QPainter(im)
    pa.fillRect(0, 0, 20, 20, QColor(255, 255, 255))
    pa.end()
    im.save(pg)
    ps = default_shape("png")
    ps["file"] = pg
    a = render_array([ps], False, 200, 100, 200)
    assert a[50, 20] > 245 and a[50, 180] < 10, (a[50, 20], a[50, 180])
    # GPU: alfa precorretto perché la smoothstep di MultiEffect dia un'opacità lineare
    for v in (0, 64, 128, 192, 255):
        x = masks._INV_SMOOTH[v] / 255.0
        assert abs(x * x * (3 - 2 * x) * 255 - v) < 1.5, v
    # --- uscita classica
    p = os.path.join(TMP, "mask_white.png")
    im = QImage(640, 360, QImage.Format_RGB32)
    im.fill(QColor(255, 255, 255))
    im.save(p)
    sh = Show()
    sh.settings["output_fullscreen"] = False
    c = Cue("image", number="1", name="M", file=p, fit="fill")
    e = default_shape("ellipse")
    c.mask = [e]
    sh.cues = [c]
    w._set_show(sh)
    run(0.2)
    w.go()
    assert wait_until(lambda: c.id in w.ctrl.instances and w.ctrl.instances[c.id].layer.image is not None, 5)
    run(0.3)
    W, H = 960, 540

    def shot():
        w.comp.out_size = (1920, 1080)
        out = QImage(W, H, QImage.Format_RGB32)
        out.fill(0)
        pa = QPainter(out)
        render(pa, w.comp, W, H, output=True)
        pa.end()
        return out
    o = shot()
    assert o.pixelColor(480, 270).lightness() > 245 and o.pixelColor(20, 20).lightness() < 10
    lay = w.ctrl.instances[c.id].layer
    assert not layer_covers(lay, lay)                       # con la maschera lascia vedere sotto
    # che segue l'immagine: si sposta con lei; ferma sullo schermo: resta dov'è
    c.off_x = 480
    run(0.1)
    o = shot()
    assert o.pixelColor(720, 270).lightness() > 245 and o.pixelColor(300, 270).lightness() < 10   # off_x: 240 qui
    c.mask_space = "screen"
    run(0.1)
    o = shot()
    assert o.pixelColor(600, 270).lightness() > 245 and o.pixelColor(900, 270).lightness() < 10 \
        and o.pixelColor(100, 270).lightness() < 10
    c.mask_invert = True
    run(0.1)
    o = shot()
    assert o.pixelColor(600, 270).lightness() < 10 and o.pixelColor(900, 270).lightness() > 245
    c.mask_invert = False
    c.off_x = 0
    # catena GPU con la maschera sullo schermo: foglio grande quanto il quadro, poi l'uscita
    try:
        from cuevivo.video_quick import layer_chain
    except Exception:   # noqa: BLE001 - Qt Quick non disponibile qui
        layer_chain = None
    if layer_chain is not None:
        src, m, clips = layer_chain(lay, lay.image, W, H, (1920, 1080), w.comp.corners)
        assert [k for k, _r, _t, _o in clips] == ["mask"] and clips[0][1].width() == W \
            and clips[0][3] is lay.cue, clips
        from cuevivo.video_output import corner_transform
        from cuevivo.video_quick import layer_matrix
        tot = m * clips[0][2]
        ref = layer_matrix(lay, lay.image, W, H, (1920, 1080), None)[1] * corner_transform(W, H, w.comp.corners)
        for pt in (QPointF(0, 0), QPointF(src.width(), src.height())):
            p1, p2 = tot.map(pt), ref.map(pt)
            assert abs(p1.x() - p2.x()) < 0.01 and abs(p1.y() - p2.y()) < 0.01, (p1, p2)
    # preset: la maschera fa parte dei valori visivi e si richiama subito
    c.preset_dict("visual")["libero"] = dict(c.preset_values("visual"), mask=[], mask_space="image")
    assert "mask" in c.preset_values("visual")
    rp = Cue("preset", number="2", name="Libero", target=c.id, preset_visual="libero", fade_duration=2.0)
    sh.cues.append(rp)
    w.ctrl.start_cue(rp)
    run(0.3)
    o = shot()
    assert o.pixelColor(20, 20).lightness() > 245, o.pixelColor(20, 20).lightness()
    assert c.mask and c.mask_space == "screen"              # la cue resta com'è
    w.ctrl.stop_all(0)
    run(0.3)
    # salvataggio: PNG delle maschere anche con il percorso relativo
    c.mask = [dict(ps)]
    d = c.to_dict(TMP)
    assert d["mask"][0]["file_rel"] == "mask_png.png", d["mask"]
    d["mask"][0]["file"] = "/non/esiste/mask_png.png"
    c2 = Cue.from_dict(d, TMP)
    assert c2.mask[0]["file"] == pg and c2.mask_space == "screen"
    # --- editor
    c.mask = []
    c.mask_space = "image"
    w._select_row(0)
    run(0.3)
    ins = w.inspector
    assert "Maschera" in ins._tab_keys
    ins.tabs.setCurrentIndex(ins._tab_keys.index("Maschera"))
    run(0.4)
    mp = ins.mask_panel
    mp.add_shape("rect")
    run(0.1)
    assert len(c.mask) == 1 and c.mask[0]["kind"] == "rect" and w.show_data.dirty
    o = shot()
    assert o.pixelColor(480, 270).lightness() > 245 and o.pixelColor(20, 20).lightness() < 10
    can = mp.canvas
    t, rw, rh = can.view_t()

    def at(x, y):
        q = t.map(QPointF(x * rw, y * rh))
        return QPoint(int(round(q.x())), int(round(q.y())))
    QTest.mousePress(can, Qt.LeftButton, Qt.NoModifier, at(0.5, 0.5))      # trascina l'interno: sposta
    QTest.mouseMove(can, at(0.6, 0.5))
    QTest.mouseRelease(can, Qt.LeftButton, Qt.NoModifier, at(0.6, 0.5))
    run(0.1)
    assert abs(c.mask[0]["x"] - 0.35) < 0.01 and abs(c.mask[0]["y"] - 0.25) < 0.01, c.mask[0]
    QTest.mousePress(can, Qt.LeftButton, Qt.NoModifier, at(0.85, 0.75))     # quadratino in basso a destra
    QTest.mouseMove(can, at(0.95, 0.85))
    QTest.mouseRelease(can, Qt.LeftButton, Qt.NoModifier, at(0.95, 0.85))
    run(0.1)
    s = c.mask[0]
    assert abs(s["x"] - 0.35) < 0.01 and abs(s["w"] - 0.6) < 0.01 and abs(s["h"] - 0.6) < 0.01, s
    assert abs(mp.fields["w"][0].value() - 60.0) < 0.6
    mp.fields["feather"][0].setValue(30)
    mp.op_cb.setCurrentIndex(mp.op_cb.findData("sub"))
    assert s["feather"] == 30 and s["op"] == "sub"
    mp.add_shape("poly")
    n = len(c.mask[1]["pts"])
    t, rw, rh = can.view_t()
    QTest.mouseClick(can, Qt.LeftButton, Qt.ControlModifier, at(0.5, 0.75))   # Ctrl+clic sul lato: nuovo punto
    run(0.1)
    assert len(c.mask[1]["pts"]) == n + 1, c.mask[1]
    QTest.mouseDClick(can, Qt.LeftButton, Qt.NoModifier, at(0.5, 0.75))     # doppio clic sul punto: via
    run(0.1)
    assert len(c.mask[1]["pts"]) == n, c.mask[1]
    mp.space_cb.setCurrentIndex(mp.space_cb.findData("screen"))
    mp.invert_cb.setChecked(True)
    assert c.mask_space == "screen" and c.mask_invert
    mp._clear()
    assert c.mask == [] and not c.mask_invert


def t_group_masks(w):
    """Maschere dei gruppi: segue il gruppo o ferma sullo schermo, gruppi annidati (uscita classica e catena GPU),
    crossfade, editor nella scheda «Maschera» del gruppo."""
    from PySide6.QtCore import QPoint, QPointF, Qt
    from PySide6.QtGui import QColor, QImage, QPainter
    from PySide6.QtTest import QTest
    from cuevivo.i18n import tr
    from cuevivo.masks import default_shape
    from cuevivo.video_output import corner_transform, group_active, groups_transform, layer_covers, render
    p = os.path.join(TMP, "gmask_white.png")
    im = QImage(640, 360, QImage.Format_RGB32)
    im.fill(QColor(255, 255, 255))
    im.save(p)
    sh = Show()
    sh.settings["output_fullscreen"] = False
    gq = Cue("group", number="0", name="G", group_mode="all")
    c = Cue("image", number="1", name="M", file=p, fit="fill")
    c.group = gq.id
    e = default_shape("ellipse")
    gq.mask = [e]
    assert group_active(gq)                                 # basta la maschera
    sh.cues = [gq, c]
    w._set_show(sh)
    run(0.2)
    w.ctrl.start_cue(gq)
    assert wait_until(lambda: c.id in w.ctrl.instances and w.ctrl.instances[c.id].layer.image is not None, 5)
    run(0.3)
    W, H = 960, 540

    def shot():
        w.comp.out_size = (1920, 1080)
        out = QImage(W, H, QImage.Format_RGB32)
        out.fill(0)
        pa = QPainter(out)
        render(pa, w.comp, W, H, output=True)
        pa.end()
        return out

    def lit(o, x, y):
        return o.pixelColor(x, y).lightness()
    o = shot()
    assert lit(o, 480, 270) > 245 and lit(o, 20, 20) < 10
    lay = w.ctrl.instances[c.id].layer
    assert not layer_covers(lay, lay)
    # segue il gruppo: la correzione del gruppo sposta anche la maschera; ferma sullo schermo: resta
    gq.off_x = 480                                          # 240 px qui
    run(0.1)
    o = shot()
    assert lit(o, 720, 270) > 245 and lit(o, 300, 270) < 10
    gq.mask_space = "screen"
    run(0.1)
    o = shot()
    assert lit(o, 600, 270) > 245 and lit(o, 900, 270) < 10 and lit(o, 100, 270) < 10
    gq.mask_invert = True
    run(0.1)
    o = shot()
    assert lit(o, 600, 270) < 10 and lit(o, 900, 270) > 245
    gq.mask_invert = False
    gq.off_x = 0
    # con la maschera della cue: si moltiplicano (la cue a sinistra, il gruppo a destra → resta il centro)
    left = default_shape("rect")
    left.update(x=0, y=0, w=0.6, h=1)
    c.mask = [left]
    gq.mask_space = "image"
    right = default_shape("rect")
    right.update(x=0.4, y=0, w=0.6, h=1)
    gq.mask = [right]
    run(0.1)
    o = shot()
    assert lit(o, 480, 270) > 245 and lit(o, 100, 270) < 10 and lit(o, 860, 270) < 10
    # catena GPU: gruppo annidato con ritaglio e maschere nei due riferimenti
    go = Cue("group", number="00", name="GO", group_mode="all")
    go.rotation = 8.0
    go.mask = [dict(e)]
    go.mask_space = "screen"
    sh.cues.insert(0, go)
    gq.group = go.id
    gq.crop_l = 200
    gq.scale = 80.0
    c.mask = []
    run(0.7)                                                # tabella dei gruppi (rinfrescata ogni 0,5 s)
    try:
        from cuevivo.video_quick import layer_chain, layer_matrix
    except Exception:   # noqa: BLE001 - Qt Quick non disponibile qui
        layer_chain = None
    if layer_chain is not None:
        lay = w.ctrl.instances[c.id].layer
        src, m, boxes = layer_chain(lay, lay.image, W, H, (1920, 1080), w.comp.corners)
        assert [(k, o_ is not None and o_.name) for k, _r, _t, o_ in boxes] == \
            [("mask", "G"), ("clip", False), ("mask", "GO")], boxes
        tot = m
        for _k, _r, t, _o in boxes:
            tot = tot * t
        groups = [g.name for g in lay.groups_fn(lay.cue)]
        assert groups == ["G", "GO"], groups
        ref = layer_matrix(lay, lay.image, W, H, (1920, 1080), None)[1] \
            * groups_transform(lay.groups_fn(lay.cue), W, H, (1920, 1080)) * corner_transform(W, H, w.comp.corners)
        for pt in (QPointF(0, 0), QPointF(src.width(), src.height()), QPointF(src.width() / 3, 10)):
            p1, p2 = tot.map(pt), ref.map(pt)
            assert abs(p1.x() - p2.x()) < 0.01 and abs(p1.y() - p2.y()) < 0.01, (p1, p2)
    o = shot()                                              # e nell'uscita classica: niente fuori dall'ellisse di GO
    assert lit(o, 15, 15) < 10 and lit(o, 940, 525) < 10 and lit(o, 480, 300) > 200, (lit(o, 480, 300),)
    w.ctrl.stop_all(0)
    run(0.3)
    sh.cues.remove(go)
    gq.group = ""
    gq.crop_l = 0
    gq.scale = 100.0
    # --- editor nella scheda «Maschera» del gruppo
    gq.mask = []
    gq.mask_space = "image"
    gq.scale = 50.0
    w._set_show(sh)
    run(0.2)
    w._select_row(0)
    run(0.3)
    ins = w.inspector
    assert ins.cue is gq and "Maschera" in ins._tab_keys
    ins.tabs.setCurrentIndex(ins._tab_keys.index("Maschera"))
    run(0.4)
    mp = ins.mask_panel
    assert mp.group and mp.space_cb.currentText() == tr("Segue il gruppo")
    mp.add_shape("rect")
    assert len(gq.mask) == 1 and w.show_data.dirty
    can = mp.canvas
    t, rw, rh = can.view_t()
    # il quadro del gruppo è a metà dimensione: lo stesso spostamento nel quadro è metà sullo schermo
    a0, a1 = t.map(QPointF(0, 0)), t.map(QPointF(rw, 0))
    ox, oy, aw, ah = can.area()
    assert abs((a1.x() - a0.x()) - aw / 2) < 1.0, (a0, a1, aw)

    def at(x, y):
        q = t.map(QPointF(x * rw, y * rh))
        return QPoint(int(round(q.x())), int(round(q.y())))
    QTest.mousePress(can, Qt.LeftButton, Qt.NoModifier, at(0.5, 0.5))
    QTest.mouseMove(can, at(0.6, 0.5))
    QTest.mouseRelease(can, Qt.LeftButton, Qt.NoModifier, at(0.6, 0.5))
    run(0.1)
    assert abs(gq.mask[0]["x"] - 0.35) < 0.02, gq.mask[0]
    mp.space_cb.setCurrentIndex(mp.space_cb.findData("screen"))
    assert gq.mask_space == "screen"
    t2, _w, _h = can.view_t()
    b0, b1 = t2.map(QPointF(0, 0)), t2.map(QPointF(rw, 0))
    assert abs((b1.x() - b0.x()) - aw) < 1.0                # ferma sullo schermo: tutto il quadro
    mp._clear()
    assert gq.mask == []
    gq.scale = 100.0


def t_repository(w):
    """Profili e plugin dal sito: indice (finto, servito in locale), ETag, cache senza rete, stati (non installato,
    installato, incluso, aggiornamento, modificato, richiede versione), sha256 errato rifiutato, copia di
    sicurezza, scrittura atomica, ricarica dei registri, finestra e «Aggiornamenti plugin (N)»."""
    import hashlib
    import http.server
    import json as _json
    import threading
    from cuevivo import mixers as mx, osc_profiles as op, projectors as pj, repository as repo
    from cuevivo.i18n import tr
    from cuevivo.ui_repository import RepositoryDialog
    base = os.path.join(TMP, "repo")
    dirs = {"osc_profiles": os.path.join(base, "osc"), "plugins": os.path.join(base, "plugins"),
            "mixer_plugins": os.path.join(base, "mixer")}
    saved = (op.USER_DIR, pj.USER_PLUGIN_DIR, mx.USER_MIXER_DIR, repo.index_cache_path, repo.manifest_path)
    op.USER_DIR, pj.USER_PLUGIN_DIR, mx.USER_MIXER_DIR = dirs["osc_profiles"], dirs["plugins"], dirs["mixer_plugins"]
    repo.index_cache_path = lambda: os.path.join(base, "repository_index.json")
    repo.manifest_path = lambda: os.path.join(base, "repository_installed.json")
    files = {}
    proj_src = ('from cuevivo.projectors import ProjectorDriver\n\n\nclass ProvaRep(ProjectorDriver):\n'
                '    ID = "prova_rep_proj"\n    VERSION = "{v}"\n    NAME = "Prova repository {v}"\n')
    sw_src = ('from cuevivo.mixers import MixerDriver\n\n\nclass ProvaSw(MixerDriver):\n    ID = "prova_rep_sw"\n'
              '    VERSION = "1.0"\n    NAME = "Prova regia"\n    SWITCHER = True\n')
    prof = {"id": "prova_rep", "name": "Prova", "version": "1.0", "port": 9000,
            "commands": [{"id": "go", "label": "GO", "address": "/go", "args": ["1"]}]}
    qlc = open(os.path.join(op.BUILTIN_DIR, "qlcplus.json"), "rb").read()

    def item(cat, folder, fname, pid, data, version, **kw):
        files[fname] = data
        d = {"id": f"{cat}/{fname}", "category": cat, "folder": folder, "file": fname, "plugin_id": pid,
             "name": pid, "description": "descrizione " + pid, "devices": "Modello " + pid, "status": "complete",
             "status_note": "", "version": version, "requires_version": "", "author": "Prova", "builtin": False,
             "updated": "2026-12-01", "size": len(data), "sha256": hashlib.sha256(data).hexdigest(),
             "rating": {"avg": 4.5, "n": 2}, "url": f"{url}/files/{fname}", "page": "https://example.org/p"}
        d.update(kw)
        return d
    state = {"items": [], "etag": "v1", "hits": []}

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            state["hits"].append((self.path, self.headers.get("If-None-Match"), self.headers.get("User-Agent")))
            if self.path.startswith("/repo-index.php"):
                if self.headers.get("If-None-Match") == state["etag"]:
                    self.send_response(304)
                    self.end_headers()
                    return
                body = _json.dumps({"format": 1, "categories": {
                    "osc-profiles": {"title": "Profili OSC", "folder": "osc_profiles", "ext": ".json"},
                    "projector-plugins": {"title": "Proiettori", "folder": "plugins", "ext": ".py"},
                    "switcher-plugins": {"title": "Regie video", "folder": "mixer_plugins", "ext": ".py"}},
                    "items": state["items"], "request_url": "https://example.org/req",
                    "submit_url": "https://example.org/sub"}).encode()
                self.send_response(200)
                self.send_header("ETag", state["etag"])
            else:
                body = files.get(self.path.rsplit("/", 1)[-1])
                if body is None:
                    self.send_response(404)
                    self.end_headers()
                    return
                self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass
    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_port}"
    iurl = url + "/repo-index.php"
    regs = {"plugins": w.projectors.registry, "mixer_plugins": [w.switchers.registry, w.mixers.registry]}
    try:
        p1 = item("osc-profiles", "osc_profiles", "prova_rep.json", "prova_rep",
                  _json.dumps(prof).encode(), "1.0")
        pq = item("osc-profiles", "osc_profiles", "qlcplus.json", "qlcplus", qlc, "1.0", builtin=True)
        pp = item("projector-plugins", "plugins", "prova_rep_proj.py", "prova_rep_proj",
                  proj_src.format(v="1.2").encode(), "1.2", status="partial", status_note="solo accensione")
        ps = item("switcher-plugins", "mixer_plugins", "prova_rep_sw.py", "prova_rep_sw", sw_src.encode(), "1.0")
        pr = item("projector-plugins", "plugins", "futuro.py", "futuro", b"x = 1\n", "1.0", requires_version="99.0")
        state["items"] = [p1, pq, pp, ps, pr, dict(pp, file="../fuori.py", id="x/fuori")]   # l'ultima: ignorata
        # --- indice: lettura, normalizzazione, cache, ETag, senza rete
        assert repo.due_check()
        c, fresh = repo.fetch_index(iurl)
        assert fresh and len(c["index"]["items"]) == 5 and c["etag"] == "v1", c["index"]["items"]
        assert state["hits"][-1][2].startswith("Cuevivo/"), state["hits"][-1]
        assert not repo.due_check()
        c, fresh = repo.fetch_index(iurl)                    # 304: stessa cache
        assert fresh and state["hits"][-1][1] == "v1" and len(c["index"]["items"]) == 5
        c, fresh = repo.fetch_index("http://127.0.0.1:9/repo-index.php", timeout=1)     # niente rete
        assert not fresh and c.get("error") and len(c["index"]["items"]) == 5
        try:
            repo.parse_index('{"format": 9, "items": []}')
            raise AssertionError("formato futuro accettato")
        except repo.RepoError:
            pass
        idx = c["index"]

        def st(pid):
            for it, loc in repo.states(idx, regs):
                if it["plugin_id"] == pid:
                    return it, loc
        assert st("prova_rep")[1].state == repo.MISSING and st("prova_rep")[1].action() == tr("Installa")
        assert st("qlcplus")[1].state == repo.BUILTIN and st("qlcplus")[1].version == "1.0"
        assert st("prova_rep_proj")[1].state == repo.MISSING
        it, loc = st("futuro")
        assert loc.state == repo.REQUIRES and loc.action() is None
        assert loc.label() == tr("Richiede Cuevivo ≥ {0}", "99.0")
        # --- sha256 errato: rifiutato, niente scritto
        bad = dict(pp, sha256="0" * 64)
        try:
            repo.download(bad)
            raise AssertionError("sha256 errato accettato")
        except repo.RepoError as e:
            assert "sha" in str(e).lower(), e
        try:
            repo.install(dict(pp, size=3), files["prova_rep_proj.py"], regs)
            raise AssertionError("dimensione errata accettata")
        except repo.RepoError:
            pass
        assert not os.path.exists(os.path.join(dirs["plugins"], "prova_rep_proj.py"))
        try:
            repo.check_content(dict(pp, plugin_id="altro"), files["prova_rep_proj.py"])
            raise AssertionError("ID diverso accettato")
        except repo.RepoError:
            pass
        # --- installazione: scrittura atomica, manifest, ricarica dei registri
        it, loc = st("prova_rep_proj")
        res = repo.install(it, repo.download(it), regs, loc)
        assert res["path"] == os.path.join(dirs["plugins"], "prova_rep_proj.py") and not res["errors"], res
        assert not [f for f in os.listdir(dirs["plugins"]) if f.endswith(".tmp")]
        assert w.projectors.registry.get("prova_rep_proj").VERSION == "1.2"
        assert st("prova_rep_proj")[1].state == repo.INSTALLED and st("prova_rep_proj")[1].from_site
        man = repo.load_manifest()["plugins:prova_rep_proj"]
        assert man["version"] == "1.2" and man["sha256"] == it["sha256"] and man["file"] == "prova_rep_proj.py"
        it, loc = st("prova_rep")
        repo.install(it, repo.download(it), regs, loc)
        assert "prova_rep" in op.profiles() and st("prova_rep")[1].state == repo.INSTALLED
        it, loc = st("prova_rep_sw")
        repo.install(it, repo.download(it), regs, loc)
        assert w.switchers.registry.get("prova_rep_sw") is not None and w.mixers.registry.get("prova_rep_sw")
        # --- aggiornamenti sul sito: plugin installato dal sito e profilo incluso
        new = proj_src.format(v="1.3").encode()
        files["prova_rep_proj.py"] = new
        state["items"][2] = dict(pp, version="1.3", size=len(new), sha256=hashlib.sha256(new).hexdigest())
        qlc2 = qlc.replace(b'"version": "1.0"', b'"version": "1.1"')
        files["qlcplus.json"] = qlc2
        state["items"][1] = dict(pq, version="1.1", size=len(qlc2), sha256=hashlib.sha256(qlc2).hexdigest())
        state["etag"] = "v2"
        idx = repo.fetch_index(iurl)[0]["index"]
        it, loc = st("prova_rep_proj")
        assert loc.state == repo.UPDATE and loc.action() == tr("Aggiorna") and loc.counts_as_update()
        assert loc.label() == tr("Aggiornamento disponibile {0} → {1}", "1.2", "1.3")
        assert st("qlcplus")[1].state == repo.UPDATE and st("qlcplus")[1].counts_as_update()
        assert sorted(i["plugin_id"] for i, _l in repo.updates(idx, regs)) == ["prova_rep_proj", "qlcplus"]
        # --- modificato a mano: stato proprio, copia di sicurezza prima di sostituirlo
        path = os.path.join(dirs["plugins"], "prova_rep_proj.py")
        with open(path, "a", encoding="utf-8") as f:
            f.write("# modifica mia\n")
        it, loc = st("prova_rep_proj")
        assert loc.state == repo.MODIFIED and loc.newer and tr("Modificato localmente") in loc.label()
        res = repo.install(it, repo.download(it), regs, loc)
        assert len(res["backups"]) == 1 and "_backup" in res["backups"][0], res
        bk = res["backups"][0]
        assert not bk.endswith((".py", ".json")) and "# modifica mia" in open(bk, encoding="utf-8").read()
        assert w.projectors.registry.get("prova_rep_proj").VERSION == "1.3"
        assert st("prova_rep_proj")[1].state == repo.INSTALLED
        # stesso ID in un file con un altro nome (installato a mano): sostituito, con la copia
        os.replace(path, os.path.join(dirs["plugins"], "mio_nome.py"))
        w.projectors.registry.load()
        it, loc = st("prova_rep_proj")
        assert loc.path.endswith("mio_nome.py")
        res = repo.install(it, repo.download(it), regs, loc)
        assert not os.path.exists(os.path.join(dirs["plugins"], "mio_nome.py")) and os.path.exists(path)
        assert any("mio_nome.py" in b for b in res["backups"]) and not w.projectors.registry.errors, \
            w.projectors.registry.errors
        # --- finestra: elenco, filtri, installazione dal pulsante (senza conferma nella prova)
        w.start_plugin_check(force=True)
        assert wait_until(lambda: w.plugin_updates.count == 1, 5), w.plugin_updates.count     # qlcplus
        assert w.plugin_updates.label is not None and w.plugin_updates.label.isVisible()
        assert tr("Aggiornamenti plugin ({0})", 1) in w.plugin_updates.label.text()
        g = w.menuBar().actionGeometry(w.help_menu.menuAction())
        assert w.plugin_updates.label.x() > g.right()
        d = RepositoryDialog(w, "osc-profiles", url=iurl)
        d.quiet = True
        assert wait_until(lambda: not d.busy and d.info.text() == tr("Elenco letto dal sito ({0}).", time.strftime(
            "%d/%m/%Y %H:%M", time.localtime(float(d.cache.get("fetched_at") or 0)))), 5), d.info.text()
        assert [r[0]["plugin_id"] for r in d.rows] == ["qlcplus", "prova_rep"], [r[0]["plugin_id"] for r in d.rows]
        assert d.act_btn.text() == tr("Aggiorna") and d.act_btn.isEnabled()
        d.cat_cb.setCurrentIndex(0)
        assert len(d.rows) == 5
        d.search.setText("Modello futuro")
        assert [r[0]["plugin_id"] for r in d.rows] == ["futuro"] and not d.act_btn.isEnabled()
        d.search.setText("")
        d.only_upd.setChecked(True)
        assert [r[0]["plugin_id"] for r in d.rows] == ["qlcplus"]
        assert "plugin" in d.confirm_text(d.rows).lower() or tr("sostituisce quello incluso in Cuevivo") in \
            d.confirm_text(d.rows)
        assert d.install(d.rows, confirm=False)
        assert wait_until(lambda: not d.busy, 5)
        assert d.last_result[0] and not d.last_result[1], d.last_result
        assert op.profiles()["qlcplus"]["version"] == "1.1" and op.sources()["qlcplus"].startswith(dirs["osc_profiles"])
        assert d.rows == [] and w.plugin_updates.count == 0 and not w.plugin_updates.label.isVisible()
        d.close()
        # plugin Python non ancora installato: nella conferma l'avviso «solo plugin di cui ti fidi»
        it, loc = st("prova_rep_proj")
        txt = d.confirm_text([(dict(it, plugin_id="nuovo"), repo.Local(dict(it, plugin_id="nuovo",
                                                                            file="nuovo.py"), regs))])
        assert tr("I plugin sono codice Python eseguito da Cuevivo con i tuoi permessi. "
                  "Installa solo plugin di cui ti fidi.") in txt
    finally:
        srv.shutdown()
        op.USER_DIR, pj.USER_PLUGIN_DIR, mx.USER_MIXER_DIR, repo.index_cache_path, repo.manifest_path = saved
        op.profiles(reload=True)
        w.projectors.registry.load()
        w.switchers.registry.load()
        w.mixers.registry.load()
        if getattr(w, "plugin_updates", None) is not None and w.plugin_updates.label is not None:
            w.plugin_updates.label.hide()


def t_live_video(w):
    """Ingresso video dal vivo (sorgente di prova): fotogrammi con istante di arrivo, uscita, latenza interna,
    apertura condivisa, pausa, audio dell'ingresso con ritardo (lip sync), preset, ispettore, Ingressi video…,
    misura della latenza in loop (simulata: lampo visto dopo 80 ms, beep sentito dopo 20 ms)."""
    import numpy as np
    from PySide6.QtGui import QImage, QPainter
    from cuevivo import live_video as lv
    from cuevivo.audio_engine import LiveVoice
    from cuevivo.audio_input import LiveInput
    from cuevivo.i18n import tr
    from cuevivo.video_output import FrameRef, render
    assert lv.list_devices()[0]["id"] == lv.TEST_ID
    # --- ritardo della voce dal vivo: l'uscita è l'ingresso spostato di «delay» campioni
    li = LiveInput()
    tap = li.tap()
    v = LiveVoice(tap, 1.0, 0.0, delay=0.01)          # 480 campioni
    x = np.stack([np.arange(4096, dtype=np.float32)] * 2, axis=1) / 4096.0
    li.push(x[:2048])
    li.push(x[2048:])
    outs = []
    for _ in range(6):
        v.pull(512)
        outs.append(v.data[:, 0].copy())
    y = np.concatenate(outs)
    first = int(np.argmax(y > 0))
    assert 480 <= first <= 480 + 512 + 512 and np.allclose(np.diff(y[first:first + 200]), 1 / 4096.0), first
    v.set_delay(0.0)                                   # ritardo tolto: si salta il vecchio, senza buchi
    v.pull(512)
    assert v.data.shape == (512, 2) and len(v.fifo) == 0
    li.untap(tap)
    assert tap not in li.taps
    # --- cue dal vivo
    sh = Show()
    sh.settings["output_fullscreen"] = False
    inp = lv.default_input(1)
    inp.update(width=320, height=180, fps=30.0)
    inp["audio"]["on"] = True
    inp["audio_delay_ms"] = 40.0
    inp["display_delay_ms"] = 10.0
    sh.settings["video_inputs"] = [inp]
    c = Cue("live", number="1", name="Cam", live_input=inp["id"], fade_in=0.0)
    c2 = Cue("live", number="2", name="Cam bis", live_input=inp["id"], trigger="trigger", layer=2, opacity=0.5)
    sh.cues = [c, c2]
    w._set_show(sh)
    run(0.3)
    mgr = w.ctrl.live_inputs
    assert mgr.spec(inp["id"])["width"] == 320
    w.go()
    inst = w.ctrl.instances.get(c.id)
    assert inst is not None and type(inst).__name__ == "LiveInstance"
    assert wait_until(lambda: isinstance(inst.layer.image, FrameRef) and inst.src.stats.frames >= 4, 4)
    ref = inst.layer.image
    assert ref.t is not None and ref.src is inst.src and ref.width() == 320
    out = QImage(320, 180, QImage.Format_RGB32)
    pa = QPainter(out)
    render(pa, w.comp, 320, 180, output=True)
    pa.end()
    assert out.pixelColor(20, 40).red() > 150 and out.pixelColor(300, 40).blue() > 150   # barre
    lv.note_shown(lv.live_refs(w.comp.output_layers()))
    assert inst.src.stats.display_ms() is not None and inst.src.stats.fps > 5
    assert inst.voice is not None and isinstance(inst.voice, LiveVoice)
    assert abs(inst.voice.delay - int(0.05 * 48000)) <= 1           # 40 ms + 10 ms del display
    assert tr("fps reali") in lv.status_text(mgr, inp["id"]) or "fps" in lv.status_text(mgr, inp["id"])
    # due cue sullo stesso ingresso: una sola apertura
    w.ctrl.start_cue(c2)
    run(0.2)
    i2 = w.ctrl.instances[c2.id]
    assert i2.src is inst.src and mgr.sources[inp["id"]][1] == 2 and len(mgr.audio[inp["id"]][0].taps) == 2
    w.ctrl.stop_cue(c2.id, 0.0)
    run(0.2)
    assert mgr.sources[inp["id"]][1] == 1 and len(mgr.audio[inp["id"]][0].taps) == 1
    # pausa: l'immagine resta ferma
    w.ctrl.pause_cue(c.id, True)
    held = inst.layer.image
    run(0.3)
    assert inst.layer.image is held and inst.src.latest is not held
    w.ctrl.pause_cue(c.id, False)
    assert wait_until(lambda: inst.layer.image is not held, 2)
    # preset (Cambia preset) come per le cue video
    c.preset_dict("visual")["destra"] = dict(c.preset_values("visual"), off_x=400)
    pc = Cue("preset", number="3", target=c.id, preset_visual="destra", fade_duration=0.0)
    sh.cues.append(pc)
    w.ctrl.start_cue(pc)
    run(0.2)
    assert inst.view.off_x == 400 and c.off_x == 0
    # formato cambiato dal vivo: la sorgente si riapre e la cue continua
    sh.settings["video_inputs"][0]["width"] = 160
    sh.settings["video_inputs"][0]["height"] = 90
    assert wait_until(lambda: isinstance(inst.layer.image, FrameRef) and inst.layer.image.width() == 160, 3)
    w.ctrl.stop_all(0)
    run(0.2)
    assert inp["id"] in mgr.sources                   # resta aperta ancora un attimo (riaprirla costa)
    assert wait_until(lambda: inp["id"] not in mgr.sources and inp["id"] not in mgr.audio, 3)
    # --- salvataggio
    d = c.to_dict()
    assert d["type"] == "live" and d["live_input"] == inp["id"] and Cue.from_dict(d).live_audio is True
    # --- ispettore: schede, fotogramma dal vivo nel pannello del crop (scheda aperta solo finché serve)
    w._select_row(0)
    run(0.3)
    ins = w.inspector
    assert ins._tab_keys == ["Base", "Trigger", "Ingresso", "Audio", "Effetti", "Video / Immagine", "Maschera"], \
        ins._tab_keys
    ins.tabs.setCurrentIndex(ins._tab_keys.index("Video / Immagine"))
    assert wait_until(lambda: ins.crop_panel.view.img is not None, 3)
    assert ins.crop_panel.still() is not None and inp["id"] in mgr.sources
    assert mgr.users(inp["id"]) == {tr("scheda Video / Immagine"): 1}, mgr.users(inp["id"])
    ins.tabs.setCurrentIndex(ins._tab_keys.index("Ingresso"))
    run(0.1)
    assert wait_until(lambda: inp["id"] not in mgr.sources, 4)
    # --- Periferiche › Ingressi video…: modifiche subito, Annulla le toglie
    from cuevivo.ui_live import VideoInputsDialog
    dlg = VideoInputsDialog(sh.settings["video_inputs"], w.ctrl, w)
    dlg.show()
    run(0.3)
    assert dlg.preview.src is not None and dlg.held == inp["id"]
    dlg._add()
    assert len(dlg.items) == 2 and len(mgr.specs) == 2
    dlg.reject()
    assert len(mgr.specs) == 1 and dlg.held is None
    # --- Aiuto › Diagnostica: ingressi video (fps, scartati, conversione, latenza, buffer audio)
    w.ctrl.start_cue(c)
    assert wait_until(lambda: c.id in w.ctrl.instances and w.ctrl.instances[c.id].src.stats.frames > 3, 3)
    lv.note_shown(lv.live_refs(w.comp.output_layers()))
    run(0.2)
    dg = w.diagnostics_dialog()
    txt = dg._summary(html=False)
    assert tr("Ingressi video") in txt and tr("Buffer audio dell'ingresso") in txt, txt[-800:]
    assert tr("Latenza interna (arrivo → a schermo)") in txt
    dg.close()
    w.ctrl.stop_all(0)
    run(0.2)
    # --- Periferiche › Ingressi video: scheda di ogni ingresso e nuovo ingresso dal menu
    from PySide6.QtWidgets import QMenu
    menu = QMenu()
    w._fill_inputs_menu(menu)
    titles = [a.text() for a in menu.actions()]
    assert titles[0] == tr("Ingressi video…") and any(t.startswith(inp["name"]) for t in titles), titles
    test_dev = lv.list_devices()[0]
    nw = w.add_video_input(test_dev)
    assert len(sh.settings["video_inputs"]) == 2 and nw["device"] == lv.TEST_ID
    assert w.set_input_device(nw["id"], test_dev) and mgr.spec(nw["id"]) is not None
    sh.settings["video_inputs"].pop()
    # --- scheda vera simulata: i fotogrammi arrivano da un altro thread più veloci di quanto si convertono;
    # si tiene l'ultimo, gli altri si scartano, l'interfaccia e il giro del controller non si fermano
    import threading
    import time as _time
    big = QImage(640, 360, QImage.Format_RGB32)
    big.fill(0xff3366aa)
    fr = lv.frame_from_image(big)

    class Slow(lv.CameraSource):
        def convert(self, f):
            _time.sleep(0.05)
            return f.toImage()
    old_cpu = lv.CPU_IMAGES
    lv.CPU_IMAGES = True
    slow = Slow({"fps": 60})
    slow._start_worker()
    seen = []
    slow.frame.connect(seen.append)
    stop = []
    fed = [0]

    def feed():
        while not stop:
            slow.incoming(fr)
            fed[0] += 1
            _time.sleep(1 / 60)
    th = threading.Thread(target=feed, daemon=True)
    clock0 = w.ctrl.clock
    th.start()
    run(1.2)
    stop.append(1)
    th.join(1)
    slow.close()
    lv.CPU_IMAGES = old_cpu
    # quanti fotogrammi arrivano dipende dalla macchina (su macOS di GitHub lo sleep è molto più lungo):
    # conta che non si convertano più di 1 ogni 50 ms e che quelli non convertiti siano scartati
    info = (len(seen), slow.stats.dropped, fed[0])
    assert 3 <= len(seen) <= 30 and len(seen) < fed[0], info
    assert slow.stats.dropped >= fed[0] - len(seen) - 3 and slow.stats.dropped > 0, info
    assert seen[-1]._img is not None and seen[-1].t is not None and slow.stats.decode_ms >= 45
    assert w.ctrl.clock - clock0 > 1.0                      # il controller ha continuato a girare
    # --- scheda nel suo thread: un QVideoSink creato in un QThread con il suo ciclo di eventi consegna i
    # fotogrammi in quel thread (non nell'interfaccia); senza fotogrammi entro il tempo, ripiego
    from PySide6.QtCore import QThread, QTimer, Qt
    from PySide6.QtMultimedia import QVideoSink

    class SinkThread(QThread):
        def __init__(self, owner):
            super().__init__()
            self.owner = owner
            self.active = True

        def run(self):
            import shiboken6
            sink = QVideoSink()

            def frame(f):
                self.owner.incoming(f)

            frs = [fr, lv.frame_from_image(big)]         # fotogrammi diversi (uguali: il sink non avvisa)

            def push():
                frs.reverse()
                sink.setVideoFrame(frs[0])
            sink.videoFrameChanged.connect(frame, Qt.DirectConnection)
            tm = QTimer()
            tm.timeout.connect(push)
            tm.start(15)
            self.exec()
            tm.stop()
            shiboken6.delete(tm)                          # nel thread in cui sono nati
            shiboken6.delete(sink)
    lv.CPU_IMAGES = False
    th_src = lv.CameraSource({"fps": 60})
    th_src._start_worker()
    th_src.thread = SinkThread(th_src)
    th_src.threaded = True
    got_t = []
    th_src.frame.connect(got_t.append)
    th_src.thread.start()
    assert wait_until(lambda: len(got_t) >= 5, 3), len(got_t)
    assert th_src.stats.gui_thread is False and th_src.active()
    th_src.close()
    assert th_src.thread is None
    reopened = []
    th_src.thread = SinkThread(th_src)                     # thread che non riceve nulla → ripiego
    th_src._watch_frames = th_src.stats.frames
    th_src.open = lambda threaded=None: reopened.append(threaded)
    th_src._check_thread()
    assert reopened == [False] and th_src.fallback
    lv.CPU_IMAGES = old_cpu
    # --- statistiche: fps contati su una finestra (non la media di 1/intervallo, falsata dai ritardi), persi
    # contati sui buchi rispetto all'intervallo tipico
    stt = lv.Stats()
    tt = _time.monotonic() - 1.5
    rng = np.random.default_rng(3)
    for k in range(45):
        if k == 30:
            tt += 2 / 30.0                    # due fotogrammi mancanti
        stt.arrive(tt)
        tt += 1 / 30.0 + float(rng.normal(0, 0.004))
    assert 26 <= stt.fps <= 32 and stt.lost == 2, (stt.fps, stt.lost)
    # --- MJPEG con Pillow: decodifica senza tenere il GIL (il thread audio non aspetta)
    if lv.HAVE_PIL:
        from PySide6.QtCore import QBuffer, QByteArray
        ba = QByteArray()
        bf = QBuffer(ba)
        bf.open(QBuffer.WriteOnly)
        big.save(bf, "JPG", 90)
        qi = lv.decode_jpeg(bytes(ba) + b"\0" * 300)      # con il riempimento delle schede USB in fondo
        assert qi is not None and qi.width() == 640 and abs(qi.pixelColor(10, 10).blue() - 0xaa) < 8
        assert lv.decode_jpeg(b"non jpeg") is None
    # --- misura della latenza in loop, simulata
    cal = lv.Calibrator(w.ctrl, inp["id"], reps=4)
    cal.SETTLE, cal.REST = 0.4, 0.3
    state = {"pushed": None}

    def level(now):
        lay = getattr(cal, "layer", None)
        if lay is not None and lay.image is cal.white and now - cal.t_flash >= 0.08:
            return 235
        return 16
    src = mgr.acquire(inp["id"])
    src.level_fn = level
    feed = QTimer()

    def pump():
        live = cal.live
        if live is None:
            return
        if cal.phase == "flash" and cal.t_beep is not None and state["pushed"] != cal.t_beep:
            state["pushed"] = cal.t_beep
            live.push(lv.beep()[:1024], t_cap=cal.t_beep + 0.020)
        else:
            live.push(np.random.default_rng(1).normal(0, 0.001, (240, 2)).astype(np.float32))
    feed.timeout.connect(pump)
    feed.start(5)
    got = []
    cal.finished.connect(got.append)
    cal.start()
    assert wait_until(lambda: got, 12), (cal.phase, cal.res_v, cal.res_a)
    feed.stop()
    mgr.release(inp["id"])
    r = got[0]
    assert r["ok"] and r["n_video"] == 4 and r["n_audio"] == 4, r
    assert 70 <= r["video_ms"] <= 135 and 15 <= r["audio_ms"] <= 30, r
    assert abs(r["diff_ms"] - (r["video_ms"] - r["audio_ms"] - r["queue_ms"])) < 0.01
    assert "__calib__" not in w.comp.layers and "__calib__" not in w.ctrl.audio.voices
    txt = lv.result_text(r)
    assert tr("Video: {0:.0f} ms (±{1:.0f})", r["video_ms"], r["jitter_video_ms"] / 2) in txt
    # il risultato imposta il ritardo dell'audio dell'ingresso
    dlg = VideoInputsDialog(sh.settings["video_inputs"], w.ctrl, w)
    dlg._cal_done(r)
    assert dlg.cur["audio_delay_ms"] == round(r["diff_ms"]) and dlg.delay.value() == round(r["diff_ms"])
    dlg.accept()
    assert dlg.result_inputs()[0]["measured"]["video_ms"] == r["video_ms"]


def t_mixer_repository(w):
    """Plugin dei mixer dal sito: un file con più driver (X32/M32) è una sola voce, integrato con versione più
    alta sul sito → aggiornamento installato nella cartella dell'utente e ricaricato a caldo, sha256 errato
    rifiutato, file che non si carica → rimesso quello di prima, plugin di un altro sistema → «Non disponibile su
    questo sistema», «Ripristina l'integrato», pulsante «Aggiornamenti dal sito (N)», «Aggiornamenti plugin mixer
    (N)» solo per i driver usati."""
    import hashlib
    import http.server
    import json as _json
    import threading
    from cuevivo import mixers as mx, repository as repo, ui_repository as ur
    from cuevivo.i18n import tr
    from cuevivo.ui_mixers import MixersDialog
    base = os.path.join(TMP, "repo_mix")
    udir = os.path.join(base, "mixer")
    saved = (mx.USER_MIXER_DIR, repo.index_cache_path, repo.manifest_path, ur.show_running)
    saved_mixers = [dict(m) for m in w.mixers.mixers]
    mx.USER_MIXER_DIR = udir
    repo.index_cache_path = lambda: os.path.join(base, "repository_index.json")
    repo.manifest_path = lambda: os.path.join(base, "repository_installed.json")
    files = {}
    x32 = open(os.path.join(mx.BUILTIN_MIXER_DIR, "behringer_x32.py"), "rb").read()
    x32_11 = x32.replace(b'VERSION = "1.0"', b'VERSION = "1.1"')
    assert x32_11.count(b'VERSION = "1.1"') == 2
    yam = open(os.path.join(mx.BUILTIN_MIXER_DIR, "yamaha_01v96.py"), "rb").read().replace(
        b'VERSION = "1.0"', b'VERSION = "9.0"')
    other = "win" if mx.PLATFORM_KEY != "win" else "linux"
    alien = ('from cuevivo.mixers import MixerDriver\n\n\nclass ProvaAltrove(MixerDriver):\n'
             '    ID = "prova_altrove"\n    VERSION = "1.0"\n    NAME = "Prova altrove"\n'
             f'    PLATFORMS = ("{other}",)\n').encode()

    def item(fname, ids, data, version, **kw):
        files[fname] = data
        d = {"id": f"mixer-plugins/{fname}", "category": "mixer-plugins", "folder": "mixer_plugins", "file": fname,
             "plugin_ids": ids, "name": fname[:-3], "description": "descrizione", "devices": "X32, M32",
             "status": "complete", "status_note": "", "version": version, "requires_version": "", "builtin": True,
             "size": len(data), "sha256": hashlib.sha256(data).hexdigest(), "rating": {"avg": 4.0, "n": 3},
             "url": f"{url}/files/{fname}", "page": "https://example.org/p"}
        d.update(kw)
        return d
    state = {"items": []}

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path.startswith("/repo-index.php"):
                body = _json.dumps({"format": 1, "categories": {
                    "mixer-plugins": {"title": "Mixer", "folder": "mixer_plugins", "ext": ".py"}},
                    "items": state["items"]}).encode()
            else:
                body = files.get(self.path.rsplit("/", 1)[-1])
                if body is None:
                    self.send_response(404)
                    self.end_headers()
                    return
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass
    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_port}"
    iurl = url + "/repo-index.php"
    regs = {"mixer_plugins": [w.switchers.registry, w.mixers.registry]}
    for r in regs["mixer_plugins"]:
        r.load()
    try:
        ix = item("behringer_x32.py", ["behringer_x32", "midas_m32"], x32_11, "1.1")
        iy = item("yamaha_01v96.py", ["yamaha_01v96", "yamaha_02r96"], yam, "9.0")
        ia = item("prova_altrove.py", ["prova_altrove"], alien, "1.0", builtin=False)
        state["items"] = [ix, iy, ia]
        idx = repo.fetch_index(iurl)[0]["index"]
        ia = idx["items"][2]
        assert idx["items"][0]["plugin_ids"] == ["behringer_x32", "midas_m32"]

        def st(fname):
            got = [(it, loc) for it, loc in repo.states(idx, regs) if it["file"] == fname]
            assert len(got) == 1, got                    # X32 e M32: una sola voce
            return got[0]
        it, loc = st("behringer_x32.py")
        assert loc.where == "builtin" and loc.version == "1.0" and loc.state == repo.UPDATE, (loc.where, loc.state)
        assert loc.label() == tr("Aggiornamento disponibile {0} → {1}", "1.0", "1.1")
        # solo i driver usati: X32 configurato, Yamaha no
        w.mixers.set_mixers([{"id": "mx_prova", "name": "Prova", "driver": "midas_m32", "host": "127.0.0.1"}])
        ups = repo.updates(idx, regs, ur.used_drivers(w))
        assert [i["file"] for i, _l in ups] == ["behringer_x32.py"], [i["file"] for i, _l in ups]
        assert len(repo.updates(idx, regs)) == 2
        w.start_plugin_check(force=True)
        assert wait_until(lambda: w.plugin_updates.count == 1 and w.plugin_updates.mixer_only, 5)
        if w.plugin_updates.label is not None:
            assert tr("Aggiornamenti plugin mixer ({0})", 1) in w.plugin_updates.label.text()
        # pulsante e riga di stato del dialogo Mixer
        md = MixersDialog([], w.mixers, w)
        assert md.site_btn.text() == tr("Aggiornamenti dal sito ({0})", 2), md.site_btn.text()
        assert tr("{0} aggiornamenti dei plugin mixer disponibili", 2) in md.plug_lab.text()
        md.close()
        # sha256 errato: rifiutato
        try:
            repo.download(dict(ix, sha256="0" * 64))
            raise AssertionError("sha256 errato accettato")
        except repo.RepoError:
            pass
        # tutti gli ID del file devono esserci
        try:
            repo.check_content(dict(it, plugin_ids=["behringer_x32", "behringer_x99"]), x32_11)
            raise AssertionError("ID mancante accettato")
        except repo.RepoError as e:
            assert "behringer_x99" in str(e)
        # conferma durante lo spettacolo
        ur.show_running = lambda _w: True
        d = ur.RepositoryDialog(w, "mixer-plugins", url=iurl)
        d.quiet = True
        assert tr("Aggiornare durante lo spettacolo chiude e riapre la connessione al mixer per qualche "
                  "istante.") in d.confirm_text([(it, loc)])
        ur.show_running = saved[3]
        # installazione dell'aggiornamento dell'integrato: nella cartella dell'utente, ricarica a caldo
        hit = []
        orig_refresh = w.mixers.refresh_drivers
        w.mixers.refresh_drivers = lambda ids: hit.extend(orig_refresh(ids)) or list(hit)
        try:
            res = repo.install(it, repo.download(it), regs, loc)
            assert ur.hot_reload(w, res["plugin_ids"]) == ["mx_prova"], hit
        finally:
            del w.mixers.refresh_drivers
        dst = os.path.join(udir, "behringer_x32.py")
        assert res["path"] == dst and res["replaces_builtin"] and not res["backups"], res
        for r in regs["mixer_plugins"]:
            assert r.sources["midas_m32"] == dst and r.versions["behringer_x32"] == "1.1"
        assert w.mixers.registry.get("midas_m32").VERSION == "1.1"
        man = repo.load_manifest()["mixer_plugins:behringer_x32"]
        assert man["plugin_ids"] == ["behringer_x32", "midas_m32"] and man["version"] == "1.1", man
        it, loc = st("behringer_x32.py")
        assert loc.state == repo.INSTALLED and loc.where == "user" and loc.can_restore_builtin()
        assert not repo.updates(idx, regs, ur.used_drivers(w))
        # file che non si carica: rimesso quello di prima
        broken = x32_11.replace(b'VERSION = "1.1"', b'VERSION = "1.2"') + b"\nraise RuntimeError('rotto')\n"
        ib = repo.parse_index({"items": [item("behringer_x32.py", ["behringer_x32", "midas_m32"], broken, "1.2")]})[
            "items"][0]
        import contextlib
        import io
        try:
            with contextlib.redirect_stderr(io.StringIO()):     # traccia voluta: non è un errore del test
                repo.install(ib, broken, regs, repo.Local(ib, regs))
            raise AssertionError("plugin che non si carica accettato")
        except repo.RepoError as e:
            assert "rotto" in str(e), e
        assert open(dst, "rb").read() == x32_11
        assert w.mixers.registry.sources["behringer_x32"] == dst and w.mixers.registry.versions["midas_m32"] == "1.1"
        assert repo.load_manifest()["mixer_plugins:behringer_x32"]["version"] == "1.1"
        bks = os.listdir(os.path.join(udir, "_backup"))
        assert bks and all(b.endswith(".bak") for b in bks), bks
        # plugin di un altro sistema: non disponibile (né installabile)
        it_a, loc_a = st("prova_altrove.py")
        assert loc_a.state == repo.MISSING                 # il file non c'è: non si sa ancora
        try:
            repo.check_content(ia, alien)
            raise AssertionError("plugin di un altro sistema accettato")
        except repo.RepoError as e:
            assert tr("«{0}»: non disponibile su questo sistema", ia["name"]) == str(e)
        with open(os.path.join(udir, "prova_altrove.py"), "wb") as f:
            f.write(alien)
        for r in regs["mixer_plugins"]:
            r.load()
        assert "prova_altrove" in w.mixers.registry.skipped
        it_a, loc_a = st("prova_altrove.py")
        assert loc_a.state == repo.UNAVAILABLE and loc_a.action() is None
        assert loc_a.label() == tr("Non disponibile su questo sistema")
        os.remove(os.path.join(udir, "prova_altrove.py"))
        assert repo.Local(dict(ia, platforms=[other]), regs).state == repo.UNAVAILABLE   # dall'indice
        # «Ripristina l'integrato» dal dialogo
        d.refresh()
        assert wait_until(lambda: not d.busy and d.rows, 5)
        r = [i for i, (x, _l) in enumerate(d.rows) if x["file"] == "behringer_x32.py"][0]
        d.table.selectRow(r)
        assert d.restore_btn.isEnabled()
        d.confirm_restore = False
        assert d.restore_selected(), d.last_result
        assert not os.path.exists(dst)
        assert w.mixers.registry.sources["midas_m32"].startswith(mx.BUILTIN_MIXER_DIR)
        assert "mixer_plugins:behringer_x32" not in repo.load_manifest()
        it, loc = st("behringer_x32.py")
        assert loc.state == repo.UPDATE and not loc.can_restore_builtin()
        d.table.selectRow([i for i, (x, _l) in enumerate(d.rows) if x["file"] == "behringer_x32.py"][0])
        assert not d.restore_btn.isEnabled()
        d.close()
    finally:
        srv.shutdown()
        mx.USER_MIXER_DIR, repo.index_cache_path, repo.manifest_path, ur.show_running = saved
        w.mixers.set_mixers(saved_mixers)
        w.switchers.registry.load()
        w.mixers.registry.load()
        if getattr(w, "plugin_updates", None) is not None:
            w.plugin_updates.count = 0
            w.plugin_updates.mixer_only = False
            w.plugin_updates._show()


def t_site_diagnostics(w):
    """Diagnostica › «Invia all'autore…»: POST al sito (finto, locale) con action=diagnostics, codice
    dell'installazione, versione, testo e descrizione, User-Agent di Cuevivo; numero del messaggio; errore del sito
    (429) e rete assente mostrati; testo troppo lungo tagliato tenendo inizio e fine."""
    import http.server
    import json as _json
    import threading
    import urllib.parse
    from cuevivo import site_api
    from cuevivo.i18n import tr
    from cuevivo.ui_diag import DiagnosticsDialog
    from cuevivo.update_check import install_id
    got = []
    state = {"code": 200, "body": {"ok": True, "num": 7}}

    class H(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            n = int(self.headers.get("Content-Length") or 0)
            got.append((self.path, self.headers.get("User-Agent"),
                        dict(urllib.parse.parse_qsl(self.rfile.read(n).decode("utf-8")))))
            body = _json.dumps(state["body"]).encode()
            self.send_response(state["code"])
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass
    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_port}/inbox.php"
    try:
        d = DiagnosticsDialog(w)
        d.refresh()
        s = d.send_to_site()
        assert install_id() in s.body.toPlainText()
        s.url = url
        s.note.setPlainText("si blocca il video")
        s.name.setText("Prova")
        s.email.setText("")
        assert s.send()
        assert wait_until(lambda: s.result is not None, 5)
        res, err = s.result
        assert res == {"ok": True, "num": 7} and not err, s.result
        assert s.status.text() == "✔ " + tr("Diagnostica inviata (n. {0}). Grazie!", 7)
        path, ua, f = got[-1]
        assert path == "/inbox.php" and ua.startswith("Cuevivo/"), (path, ua)
        assert f["action"] == "diagnostics" and f["id"] == install_id() and f["note"] == "si blocca il video"
        assert f["name"] == "Prova" and f["v"] and f["os"] and install_id() in f["text"], f
        # errore del sito
        state.update(code=429, body={"error": "troppi invii, riprova tra un'ora"})
        s.result = None
        assert s.send()
        assert wait_until(lambda: s.result is not None, 5)
        assert s.result[0] is None and "troppi invii" in s.status.text(), s.status.text()
        try:
            site_api.post({"action": "x"}, url=url)
            raise AssertionError("errore non segnalato")
        except site_api.SiteError as e:
            assert e.status == 429 and not e.network and "troppi invii" in str(e)
        # rete assente
        try:
            site_api.send_diagnostics("x", url="http://127.0.0.1:9/inbox.php", timeout=1)
            raise AssertionError("rete assente non segnalata")
        except site_api.SiteError as e:
            assert e.network
        # testo troppo lungo: tagliato in mezzo
        big = "INIZIO\n" + "".join(f"riga {i}\n" for i in range(100000)) + "FINE\n"
        t = site_api.trim_diagnostics(big, 20000)
        assert len(t.encode()) <= 20000 and t.startswith("INIZIO") and t.endswith("FINE\n")
        assert site_api.trim_diagnostics("corto") == "corto"
        s.close()
        d.close()
    finally:
        srv.shutdown()


def t_site_messages(w):
    """Messaggi dell'autore dal sito (inbox.php finto, locale): inbox=1 nel controllo della versione, lettura nello
    stesso thread, parsing, archivio, nessuna apertura automatica con una cue in corso («✉ Messaggio (N)» e apertura
    quando lo show si ferma), risposta, coda delle risposte senza rete e invio al controllo successivo, «letto»."""
    import http.server
    import json as _json
    import threading
    import urllib.parse as _up
    from cuevivo import site_api, site_messages as sm, ui_site_messages as usm
    from cuevivo.i18n import tr
    from cuevivo.update_check import UpdateChecker, install_id, request_url
    # inbox=1: il sito sa che questa versione legge i messaggi da sola
    assert _up.parse_qs(_up.urlparse(request_url()).query)["inbox"] == ["1"]
    # parsing
    msgs, again = site_api.parse_inbox({"messages": [
        {"num": "3", "title": "Ciao", "text": "riga 1\nriga <2>", "html": "", "from": "Diego",
         "created": "2026-12-07 10:00:00", "allow_reply": 1, "thread": "", "reply_to": None},
        {"title": "senza numero"}, "strano",
        {"num": 4, "title": "Seguito", "html": "<b>ok</b>", "allow_reply": False, "thread": "3", "reply_to": 3}],
        "check_again": 60})
    assert [m["num"] for m in msgs] == [3, 4] and again == site_api.MIN_CHECK_AGAIN
    assert msgs[0]["html"] == "riga 1<br>riga &lt;2&gt;" and msgs[0]["allow_reply"] and msgs[0]["thread"] == "3"
    assert not msgs[1]["allow_reply"] and msgs[1]["reply_to"] == 3 and msgs[1]["html"] == "<b>ok</b>"
    assert site_api.parse_inbox('{"messages": []}') == ([], None)
    for bad in ("non json", '{"error": "id non valido"}', "[1, 2]"):
        try:
            site_api.parse_inbox(bad)
            raise AssertionError(bad)
        except site_api.SiteError:
            pass
    base = os.path.join(TMP, "site_msgs")
    os.makedirs(base, exist_ok=True)
    saved = (sm.store_path, sm.outbox_path, usm.SiteMessages.running)
    sm.store_path = lambda: os.path.join(base, "site_messages.json")
    sm.outbox_path = lambda: os.path.join(base, "site_messages_outbox.json")
    state = {"messages": [{"num": 3, "title": "Nuova funzione", "text": "Prova la cue X", "from": "Diego",
                           "created": "2026-12-07 10:00:00", "allow_reply": True}], "posts": [], "gets": []}

    class H(http.server.BaseHTTPRequestHandler):
        def _json(self, obj, code=200):
            b = _json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)

        def do_GET(self):
            state["gets"].append((self.path, self.headers.get("User-Agent", "")))
            if self.path.startswith("/version.php"):
                b = b"0.0.1"
                self.send_response(200)
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)
                return
            self._json({"messages": state["messages"], "check_again": 7200})

        def do_POST(self):
            n = int(self.headers.get("Content-Length") or 0)
            f = dict(_up.parse_qsl(self.rfile.read(n).decode()))
            state["posts"].append(f)
            if f.get("action") == "reply":
                self._json({"ok": True, "num": 100 + len(state["posts"])})
            else:
                self._json({"ok": True})

        def log_message(self, *a):
            pass
    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_port}"
    iurl = url + "/inbox.php"
    ctl = None
    try:
        ctl = w._site_messages()
        ctl.url = iurl
        running = {"on": True}
        usm.SiteMessages.running = lambda self: running["on"]
        # lettura insieme al controllo della versione, nello stesso thread
        uc = UpdateChecker(w, "9.9.9", url=url + "/version.php", inbox_url=iurl)
        got = []
        uc.messages_found.connect(lambda m: got.append(m))
        uc.messages_found.connect(ctl.received)
        uc.start()
        assert wait_until(lambda: got, 5), state["gets"]
        q = _up.parse_qs(_up.urlparse(state["gets"][-1][0]).query)
        assert q["id"] == [install_id()] and q["v"] and q["os"] and state["gets"][-1][1].startswith("Cuevivo/")
        assert wait_until(lambda: uc.timer.isActive(), 5) and uc.timer.interval() == 7200 * 1000
        uc.timer.stop()
        # cue in corso: niente finestra, la scritta accanto ad Aiuto
        assert ctl.win is None or not ctl.win.isVisible()
        assert ctl.waiting and [m["num"] for m in sm.unread()] == [3]
        if ctl.label is not None:
            assert ctl.label.isVisible() and tr("✉ Messaggio ({0})", 1) in ctl.label.text()
        run(1.3)
        assert ctl.win is None or not ctl.win.isVisible()
        running["on"] = False                    # lo show si ferma: si apre
        assert wait_until(lambda: ctl.win is not None and ctl.win.isVisible(), 3)
        win = ctl.win
        win.url = iurl
        assert "Prova la cue X" in win.view.toPlainText() and win.reply_box.isVisibleTo(win)
        assert ctl.label is None or not ctl.label.isVisible()
        # stesso messaggio di nuovo dal sito (non ancora letto): niente doppioni
        assert len(sm.load_store()["messages"]) == 1
        # risposta
        win.reply.setPlainText("Grazie, funziona")
        win.name.setText("Prova")
        assert win.send()
        assert wait_until(lambda: win.last is not None, 5)
        assert win.last[0]["ok"] and win.status.text() == "✔ " + tr("Risposta inviata"), win.last
        f = state["posts"][-1]
        assert f["action"] == "reply" and f["msg"] == "3" and f["text"] == "Grazie, funziona" and f["id"] == install_id()
        assert sm.load_store()["replies"][-1]["num"] == 100 + len(state["posts"])
        assert "Grazie, funziona" in win.view.toPlainText()
        # senza rete: in coda, inviata al controllo successivo
        win.url = "http://127.0.0.1:9/inbox.php"
        win.last = None
        win.reply.setPlainText("seconda risposta")
        assert win.send()
        assert wait_until(lambda: win.last is not None, 5)
        assert win.last[0].get("queued"), win.last
        assert len(sm.load_outbox()["replies"]) == 1 and sm.load_store()["replies"][-1]["queued"]
        assert tr("in coda: verrà inviata al prossimo controllo") in win.view.toPlainText()
        n = len(state["posts"])
        assert sm.flush(url=iurl) == (1, 0)
        assert state["posts"][n]["text"] == "seconda risposta" and not sm.load_outbox()["replies"]
        assert not sm.load_store()["replies"][-1]["queued"]
        # chiusura: letti (conferma al sito in un thread)
        win.url = iurl
        win.close()
        assert wait_until(lambda: any(p.get("action") == "read" and p.get("nums") == "3" for p in state["posts"]), 5)
        assert not sm.unread()
        assert wait_until(lambda: not sm.load_outbox()["read"], 5)    # la coda si svuota dopo la risposta del sito
        # già letto qui: se il sito lo rimanda non si riapre
        win.hide()
        assert not ctl.received([dict(site_api.parse_inbox({"messages": state["messages"]})[0][0])])
        assert not win.isVisible()
        # storico per thread, dal menu
        th = sm.threads()
        assert len(th) == 1 and [k for k, _x in th[0][1]] == ["msg", "reply", "reply"], th
        win2 = w.site_messages_window()
        assert win2 is win and win.isVisible() and win.list.count() == 1
        win.close()
    finally:
        srv.shutdown()
        sm.store_path, sm.outbox_path, usm.SiteMessages.running = saved
        if ctl is not None:
            ctl.timer.stop()
            ctl.waiting = False
            if ctl.win is not None:
                ctl.win.hide()
            if ctl.label is not None:
                ctl.label.hide()


def t_marker_goto(w):
    """Marker «Vai al marker»: la cue salta sul marker scelto senza fermarsi, i marker saltati non scattano,
    l'azione della destinazione parte subito (una sola volta); due «vai al marker» che puntano l'uno all'altro non
    rimbalzano senza fine; nell'editor la scelta del marker compare anche per questa azione."""
    sh = Show()
    sh.settings["output_fullscreen"] = False
    a = tone("mgoto.wav", 12)
    c = Cue("audio", number="1", name="Brano", file=a, markers=[
        {"t": 1.0, "name": "A", "action": "goto", "goto": "mC"},
        {"t": 2.0, "name": "B", "action": "cue", "target": "3"},            # saltato: non scatta
        {"t": 6.0, "name": "C", "id": "mC", "action": "cue", "target": "2"},
        {"t": 8.0, "name": "D", "id": "mD", "action": "goto", "goto": "mE"},
        {"t": 10.0, "name": "E", "id": "mE", "action": "goto", "goto": "mD"}])
    nxt = Cue("wait", number="2", name="Chiamata", duration=10.0, trigger="trigger")
    skipped = Cue("wait", number="3", name="Saltata", duration=10.0, trigger="trigger")
    sh.cues[:] = [c, nxt, skipped]
    w._set_show(sh)
    w.loader.audio_now(a)
    run(0.2)
    try:
        w.ctrl.start_cue(c)
        inst = w.ctrl.instances[c.id]
        assert wait_until(lambda: inst.position() > 6.0, 4), inst.position()
        t0 = time.perf_counter()
        assert wait_until(lambda: nxt.id in w.ctrl.instances, 3)           # azione della destinazione, subito
        assert time.perf_counter() - t0 < 1.0 and not inst.paused and inst.marker_hold is None
        assert skipped.id not in w.ctrl.instances
        w.ctrl.stop_cue(nxt.id, 0.0)
        assert wait_until(lambda: nxt.id not in w.ctrl.instances, 3)
        # D → E: a E il «vai al marker» verso D non scatta subito (niente rimbalzo), la cue va avanti da E
        assert wait_until(lambda: inst.position() > 10.2, 6), inst.position()
        assert not inst.paused and nxt.id not in w.ctrl.instances
        # editor: la scelta del marker c'è anche per «Vai al marker»
        w._select_row(0)
        ins = w.inspector
        ins.tabs.setCurrentIndex(ins._tab_keys.index("Tempi e loop"))
        run(0.3)
        from PySide6.QtWidgets import QComboBox
        from cuevivo.i18n import tr
        acts = [cb for cb in ins.findChildren(QComboBox) if cb.isVisible() and cb.findData("goto") >= 0
                and cb.findData("pause_goto") >= 0]
        assert acts and acts[0].currentData() == "goto" and acts[0].currentText() == tr("Vai al marker")
        gotos = [cb for cb in ins.findChildren(QComboBox) if cb.isVisible() and cb.findData("mC") >= 0]
        assert gotos and gotos[0].currentData() == "mC" and gotos[0].toolTip() == tr(
            "Marker a cui la cue salta, continuando a suonare da lì")
    finally:
        w.ctrl.stop_all(0)
        run(0.2)


def t_preset_curves(w):
    """Preset con le curve: la curva di opacità del video si salva nel preset (crop / posizione) e torna con
    «Applica»; richiamando un preset su una cue che suona (Cambia preset, Recall Preset) valgono subito la curva di
    volume e quella di opacità del preset; tornando ai valori della cue tornano le sue curve."""
    from cuevivo.engine import start_preset
    from cuevivo.media import curve_value
    sh = Show()
    sh.settings["output_fullscreen"] = False
    a = tone("pcurve.wav", 8)
    au = Cue("audio", number="1", name="Brano", file=a, curve=[[0.0, 0.0], [8.0, 0.0]])
    vf = make_video("pcurve.mp4", 6)
    vi = Cue("video", number="2", name="Video", file=vf, op_curve=[[0.0, 1.0], [6.0, 1.0]])
    # salvataggio e «Applica»: la curva di opacità c'è
    vi.op_curve = [[0.0, 0.2], [6.0, 0.2]]
    vi.curve = [[0.0, -10.0], [6.0, -10.0]]
    vi.preset_dict("visual")["P"] = vi.preset_values("visual")
    vi.preset_dict("audio")["P"] = vi.preset_values("audio")
    assert vi.preset_dict("visual")["P"]["op_curve"] == [[0.0, 0.2], [6.0, 0.2]]
    vi.op_curve, vi.curve = [[0.0, 1.0], [6.0, 1.0]], []
    assert vi.apply_preset("visual", "P") and vi.op_curve == [[0.0, 0.2], [6.0, 0.2]]
    assert vi.apply_preset("audio", "P") and vi.curve == [[0.0, -10.0], [6.0, -10.0]]
    vi.op_curve, vi.curve = [[0.0, 1.0], [6.0, 1.0]], []
    au.preset_dict("audio")["Basso"] = dict(au.preset_values("audio"), curve=[[0.0, -20.0], [8.0, -20.0]])
    sh.cues[:] = [au, vi]
    w._set_show(sh)
    w.loader.audio_now(a)
    run(0.3)
    try:
        w.ctrl.start_cue(au)
        w.ctrl.start_cue(vi)
        assert wait_until(lambda: au.id in w.ctrl.instances and vi.id in w.ctrl.instances, 4)
        ia, iv = w.ctrl.instances[au.id], w.ctrl.instances[vi.id]
        assert wait_until(lambda: getattr(ia, "voice", None) is not None, 4)
        start_preset(ia, au, "", "Basso", 0.0, "linear")
        assert abs(float(curve_value(ia.voice.curve, 1.0, 0.0)) + 20.0) < 1e-6        # curva del preset, subito
        ia.live_edit()                                                                  # modifica nell'ispettore
        assert abs(float(curve_value(ia.voice.curve, 1.0, 0.0)) + 20.0) < 1e-6        # resta quella del preset
        ia._markers_revert("audio")
        assert abs(float(curve_value(ia.voice.curve, 1.0, 1.0))) < 1e-6                # di nuovo quella della cue
        start_preset(iv, vi, "P", "P", 0.0, "linear")
        assert abs(float(curve_value(iv.op_curve, 1.0)) - 0.2) < 1e-6
        vol = iv.voice.curve if getattr(iv, "voice", None) is not None else iv.curve
        assert abs(float(curve_value(vol, 1.0, 0.0)) + 10.0) < 1e-6
        iv._markers_revert("visual")
        assert abs(float(curve_value(iv.op_curve, 1.0)) - 1.0) < 1e-6
        # con una durata la curva sfuma da quella in uso a quella del preset (cue in pausa: avanza solo la prova)
        w.ctrl.pause_cue(au.id, True)
        run(0.1)
        start_preset(ia, au, "", "Basso", 2.0, "linear")
        assert abs(float(curve_value(ia.voice.curve, 1.0, 0.0))) < 0.5                # parte da quella della cue
        ia._curves_step(1.0)
        assert abs(float(curve_value(ia.voice.curve, 1.0, 0.0)) + 10.0) < 0.5          # a metà
        ia._curves_step(1.5)
        assert abs(float(curve_value(ia.voice.curve, 1.0, 0.0)) + 20.0) < 1e-6 and ia._curve_morph is None
    finally:
        w.ctrl.stop_all(0)
        run(0.2)
        w.show_data.dirty = False


def t_preset_live_inspector(w):
    """Cambia preset su una cue che suona: l'ispettore mostra i valori in uso (rack Effetti del preset, volume e
    matrice, fader della matrice) in sola visualizzazione; finita la cue tornano quelli salvati, modificabili."""
    import copy
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QLabel, QSlider
    from cuevivo import dsp
    from cuevivo.i18n import tr
    sh = Show()
    sh.settings["output_fullscreen"] = False
    a = tone("plive.wav", 10)
    c = Cue("audio", number="1", name="Brano", file=a)
    eq = dsp.new_fx("eq")
    c.fx = [eq]
    base = c.preset_values("audio")
    eq2 = copy.deepcopy(eq)
    eq2["on"] = False
    c.preset_dict("audio")["Piano"] = dict(base, fx=[eq2, dsp.new_fx("comp")], level_db=-12.0,
                                           matrix=[[-6.0, None], [None, -6.0]], curve=[[0.0, -6.0], [10.0, -6.0]])
    pc = Cue("preset", number="2", name="Cambia", target="1", preset_audio="Piano", fade_duration=0.0)
    sh.cues[:] = [c, pc]
    w._set_show(sh)
    w.loader.audio_now(a)
    run(0.3)
    try:
        w._select_row(0)
        ins = w.inspector
        ins.tabs.setCurrentIndex(ins._tab_keys.index("Effetti"))
        run(0.3)
        from cuevivo.ui_fx import RackEditor
        rack = ins.findChildren(RackEditor)[0]
        assert rack.list.count() == 1 and not rack.live_lab.isVisibleTo(rack)
        w.ctrl.start_cue(c)
        assert wait_until(lambda: getattr(w.ctrl.instances.get(c.id), "voice", None) is not None, 4)
        w.ctrl.start_cue(pc)
        assert wait_until(lambda: rack.list.count() == 2, 3)              # effetti del preset, dal vivo
        assert rack.live_lab.isVisibleTo(rack) and not rack._edit_btns[0].isEnabled()
        assert rack.list.item(0).checkState() == Qt.Unchecked               # EQ spento nel preset
        assert c.fx == [eq]                                                  # la cue salvata non cambia
        ins.tabs.setCurrentIndex(ins._tab_keys.index("Audio"))
        run(0.5)
        live_txt = tr("Volume in riproduzione: {0:+.1f} dB", -12.0)
        assert wait_until(lambda: any(live_txt in l.text() for l in ins.findChildren(QLabel)), 3)
        def fader():        # quello attuale (la scheda si ricostruisce: un widget vecchio può essere ancora lì)
            from shiboken6 import isValid
            fs = [f for f in ins.findChildren(QSlider, "matrix_fader") if isValid(f) and f.isVisibleTo(ins)]
            return fs[-1] if fs else None

        def fader_is(v, enabled):
            f = fader()
            return f is not None and f.value() == v and f.isEnabled() == enabled
        assert wait_until(lambda: fader_is(-60, False), 3), \
            [(f.value(), f.isEnabled()) for f in ins.findChildren(QSlider, "matrix_fader")]  # incrocio più alto
        # scheda Tempi e loop: la timeline disegna volume e curva del preset in uso (sola visualizzazione)
        ins.tabs.setCurrentIndex(ins._tab_keys.index("Tempi e loop"))
        run(0.4)
        tl = ins.timeline
        lv = tl._live()
        assert lv is not None and abs(lv["level_db"] + 12.0) < 0.01 and lv["curve"] == [[0.0, -6.0], [10.0, -6.0]]
        assert "Piano" in lv["label"]
        tl.repaint()
        assert tl.cue is c and c.curve == [] and c.level_db == 0.0           # la cue vera non cambia
        from PySide6.QtCore import QPointF
        y = tl.pt2y(-6.0)
        assert tl._hit(QPointF(tl.t2x(5.0), y)) is None                     # curve non modificabili ora
        n_pts = len(c.curve)
        tl._add_point(QPointF(tl.t2x(5.0), y))
        assert len(c.curve) == n_pts
        ins.tabs.setCurrentIndex(ins._tab_keys.index("Audio"))
        run(0.3)
        w.ctrl.stop_all(0)
        assert wait_until(lambda: c.id not in w.ctrl.instances, 3)
        assert tl._live() is None
        assert wait_until(lambda: not any(live_txt in l.text() for l in ins.findChildren(QLabel)), 3)
        assert wait_until(lambda: fader_is(0, True), 3), \
            [(f.value(), f.isEnabled()) for f in ins.findChildren(QSlider, "matrix_fader")]
        ins.tabs.setCurrentIndex(ins._tab_keys.index("Effetti"))
        run(0.4)
        rack = ins.findChildren(RackEditor)[0]
        assert rack.list.count() == 1 and rack._edit_btns[0].isEnabled() and not rack.live_lab.isVisibleTo(rack)
    finally:
        w.ctrl.stop_all(0)
        run(0.2)
        w.show_data.dirty = False


def t_preset_fx_fade(w):
    """Cambia preset con durata: i parametri degli effetti sfumano (non cambiano di colpo); acceso/spento e effetti
    aggiunti o tolti cambiano subito."""
    import copy
    from cuevivo import dsp
    from cuevivo.engine import FxMorph
    eq = dsp.new_fx("eq")
    to = copy.deepcopy(eq)
    to["bands"][1]["g"] = -12.0
    m = FxMorph([eq], [to], 2.0, "linear")
    assert m.value()[0]["bands"][1]["g"] == 0.0
    m.step(1.0)
    assert abs(m.value()[0]["bands"][1]["g"] + 6.0) < 1e-6 and not m.done
    m.step(1.0)
    assert m.done and m.value() == [to]
    comp = dsp.new_fx("comp")
    m2 = FxMorph([eq], [to, comp], 2.0, "linear")                   # effetto aggiunto: subito
    assert [f["type"] for f in m2.value()] == ["eq", "comp"]
    sh = Show()
    sh.settings["output_fullscreen"] = False
    a = tone("pfade.wav", 10)
    c = Cue("audio", number="1", name="Brano", file=a, fx=[eq])
    c.preset_dict("audio")["Scuro"] = dict(c.preset_values("audio"), fx=[to])
    pc = Cue("preset", number="2", name="Cambia", target="1", preset_audio="Scuro", fade_duration=2.0,
             fade_shape="linear")
    sh.cues[:] = [c, pc]
    w._set_show(sh)
    w.loader.audio_now(a)
    run(0.3)
    try:
        w.ctrl.start_cue(c)
        assert wait_until(lambda: getattr(w.ctrl.instances.get(c.id), "voice", None) is not None, 4)
        inst = w.ctrl.instances[c.id]
        w.ctrl.start_cue(pc)
        run(1.0)
        g = inst._fx_spec()[0]["bands"][1]["g"]
        assert -11.0 < g < -1.0, g                                     # a metà strada
        proc = next(iter(inst.voice.fx.procs.values()))
        assert -11.0 < proc.p["bands"][1]["g"] < -1.0                   # anche nel rack che suona
        assert wait_until(lambda: inst._fx_spec()[0]["bands"][1]["g"] == -12.0, 3)
        assert c.fx == [eq]
    finally:
        w.ctrl.stop_all(0)
        run(0.2)
        w.show_data.dirty = False


def t_context_ghost(w):
    """Menu contestuale «fantasma»: un menu contestuale dal mouse arrivato a un widget diverso da quello del
    tasto destro (es. la lista sotto un menu della forma d'onda appena scelto) si scarta, senza togliere la
    selezione; quello del widget premuto e quelli da tastiera passano."""
    from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
    from PySide6.QtGui import QContextMenuEvent, QMouseEvent
    from cuevivo.context_guard import install
    g = install(app)
    assert install(app) is g, "filtro installato due volte"
    vp = w.table.viewport()
    got = []
    w.table.customContextMenuRequested.disconnect(w._table_menu)     # niente menu vero (bloccherebbe)
    w.table.customContextMenuRequested.connect(got.append)
    try:
        other = w.statusBar()
        g.press = other                               # tasto destro premuto altrove (sulla forma d'onda)
        ev = QContextMenuEvent(QContextMenuEvent.Mouse, QPoint(5, 5), vp.mapToGlobal(QPoint(5, 5)))
        app.sendEvent(vp, ev)
        assert not got, "menu fantasma della lista non scartato"
        app.sendEvent(vp, QContextMenuEvent(QContextMenuEvent.Keyboard, QPoint(5, 5), vp.mapToGlobal(QPoint(5, 5))))
        assert len(got) == 1, "menu da tastiera scartato"
        pr = QMouseEvent(QEvent.MouseButtonPress, QPointF(5, 5), QPointF(vp.mapToGlobal(QPoint(5, 5))),
                         Qt.RightButton, Qt.RightButton, Qt.NoModifier)
        g.eventFilter(vp, pr)
        # coordinate locali (con Wayland le globali non valgono): il widget premuto è la lista
        assert g.press is vp or vp.isAncestorOf(g.press), g.press
        app.sendEvent(vp, QContextMenuEvent(QContextMenuEvent.Mouse, QPoint(5, 5), vp.mapToGlobal(QPoint(5, 5))))
        assert len(got) == 2, "menu del widget premuto scartato"
    finally:
        w.table.customContextMenuRequested.disconnect(got.append)
        w.table.customContextMenuRequested.connect(w._table_menu)
    # il menu della lista si apre anche se il puntatore «globale» è altrove (Wayland), e non se il destro è
    # stato premuto su un altro widget
    from PySide6.QtWidgets import QMenu
    from cuevivo.window import lists as L
    shown = []

    class FakeMenu(QMenu):
        def exec(self, *a):
            shown.append([x.text() for x in self.actions()])
    orig = L.QMenu
    L.QMenu = FakeMenu
    try:
        g.press = vp
        w._table_menu(QPoint(10, max(1, vp.height() - 5)))
        assert shown and any("Nuova cue" in t for t in shown[0]), shown
        g.press = w.statusBar()
        w._table_menu(QPoint(10, max(1, vp.height() - 5)))
        assert len(shown) == 1
    finally:
        L.QMenu = orig
        g.press = None


def t_live_network(w):
    """Ingresso video da flusso di rete (RTSP…) letto con ffmpeg: opzioni (trasporto, timeout per la versione,
    file locale in loop), cue con immagine e audio del flusso nel mixer, password mai mostrata, flusso che non
    risponde (si riprova), finestra Ingressi video (indirizzo al posto del formato, «Audio del flusso»)."""
    from PySide6.QtWidgets import QFormLayout
    from cuevivo import live_video as lv
    from cuevivo.audio_engine import LiveVoice
    from cuevivo.i18n import tr
    from cuevivo.media import FFMPEG
    from cuevivo.video_output import FrameRef
    assert any(d["id"] == lv.NET_ID for d in lv.list_devices())
    assert lv.redact_url("rtsp://admin:s3gr3ta@10.0.0.5:554/h264") == "rtsp://admin:***@10.0.0.5:554/h264"
    assert lv.redact_url("rtsp://10.0.0.5/x") == "rtsp://10.0.0.5/x"
    a7 = lv.ffmpeg_args("ffmpeg", {"url": "rtsp://cam/x", "transport": "udp"}, 4321, major=7)
    assert a7[a7.index("-rtsp_transport") + 1] == "udp" and "-timeout" in a7 and "-stimeout" not in a7
    assert "tcp://127.0.0.1:4321" in a7 and "-re" not in a7 and "nobuffer" in a7
    a4 = lv.ffmpeg_args("ffmpeg", {"url": "rtsp://cam/x", "transport": "auto"}, None, major=4)
    assert "-stimeout" in a4 and "-rtsp_transport" not in a4 and not any(x.startswith("tcp://") for x in a4)
    af = lv.ffmpeg_args("ffmpeg", {"url": "/tmp/prova.mp4"}, None, major=7)
    assert "-re" in af and af[af.index("-stream_loop") + 1] == "-1" and "-rtsp_transport" not in af
    if not FFMPEG:
        print("   (ffmpeg mancante: prova del flusso saltata)")
        return
    # --- cue su un «flusso» (file locale in loop, come una telecamera): immagine e audio del flusso
    sh = Show()
    sh.settings["output_fullscreen"] = False
    inp = lv.default_input(1, {"id": lv.NET_ID, "name": "net"})
    assert inp["audio"]["device"] == lv.STREAM_AUDIO and inp["transport"] == "tcp"
    inp["url"] = make_video("netcam.mp4", sec=3)
    sh.settings["video_inputs"] = [inp]
    c = Cue("live", number="1", name="Cam IP", live_input=inp["id"], fade_in=0.0)
    sh.cues = [c]
    w._set_show(sh)
    run(0.3)
    mgr = w.ctrl.live_inputs
    try:
        w.ctrl.start_cue(c)
        inst = w.ctrl.instances.get(c.id)
        assert inst is not None and isinstance(inst.src, lv.NetworkSource)
        assert wait_until(lambda: isinstance(inst.layer.image, FrameRef) and inst.src.stats.frames >= 10, 12), \
            (inst.src.error, list(inst.src.log)[-5:])
        assert inst.layer.image.width() == 320 and inst.src.size == (320, 240)
        assert inst.voice is not None and isinstance(inst.voice, LiveVoice)
        live = mgr.audio[inp["id"]][0]
        assert getattr(live, "stream_audio", False) and inst.src.audio_sink is live
        assert wait_until(lambda: float(np.abs(live.meter).max()) > 0.05, 5), live.meter   # sinusoide del file
        st = lv.status_text(mgr, inp["id"])
        assert tr("in onda {0}×{1}", 320, 240) in st, st
        assert wait_until(lambda: 15 < inst.src.stats.fps < 40, 4), inst.src.stats.fps      # velocità reale
        # audio dalla scheda invece che dal flusso: ffmpeg rifatto senza audio, la cue continua
        old = inst.src
        sh.settings["video_inputs"][0]["audio"] = dict(inp["audio"], device="")
        w.ctrl.sync_live_inputs()
        run(0.3)
        assert mgr.source(inp["id"]) is not None and not getattr(mgr.audio[inp["id"]][0], "stream_audio", False)
        assert mgr.source(inp["id"]).audio_sink is None and not mgr.source(inp["id"]).wants_audio()
        assert mgr.source(inp["id"]) is old                     # stessa sorgente, ffmpeg rifatto
        f0 = old.stats.frames
        assert wait_until(lambda: old.stats.frames >= f0 + 5 and old.proc is not None, 10)
        w.ctrl.stop_all(0)
        assert wait_until(lambda: inp["id"] not in mgr.sources, 5)
        # --- flusso che non risponde: errore con l'indirizzo senza password, si riprova da soli
        bad = dict(inp, url="rtsp://admin:s3gr3ta@127.0.0.1:9/stream")
        sh.settings["video_inputs"] = [bad]
        w.ctrl.sync_live_inputs()
        src = mgr.acquire(bad["id"], who="prova")
        assert wait_until(lambda: tr("riprovo tra {0:.0f} s", src.RETRY).split("{")[0] in src.error
                          or "riprovo" in src.error or "retry" in src.error.lower() or src.state == tr("interrotto"),
                          10), (src.error, list(src.log)[-5:])
        assert "s3gr3ta" not in src.error and "s3gr3ta" not in lv.status_text(mgr, bad["id"])
        dg = [d for d in lv.diagnostics(mgr) if d["name"] == bad["name"]][0]
        assert dg["url"] == "rtsp://admin:***@127.0.0.1:9/stream"
        mgr.release(bad["id"], who="prova")
        assert wait_until(lambda: bad["id"] not in mgr.sources, 5) and src.proc is None
        # --- finestra Ingressi video: indirizzo e trasporto al posto del formato
        from cuevivo.ui_live import VideoInputsDialog
        dlg = VideoInputsDialog(sh.settings["video_inputs"], w.ctrl, w, select=bad["id"])
        dlg.show()
        run(0.3)

        def row_shown(wdg):
            f = dlg.form
            for r in range(f.rowCount()):
                it = f.itemAt(r, QFormLayout.FieldRole)
                if it is not None and (it.widget() is wdg or (it.layout() is not None
                                                              and it.layout().indexOf(wdg) >= 0)):
                    return f.isRowVisible(r)
            return None
        assert row_shown(dlg.url) and row_shown(dlg.transport) and row_shown(dlg.fmt) is False
        assert dlg.a_dev.findData(lv.STREAM_AUDIO) >= 0
        assert "s3gr3ta" not in dlg.list.item(0).text() and "***" in dlg.list.item(0).text()
        dlg.url.setText("srt://10.0.0.9:9000")
        dlg._url_changed()
        assert dlg.cur["url"] == "srt://10.0.0.9:9000" and row_shown(dlg.transport) is False
        dlg.a_dev.setCurrentIndex(dlg.a_dev.findData(lv.STREAM_AUDIO))
        assert dlg.cur["audio"]["device"] == lv.STREAM_AUDIO and not dlg.a_ch.isEnabled()
        dlg.dev.setCurrentIndex(dlg.dev.findData(lv.TEST_ID))          # di nuovo una scheda: formato, niente flusso
        run(0.2)
        assert row_shown(dlg.fmt) and not row_shown(dlg.url) and dlg.a_dev.findData(lv.STREAM_AUDIO) < 0
        assert dlg.cur["audio"]["device"] == "" and not dlg.cur["audio"]["on"]
        dlg.reject()
        run(0.3)
    finally:
        w.ctrl.stop_all(0)
        mgr.close_all()
        run(0.2)
        w.show_data.dirty = False


def t_ssl_context():
    """Connessioni HTTPS (sito, aggiornamenti, GitHub): certificati anche senza certifi e con un Python che non
    vede quelli del sistema (macOS: «unable to get local issuer certificate»), verifica sempre accesa."""
    import builtins
    import ssl
    from cuevivo import repository, site_api, update_check
    for ctx in (update_check.ssl_context(), site_api._ctx(), repository._ssl_ctx()):
        assert ctx.verify_mode == ssl.CERT_REQUIRED and ctx.check_hostname
        assert ctx.cert_store_stats()["x509_ca"] > 0
    real_imp, real_ctx = builtins.__import__, ssl.create_default_context

    def no_certifi(name, *a, **k):
        if name == "certifi":
            raise ImportError(name)
        return real_imp(name, *a, **k)
    files = [p for p in update_check._CA_FILES if os.path.isfile(p)]
    try:
        builtins.__import__ = no_certifi
        ssl.create_default_context = lambda *a, **k: ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)   # vuoto
        ctx = update_check.ssl_context()
        assert ctx.verify_mode == ssl.CERT_REQUIRED
        if files:                                           # un file di sistema noto c'è: usato
            assert ctx.cert_store_stats()["x509_ca"] > 0
    finally:
        builtins.__import__, ssl.create_default_context = real_imp, real_ctx


def t_clock_cue(w):
    """Cue Orologio: digitale e analogico (la pausa non li ferma), conto alla rovescia (avviso con colore e
    lampeggio, beep, cue alla partenza / all'avviso / allo zero, fine che ferma la cue), cronometro (parziale,
    tempo massimo o senza fine), «non inviare allo schermo master» e copia sugli slave normali, ispettore,
    colori delle righe delle liste."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QColor
    from cuevivo import engine
    from cuevivo.clock_render import counter_text, fmt_hms, render_clock
    from cuevivo.i18n import tr
    from cuevivo.ui_cuelist import C_NAME, ROW_COLORS, row_color
    assert fmt_hms(65) == "01:05" and fmt_hms(3725) == "1:02:05" and fmt_hms(-3) == "−00:03"
    probe = Cue("clock", clock_mode="countdown", clock_cd_start=90.0)
    assert counter_text(probe, 89.2) == "01:30" and counter_text(probe, 0.0) == "00:00"
    img = render_clock(probe, {"text": "01:30", "color": "#ffffff", "visible": True}, 640, 360)
    cx, cy = int(640 * 0.5), int(360 * 0.5)
    assert img.pixelColor(cx, cy).alpha() > 0 and img.pixelColor(5, 5).alpha() == 0   # area sì, fuori no
    sh = Show()
    sh.settings["output_fullscreen"] = False
    dig = Cue("clock", number="1", name="Ora", clock_mode="digital", clock_fade=0.0)
    ana = Cue("clock", number="2", name="Analogico", clock_mode="analog", clock_fade=0.0)
    cd = Cue("clock", number="3", name="Countdown", clock_mode="countdown", clock_cd_start=3.0, clock_cd_warn=2.0,
             clock_end="stop", clock_fade=0.0, clock_beep_end=True, clock_blink_beep=True)
    m1 = Cue("wait", number="10", name="al via", duration=30.0, trigger="trigger")
    m2 = Cue("wait", number="11", name="avviso", duration=30.0, trigger="trigger")
    m3 = Cue("wait", number="12", name="zero", duration=30.0, trigger="trigger")
    cd.clock_cue_start, cd.clock_cue_warn, cd.clock_cue_end = "10", "11", m3.id
    tm = Cue("clock", number="4", name="Timer", clock_mode="timer", clock_tm_partial=1.0, clock_tm_max=2.0,
             clock_end="hold", clock_fade=0.0, clock_no_master=True)
    sh.cues = [dig, ana, cd, tm, m1, m2, m3]
    w._set_show(sh)
    run(0.2)
    ctrl = w.ctrl
    real_lt = engine.time.localtime
    fake = [real_lt()]
    engine.time.localtime = lambda *a: fake[0]
    try:
        # --- digitale e analogico: ora del computer, anche in pausa
        di = ctrl.start_cue(dig, cascade=False)
        ai = ctrl.start_cue(ana, cascade=False)
        assert di is not None and ai is not None and di.lay.image is not None and not di.lay.preview_only
        assert di.state()["text"] == engine.time.strftime("%H:%M:%S", fake[0])
        ctrl.pause_all()
        img0, aimg0 = di.lay.image, ai.lay.image
        fake[0] = real_lt(engine.time.mktime(fake[0]) + 61)
        run(0.3)
        assert di.lay.image is not img0 and ai.lay.image is not aimg0, "orologio fermo durante la pausa"
        ctrl.resume_all()
        ctrl.pause_cue(dig.id, True)
        fake[0] = real_lt(engine.time.mktime(fake[0]) + 61)
        img1 = di.lay.image
        run(0.3)
        assert di.lay.image is not img1
        ctrl.stop_cue(dig.id)
        ctrl.stop_cue(ana.id)
        # --- conto alla rovescia
        ci = ctrl.start_cue(cd, cascade=False)
        assert ci is not None and ci.total() == 3.0
        assert m1.id in ctrl.instances, "cue alla partenza non avviata"
        assert ci.state()["text"] == "00:03" and ci.state()["color"] == cd.clock_color
        ci.elapsed = 1.2                                     # 1,8 s allo zero: avviso
        ci.tick(ctrl.clock, 0.0)
        st = ci.state()
        assert st["color"] == cd.clock_warn_color and st["text"] == "00:02"
        assert m2.id in ctrl.instances and "warn" in ci._fired and m3.id not in ctrl.instances
        assert any("#beep" in k for k in ctrl.audio.voices), "nessun beep al lampeggio"
        ci.elapsed = 1.6
        assert ci.state()["visible"] is False                # seconda metà del secondo: spento (lampeggio)
        ci.pause(True)                                       # la pausa ferma il conto alla rovescia
        e0 = ci.elapsed
        ci.tick(ctrl.clock, 0.5)
        assert ci.elapsed == e0
        ci.pause(False)
        ci.elapsed = 3.05
        ci.tick(ctrl.clock, 0.0)
        assert m3.id in ctrl.instances and "end" in ci._fired
        assert wait_until(lambda: cd.id not in ctrl.instances, 3), "allo zero la cue non è finita"
        # --- cronometro «solo slave»: anteprima sì, uscita no; tempo massimo che resta fermo
        ti = ctrl.start_cue(tm, cascade=False)
        assert ti.lay.preview_only and ti.lay not in ctrl.comp.output_layers()
        assert ti.total() == 2.0 and ti.state()["text"] == "00:00"
        ti.elapsed = 1.3
        ti.tick(ctrl.clock, 0.0)
        assert "warn" in ti._fired and ti.state()["color"] == tm.clock_warn_color
        ti.elapsed = 5.0
        ti.tick(ctrl.clock, 0.0)
        assert ti.state()["text"] == "00:02" and tm.id in ctrl.instances    # «resta fermo»
        tm.clock_tm_max = 0.0                                # senza tempo massimo: conta fino allo stop
        ti.refresh()
        assert ti.state()["text"] == "00:05" and ti.total() is None
        info = w._mirror_clocks_info()
        assert tm.id in info and abs(info[tm.id]["e"] - 5.0) < 0.2
        # pagina web, vista «Solo orologi»: gli orologi in corso con quello che si vede in uscita
        from cuevivo.webserver import PAGE
        assert 'id="clkb"' in PAGE and "setClockMode(true)" in PAGE and 'id="clocks"' in PAGE and "orologi|clocks" in PAGE
        wc = w._web_state()["clocks"]
        assert [c["id"] for c in wc] == [tm.id] and wc[0]["text"] == "00:05" and wc[0]["mode"] == "timer"
        assert wc[0]["bg"].startswith("rgba(") and wc[0]["color"] == tm.clock_warn_color
        # dati per il calcolo sulla pagina (sincrono con l'uscita): valore all'ultimo passo del motore e regole
        import time as _tt
        assert abs(wc[0]["v"] - 5.0) < 0.2 and abs(wc[0]["t"] - _tt.time()) < 1.0 and "run" in wc[0]
        assert wc[0]["part"] == 1.0 and wc[0]["end"] == "hold" and "clockNow" in PAGE and "X-Cuevivo-Time" in PAGE
        ai2 = ctrl.start_cue(ana, cascade=False)
        wc = {c["id"]: c for c in w._web_state()["clocks"]}
        assert {"h", "m", "s"} <= set(wc[ana.id]) and "text" not in wc[ana.id]
        ctrl.stop_cue(ai2.cue.id)
        ctrl.stop_all(0)
        run(0.2)
        # --- slave normale: lo stesso orologio con il tempo del master, senza cue né beep
        for c in (m1, m2, m3):
            ctrl.stop_cue(c.id)
        tm.clock_beep_start, tm.clock_cue_start = True, "10"
        w._mirror_clocks({tm.id: {"e": 7.0, "go": False}})
        mi = ctrl.instances.get(tm.id)
        assert mi is not None and mi._mirror and m1.id not in ctrl.instances
        mi.tick(ctrl.clock, 0.5)
        assert abs(mi.elapsed - 7.0) < 1e-6 and mi.state()["text"] == "00:07"
        w._mirror_clocks({})
        assert wait_until(lambda: tm.id not in ctrl.instances, 3)
        # --- ispettore
        for mode in ("digital", "analog", "countdown", "timer"):
            cd.clock_mode = mode
            w.inspector.set_cue(cd)
            run(0.1)
            keys = w.inspector._tab_keys
            assert "Orologio" in keys, keys
        # --- preset: tutti i parametri, richiamati con Cambia preset in dissolvenza (anche il tipo)
        from cuevivo.model import PRESET_KINDS, PRESET_KINDS_FOR
        assert PRESET_KINDS_FOR["clock"] == ("clock",) and "clock_mode" in PRESET_KINDS["clock"] \
            and "clock_area" in PRESET_KINDS["clock"] and "layer" in PRESET_KINDS["clock"]
        pc = Cue("clock", number="20", name="Preset", clock_mode="digital", clock_fade=0.0,
                 clock_area=[10.0, 10.0, 20.0, 10.0], clock_color="#ffffff")
        pc.preset_dict("clock")["base"] = pc.preset_values("clock")
        pc.clock_mode, pc.clock_area, pc.clock_color, pc.clock_cd_start = "countdown", [50.0, 50.0, 40.0, 30.0], \
            "#ff0000", 60.0
        pc.preset_dict("clock")["grande"] = pc.preset_values("clock")
        assert pc.apply_preset("clock", "base") and pc.clock_mode == "digital" and pc.clock_area == [10, 10, 20, 10]
        chg = Cue("preset", number="21", name="Cambia", target="20", preset_visual="grande", fade_duration=1.0,
                  fade_shape="linear")
        sh.cues += [pc, chg]
        w.model.beginResetModel()
        w.model.endResetModel()
        pi = ctrl.start_cue(pc, cascade=False)
        ctrl.start_cue(chg, cascade=False)
        assert pi.view.clock_mode == "countdown" and pi.cue.clock_mode == "digital"     # la cue salvata resta
        assert pi.lay_a is not None and pi.lay_a.image is not None, "niente dissolvenza tra i due orologi"
        pi.tick(ctrl.clock + 0.5, 0.0)
        a = pi.view.clock_area
        assert 25 < a[0] < 35 and 25 < a[1] < 35, a                                     # a metà strada
        assert 0.4 < pi.pmorph.mix < 0.6 and abs(pi.lay.opacity + pi.lay_a.opacity - 1.0) < 0.05
        assert pi.view.clock_color not in ("#ffffff", "#ff0000")                       # colore a metà
        pi.tick(ctrl.clock + 1.1, 0.0)
        assert pi.view.clock_area == [50.0, 50.0, 40.0, 30.0] and pi.view.clock_color == "#ff0000"
        assert pi.pmorph is None and pi.lay_a is None and pi.state()["text"] == "01:00"
        chg.preset_visual, chg.fade_duration = "base", 0.0                            # subito
        ctrl.start_cue(chg, cascade=False)
        assert pi.view.clock_mode == "digital" and pi.view.clock_area == [10.0, 10.0, 20.0, 10.0] \
            and pi.lay_a is None
        ctrl.stop_cue(pc.id)
        w.inspector.set_cue(pc)
        run(0.1)
        bar = w.inspector.preset_bar
        assert bar is not None and set(bar.presets()) == {"base", "grande"}
        bar.combo.setCurrentText("grande")
        bar.apply()
        run(0.2)
        assert pc.clock_mode == "countdown" and w.inspector.cue is pc
        w.inspector.set_cue(chg)
        run(0.1)
        # --- anteprima dell'ispettore: orologio trascinato e ridimensionato con le maniglie
        from PySide6.QtCore import QPoint
        from PySide6.QtTest import QTest
        cd.clock_area = [35.0, 40.0, 30.0, 20.0]
        w.inspector.set_cue(cd)
        w.inspector.tabs.setCurrentIndex(w.inspector._tab_keys.index("Orologio"))
        run(0.2)
        pv = w.inspector.clock_preview
        pw, ph = pv.width(), pv.height()

        def at(xp, yp):
            return QPoint(int(round(pw * xp / 100)), int(round(ph * yp / 100)))
        QTest.mousePress(pv, Qt.LeftButton, Qt.NoModifier, at(50, 50))       # dentro: sposta
        QTest.mouseMove(pv, at(60, 30))
        QTest.mouseRelease(pv, Qt.LeftButton, Qt.NoModifier, at(60, 30))
        x, y, ww, hh = cd.clock_area
        assert abs(x - 45) < 1.5 and abs(y - 20) < 1.5 and ww == 30.0 and hh == 20.0, cd.clock_area
        assert w.show_data.dirty
        QTest.mousePress(pv, Qt.LeftButton, Qt.NoModifier, at(x + ww, y + hh))   # maniglia in basso a destra
        QTest.mouseMove(pv, at(95, 70))
        QTest.mouseRelease(pv, Qt.LeftButton, Qt.NoModifier, at(95, 70))
        assert abs(cd.clock_area[0] - x) < 0.01 and abs(cd.clock_area[2] - 50) < 1.5 \
            and abs(cd.clock_area[3] - 50) < 1.5, cd.clock_area
        QTest.mousePress(pv, Qt.LeftButton, Qt.NoModifier, at(x, y))              # angolo in alto a sinistra
        QTest.mouseMove(pv, at(-20, -20))                                         # fuori: resta nell'uscita
        QTest.mouseRelease(pv, Qt.LeftButton, Qt.NoModifier, at(-20, -20))
        assert cd.clock_area[0] == 0.0 and cd.clock_area[1] == 0.0, cd.clock_area
        # --- colori delle righe: attive e pronta per partire
        ctrl.stop_all(0)
        run(0.2)
        assert row_color(sh, "active").name() == ROW_COLORS["active"]
        sh.settings["list_colors"] = {"active": "#aa0000", "ready": "#0000aa"}
        ctrl.start_cue(m1, cascade=False)
        ctrl.set_playhead(sh.cues.index(m2))
        mdl = w.model
        bg = mdl.data(mdl.index(sh.cues.index(m1), C_NAME), Qt.BackgroundRole)
        assert QColor(bg).name() == "#aa0000", QColor(bg).name()
        bg = mdl.data(mdl.index(sh.cues.index(m2), C_NAME), Qt.BackgroundRole)
        assert QColor(bg).name() == "#0000aa", QColor(bg).name()
        from cuevivo.ui_dialogs import SettingsDialog
        dlg = SettingsDialog(sh.settings, lambda *a: None, w, only=("lists",))
        dlg.list_colors["wait"] = "#123456"
        res = dlg.result_settings()
        assert res["list_colors"]["wait"] == "#123456" and res["list_colors"]["active"] == "#aa0000"
        dlg.reject()
        assert tr("Orologio")
    finally:
        engine.time.localtime = real_lt
        ctrl.stop_all(0)
        run(0.2)
        w.show_data.dirty = False


def t_web_quiet():
    """Pagina web: un telefono che chiude di colpo la connessione (standby, cambio di rete) non riempie il
    terminale di tracce «Connessione interrotta dal corrispondente»."""
    import contextlib
    import io
    import socket
    import struct
    import threading
    from cuevivo.webserver import _Handler, _QuietServer
    srv = _QuietServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    err = io.StringIO()
    try:
        with contextlib.redirect_stderr(err):
            for _ in range(3):
                sk = socket.socket()
                sk.connect(srv.server_address)
                sk.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
                sk.send(b"GET /api/st")
                time.sleep(0.05)
                sk.close()                                  # chiusura brusca (RST)
            time.sleep(0.4)
    finally:
        srv.shutdown()
        srv.server_close()
    assert "Traceback" not in err.getvalue(), err.getvalue()[-500:]


def t_osc_text():
    """OSC in testo semplice via UDP (come la porta 53535 di QLab): «/go», argomenti separati da spazi con i
    tipi riconosciuti, più comandi uno per riga; i pacchetti OSC binari arrivati lì si ignorano."""
    import socket
    from cuevivo.remote import OscServer, parse_text_command
    assert parse_text_command("/go") == [("/go", [])]
    assert parse_text_command("  /cue/1/sliderLevel 0 -6.5\n") == [("/cue/1/sliderLevel", [0, -6.5])]
    assert parse_text_command('/cue/A/name "due parole" true') == [("/cue/A/name", ["due parole", True])]
    assert parse_text_command("/stop\r\n/go\nnon-comando") == [("/stop", []), ("/go", [])]
    srv = OscServer()
    got = []
    srv.message.connect(lambda a, args: got.append((a, args)))
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()
    assert srv.start_text(port) and srv.text_port == port
    try:
        tx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        tx.sendto(b"/go", ("127.0.0.1", port))
        tx.sendto(b"/cue/3/start\n/master -6", ("127.0.0.1", port))
        tx.sendto(b"/go\x00\x00\x00\x00,\x00\x00\x00", ("127.0.0.1", port))     # OSC binario: ignorato
        tx.close()
        assert wait_until(lambda: len(got) >= 3, 3), got
        run(0.3)
        assert got == [("/go", []), ("/cue/3/start", []), ("/master", [-6])], got
    finally:
        srv.stop_text()
    assert srv.text_sock is None


def t_media_diag(w):
    """Diagnostica dei file: in esecuzione (formato, codec, disco, decodifica, fps ricevuti, sincronia) e in
    memoria, senza nomi né percorsi; sincronia che recupera i piccoli scarti con la velocità e smette di
    saltare se i salti non bastano; anteprima che converte i video al più 12 volte al secondo; miniature in
    sottofondo con l'avanzamento."""
    from PySide6.QtGui import QImage, QPainter
    from cuevivo import diag_media as dm
    from cuevivo.engine import VideoInstance
    from cuevivo.i18n import tr
    from cuevivo.media import SR, THUMB_PROGRESS, make_thumbs, probe
    from cuevivo.video_output import CONVERSIONS, FrameRef, Layer, draw_layer
    path = make_video("diagclip.mp4", sec=6)
    info = probe(path)
    assert info["v_codec"] == "h264" and abs(info["fps"] - 25) < 0.01 and info["v_pix_fmt"] == "yuv420p"
    assert info["a_codec"] == "aac" and info["a_rate"] == 48000 and info["container"]
    st = dm.storage_info(path)
    assert isinstance(st, dict) and "kind" in st and TMP not in dm.storage_label(st)
    assert "H264" in dm.video_summary(info) and "25 fps" in dm.video_summary(info)
    assert dm.hw_decode_hint({"has_video": True, "v_codec": "prores", "v_pix_fmt": "yuv422p10le",
                              "width": 3840, "height": 2160, "fps": 50})
    assert "Baseline" in dm.hw_decode_hint({"has_video": True, "v_codec": "h264", "v_profile": "Baseline",
                                            "v_pix_fmt": "yuv420p", "width": 1024, "height": 576})
    assert dm.hw_decode_hint({"has_video": True, "v_codec": "h264", "v_profile": "Constrained Baseline",
                              "v_pix_fmt": "yuv420p", "width": 1024, "height": 576}) == ""
    assert dm.hw_decode_hint(info) == "", dm.hw_decode_hint(info)
    assert isinstance(dm.cpu_name(), str) and isinstance(dm.power_status(), str)
    # --- miniature: priorità bassa, avanzamento
    seen = []
    res = make_thumbs(path, info["duration"], exact=True, progress=lambda p, e, f: seen.append(f))
    assert res is not None and seen and max(seen) > 0.5 and path not in THUMB_PROGRESS
    from cuevivo.inspector.media import ThumbPie
    pie = ThumbPie()
    pie.set_state((True, 0.4))
    assert pie.isVisibleTo(pie.parentWidget() or pie) or not pie.isHidden()
    assert "40" in pie.toolTip()
    pie.set_state(None)
    assert pie.isHidden()
    # --- video in onda: diagnostica senza nomi né percorsi
    sh = Show()
    sh.settings["output_fullscreen"] = False
    c = Cue("video", number="77", name="NomeSegreto", file=path, preload=False)
    sh.cues = [c]
    w._set_show(sh)
    run(0.3)
    try:
        inst = w.ctrl.start_cue(c, cascade=False)
        assert isinstance(inst, VideoInstance)
        assert wait_until(lambda: inst.frames > 5 and inst.synced, 8)
        from cuevivo.ui_diag import DiagnosticsDialog
        d = DiagnosticsDialog(w)
        d.refresh()
        run(1.3)
        d.refresh()
        txt = d.text()
        for sec in (tr("File in esecuzione"), tr("File in memoria"), tr("Decodifica"), tr("Disco"),
                    tr("Sincronia video / audio"), tr("Fotogrammi ricevuti")):
            assert sec in txt, sec
        assert "NomeSegreto" not in txt and "diagclip" not in txt and TMP not in txt
        assert tr("{0} · cue {1}", tr("Video"), "77") in txt
        # decodifica: quota dei fotogrammi sulla scheda video su almeno 1 s, non l'ultimo fotogramma da solo
        md, dk = d._media, inst.deck
        f = dk.frames
        dk.hw_frames = 1000
        md._frames[inst.key] = (time.monotonic() - 1.5, f - 30, id(dk), None, 1000 - 27, None)
        dec = {r[0]: r[1] for r in md.running(w)[0][1]}[tr("Decodifica")]
        assert "%" in dec and tr("decodifica hardware") in dec, dec
        dk.hw_frames = 0
        md._frames[inst.key] = (time.monotonic() - 1.2, dk.frames - 25, id(dk), None, 0, None)
        # il lettore guarda il fotogramma precedente (già disegnato), non quello appena arrivato: qui senza GPU
        # si fa finta che «senza texture» sia la texture, e ogni fotogramma tranne il primo conta
        import cuevivo.video_deck as vdm
        from PySide6.QtMultimedia import QVideoFrame
        import types
        fake = types.SimpleNamespace(image=None, frames=0, hw_frames=0, owner=None, arming=False)
        old = vdm._RHI_HANDLE
        vdm._RHI_HANDLE = QVideoFrame.HandleType.NoHandle
        try:
            qi = QImage(64, 36, QImage.Format_RGB32)
            qi.fill(0)
            for _ in range(5):
                vdm.VideoDeck._frame(fake, QVideoFrame(qi))
        finally:
            vdm._RHI_HANDLE = old
        assert (fake.frames, fake.hw_frames) == (5, 4), (fake.frames, fake.hw_frames)
        # finestra compatta: entro 720 px d'altezza (pulsanti e barra del titolo compresi), le coppie legate
        # fra loro su una riga sola
        d.show()
        run(0.3)
        d.refresh()
        assert d.frameGeometry().height() <= 720 and d.height() <= 690, d.frameGeometry()
        # il testo scorre dentro la finestra invece di allungarla (quanto ne entra dipende dai caratteri del
        # sistema: su Windows senza i caratteri di Qt è più alto)
        assert d.info_scroll.widget() is d.info and d.info_scroll.widgetResizable()
        plain = d._summary(html=False).splitlines()
        assert any(tr("File") + ":" in ln and tr("Disco") + ":" in ln for ln in plain), plain
        assert any(tr("Decodifica") + ":" in ln and tr("Fotogrammi ricevuti") + ":" in ln for ln in plain), plain
        assert any(tr("Buffer") + ":" in ln and tr("Voci attive") + ":" in ln for ln in plain), plain
        if os.environ.get("CUEVIVO_DIAG_SHOT"):
            d.grab().save(os.environ["CUEVIVO_DIAG_SHOT"])
        d.close()
        # --- sincronia: scarto piccolo → velocità; grande → salto; salti inutili → si smette
        v = inst.voice
        lat = w.ctrl.audio.latency(v.out_key)

        def drift(dd):
            vpos = inst.player.position() / 1000.0
            v.pos = int((vpos - dd + lat) * SR)
        inst.sync_cool = 0.0
        inst.sync_seeks, inst.sync_seek_times, inst.sync_hold, inst.sync_giveups = 0, [], 0.0, 0
        now = w.ctrl.clock + 1.0
        drift(0.5)
        inst._sync(now)
        assert inst.sync_seeks == 0 and inst.sync_rate < 1.0, (inst.sync_seeks, inst.sync_rate)
        drift(-0.5)
        inst._sync(now)
        assert inst.sync_rate > 1.0
        drift(0.0)
        inst._sync(now)
        assert inst.sync_rate == 1.0
        for k in range(4):
            now += 1.0
            inst.sync_cool = 0.0
            drift(3.0)
            inst._sync(now)
        assert inst.sync_seeks == 3 and inst.sync_giveups == 1 and inst.sync_hold > now
        # --- anteprima: un video si converte al più 12 volte al secondo (l'uscita no)
        frame = inst.deck.image.frame
        lay = Layer("prova#diag", 0, 0, "fit", None)
        img = QImage(320, 180, QImage.Format_ARGB32_Premultiplied)
        p = QPainter(img)
        n0 = CONVERSIONS.total
        draw_layer(p, lay, FrameRef(frame), 320, 180, (1920, 1080), preview=True)
        draw_layer(p, lay, FrameRef(frame), 320, 180, (1920, 1080), preview=True)
        assert CONVERSIONS.total == n0 + 1, CONVERSIONS.total - n0
        draw_layer(p, lay, FrameRef(frame), 320, 180, (1920, 1080), preview=False)       # uscita: sempre
        assert CONVERSIONS.total == n0 + 2
        p.end()
    finally:
        w.ctrl.stop_all(0)
        run(0.3)
        w.show_data.dirty = False


def t_keepalive():
    """«Tieni sveglio»: rumore a -80 dBFS al posto del silenzio sulle uscite verso cuffie Bluetooth (anche con
    la chiavetta USB, come Jabra Link) e HDMI che si spengono col silenzio; automatico dal nome, a mano per scheda."""
    import numpy as np
    from cuevivo.audio_engine import AudioEngine, Output, keepalive_auto, KEEPALIVE_LEVEL
    assert keepalive_auto("Jabra Link 390") and keepalive_auto("AirPods Pro di Diego")
    assert keepalive_auto("WH-1000XM4") and keepalive_auto("Cuffie Bluetooth")
    assert not keepalive_auto("Scarlett 18i20 USB") and not keepalive_auto("Altoparlanti MacBook Pro")
    assert not keepalive_auto("HDA Intel PCH: HDMI 0")           # HDMI: solo a mano
    eng = AudioEngine()
    jab = Output("jab", "Jabra Link 390", 2)
    sca = Output("sca", "Scarlett 18i20 USB", 8)
    eng.outputs = {"jab": jab, "sca": sca}
    eng.set_keepalive({})
    assert jab.keepalive and not sca.keepalive

    def block(o, n=1024):
        buf = np.zeros((n, o.channels), np.float32)
        eng._mix_block(o, buf, n)
        return buf
    b = block(jab)
    pk = float(np.abs(b).max())
    assert 0 < pk <= KEEPALIVE_LEVEL * 1.01, pk
    assert float(np.abs(b).mean()) > KEEPALIVE_LEVEL * 0.2              # non pochi campioni isolati
    assert float(jab.meter.max()) == 0.0                              # il vumetro resta a zero
    assert float(np.abs(block(sca)).max()) == 0.0
    # blocchi che attraversano la fine del rumore precalcolato: nessun buco
    for _ in range(60):
        assert float(np.abs(block(jab, 997)).max()) > 0
    # a mano: spento sulla Jabra, acceso sulla Scarlett; vale subito
    eng.set_keepalive({"jab": False, "sca": True})
    assert float(np.abs(block(jab)).max()) == 0.0 and float(np.abs(block(sca)).max()) > 0
    assert [d["keepalive"] for d in eng.diagnostics()] == [False, True]


def t_video_no_audio(w):
    """Video senza traccia audio, precaricato e no: continua a scorrere (prima si fermava dopo un paio di
    fotogrammi, o non partiva)."""
    import subprocess
    from cuevivo.media import FFMPEG
    path = os.path.join(TMP, "muto.mp4")
    subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=320x240:rate=25", "-t", "4",
                    "-c:v", "libx264", "-g", "25", "-pix_fmt", "yuv420p", path], check=True, capture_output=True)
    for pre in (True, False):
        sh = Show()
        sh.settings["output_fullscreen"] = False
        c = Cue("video", number="1", file=path, preload=pre)
        sh.main.cues[:] = [c]
        w._set_show(sh)
        w._apply_settings()
        w.ctrl.set_playhead(0)
        if pre:
            pd = w.ctrl.video_decks
            assert wait_until(lambda: c.id in pd.decks and pd.decks[c.id].ready, 20)
        w.ctrl.trigger(c, cascade=False)
        inst = w.ctrl.instances[c.id]
        assert inst.aout is None                       # niente uscita audio per un file senza audio
        assert wait_until(lambda: inst.frames > 3, 10), (pre, inst.frames)
        f0 = inst.frames
        run(0.6)
        assert inst.frames > f0 + 5, (pre, f0, inst.frames)
        w.ctrl.stop_all(0)
        run(0.3)


def t_copy_tabs(w):
    """«Copia da un'altra cue…» nelle schede Audio e Video / Immagine: copia i valori di quella scheda e basta."""
    from PySide6.QtWidgets import QPushButton
    from cuevivo.model import copy_tab
    path = make_video("copia.mp4", sec=2)
    sh = Show()
    sh.settings["output_fullscreen"] = False
    a = Cue("video", number="1", name="Sorgente", file=path, level_db=-7.5, duck_db=6.0, out_trim_db=-2.0,
            video_audio="system", scale=0.5, off_x=0.2, rotation=90.0, crop_l=10, layer=3, opacity=0.6,
            fade_in=2.0)
    a.matrix = [[1.0, 0.0], [0.0, 0.5]]
    from cuevivo.masks import default_shape
    a.mask = [default_shape("ellipse")]
    a.mask_invert = True
    b = Cue("video", number="2", name="Dest", file=path)
    im = Cue("image", number="3", name="Immagine")
    au = Cue("audio", number="4", name="Solo audio")
    sh.cues = [a, b, im, au]
    w._set_show(sh)
    run(0.2)
    # funzione: solo i campi della scheda (non i fade); «Audio del video» solo tra video
    copy_tab(a, au, "audio")
    assert au.level_db == -7.5 and au.duck_db == 6.0 and au.matrix == a.matrix and au.matrix is not a.matrix
    assert au.fade_in == 0 and au.video_audio != "system"
    copy_tab(a, im, "visual")
    assert im.scale == 0.5 and im.rotation == 90.0 and im.crop_l == 10 and im.layer == 3 and im.opacity == 0.6
    assert im.mask == a.mask and im.mask is not a.mask and im.mask_invert          # anche la maschera
    im2 = Cue("image", number="5", scale=0.8)
    assert copy_tab(a, im2, "mask") == ["mask", "mask_space", "mask_invert"] and im2.mask == a.mask
    assert im2.scale == 0.8                                                          # solo la maschera
    # dall'ispettore
    ins = w.inspector
    ins.set_cue(b)
    run(0.5)
    for kind, ok in (("audio", lambda: b.level_db == -7.5 and b.video_audio == "system" and b.duck_db == 6.0),
                     ("mask", lambda: b.mask == a.mask and b.mask_invert and b.scale == 100.0),
                     ("visual", lambda: b.scale == 0.5 and b.off_x == 0.2 and b.rotation == 90.0)):
        btn = ins.findChild(QPushButton, "copy_from_" + kind)
        assert btn is not None, kind
        menu = btn.menu()
        menu.aboutToShow.emit()
        acts = [x for x in menu.actions() if x.isEnabled()]
        names = [x.text() for x in acts]
        assert any("Sorgente" in n for n in names) and not any("Dest" in n for n in names), names
        if kind == "audio":
            assert not any("Immagine" in n for n in names) and any("Solo audio" in n for n in names), names
        else:
            assert any("Immagine" in n for n in names) and not any("Solo audio" in n for n in names), names
        next(x for x in acts if "Sorgente" in x.text()).trigger()
        run(0.3)
        assert ok(), kind
        ins.set_cue(b)
        run(0.3)
    assert b.fade_in == 0 and w.show_data.dirty
    ins.set_cue(None)


def t_stop_group(w):
    """Comando Stop (con e senza fade) su un gruppo: si fermano tutte le sue cue, anche in un gruppo Sequence
    (che non resta attivo) e nei gruppi annidati; con il fade sfumano invece di tagliarsi."""
    for mode in ("sequence", "all", "loop"):
        for fade in (0.0, 1.0):
            sh = Show()
            sh.settings["output_fullscreen"] = False
            g = Cue("group", number="1", name="G", group_mode=mode)
            k1 = Cue("audio", number="1.1", name="K1", file=tone("gs1.wav", sec=8), group=g.id, loop=True)
            k2 = Cue("audio", number="1.2", name="K2", file=tone("gs2.wav", sec=8), group=g.id, loop=True)
            st = Cue("control", number="2", name="Stop", action="stop", target=g.id, stop_fade=fade)
            sh.cues = [g, k1, k2, st]
            w._set_show(sh)
            run(0.2)
            w.ctrl.trigger(g, cascade=True)
            run(0.6)
            live = [c for c in (k1, k2) if c.id in w.ctrl.instances and not w.ctrl.instances[c.id].done]
            assert live, (mode, fade)
            w.ctrl.trigger(st, cascade=False)
            if fade:
                run(0.3)
                assert any(not w.ctrl.instances[c.id].done for c in live if c.id in w.ctrl.instances), \
                    (mode, "il fade non deve tagliare")
            assert wait_until(lambda: not any(c.id in w.ctrl.instances and not w.ctrl.instances[c.id].done
                                              for c in (g, k1, k2)), fade + 3), (mode, fade)
            w.ctrl.stop_all(0)
            run(0.2)
    # il fade dello Stop vale anche per una cue del gruppo che sta già sfumando con un fade più lungo
    sh = Show()
    sh.settings["output_fullscreen"] = False
    g = Cue("group", number="1", name="G", group_mode="sequence")
    k1 = Cue("audio", number="1.1", name="K1", file=tone("gs4.wav", sec=12), group=g.id, loop=True, fade_out=8.0)
    st = Cue("control", number="2", name="Stop", action="stop", target=g.id, stop_fade=0.8)
    sh.cues = [g, k1, st]
    w._set_show(sh)
    run(0.2)
    w.ctrl.trigger(k1, cascade=False)
    run(0.4)
    w.ctrl.instances[k1.id].stop(8.0)                  # sta sfumando in 8 s
    run(0.2)
    w.ctrl.trigger(st, cascade=False)
    run(0.3)
    assert k1.id in w.ctrl.instances and not w.ctrl.instances[k1.id].done   # sfuma, non si taglia
    assert wait_until(lambda: k1.id not in w.ctrl.instances or w.ctrl.instances[k1.id].done, 2.5)
    w.ctrl.stop_all(0)
    run(0.2)
    # gruppo annidato: lo Stop del gruppo esterno ferma anche le cue di quello interno
    sh = Show()
    sh.settings["output_fullscreen"] = False
    g = Cue("group", number="1", name="Esterno", group_mode="all")
    gi = Cue("group", number="1.1", name="Interno", group_mode="all", group=g.id)
    k = Cue("audio", number="1.1.1", name="Dentro", file=tone("gs3.wav", sec=8), group=gi.id, loop=True)
    sh.cues = [g, gi, k]
    w._set_show(sh)
    run(0.2)
    assert w.ctrl.group_member_ids(g.id) == {gi.id, k.id}
    w.ctrl.trigger(k, cascade=False)
    run(0.4)
    assert k.id in w.ctrl.instances
    w.ctrl.stop_cue(g.id, 0.5)
    assert wait_until(lambda: k.id not in w.ctrl.instances or w.ctrl.instances[k.id].done, 3)
    w.ctrl.stop_all(0)
    run(0.2)


def t_control_scope(w):
    """Cue Comando con target un gruppo (non «Tutte insieme»): «Tutto il gruppo» o «Solo la cue corrente»."""
    from PySide6.QtWidgets import QComboBox
    sh = Show()
    sh.settings["output_fullscreen"] = False
    g = Cue("group", number="1", name="Seq", group_mode="sequence")
    k1 = Cue("audio", number="1.1", name="K1", file=tone("sc1.wav", sec=10), group=g.id, loop=True)
    k2 = Cue("audio", number="1.2", name="K2", file=tone("sc2.wav", sec=10), group=g.id, loop=True)
    lg = Cue("group", number="2", name="Loop", group_mode="loop")
    l1 = Cue("audio", number="2.1", name="L1", file=tone("sc3.wav", sec=10), group=lg.id)
    l2 = Cue("audio", number="2.2", name="L2", file=tone("sc4.wav", sec=10), group=lg.id)
    ag = Cue("group", number="3", name="Tutte", group_mode="all")
    a1 = Cue("audio", number="3.1", name="A1", file=tone("sc5.wav", sec=10), group=ag.id)
    cmd = Cue("control", number="9", name="Cmd", action="stop", target=g.id, target_scope="current", stop_fade=0.3)
    sh.cues = [g, k1, k2, lg, l1, l2, ag, a1, cmd]
    w._set_show(sh)
    run(0.2)
    alive = lambda c: c.id in w.ctrl.instances and not w.ctrl.instances[c.id].done

    def do(action, target, scope):
        cmd.action, cmd.target, cmd.target_scope = action, target.id, scope
        w.ctrl.trigger(cmd, cascade=False)
        run(0.1)
    # Sequence: K1 poi K2; «solo la corrente» = l'ultima partita
    w.ctrl.trigger(k1, cascade=False)
    run(0.3)
    w.ctrl.trigger(k2, cascade=False)
    run(0.3)
    do("pause", g, "current")
    assert w.ctrl.instances[k2.id].paused and not w.ctrl.instances[k1.id].paused
    do("resume", g, "current")
    assert not w.ctrl.instances[k2.id].paused
    do("stop", g, "current")
    assert wait_until(lambda: not alive(k2), 2) and alive(k1)
    # tutto il gruppo: pausa e ripresa anche delle cue di una Sequence
    do("pause", g, "group")
    assert w.ctrl.instances[k1.id].paused
    do("resume", g, "group")
    assert not w.ctrl.instances[k1.id].paused
    do("stop", g, "group")
    assert wait_until(lambda: not alive(k1), 2)
    # Loop: fermare la corrente fa passare il gruppo alla successiva
    w.ctrl.trigger(lg, cascade=True)
    assert wait_until(lambda: alive(l1) or alive(l2), 2)
    first = l1 if alive(l1) else l2
    do("stop", lg, "current")
    assert wait_until(lambda: not alive(first), 2) and alive(lg)
    assert wait_until(lambda: alive(l1 if first is l2 else l2), 3)
    do("stop", lg, "group")
    assert wait_until(lambda: not (alive(lg) or alive(l1) or alive(l2)), 2)
    # «Tutte insieme»: l'opzione non vale (si ferma tutto)
    w.ctrl.trigger(ag, cascade=True)
    assert wait_until(lambda: alive(a1), 2)
    do("stop", ag, "current")
    assert wait_until(lambda: not alive(a1), 2)
    # salvataggio e ispettore: la scelta compare solo per un gruppo non «Tutte insieme» e le azioni adatte
    assert Cue.from_dict(cmd.to_dict()).target_scope == "current"
    ins = w.inspector

    def scope_visible():
        ins.set_cue(None)
        run(0.2)
        ins.set_cue(cmd)
        run(0.3)
        cb = [x for x in ins.findChildren(QComboBox) if x.findData("current") >= 0 and x.findData("group") >= 0]
        return bool(cb) and cb[-1].isVisibleTo(ins)
    cmd.action, cmd.target = "stop", lg.id
    assert scope_visible()
    cmd.target = ag.id
    assert not scope_visible()
    cmd.action, cmd.target = "start", lg.id
    assert not scope_visible()
    cmd.target = k1.id
    cmd.action = "stop"
    assert not scope_visible()
    ins.set_cue(None)
    w.ctrl.stop_all(0)
    run(0.2)


def t_stinger_stop_current(w):
    """Stinger con POST «Stop gruppo → solo la cue corrente» assieme alla cue, con pre-wait: ferma la cue
    immagine del blocco (prima trovava come «corrente» la POST stessa e non fermava niente)."""
    from PySide6.QtGui import QColor, QImage
    img = os.path.join(TMP, "st_img.png")
    im = QImage(64, 64, QImage.Format_RGB32)
    im.fill(QColor(30, 120, 200))
    im.save(img)
    sh = Show()
    sh.settings["output_fullscreen"] = False
    g = Cue("group", number="1", name="Scena", group_mode="stinger")
    a = Cue("image", number="2", name="ImmA", file=img, group=g.id)
    b = Cue("image", number="3", name="ImmB", file=img, group=g.id)
    sh.cues = [g, a, b]
    pan = sh.add_panel("Comandi")
    stop = Cue("control", number="90", name="Ferma corrente", action="stop", target=g.id, target_scope="current",
               stop_fade=0.2, delay=1.5)
    pan.cues = [stop]
    w._set_show(sh)
    run(0.2)
    g.st_post, g.st_post_start = stop.id, "with"
    w._structure_changed()
    cues = w.show_data.cues
    assert [getattr(c, "st_role", "") or c.name for c in cues[1:]] == ["ImmA", "post", "ImmB", "post"]
    alive = lambda c: c.id in w.ctrl.instances and not w.ctrl.instances[c.id].done
    w.ctrl.set_playhead(0)
    w.go()
    assert wait_until(lambda: alive(a), 2)
    run(0.3)
    assert alive(a)                                    # pre-wait della POST non ancora finito
    assert wait_until(lambda: not alive(a), 4)         # la POST ferma l'immagine
    w.ctrl.stop_all(0)
    run(0.2)


def t_osc_fade(w):
    """Fade di un valore OSC tra due cue: da 0.8 a 0.3 in un tempo, messaggi al secondo, valore finale esatto,
    partenza da «Da» o da 0 se il valore non è noto, Stop che lo ferma dov'è, nuova cue che riparte dal valore
    intermedio, valori interi (MagicQ) senza doppioni."""
    import threading
    from pythonosc.dispatcher import Dispatcher
    from pythonosc.osc_server import ThreadingOSCUDPServer
    got = []
    disp = Dispatcher()
    disp.set_default_handler(lambda addr, *a: got.append((time.monotonic(), addr, list(a))))
    srv = ThreadingOSCUDPServer(("127.0.0.1", 0), disp)
    port = srv.server_address[1]
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    try:
        sh = Show()
        sh.settings["output_fullscreen"] = False
        sh.settings["osc_devices"] = [{"id": "mq", "name": "MagicQ", "profile": "chamsys_magicq",
                                       "host": "127.0.0.1", "port": port}]
        mk = lambda n, args, **kw: Cue("osc", number=n, osc_host="127.0.0.1", osc_port=port, osc_address="/fader1",
                                       osc_args=args, **kw)
        c1 = mk("1", "0.8")
        c2 = mk("2", "0.3", osc_fade=1.0, osc_fade_rate=20)
        c3 = mk("3", "1.0", osc_fade=1.0)
        c4 = mk("4", "0.5", osc_fade=0.5, osc_fade_from_on=True, osc_fade_from=0.0)
        new = Cue("osc", number="5", osc_host="127.0.0.1", osc_port=port, osc_address="/altro", osc_args="1.0",
                  osc_fade=0.5)
        mq = Cue("osc", number="6", osc_device="mq", osc_cmd="level", osc_params={"pb": 2, "level": 40},
                 osc_fade=0.5, osc_fade_rate=60)
        sh.cues = [c1, c2, c3, c4, new, mq]
        w._set_show(sh)
        run(0.2)
        ended = lambda c: c.id not in w.ctrl.instances or w.ctrl.instances[c.id].done
        vals = lambda addr: [round(a[0], 4) if isinstance(a[0], float) else a[0] for _t, ad, a in got if ad == addr]
        # 0.8 subito, poi 0.8 → 0.3 in 1 s, ~20 messaggi al secondo, ultimo esatto
        w.ctrl.trigger(c1, cascade=False)
        assert wait_until(lambda: vals("/fader1") == [0.8], 2), vals("/fader1")
        got.clear()
        w.ctrl.trigger(c2, cascade=False)
        assert c2.id in w.ctrl.instances and not ended(c2)      # resta attiva durante il fade
        assert wait_until(lambda: ended(c2), 3)
        run(0.1)
        v = vals("/fader1")
        assert abs(v[0] - 0.8) < 0.02 and v[-1] == 0.3, v
        # ~20 al secondo; su una macchina carica (Windows su GitHub) il timer ne manda meno: conta che il fade
        # abbia dei passi intermedi, sempre in discesa, e non più di quelli previsti
        assert all(a >= b for a, b in zip(v, v[1:])) and 4 <= len(v) <= 30, (len(v), v)
        assert any(0.32 < x < 0.78 for x in v), v
        # Stop a metà: resta dov'è (nessun altro messaggio)
        got.clear()
        w.ctrl.trigger(c3, cascade=False)
        run(0.5)
        w.ctrl.stop_cue(c3.id, 0.0)
        run(0.1)
        n = len(vals("/fader1"))
        mid = vals("/fader1")[-1]
        run(0.6)
        assert len(vals("/fader1")) == n and 0.35 < mid < 0.95, (n, mid)
        # una nuova cue sullo stesso indirizzo riparte dal valore intermedio; e la sostituisce se era in corso
        got.clear()
        w.ctrl.trigger(c3, cascade=False)
        assert wait_until(lambda: vals("/fader1"), 1)
        assert abs(vals("/fader1")[0] - mid) < 0.05, (mid, vals("/fader1")[:3])
        run(0.2)
        w.ctrl.trigger(c4, cascade=False)                        # «Da» 0: parte da 0 e ferma c3
        run(0.05)
        assert ended(c3)
        assert wait_until(lambda: ended(c4), 2)
        run(0.1)
        v = vals("/fader1")
        k = v.index(0.0)
        assert v[-1] == 0.5 and all(a <= b for a, b in zip(v[k:], v[k + 1:])), v
        # valore mai mandato: parte da 0
        got.clear()
        w.ctrl.trigger(new, cascade=False)
        assert wait_until(lambda: ended(new), 2)
        run(0.1)
        v = vals("/altro")
        assert v[0] == 0.0 and v[-1] == 1.0, v
        # MagicQ: livello intero 0 → 40, senza doppioni
        got.clear()
        w.ctrl.trigger(mq, cascade=False)
        assert wait_until(lambda: ended(mq), 2)
        run(0.1)
        v = vals("/pb/2")
        assert v[0] == 0 and v[-1] == 40 and all(isinstance(x, int) for x in v) and len(v) == len(set(v)), v
        # ispettore: righe del fade (manuale, profilo con valore che sfuma, profilo senza)
        from PySide6.QtWidgets import QLabel
        ins = w.inspector
        for cue, want in ((c2, "Argomento che sfuma"), (mq, "Messaggi al secondo")):
            ins.set_cue(cue)
            run(0.3)
            texts = [x.text() for x in ins.findChildren(QLabel)]
            assert "Tempo di fade" in texts and want in texts, (cue.number, texts)
        go = Cue("osc", number="7", osc_device="mq", osc_cmd="go", osc_params={"pb": 1})
        sh.cues.append(go)
        ins.set_cue(go)
        run(0.3)
        texts = [x.text() for x in ins.findChildren(QLabel)]
        assert any("non ha un valore che può sfumare" in t for t in texts)
        ins.set_cue(None)
        # salvataggio
        back = Cue.from_dict(c4.to_dict())
        assert back.osc_fade == 0.5 and back.osc_fade_from_on and back.osc_fade_rate == 30
    finally:
        w.ctrl.stop_all(0)
        run(0.1)
        srv.shutdown()
        srv.server_close()


def t_preview_budget():
    """Anteprime dei video: al più 12 al secondo, meno se convertire un fotogramma costa (portatile lento)."""
    from cuevivo import video_output as V
    old = V.CONVERSIONS
    try:
        V.CONVERSIONS = V._ConvStats()
        assert abs(V.preview_interval() - 1 / 12) < 1e-9
        for _ in range(5):
            V.CONVERSIONS.note(0.002)                     # computer veloce: 2 ms → 12 al secondo
        assert abs(V.preview_interval() - 1 / 12) < 1e-9
        V.CONVERSIONS = V._ConvStats()
        for _ in range(5):
            V.CONVERSIONS.note(0.016)                     # 16 ms → al più il 4 % del tempo: 2,5 al secondo
        assert abs(V.preview_interval() - 0.4) < 1e-6
    finally:
        V.CONVERSIONS = old


def t_preview_live(w):
    """Pulsante «Video in movimento» dell'anteprima: spento, i video nelle anteprime si aggiornano ogni 2 s;
    pulsante e voce di menu vanno insieme e la scelta si ricorda."""
    from cuevivo import video_output as V
    try:
        assert V.PREVIEW_LIVE and w.preview_live_btn.isChecked() and w.act_preview_live.isChecked()
        w.preview_live_btn.click()
        assert not V.PREVIEW_LIVE and V.preview_interval() == V.PREVIEW_STILL
        assert not w.act_preview_live.isChecked() and "2 s" in w.preview_live_btn.text()
        assert str(w.qs.value("preview_live")).lower() in ("false", "0")
        w.act_preview_live.trigger()
        assert V.PREVIEW_LIVE and w.preview_live_btn.isChecked() and V.preview_interval() < 1
    finally:
        w.set_preview_live(True)


def t_audio_channel_order():
    """File a 6 canali con disposizione surround 6.0: ogni traccia resta al suo posto (prima «-ac 6» la
    rimescolava in 5.1 e il canale 4 finiva nei canali 5 e 6)."""
    import subprocess
    import numpy as np
    from cuevivo.media import FFMPEG, decode_audio, decode_audio_cached
    path = os.path.join(TMP, "sei_canali_60.wav")
    ins = []
    for f in (100, 200, 300, 400, 500, 600):
        ins += ["-f", "lavfi", "-i", f"sine=f={f}:d=1:sample_rate=48000"]
    subprocess.run([FFMPEG, "-v", "error", "-y"] + ins + [
        "-filter_complex", "[0][1][2][3][4][5]join=inputs=6:channel_layout=6.0[a]", "-map", "[a]",
        "-c:a", "pcm_s16le", path], check=True, capture_output=True)
    # l'ordine vero delle tracce nel file, letto a mano: il modulo «wave» di Python prima della 3.12 non legge
    # l'intestazione WAVE_FORMAT_EXTENSIBLE (65534) che ffmpeg scrive per più di 2 canali
    import struct
    with open(path, "rb") as f:
        raw = f.read()
    pos, data = 12, b""
    while pos + 8 <= len(raw):
        cid, size = raw[pos:pos + 4], struct.unpack("<I", raw[pos + 4:pos + 8])[0]
        if cid == b"data":
            data = raw[pos + 8:pos + 8 + size]
            break
        pos += 8 + size + (size & 1)
    assert data, "data chunk"
    ref = np.frombuffer(data[:48000 * 12], dtype=np.int16).reshape(-1, 6).astype(np.float32)
    def hz(x):
        """Frequenza principale (Hz, arrotondata a 10) dalla lunghezza vera: ffmpeg di alcuni sistemi (macOS su
        GitHub) scrive un po' meno di 1 s, e la posizione nella FFT non vale più 1 Hz."""
        k = int(np.argmax(np.abs(np.fft.rfft(x))))
        return int(round(k * 48000.0 / len(x) / 10.0)) * 10
    want = [hz(ref[:, c]) for c in range(6)]
    assert sorted(want) == [100, 200, 300, 400, 500, 600], want
    for dec in (decode_audio_cached, decode_audio):
        a = np.asarray(dec(path, 48000, 6), dtype=np.float32)
        assert a.shape[1] == 6, a.shape
        peaks = [hz(a[:48000, c]) for c in range(6)]
        assert peaks == want, (dec.__name__, peaks, want)
    # senza ffmpeg: Cuevivo legge da sé anche i WAV «extensible» (6 canali, 24 bit, float), qualunque Python
    from cuevivo import media as _m
    for codec in ("pcm_s16le", "pcm_s24le", "pcm_f32le"):
        p2 = os.path.join(TMP, f"sei_{codec}.wav")
        subprocess.run([FFMPEG, "-v", "error", "-y", "-i", path, "-c:a", codec, p2], check=True, capture_output=True)
        with open(p2, "rb") as f:
            assert f.read(22)[20:22] == b"\xfe\xff", codec            # intestazione WAVE_FORMAT_EXTENSIBLE
        info = _m._probe_wav(p2)
        assert info and info["channels"] == 6 and abs(info["duration"] - len(ref) / 48000.0) < 0.01, (codec, info)
        a = _m._decode_wav(p2, 48000).astype(np.float32)
        assert a.shape == (len(ref), 6), (codec, a.shape, len(ref))
        peaks = [hz(a[:, c]) for c in range(6)]
        assert peaks == want, (codec, peaks, want)
        assert abs(float(np.abs(a).max()) / 32767 - float(np.abs(ref).max()) / 32768) < 0.01, codec


def t_audio_late_blocks():
    """Diagnostica: blocchi chiesti in ritardo dalla scheda (thread audio partito tardi), contati e misurati."""
    # orologio simulato: con sleep() veri, su una macchina carica (macOS su GitHub) anche il blocco «puntuale»
    # arrivava in ritardo di oltre 10 ms
    from types import SimpleNamespace
    from cuevivo import audio_engine as ae
    SR, blk = ae.SR, 1024
    clock = {"t": 1000.0}
    real = ae.TIMING_CLOCK
    ae.TIMING_CLOCK = lambda: clock["t"]
    try:
        o = SimpleNamespace(late=0, late_max=0.0, late_at=0.0, _cb_prev=0.0)
        ae.AudioEngine._note_timing(o, blk)               # il primo blocco: solo il riferimento
        clock["t"] += blk / SR + 0.004                    # puntuale (4 ms di scarto normale)
        ae.AudioEngine._note_timing(o, blk)
        assert o.late == 0, o.late
        clock["t"] += blk / SR + 0.12                     # 120 ms di ritardo
        ae.AudioEngine._note_timing(o, blk)
        assert o.late == 1 and abs(o.late_max - 0.12) < 1e-6 and o.late_at > 0, (o.late, o.late_max)
        clock["t"] += blk / SR                            # di nuovo puntuale: il conto non cresce
        ae.AudioEngine._note_timing(o, blk)
        assert o.late == 1, o.late
    finally:
        ae.TIMING_CLOCK = real



def t_portaudio_serial():
    """Aperture e chiusure delle schede (ingressi dei bus, ducking, uscite) non si sovrappongono mai:
    PortAudio su ALSA, con due aperture contemporanee, può chiudere il programma («assertion … nfds»)."""
    import threading as th
    import time as tm
    from cuevivo import audio_engine as ae, audio_input as ai
    state = {"now": 0, "max": 0}
    guard = th.Lock()

    def busy(sec=0.03):
        with guard:
            state["now"] += 1
            state["max"] = max(state["max"], state["now"])
        tm.sleep(sec)
        with guard:
            state["now"] -= 1

    class FakeStream:
        latency = 0.01

        def __init__(self, **kw):
            busy()

        def start(self):
            busy(0.01)

        def stop(self):
            busy(0.01)

        def close(self):
            busy(0.01)

    class FakeSd:
        InputStream = FakeStream

        @staticmethod
        def query_devices(*a, **kw):
            busy(0.005)
            d = {"name": "x", "max_input_channels": 2, "max_output_channels": 2, "hostapi": 0}
            return d if (a or kw) else [d]

        @staticmethod
        def query_hostapis():
            return [{"name": "ALSA"}]

    real = ae.sd
    ae.sd = FakeSd
    try:
        inputs = [ai.LiveInput() for _ in range(4)]
        threads = [th.Thread(target=li.open) for li in inputs]
        for x in threads:
            x.start()
        for x in threads:
            x.join(5)
        assert all(li.stream is not None for li in inputs), [li.error for li in inputs]
        for li in inputs:                       # chiusure in sottofondo mentre se ne apre un altro
            li.close()
        inputs[0].open()
        tm.sleep(0.3)
        assert state["max"] == 1, state
        # gli elenchi delle schede (finestre dei bus, ducking…) non aspettano un'apertura lenta in corso
        from cuevivo import ducking
        held = th.Event()

        def hold():
            with ae.PA_LOCK:
                held.set()
                tm.sleep(1.0)
        th.Thread(target=hold).start()
        held.wait(1)
        t0 = tm.monotonic()
        ducking.list_input_devices()
        ae.list_devices()
        assert tm.monotonic() - t0 < 0.3, tm.monotonic() - t0
    finally:
        ae.sd = real
        ai.reset_shared()



def t_input_shared_card():
    """Ingresso di un bus, un secondo bus e il ducking sulla stessa scheda: un solo flusso PortAudio (una scheda
    «hw:» si apre una volta sola), riaperto con più canali quando serve; si chiude quando nessuno la usa."""
    import numpy as _np
    from cuevivo import audio_engine as ae, audio_input as ai, ducking as dk
    opened = []

    class FakeStream:
        latency = 0.005

        def __init__(self, channels, device, callback, **kw):
            if any(o.device == device and o.open for o in opened):
                raise RuntimeError("Device unavailable [PaErrorCode -9985]")    # come ALSA con «hw:»
            self.channels, self.device, self.callback, self.open = channels, device, callback, True
            opened.append(self)

        def start(self):
            pass

        def stop(self):
            pass

        def close(self):
            self.open = False

    dev = {"id": "ALSA|Scarlett", "name": "Scarlett (hw:2,0)", "hostapi": "ALSA", "index": 7, "max_ch": 18}

    class FakeSd:
        InputStream = FakeStream

    real_sd, real_find = ae.sd, dk.find_input
    ae.sd, dk.find_input = FakeSd, lambda i: dict(dev) if i == dev["id"] else None
    try:
        a = ai.LiveInput(dev["id"], 1, 2)
        a._open_now(a._gen)
        b = ai.LiveInput(dev["id"], 5, 6)
        b._open_now(b._gen)
        d = dk.Ducker()
        d.cfg = dict(d.cfg, device=dev["id"], channel=3)
        d._gen = 1
        assert d._open_now(1), d.error
        assert a.error == "" and b.error == "" and d.stream is not None, (a.error, b.error, d.error)
        live = [o for o in opened if o.open]
        assert len(live) == 1 and live[0].channels >= 6, [(o.channels, o.open) for o in opened]
        blk = _np.zeros((256, live[0].channels), _np.float32)
        blk[:, 0], blk[:, 4], blk[:, 2] = 0.1, 0.5, 0.9
        live[0].callback(blk, 256, None, None)
        assert abs(float(a.buf[0, 0]) - 0.1) < 1e-6 and abs(float(b.buf[0, 0]) - 0.5) < 1e-6, (a.buf[:1], b.buf[:1])
        assert d.level_db > -3, d.level_db
        ai._close(a.stream)
        ai._close(b.stream)
        assert live[0].open                                     # il ducking la usa ancora
        dk._close_stream(d.stream)
        assert not any(o.open for o in opened) and dev["index"] not in ai._CARDS
    finally:
        ae.sd, dk.find_input = real_sd, real_find
        ai._CARDS.pop(dev["index"], None)



def t_busy_hidden_devices():
    """Un'uscita HDMI tenuta aperta da PulseAudio non compare affatto in PortAudio (ha solo l'uscita): Cuevivo la
    trova in /proc/asound e la mostra «occupata da …», non sceglibile; quelle aperte da Cuevivo stesso no.
    Le voci del sistema (default, pulse) vanno in cima con un nome chiaro."""
    import os as _os
    import tempfile as _tf
    from PySide6.QtWidgets import QComboBox
    from cuevivo import audio_engine as ae, ducking as dk, ui_devices as ud
    root = _tf.mkdtemp(prefix="cuestage-test-asound-")

    def pcm(card, dev, d, name, owner=None):
        base = _os.path.join(root, f"card{card}", f"pcm{dev}{d}")
        _os.makedirs(_os.path.join(base, "sub0"))
        with open(_os.path.join(base, "info"), "w") as f:
            f.write(f"card: {card}\ndevice: {dev}\nsubdevice: 0\nid: {name}\nname: {name}\n")
        with open(_os.path.join(base, "sub0", "status"), "w") as f:
            f.write("closed\n" if owner is None else f"state: RUNNING\nowner_pid   : {owner}\n")
    with open(_os.path.join(root, "cards"), "w") as f:
        f.write(" 0 [PCH            ]: HDA-Intel - HDA Intel PCH\n                      HDA Intel PCH at 0x1\n"
                " 2 [USB            ]: USB-Audio - Scarlett 18i20 USB\n                      Focusrite\n")
    pcm(0, 3, "p", "HDMI 0")
    pcm(0, 7, "p", "HDMI 1", owner=1520)              # PulseAudio
    pcm(0, 9, "p", "HDMI 3", owner=4242)              # un'altra istanza di Cuevivo (python3 -m cuevivo)
    pcm(0, 10, "p", "HDMI 4", owner=1521)             # aperta da un thread di PulseAudio
    pcm(0, 0, "c", "ALC269VB Analog", owner=777)      # aperta da un thread di Cuevivo ormai finito
    for pid, comm, cmd in ((1520, "pulseaudio", b"/usr/bin/pulseaudio\0--daemonize=no\0"),
                           (4242, "python3", b"python3\0-m\0cuevivo\0")):
        _os.makedirs(_os.path.join(root, "proc", str(pid)))
        with open(_os.path.join(root, "proc", str(pid), "comm"), "w") as f:
            f.write(comm + "\n")
        with open(_os.path.join(root, "proc", str(pid), "cmdline"), "wb") as f:
            f.write(cmd)
    _os.makedirs(_os.path.join(root, "proc", "1521"))
    with open(_os.path.join(root, "proc", "1521", "status"), "w") as f:
        f.write("Name:\tpulseaudio\nTgid:\t1520\nPid:\t1521\n")
    _os.makedirs(_os.path.join(root, "proc", str(_os.getpid()), "fd"))
    if sys.platform.startswith("linux"):              # su Windows i collegamenti simbolici chiedono permessi
        _os.symlink("/dev/snd/pcmC0D0c", _os.path.join(root, "proc", str(_os.getpid()), "fd", "17"))
    pcm(0, 8, "p", "HDMI 2", owner=_os.getpid())      # Cuevivo stesso: non è «occupata»
    pcm(2, 0, "p", "USB Audio")
    pcm(2, 0, "c", "USB Audio", owner=1)              # ingresso della Scarlett occupato da un altro

    def dv(name, out, inp=0):
        return {"name": name, "hostapi": 0, "max_output_channels": out, "max_input_channels": inp}

    class FakeSd:
        @staticmethod
        def query_hostapis():
            return [{"name": "ALSA"}]

        @staticmethod
        def query_devices(*a, **kw):
            return [dv("HDA Intel PCH: HDMI 0 (hw:0,3)", 8), dv("HDA Intel PCH: HDMI 2 (hw:0,8)", 8),
                    dv("Scarlett 18i20 USB: Audio (hw:2,0)", 20, 0), dv("pulse", 32, 32), dv("dmix", 2),
                    dv("default", 32, 32)]
    real_sd, real_root, real_proc = ae.sd, ae.ASOUND, ae.PROC
    ae.sd, ae.ASOUND, ae.PROC = FakeSd, root, _os.path.join(root, "proc")
    if not sys.platform.startswith("linux"):
        # /proc/asound c'è solo su Linux: altrove nessuna scheda «occupata», ma le voci del sistema restano in cima
        try:
            assert ae.busy_devices() == [] and ae.busy_devices("input") == []
            from cuevivo.system import IS_WIN
            if not IS_WIN:                               # Windows tiene solo WASAPI/ASIO se ci sono: qui no
                assert [d["name"] for d in ae.list_devices()[:2]] == ["default", "pulse"]
            cb = QComboBox()
            cb.addItem("progetto", "")
            ud.select(cb, "ALSA|HDA Intel PCH: HDMI 1")
            assert cb.currentData() == "ALSA|HDA Intel PCH: HDMI 1" and "HDMI 1" in cb.currentText()
            assert "output" in ae.device_report(None)
        finally:
            ae.sd, ae.ASOUND, ae.PROC = real_sd, real_root, real_proc
        return
    try:
        busy = ae.busy_devices()
        assert [(b["name"], b["hw"]) for b in busy] == [("HDA Intel PCH: HDMI 1", "hw:0,7"),
                                                       ("HDA Intel PCH: HDMI 3", "hw:0,9"),
                                                       ("HDA Intel PCH: HDMI 4", "hw:0,10")], busy
        assert busy[0]["owner"] == "pulseaudio (pid 1520)", busy[0]                 # nome del programma e pid
        assert busy[1]["owner"].startswith("Cuevivo") and "4242" in busy[1]["owner"], busy[1]
        assert busy[2]["owner"] == "pulseaudio (pid 1520)", busy[2]                 # aperta da un suo thread
        # ingresso aperto da un thread di Cuevivo già finito: è di Cuevivo (ha il file della scheda aperto)
        assert ae.alsa_pcm_state(0, 0, "c") == ("self", "Cuevivo")
        busy_in = ae.busy_devices("input")
        assert [b["hw"] for b in busy_in] == ["hw:2,0"], busy_in
        devs = ae.list_devices()
        assert [d["name"] for d in devs[:2]] == ["default", "pulse"], [d["name"] for d in devs]
        assert ae.device_label(devs[1]).startswith("Sistema"), ae.device_label(devs[1])
        ins = dk.list_input_devices()
        assert ins[0]["name"] == "default" and "ingresso" in ae.device_label(ins[0]), ins
        cb = QComboBox()
        cb.addItem("progetto", "")
        for d in devs:
            cb.addItem(ae.device_label(d), d["id"])
        ud.select(cb, "ALSA|HDA Intel PCH: HDMI 1")      # scelta salvata, ora occupata
        assert cb.currentData() == "ALSA|HDA Intel PCH: HDMI 1" and "occupata" in cb.currentText(), cb.currentText()
        cb2 = QComboBox()
        cb2.addItem("progetto", "")
        ud.select(cb2, "")
        last = next(cb2.model().item(k) for k in range(cb2.count()) if "HDMI 1" in cb2.itemText(k))
        assert "occupata da pulseaudio (pid 1520)" in last.text() and not last.isEnabled(), last.text()
        assert cb2.currentIndex() == 0
        # Diagnostica: tutte le schede con lo stato
        rep = ae.device_report(None)
        st = {r[0]: (r[3], r[4]) for r in rep["output"]}
        assert st["HDA Intel PCH: HDMI 0 (hw:0,3)  [ALSA]"] == ("libera", False), st
        assert st["HDA Intel PCH: HDMI 2 (hw:0,8)  [ALSA]"][0].startswith("in uso da"), st
        hidden = [k for k in st if "HDMI 1" in k]
        assert hidden and st[hidden[0]][1] and "occupata" in st[hidden[0]][0], st
        assert any("server audio" in v[0] for v in st.values()) and any("virtuale" in v[0] for v in st.values())
        assert any("occupata" in r[3] and "hw:2,0" in r[0] for r in rep["input"]), rep["input"]
    finally:
        ae.sd, ae.ASOUND, ae.PROC = real_sd, real_root, real_proc



def t_bus_other_card(w):
    """Cue su una scheda, bus su un'altra: la mandata arriva lo stesso (coda tra i due mixer), con il vumeter
    della sorgente; prima andava persa."""
    from cuevivo import audio_engine as ae
    from cuevivo.buses import new_bus
    from cuevivo.model import Cue, Show
    sh = Show()
    sh.settings["output_fullscreen"] = False
    c = Cue("audio", number="1", name="Voce", file=tone("altra.wav", sec=4))
    sh.cues = [c]
    w._set_show(sh)
    run(0.2)
    b = new_bus(sh, "Rev", ("reverb",))
    c.sends = [{"bus": b["id"], "db": 0.0, "pre": False}]
    sh.dirty = True
    run(0.3)
    eng = w.ctrl.audio
    other = ae.Output("ALSA|Altra scheda", "Altra scheda", 2)
    other.null = True                                   # scheda simulata: la fa girare il mixer senza scheda
    eng.outputs[other.key] = other
    rt = eng.buses[b["id"]]
    rt.key = other.key                                  # il bus suona sull'altra scheda
    try:
        w.ctrl.start_cue(c)
        assert wait_until(lambda: max(eng.bus_source_meters(b["id"]).get(c.id, [0])) > 0.01, 3), \
            eng.bus_source_meters(b["id"])
        assert wait_until(lambda: max(eng.bus_meter(b["id"])) > 0.01, 3), eng.bus_meter(b["id"])
        assert wait_until(lambda: float(other.meter.max()) > 0.001, 3), other.meter
        fifo = next(iter(rt.remote.values()))
        assert len(fifo.buf) <= ae.SendFifo.MAX
    finally:
        w.ctrl.stop_all(0)
        run(0.2)
        eng.outputs.pop(other.key, None)



def t_asio_note():
    """ASIO: un errore di apertura di una scheda ASIO dice il limite (un solo flusso) e suggerisce WASAPI; nelle
    caselle le schede ASIO hanno lo stesso suggerimento."""
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QComboBox
    from cuevivo import audio_engine as ae, ui_devices as ud
    assert ae.asio_hint({"hostapi": "ASIO"}).strip() == ae.ASIO_NOTE and "WASAPI" in ae.ASIO_NOTE
    assert ae.asio_hint({"hostapi": "Windows WASAPI"}) == "" and ae.asio_hint(None) == ""
    cb = QComboBox()
    cb.addItem("progetto", "")
    cb.addItem("RME [ASIO]", "ASIO|ASIO Fireface USB")
    cb.addItem("RME [WASAPI]", "Windows WASAPI|Fireface")
    ud.select(cb, "ASIO|ASIO Fireface USB")
    assert cb.itemData(1, Qt.ToolTipRole) == ae.ASIO_NOTE and not cb.itemData(2, Qt.ToolTipRole)
    assert cb.toolTip() == ae.ASIO_NOTE
    cb.setCurrentIndex(2)
    assert cb.toolTip() == ""



def t_asio_duplex(w):
    """ASIO (un solo flusso per programma): l'uscita su una scheda ASIO con ingressi si apre in full duplex e
    l'ingresso dei bus e il ducking sulla stessa scheda si agganciano a quel flusso. Vale anche se l'ingresso era
    già aperto da solo: si chiude e passa al flusso duplex."""
    import numpy as _np
    from cuevivo import audio_engine as ae, audio_input as ai, ducking as dk
    opened = []

    class FakeBase:
        latency = 0.01

        def start(self):
            pass

        def stop(self):
            pass

        def close(self):
            self.open = False

    def one_at_a_time():
        if any(x.open for x in opened):                  # come PortAudio con ASIO
            raise RuntimeError("Device unavailable [PaErrorCode -9985]")

    class FakeStream(FakeBase):                          # duplex
        latency = (0.004, 0.006)

        def __init__(self, channels, device, callback, **kw):
            one_at_a_time()
            self.channels, self.device, self.callback, self.open = channels, device, callback, True
            opened.append(self)

    class FakeIn(FakeBase):
        def __init__(self, channels, device, callback, **kw):
            one_at_a_time()
            self.channels, self.device, self.callback, self.open = channels, device, callback, True
            opened.append(self)

    class FakeOut(FakeIn):
        pass

    class St:
        output_underflow = False

    class FakeSd:
        Stream, InputStream, OutputStream = FakeStream, FakeIn, FakeOut

        @staticmethod
        def query_devices(i=None, **kw):
            return {"name": "Fireface", "max_input_channels": 4, "max_output_channels": 6}
    dev = {"id": "ASIO|Fireface", "name": "Fireface", "hostapi": "ASIO", "index": 5, "max_ch": 6, "virtual": False}
    eng = w.ctrl.audio
    real_sd, real_find = ae.sd, dk.find_input
    ae.sd, dk.find_input = FakeSd, lambda i: (dict(dev, max_ch=4) if i == dev["id"] else None)
    try:
        for input_first in (False, True):
            del opened[:]
            li = ai.LiveInput(dev["id"], 3, 4)
            if input_first:
                li._open_now(li._gen)
                assert li.error == "" and isinstance(opened[0], FakeIn), (li.error, opened)
            o = eng._open(dev["id"], dev)
            assert not o.null and o.duplex and isinstance(o.stream, FakeStream), (o.null, eng.messages[-1:])
            assert o.stream.channels == (4, 6), o.stream.channels
            if not input_first:
                li._open_now(li._gen)
            d = dk.Ducker()
            d.cfg = dict(d.cfg, device=dev["id"], channel=1)
            d._gen = 1
            assert d._open_now(1), d.error
            assert li.error == "" and [x for x in opened if x.open] == [o.stream], (li.error, opened)
            ind = _np.zeros((256, 4), _np.float32)
            ind[:, 2], ind[:, 0] = 0.25, 0.9
            outd = _np.zeros((256, 6), _np.float32)
            o.stream.callback(ind, outd, 256, None, St())       # un blocco della scheda
            assert abs(float(li.buf[-1, 0]) - 0.25) < 1e-6, li.buf[-1:]
            assert d.level_db > -3, d.level_db
            assert abs(ae.out_latency(o.stream) - 0.006) < 1e-9 and abs(li.in_latency - 0.004) < 1e-9
            ai._close(li.stream)
            dk._close_stream(d.stream)
            assert o.stream.open                                  # l'ingresso chiuso non chiude l'uscita
            with ae.pa_lock():
                o.stream.close()
            ai.unbind_duplex(dev["index"], o.stream)
            assert dev["index"] not in ai._CARDS
        # driver che non accetta il duplex: si apre lo stesso l'uscita, con un avviso
        del opened[:]

        def no_duplex(*a, **kw):
            raise RuntimeError("Invalid number of channels")
        FakeSd.Stream = staticmethod(no_duplex)
        o = eng._open(dev["id"], dev)
        assert not o.null and not o.duplex and isinstance(o.stream, FakeOut), (o.null, eng.messages[-2:])
        assert any("solo" in m and "Fireface" in m for m in eng.messages[-2:]), eng.messages[-2:]
        o.stream.close()
    finally:
        ae.sd, dk.find_input = real_sd, real_find
        ai._CARDS.pop(dev["index"], None)



def t_mac_delete_key(w):
    """macOS non ha il tasto Canc: «Elimina» risponde anche a ⌘⌫ (Ctrl+Backspace in Qt); altrove solo Canc."""
    from PySide6.QtGui import QAction, QKeySequence
    from cuevivo import system
    from cuevivo.i18n import tr as _tr
    a = next(x for x in w.findChildren(QAction) if x.text() == _tr("Elimina") and x.shortcuts())
    keys = [k.toString(QKeySequence.PortableText) for k in a.shortcuts()]
    assert "Del" in keys, keys
    assert ("Ctrl+Backspace" in keys) == system.IS_MAC, keys
    real = system.IS_MAC
    try:
        system.IS_MAC = True
        assert [k.toString(QKeySequence.PortableText) for k in system.delete_keys()] == ["Del", "Ctrl+Backspace"]
        system.IS_MAC = False
        assert [k.toString(QKeySequence.PortableText) for k in system.delete_keys()] == ["Del"]
    finally:
        system.IS_MAC = real
    # con ⌘⌫ attivo (come su macOS) la cue selezionata si elimina davvero
    from cuevivo.model import Cue, Show
    sh = Show()
    sh.cues = [Cue("memo", number="1", name="A"), Cue("memo", number="2", name="B")]
    w._set_show(sh)
    run(0.2)
    a.setShortcuts([QKeySequence("Delete"), QKeySequence("Ctrl+Backspace")])
    w.table.selectRow(0)
    from PySide6.QtWidgets import QApplication
    w.raise_()
    w.activateWindow()
    w.table.setFocus()
    run(0.2)
    from PySide6.QtTest import QTest
    from PySide6.QtCore import Qt
    if QApplication.activeWindow() is w:
        QTest.keyClick(w.table, Qt.Key_Backspace, Qt.ControlModifier)
    else:                                                    # finestra non attivabile qui: l'azione con quel tasto
        assert QKeySequence("Ctrl+Backspace") in a.shortcuts()
        a.trigger()
    run(0.2)
    assert [c.name for c in w.show_data.cues] == ["B"], [c.name for c in w.show_data.cues]
    a.setShortcuts(system.delete_keys())



def t_pdf_presenter_prev(w):
    """PagGiù/PagSu (e GO) sfogliano il PDF solo mentre è in riproduzione e il playhead è sulla sua riga: il
    playhead resta sul PDF mentre lo si sfoglia; dalla prima pagina PagSu va alla cue precedente, dall'ultima
    PagGiù avvia la cue seguente (il PDF non riparte). Playhead spostato altrove: i tasti vanno alle cue."""
    from cuevivo import pdf_doc
    if not pdf_doc.available():
        return
    path = make_pdf("pres.pdf", 3)
    sh = Show()
    sh.settings["output_fullscreen"] = False
    before = Cue("wait", number="1", name="Prima")
    c = Cue("pdf", number="2", name="Slide", file=path)
    c.pdf_fade = 0.0
    after = Cue("wait", number="3", name="Dopo")
    for x in (before, after):
        x.duration = 30.0
    sh.cues = [before, c, after]
    w._set_show(sh)
    run(0.2)
    ph = lambda: w.ctrl.playhead_of(w.ctrl.go_list())
    w.ctrl.set_playhead(1)
    w.input_action("go", "presenter")                                       # PagGiù: parte il PDF
    run(0.3)
    inst = w.ctrl.instances[c.id]
    assert inst.idx == 0 and ph() == 1, (inst.idx, ph())                     # il playhead resta sul PDF
    w._last_input_go = None
    w.input_action("go", "presenter")
    run(0.1)
    assert inst.idx == 1 and ph() == 1, (inst.idx, ph())
    assert w.input_action("prev", "presenter") and inst.idx == 0, inst.idx   # PagSu: pagina precedente
    assert w.input_action("prev", "presenter")                               # prima pagina: cue precedente
    assert ph() == 0 and not inst.done and inst.idx == 0, ph()
    # playhead altrove (sulla cue «Prima»): PagGiù avvia quella cue, il PDF resta alla sua pagina
    w._last_input_go = None
    w.input_action("go", "presenter")
    run(0.2)
    assert before.id in w.ctrl.instances and inst.idx == 0, (list(w.ctrl.instances), inst.idx)
    # di nuovo sul PDF: si sfoglia fino all'ultima, poi PagGiù avvia la cue seguente senza riavviare il PDF
    w.ctrl.set_playhead(1)
    for k in (1, 2):
        w._last_input_go = None
        w.input_action("go", "presenter")
        run(0.1)
        assert inst.idx == k and ph() == 1, (inst.idx, ph())
    w.text_step(1)
    run(0.1)
    w._update_standby()
    assert "Dopo" in w.standby.text(), w.standby.text()                       # all'ultima: GO = cue seguente
    assert w.input_action("prev", "presenter") and inst.idx == 1                # PagSu anche dall'ultima
    w.text_step(1)
    run(0.1)
    w._last_input_go = None
    w.input_action("go", "presenter")
    run(0.2)
    assert after.id in w.ctrl.instances and w.ctrl.instances[c.id] is inst and inst.idx == 2, \
        (list(w.ctrl.instances), inst.idx)
    w.ctrl.stop_all(0)
    run(0.3)
    w.ctrl.set_playhead(2)
    assert w.input_action("prev", "presenter") and ph() == 1                     # senza PDF in corso

def t_pdf_preview_badge(w):
    """Anteprima: con la cue PDF selezionata in riproduzione, la pagina mostrata sul totale del file (anche le
    pagine non scelte), solo nell'anteprima."""
    from cuevivo import pdf_doc
    if not pdf_doc.available():
        return
    path = make_pdf("badge.pdf", 5)
    sh = Show()
    sh.settings["output_fullscreen"] = False
    c = Cue("pdf", number="1", name="Slide", file=path)
    c.pdf_pages, c.pdf_fade = [1, 3], 0.0                      # pagine scelte: 2 e 4 di 5
    m = Cue("memo", number="2", name="Altro")
    sh.cues = [c, m]
    w._set_show(sh)
    run(0.2)
    w._select_row(0)
    assert w._preview_badge() == ""                            # non in riproduzione: niente
    w.ctrl.set_playhead(0)
    w.go()
    run(0.3)
    assert w._preview_badge() == _tr2("pag. {0} / {1}", 2, 5), w._preview_badge()
    ins = w.inspector                                          # scheda Pagine: la pagina in uscita è colorata
    ins.set_cue(None)
    ins.set_cue(c)
    ins.tabs.setCurrentIndex(ins._tab_keys.index("Pagine"))
    lit = lambda: [k for k, t in enumerate(ins.pdf_tiles) if t.styleSheet()]
    assert wait_until(lambda: lit() == [1], 2), lit()          # pagina 2 del file
    w.go()
    run(0.2)
    assert w._preview_badge() == _tr2("pag. {0} / {1}", 4, 5), w._preview_badge()
    assert wait_until(lambda: lit() == [3], 2), lit()          # pagina 4: la 2 torna normale
    w.preview.repaint()                                        # disegnata senza errori
    w._select_row(1)
    assert w._preview_badge() == ""                            # selezionata un'altra cue: niente
    w.ctrl.stop_all(0)
    run(0.2)


def _tr2(*a):
    from cuevivo.i18n import tr
    return tr(*a)



def t_empty_media_cue(w):
    """Cue con file (audio, video, immagine, PDF) creata senza file e senza domande (menu «Nuova cue senza
    file», anche nel menu della lista e nel GRID): niente finestra dei file né conferme; il file si sceglie dopo
    nell'ispettore. Anche con Annulla nella finestra dei file la cue si crea, vuota; il GO su una cue senza file
    non si blocca."""
    from PySide6.QtWidgets import QMenu
    from cuevivo.model import Show
    from cuevivo.window import editing
    sh = Show()
    sh.settings["output_fullscreen"] = False
    w._set_show(sh)
    run(0.2)
    real_dlg = editing.QFileDialog.getOpenFileNames
    opened = []

    def no_dialog(*a, **k):
        opened.append(1)
        return [], ""
    editing.QFileDialog.getOpenFileNames = staticmethod(no_dialog)
    try:
        w.add_cue("audio")                                              # finestra dei file annullata:
        assert opened == [1] and [(c.type, c.file) for c in w.show_data.cues] == [("audio", "")]   # cue vuota
        w.show_data.cues.clear()
        del opened[:]
        for t in ("audio", "video", "image", "pdf"):
            w.add_cue(t, empty=True)                                    # senza file: nessuna finestra
        assert opened == [] and [c.type for c in w.show_data.cues] == ["audio", "video", "image", "pdf"]
        assert all(c.file == "" for c in w.show_data.cues)
        m = QMenu()                                                     # menu della lista: la voce c'è
        w._new_cue_menu(m)
        sub = [a.menu() for a in m.actions() if a.menu() is not None]
        assert sub and len(sub[0].actions()) == 4, [a.text() for a in m.actions()]
        sub[0].actions()[3].trigger()                                   # «PDF» senza file
        assert opened == [] and w.show_data.cues[-1].type == "pdf" and not w.show_data.cues[-1].file
    finally:
        editing.QFileDialog.getOpenFileNames = real_dlg
    c = w.show_data.cues[0]
    w.ctrl.set_playhead(0)
    w.go()                                                              # senza file: avviso, nessun errore
    run(0.2)
    assert c.id not in w.ctrl.instances
    w._select_row(0)
    run(0.2)
    w.inspector._set_file(tone("dopo.wav", sec=1), reset=True)          # il file scelto dopo («Sfoglia…»)
    run(0.2)
    assert c.file.endswith("dopo.wav") and c.name == "dopo", (c.file, c.name)


def t_fs_blank_freeze(w):
    """Cue «Schermo intero» Blank / Togli blank (uscita nera) e Freeze / Unfreeze (immagine bloccata: le cue che
    partono dopo non si vedono sull'uscita finché non c'è Unfreeze); l'anteprima mostra le cue e lo stato."""
    from PySide6.QtGui import QImage, QPainter, QColor
    from cuevivo.video_output import render

    def solid(name, rgb):
        path = os.path.join(TMP, name)
        im = QImage(160, 90, QImage.Format_RGB32)
        im.fill(QColor(*rgb))
        im.save(path)
        return path

    def out_px():
        W, H = w.comp.out_size
        im = QImage(W, H, QImage.Format_RGB32)
        im.fill(QColor(0, 0, 0))
        p = QPainter(im)
        render(p, w.comp, W, H, output=True)
        p.end()
        return im.pixelColor(W // 2, H // 2)
    sh = Show()
    sh.settings["output_fullscreen"] = False
    red = Cue("image", number="1", name="Rosso", file=solid("fs_red.png", (220, 0, 0)))
    blue = Cue("image", number="2", name="Blu", file=solid("fs_blue.png", (0, 0, 220)))
    for c in (red, blue):
        c.fit = "fill"
    cues = {a: Cue("fullscreen", number=str(10 + k), name=a, fs_action=a)
            for k, a in enumerate(("blank", "unblank", "freeze", "unfreeze"))}
    sh.cues = [red, blue] + list(cues.values())
    w._set_show(sh)
    run(0.2)
    w.ctrl.start_cue(red, cascade=False)
    run(0.3)
    assert out_px().red() > 150
    w.ctrl.start_cue(cues["blank"], cascade=False)
    run(0.1)
    assert w.comp.output_layers() == [] and out_px().red() < 10 and w.comp.out_state() == "BLANK"
    assert w.comp.sorted_layers()                                     # sotto le cue ci sono (anteprima)
    w.ctrl.start_cue(cues["unblank"], cascade=False)
    run(0.1)
    assert out_px().red() > 150 and w.comp.out_state() == ""
    w.ctrl.start_cue(cues["freeze"], cascade=False)
    run(0.1)
    w.ctrl.start_cue(blue, cascade=False)                             # parte dopo il freeze: non si vede
    run(0.3)
    assert out_px().red() > 150 and out_px().blue() < 50, out_px().name()
    assert w.comp.out_state() == "FREEZE" and len(w.comp.output_layers()) == 1
    w.ctrl.stop_cue(red.id, 0.0)                                      # anche ciò che finisce non si vede
    run(0.2)
    assert out_px().red() > 150
    w.preview.repaint()                                               # anteprima con la scritta, senza errori
    w.ctrl.start_cue(cues["unfreeze"], cascade=False)
    run(0.1)
    assert out_px().blue() > 150 and out_px().red() < 50, out_px().name()
    w.act_blank.setChecked(True)                                      # anche a mano dal menu Uscita video
    w.act_blank.triggered.emit()
    assert w.comp.blank
    w.act_blank.setChecked(False)
    w.act_blank.triggered.emit()
    assert not w.comp.blank
    w.ctrl.stop_all(0)
    run(0.2)



def t_matrix_phase(w):
    """Matrice audio: fase invertita dei singoli canali d'ingresso (colonna «Ø»), nelle cue e nei bus; segue
    preset e «Copia da un'altra cue»; cambiata durante la riproduzione vale subito."""
    import numpy as _np
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtGui import QMouseEvent
    from cuevivo.audio_engine import build_gains, BusRuntime
    from cuevivo.model import COPY_TABS, PRESET_KINDS, copy_tab
    from cuevivo.ui_matrix import MatrixEditor
    g = build_gains(None, None, 2, 2, [1])
    assert g[0, 0] > 0.9 and g[1, 1] < -0.9 and abs(g[0, 1]) < 1e-6, g      # solo il canale 2 cambia segno
    assert (build_gains(None, None, 2, 2) >= 0).all()
    assert "phase_inv" in PRESET_KINDS["audio"] and "phase_inv" in PRESET_KINDS["bus"]
    assert "phase_inv" in COPY_TABS["audio"]["fields"]
    sh = Show()
    sh.settings["output_fullscreen"] = False
    c = Cue("audio", number="1", name="Tono", file=tone("fase.wav", sec=3))       # mono: 1 canale → 2 uscite
    d = Cue("audio", number="2", name="Altra", file=c.file)
    sh.cues = [c, d]
    w._set_show(sh)
    run(0.2)
    me = MatrixEditor(c, 1, ["M"], 2)                         # clic su «Ø» del canale
    pos = me._phase_rect(0).center()
    me.mousePressEvent(QMouseEvent(QMouseEvent.MouseButtonPress, pos, me.mapToGlobal(pos.toPoint()),
                                   Qt.LeftButton, Qt.LeftButton, Qt.NoModifier))
    assert c.phase_inv == [0], c.phase_inv
    assert me._cell_at(QPointF(pos.x(), pos.y())) is None     # la colonna «Ø» non è una cella della matrice
    me.repaint()
    w.ctrl.start_cue(c, cascade=False)
    run(0.3)
    inst = w.ctrl.instances[c.id]
    mtx = _np.asarray(inst.voice.mtx)
    assert mtx.max() <= 0 and mtx.min() < -0.5, mtx                   # verso tutte e due le uscite
    c.phase_inv = []                                          # cambiata mentre suona: subito
    inst._update_route()
    run(0.1)
    assert (_np.asarray(inst.voice.mtx) >= 0).all()
    w.ctrl.stop_all(0)
    c.phase_inv = [0]
    copy_tab(c, d, "audio")
    assert d.phase_inv == [0] and d.phase_inv is not c.phase_inv
    rt = BusRuntime({"id": "b", "fx": [], "matrix": [], "out_levels": [], "phase_inv": [0]}, None)
    assert rt.gains(2)[0, 0] < 0 < rt.gains(2)[1, 1]



def t_go_playhead_command(w):
    """GO su una cue Comando «Stop gruppo» seguita («con la precedente») da «Sposta il playhead su 6»: il gruppo si
    ferma e il playhead va sulla 6. Prima il GO lo rimetteva sulla cue seguente del gruppo (il video)."""
    from PySide6.QtGui import QImage, QColor
    img = os.path.join(TMP, "gp_img.png")
    im = QImage(64, 36, QImage.Format_RGB32)
    im.fill(QColor(0, 120, 0))
    im.save(img)
    sh = Show()
    sh.settings["output_fullscreen"] = False
    g = Cue("group", number="5", name="Gruppo")
    g.group_mode = "sequence"
    a = Cue("image", number="11", name="Immagine", file=img, group=g.id)
    stop = Cue("control", number="12", group=g.id, action="stop", target="5", target_scope="group")
    jump = Cue("control", number="13", group=g.id, action="playhead", target="6", trigger="with_prev")
    vid = Cue("wait", number="1", name="Video", group=g.id)
    vid.duration = 30.0
    six = Cue("memo", number="6", name="Sei")
    after = Cue("wait", number="7", name="Sette")
    after.duration = 30.0
    sh.cues = [g, a, stop, jump, vid, six, after]
    w._set_show(sh)
    run(0.2)
    ph = lambda: sh.cues[w.ctrl.playhead_of(w.ctrl.go_list())].number
    w.ctrl.set_playhead(0)
    w.go()                                                      # parte il gruppo: l'immagine 11
    run(0.3)
    assert a.id in w.ctrl.instances and ph() == "12", ph()
    w.go()                                                      # 12 ferma il gruppo, 13 porta il playhead sulla 6
    run(0.3)
    assert ph() == "6", ph()
    assert vid.id not in w.ctrl.instances
    assert a.id not in w.ctrl.instances or w.ctrl.instances[a.id].done
    w.ctrl.stop_all(0)
    run(0.2)
    # con una sola cue «Esci dal gruppo» al posto delle due: il gruppo si chiude e il GO continua dopo il gruppo
    ex = Cue("groupexit", number="12", group=g.id, target="5")
    sh.cues = [g, a, ex, vid, six, after]
    w._set_show(sh)
    run(0.2)
    w.ctrl.set_playhead(0)
    w.go()
    run(0.3)
    assert ph() == "12", ph()
    w.go()                                                      # esce dal gruppo: playhead sulla 7 (la 6 è un Memo)
    run(0.3)
    assert ph() == "7" and vid.id not in w.ctrl.instances, ph()
    w.go()
    run(0.2)
    assert after.id in w.ctrl.instances
    w.ctrl.stop_all(0)
    run(0.2)



def t_playhead_follows(w):
    """Pulsante «Playhead segue la selezione» (accanto a + PANEL / + GRID). Spento: il clic seleziona senza
    spostare il playhead, il doppio clic lo sposta. Acceso: il playhead segue la selezione, il doppio clic avvia
    la cue. Su «#» e «Nome» il doppio clic resta per modificarli."""
    from cuevivo.ui_cuelist import C_NAME
    sh = Show()
    sh.settings["output_fullscreen"] = False
    cs = [Cue("wait", number=str(k), name=f"C{k}") for k in (1, 2, 3)]
    for c in cs:
        c.duration = 30.0
    sh.cues = cs
    w._set_show(sh)
    run(0.2)
    fb = w.list_tabs.follow_btn
    was = fb.isChecked()
    ph = lambda: w.ctrl.playhead_of(w.ctrl.go_list())
    try:
        fb.setChecked(False)
        w.ctrl.set_playhead(0)
        w._select_row(2)
        w._table_clicked(w.model.index(2, 2))
        assert ph() == 0, ph()                                       # clic: solo selezione
        w._row_double_clicked(w.model.index(2, 2))                   # doppio clic: sposta il playhead
        assert ph() == 2 and cs[2].id not in w.ctrl.instances
        w._row_double_clicked(w.model.index(1, C_NAME))              # sul nome: si modifica, niente playhead
        assert ph() == 2
        fb.setChecked(True)
        w._select_row(0)
        w._table_clicked(w.model.index(0, 2))
        assert ph() == 0                                             # acceso: il playhead segue
        w._select_row(1)
        assert ph() == 1
        w._row_double_clicked(w.model.index(1, 2))                   # doppio clic: parte
        run(0.2)
        assert cs[1].id in w.ctrl.instances and ph() == 2, ph()
        assert w.qs.value("playhead_follows") in (True, "true")      # ricordato
    finally:
        fb.setChecked(was)
        w.ctrl.stop_all(0)
        run(0.2)



def t_in_gain(w):
    """Gain d'ingresso (clip gain) a zone: Maiusc+trascina sulla timeline seleziona, la finestra imposta guadagno,
    fade e forma (Annulla non crea la zona), il mixer lo applica al suono appena letto, la forma d'onda si vede
    corretta, doppio clic e tasto destro sulla zona, ritocchi subito mentre suona."""
    import numpy as np
    from PySide6.QtCore import QPoint, QTimer, Qt as _Qt
    from PySide6.QtTest import QTest
    from cuevivo.audio_engine import SR, Voice
    from cuevivo.media import in_gain_arrays, in_gain_at
    # curva: −6 dB pieni dentro la zona, fade a curva S, 1 fuori; zone sovrapposte si moltiplicano
    arr = in_gain_arrays([{"t0": 1.0, "t1": 3.0, "db": -6.0, "fade_in": 0.5, "fade_out": 0.0, "shape": "scurve"}])
    db = lambda t: 20 * np.log10(float(in_gain_at(arr, t)))
    assert abs(db(0.5)) < 1e-6 and abs(db(2.0) + 6) < 0.01 and -6 < db(1.25) < 0 and abs(db(3.5)) < 1e-6
    two = in_gain_arrays([{"t0": 0, "t1": 2, "db": 6}, {"t0": 1, "t1": 3, "db": 6}])
    assert abs(20 * np.log10(float(in_gain_at(two, 1.5))) - 12) < 0.01
    assert in_gain_arrays([{"t0": 1, "t1": 2, "db": 0}]) is None and in_gain_arrays([]) is None
    assert abs(20 * np.log10(float(in_gain_at(in_gain_arrays([{"t0": 0, "t1": 9, "db": 40}]), 4))) - 24) < 0.01
    # mixer: il gain si applica alla posizione del file
    data = np.full((SR * 4, 1), 0.5, np.float32)
    v = Voice(data, 0.0, 0.0, False, 0.0, 0.0, 0, 1.0, None, 0.0, 0.0)
    v.fit_matrix(1)
    v.in_gain = in_gain_arrays([{"t0": 1.0, "t1": 3.0, "db": -6.0, "fade_in": 0.0, "fade_out": 0.0}])
    v.pos = 2 * SR
    out = np.zeros((1000, 1), np.float32)
    w.audio._mix_voice(v, out, 1000, 1)
    g = float(out[500, 0]) / max(1e-9, float(w.audio.master)) / 0.5
    assert abs(20 * np.log10(g) + 6) < 0.05, g
    v.pos = int(0.5 * SR)
    out[:] = 0
    w.audio._mix_voice(v, out, 1000, 1)
    assert abs(float(out[500, 0]) / max(1e-9, float(w.audio.master)) - 0.5) < 1e-3
    # timeline: Maiusc+trascina → selezione; Invio → finestra; Annulla: nessuna zona
    sh = Show()
    sh.settings["output_fullscreen"] = False
    a = Cue("audio", number="1", name="Gain", file=tone("ingain.wav", sec=6))
    sh.cues = [a]
    w._set_show(sh)
    run(0.3)
    w._select_rows([0])
    run(0.2)
    w.inspector.tabs.setCurrentIndex(w.inspector._tab_keys.index("Tempi e loop"))
    run(0.2)
    tl = w.inspector.timeline
    assert wait_until(lambda: tl.duration > 5 and tl.peaks is not None, 5)
    tl.zoom_all()
    tl.repaint()
    y = int(tl._plot().center().y())
    x1, x3 = int(tl.t2x(1.0)), int(tl.t2x(3.0))
    QTest.mousePress(tl, _Qt.LeftButton, _Qt.ShiftModifier, QPoint(x1, y))
    QTest.mouseMove(tl, QPoint((x1 + x3) // 2, y))
    QTest.mouseMove(tl, QPoint(x3, y))
    QTest.mouseRelease(tl, _Qt.LeftButton, _Qt.ShiftModifier, QPoint(x3, y))
    assert tl.sel is not None and abs(tl.sel[0] - 1.0) < 0.05 and abs(tl.sel[1] - 3.0) < 0.05, tl.sel
    QTimer.singleShot(150, lambda: tl._gain_dlg.reject())
    tl.setFocus()
    QTest.keyClick(tl, _Qt.Key_Return)
    assert a.in_gain == [] and tl.sel is not None
    # con valori: −6 dB, fade 100/200 ms lineari (anteprima: già nella cue mentre la finestra è aperta)
    seen = []

    def fill():
        d = tl._gain_dlg
        d.db.setValue(-6.0)
        d.fi.setValue(100)
        d.fo.setValue(200)
        d.shape.setCurrentIndex(d.shape.findData("linear"))
        seen.append(len(a.in_gain) == 1 and a.in_gain[0]["db"] == -6.0)
        d.accept()
    QTimer.singleShot(150, fill)
    tl.gain_selection()
    assert seen == [True] and tl.sel is None and len(a.in_gain) == 1, (seen, a.in_gain)
    z = a.in_gain[0]
    assert z["fade_in"] == 0.1 and z["fade_out"] == 0.2 and z["shape"] == "linear" and abs(z["t0"] - 1.0) < 0.05
    tl.repaint()
    assert tl._zone_hits, "etichetta della zona non disegnata"
    assert abs(20 * np.log10(float(in_gain_at(tl._in_arrays(), 2.0))) + 6) < 0.05
    # bordi della zona trascinabili (fine da 3 a 4 s, inizio da 1 a 0,5 s), senza agganci
    tl.set_snap(False)

    def drag(x0, x1):
        QTest.mousePress(tl, _Qt.LeftButton, _Qt.NoModifier, QPoint(x0, y))
        QTest.mouseMove(tl, QPoint((x0 + x1) // 2, y))
        QTest.mouseMove(tl, QPoint(x1, y))
        QTest.mouseRelease(tl, _Qt.LeftButton, _Qt.NoModifier, QPoint(x1, y))
    assert tl._hit(QPoint(int(tl.t2x(z["t1"])), y))[0] == "zone_edge"
    drag(int(tl.t2x(z["t1"])), int(tl.t2x(4.0)))
    assert abs(z["t1"] - 4.0) < 0.05 and abs(z["t0"] - 1.0) < 0.05, z
    drag(int(tl.t2x(z["t0"])), int(tl.t2x(0.5)))
    assert abs(z["t0"] - 0.5) < 0.05 and abs(20 * np.log10(float(in_gain_at(tl._in_arrays(), 3.5))) + 6) < 0.05, z
    drag(int(tl.t2x(z["t0"])), int(tl.t2x(5.0)))                       # oltre la fine: resta prima della fine
    assert z["t0"] < z["t1"] and z["t1"] - z["t0"] >= 0.0099, z
    z["t0"], z["t1"] = 1.0, 3.0
    # anche i bordi della selezione, prima di applicarla
    tl.sel = (4.5, 5.0)
    tl.repaint()
    drag(int(tl.t2x(5.0)), int(tl.t2x(5.5)))
    assert tl.sel is not None and abs(tl.sel[0] - 4.5) < 0.05 and abs(tl.sel[1] - 5.5) < 0.05, tl.sel
    tl.sel = None
    tl.set_snap(True)
    tl.repaint()
    # doppio clic sull'etichetta: modifica (Annulla rimette i valori)
    i, box = tl._zone_hits[0]

    def change_cancel():
        tl._gain_dlg.db.setValue(3.0)
        seen.append(a.in_gain[0]["db"] == 3.0)
        tl._gain_dlg.reject()
    QTimer.singleShot(150, change_cancel)
    QTest.mouseDClick(tl, _Qt.LeftButton, _Qt.NoModifier, box.center().toPoint())
    assert seen == [True, True] and a.in_gain[0]["db"] == -6.0, (seen, a.in_gain)
    # suona: la voce ha il gain; un ritocco vale subito; eliminata la zona sparisce
    w.go()
    assert wait_until(lambda: a.id in w.ctrl.instances and w.ctrl.instances[a.id].voice is not None, 3)
    vv = w.ctrl.instances[a.id].voice
    assert vv.in_gain is not None and abs(20 * np.log10(float(in_gain_at(vv.in_gain, 2.0))) + 6) < 0.05
    a.in_gain[0]["db"] = -12.0
    w.inspector._timeline_changed()
    run(0.1)
    assert abs(20 * np.log10(float(in_gain_at(vv.in_gain, 2.0))) + 12) < 0.05
    tl.delete_zone(0)
    run(0.1)
    assert a.in_gain == [] and vv.in_gain is None
    w.ctrl.stop_all(0)
    run(0.2)
    # Esc toglie la selezione; Maiusc+clic senza trascinare = clic (sposta il cursore)
    tl.sel = (1.0, 2.0)
    QTest.keyClick(tl, _Qt.Key_Escape)
    assert tl.sel is None
    QTest.mouseClick(tl, _Qt.LeftButton, _Qt.ShiftModifier, QPoint(int(tl.t2x(4.0)), y))
    assert tl.sel is None and abs(tl.cursor_t - 4.0) < 0.05, tl.cursor_t



def t_normalize_in_gain(w):
    """Normalizza misura il suono con il gain d'ingresso; dopo Normalizza la cue ricorda com'era (norm_sig): se
    cambiano gain d'ingresso, IN/OUT o file l'inspector invita a rifare Normalizza (pulsante «Rinormalizza», che apre
    Normalizza con la cue scelta), rifatta l'invito sparisce."""
    import math as _m
    from cuevivo import loudness
    sh = Show()
    sh.settings["output_fullscreen"] = False
    a = Cue("audio", number="1", name="Gain", file=tone("ngain.wav", sec=6))     # seno 0,25 mono
    b = Cue("audio", number="2", name="Altra", file=tone("ngain2.wav", sec=6))
    sh.cues = [a, b]
    w._set_show(sh)
    run(0.2)
    base = loudness.measure_cue(a)["lufs"]
    a.in_gain = [{"t0": 0.0, "t1": 6.0, "db": -6.0, "fade_in": 0.0, "fade_out": 0.0, "shape": "linear"}]
    lo = loudness.measure_cue(a)["lufs"]
    assert abs((lo - base) + 6.0) < 0.1, (base, lo)                     # misurata col gain (e non dalla cache)
    assert not loudness.needs_renormalize(a)                             # mai normalizzata: nessun invito
    d = w.normalize_dialog()
    d.target.setValue(-14.0)
    d.set_checked([a.id])
    d.analyze()
    d.wait()
    d.apply()
    assert a.norm_sig and not loudness.needs_renormalize(a) and not b.norm_sig
    assert abs(a.out_trim_db - (-14.0 - lo)) < 0.11, (a.out_trim_db, lo)
    d.close()
    w._select_rows([0])
    run(0.2)
    btn = w.inspector.renorm_btn
    assert btn.isHidden()
    a.in_gain[0]["db"] = -3.0                                            # cambiata: invito
    w.inspector._timeline_changed()
    run(0.1)
    assert loudness.needs_renormalize(a) and not btn.isHidden()
    btn.click()
    run(0.2)
    d = w._norm_dlg
    assert d.isVisible() and [c.id for c in d.checked()] == [a.id]
    d.analyze()
    d.wait()
    d.apply()
    w.inspector.refresh_fields()
    assert not loudness.needs_renormalize(a) and btn.isHidden()
    assert abs(a.out_trim_db - (-14.0 - (lo + 3.0))) < 0.11
    a.end = 4.0                                                          # anche IN/OUT
    assert loudness.needs_renormalize(a)
    a.end = 0.0
    assert not loudness.needs_renormalize(a) and _m.isfinite(lo)
    d.close()



def t_test_signal(w):
    """Impostazioni › Audio: segnale di prova accanto alla scheda predefinita (rumore bianco/rosa/marrone,
    sinusoide 50 Hz…15 kHz, delta di Dirac) con livello e pulsante acceso/spento; suona sulla scheda scelta,
    ripetuto senza scatti, al livello scelto anche con il Master abbassato; si spegne chiudendo la finestra."""
    import numpy as np
    from cuevivo import signal_gen as sg
    from cuevivo.ui_dialogs import SettingsDialog
    ks = [k for k, _l in sg.kinds()]
    assert ks[:3] == ["white", "pink", "brown"] and ks[-1] == "dirac"
    assert [int(k.split(":")[1]) for k in ks if k.startswith("sine:")] == [50, 100, 500, 1000, 5000, 10000, 15000]
    for k in ("white", "pink", "brown"):
        x = sg.generate(k)
        assert abs(float(np.sqrt(np.mean(x ** 2))) - 1.0) < 1e-3 and abs(float(x.mean())) < 0.01, k
    # rosa e marrone: meno acuti del bianco (energia sopra 5 kHz rispetto a 100–500 Hz)
    def ratio(x):
        s = np.abs(np.fft.rfft(x)) ** 2
        f = np.fft.rfftfreq(len(x), 1 / 48000)
        return s[f > 5000].sum() / s[(f > 100) & (f < 500)].sum()
    rw, rp, rb = (ratio(sg.generate(k)) for k in ("white", "pink", "brown"))
    assert rw > rp > rb, (rw, rp, rb)
    s = sg.generate("sine:1000")
    assert abs(float(abs(s).max()) - 1.0) < 1e-3 and abs(float(s[-1]) - float(np.sin(-2 * np.pi * 1000 / 48000))) < 1e-4
    d_ = sg.generate("dirac")
    assert d_[0] == 1.0 and float(abs(d_[1:]).max()) == 0.0
    # finestra: accende, cambia livello e segnale, si spegne chiudendola
    old_master = w.audio.master
    w.audio.master = 0.5
    try:
        d = SettingsDialog(w.show_data.settings, w.learn_midi, w, only=("audio",), audio=w.audio)
        d.show()
        run(0.2)
        d.sig_kind.setCurrentIndex(d.sig_kind.findData("sine:1000"))
        d.sig_db.setValue(-20.0)
        d.sig_btn.setChecked(True)
        run(0.2)
        v = w.audio.voices.get(sg.TestSignal.KEY)
        assert v is not None and v.loop and len(v.data) == 48000
        assert abs(v.level * w.audio.master - 0.1) < 1e-4            # −20 dBFS all'uscita, Master compreso
        assert v.mtx.shape[0] == 1 and np.all(v.mtx == 1.0)             # su tutti i canali
        d.sig_db.setValue(-30.0)
        assert v.ramp is not None and abs(v.ramp[1] * w.audio.master - 10 ** (-1.5)) < 1e-4
        d.sig_kind.setCurrentIndex(d.sig_kind.findData("pink"))         # altro segnale: riparte
        run(0.2)
        v2 = w.audio.voices.get(sg.TestSignal.KEY)
        assert v2 is not v and v2 is not None and len(v2.data) == sg.NOISE_S * 48000
        d.sig_btn.setChecked(False)
        assert wait_until(lambda: sg.TestSignal.KEY not in w.audio.voices, 2)
        d.sig_btn.setChecked(True)
        run(0.1)
        assert sg.TestSignal.KEY in w.audio.voices
        d.reject()
        assert wait_until(lambda: sg.TestSignal.KEY not in w.audio.voices, 2)
        d2 = SettingsDialog(w.show_data.settings, w.learn_midi, w, only=("audio",))
        assert not d2.sig_btn.isEnabled()                               # senza motore audio: spento
        d2.reject()
    finally:
        w.audio.master = old_master



def t_marker_triggers(w):
    """Play da un marker: scorciatoia, MIDI e OSC del marker (anche /cue/<n>/marker/<nome|numero>), pulsante ▶
    e finestra dei comandi nell'elenco dei marker, cue Comando «Play» dal marker; marker senza id (show vecchi)."""
    from PySide6.QtCore import QTimer
    sh = Show()
    sh.settings["output_fullscreen"] = False
    a = Cue("audio", number="1", name="Brano", file=tone("mtrig.wav", sec=20))
    a.markers = [{"t": 2.0, "name": "Strofa"}, {"t": 12.0, "name": "Ritornello"}]      # senza id
    ctl = Cue("control", number="2", name="Al ritornello", action="start", target="1")
    sh.cues = [a, ctl]
    w._set_show(sh)
    assert wait_until(lambda: w.loader.duration(a.file) > 19, 5)
    m1, m2 = a.markers
    fm = w.ctrl.find_marker
    assert fm(a, "ritornello") is m2 and fm(a, "1") is m1 and fm(a, "2") is m2 and fm(a, "x") is None
    pos = lambda: w.ctrl.instances[a.id].position() if a.id in w.ctrl.instances else -1.0

    def stop():
        w.ctrl.stop_all(0)
        run(0.2)
    # da ferma parte dal marker; mentre suona salta
    assert w.ctrl.start_at_marker(a, "Ritornello")
    assert wait_until(lambda: 11.9 < pos() < 13.5, 3), pos()
    assert w.ctrl.start_at_marker(a, "1") and wait_until(lambda: 1.9 < pos() < 3.5, 3), pos()
    stop()
    assert not w.ctrl.start_at_marker(a, "nessuno")
    # scorciatoia del marker (con id creato al momento)
    w.set_marker_hotkey(a, m2, "Shift+F7")
    from cuevivo.markers import marker_id
    key = (a.id, "marker:" + marker_id(m2))
    assert key in w._hotkey_objs and m2["id"]
    w._hotkey_objs[key].activated.emit()
    assert wait_until(lambda: 11.9 < pos() < 13.5, 3), pos()
    stop()
    assert w._used_keys()["Shift+F7"] == (a, key[1])
    w.set_hotkey(ctl, "Shift+F7")                # la stessa a una cue: si toglie dal marker passando dal dialogo
    w._clear_key(a, key[1])
    assert m2["hotkey"] == ""
    w.set_hotkey(ctl, "")
    # MIDI e OSC del marker; OSC /cue/1/marker/<nome o numero>
    m1["midi"], m2["osc"] = "note 1 61", "/scena/2"
    w._midi_message("note 1 61")
    assert wait_until(lambda: 1.9 < pos() < 3.5, 3), pos()
    w._osc_message("/scena/2", [])
    assert wait_until(lambda: 11.9 < pos() < 13.5, 3), pos()
    w._osc_message("/cue/1/marker/1", [])
    assert wait_until(lambda: 1.9 < pos() < 3.5, 3), pos()
    w._osc_message("/cue/1/marker/Ritornello", [])
    assert wait_until(lambda: 11.9 < pos() < 13.5, 3), pos()
    stop()
    # cue Comando «Play» dal marker
    ctl.target_marker = marker_id(m2)
    w.ctrl.start_cue(ctl)
    assert wait_until(lambda: 11.9 < pos() < 13.5, 3), pos()
    stop()
    ctl.target_marker = ""
    w.ctrl.start_cue(ctl)                         # senza marker: dall'inizio
    assert wait_until(lambda: 0 <= pos() < 1.5, 3), pos()
    stop()
    # ispettore della cue Comando: riga «Dal marker» con i marker del target
    w._select_rows([1])
    run(0.2)
    ins = w.inspector
    ins.tabs.setCurrentIndex(ins._tab_keys.index("Comando") if "Comando" in ins._tab_keys else 0)
    run(0.1)
    mk = ins.control_marker_combo
    assert mk.count() == 3 and mk.itemData(2) == m2["id"], [mk.itemText(i) for i in range(mk.count())]
    mk.setCurrentIndex(2)
    assert ctl.target_marker == m2["id"]
    # elenco dei marker: ▶ e finestra dei comandi
    w._select_rows([0])
    run(0.2)
    ins.tabs.setCurrentIndex(ins._tab_keys.index("Tempi e loop"))
    run(0.2)
    mp = ins.markers_panel
    from PySide6.QtWidgets import QToolButton
    btns = {}
    for b in mp.findChildren(QToolButton):                       # i pulsanti del primo marker
        btns.setdefault(b.text(), b)
    btns["▶"].click()
    assert wait_until(lambda: 1.9 < pos() < 3.5, 3), pos()           # il primo marker
    stop()

    def fill():
        d = mp._trig_dlg
        d.midi.setText("cc 1 20")
        d.osc.setText("vai/strofa")
        d.accept()
    QTimer.singleShot(150, fill)
    btns["⌨"].click()
    assert m1["midi"] == "cc 1 20" and m1["osc"] == "/vai/strofa", m1
    QTimer.singleShot(150, lambda: mp._trig_dlg.reject())
    btns["⌨"].click()
    assert m1["osc"] == "/vai/strofa"
    stop()



def t_play_range(w):
    """Cue attive › Start at / Stop at per tutte le cue audio e video: relativi a IN e OUT, negativi dalla fine,
    in tempo o in %, accesi e spenti; Stop anche dentro un loop; «Ricomincia da qui» vince su Start; la riga
    della finestra staccata resta allineata; salvati con lo show."""
    from cuevivo.markers import play_range_point, play_range_file_times
    from cuevivo.ui_playrange import parse_range_time
    assert play_range_point(4, "s", 16) == 4 and play_range_point(-4, "s", 16) == 12
    assert play_range_point(25, "%", 16) == 4 and play_range_point(-25, "%", 16) == 12
    assert play_range_point(99, "s", 16) == 16 and play_range_point(-99, "s", 16) == 0
    assert parse_range_time("−1:02.5") == -62.5 and parse_range_time("1:00:00") == 3600
    sh = Show()
    sh.settings["output_fullscreen"] = False
    a = Cue("audio", number="1", name="Brano", file=tone("prange.wav", sec=8))
    a.start, a.end = 1.0, 7.0                                   # tratto IN–OUT di 6 s
    b = Cue("text", number="2", name="Testo")
    sh.cues = [a, b]
    w._set_show(sh)
    assert wait_until(lambda: w.loader.duration(a.file) > 7.9, 5)
    pos = lambda: w.ctrl.instances[a.id].position() if a.id in w.ctrl.instances else -1.0
    bar = w._range_bars[0]
    cb_s, sp_s, un_s = bar.parts["start"]
    cb_e, sp_e, un_e = bar.parts["stop"]
    # Start at 25 % (1,5 s dopo l'IN), Stop at −3 s (a 3 s dall'OUT: 3 s dopo l'IN)
    un_s.setCurrentIndex(un_s.findData("%"))
    sp_s.setValue(25.0)
    sp_e.setValue(-3.0)
    cb_s.setChecked(True)
    cb_e.setChecked(True)
    pr = sh.settings["play_range"]
    assert pr == {"start_on": True, "start": 25.0, "start_unit": "%", "stop_on": True, "stop": -3.0,
                  "stop_unit": "s"}, pr
    assert play_range_file_times(a, 8.0, sh.settings) == (2.5, 4.0)
    assert play_range_file_times(b, 8.0, sh.settings) == (None, None)          # niente timeline
    t0 = time.monotonic()
    w.ctrl.start_cue(a)
    run(0.15)
    el = time.monotonic() - t0                                  # (su un computer lento passa più tempo)
    assert 2.4 < pos() < 2.6 + el, (pos(), el)                  # posizione nel file: IN 1 s + 1,5 s
    assert wait_until(lambda: a.id not in w.ctrl.instances, 4), pos()        # fermata a 3 s dall'IN (4 s)
    # Stop dentro un loop: il loop resta, la cue si ferma al punto di Stop
    a.loop, a.loop_start, a.loop_end = True, 2.0, 5.0
    cb_s.setChecked(False)
    t0 = time.monotonic()
    w.ctrl.start_cue(a)
    run(0.15)
    el = time.monotonic() - t0
    assert 0.9 <= pos() < 1.1 + el, (pos(), el)                 # Start spento: dall'IN
    assert wait_until(lambda: a.id not in w.ctrl.instances, 5), pos()
    a.loop = False
    # «Ricomincia da qui» (e il play dai marker) vincono su Start
    cb_s.setChecked(True)
    cb_e.setChecked(False)
    t0 = time.monotonic()
    w.ctrl.restart_from(a, 4.0)                                 # 4 s della cue = 5 s del file
    run(0.15)
    el = time.monotonic() - t0
    assert 4.9 < pos() < 5.1 + el, (pos(), el)
    w.ctrl.stop_all(0)
    run(0.2)
    # finestra staccata: la sua riga è allineata
    w.float_active()
    run(0.2)
    assert len(w._range_bars) == 2
    b2 = w._range_bars[1]
    assert b2.parts["start"][0].isChecked() and b2.parts["start"][2].currentData() == "%"
    b2.parts["start"][0].setChecked(False)
    assert not cb_s.isChecked() and not sh.settings["play_range"]["start_on"]
    w.dock_active()
    run(0.2)
    # salvati con lo show; un altro show li riporta ai suoi
    sh.settings["play_range"]["stop_on"] = True
    p = os.path.join(TMP, "prange.cuestage")
    sh.save(p)
    w._set_show(Show())
    run(0.1)
    assert not w._range_bars[0].parts["stop"][0].isChecked()
    from cuevivo.model import Show as _S
    w._set_show(_S.load(p))
    run(0.1)
    assert w._range_bars[0].parts["stop"][0].isChecked() and w._range_bars[0].parts["stop"][1].value() == -3.0
    w._set_show(Show())
    run(0.1)
    assert not any(cb.isChecked() for cb, _s, _u in w._range_bars[0].parts.values())


def make_pdf(name, n=4):
    """PDF di prova: n pagine A4 orizzontali, ognuna di un colore diverso con il suo numero."""
    from PySide6.QtCore import QMarginsF, QRectF
    from PySide6.QtGui import QColor, QFont, QPageLayout, QPageSize, QPainter, QPdfWriter
    path = os.path.join(TMP, name)
    wr = QPdfWriter(path)
    wr.setPageLayout(QPageLayout(QPageSize(QPageSize.A4), QPageLayout.Landscape, QMarginsF(0, 0, 0, 0)))
    wr.setResolution(72)
    p = QPainter(wr)
    cols = ["#d03030", "#30a040", "#3050d0", "#d0a020", "#a030a0", "#20a0a0"]
    for i in range(n):
        if i:
            wr.newPage()
        r = QRectF(0, 0, wr.width(), wr.height())
        p.fillRect(r, QColor(cols[i % len(cols)]))
        f = QFont()
        f.setPointSize(120)
        p.setFont(f)
        p.setPen(QColor("white"))
        p.drawText(r, 0x84, str(i + 1))
    p.end()
    return path


def t_pdf_cue(w):
    """Cue PDF: pagine come un gruppo in sequenza (GO = pagina successiva, poi la cue seguente), pagine scelte anche
    singolarmente e in un ordine qualsiasi, Alt+→/← e doppio clic, crop e dimensione dell'intero file, ESC esce."""
    from cuevivo import pdf_doc
    if not pdf_doc.available():
        return
    path = make_pdf("prova.pdf", 4)
    assert pdf_doc.page_count(path) == 4
    assert pdf_doc.parse_pages("1-2, 4", 4) == [0, 1, 3] and pdf_doc.parse_pages("3-", 4) == [2, 3]
    assert pdf_doc.parse_pages("4-2", 4) == [3, 2, 1] and pdf_doc.format_pages([0, 1, 3]) == "1-2, 4"
    img = pdf_doc.render(path, 2, 400, 400)
    assert img.width() == 400 and img.height() < 400                      # A4 orizzontale
    assert img.pixelColor(10, 10).blue() > 150                            # pagina 3 blu
    sh = Show()
    sh.settings["output_fullscreen"] = False
    c = Cue("pdf", number="1", name="Slide", file=path)
    nxt = Cue("memo", number="2", name="Dopo")
    after = Cue("wait", number="3", name="Attesa")
    after.duration = 0.2
    sh.cues = [c, nxt, after]
    w._set_show(sh)
    run(0.2)
    from cuevivo.model import type_for_file
    assert type_for_file(path) == "pdf" and c.is_visual()
    c.pdf_pages = [0, 2, 3]                                                # pagine scelte: 1, 3, 4
    c.pdf_fade = 0.0
    c.crop_l, c.scale = 50, 80.0                                           # crop e dimensione dell'intero file
    w.ctrl.set_playhead(0)
    w.go()
    run(0.3)
    inst = w.ctrl.instances[c.id]
    assert inst.pages == [0, 2, 3] and inst.idx == 0
    lay = inst.layers[-1][0]
    assert lay.cue is inst.view and inst.view.crop_l == 50 and inst.view.scale == 80.0
    col = lambda: inst.layers[-1][0].image.pixelColor(20, 20)
    assert col().red() > 150 and col().blue() < 100                       # pagina 1 rossa
    assert "pagina 3 di 3" in w.standby.text() or "3" in w.standby.text()
    w.go()                                                                 # GO = pagina successiva
    run(0.2)
    assert inst.idx == 1 and col().blue() > 150                            # pagina 3 blu
    w.text_step(-1)                                                        # Alt+←
    run(0.1)
    assert inst.idx == 0
    w.text_step(1)
    w.go()
    run(0.2)
    assert inst.idx == 2 and not inst.captures_go                          # ultima pagina: il GO va avanti
    w.go()
    run(0.3)
    assert w.ctrl.instances.get(after.id) is not None or w.ctrl.playhead == 3   # GO alla cue seguente (memo saltata)
    assert not inst.done and inst.idx == 2                                 # l'ultima pagina resta
    # inspector: scheda Pagine, doppio clic su una pagina = vai a quella
    ins = w.inspector
    ins.set_cue(None)
    ins.set_cue(c)
    ins.tabs.setCurrentIndex(ins._tab_keys.index("Pagine"))
    run(0.2)
    assert ins.pdf_list.count() == 4
    # miniature disegnate in un thread: arrivano dopo, una per pagina, e restano in cache
    sink = ins.pdf_thumbs
    assert wait_until(lambda: all(sink.done), 5), sink.done
    pm = sink.pics[0].pixmap()
    assert not pm.isNull() and pm.toImage().pixelColor(pm.width() // 2, 5).red() > 150      # pagina 1 rossa
    assert pm.width() <= 90 and pm.height() <= 120
    before = pdf_doc.THUMBS.rendered
    ins.set_cue(None)
    ins.set_cue(c)
    ins.tabs.setCurrentIndex(ins._tab_keys.index("Pagine"))
    assert not any(ins.pdf_thumbs.done)                                    # l'apertura non aspetta le miniature
    run(0.05)
    assert all(ins.pdf_thumbs.done) and pdf_doc.THUMBS.rendered == before                  # dalla cache
    # PDF lungo: la scheda si apre subito, le miniature arrivano dopo; scorrendo in fondo vengono prima quelle
    long_pdf = make_pdf("lungo.pdf", 60)
    lc = Cue("pdf", number="9", name="Lungo", file=long_pdf)
    t0 = time.perf_counter()
    ins.set_cue(lc)
    ins.tabs.setCurrentIndex(ins._tab_keys.index("Pagine"))
    opened = time.perf_counter() - t0
    ls = ins.pdf_thumbs
    assert sum(ls.done) < 60, sum(ls.done)
    ins.pdf_list.scrollToBottom()
    run(0.25)
    assert wait_until(lambda: ls.done[59], 5)
    assert wait_until(lambda: all(ls.done), 20), sum(ls.done)
    assert opened < 2.0, opened
    ins.set_cue(c)
    ins.tabs.setCurrentIndex(ins._tab_keys.index("Pagine"))
    run(0.05)
    ins.pdf_list.itemDoubleClicked.emit(ins.pdf_list.item(2))
    run(0.1)
    assert inst.idx == 1
    ins.pdf_pages_edit.setText("4, 2")                                     # ordine qualsiasi
    ins.pdf_pages_edit.editingFinished.emit()
    run(0.1)
    assert c.pdf_pages == [3, 1] and inst.pages == [3, 1]
    # caselle delle singole pagine: rispecchiano la scelta, aggiungono e tolgono (l'ordine scritto resta)
    cbs = ins.pdf_checks
    assert len(cbs) == 4 and [cb.isChecked() for cb in cbs] == [False, True, False, True]
    assert cbs[0].text() == "1" and cbs[0].isVisibleTo(ins.pdf_list)
    cbs[0].click()
    run(0.1)
    assert c.pdf_pages == [3, 1, 0] and inst.pages == [3, 1, 0] and ins.pdf_pages_edit.text() == "4, 2, 1"
    cbs[3].click()
    run(0.1)
    assert c.pdf_pages == [1, 0] and not cbs[3].isChecked()
    cbs[1].click()
    cbs[0].click()                                                         # nessuna spunta = tutte
    run(0.1)
    assert c.pdf_pages == [] and inst.pages == [0, 1, 2, 3]
    cbs[2].click()
    cbs[0].click()
    run(0.1)
    assert c.pdf_pages == [0, 2], c.pdf_pages                              # in ordine
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    tile = ins.pdf_list.itemWidget(ins.pdf_list.item(2))                   # doppio clic sulla miniatura
    QTest.mouseDClick(tile, Qt.LeftButton, Qt.NoModifier, tile.rect().center())
    run(0.1)
    assert inst.pages == [0, 2] and inst.idx == 1, (inst.pages, inst.idx)
    c.pdf_pages = [3, 1]
    w.ctrl.stop_all(0)
    run(0.2)
    # «Ferma il PDF quando il GO passa alla cue successiva»
    c.pdf_pages, c.pdf_stop_next, c.fade_out = [0, 1], True, 0.0
    w.ctrl.set_playhead(0)
    w.go()
    run(0.2)
    w.go()                                                                 # pagina 2 (ultima): il PDF resta
    run(0.2)
    pi = w.ctrl.instances[c.id]
    assert pi.idx == 1 and not pi.done
    w.go()                                                                 # il GO va avanti: il PDF si ferma
    run(0.3)
    assert c.id not in w.ctrl.instances or w.ctrl.instances[c.id].done
    c.pdf_stop_next = False
    w.ctrl.stop_all(0)
    run(0.2)
    # ESC esce dal PDF mentre usa il GO
    c.pdf_pages = []
    w.ctrl.set_playhead(0)
    w.go()
    run(0.2)
    assert w.ctrl.instances[c.id].pages == [0, 1, 2, 3]
    assert w.ctrl.exit_captured_groups()
    run(0.3)
    assert c.id not in w.ctrl.instances or w.ctrl.instances[c.id].done or w.ctrl.instances[c.id].user_stopped
    w.ctrl.stop_all(0)
    run(0.2)


def t_memo_skip(w):
    """Le cue Memo sono solo note: il GO le salta (playhead e avvio) come le «Solo trigger»."""
    sh = Show()
    sh.settings["output_fullscreen"] = False
    a = Cue("audio", number="1", name="A", file=tone("memo_a.wav", sec=3))
    m = Cue("memo", number="2", name="Nota")
    b = Cue("audio", number="3", name="B", file=tone("memo_b.wav", sec=3))
    m2 = Cue("memo", number="4", name="Nota 2")
    sh.cues = [m2, a, m, b]
    w._set_show(sh)
    w.ctrl.set_playhead(0)
    w.go()                                                  # playhead sul Memo: parte A
    run(0.2)
    assert a.id in w.ctrl.instances and m2.id not in w.ctrl.instances
    assert w.ctrl.playhead == 3, w.ctrl.playhead            # dopo A il playhead salta il Memo e va su B
    w.go()
    run(0.2)
    assert b.id in w.ctrl.instances and m.id not in w.ctrl.instances
    w.ctrl.stop_all(0)
    run(0.2)
    w.show_data.dirty = False


def t_osc_profile():
    from cuevivo.osc_profiles import render
    assert render("chamsys_magicq", "go", {"pb": 3}) == ("/pb/3/go", "1")
    assert render("chamsys_magicq", "goto", {"pb": 2, "cue": 12.5}) == ("/pb/2/12.5", "1")


def t_alsa_parser():
    from cuevivo.alsactl import parse_contents
    txt = ("numid=8,iface=MIXER,name='Line 01 (Monitor L) Playback Volume'\n"
           "  ; type=INTEGER,access=rw---R--,values=1,min=0,max=127,step=1\n  : values=100\n"
           "  | dBminmax-min=-127.00dB,max=0.00dB\n")
    c = parse_contents(txt)[0]
    assert c.writable and round(c.to_db(100)) == -27 and c.from_db(-27) == 100


def t_cluster_redundancy():
    a = MainWindow()
    b = MainWindow()
    try:
        sh = Show()
        sh.settings["output_fullscreen"] = False
        sh.cues = [Cue("audio", number="1", name="Musica", file=tone("musica.wav")),
                   Cue("wait", number="2", name="Attesa", duration=10)]
        sh.save(os.path.join(TMP, "master.cueshow"))
        sh = Show.load(os.path.join(TMP, "master.cueshow"))
        sh.settings["output_fullscreen"] = False
        a._set_show(sh)
        old = dict(sh.settings)
        sh.settings.update(cluster_enabled=True, cluster_port=18990)
        a._apply_settings(old=old)
        run(0.3)
        done = []
        b.cluster.syncDone.connect(lambda ok, t: done.append(ok))
        b.cluster.connect_slave("127.0.0.1", 18990, "redundancy", "diff", True, os.path.join(TMP, "slave"), 500)
        t0 = time.monotonic()
        while not done and time.monotonic() - t0 < 15:
            run(0.05)
        run(0.3)
        assert done == [True], done
        # ridondanza collegata: niente comandi ai dispositivi esterni (li manda il master), avviso arancione
        from cuevivo import outputs
        from cuevivo.remote import midi_out, osc_send
        assert outputs.held() and b.held_label.isVisibleTo(b) and not a.held_label.isVisibleTo(a)
        assert osc_send("127.0.0.1", 9, "/prova", "1") is False and midi_out.send_script("x", "cc 1 1 1") == 0
        assert b.mixers.set_control("nessuno", "k", 1).result() is None
        a.go()
        run(0.4)
        assert names(a) == names(b) == ["Musica"], (names(a), names(b))
        # la ridondanza fa esattamente quello che fa il master: playhead, cue perse o in più si riallineano
        a.ctrl.set_playhead(0)
        t0 = time.monotonic()
        while b.ctrl.playhead != 0 and time.monotonic() - t0 < 2:
            run(0.05)
        assert b.ctrl.playhead == 0
        b.ctrl.playheads[b.show_data.main.id] = 1           # cursore spostato solo qui: torna su quello del master
        b.cluster._applying = True
        b.ctrl.stop_cue(b.show_data.cues[0].id)             # cue persa sulla ridondanza
        b.ctrl.start_cue(b.show_data.cues[1])               # cue in più sulla ridondanza
        b.cluster._applying = False
        a.ctrl.set_playhead(1)
        a.ctrl.set_playhead(0)
        t0 = time.monotonic()
        while names(b) != ["Musica"] and time.monotonic() - t0 < 4:
            run(0.05)
        assert names(b) == ["Musica"] and b.ctrl.playhead == 0, (names(b), b.ctrl.playhead)
        # interfaccia web della ridondanza come riserva per la pagina web del master
        b.web.start(18803)
        a.web.start(18804)
        t0 = time.monotonic()
        while not a.cluster.failover_web() and time.monotonic() - t0 < 2:
            run(0.05)
        assert a.cluster.failover_web() == [{"name": b.cluster.name, "url": "http://127.0.0.1:18803/"}]
        assert a._web_state()["failover"]
        import urllib.request
        rq = urllib.request.Request("http://127.0.0.1:18803/api/state", method="OPTIONS")
        with urllib.request.urlopen(rq, timeout=2) as r:
            assert r.status == 204 and r.headers["Access-Control-Allow-Origin"] == "*"
            assert "X-CueStage-Pin" in r.headers["Access-Control-Allow-Headers"]
        with urllib.request.urlopen("http://127.0.0.1:18803/api/state", timeout=2) as r:   # ora della regia
            assert abs(float(r.headers["X-Cuevivo-Time"]) - time.time()) < 2.0
            assert "X-Cuevivo-Time" in r.headers["Access-Control-Expose-Headers"]
        a.web.stop()
        b.web.stop()
        a.show_data.cues[1].name = "Modificata"
        run(0.8)
        assert b.show_data.cues[1].name == "Modificata"
        # impostazioni: arrivano dal master, ma quelle cambiate sulla secondaria restano sue
        bs = b.show_data.settings
        old_b = dict(bs)
        bs["osc_in_port"] = 19001
        b._apply_settings(old=old_b)
        old_a = dict(sh.settings)
        sh.settings["osc_in_port"] = 19002
        sh.settings["xfade_time"] = 5.0
        a._apply_settings(old=old_a)
        sh.dirty = True
        t0 = time.monotonic()
        while b.show_data.settings.get("xfade_time") != 5.0 and time.monotonic() - t0 < 3:
            run(0.05)
        assert b.show_data.settings["xfade_time"] == 5.0                  # non toccata qui: dal master
        assert b.show_data.settings["osc_in_port"] == 19001               # cambiata qui: resta locale
        assert ("osc_in_port", "OSC") in b.cluster_local_settings()
        b.cluster_reset_local()                                             # «Riprendi dal master»
        assert b.show_data.settings["osc_in_port"] == 19002 and not b.cluster_local_settings()
        old_a = dict(sh.settings)
        sh.settings["osc_in_port"] = 19003
        a._apply_settings(old=old_a)
        t0 = time.monotonic()
        while b.show_data.settings.get("osc_in_port") != 19003 and time.monotonic() - t0 < 3:
            run(0.05)
        assert b.show_data.settings["osc_in_port"] == 19003                # di nuovo aggiornata dal master
        a.cluster.stop_master()
        t0 = time.monotonic()
        while not b.cluster.lost and time.monotonic() - t0 < 3:
            run(0.02)
        assert b.cluster.lost
        run(0.1)
        assert not outputs.held() and not b.held_label.isVisibleTo(b)       # master perso: i comandi ripartono
        # allarme rosso lampeggiante finché non si preme OK
        run(0.1)
        al = b.lost_alarm
        assert al.isVisibleTo(b) and al.timer.isActive()
        c1 = al.styleSheet()
        run(0.5)
        assert al.styleSheet() != c1                        # lampeggia
        al.ok_btn.click()
        assert not al.isVisibleTo(b) and not al.timer.isActive()
    finally:
        for x in (a, b):
            x.ctrl.stop_all(0)
            x.show_data.dirty = False
            x.close()


def t_cluster_live_edit():
    """Master + ridondanza mentre una cue suona: fader della matrice, curva di volume e loop cambiati
    nell'ispettore del master arrivano alla ridondanza e valgono subito anche lì."""
    from PySide6.QtWidgets import QSlider
    from cuevivo.audio_engine import SR
    a = MainWindow()
    b = MainWindow()
    try:
        sh = Show()
        sh.settings["output_fullscreen"] = False
        sh.cues = [Cue("audio", number="1", name="Lunga", file=tone("live_cl.wav", 30), loop=True)]
        sh.save(os.path.join(TMP, "live_cl.cueshow"))
        sh = Show.load(os.path.join(TMP, "live_cl.cueshow"))
        sh.settings["output_fullscreen"] = False
        a._set_show(sh)
        old = dict(sh.settings)
        sh.settings.update(cluster_enabled=True, cluster_port=18993)
        a._apply_settings(old=old)
        run(0.3)
        done = []
        b.cluster.syncDone.connect(lambda ok, t: done.append(ok))
        b.cluster.connect_slave("127.0.0.1", 18993, "redundancy", "diff", True, os.path.join(TMP, "live_cl_b"), 500)
        assert wait_until(lambda: done, 10)
        assert done == [True], done
        cue = sh.cues[0]
        a.ctrl.start_cue(cue)
        assert wait_until(lambda: cue.id in b.ctrl.instances, 5)
        run(0.3)
        vb = b.ctrl.instances[cue.id].voice
        m0 = vb.mtx.copy()
        # fader della matrice sul master (scheda Audio dell'ispettore)
        ins = a.inspector
        a.show()
        ins.set_cue(cue)
        ins.tabs.setCurrentIndex(ins._tab_keys.index("Audio"))
        run(0.3)
        fader = [f_ for f_ in ins.findChildren(QSlider, "matrix_fader") if f_.isVisible()][-1]
        fader.setValue(-200)
        bc = lambda: next(c for c in b.show_data.all_cues() if c.id == cue.id)
        assert cue.matrix and wait_until(lambda: bc().matrix == cue.matrix, 5), (cue.matrix, bc().matrix)
        assert wait_until(lambda: abs(vb.mtx.max() / m0.max() - 0.1) < 1e-3, 5), (m0, vb.mtx)
        # curva di volume e fine del loop
        cue.curve = [[0.0, -6.0], [20.0, -12.0]]
        cue.loop_end = 10.0
        ins._emit()
        assert wait_until(lambda: vb.curve is not None and vb.le == 10 * SR, 5), (vb.curve, vb.le)
        assert float(vb.curve[1][0]) == -6.0 and bc().curve == cue.curve
        a.ctrl.stop_all(0)
        run(0.3)
    finally:
        for x in (a, b):
            x.ctrl.stop_all(0)
            x.show_data.dirty = False
            x.close()


def t_cluster_join_align():
    """Una ridondanza che si collega mentre il master suona: le cue partono al punto del master, la pausa e
    gli scostamenti si allineano; spostamento di una voce audio anche con il loop."""
    import numpy as _np
    from cuevivo.audio_engine import SR, Voice
    v = Voice(_np.zeros((SR * 10, 1), _np.float32), 1.0, 9.0, True, 2.0, 4.0, 0, 1.0, None, 0.5, 0.0)
    v.seek(2.5)                                          # 1 + 2.5 = 3.5 s nel file, prima del giro
    assert v.pos == int(3.5 * SR) and v.played == int(2.5 * SR) and v.ramp is None
    v.seek(4.0)                                          # 3 s fino a fine loop, poi 1 s dentro il loop (2–4)
    assert v.pos == int(3.0 * SR) and v.wraps >= 1, v.pos / SR
    a = MainWindow()
    b = MainWindow()
    try:
        sh = Show()
        sh.settings["output_fullscreen"] = False
        sh.cues = [Cue("audio", number="1", name="Lunga", file=tone("lunga.wav", 30)),
                   Cue("wait", number="2", name="Attesa", duration=60)]
        sh.save(os.path.join(TMP, "align.cueshow"))
        sh = Show.load(os.path.join(TMP, "align.cueshow"))
        sh.settings["output_fullscreen"] = False
        a._set_show(sh)
        old = dict(sh.settings)
        sh.settings.update(cluster_enabled=True, cluster_port=18997)
        a._apply_settings(old=old)
        run(0.3)
        a.ctrl.start_cue(sh.cues[0])
        a.ctrl.start_cue(sh.cues[1])
        run(2.5)                                         # il master suona da 2,5 s
        done = []
        b.cluster.syncDone.connect(lambda ok, t: done.append(ok))
        b.cluster.connect_slave("127.0.0.1", 18997, "redundancy", "diff", True, os.path.join(TMP, "align_b"), 500)
        t0 = time.monotonic()
        while not (done and len(b.ctrl.instances) == 2) and time.monotonic() - t0 < 10:
            run(0.05)
        assert done == [True] and names(b) == ["Attesa", "Lunga"], (done, names(b))
        run(0.3)

        def gap(c):
            return abs(a.ctrl.instances[c.id].elapsed - b.ctrl.instances[c.id].elapsed)
        # sulle macchine di prova lente (Windows in CI) la ridondanza può partire qualche decimo indietro:
        # il riallineamento la riporta al punto del master entro pochi istanti
        t0 = time.monotonic()
        while any(gap(c) >= 0.5 for c in sh.cues) and time.monotonic() - t0 < 4:
            run(0.05)
        for c in sh.cues:
            ea, eb = a.ctrl.instances[c.id].elapsed, b.ctrl.instances[c.id].elapsed
            # ea > 1: il master suona davvero (sulle macchine di prova senza scheda audio il tempo dell'audio
            # può scorrere più lento dell'orologio); quel che conta è che la ridondanza sia allo stesso punto
            assert ea > 1.0 and abs(ea - eb) < 0.5, (c.name, ea, eb)
        # la ridondanza si scosta (es. un intoppo): torna al punto del master
        b.ctrl.instances[sh.cues[0].id].seek_to(0.0)
        t0 = time.monotonic()
        while abs(a.ctrl.instances[sh.cues[0].id].elapsed - b.ctrl.instances[sh.cues[0].id].elapsed) > 0.5 \
                and time.monotonic() - t0 < 3:
            run(0.05)
        assert abs(a.ctrl.instances[sh.cues[0].id].elapsed - b.ctrl.instances[sh.cues[0].id].elapsed) < 0.5
        # pausa di una cue sul master: anche sulla ridondanza
        a.ctrl.pause_cue(sh.cues[1].id, True)
        t0 = time.monotonic()
        while not b.ctrl.instances[sh.cues[1].id].paused and time.monotonic() - t0 < 3:
            run(0.05)
        assert b.ctrl.instances[sh.cues[1].id].paused
    finally:
        for x in (a, b):
            x.ctrl.stop_all(0)
            x.show_data.dirty = False
            x.close()


def t_cluster_slow_transfer():
    """File grande su rete lenta: la secondaria non viene scollegata a metà, «Esci dalla modalità slave» è
    attiva già durante il download, e un trasferimento interrotto chiude la sincronizzazione con un errore."""
    import wave
    from cuevivo import cluster as cl
    big = os.path.join(TMP, "grande.wav")
    with wave.open(big, "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(44100)
        wf.writeframes(bytes(4 * 44100 * 18))           # ~3 MB di silenzio
    a = MainWindow()
    b = MainWindow()
    old_send, old_timeout = cl.send_frame, cl.CLIENT_TIMEOUT

    def slow_send(sock, lock, obj, payload=None):
        if payload is not None and obj.get("t") == "chunk":
            time.sleep(len(payload) / 2e6)              # ~2 MB/s
        return old_send(sock, lock, obj, payload)
    cl.send_frame = slow_send
    cl.CLIENT_TIMEOUT = 1.0                             # il file dura ~1,5 s: prima la secondaria veniva scollegata
    # (1 s e non meno: con il computer carico un battito in ritardo bastava a far fallire la prova)
    try:
        sh = Show()
        sh.settings["output_fullscreen"] = False
        sh.cues = [Cue("audio", number="1", name="Grande", file=big)]
        sh.save(os.path.join(TMP, "master2.cueshow"))
        sh = Show.load(os.path.join(TMP, "master2.cueshow"))
        sh.settings["output_fullscreen"] = False
        a._set_show(sh)
        old = dict(sh.settings)
        sh.settings.update(cluster_enabled=True, cluster_port=18994)
        a._apply_settings(old=old)
        run(0.3)
        done, prog = [], []
        b.cluster.syncDone.connect(lambda ok, t: done.append((ok, t)))
        b.cluster.syncProgress.connect(lambda t, d, n: prog.append(d))
        b.cluster.connect_slave("127.0.0.1", 18994, "slave", "full", True, os.path.join(TMP, "slave2"), 300)
        t0 = time.monotonic()
        leave_during = False
        while not done and time.monotonic() - t0 < 20:
            run(0.05)
            if prog and prog[-1] > 0 and not done:
                leave_during = leave_during or b.act_leave.isEnabled()
        assert done and done[0][0], done
        assert leave_during, "«Esci dalla modalità slave» non attiva durante il download"
        assert not b.cluster.lost and len(a.cluster.client_list()) == 1
        local = os.path.join(TMP, "slave2", "grande.wav")
        assert os.path.getsize(local) == os.path.getsize(big)
        b.cluster_promote(ask=False)
        run(0.2)
        assert b.cluster.role is None and not b.act_leave.isEnabled()
        # trasferimento interrotto dal master: la finestra riceve l'esito (non resta in attesa)
        done.clear()
        t0 = time.monotonic()
        while True:                                     # Windows: ffmpeg può tenere ancora aperto il file
            try:
                os.remove(local)
                break
            except PermissionError:
                if time.monotonic() - t0 > 10:
                    raise
                run(0.1)
        b.cluster.connect_slave("127.0.0.1", 18994, "slave", "full", True, os.path.join(TMP, "slave2"), 300)
        t0 = time.monotonic()
        while not (prog and b.cluster.role == "slave") and time.monotonic() - t0 < 5:
            run(0.05)
        prog.clear()
        while not prog or prog[-1] < 300000:
            run(0.02)
        a.cluster.stop_master()
        t0 = time.monotonic()
        while not done and time.monotonic() - t0 < 5:
            run(0.05)
        assert done and not done[0][0], done
    finally:
        cl.send_frame, cl.CLIENT_TIMEOUT = old_send, old_timeout
        for x in (a, b):
            x.ctrl.stop_all(0)
            x.show_data.dirty = False
            x.close()


def t_bundle(w):
    """Export bundle → ZIP con show e file (anche esterni e di altre versioni) → Import bundle altrove."""
    import zipfile
    src = os.path.join(TMP, "bundle_src")
    os.makedirs(os.path.join(src, "audio"), exist_ok=True)
    a = tone(os.path.join("bundle_src", "audio", "a.wav"), 0.5)
    ext = tone("esterno.wav", 0.5)
    sh = Show()
    sh.settings["output_fullscreen"] = False
    sh.cues = [Cue("audio", number="1", name="A", file=a)]
    p = sh.add_panel("Effetti")
    p.cues.append(Cue("audio", number="2", name="Esterno", file=ext))
    sh.add_version("Altra")
    sh.save(os.path.join(src, "spettacolo.cueshow"))
    w._set_show(Show.load(os.path.join(src, "spettacolo.cueshow")))
    w._bundle_quiet = True
    z = w.export_bundle(os.path.join(TMP, "spettacolo-bundle.zip"))
    assert z and os.path.isfile(z)
    names = set(zipfile.ZipFile(z).namelist())
    assert {"cuestage-bundle.json", "spettacolo.cueshow", "audio/a.wav"} <= names, names
    assert any(n.startswith("_esterni/") and n.endswith("esterno.wav") for n in names), names
    w.show_data.dirty = False
    dest = os.path.join(TMP, "bundle_dest")
    path = w.import_bundle(z, dest)
    assert path == os.path.join(dest, "spettacolo.cueshow") and w.show_data.path == path
    files = sorted(c.file for c in w.show_data.every_cue())
    assert all(f.startswith(dest) and os.path.isfile(f) for f in files), files
    assert len(files) == 4, files                       # le cue della versione «Altra» comprese
    assert w.show_data.lists[1].name == "Effetti"
    w.qs.remove("last_show")                            # le finestre aperte dopo non devono riaprirlo


def t_web_toggle(w):
    """La casella dell'interfaccia web la accende / spegne subito; spenta, il QR è grigio."""
    from cuevivo.ui_dialogs import SettingsDialog
    w.show_data.settings.update(web_enabled=False, web_port=18779, web_pin="")
    w.web.stop()
    d = SettingsDialog(w.show_data.settings, w.learn_midi, w, web_fn=w._web_switch)

    def darkest():
        img = d.web_qr.pixmap().toImage()
        return min(img.pixelColor(x, y).lightness() for x in range(0, img.width(), 3) for y in range(0, img.height(), 3))
    assert darkest() > 150, darkest()                     # spenta: grigio chiaro
    d.web_on.setChecked(True)
    assert w.web.server is not None and w.show_data.settings["web_enabled"]
    assert darkest() < 40                                 # accesa: QR nero
    d.web_on.setChecked(False)
    assert w.web.server is None and not w.show_data.settings["web_enabled"]
    assert darkest() > 150
    d.reject()
    w.show_data.dirty = False


def t_midi_feedback(w):
    """Ritorno MIDI verso un controller (es. BCR2000): anelli / fader con i valori attuali, LED delle cue in
    esecuzione e di DIM, niente rimbalzi mentre si muove un controllo, niente invio dalla ridondanza."""
    import mido
    from cuevivo import outputs
    from cuevivo.midi_feedback import db_to_fader
    from cuevivo.remote import midi_out
    got = []

    class FakeOut:
        def send(self, msg):
            got.append(tuple(msg.bytes()))

        def close(self):
            pass
    old = mido.get_output_names, mido.open_output
    mido.get_output_names = lambda: ["BCR2000 Port 1"]
    mido.open_output = lambda name: FakeOut()
    midi_out.ports.clear()
    try:
        sh = Show()
        sh.settings["output_fullscreen"] = False
        a = Cue("audio", number="1", name="Musica", file=tone("fb.wav", 5), level_db=-10.0, midi_vol="cc 1 7",
                midi="cc 1 20 @ BCR2000 Port 1")
        b = Cue("wait", number="2", name="Attesa", duration=10)
        sh.cues = [a, b]
        sh.settings["midi_controls"] = {"vol_selected": "cc 1 8", "op_selected": "", "xfade": "", "master": "cc 1 9"}
        sh.settings["master_db"] = -12.0
        sh.settings["midi_map"]["dim"] = "note 1 40"
        sh.settings["midi_feedback"] = {"BCR2000 Port 1": "auto"}
        w._set_show(sh)
        w._select_rows([0])
        run(0.3)
        v10 = round(db_to_fader(-10.0) * 127)
        assert (0xB0, 7, v10) in got and (0xB0, 20, 0) in got and (0xB0, 8, v10) in got, got
        assert (0x90, 40, 0) in got, got
        assert (0xB0, 9, round(db_to_fader(-12.0) * 127)) in got, got       # fader del volume master
        w._midi_control("cc 1 9", db_to_fader(-6.0), "BCR2000 Port 1")     # mosso sul controller
        assert abs(sh.settings["master_db"] + 6.0) < 0.15 and abs(w.master_slider.value() + 60) <= 1, \
            (sh.settings["master_db"], w.master_slider.value())
        del got[:]
        a.level_db = 0.0                                   # cambiato da Cuevivo: l'anello si aggiorna
        run(0.2)
        assert (0xB0, 7, round(db_to_fader(0.0) * 127)) in got, got
        del got[:]
        w.ctrl.start_cue(a)                                # LED della cue in esecuzione
        run(0.2)
        assert (0xB0, 20, 127) in got, got
        del got[:]
        w.set_dim(True)
        run(0.2)
        assert (0x90, 40, 127) in got, got
        w.set_dim(False)
        # controllo mosso sul controller: nessun rimbalzo mentre lo si muove, né dopo se il valore è quello
        del got[:]
        w._midi_control("cc 1 7", 0.5, "BCR2000 Port 1")
        run(0.3)
        assert not [m for m in got if m[:2] == (0xB0, 7)], got
        run(0.5)
        assert not [m for m in got if m[:2] == (0xB0, 7)], got
        # ridondanza collegata al master: niente ritorno; poi tutti i valori ripartono
        del got[:]
        outputs.hold(True)
        a.level_db = -20.0
        run(0.2)
        assert not got
        outputs.hold(False)
        run(0.2)
        assert any(m[:2] == (0xB0, 7) for m in got), got
        assert any(m[:2] == (0xB0, 20) for m in got), got           # dopo la ridondanza: tutto da capo
        w.ctrl.stop_all(0)
        # impostazioni: la porta di ritorno si sceglie nei filtri della scheda
        from cuevivo.remote import MidiInput
        from cuevivo.ui_dialogs import SettingsDialog
        old_in = MidiInput.list_ports
        MidiInput.list_ports = staticmethod(lambda: ["BCR2000 Port 1"])
        try:
            sh.settings["midi_in_ports"] = ["BCR2000 Port 1"]
            d = SettingsDialog(sh.settings, w.learn_midi, w)
            d.midi_ports.setCurrentRow(0)
            assert d.f_fb.currentData() == "auto", d.f_fb.currentData()
            d.f_fb.setCurrentIndex(0)
            assert d.result_settings()["midi_feedback"] == {}
            d.f_fb.setCurrentIndex(d.f_fb.findData("BCR2000 Port 1"))
            assert d.result_settings()["midi_feedback"] == {"BCR2000 Port 1": "BCR2000 Port 1"}
            d.reject()
        finally:
            MidiInput.list_ports = old_in
    finally:
        outputs.hold(False)
        mido.get_output_names, mido.open_output = old
        midi_out.ports.clear()
        w.show_data.settings["midi_feedback"] = {}
        w.show_data.settings["midi_in_ports"] = []
        w.midi_fb.configure(w.show_data.settings)
        w.show_data.dirty = False


def t_event_triggers(w):
    """Trigger da eventi: ducking sopra / sotto soglia."""
    sh = Show()
    sh.settings["output_fullscreen"] = False
    on = Cue("wait", number="1", name="Voce", duration=30, trigger="trigger", event_trig=["duck_on"])
    off = Cue("wait", number="2", name="Silenzio", duration=30, trigger="trigger", event_trig=["duck_off"])
    sh.cues = [on, off]
    w._set_show(sh)

    fd = w.audio.duck                                   # ingresso del ducking simulato
    hooked = set()
    fd.hook = lambda key, on: (hooked.add if on else hooked.discard)(key)
    fd.stream, fd.gate, fd.hold_left = "simulato", False, 0.0
    w._ev_scan_at = 0.0
    w._ev_duck = False
    try:
        run(0.3)
        assert "__event_trig__" in hooked
        assert not w.ctrl.instances
        fd.gate = True
        assert wait_until(lambda: names(w) == ["Voce"], 3), names(w)
        fd.gate = False
        fd.hold_left = 0.5
        run(0.2)
        assert names(w) == ["Voce"]
        fd.hold_left = 0.0
        assert wait_until(lambda: names(w) == ["Silenzio", "Voce"], 3), names(w)
        w.ctrl.stop_all(0)
    finally:
        del fd.hook
        fd.stream, fd.gate, fd.hold_left = None, False, 0.0
        w._ev_scan_at = 0.0
        w.show_data.dirty = False


def t_cluster_perms_chat():
    """Slave con accesso a un solo PANEL (solo i suoi file), messaggi tra istanze e web, disconnessione,
    trigger «master perso» e «promossa a master»."""
    a = MainWindow()
    b = MainWindow()
    c = MainWindow()
    try:
        sh = Show()
        sh.settings["output_fullscreen"] = False
        sh.cues = [Cue("audio", number="1", name="Main", file=tone("pm_main.wav", 0.5))]
        p1 = sh.add_panel("Luci")
        p1.cues.append(Cue("audio", number="2", name="Panel", file=tone("pm_panel.wav", 4)))
        p2 = sh.add_panel("Effetti", kind="grid")
        p2.cues.append(Cue("audio", number="3", name="Grid", file=tone("pm_grid.wav", 4)))
        sh.save(os.path.join(TMP, "perm.cueshow"))
        sh = Show.load(os.path.join(TMP, "perm.cueshow"))
        sh.settings["output_fullscreen"] = False
        a._set_show(sh)
        old = dict(sh.settings)
        sh.settings.update(cluster_enabled=True, cluster_port=18996)
        a._apply_settings(old=old)
        run(0.3)
        p1_id, p2_id = sh.lists[1].id, sh.lists[2].id
        JOIN["perms"] = {p1_id: "edit", p2_id: "control"}
        done = []
        b.cluster.syncDone.connect(lambda ok, t: done.append(ok))
        b.cluster.connect_slave("127.0.0.1", 18996, "slave", "full", True, os.path.join(TMP, "perm_b"), 400)
        t0 = time.monotonic()
        while not done and time.monotonic() - t0 < 15:
            run(0.05)
        assert done == [True], done
        run(0.3)
        bs = b.show_data
        assert [l.name for l in bs.lists] == ["MAIN", "Luci", "Effetti"] and not bs.lists[0].cues
        assert sorted(os.listdir(os.path.join(TMP, "perm_b"))) == ["perm.cueshow", "pm_grid.wav", "pm_panel.wav"]
        assert b.cluster.can_edit_list(p1_id) and not b.cluster.can_edit_list(p2_id)
        # lo slave vede cosa fa il master: playhead e cue in esecuzione
        a.ctrl.start_cue(sh.lists[1].cues[0])
        t0 = time.monotonic()
        while sh.lists[1].cues[0].id not in (getattr(b.ctrl, "remote_running", None) or {}) and time.monotonic() - t0 < 3:
            run(0.05)
        assert sh.lists[1].cues[0].id in b.ctrl.remote_running and not b.ctrl.instances
        a.ctrl.stop_all(0)
        a.ctrl.set_playhead(1, sh.lists[1])
        t0 = time.monotonic()
        while b.ctrl.playheads.get(p1_id) != 1 and time.monotonic() - t0 < 3:
            run(0.05)
        assert b.ctrl.playheads.get(p1_id) == 1
        b.show_list(2)
        assert not b.inspector.isEnabled()
        b.show_list(1)
        assert b.inspector.isEnabled()
        # modifica sul PANEL «Luci» (consentita) e sul GRID (non consentita): sul master entra solo la prima
        bs.lists[1].cues[0].name = "Panel modificato"
        bs.lists[2].cues[0].name = "Grid modificato"
        bs.dirty = True
        t0 = time.monotonic()
        while sh.lists[1].cues[0].name != "Panel modificato" and time.monotonic() - t0 < 5:
            run(0.1)
        assert sh.lists[1].cues[0].name == "Panel modificato"
        assert sh.lists[2].cues[0].name == "Grid" and sh.lists[0].cues[0].name == "Main"
        t0 = time.monotonic()                               # sulla secondaria la modifica non consentita torna indietro
        while b.show_data.lists[2].cues[0].name != "Grid" and time.monotonic() - t0 < 10:
            run(0.1)
        assert b.show_data.lists[2].cues[0].name == "Grid"
        # aggiornamenti dal master mentre sulla secondaria si lavora nell'ispettore: niente ricostruzione,
        # il campo con il cursore resta com'è (anche se cambia proprio quella cue)
        from PySide6.QtWidgets import QApplication, QLineEdit
        b.show_list(1)
        run(0.2)
        cue_b = b.show_data.lists[1].cues[0]
        b.inspector.set_cue(cue_b)
        b.inspector.tabs.setCurrentIndex(0)                  # scheda Base (nome della cue)
        run(0.2)
        page = b.inspector.tabs.widget(0)
        le = next(x for x in page.findChildren(QLineEdit) if x.text() == cue_b.name)
        b.show()
        b.activateWindow()
        le.setFocus()
        run(0.2)
        has_focus = QApplication.focusWidget() is le
        sh.lists[2].cues[0].name = "Grid bis"                 # un'altra cue: l'ispettore non si tocca
        sh.dirty = True
        t0 = time.monotonic()
        while b.show_data.lists[2].cues[0].name != "Grid bis" and time.monotonic() - t0 < 5:
            run(0.1)
        run(0.2)
        assert b.show_data.lists[2].cues[0].name == "Grid bis"
        assert b.inspector.tabs.widget(0) is page and b.inspector.cue is cue_b      # ispettore non ricostruito
        assert not has_focus or QApplication.focusWidget() is le
        sh.lists[1].cues[0].notes = "nota dal master"        # proprio la cue nell'ispettore
        sh.dirty = True
        t0 = time.monotonic()
        while cue_b.notes != "nota dal master" and time.monotonic() - t0 < 5:
            run(0.1)
        run(0.2)
        assert b.show_data.lists[1].cues[0] is cue_b and cue_b.notes == "nota dal master"
        if has_focus:                                        # si sta scrivendo: il campo resta, gli altri si aggiornano
            assert b.inspector.tabs.widget(0) is page and QApplication.focusWidget() is le
        # seconda secondaria con tutto il progetto, poi messaggi
        JOIN["perms"] = {"*": "control"}
        done.clear()
        c.cluster.syncDone.connect(lambda ok, t: done.append(ok))
        c.cluster.connect_slave("127.0.0.1", 18996, "slave", "diff", True, os.path.join(TMP, "perm_c"), 400)
        t0 = time.monotonic()
        while not done and time.monotonic() - t0 < 15:
            run(0.05)
        assert done == [True]
        t0 = time.monotonic()
        while len(b.cluster.roster) < 3 and time.monotonic() - t0 < 3:
            run(0.05)
        assert len(b.cluster.roster) == 3, b.cluster.roster
        b.cluster.send_chat("ciao a tutti")
        c.cluster.send_chat("solo a B", to=b.cluster.instance_id)
        t0 = time.monotonic()
        while (len(b.cluster.chat) < 2 or len(c.cluster.chat) < 2) and time.monotonic() - t0 < 8:
            run(0.05)
        run(0.2)
        assert [m["text"] for m in a.cluster.chat] == ["ciao a tutti"], a.cluster.chat
        assert sorted(m["text"] for m in b.cluster.chat) == ["ciao a tutti", "solo a B"], b.cluster.chat
        assert sorted(m["text"] for m in c.cluster.chat) == ["ciao a tutti", "solo a B"], c.cluster.chat
        # messaggio dall'interfaccia web del master
        a._web_command({"cmd": "chat", "text": "dal telefono", "to": "*", "name": "Marco"})
        run(0.4)
        assert b.cluster.chat[-1]["text"] == "dal telefono" and "Marco" in b.cluster.chat[-1]["from"]
        st = a._web_state()
        assert st["chat"][-1]["text"] == "dal telefono" and len(st["chat_to"]) == 4, st["chat_to"]
        assert a._cluster_win is not None and a._cluster_win.isVisible()      # finestra aperta dal messaggio
        # il master disconnette C: non è un «master perso» (niente trigger)
        cue_c = c.show_data.lists[0].cues[0]
        cue_c.event_trig = ["master_lost", "promoted"]
        cid = next(r[0] for r in a.cluster.client_rows() if r[1] == c.cluster.name and r[4] == {"*": "control"})
        a.cluster.kick(cid)
        t0 = time.monotonic()
        while c.cluster.role is not None and time.monotonic() - t0 < 3:
            run(0.05)
        run(0.3)
        assert c.cluster.role is None and not c.ctrl.instances and not c.act_leave.isEnabled()
        # B perde il master: parte la cue con «master perso»
        cue_b = b.show_data.lists[1].cues[0]
        cue_b.event_trig = ["master_lost"]
        b.show_data.lists[2].cues[0].event_trig = ["promoted"]
        a.cluster.stop_master()
        t0 = time.monotonic()
        while not b.cluster.lost and time.monotonic() - t0 < 3:
            run(0.02)
        run(0.2)
        assert names(b) == ["Panel modificato"], names(b)
        b.cluster_promote(ask=False)
        run(0.2)
        assert names(b) == ["Grid bis", "Panel modificato"], names(b)
    finally:
        JOIN["perms"] = None
        for x in (a, b, c):
            x.ctrl.stop_all(0)
            x.show_data.dirty = False
            x.close()


def t_cluster_osc_clients():
    """Programmi collegati via OSC (es. Script Follower): si presentano al master, la secondaria li conosce e,
    quando viene promossa, comunica loro il proprio indirizzo (/cuestage/master)."""
    import threading
    from pythonosc.dispatcher import Dispatcher
    from pythonosc.osc_server import ThreadingOSCUDPServer
    from pythonosc.udp_client import SimpleUDPClient
    got = []
    disp = Dispatcher()
    disp.set_default_handler(lambda addr, *args: got.append((addr, list(args))))
    srv = ThreadingOSCUDPServer(("127.0.0.1", 0), disp)          # il programma collegato
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    back = srv.server_address[1]
    a = MainWindow()
    b = MainWindow()
    try:
        sh = Show()
        sh.settings["output_fullscreen"] = False
        sh.cues = [Cue("wait", number="1", name="Attesa", duration=10)]
        a._set_show(sh)
        old = dict(sh.settings)
        sh.settings.update(cluster_enabled=True, cluster_port=18992, osc_in_enabled=True, osc_in_port=18930)
        a._apply_settings(old=old)
        run(0.3)
        done = []
        b.cluster.syncDone.connect(lambda ok, t: done.append(ok))
        b.cluster.connect_slave("127.0.0.1", 18992, "redundancy", "diff", True, os.path.join(TMP, "slave-osc"), 500)
        t0 = time.monotonic()
        while not done and time.monotonic() - t0 < 15:
            run(0.05)
        assert done == [True], done
        # la secondaria ascolta l'OSC su un'altra porta (stessa macchina nella prova)
        b.show_data.settings["osc_in_port"] = 18931
        b.osc.start(18931)
        cl = SimpleUDPClient("127.0.0.1", 18930)
        cl.send_message("/cuestage/client/hello", ["scriptfollower", "0.3.7", "regia-luci", back, "sf1", "p1"])
        t0 = time.monotonic()
        while not got and time.monotonic() - t0 < 2:
            run(0.05)
        assert got and got[0][0] == "/cuestage/client/ack", got
        name, port, members = got[0][1]
        assert name == a.cluster.name and port == 18930 and "127.0.0.1" in members.split(","), got[0]
        assert [c["app"] for c in a.cluster.osc_client_rows()] == ["scriptfollower"]
        t0 = time.monotonic()                                # passa alla secondaria con lo stato
        while not b.cluster.master_osc_clients and time.monotonic() - t0 < 3:
            run(0.05)
        assert b.cluster.master_osc_clients[0]["id"] == "sf1"
        # il master cade, la secondaria viene promossa e lo dice al programma collegato
        a.cluster.stop_master()
        t0 = time.monotonic()
        while not b.cluster.lost and time.monotonic() - t0 < 3:
            run(0.02)
        got.clear()
        b.cluster_promote(ask=False)
        t0 = time.monotonic()
        while not got and time.monotonic() - t0 < 2:
            run(0.05)
        assert got and got[0][0] == "/cuestage/master", got
        assert got[0][1] == ["127.0.0.1", 18931, b.cluster.name, "127.0.0.1"], got[0]
        assert "sf1" in b.cluster.osc_clients
        cl2 = SimpleUDPClient("127.0.0.1", 18931)
        cl2.send_message("/cuestage/client/moved", ["sf1", "p1"])
        cl2.send_message("/cuestage/client/bye", ["sf1"])
        t0 = time.monotonic()
        while "sf1" in b.cluster.osc_clients and time.monotonic() - t0 < 2:
            run(0.05)
        assert "sf1" not in b.cluster.osc_clients
    finally:
        srv.shutdown()
        srv.server_close()
        for x in (a, b):
            x.ctrl.stop_all(0)
            x.show_data.dirty = False
            x.close()


if __name__ == "__main__":
    w = MainWindow()
    w.show()
    run(0.3)
    check("salva e ricarica uno show con PANEL", t_save_load)
    check("show portabile tra Linux, Windows e macOS", t_portable_paths)
    check("GO, gruppo «tutte insieme», stop", lambda: t_go_and_groups(w))
    check("cue di testo in sequenza", lambda: t_text_sequence(w))
    check("gruppi Playlist e Random playlist", lambda: t_playlist(w))
    check("PANEL GRID, scorciatoie e cue Stop panel", lambda: t_grid_and_stop_panel(w))
    check("Tap Tempo dei gruppi", lambda: t_tap_tempo(w))
    check("ducking delle cue, dei gruppi e del master", lambda: t_ducking(w))
    check("preascolto e fader del mixer agganciati al ducking", lambda: t_preview_and_mixer_duck(w))
    check("pulsante PFL nella lista e nel GRID", lambda: t_pfl_buttons(w))
    check("video precaricati e loop senza attesa", lambda: t_video_preload(w))
    check("GRID: Solo, BLIND, gruppo aperto, rilascio su un gruppo", lambda: t_grid_solo_blind_groups(w))
    check("cue mixer su X32 simulato (mute a scena e fader)", lambda: t_mixer_x32(w))
    check("profilo OSC ChamSys MagicQ", t_osc_profile)
    check("lettura dei controlli ALSA", t_alsa_parser)
    check("regie video Roland V-8HD / V-1HD: impostazioni, cue Regia video, MIDI", lambda: t_roland_video(w))
    check("OBS Studio come regia video (WebSocket simulato)", lambda: t_obs_studio(w))
    check("Blackmagic ATEM Mini / Pro / Extreme come regia video (UDP simulato)", lambda: t_atem(w))
    check("MIDI out: MMC, clock e profilo Akai MPC", lambda: t_midi_profiles(w))
    check("curva di volume e volume cambiati mentre la cue suona", lambda: t_live_curve(w))
    check("loop: marcatori, caselle rispetto a IN/OUT, modifiche in riproduzione, crossfade", lambda: t_loop_edit(w))
    check("campo Volume: segue la linea rosa al cursore (curva e fade)", lambda: t_volume_field(w))
    check("lista: colonne ridimensionabili e larghezze ricordate", lambda: t_column_widths(w))
    check("ducking: ingresso che non risponde non blocca l'interfaccia", t_ducking_open_nonblocking)
    check("grafico: barra di scorrimento; video: fade e crossfade dell'immagine separati", lambda: t_video_xfade_fades(w))
    check("«Volumi uscite a 0 dB»: volume della cue e uscite a 0 dB", lambda: t_levels_zero(w))
    check("cue «Schermo intero» (Apri / Chiudi)", lambda: t_fsclose(w))
    check("GRID: sposta cue e gruppi in altri PANEL e nei gruppi (menu e trascinamento)", lambda: t_grid_move_between(w))
    check("lista: Ctrl + trascina duplica", lambda: t_list_ctrl_copy(w))
    check("effetti interni: EQ, gate, compressore, delay, riverbero", t_fx_dsp)
    check("rack effetti delle cue e bus effetti (mandate, code, preset, finestre)", lambda: t_fx_engine(w))
    check("EQ con punti trascinabili, curve e vumeter di gate e compressore, Diagnostica", lambda: t_fx_gui_diag(w))
    check("bus: trim delle sorgenti, ingresso fisico, cue Controllo bus, Cambia preset sui bus", lambda: t_bus_sources_control(w))
    check("audio letto dal disco (cache float32, anche 24 bit)", t_audio_cache)
    check("motori video: GPU / classico, fotogrammi convertiti solo se servono, stessa geometria", lambda: t_video_engines(w))
    check("valutazione delle prestazioni e buffer consigliato", lambda: t_perf_eval(w))
    check("cue PDF: GO = pagina successiva, pagine scelte, crop e dimensione, ESC", lambda: t_pdf_cue(w))
    check("file mancanti: ricerca sul disco, percorso più simile, spostamento di cartella, ricollegamento",
          lambda: t_missing_files(w))
    check("tempo reale: show congelato nel garbage collector, pause misurate, priorità del thread audio",
          lambda: t_rt_gc(w))
    check("salti nella cue: marker saltati che non scattano, stato dei Recall Preset ricostruito",
          lambda: t_marker_jumps(w))
    check("show di una versione più recente: avviso, tipi sconosciuti come Memo, campi sconosciuti conservati",
          lambda: t_newer_show(w))
    check("schermo di uscita per identità (EDID, porta), non collegato, collegato e staccato",
          lambda: t_screen_identity(w))
    check("cambio di nome: preferenze, dati, variabili, OSC e PIN web ripresi dal nome precedente",
          lambda: t_rename_compat(w))
    check("gruppo Sequence con «GO esegue crossfade»", lambda: t_group_go_xfade(w))
    check("cue Collegamento: esegue l'originale, non si modifica, salvataggio, cancellazione dell'originale",
          lambda: t_link_cue(w))
    check("gruppo Stinger: PRE e POST attorno a ogni cue, partenze, esclusioni, crossfade, cambio di tipo",
          lambda: t_stinger(w))
    check("cue, gruppi e PANEL disabilitati: non partono, il GO li salta, grigi e barrati", lambda: t_disable(w))
    check("Cue Testo SRT: sottotitoli del video, più lingue, tempi agganciati, controllo dei tempi", lambda: t_text_srt(w))
    check("Cue Testo in sequenza: tempi memorizzati sul video agganciato, Tempi e SRT, trasformazione", lambda: t_text_rec(w))
    check("Cue Testo «non inviare allo schermo master»: anteprima sì, uscita no, slave normale sì", lambda: t_text_no_master(w))
    check("Sottotitoli: lingua di questa istanza (slave), menu, OSC, preferenze", lambda: t_text_local_lang(w))
    check("Nuova versione: controllo in un thread, scritta rossa accanto ad Aiuto", lambda: t_update_check(w))
    check("Cue attive: dimensione, filtri, finestra separata", lambda: t_active_view(w))
    check("Trova e modifica: ricerca, volume, fade, abilita/disabilita, annulla", lambda: t_find_edit(w))
    check("Cue sheet: CSV e PDF", lambda: t_cue_sheet(w))
    check("Copie precedenti dello show: salvataggi, limite, ripresa", lambda: t_snapshots(w))
    check("Cue attive per i programmi OSC (Script Follower): abbonamento, stato, filtri, stop e pausa", lambda: t_active_feed(w))
    check("Nomi lunghi a 1366 px: la finestra non si allarga (puntini)", lambda: t_long_names(w))
    check("Cue attive: trascinare il cursore sospende la cue e riprende dal punto scelto", lambda: t_active_scrub(w))
    check("Marker Pause Cue e Pause Cue e vai al marker: ripresa col ▶ o col GO", lambda: t_marker_pause(w))
    check("Menu Audio/Istanze/Periferiche/Lingue, profili OSC (QLC+, editor, JSON), ricerca proiettori", lambda: t_menus_osc_profiles(w))
    check("Pacchetto «cuevivo»: i plugin con «import cuestage» funzionano ancora", t_legacy_package_name)
    check("Prospettiva della cue: segue la dimensione (non sembra ruotare), show precedenti convertiti", t_warp_follows_scale)
    check("Crop · uscita: Snap 1/2…1/8, guide e maniglie agganciate alle intersezioni", lambda: t_crop_snap(w))
    check("Tastiera, presenter e mouse: PagGiù/PagSu/F5, tasti laterali, doppio GO", lambda: t_inputs_presenter(w))
    check("Loop e Random loop: nel crossfade sfuma anche l'immagine che esce (se non è coperta)", lambda: t_loop_xfade_outgoing(w))
    check("Foto con orientamento EXIF: mostrate ruotate come vanno", lambda: t_image_exif(w))
    check("Video del telefono girato: dimensioni e immagine in verticale", lambda: t_video_rotation(w))
    check("Correzione dell'immagine dei gruppi: dopo quella delle cue, annidata, ritaglio, preset, GPU, scheda", lambda: t_group_correction(w))
    check("Maschere vettoriali: forme, operazioni, sfumatura, riferimento, preset, GPU, editor", lambda: t_masks(w))
    check("Maschere dei gruppi: riferimento, gruppi annidati, GPU, editor", lambda: t_group_masks(w))
    check("Profili e plugin dal sito: indice, stati, sha256, copia, ricarica, finestra", lambda: t_repository(w))
    check("Ingresso video dal vivo: fotogrammi, latenza, audio con ritardo, preset, ispettore, misura in loop", lambda: t_live_video(w))
    check("Plugin dei mixer dal sito: X32/M32 una voce, aggiornamento dell'integrato, rollback, altro sistema, ripristino",
          lambda: t_mixer_repository(w))
    check("Diagnostica: invio all'autore sul sito", lambda: t_site_diagnostics(w))
    check("Messaggi dell'autore dal sito: inbox, coda, nessuna apertura durante lo show", lambda: t_site_messages(w))
    check("Marker «Vai al marker»: salto senza pausa, azione della destinazione, niente rimbalzi", lambda: t_marker_goto(w))
    check("Preset: curva di opacità salvata, curve del preset richiamato subito", lambda: t_preset_curves(w))
    check("Cambia preset: l'ispettore mostra effetti, volume e matrice in uso", lambda: t_preset_live_inspector(w))
    check("Cambia preset: gli effetti sfumano nella durata", lambda: t_preset_fx_fade(w))
    check("Menu contestuale fantasma sotto un menu appena scelto: scartato", lambda: t_context_ghost(w))
    check("Ingresso video da flusso di rete (RTSP…): ffmpeg, audio del flusso, password nascosta, riprova",
          lambda: t_live_network(w))
    check("HTTPS: certificati anche dove Python non vede quelli del sistema (macOS)", t_ssl_context)
    check("Cue Orologio: digitale, analogico, conto alla rovescia, cronometro, eventi, solo slave; colori delle liste",
          lambda: t_clock_cue(w))
    check("Pagina web: connessioni chiuse dal telefono senza tracce nel terminale", t_web_quiet)
    check("OSC in testo semplice su UDP (come QLab 53535)", t_osc_text)
    check("Diagnostica dei file in esecuzione e in memoria; sincronia con la velocità; anteprime e miniature leggere",
          lambda: t_media_diag(w))
    check("«Tieni sveglio»: cuffie Bluetooth (Jabra Link) e HDMI non tagliano l'inizio delle cue", t_keepalive)
    check("«Copia da un'altra cue…» nelle schede Audio e Video / Immagine", lambda: t_copy_tabs(w))
    check("Comando Stop su un gruppo (con e senza fade): ferma tutte le sue cue, anche Sequence e annidati", lambda: t_stop_group(w))
    check("Cue Comando su un gruppo: tutto il gruppo o solo la cue corrente", lambda: t_control_scope(w))
    check("Stinger: POST «Stop gruppo → solo la cue corrente» ferma la cue del blocco", lambda: t_stinger_stop_current(w))
    check("Fade di un valore OSC tra due cue (da, Stop, nuova cue, interi)", lambda: t_osc_fade(w))
    check("Anteprime dei video: meno conversioni su un computer lento", t_preview_budget)
    check("Anteprima: pulsante «Video in movimento»", lambda: t_preview_live(w))
    check("File a 6 canali (6.0): le tracce restano nel loro ordine", t_audio_channel_order)
    check("Diagnostica: blocchi audio chiesti in ritardo", t_audio_late_blocks)
    check("PortAudio: aperture e chiusure delle schede una alla volta", t_portaudio_serial)
    check("Ingresso audio: una scheda, un solo flusso condiviso (bus, ducking)", t_input_shared_card)
    check("Schede occupate da altri programmi: visibili anche se PortAudio non le elenca", t_busy_hidden_devices)
    check("Bus su un'altra scheda: le mandate arrivano", lambda: t_bus_other_card(w))
    check("ASIO: avviso del limite di un flusso, consiglio WASAPI", t_asio_note)
    check("ASIO: uscita e ingressi della stessa scheda in un solo flusso (full duplex)", lambda: t_asio_duplex(w))
    check("macOS: ⌘⌫ elimina come Canc", lambda: t_mac_delete_key(w))
    check("Presenter: PagSu nel PDF = pagina precedente, dalla prima la cue precedente", lambda: t_pdf_presenter_prev(w))
    check("Anteprima: pagina del PDF selezionato sul totale del file", lambda: t_pdf_preview_badge(w))
    check("Cue con file: crearla vuota e scegliere il file dopo", lambda: t_empty_media_cue(w))
    check("Schermo intero: Blank e Freeze in uscita", lambda: t_fs_blank_freeze(w))
    check("Matrice audio: fase invertita dei canali d\u2019ingresso", lambda: t_matrix_phase(w))
    check("GO su «Stop gruppo» + «Sposta il playhead»: il playhead resta dove l\u2019ha messo il comando", lambda: t_go_playhead_command(w))
    check("Playhead segue la selezione: clic, doppio clic, pulsante", lambda: t_playhead_follows(w))
    check("Gain d'ingresso a zone: Maiusc+trascina, finestra, mixer, forma d'onda", lambda: t_in_gain(w))
    check("Normalizza col gain d'ingresso e invito a rifarla", lambda: t_normalize_in_gain(w))
    check("Segnale di prova nelle impostazioni audio", lambda: t_test_signal(w))
    check("Play da un marker: scorciatoia, MIDI, OSC, pulsante e cue Comando", lambda: t_marker_triggers(w))
    check("Cue attive: Start at / Stop at per tutte le cue", lambda: t_play_range(w))
    check("Video senza traccia audio: scorre (precaricato e no)", lambda: t_video_no_audio(w))
    check("Normalizza: LUFS delle cue, correzione relativa del volume, misuratore in tempo reale", lambda: t_normalize(w))
    check("durante il play: ispettore fermo sulla cue scelta, marker creati e spostati, «Ricomincia da qui»", lambda: t_markers_live(w))
    check("schermo 1366×768: la finestra non esce dallo schermo", lambda: t_small_screen(w))
    check("Controllo bus sovrapposti: voci proprie, vince la più recente; mandate che sfumano col preset", lambda: t_bus_control_overlap(w))
    check("bus dal vivo: valori in uso nelle finestre, modifiche che valgono subito; preset con le mandate", lambda: t_bus_live_edit(w))
    check("delay con pitch per ripetizione (in su e in giù), solo uscita, glissando con Controllo bus", lambda: t_delay_pitch(w))
    check("buffer da 128 e 256 campioni (stesso suono, effetti compresi) e finestra di uscita mai 1×1", lambda: t_small_buffers(w))
    check("lista: trascina su altri PANEL e GRID; Opzioni e BLIND non allargano il GRID", lambda: t_list_drop_other_lists(w))
    check("rotazione di video e immagini", lambda: t_rotation(w))
    check("GRID: pulsanti Pushbutton e Toggle, cue al rilascio", lambda: t_grid_push_toggle(w))
    check("le cue Memo non partono con il GO", lambda: t_memo_skip(w))
    check("WAV letti anche senza ffmpeg", t_wav_without_ffmpeg)
    check("lingue: italiano, inglese, sloveno", t_languages)
    check("ispettore: tab, preset audio+video, Solo trigger, dimensione, deformazione, crop con Ctrl", lambda: t_inspector_layout(w))
    check("avviso iniziale e indirizzi dell'interfaccia web", t_notice_and_addresses)
    check("annulla / ripeti, cronologia e versioni dello show", lambda: t_history_versions(w))
    check("export / import bundle (ZIP con show e file)", lambda: t_bundle(w))
    check("trigger da eventi: ducking sopra / sotto soglia", lambda: t_event_triggers(w))
    check("ritorno MIDI verso i controller (anelli, fader, LED)", lambda: t_midi_feedback(w))
    check("interfaccia web accesa / spenta dalla casella, QR grigio da spenta", lambda: t_web_toggle(w))
    w.show_data.dirty = False
    w.close()
    check("master + ridondanza: comandi, modifiche, heartbeat", t_cluster_redundancy)
    check("istanze: file grande su rete lenta, Esci dalla modalità slave", t_cluster_slow_transfer)
    check("ridondanza collegata mentre il master suona: cue al punto del master, pause, scostamenti",
          t_cluster_join_align)
    check("ridondanza: fader della matrice, curva e loop modificati sul master valgono subito", t_cluster_live_edit)
    check("istanze: accesso per PANEL / GRID, messaggi (anche web), disconnessione, trigger slave", t_cluster_perms_chat)
    check("istanze: programmi collegati via OSC avvisati del nuovo master", t_cluster_osc_clients)
    print(f"\n{'Tutto bene' if not FAILED else f'{len(FAILED)} prove fallite: ' + ', '.join(FAILED)}")
    # come il programma: niente demolizione finale degli oggetti Qt (a volte crasha a test già finiti)
    shutil.rmtree(_TEST_HOME, True)
    from cuevivo.system import hard_exit
    hard_exit(len(FAILED))
