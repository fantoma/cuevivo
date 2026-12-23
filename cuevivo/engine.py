"""Controller della riproduzione: GO, catene di cue, istanze in esecuzione."""
from .i18n import tr
import math
import time
import numpy as np

from PySide6.QtCore import QObject, QTimer, Qt, Signal
from PySide6.QtGui import QImage
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer

from .audio_engine import Voice, build_gains
from .media import SR, Envelope, curve_arrays, curve_gain, curve_value, fmt_time, in_gain_arrays
from . import keyframes as kf
from .model import db_to_lin
from .remote import osc_send

MAX_CHAIN = 500


class CueView:
    """Vista di una cue per l'istanza in riproduzione.

    Legge i valori dalla cue (così le modifiche fatte nell'ispettore si vedono dal vivo), tranne
    quelli sovrascritti da un «Cambia preset», che valgono solo per questa esecuzione."""

    def __init__(self, cue):
        self.__dict__["_cue"] = cue
        self.__dict__["_ov"] = {}

    def __getattr__(self, k):
        ov = self.__dict__["_ov"]
        return ov[k] if k in ov else getattr(self.__dict__["_cue"], k)

    def override(self, k, v):
        self.__dict__["_ov"][k] = v


class Instance:
    # fattori dal vivo: fader MIDI (live_*) e crossfade (xf_*), moltiplicati a volume e opacità
    live_gain = 1.0
    live_op = 1.0
    xf_gain = 1.0
    xf_op = 1.0
    marker_hold = None      # ferma su un marker «Pause Cue»: «go» (riparte col GO) o «active» (col ▶ delle cue attive)

    def live_edit(self):
        """La cue è stata modificata nell'ispettore mentre suona (curva di volume, volume…)."""

    def exit_loop(self):
        """Cue «Esci dal loop»: finito il giro in corso prosegue fino a OUT. False se non c'è un loop."""
        return False

    def __init__(self, ctrl, cue, cascade):
        self.ctrl = ctrl
        self.cue = cue
        self.key = cue.id
        self.cascade = cascade
        self.paused = False
        self.done = False
        self.user_stopped = False
        self.elapsed = 0.0
        self.started_at = ctrl.clock
        # avviata da una Playlist: suona una volta sola, anche se la cue ha il loop
        self.no_loop = getattr(ctrl, "_play_once", None) == cue.id or stinger_once(ctrl, cue)
        # BLIND: cue di un GRID in prova cieca: tutto funziona (tempi, barre, vumeter) ma niente audio né video
        blind = getattr(ctrl, "blind_lists", None)
        self.blind = False
        if blind:
            lst, _i = ctrl.show.list_of(cue.id)
            self.blind = lst is not None and lst.id in blind
        # ducking: la cue e i gruppi che la contengono (vale il primo con una riduzione)
        self._duck_chain = [cue]
        seen = {cue.id}
        gid = getattr(cue, "group", "")
        while gid and gid not in seen and len(self._duck_chain) < 16:
            seen.add(gid)
            g = ctrl.show.by_id(gid) if getattr(ctrl, "show", None) is not None else None
            if g is None:
                break
            self._duck_chain.append(g)
            gid = getattr(g, "group", "")
        pend = getattr(ctrl, "_xf_incoming", None)
        if pend is not None and pend == cue.id:      # cue che entra con un crossfade: parte da zero
            self.xf_gain = 0.0
            self.xf_op = 0.0

    @property
    def loop_on(self):
        return bool(self.cue.loop) and not self.no_loop

    @property
    def pfl(self):
        """Preascolto: la cue (o un gruppo che la contiene) va solo alla scheda del preascolto."""
        pv = getattr(getattr(self.ctrl, "audio", None), "preview", None)
        return bool(pv and pv.get("enabled")) and any(getattr(c, "pfl", False) for c in self._duck_chain)

    @property
    def duck_db(self):
        """Riduzione del ducking (dB) di questa esecuzione: quella della cue o del gruppo più vicino."""
        for c in self._duck_chain:
            d = float(getattr(c, "duck_db", 0.0) or 0.0)
            if d > 0:
                return d
        return 0.0

    def duck_gain(self):
        return self.ctrl.audio.duck.gain(self.duck_db)

    @property
    def trim_gain(self):
        return self.live_gain * self.xf_gain

    @property
    def out_trim_gain(self):
        """OUT TRIM della cue (manopola nella scheda Audio, lo imposta Normalizza): guadagno lineare."""
        ot = float(getattr(self.cue, "out_trim_db", 0.0) or 0.0)
        return db_to_lin(ot) if ot else 1.0

    @property
    def trim_op(self):
        return 0.0 if self.blind else self.live_op * self.xf_op

    # interfaccia
    def start(self, silent=False):
        pass

    def tick(self, now, dt):
        if not self.paused:
            self.elapsed += dt

    def stop(self, fade=0.0):
        self.user_stopped = True
        self.finish()

    def pause(self, on):
        self.paused = on

    def fade_to(self, gain, opacity, dur, shape, stop_after):
        pass

    def total(self):
        """Durata totale in secondi, None se infinita/sconosciuta."""
        return 0.0

    def position(self):
        return self.elapsed

    def seek_to(self, t):
        """Porta l'esecuzione a «t» secondi dall'avvio (per allinearsi al master in ridondanza)."""
        self.elapsed = max(0.0, float(t))

    def finish(self):
        if not self.done:
            try:                     # posizione alla fine (chi la memorizza, come le cue di testo, la ritrova)
                self.end_pos = float(self.position())
            except Exception:  # noqa: BLE001
                self.end_pos = None
            self.done = True
            self.cleanup()
            self.ctrl._finished(self)

    def cleanup(self):
        pass

    def progress(self):
        t = self.total()
        if not t:
            return None
        return max(0.0, min(1.0, self.elapsed / t))


# ------------------------------------------------------------------ preset / keyframe

VIS_MORPH = ("crop_l", "crop_t", "crop_r", "crop_b", "rotation", "off_x", "off_y", "scale", "scale_x", "scale_y")


def _warp_list(w):
    w = [list(map(float, p)) for p in (w or [])]
    return (w + [[0.0, 0.0]] * 4)[:4]


class Morph:
    """Transizione dei valori visivi (crop, posizione, scala, prospettiva) di un'istanza verso un preset."""

    def __init__(self, view, pv, dur, shape, keys=VIS_MORPH):
        self.view = view
        self.start = {k: float(getattr(view, k)) for k in keys if k in pv}
        self.end = {k: float(pv[k]) for k in self.start}
        self.w0 = _warp_list(getattr(view, "warp", None))
        self.w1 = _warp_list(pv.get("warp")) if "warp" in pv else None
        self.dur = max(0.0, dur)
        self.shape = "linear" if shape == "db" else shape
        self.elapsed = 0.0
        self.done = False
        if "fit" in pv:
            view.override("fit", pv["fit"])
        for k in kf.VIS_SWITCH:                              # maschera: cambia subito (non si anima)
            if k in pv:
                view.override(k, pv[k])
        self._apply(0.0 if self.dur > 0 else 1.0)

    def _apply(self, t):
        from .media import fade_shape
        f = float(fade_shape(t, self.shape))
        for k in self.start:
            self.view.override(k, self.start[k] + (self.end[k] - self.start[k]) * f)
        if self.w1 is not None:
            self.view.override("warp", [[a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f]
                                        for a, b in zip(self.w0, self.w1)])

    def step(self, dt):
        if self.done:
            return
        self.elapsed += dt
        t = self.elapsed / self.dur if self.dur > 0 else 1.0
        self._apply(min(1.0, t))
        if t >= 1.0:
            self.done = True


class AudioMorph:
    """Transizione di livello, matrice e volumi delle uscite verso un preset audio (Cambia preset)."""

    def __init__(self, s0, target, name, n_src, dur, shape):
        self.s0, self.target, self.name, self.n_src = s0, target, name, n_src
        self.dur = max(0.0, dur)
        self.shape = "linear" if shape == "db" else shape
        self.elapsed = 0.0

    def step(self, dt):
        self.elapsed += dt

    def __call__(self, n_out):
        from .media import fade_shape
        s1 = kf.audio_values(self.target, self.name, self.n_src, n_out)
        s0 = self.s0 if len(self.s0[2]) == n_out else s1
        f = float(fade_shape(min(1.0, self.elapsed / self.dur) if self.dur > 0 else 1.0, self.shape))
        return kf.interp_audio(s0, s1, f)


class FxMorph:
    """Rack della cue che sfuma verso quello di un preset (Cambia preset, Recall Preset con durata): i parametri
    numerici degli effetti con lo stesso id (guadagni, frequenze, soglie…) sfumano con la forma scelta, il resto
    (acceso/spento, tipo di filtro) cambia subito; se cambiano gli effetti (aggiunti, tolti, riordinati) il rack
    del preset vale subito, come per i bus."""

    def __init__(self, s0, s1, dur, shape):
        import copy as _copy
        self.s1 = _copy.deepcopy(s1 or [])
        self.cur = {"fx": _copy.deepcopy(s0 or [])}
        self.dur = max(0.0, float(dur))
        self.shape = "linear" if shape == "db" else (shape or "scurve")
        self.elapsed = 0.0
        diff = _spec_diff(self.cur, {"fx": self.s1})
        self.lanes = [(p, x, y) for p, x, y in diff if _is_num(x) and _is_num(y)]
        for p, x, y in diff:
            if not (_is_num(x) and _is_num(y)) and not _spec_set(self.cur, p, y):
                self.cur = {"fx": _copy.deepcopy(self.s1)}
                self.lanes = []
                break
        self.step(0.0)

    def step(self, dt):
        from .media import fade_shape
        self.elapsed += dt
        f = 1.0 if self.dur <= 0 else min(1.0, max(0.0, self.elapsed / self.dur))
        k = float(fade_shape(f, self.shape))
        for p, x, y in self.lanes:
            _spec_set(self.cur, p, y if k >= 1.0 else x + (y - x) * k)

    @property
    def done(self):
        return self.dur <= 0 or self.elapsed >= self.dur

    def value(self):
        import copy as _copy
        return _copy.deepcopy(self.s1) if self.done else _copy.deepcopy(self.cur["fx"])


class SendsMorph:
    """Mandate ai bus che sfumano verso quelle di un preset (Cambia preset con durata)."""

    def __init__(self, s0, s1, dur, shape):
        import copy as _copy
        self.s0, self.s1 = _copy.deepcopy(s0 or []), _copy.deepcopy(s1 or [])
        self.dur = max(0.0, float(dur))
        self.shape = "linear" if shape == "db" else (shape or "scurve")
        self.elapsed = 0.0

    def step(self, dt):
        self.elapsed += dt

    @property
    def done(self):
        return self.dur <= 0 or self.elapsed >= self.dur

    def value(self):
        from .media import fade_shape
        if self.done:
            return [dict(x) for x in self.s1]
        f = float(fade_shape(min(1.0, self.elapsed / self.dur), self.shape))
        return kf.lerp_sends(self.s0, self.s1, f)


def start_preset(inst, target, vis_name, aud_name, dur, shape):
    """«Cambia preset»: porta un'istanza in esecuzione verso un preset della sua cue. La corsia
    interessata smette di seguire i keyframe e parte dal valore che ha in quel momento."""
    if getattr(inst, "morph_to", None) is not None and target.type == "clock":
        # orologio: il nome del preset arriva in vis_name (o in aud_name per le cue scritte a mano)
        p = target.preset_dict("clock").get(vis_name or aud_name)
        if p is not None:
            inst.morph_to(p, dur, shape)
        return
    if isinstance(inst, GroupInstance):
        # gruppo: correzione dell'immagine del gruppo (anche l'opacità, che sfuma con gli altri valori)
        if vis_name and getattr(inst, "view", None) is not None:
            pv = target.preset_dict("visual").get(vis_name) or {}
            inst.morph = Morph(inst.view, pv, dur, shape, VIS_MORPH + ("opacity",))
        return
    voice = getattr(inst, "voice", None)
    if aud_name:
        pa = target.preset_dict("audio").get(aud_name) or {}
        if "curve" in pa and hasattr(inst, "set_curves"):
            inst.set_curves(dur, shape, volume=pa["curve"])     # curva di volume del preset (sfuma nella durata)
        if "fx" in pa or "sends" in pa:          # rack e mandate del preset: sfumano nella durata
            import copy as _copy
            cur_sends = inst._sends_spec() if hasattr(inst, "_sends_spec") else []
            new_sends = _copy.deepcopy(pa["sends"]) if "sends" in pa else None
            fxm = None
            if "fx" in pa and dur > 0 and hasattr(inst, "_fx_spec"):
                fxm = FxMorph(inst._fx_spec(), pa["fx"], dur, shape)
            inst._fx_morph = fxm
            inst._fx_override = (fxm.value() if fxm is not None else
                                 _copy.deepcopy(pa["fx"]) if "fx" in pa else None,
                                 _copy.deepcopy(cur_sends) if new_sends is not None and dur > 0 else new_sends)
            inst._sends_morph = SendsMorph(cur_sends, new_sends, dur, shape) \
                if new_sends is not None and dur > 0 else None
        if voice is not None and voice.n_out():
            n_out = voice.n_out()
            cur = inst._aud_override(n_out) if inst._aud_override else \
                kf.audio_values(target, kf.BASE, voice.n_src, n_out)
            inst.kf_aud_off = True
            inst._aud_override = AudioMorph(cur, target, aud_name, voice.n_src, dur, shape)
        elif target.type in ("audio", "video"):        # video con il lettore di sistema
            pa = target.preset_dict("audio").get(aud_name) or {}
            inst.fade_to(db_to_lin(float(pa.get("level_db", target.level_db))), None, dur, shape, False)
    view = getattr(inst, "view", None)
    if vis_name and view is not None:
        pv = target.preset_dict("visual").get(vis_name) or {}
        inst.kf_vis_off = True
        inst._live_vis_name = vis_name
        env = getattr(inst, "env_op", None)
        if env is not None and inst.kf_op_ratio != 1.0:      # l'opacità riparte dal valore attuale
            env.set(min(1.0, env.get(inst.ctrl.clock) * inst.kf_op_ratio))
            inst.kf_op_ratio = 1.0
        if "opacity" in pv:
            inst.fade_to(None, float(pv["opacity"]), dur, shape, False)
        if "op_curve" in pv and hasattr(inst, "set_curves"):
            inst.set_curves(dur, shape, opacity=pv["op_curve"])  # curva di opacità del preset (video)
        inst.morph = Morph(view, pv, dur, shape)


def opacity_at(cue, state, pos, duration=0.0):
    """Opacità della cue al tempo pos del file, come in riproduzione: valore della cue (o dei keyframe, in
    state), curva dei punti di opacità e fade in/out. Per l'anteprima del fotogramma sotto il cursore."""
    op = float(getattr(state, "opacity", cue.opacity))
    pts = getattr(cue, "op_curve", None) or []
    if cue.type == "video" and pts:
        base = float(cue.opacity)
        cv = max(0.0, min(1.0, curve_value(curve_arrays(pts), pos)))
        op = cv * (op / base if base > 1e-3 else 1.0)
    if cue.type == "video":
        start = float(cue.start or 0)
        end = float(cue.end) if cue.end and cue.end > 0 else (float(duration) if duration else None)
        fi, fo = float(cue.fade_in or 0), float(cue.fade_out or 0)
        if fi > 0 and pos < start + fi:
            op *= max(0.0, (pos - start) / fi)
        if fo > 0 and end is not None and pos > end - fo:
            op *= max(0.0, (end - pos) / fo)
    return max(0.0, min(1.0, op))


def markers_state(cue, base, pos, duration=0.0):
    """Stato visivo al tempo pos del file con gli effetti dei marker «Recall Preset» già passati (o in corso
    di fade), sopra lo stato dei keyframe «base». Per l'anteprima al cursore, come in riproduzione."""
    from .markers import marker_window
    from .media import fade_shape
    ms = [m for m in (getattr(cue, "markers", None) or []) if (m.get("action") == "preset" and m.get("preset")
                                                                  and m["preset"] in cue.preset_dict("visual"))]
    if not ms or cue.type != "video":
        return base
    start = float(cue.start or 0)
    end = float(cue.end) if cue.end and cue.end > 0 else (float(duration) if duration else pos + 1e6)
    allm = getattr(cue, "markers", None) or []
    wins = []
    for m in ms:
        try:
            at, dur = marker_window(allm, m, start, end)
        except (TypeError, ValueError, AttributeError):
            continue
        if at <= pos + 1e-9:
            wins.append((at, dur, m))
    if not wins:
        return base
    vals = {k: float(getattr(base, k)) for k in kf.VIS_NUM}
    warp = [list(map(float, p)) for p in (getattr(base, "warp", None) or [[0, 0]] * 4)]
    fit = base.fit
    sw = {k: getattr(base, k, None) for k in kf.VIS_SWITCH}
    last = None
    for at, dur, m in sorted(wins, key=lambda w: w[0]):
        pv = cue.preset_dict("visual")[m["preset"]]
        f = 1.0 if dur <= 0 else max(0.0, min(1.0, (pos - at) / dur))
        f = float(fade_shape(f, "linear" if m.get("shape") == "db" else (m.get("shape") or "scurve")))
        for k in kf.VIS_NUM:
            if k in pv:
                vals[k] = vals[k] + (float(pv[k]) - vals[k]) * f
        if "warp" in pv:
            w1 = [list(map(float, p)) for p in pv["warp"]]
            warp = [[a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f] for a, b in zip(warp, w1)]
        if "fit" in pv and f >= 1.0:
            fit = pv["fit"]
        for k in kf.VIS_SWITCH:
            if k in pv:
                sw[k] = pv[k]
        last = (m, f)
    view = CueView(cue)
    for k in kf.VIS_NUM:
        view.override(k, vals[k])
    view.override("warp", warp)
    view.override("fit", fit)
    for k in kf.VIS_SWITCH:
        view.override(k, sw[k])
    view.active = getattr(base, "active", ("", "", 0))
    view.marker = last
    return view


def state_at(cue, T):
    """Stato visivo della cue al tempo T secondo i keyframe (per l'anteprima nella scheda crop: è lo
    stesso calcolo della riproduzione). Restituisce la cue se a quel tempo valgono i valori base."""
    st = kf.visual_state(cue, T)
    if st is None:
        return cue
    vals, na, nb, f = st
    if kf.is_base(na, nb, f):
        return cue
    view = CueView(cue)
    for k in kf.VIS_NUM:
        view.override(k, vals[k])
    view.override("warp", vals["warp"])
    view.override("fit", vals["fit"])
    for k in kf.VIS_SWITCH:
        view.override(k, vals[k])
    view.active = (na, nb, f)
    return view


def stinger_once(ctrl, cue):
    """PRE di un gruppo Stinger con la cue che parte «alla fine»: suona una volta (il loop non vale), altrimenti
    la cue non partirebbe mai."""
    if not getattr(cue, "is_link", False) or cue.st_role != "pre" or not cue.group:
        return False
    try:
        hdr = ctrl.show.by_id(cue.group)
    except Exception:
        return False
    return hdr is not None and hdr.group_mode == "stinger" and hdr.st_pre_start == "after"


def go_xfade_time(cue):
    """Tempo di ingresso di una cue (per «GO esegue crossfade»): fade in dell'audio o dell'immagine, il più lungo;
    per i testi la loro dissolvenza."""
    if cue.type == "text":
        return max(0.0, float(cue.text_fade or 0))
    t = float(cue.fade_in or 0)
    if cue.type == "video":
        try:
            t = max(t, float(cue.video_fades()[0] or 0))
        except Exception:
            pass
    return max(0.0, t)


def _goable(cue):
    """La cue parte con il GO? No per «Solo trigger», per quelle che seguono la precedente e per i Memo, che
    sono solo note per l'operatore (estetiche)."""
    return cue.trigger == "manual" and cue.type != "memo"


def _live_level(inst):
    """Volume della cue cambiato nell'ispettore da quando suona? → nuovo guadagno lineare, altrimenti None
    (così un Fade o un keyframe in corso non viene sovrascritto da una modifica alla sola curva)."""
    lvl = float(inst.cue.level_db)
    last = getattr(inst, "_live_db", None)
    inst._live_db = lvl
    if last is None or abs(last - lvl) < 1e-6:
        return None
    return db_to_lin(lvl)


class KeyframeMixin:
    """Applica i keyframe (corsie immagine e audio) al tempo della cue in riproduzione."""
    morph = None
    kf_op_ratio = 1.0

    def _init_kf(self):
        self.morph = None
        self.kf_vis_off = False
        self.kf_aud_off = False
        self.kf_op_ratio = 1.0
        self.kf_level_ratio = 1.0
        self._aud_override = None
        self._kf_T = 0.0
        self._mk_pos = None
        self._mk_jump = None        # salto in corso: (posizione del file attesa, scadenza)
        self._mk_applied = set()    # corsie («audio», «visual») cambiate da un marker Recall Preset

    def cue_time(self):
        return self.elapsed

    def _tick_markers(self):
        """Azioni dei marker dell'utente (Recall Preset, Call Cue…) quando la riproduzione li supera."""
        self.marker_hold = None                          # sta suonando: non è più ferma su un marker
        dest = getattr(self, "_mk_dest", None)
        if dest is not None:                             # ripartita dopo «vai al marker»: azione della destinazione
            self._mk_dest = None
            self._marker_action(dest)
        ms = getattr(self.cue, "markers", None)
        if not ms or self.cue.type not in ("audio", "video"):
            return
        try:
            pos = float(self.position())
        except Exception:
            return
        jump = getattr(self, "_mk_jump", None)
        if jump is not None:
            # dopo un salto i marker saltati non scattano: si aspetta che la posizione arrivi al punto
            # (il video ci mette qualche istante), poi si ricostruisce lo stato dei Recall Preset già passati
            target, deadline, t0 = jump
            # arrivata al punto (anche se nel frattempo è andata avanti: con un sistema lento il primo
            # controllo può arrivare dopo un po')
            near = target - 0.25 <= pos <= target + max(0.0, self.ctrl.clock - t0) + 0.25
            if not near and self.ctrl.clock < deadline:
                self._mk_pos = None
                return
            self._mk_jump = None
            arrive = min(pos, target) if near else pos
            # un marker proprio sul punto di arrivo scatta (non quello di destinazione di un «vai al marker»)
            skip = getattr(self, "_mk_skip_arrival", False)
            self._mk_skip_arrival = False
            self._mk_pos = arrive + (0.0005 if skip else -0.001)
            self._markers_rebuild(arrive)
            prev = self._mk_pos
        else:
            prev = getattr(self, "_mk_pos", None)
        if prev is None:
            prev = float(self.cue.start or 0) - 0.001          # un marker sull'IN scatta all'avvio
        from .markers import LOOP_BACK_MIN
        if pos < prev and prev - pos < LOOP_BACK_MIN:
            return                                             # audio non ancora ripartito: si aspetta
        self._mk_pos = pos
        from .markers import due_markers
        for m, dur in due_markers(self._marker_items(pos), prev, pos):
            self._marker_action(m, dur)
            if (m.get("action") or "none") in ("pause", "pause_goto", "goto"):
                break                                          # ferma o spostata su un altro marker: i successivi no

    def _marker_items(self, pos):
        """[(inizio, durata, marker)] dei marker della cue, nel tempo del file."""
        from .markers import marker_window
        c = self.cue
        ms = getattr(c, "markers", None) or []
        start = float(c.start or 0)
        end = float(c.end) if c.end and c.end > 0 else float(
            (self.ctrl.loader.info.get(c.file) or {}).get("duration") or 0) or pos + 1e6
        items = []
        for m in ms:
            try:
                at, dur = marker_window(ms, m, start, end)
            except (TypeError, ValueError, AttributeError):
                continue
            items.append((at, dur, m))
        return items

    def markers_jumped(self, file_pos=None, applied=False):
        """Chiamata dopo un salto (Ricomincia da qui, trascinamento, allineamento al master): i marker tra il
        punto di partenza e quello di arrivo non scattano (né in avanti né indietro), e lo stato dei Recall
        Preset si ricostruisce come se la cue avesse suonato fino a lì. file_pos: posizione del file attesa.
        applied: il salto è già avvenuto (audio nel motore): lo stato si ricostruisce subito."""
        if not getattr(self, "_mk_skip_arrival", False):
            self._mk_dest = None                   # spostata altrove a mano: l'azione in attesa della destinazione decade
        if file_pos is None:
            try:
                file_pos = float(self.position())
            except Exception:
                return
        if applied:
            self._mk_jump = None
            self._mk_pos = float(file_pos) - 0.001           # un marker proprio sul punto di arrivo scatta
            if getattr(self.cue, "markers", None) and self.cue.type in ("audio", "video"):
                self._markers_rebuild(float(file_pos))
            return
        self._mk_jump = (float(file_pos), self.ctrl.clock + 3.0, self.ctrl.clock)  # video: fino a 2,5 s
        self._mk_pos = None

    def _markers_rebuild(self, pos):
        """Stato dei marker Recall Preset al tempo pos del file: per l'audio e per l'immagine vale l'ultimo
        marker già passato (con la parte di sfumatura che resta); se non ce n'è nessuno e un marker aveva
        cambiato qualcosa, si torna ai valori della cue (e ai keyframe)."""
        c = self.cue
        applied = getattr(self, "_mk_applied", None)
        if applied is None:
            applied = self._mk_applied = set()
        last = {}
        for at, dur, m in sorted(self._marker_items(pos), key=lambda x: x[0]):
            if at >= pos - 0.001 or m.get("action") != "preset" or not m.get("preset"):
                continue
            n = m["preset"]
            for kind in ("audio", "visual"):
                if n in c.preset_dict(kind):
                    last[kind] = (at, dur, m)
        for kind in ("audio", "visual"):
            if kind in last:
                at, dur, m = last[kind]
                rest = max(0.0, at + dur - pos)
                start_preset(self, c, m["preset"] if kind == "visual" else "",
                             m["preset"] if kind == "audio" else "", rest, m.get("shape") or "scurve")
                applied.add(kind)
            elif kind in applied:
                self._markers_revert(kind)
                applied.discard(kind)

    def _markers_revert(self, kind):
        """Toglie l'effetto dei Recall Preset dei marker su una corsia: tornano i valori della cue."""
        c = self.cue
        if hasattr(self, "set_curves"):
            self.set_curves(**({"volume": None} if kind == "audio" else {"opacity": None}))
        if kind == "audio":
            self.kf_aud_off = False
            self._aud_override = None
            self._fx_override = None
            self._sends_morph = None
            self._fx_morph = None
            if getattr(self, "voice", None) is None and c.type == "video":
                self.fade_to(db_to_lin(c.level_db), None, 0.0, "linear", False)
        else:
            self.morph = None
            self.kf_vis_off = False
            view = getattr(self, "view", None)
            if view is not None:
                ov = view.__dict__["_ov"]
                for k in list(VIS_MORPH) + ["warp", "fit"] + list(kf.VIS_SWITCH):
                    ov.pop(k, None)
            self.kf_op_ratio = 1.0
            self.fade_to(None, float(c.opacity), 0.0, "linear", False)

    def _marker_action(self, m, dur=None):
        if dur is None:
            dur = float(m.get("fade", 0) or 0)
        act = m.get("action") or "none"
        c = self.cue
        if act == "preset" and m.get("preset"):
            n = m["preset"]
            aud = n if n in c.preset_dict("audio") else ""
            vis = n if n in c.preset_dict("visual") else ""
            if aud or vis:
                start_preset(self, c, vis, aud, dur, m.get("shape") or "scurve")
                applied = getattr(self, "_mk_applied", None)
                if applied is None:
                    applied = self._mk_applied = set()
                applied.update(k for k, v in (("audio", aud), ("visual", vis)) if v)
            else:
                self.ctrl.message.emit(tr("Marker «{0}»: la cue non ha il preset «{1}»", m.get("name") or "M", n))
        elif act == "stop":
            # «Stop Cue»: ferma questa cue (destinazione vuota) o quella scelta, con il fade indicato
            tg = self.ctrl.show.resolve_target(m["target"]) if m.get("target") else c
            if tg is None:
                self.ctrl.message.emit(tr("Marker «{0}»: cue «{1}» non trovata", m.get("name") or "M", m["target"]))
            else:
                self.ctrl.stop_cue(tg.id, dur)
        elif act == "cue" and m.get("target"):
            tg = self.ctrl.show.resolve_target(m["target"])
            if tg is None:
                self.ctrl.message.emit(tr("Marker «{0}»: cue «{1}» non trovata", m.get("name") or "M", m["target"]))
            elif tg is not c:
                self.ctrl.trigger(tg, cascade=True)
        elif act in ("pause", "pause_goto"):
            self._marker_pause(m)
        elif act == "goto":
            self._marker_goto(m)

    def _marker_jump(self, m, skip):
        """Sposta la cue sul marker di destinazione di m (senza far scattare i marker in mezzo); l'azione della
        destinazione, se non è in skip, parte al prossimo controllo dei marker (subito se la cue suona, alla
        ripartenza se è in pausa). False se la destinazione non c'è."""
        from .markers import find_marker
        c = self.cue
        tg = find_marker(getattr(c, "markers", None) or [], m.get("goto"))
        if tg is None:
            self.ctrl.message.emit(tr("Marker «{0}»: marker di destinazione non trovato", m.get("name") or "M"))
            return False
        t_file = float(tg.get("t", 0) or 0)
        self._mk_skip_arrival = True
        self.seek_to(max(0.0, t_file - float(c.start or 0)))
        if self._mk_jump is None:                  # audio: il salto è già avvenuto
            self._mk_skip_arrival = False
            self._mk_pos = t_file + 0.0005          # non riscatta da solo: la sua azione è qui sotto
        self._mk_dest = tg if (tg.get("action") or "none") not in skip else None
        return True

    def _marker_goto(self, m):
        """«Vai al marker»: come «Pause Cue e vai al marker» ma senza pausa: la cue salta sul marker scelto e
        continua da lì; l'azione della destinazione (anche una Pause Cue) parte subito. Un'altra «vai al marker»
        sulla destinazione non scatta: niente catene di salti senza fine."""
        if self._marker_jump(m, skip=("pause_goto", "goto", "none")):
            self.ctrl.changed.emit()

    def _marker_pause(self, m):
        """«Pause Cue» (e «Pause Cue e vai al marker»): la cue si ferma (dopo essersi spostata sul marker scelto,
        che esegue la sua azione — Recall Preset, Call Cue, Stop Cue — quando la cue riparte; una sua pausa
        coincide con questa); riparte col ▶ delle cue attive oppure, con «riprende col GO», col GO principale."""
        c = self.cue
        if m.get("action") == "pause_goto":
            # l'azione della destinazione parte quando la cue riparte (una pausa coinciderebbe con questa)
            self._marker_jump(m, skip=("pause", "pause_goto", "none"))
        elif "t" in m:
            # «Pause Cue»: il marker si vede con un po' di ritardo (controllo periodico, buffer della scheda audio:
            # su Windows anche 0,2 s); la cue torna esattamente sul marker, così riparte da lì
            t_file = float(m.get("t", 0) or 0)
            if abs(float(self.position()) - t_file) > 0.005:
                self._mk_skip_arrival = True
                self.seek_to(max(0.0, t_file - float(c.start or 0)))
                if self._mk_jump is None:
                    self._mk_skip_arrival = False
                    self._mk_pos = t_file + 0.0005          # non riscatta
        self.pause(True)
        self.marker_hold = "go" if m.get("resume") == "go" else "active"
        self.ctrl.message.emit(tr("«{0}» in pausa al marker «{1}»: {2}", c.label(), m.get("name") or "M",
                                  tr("GO per riprendere") if self.marker_hold == "go"
                                  else tr("▶ nelle cue attive per riprendere")))
        self.ctrl.changed.emit()

    def _tick_kf(self, dt):
        self._tick_markers()
        T = self.cue_time()
        self._kf_T = T
        c = self.cue
        view = getattr(self, "view", None)
        if self.morph is not None:
            self.morph.step(dt)
        elif not self.kf_vis_off and view is not None:
            st = kf.visual_state(c, T)
            if st is not None:
                vals = st[0]
                for k in VIS_MORPH:
                    view.override(k, vals[k])
                view.override("warp", vals["warp"])
                view.override("fit", vals["fit"])
                for k in kf.VIS_SWITCH:
                    view.override(k, vals[k])
                base = float(c.opacity)
                self.kf_op_ratio = vals["opacity"] / base if base > 1e-3 else vals["opacity"]
            else:
                self.kf_op_ratio = 1.0
        voice = getattr(self, "voice", None)
        cs = getattr(self, "_curves_step", None)
        if cs is not None:
            cs(dt)                                           # curve che sfumano verso quelle di un preset
        fm = getattr(self, "_fx_morph", None)
        if fm is not None:                                   # effetti che sfumano verso un preset
            fm.step(dt)
            ov = self._fx_override
            self._fx_override = (fm.value(), ov[1] if ov is not None else None)
            if fm.done:
                self._fx_morph = None
        sm = getattr(self, "_sends_morph", None)
        if sm is not None:                                   # mandate che sfumano verso un preset
            sm.step(dt)
            ov = self._fx_override
            self._fx_override = (ov[0] if ov is not None else None, sm.value())
            if sm.done:
                self._sends_morph = None
        if isinstance(self._aud_override, AudioMorph):
            self._aud_override.step(dt)
        elif voice is not None:
            if not self.kf_aud_off and kf.track(c, "audio"):
                self._aud_override = lambda n, self=self: kf.audio_state(
                    self.cue, self._kf_T, self.voice.n_src, n)[:3]
                self._fx_override = kf.fx_sends_state(c, T)       # rack e mandate dei preset sui keyframe
            else:
                self._aud_override = None
                if not self.kf_aud_off:
                    self._fx_override = None
        elif c.type == "video" and not self.kf_aud_off:       # lettore di sistema: solo il livello
            st = kf.audio_state(c, T, 1, 2)
            base = db_to_lin(c.level_db)
            self.kf_level_ratio = (db_to_lin(st[0]) / base if base > 1e-6 else 0.0) if st else 1.0


# ------------------------------------------------------------------ audio

class _CurvesMixin:
    """Curve di volume e di opacità di un preset richiamato (Recall Preset, Cambia preset) al posto di quelle della
    cue, finché la corsia non torna ai valori della cue. Con una durata la curva passa da quella in uso a quella del
    preset in dissolvenza (punto per punto, con la forma del fade)."""
    _curve_ov = None                 # {"volume": punti, "opacity": punti}
    _curve_morph = None              # {tipo: [punti di partenza, durata, forma, trascorso]}

    def _curve_own(self, kind):
        ov = self._curve_ov or {}
        if kind in ov:
            return ov[kind] or []
        return (self.cue.curve if kind == "volume" else getattr(self.cue, "op_curve", None)) or []

    def _curve_src(self, kind):
        """Punti in uso adesso (anche a metà di una dissolvenza tra due curve)."""
        to = self._curve_own(kind)
        mo = (self._curve_morph or {}).get(kind)
        if not mo:
            return to
        from .media import fade_shape
        frm, dur, shape, el = mo
        k = float(fade_shape(min(1.0, el / dur) if dur > 0 else 1.0, shape))
        if k >= 1.0:
            return to
        empty = 0.0 if kind == "volume" else float(getattr(self.cue, "opacity", 1.0))   # curva vuota = valore fisso
        ts = sorted({float(t) for t, _v in frm} | {float(t) for t, _v in to})
        if not ts:
            return []

        def val(pts, t):
            if not pts:
                return empty
            pts = sorted((float(a), float(b)) for a, b in pts)
            return float(np.interp(t, [a for a, _b in pts], [b for _a, b in pts]))
        return [[t, val(frm, t) + (val(to, t) - val(frm, t)) * k] for t in ts]

    def set_curves(self, dur=0.0, shape="scurve", **kw):
        """volume=/opacity=: punti del preset (None = di nuovo quelli della cue). Con dur > 0 la curva in uso
        sfuma verso la nuova."""
        import copy as _copy
        ov = dict(self._curve_ov or {})
        morph = dict(self._curve_morph or {})
        for k, pts in kw.items():
            frm = _copy.deepcopy(self._curve_src(k))
            if pts is None:
                ov.pop(k, None)
            else:
                ov[k] = _copy.deepcopy(pts)
            if dur and dur > 0:
                morph[k] = [frm, float(dur), "linear" if shape == "db" else (shape or "scurve"), 0.0]
            else:
                morph.pop(k, None)
        self._curve_ov = ov or None
        self._curve_morph = morph or None
        self._apply_curves()

    def _curves_step(self, dt):
        """Avanza le dissolvenze tra curve (dal tick dei keyframe)."""
        mo = self._curve_morph
        if not mo:
            return
        for k in list(mo):
            mo[k][3] += dt
            if mo[k][3] >= mo[k][1]:
                del mo[k]
        if not mo:
            self._curve_morph = None
        self._apply_curves()

    def _apply_curves(self):
        vol = curve_arrays(self._curve_src("volume"))
        v = getattr(self, "voice", None)
        if v is not None:
            with self.ctrl.audio.lock:
                v.curve = vol
        if hasattr(self, "curve"):
            self.curve = vol                           # video col lettore di sistema
        if hasattr(self, "op_curve"):
            self.op_curve = curve_arrays(self._curve_src("opacity"))


class RoutedVoice(_CurvesMixin):
    """Voce del motore audio con scheda e matrice della cue (aggiornate dal vivo). I keyframe audio e
    i «Cambia preset» sostituiscono livello/matrice/volumi uscite tramite _aud_override."""
    voice = None
    _aud_override = None     # funzione(n_out) -> (livello dB, matrice dB, volumi uscite dB) oppure None
    _fx_override = None      # (rack, mandate) di un «Cambia preset» in corso, o None = quelli della cue
    _fx_sig = None

    def _fx_spec(self):
        ov = self._fx_override
        if ov is not None and ov[0] is not None:
            return ov[0]
        return getattr(self.cue, "fx", None) or []

    def _sends_spec(self):
        ov = self._fx_override
        if ov is not None and ov[1] is not None:
            return ov[1]
        return getattr(self.cue, "sends", None) or []

    def _trims(self):
        """Trim (dB) che ogni bus applica a questa cue, per i bus a cui manda."""
        from .buses import trim_db
        sh = self.ctrl.show
        return {s.get("bus"): trim_db(sh, s.get("bus"), self.cue.id) for s in self._sends_spec() if s.get("bus")}

    def _send_list(self, n_src):
        """Mandate ai bus effetti per il mixer: [(id bus, matrice n_src × 2, pre)] (livello + trim del bus)."""
        out = []
        trims = self._trims()
        for s in self._sends_spec():
            db = s.get("db")
            bid = s.get("bus")
            if not bid or db is None or float(db) <= -60.0:
                continue
            m2 = build_gains(None, None, n_src, 2) * db_to_lin(float(db) + trims.get(bid, 0.0))
            out.append((bid, m2.astype(np.float32), bool(s.get("pre"))))
        return out

    def _apply_fx(self, v):
        """Rack della cue e mandate ai bus sulla voce (all'avvio e quando cambiano dal vivo)."""
        from .dsp import CUE_FX, Rack
        spec = self._fx_spec()
        sig = (repr(spec), repr(self._sends_spec()), repr(sorted(self._trims().items())))
        if sig == self._fx_sig:
            return
        self._fx_sig = sig
        sends = self._send_list(v.n_src)
        v.src_id = self.cue.id
        with self.ctrl.audio.lock:
            if spec:
                if v.fx is None:
                    v.fx = Rack(spec, v.n_src, CUE_FX)
                else:
                    v.fx.update(spec)
            else:
                v.fx = None
            v.sends = sends

    def _loop_xf(self):
        """Crossfade del loop dell'audio in campioni (anche per l'audio dei video)."""
        return int(max(0.0, float(getattr(self.cue, "loop_xfade", 0) or 0)) * SR)

    def _calc_total(self):
        v = self.voice
        if v.looping_forever():
            self._total = None
        else:
            n_loops = max(0, v.loops_left) if v.loop else 0
            self._total = ((v.out_end() - v.start) + n_loops * v.lap_len()) / SR

    def exit_loop(self):
        v = self.voice
        if v is None or not v.loop or v.loops_left == 0:
            return False
        with self.ctrl.audio.lock:
            v.loops_left = 0
            v.stop_after_loop = False
            self._exited_loop = True
            self._calc_total()
        return True

    def live_edit(self):
        """Curva di volume, volume, OUT, marcatori e crossfade del loop cambiati mentre suona: valgono subito."""
        v = self.voice
        if v is None:
            return
        c = self.cue
        curve = curve_arrays(self._curve_src("volume"))
        lvl = _live_level(self)
        with self.ctrl.audio.lock:
            v.set_bounds(c.end, self.loop_on, c.loop_start, c.loop_end)
            v.loop_xf = self._loop_xf()
            if not getattr(self, "_exited_loop", False):
                v.stop_after_loop = bool(getattr(c, "loop_stop", False))
            self._calc_total()
            v.curve = curve
            v.in_gain = in_gain_arrays(getattr(c, "in_gain", None))
            if lvl is not None:
                if v.ramp is None:                  # rampa breve: nessun click cambiando il volume dal vivo
                    v.ramp = [v.env, lvl, 0, int(0.05 * SR), "scurve", False]
                elif not v.ramp[5]:                 # fade in in corso: arriva al nuovo volume
                    v.ramp[1] = lvl

    def _out_dev(self):
        """Scheda su cui suona: quella del preascolto se la cue è in preascolto."""
        if self.pfl:
            return self.ctrl.audio.preview.get("device") or None
        return self.cue.audio_device

    def _gains(self, n_out):
        c = self.cue
        n_src = self.voice.n_src
        trim = self.trim_gain
        if self.pfl:
            from .audio_engine import preview_matrix
            pv = self.ctrl.audio.preview
            return preview_matrix(n_src, n_out, int(pv.get("ch_l", 1)), int(pv.get("ch_r", 2))) * trim
        ov = self._aud_override(n_out) if self._aud_override else None
        if ov is None:
            return build_gains(c.matrix, c.out_levels, n_src, n_out, c.phase_inv) * trim
        lvl, mat, lev = ov
        base = db_to_lin(c.level_db)
        # il livello base è già nell'inviluppo della voce: qui va solo il rapporto
        return build_gains(mat, lev, n_src, n_out, c.phase_inv) * \
            (db_to_lin(lvl) / base if base > 1e-6 else 0.0) * trim

    def _start_voice(self, data, silent=False, paused=False, voice=None):
        c = self.cue
        v = voice if voice is not None else Voice(
            data, c.start, c.end, self.loop_on, c.loop_start, c.loop_end, int(c.loop_count or 0),
            db_to_lin(c.level_db), curve_arrays(c.curve), 0.0 if silent else c.fade_in, c.fade_out, gains_fn=None)
        self.voice = v
        v.in_gain = in_gain_arrays(getattr(c, "in_gain", None))   # gain d'ingresso (clip gain)
        self._live_db = float(c.level_db)
        v.blind = self.blind               # il mixer calcola il vumeter ma non manda il suono all'uscita
        v.duck_db = self.duck_db
        v.trim_g = v.trim_t = self.out_trim_gain   # OUT TRIM: nel suono della cue (uscite, mandate, misuratori)
        v.pfl = self.pfl
        v.gains_fn = self._gains
        if silent:
            v.env = 0.0
            v.ramp = None
        v.paused = paused
        v.loop_xf = self._loop_xf()
        v.stop_after_loop = bool(getattr(c, "loop_stop", False))
        self._calc_total()
        self._route_sig = self._route_key()
        self._fx_sig = None
        self._apply_fx(v)
        self.ctrl.audio.play(self.key, v, self._out_dev())
        return v

    def _route_key(self):
        c = self.cue
        ov = ""
        if self._aud_override is not None and self.voice is not None and self.voice.n_out():
            lvl, mat, lev = self._aud_override(self.voice.n_out())
            r = lambda x: None if x is None else round(x, 2)
            ov = repr((r(lvl), [[r(x) for x in row] for row in mat], [r(x) for x in lev]))
        pv = repr(sorted(self.ctrl.audio.preview.items())) if self.pfl else ""
        return (c.audio_device, repr(c.matrix), repr(c.out_levels), repr(getattr(c, "phase_inv", [])), c.level_db, ov,
                round(self.trim_gain, 4), pv)

    def _update_route(self):
        if self.voice is not None:
            self.voice.duck_db = self.duck_db
            self.voice.trim_t = self.out_trim_gain      # OUT TRIM dal vivo: il mixer fa la rampa
            self._apply_fx(self.voice)
        k = self._route_key()
        if k != self._route_sig:
            self._route_sig = k
            if self.voice is not None:
                self.voice.pfl = self.pfl
            self.ctrl.audio.route(self.key, self._out_dev(), self._gains)


class AudioInstance(RoutedVoice, KeyframeMixin, Instance):
    def start(self, silent=False):
        data = self.ctrl.loader.audio_now(self.cue.file)
        if not len(data):
            raise RuntimeError(tr("il file non contiene audio"))
        self._init_kf()
        self._start_voice(data, silent)

    def cue_time(self):
        return self.voice.played / SR

    def seek_to(self, t):
        self.ctrl.audio.seek(self.key, max(0.0, float(t)))
        self.elapsed = self.voice.played / SR
        self.markers_jumped(applied=True)            # l'audio è già al punto nuovo

    def tick(self, now, dt):
        v = self.voice
        self.elapsed = v.played / SR
        if not self.paused and not self.ctrl.paused_all:
            self._tick_kf(dt)
        self._update_route()
        if v.done:
            self.finish()

    def stop(self, fade=0.0):
        self.user_stopped = True
        if fade > 0 and not self.paused:
            self.ctrl.audio.stop_voice(self.key, fade)
        else:
            self.finish()

    def pause(self, on):
        self.paused = on
        self.ctrl.audio.pause(self.key, on)

    def fade_to(self, gain, opacity, dur, shape, stop_after):
        if gain is not None:
            self.ctrl.audio.fade(self.key, gain, dur, shape, stop_after)
        elif stop_after:
            self.ctrl.audio.stop_voice(self.key, dur)

    def total(self):
        return self._total

    def position(self):
        return self.voice.position()

    def cleanup(self):
        self.ctrl.audio.remove(self.key)


# ------------------------------------------------------------------ video

_graveyard = []  # oggetti multimediali in attesa di distruzione sicura


def _bury(*objs):
    """Distrugge player/sink dopo un attimo, quando FFmpeg ha smesso di usarli."""
    _graveyard.append(objs)

    def kill():
        if _graveyard:
            for o in _graveyard.pop(0):
                try:
                    o.deleteLater()
                except RuntimeError:
                    pass
    QTimer.singleShot(1500, kill)


class VideoInstance(RoutedVoice, KeyframeMixin, Instance):
    """Video. Con l'audio nel motore Cuevivo (predefinito) l'audio del file passa dal mixer (scheda e
    matrice della cue) e fa da orologio: l'immagine lo segue e viene riallineata se si scosta."""
    layer = None
    SYNC_TOL = 0.15      # scarto video/audio tollerato (s): oltre, il video accelera o rallenta un poco
    SEEK_TOL = 1.0       # scarto oltre il quale il video salta al punto dell'audio (s)
    SEEK_BURST = 3       # salti in SEEK_WINDOW s che non bastano: il decoder non sta al passo, si smette
    SEEK_WINDOW = 10.0

    def start(self, silent=False):
        c = self.cue
        ctrl = self.ctrl
        self.view = CueView(c)
        self._init_kf()
        self.frames = 0
        self.layer = ctrl.comp.add(self.key, int(c.layer), c.fit, cue=self.view)
        self.layer.opacity = 0.0
        info = ctrl.loader.info_now(c.file)
        self.file_dur = float(info.get("duration") or 0.0)
        self.voice = None
        self.synced = False
        self.sync_cool = 0.0
        # statistiche della sincronizzazione video → audio (diagnostica) e stato della correzione
        self.sync_seeks = 0               # salti per riallineare
        self.sync_seek_times = []         # istanti degli ultimi salti
        self.sync_drift = 0.0             # ultimo scarto video − audio (s)
        self.sync_rate = 1.0              # velocità del lettore per recuperare piccoli scarti
        self.sync_hold = 0.0              # fino a quando non si salta più (salti inutili)
        self.sync_giveups = 0
        self.wraps = 0
        self.audio_ended = False
        if c.video_audio != "system" and info.get("has_audio"):
            data = ctrl.loader.audio_now(c.file)
            if len(data):
                # in pausa finché il lettore non mostra il primo fotogramma
                self._start_voice(data, silent, paused=True)
        from .video_deck import VideoDeck
        self.alt = None                       # deck fermo all'inizio del loop (ripetizione senza attesa)
        pre = getattr(ctrl, "video_decks", None)
        deck = pre.take(c.id, c.file, c.start) if (pre is not None and c.preload) else None
        self.preloaded = deck is not None and deck.ready
        if deck is None:
            deck = VideoDeck(c.file, c.start)
        self._use_deck(deck)
        self.aout = None
        if self.voice is None and info.get("has_audio"):
            self.aout = QAudioOutput()
            self.aout.setVolume(0.0)
            self.player.setAudioOutput(self.aout)
        now = ctrl.clock
        lvl = db_to_lin(c.level_db)
        self.env_vol = Envelope(lvl)          # usato solo con il lettore di sistema
        self._live_db = float(c.level_db)
        self.env_op = Envelope(float(c.opacity))
        if silent:
            self.env_vol.set(0.0)
            self.env_op.set(0.0)
        else:
            vfi, _vfo = c.video_fades()               # fade dell'immagine (di serie uguali all'audio)
            if c.fade_in > 0:
                self.env_vol.set(0.0)
                self.env_vol.ramp_to(now, lvl, c.fade_in)
            if vfi > 0:
                self.env_op.set(0.0)
                self.env_op.ramp_to(now, float(c.opacity), vfi)
        self._xf = None                       # crossfade dell'immagine a fine loop in corso
        self._xf_layer = None
        self.curve = curve_arrays(c.curve)
        self.op_curve = curve_arrays(getattr(c, "op_curve", None) or [])      # punti di opacità
        self.seeked = deck.loaded
        self.loops_left = (int(c.loop_count) - 1) if c.loop_count and c.loop_count > 0 else -1
        self.ended = False
        if deck.ready and deck.image is not None:      # precaricato: il primo fotogramma c'è già
            self.layer.image = deck.image
            self.frames = 1
        if self.player.duration() > 0:
            self.file_dur = self.player.duration() / 1000.0
        deck.go()

    # ---------------------------------------------------- deck (lettore + sink)
    def _use_deck(self, deck):
        if getattr(self, "sync_rate", 1.0) != 1.0:
            self.sync_rate = 1.0              # lettore nuovo: parte a velocità normale
        self.deck = deck
        deck.owner = self
        self.player = deck.player
        self.sink = deck.sink
        self.bridge = deck          # compatibilità: «bridge» non è None finché c'è un lettore

    def _deck_status(self, deck, st):
        if self.done or deck is not self.deck:
            return
        if st in (QMediaPlayer.LoadedMedia, QMediaPlayer.BufferedMedia):
            self.seeked = True
        if st == QMediaPlayer.EndOfMedia:
            self.ended = True
        if self.player.duration() > 0:
            self.file_dur = self.player.duration() / 1000.0

    def _deck_frame(self, deck, img):
        if self.done or self.layer is None:
            return
        if deck is not self.deck:
            if deck is self.alt and self._xf_layer is not None:
                self._xf_layer.image = img            # crossfade del loop: l'inizio del loop entra sopra
            return
        self.layer.image = img
        self.frames += 1

    def _deck_error(self, deck):
        if self.done or deck is not self.deck:
            return
        self.ctrl.message.emit(tr("Errore video '{0}': {1}", self.cue.label(), deck.error))
        self.finish()

    def _want_alt(self):
        """Serve un secondo deck fermo all'inizio del loop? (loop di almeno 1 s, precaricamento attivo)"""
        if not self.cue.preload or not self.looping() or self.alt is not None or self.frames == 0:
            return False
        end, ls, le = self._bounds()
        return le - ls >= 1.0 and le < 1e8

    def _loop_swap(self):
        """Ripetizione del loop: parte il deck già fermo all'inizio del loop, l'altro si riarma lì.
        False se il deck di riserva non è pronto (allora si cerca nel file come prima)."""
        alt = self.alt
        if alt is None or not alt.ready:
            return False
        end, ls, le = self._bounds()
        old = self.deck
        self._use_deck(alt)
        if alt.image is not None and self.layer is not None:
            self.layer.image = alt.image
        if self.aout is not None:
            old.player.setAudioOutput(None)
            self.player.setAudioOutput(self.aout)
        self.ended = False
        self.seeked = True
        if not (self.paused or self.ctrl.paused_all):
            alt.go()
        old.player.pause()
        old.arm(ls)
        old.owner = self
        self.alt = old
        self.sync_cool = self.ctrl.clock + 0.8
        return True

    def _video_xf(self):
        """Crossfade dell'immagine a fine loop (s): serve il deck di riserva, quindi «Precarica»."""
        return max(0.0, float(self.cue.video_loop_xfade())) if self.cue.preload else 0.0

    def _xf_start(self, now, pos, le):
        """A fine loop − crossfade: parte il deck fermo all'inizio del loop, su un layer sopra quello della cue
        che sale di opacità; la cue sotto continua fino a fine loop."""
        alt = self.alt
        c = self.cue
        self._xf = {"t0": now, "dur": max(0.04, le - pos)}
        self._xf_layer = self.ctrl.comp.add(self.key + "~xf", int(c.layer), c.fit, cue=self.view)
        self._xf_layer.opacity = 0.0
        if alt.image is not None:
            self._xf_layer.image = alt.image
        if not (self.paused or self.ctrl.paused_all):
            alt.go()

    def _xf_end(self):
        """Fine del crossfade: il deck entrato diventa quello della cue, l'altro si riarma all'inizio del loop."""
        _end, ls, _le = self._bounds()
        alt, old = self.alt, self.deck
        self._xf = None
        if self._xf_layer is not None:
            self.ctrl.comp.remove(self.key + "~xf", self._xf_layer)
            self._xf_layer = None
        self._use_deck(alt)
        if alt.image is not None and self.layer is not None:
            self.layer.image = alt.image
        if self.aout is not None:
            old.player.setAudioOutput(None)
            self.player.setAudioOutput(self.aout)
        self.ended = False
        self.seeked = True
        old.player.pause()
        old.arm(ls)
        old.owner = self
        self.alt = old
        self.sync_cool = self.ctrl.clock + 0.8

    def _bounds(self):
        c = self.cue
        dur = self.file_dur or 1e9
        end = c.end if c.end and c.end > 0 else dur
        end = min(end, dur)
        ls = c.loop_start if c.loop_start and c.loop_start > 0 else c.start
        le = c.loop_end if c.loop_end and c.loop_end > 0 else end
        return end, max(c.start, ls), min(le, end)

    def looping(self):
        return self.loop_on and self.loops_left != 0

    def _audio_master(self):
        return self.voice is not None and not self.audio_ended

    # ---------------------------------------------------- sincronizzazione video → audio
    def _seek_video(self, t):
        self.player.setPosition(int(max(0.0, t) * 1000))
        self.ended = False
        if self.player.playbackState() != QMediaPlayer.PlayingState and not (self.paused or self.ctrl.paused_all):
            self.player.play()
        self.sync_cool = self.ctrl.clock + 0.8

    def seek_to(self, t):
        """Video a «t» secondi dall'avvio: con l'audio nel motore si sposta l'audio (fa da orologio) e il video
        lo segue; prima che il video sia pronto lo spostamento aspetta."""
        t = max(0.0, float(t))
        self.elapsed = t
        if self.voice is not None:
            if not self.synced:
                self._seek_pending = (t, self.ctrl.clock)
                self.markers_jumped(float(self.cue.start or 0.0) + t)
                return
            self.ctrl.audio.seek(self.key, t)
            self._seek_video(self.voice.pos / SR)
            self.markers_jumped(self.voice.pos / SR, applied=True)
        elif getattr(self, "player", None) is not None:
            self._seek_video(float(self.cue.start or 0.0) + t)
            self.markers_jumped(float(self.cue.start or 0.0) + t)

    def _sync(self, now):
        v = self.voice
        vpos = self.player.position() / 1000.0
        if not self.synced:
            ready = (self.frames > 0 and self.seeked
                     and self.player.playbackState() == QMediaPlayer.PlayingState
                     and vpos >= self.cue.start - 0.05)
            if ready or self.elapsed > 2.5:     # dopo 2,5 s parte comunque
                v.pos = min(max(v.start, int(vpos * SR)), max(v.start, v.end - 1)) if ready else v.start
                v.paused = self.paused
                self.synced = True
                self.sync_cool = now + 0.5
                pend = getattr(self, "_seek_pending", None)
                if pend is not None:              # spostamento chiesto prima che il video fosse pronto
                    self._seek_pending = None
                    t = pend[0] + max(0.0, now - pend[1])
                    self.ctrl.audio.seek(self.key, t)
                    self.elapsed = t
                    self._seek_video(v.pos / SR)
                    self.markers_jumped(v.pos / SR, applied=True)
            return
        if v.wraps != self.wraps:             # l'audio è ripartito dall'inizio del loop
            self.wraps = v.wraps
            if self._xf is not None:
                self._xf_end()                    # l'immagine era già in crossfade: prosegue da lì
            elif not self._loop_swap():
                self._seek_video(v.pos / SR)
            return
        if self._xf is not None:
            return                                # durante il crossfade dell'immagine niente riallineamenti
        if self.paused or self.ctrl.paused_all or now < self.sync_cool:
            return
        # tempo dell'audio che si sta sentendo ora (il mixer è avanti della latenza della scheda)
        a_t = v.pos / SR - self.ctrl.audio.latency(v.out_key)
        d = vpos - a_t
        self.sync_drift = d
        if self.ended and vpos < a_t:
            return
        if abs(d) > self.SEEK_TOL and now >= self.sync_hold:
            # scarto grande: salto al punto dell'audio. Se i salti si ripetono senza risolvere (decodifica più
            # lenta del video), saltare peggiora soltanto: per un po' si lascia correre, solo con la velocità
            recent = [t for t in self.sync_seek_times if now - t < self.SEEK_WINDOW]
            if len(recent) >= self.SEEK_BURST:
                self.sync_hold = now + self.SEEK_WINDOW
                self.sync_giveups += 1
                if self.sync_giveups == 1:
                    self.ctrl.message.emit(tr("Video «{0}»: la decodifica non sta al passo, l'immagine resta "
                                              "indietro rispetto all'audio (vedi Aiuto › Diagnostica)",
                                              self.cue.label()))
                return
            self._set_sync_rate(1.0)
            self.sync_seeks += 1
            self.sync_seek_times = recent + [now]
            self._seek_video(a_t + 0.03)
            return
        if abs(d) > self.SYNC_TOL:
            # scarto piccolo: niente salti (si vedrebbero), il video va un poco più veloce o più lento
            # finché non torna in pari (al più ±8 %, non si nota)
            self._set_sync_rate(1.0 - max(-0.08, min(0.08, d * 0.25)))
        elif abs(d) < self.SYNC_TOL * 0.5:
            self._set_sync_rate(1.0)

    def _set_sync_rate(self, rate):
        rate = round(float(rate), 2)
        if abs(rate - self.sync_rate) < 0.005:
            return
        self.sync_rate = rate
        try:
            self.player.setPlaybackRate(rate)
        except RuntimeError:
            pass

    def tick(self, now, dt):
        if self.done:
            return
        if not self.paused and not self.ctrl.paused_all:
            self.elapsed += dt
            self._tick_kf(dt)
        c = self.cue
        end, ls, le = self._bounds()
        if self._want_alt():
            from .video_deck import VideoDeck
            self.alt = VideoDeck(c.file, ls)
            self.alt.owner = self
        if self._audio_master():
            v = self.voice
            self._update_route()
            self._sync(now)
            if v.done:
                if self.user_stopped:
                    self.finish()
                    return
                # l'audio è finito: se il video ha ancora immagini (traccia audio più corta) continua da solo
                vpos = self.player.position() / 1000.0
                if end - vpos > 0.3 and not self.ended:
                    self.audio_ended = True
                else:
                    self.finish()
                    return
            pos = v.pos / SR
            looping = v.loop and v.loops_left != 0
        else:
            pos = self.player.position() / 1000.0
            if self.looping() and (pos >= le - 0.03 or self.ended):
                if self.loops_left > 0:
                    self.loops_left -= 1
                self.ended = False
                if self._xf is not None:
                    self._xf_end()                    # il deck entrato nel crossfade è già avanti
                    pos = self.player.position() / 1000.0
                else:
                    if not self._loop_swap():
                        self.player.setPosition(int(ls * 1000))
                        if self.player.playbackState() != QMediaPlayer.PlayingState and not self.paused:
                            self.player.play()
                    pos = ls
            elif not self.looping() and self.seeked and (self.ended or pos >= end - 0.01 or (
                    self.loop_on and getattr(c, "loop_stop", False) and not getattr(self, "_exited_loop", False)
                    and pos >= le - 0.01)):
                self.finish()
                return
            looping = self.looping()
        # crossfade dell'immagine a fine loop
        vxf = self._video_xf()
        if (self._xf is None and vxf > 0 and looping and self.alt is not None and self.alt.ready
                and le - vxf <= pos < le - 0.02 and not (self.paused or self.ctrl.paused_all)):
            self._xf_start(now, pos, le)
        fo = 1.0
        if c.fade_out > 0 and not looping:
            fo = max(0.0, min(1.0, (end - pos) / c.fade_out))
        _vfi, vfo = c.video_fades()
        fov = 1.0
        if vfo > 0 and not looping:
            fov = max(0.0, min(1.0, (end - pos) / vfo))
        if self.aout is not None:
            vol = self.env_vol.get(now) * float(curve_gain(self.curve, pos)) * fo * self.ctrl.audio.master \
                * self.kf_level_ratio * self.trim_gain * self.out_trim_gain * self.duck_gain() \
                * self.ctrl.audio.duck.master_gain()
            # il lettore di sistema non può andare alla cuffia del preascolto: in preascolto tace
            self.aout.setVolume(0.0 if (self.blind or self.pfl) else max(0.0, min(1.0, vol)))
        oc = 1.0
        if getattr(self, "op_curve", None) is not None:
            # la curva dà l'opacità assoluta: sostituisce quella della cue (fade e keyframe restano)
            base = float(c.opacity)
            v = max(0.0, min(1.0, curve_value(self.op_curve, pos)))
            oc = v / base if base > 1e-3 else v
        op = min(1.0, self.env_op.get(now) * fov * self.kf_op_ratio * self.trim_op * oc)
        self.layer.opacity = op
        if self._xf is not None and self._xf_layer is not None:
            k = max(0.0, min(1.0, (now - self._xf["t0"]) / self._xf["dur"]))
            self._xf_layer.opacity = op * k            # dissolvenza: l'inizio del loop sale sopra la coda

    def exit_loop(self):
        if not self.looping():
            return False
        self.loops_left = 0
        self._exited_loop = True
        if self.voice is not None:
            RoutedVoice.exit_loop(self)
        return True

    def live_edit(self):
        """Curve di volume e di opacità e volume della cue cambiati mentre il video suona: valgono subito (se c'è un
        preset richiamato, le sue curve)."""
        self.curve = curve_arrays(self._curve_src("volume"))
        self.op_curve = curve_arrays(self._curve_src("opacity"))
        _end, ls, _le = self._bounds()
        alt = getattr(self, "alt", None)
        if alt is not None and abs(alt.t - ls) > 0.02:
            alt.arm(ls)                          # deck di riserva all'inizio del loop: segue il marcatore
        if self.voice is not None:
            RoutedVoice.live_edit(self)
            return
        lvl = _live_level(self)                    # lettore di sistema
        if lvl is not None and self.env_vol.ramp is None:
            self.env_vol.set(lvl)

    def stop(self, fade=0.0):
        self.user_stopped = True
        if fade > 0 and not self.paused:
            now = self.ctrl.clock
            if self.voice is not None:
                self.ctrl.audio.stop_voice(self.key, fade)
            self.env_vol.ramp_to(now, 0.0, fade)
            self.env_op.ramp_to(now, 0.0, fade, on_done=self.finish)
        else:
            self.finish()

    def pause(self, on):
        self.paused = on
        if self.voice is not None and self.synced:
            self.ctrl.audio.pause(self.key, on)
        self._apply_pause()

    def _apply_pause(self):
        if self.paused or self.ctrl.paused_all:
            self.player.pause()
        else:
            self.player.play()
            self.sync_cool = self.ctrl.clock + 0.4

    def fade_to(self, gain, opacity, dur, shape, stop_after):
        now = self.ctrl.clock
        cb = self.finish if stop_after else None
        if gain is not None:
            if self.voice is not None:
                self.ctrl.audio.fade(self.key, gain, dur, shape, False)
            self.env_vol.ramp_to(now, gain, dur, shape, None if opacity is not None else cb)
        if opacity is not None:
            self.env_op.ramp_to(now, opacity, dur, shape, cb)
        if gain is None and opacity is None and stop_after:
            self.stop(dur)

    def total(self):
        if self.voice is not None:
            return self._total
        if self.loop_on and self.loops_left < 0:
            return None
        end, ls, le = self._bounds()
        if end >= 1e8:
            return None
        n = max(0, int(self.cue.loop_count) - 1) if self.loop_on else 0
        if self.loop_on and getattr(self.cue, "loop_stop", False):
            end = le                                  # finite le ripetizioni si ferma a fine loop
        return (end - self.cue.start) + n * (le - ls)

    def cue_time(self):
        if self.voice is not None and self.synced:
            return self.voice.played / SR
        return self.elapsed

    def position(self):
        if self._audio_master() and self.synced:
            return self.voice.pos / SR
        return self.player.position() / 1000.0

    def cleanup(self):
        if self.voice is not None:
            self.ctrl.audio.remove(self.key)
        if getattr(self, "bridge", None) is not None:
            for d in (self.deck, self.alt):
                if d is not None:
                    d.dispose()
            if self.aout is not None:
                _bury(self.aout)
            self.bridge = None
            self.alt = None
        if getattr(self, "_xf_layer", None) is not None:
            self.ctrl.comp.remove(self.key + "~xf", self._xf_layer)
            self._xf_layer = None
        self.ctrl.comp.remove(self.key, self.layer)


# ------------------------------------------------------------------ immagine

class ImageInstance(KeyframeMixin, Instance):
    def start(self, silent=False):
        c = self.cue
        img = self.ctrl.image(c.file)
        if img is None or img.isNull():
            self.ctrl.message.emit(tr("Impossibile aprire l'immagine '{0}'", c.file))
            self.finish()
            return
        self.view = CueView(c)
        self._init_kf()
        self.layer = self.ctrl.comp.add(self.key, int(c.layer), c.fit, cue=self.view)
        self.layer.image = img
        self.env_op = Envelope(float(c.opacity))
        if silent:
            self.env_op.set(0.0)
        elif c.fade_in > 0:
            self.env_op.set(0.0)
            self.env_op.ramp_to(self.ctrl.clock, float(c.opacity), c.fade_in)
        self.layer.opacity = self.env_op.get(self.ctrl.clock) * self.trim_op
        self.ctrl.comp.changed()

    def tick(self, now, dt):
        if self.done:
            return
        if not self.paused:
            self.elapsed += dt
            self._tick_kf(dt)
        d = float(self.cue.duration or 0)
        fo = 1.0
        if d > 0:
            if self.cue.fade_out > 0:
                fo = max(0.0, min(1.0, (d - self.elapsed) / self.cue.fade_out))
            if self.elapsed >= d:
                self.finish()
                return
        self.layer.opacity = min(1.0, self.env_op.get(now) * fo * self.kf_op_ratio * self.trim_op)

    def stop(self, fade=0.0):
        self.user_stopped = True
        if fade > 0:
            self.env_op.ramp_to(self.ctrl.clock, 0.0, fade, on_done=self.finish)
        else:
            self.finish()

    def fade_to(self, gain, opacity, dur, shape, stop_after):
        cb = self.finish if stop_after else None
        if opacity is not None:
            self.env_op.ramp_to(self.ctrl.clock, opacity, dur, shape, cb)
        elif stop_after:
            self.stop(dur)

    def total(self):
        return float(self.cue.duration) if self.cue.duration else None

    def cleanup(self):
        self.ctrl.comp.remove(self.key, getattr(self, "layer", None))


class LiveInstance(RoutedVoice, KeyframeMixin, Instance):
    """Ingresso video dal vivo (scheda di acquisizione, webcam): nessuna timeline. L'immagine passa per tutte le
    trasformazioni delle cue video (crop, posizione, prospettiva, maschere, gruppi, preset); l'audio
    dell'ingresso (se c'è) va nel mixer come una cue audio, ritardato per il lip sync."""
    layer = None
    src = None
    tap = None

    def start(self, silent=False):
        c = self.cue
        ctrl = self.ctrl
        mgr = ctrl.live_inputs
        from .live_video import LiveError
        try:
            self._who = tr("cue {0}", c.label())
            self.src = mgr.acquire(c.live_input, who=self._who)
        except LiveError as e:
            ctrl.message.emit(tr("Ingresso video '{0}': {1}", c.label(), e))
            self.finish()
            return
        self.iid = mgr.spec(c.live_input)["id"]
        if self.src.error:
            ctrl.message.emit(tr("Ingresso video '{0}': {1}", c.label(), self.src.error))
        self.view = CueView(c)
        self._init_kf()
        self.layer = ctrl.comp.add(self.key, int(c.layer), c.fit, cue=self.view)
        self.src.frame.connect(self._frame)
        mgr.changed.connect(self._inputs_changed)
        if self.src.latest is not None:
            self.layer.image = self.src.latest
        self.env_op = Envelope(float(c.opacity))
        if silent:
            self.env_op.set(0.0)
        elif c.fade_in > 0:
            self.env_op.set(0.0)
            self.env_op.ramp_to(ctrl.clock, float(c.opacity), c.fade_in)
        self.layer.opacity = self.env_op.get(ctrl.clock) * self.trim_op
        if getattr(c, "live_audio", True):
            self.live, self.tap = mgr.acquire_audio(self.iid)
            if self.tap is not None:
                from .audio_engine import LiveVoice
                v = LiveVoice(self.tap, db_to_lin(c.level_db), 0.0 if silent else c.fade_in,
                              mgr.audio_delay(self.iid))
                self._start_voice(None, silent, voice=v)
        ctrl.comp.changed()

    def _frame(self, ref):
        if self.done or self.layer is None or self.paused:
            return
        self.layer.image = ref                  # l'uscita lo prende al suo passo (giro del controller, ~10 ms)

    def _inputs_changed(self):
        """Ingressi modificati (formato, scheda): si ricollega alla sorgente nuova; ritardo dell'audio."""
        if self.done:
            return
        mgr = self.ctrl.live_inputs
        src = mgr.source(self.iid)
        if src is not None and src is not self.src:
            try:
                self.src.frame.disconnect(self._frame)
            except (RuntimeError, TypeError):
                pass
            self.src = src
            src.frame.connect(self._frame)
        if self.voice is not None:
            self.voice.set_delay(mgr.audio_delay(self.iid))

    def tick(self, now, dt):
        if self.done:
            return
        if not self.paused:
            self.elapsed += dt
            self._tick_kf(dt)
        d = float(self.cue.duration or 0)
        fo = 1.0
        if d > 0:
            if self.cue.fade_out > 0:
                fo = max(0.0, min(1.0, (d - self.elapsed) / self.cue.fade_out))
            if self.elapsed >= d:
                self.finish()
                return
        self.layer.opacity = min(1.0, self.env_op.get(now) * fo * self.kf_op_ratio * self.trim_op)
        if self.voice is not None:
            self._update_route()
            if d > 0 and self.cue.fade_out > 0 and self.elapsed >= d - self.cue.fade_out \
                    and not getattr(self, "_fo_sent", False):
                self._fo_sent = True
                self.ctrl.audio.stop_voice(self.key, max(0.0, d - self.elapsed))

    def stop(self, fade=0.0):
        self.user_stopped = True
        if fade > 0 and not self.paused:
            self.env_op.ramp_to(self.ctrl.clock, 0.0, fade, on_done=self.finish)
            if self.voice is not None:
                self.ctrl.audio.stop_voice(self.key, fade)
        else:
            self.finish()

    def pause(self, on):
        """In pausa l'immagine resta ferma sull'ultimo fotogramma e l'audio tace."""
        self.paused = on
        if self.voice is not None:
            self.ctrl.audio.pause(self.key, on)

    def fade_to(self, gain, opacity, dur, shape, stop_after):
        cb = self.finish if stop_after else None
        if opacity is not None:
            self.env_op.ramp_to(self.ctrl.clock, opacity, dur, shape, cb)
            cb = None
        if gain is not None and self.voice is not None:
            self.ctrl.audio.fade(self.key, gain, dur, shape, False)
        if cb is not None:
            self.stop(dur)

    def total(self):
        return float(self.cue.duration) if self.cue.duration else None

    def cleanup(self):
        mgr = self.ctrl.live_inputs
        if self.src is not None:
            try:
                self.src.frame.disconnect(self._frame)
            except (RuntimeError, TypeError):
                pass
            try:
                mgr.changed.disconnect(self._inputs_changed)
            except (RuntimeError, TypeError):
                pass
            self.ctrl.comp.remove(self.key, self.layer)
            if self.voice is not None:
                self.ctrl.audio.remove(self.key)
            if self.tap is not None:
                mgr.release_audio(self.iid, self.tap)
                self.tap = None
            mgr.release(self.iid, linger=1.0, who=getattr(self, "_who", ""))
            self.src = None


class PdfInstance(ImageInstance):
    """Cue PDF: mostra le pagine scelte una alla volta, come un'immagine (crop, dimensione, posizione, prospettiva,
    opacità, fade dell'intera cue). Come un gruppo in sequenza: ogni GO passa alla pagina successiva (dissolvenza
    pdf_fade); dopo l'ultima il GO va alla cue seguente e l'ultima pagina resta. Alt+→ / Alt+← avanti e indietro,
    ESC esce (la cue sfuma)."""

    def start(self, silent=False):
        from . import pdf_doc
        c = self.cue
        self.lst, _i = self.ctrl.show.list_of(c.id)
        self.pages = pdf_doc.cue_pages(c) if c.file else []
        if not self.pages:
            self.ctrl.message.emit(tr("Impossibile aprire il PDF '{0}'", c.file))
            self.finish()
            return
        self.view = CueView(c)
        self._init_kf()
        self.env_op = Envelope(float(c.opacity))
        if silent:
            self.env_op.set(0.0)
        elif c.fade_in > 0:
            self.env_op.set(0.0)
            self.env_op.ramp_to(self.ctrl.clock, float(c.opacity), c.fade_in)
        self.layers = []          # [(layer, chiave, inviluppo della pagina)]
        self.n = 0
        self.idx = -1
        self._show(0, 0.0)

    def page_image(self, i):
        from . import pdf_doc
        W, H = self.ctrl.comp.out_size
        k = 1.5                                   # margine per crop e ingrandimenti
        return pdf_doc.render(self.cue.file, self.pages[i], min(4096, int(W * k)), min(4096, int(H * k)))

    def _show(self, idx, fade):
        ctrl = self.ctrl
        now = ctrl.clock
        for _lay, _key, env in self.layers:      # la pagina precedente sfuma
            env.ramp_to(now, 0.0, fade)
        self.n += 1
        key = f"{self.key}#p{self.n}"
        lay = ctrl.comp.add(key, int(self.cue.layer), self.cue.fit, cue=self.view)
        lay.image = self.page_image(idx)
        env = Envelope(0.0 if fade > 0 else 1.0)
        if fade > 0:
            env.ramp_to(now, 1.0, fade)
        self.layers.append((lay, key, env))
        self.layer = lay
        self.idx = idx
        self._apply_opacity(now)
        ctrl.comp.changed()
        ctrl.changed.emit()

    def _playhead_here(self):
        """Il playhead è sulla riga di questa cue PDF? (solo allora GO e PagGiù/PagSu ne sfogliano le pagine)"""
        lst, row = self.ctrl.show.list_of(self.cue.id)
        return lst is not None and self.ctrl.playhead_of(lst) == row

    def _release_playhead(self):
        """Fine delle pagine (o PDF fermato): se il playhead è ancora qui va alla cue successiva da eseguire."""
        lst, row = self.ctrl.show.list_of(self.cue.id)
        if lst is None or self.ctrl.playhead_of(lst) != row:
            return
        j = row + 1
        while j < len(lst.cues) and not self.ctrl._go_ok(lst.cues[j], lst):
            j += 1
        self.ctrl.set_playhead(j, lst)

    def stop(self, fade=0.0):
        self._release_playhead()
        super().stop(fade)

    def finish(self):
        if not self.done:
            self._release_playhead()
        super().finish()

    @property
    def captures_go(self):
        return not self.done and not self.user_stopped and self.idx < len(self.pages) - 1

    def page_label(self):
        return tr("pagina {0} di {1}", self.idx + 1, len(self.pages)) if self.pages else ""

    def next(self):
        if self.idx < len(self.pages) - 1:
            self._show(self.idx + 1, float(self.cue.pdf_fade or 0))

    def prev(self):
        if self.idx > 0:
            self._show(self.idx - 1, float(self.cue.pdf_fade or 0))

    def goto(self, idx):
        if 0 <= idx < len(self.pages) and idx != self.idx:
            self._show(idx, float(self.cue.pdf_fade or 0))

    def refresh(self):
        """Pagine scelte cambiate durante la riproduzione: la pagina mostrata resta se c'è ancora."""
        from . import pdf_doc
        cur = self.pages[self.idx] if 0 <= self.idx < len(self.pages) else None
        self.pages = pdf_doc.cue_pages(self.cue) or self.pages
        idx = self.pages.index(cur) if cur in self.pages else min(self.idx, len(self.pages) - 1)
        if self.layers:
            self.layers[-1][0].image = self.page_image(idx)
            self.idx = idx
            self.ctrl.comp.changed()

    def _apply_opacity(self, now, fo=1.0):
        base = min(1.0, self.env_op.get(now) * fo * self.kf_op_ratio * self.trim_op)
        for lay, _key, env in self.layers:
            lay.opacity = base * env.get(now)
            lay.z = int(self.cue.layer)
            lay.fit = self.cue.fit

    def tick(self, now, dt):
        if self.done:
            return
        if not self.paused:
            self.elapsed += dt
            self._tick_kf(dt)
        d = float(self.cue.duration or 0)
        fo = 1.0
        if d > 0:
            if self.cue.fade_out > 0:
                fo = max(0.0, min(1.0, (d - self.elapsed) / self.cue.fade_out))
            if self.elapsed >= d:
                self.finish()
                return
        keep = []
        for lay, key, env in self.layers:        # pagine finite di sfumare: tolte
            if env.get(now) <= 0.001 and (lay, key, env) is not self.layers[-1]:
                self.ctrl.comp.remove(key, lay)
            else:
                keep.append((lay, key, env))
        self.layers = keep
        self._apply_opacity(now, fo)

    def cleanup(self):
        for lay, key, _env in getattr(self, "layers", []):
            self.ctrl.comp.remove(key, lay)
        self.layers = []


# ------------------------------------------------------------------ altre

class WaitInstance(Instance):
    def tick(self, now, dt):
        super().tick(now, dt)
        if self.elapsed >= self.total():
            self.finish()

    def total(self):
        return float(self.cue.duration or 0)


class FadeInstance(Instance):
    def start(self, silent=False):
        c = self.cue
        ctrl = self.ctrl
        target = ctrl.show.resolve_target(c.target)
        if target is None:
            ctrl.message.emit(tr("Fade '{0}': cue target '{1}' non trovata", c.label(), c.target))
            self.finish()
            return
        inst = ctrl.instances.get(target.id)
        if inst is None and c.start_if_idle and target.is_media():
            inst = ctrl.start_cue(target, cascade=False, silent=True)
        if inst is None:
            ctrl.message.emit(tr("Fade '{0}': la cue '{1}' non è in esecuzione", c.label(), target.label()))
            self.finish()
            return
        gain = db_to_lin(c.target_db) if c.fade_level else None
        op = float(c.target_opacity) if c.fade_opacity and target.is_visual() else None
        inst.fade_to(gain, op, float(c.fade_duration), c.fade_shape, bool(c.stop_when_done))
        if float(c.fade_duration) <= 0:
            self.finish()

    def tick(self, now, dt):
        super().tick(now, dt)
        if self.elapsed >= self.total():
            self.finish()

    def total(self):
        return float(self.cue.fade_duration or 0)


class PresetInstance(Instance):
    """Porta una cue in esecuzione verso un preset (audio e/o crop/posizione) nel tempo di fade."""

    def start(self, silent=False):
        c = self.cue
        ctrl = self.ctrl
        if str(c.target or "").startswith("bus:"):          # preset di un bus effetti
            from .buses import BusView, bus_by_id
            b = bus_by_id(ctrl.show, c.target[4:])
            pb = BusView(b).preset_dict("bus").get(c.preset_audio) if b is not None else None
            if b is None or pb is None:
                ctrl.message.emit(tr("Cambia preset '{0}': bus o preset non trovato", c.label()))
                self.finish()
                return
            import copy as _copy
            to = _copy.deepcopy(ctrl.bus_spec(b))
            for k, v in pb.items():
                to[k] = _copy.deepcopy(v)
            self._bus_fade = BusFade(ctrl, b["id"], to, float(c.fade_duration or 0), c.fade_shape)
            if self._bus_fade.done:
                self.finish()
            return
        target = ctrl.show.resolve_target(c.target)
        if target is None:
            ctrl.message.emit(tr("Cambia preset '{0}': cue target '{1}' non trovata", c.label(), c.target))
            self.finish()
            return
        inst = ctrl.instances.get(target.id)
        if inst is None:
            ctrl.message.emit(tr("Cambia preset '{0}': la cue '{1}' non è in esecuzione", c.label(), target.label()))
            self.finish()
            return
        dur = max(0.0, float(c.fade_duration or 0))
        # i preset sono quelli della cue target
        if target.type == "clock":                          # orologio: un solo tipo di preset
            name = c.preset_visual or c.preset_audio
            if not target.preset_dict("clock").get(name):
                ctrl.message.emit(tr("La cue '{0}' non ha il preset «{1}»", target.label(), name))
                self.finish()
                return
            start_preset(inst, target, name, "", dur, c.fade_shape)
            if dur <= 0:
                self.finish()
            return
        pa = target.preset_dict("audio").get(c.preset_audio) if c.preset_audio else None
        pv = target.preset_dict("visual").get(c.preset_visual) if c.preset_visual else None
        if c.preset_audio and pa is None:
            ctrl.message.emit(tr("La cue '{0}' non ha il preset audio «{1}»", target.label(), c.preset_audio))
        if c.preset_visual and pv is None:
            ctrl.message.emit(tr("La cue '{0}' non ha il preset crop/posizione «{1}»", target.label(), c.preset_visual))
        start_preset(inst, target, c.preset_visual if pv is not None else "",
                     c.preset_audio if pa is not None else "", dur, c.fade_shape)
        if dur <= 0:
            self.finish()

    def tick(self, now, dt):
        super().tick(now, dt)
        bf = getattr(self, "_bus_fade", None)
        if bf is not None:
            bf.step(self.elapsed)
        if self.elapsed >= self.total():
            if bf is not None:
                bf.step(self.total() + 1.0)
            self.finish()

    def total(self):
        return float(self.cue.fade_duration or 0)


def _spec_diff(a, b, path=()):
    """Voci diverse tra due stati di un bus: [(percorso, valore in a, valore in b)]. Gli effetti si indirizzano
    per id ("#", id), le altre liste per posizione; dove la struttura cambia la voce è l'intero valore."""
    if isinstance(a, dict) and isinstance(b, dict):
        out = []
        for k in b:
            if k == "presets":
                continue
            if k not in a:
                out.append((path + (k,), None, b[k]))
            elif a[k] != b[k]:
                out += _spec_diff(a[k], b[k], path + (k,))
        return out
    if isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
        ida = [x.get("id") if isinstance(x, dict) else None for x in a]
        idb = [x.get("id") if isinstance(x, dict) else None for x in b]
        if ida != idb:
            return [(path, a, b)]
        out = []
        for i, (x, y) in enumerate(zip(a, b)):
            seg = ("#", ida[i]) if ida[i] is not None else i
            if x != y:
                out += _spec_diff(x, y, path + (seg,))
        return out
    return [(path, a, b)]


def _spec_get(d, path):
    for seg in path:
        if isinstance(seg, tuple):
            d = next((x for x in d if isinstance(x, dict) and x.get("id") == seg[1]), None)
        elif isinstance(d, list):
            d = d[seg] if 0 <= seg < len(d) else None
        else:
            d = d.get(seg) if isinstance(d, dict) else None
        if d is None:
            return None
    return d


def _spec_set(d, path, value):
    """Imposta una voce nello stato del bus; False se il percorso non esiste più (effetto tolto)."""
    import copy as _copy
    if not path:
        return False
    parent = _spec_get(d, path[:-1]) if len(path) > 1 else d
    last = path[-1]
    if isinstance(last, tuple):
        return False
    if isinstance(parent, list) and isinstance(last, int) and 0 <= last < len(parent):
        parent[last] = _copy.deepcopy(value)
        return True
    if isinstance(parent, dict):
        parent[last] = _copy.deepcopy(value)
        return True
    return False


def _is_num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


class BusFade:
    """Porta lo stato dal vivo di un bus verso «to» nel tempo indicato: numeri (volume, trim, parametri degli
    effetti) sfumano con la forma scelta, il resto (acceso/spento, mute, matrice) cambia subito.
    Tocca solo le voci che cambia: due cue sullo stesso bus che cambiano voci diverse non si disturbano, e se una
    cue più recente cambia una voce che un'altra sta ancora sfumando, quella voce passa alla più recente."""

    def __init__(self, ctrl, bid, to, dur, shape, paths=None):
        """paths: voci che la cue comanda (Controllo bus), anche se hanno già il valore d'arrivo: le prende
        comunque in carico (una cue partita prima smette di sfumarle). Senza: le voci diverse da «to»."""
        import copy as _copy
        from .buses import bus_by_id
        self.ctrl, self.bid, self.to = ctrl, bid, to
        b = bus_by_id(ctrl.show, bid)
        self.frm = _copy.deepcopy(ctrl.bus_spec(b)) if b is not None else _copy.deepcopy(to)
        self.dur = max(0.0, float(dur or 0))
        self.shape = "linear" if shape == "db" else (shape or "scurve")
        self.done = False
        if paths is None:
            diff = _spec_diff(self.frm, to)
        else:
            diff = [(p, _spec_get(self.frm, p), _spec_get(to, p)) for p in paths]
            diff = [(p, x, y) for p, x, y in diff if y is not None]
        self.lanes = [(p, x, y) for p, x, y in diff if _is_num(x) and _is_num(y)]
        over = self._over()
        for p, _x, y in diff:                       # valori non numerici (o nuovi): subito
            if not (_is_num(_x) and _is_num(y)) and not _spec_set(over, p, y):
                over.clear()
                over.update(_copy.deepcopy(to))     # struttura cambiata (effetti aggiunti / tolti): tutto subito
                self.lanes = []
                break
        paths = {p for p, _x, _y in self.lanes}
        fades = [f for f in getattr(ctrl, "_bus_fades", []) if not f.done]
        for f in fades:                              # le voci di questa cue non le sfuma più nessun altro
            if f.bid == bid:
                f.lanes = [ln for ln in f.lanes if ln[0] not in paths]
        ctrl._bus_fades = fades + [self]
        self.step(0.0 if self.dur > 0 else 1.0)

    def _over(self):
        import copy as _copy
        from .buses import bus_by_id
        over = self.ctrl.bus_over.get(self.bid)
        if over is None:
            b = bus_by_id(self.ctrl.show, self.bid)
            over = self.ctrl.bus_over[self.bid] = _copy.deepcopy(b if b is not None else self.to)
        return over

    def step(self, t):
        from .media import fade_shape
        if self.done:
            return
        f = 1.0 if self.dur <= 0 else min(1.0, max(0.0, t / self.dur))
        k = float(fade_shape(f, self.shape))
        over = self._over()
        for p, x, y in self.lanes:
            _spec_set(over, p, y if k >= 1.0 else x + (y - x) * k)
        self.ctrl.bus_over[self.bid] = over
        if f >= 1.0:
            self.done = True


class BusControlInstance(Instance):
    """Cue «Controllo bus»: cambia volume, mute, ingresso fisico e parametri degli effetti di un bus
    (sfumando i valori numerici nella durata della cue)."""

    def start(self, silent=False):
        from .buses import apply_control, bus_by_id
        c = self.cue
        b = bus_by_id(self.ctrl.show, c.bus_target)
        if b is None:
            self.ctrl.message.emit(tr("Controllo bus '{0}': bus non trovato", c.label()))
            self.finish()
            return
        from .buses import describe_control
        if not c.bus_set:
            self.ctrl.message.emit(tr("Controllo bus '{0}': nessun valore da cambiare (spunta «cambia» accanto ai "
                                      "parametri nell'ispettore)", c.label()))
        else:
            rows, missing = describe_control(self.ctrl.bus_spec(b), c.bus_set)
            self.ctrl.message.emit(tr("Controllo bus '{0}' → bus «{1}» in {2:g} s: {3}", c.label(), b.get("name") or "",
                                      float(c.fade_duration or 0), "; ".join(rows) or "—"))
            if missing:
                self.ctrl.message.emit(tr("Controllo bus '{0}': {1} effetti indicati nella cue non ci sono più nel bus "
                                          "(tolti o ricreati dopo aver preparato la cue): riapri la cue e scegli di "
                                          "nuovo i parametri", c.label(), len(missing)))
        from .buses import control_paths
        to = apply_control(self.ctrl.bus_spec(b), c.bus_set or {})
        self.fade = BusFade(self.ctrl, b["id"], to, float(c.fade_duration or 0), c.fade_shape,
                            paths=control_paths(c.bus_set or {}))
        if self.fade.done:
            self.finish()

    def tick(self, now, dt):
        super().tick(now, dt)
        f = getattr(self, "fade", None)
        if f is not None:
            f.step(self.elapsed)
            if f.done:
                self.finish()

    def total(self):
        return float(self.cue.fade_duration or 0)


SCOPE_ACTIONS = ("stop", "pause", "resume", "exit_loop")     # azioni per cui un gruppo può valere «solo la corrente»
# cue che «suonano» in un gruppo (la cue corrente è una di queste, non un comando come la POST di uno Stinger)
CONTENT_TYPES = ("audio", "video", "image", "pdf", "live", "text", "clock")


def scope_applies(target):
    """Il target è un gruppo in cui ha senso «solo la cue corrente» (non «Tutte insieme», che suona tutto)."""
    return target is not None and target.type == "group" and (target.group_mode or "sequence") != "all"


class ControlInstance(Instance):
    def start(self, silent=False):
        c = self.cue
        ctrl = self.ctrl
        act = c.action
        if act == "stop_all":
            ctrl.stop_all(float(c.stop_fade), exclude=self.key)
        else:
            target = ctrl.show.resolve_target(c.target)
            if target is None:
                ctrl.message.emit(tr("Comando '{0}': cue target '{1}' non trovata", c.label(), c.target))
            elif act == "start" and getattr(c, "target_marker", "") and target.type in ("audio", "video"):
                ctrl.start_at_marker(target, c.target_marker)            # Play dal marker scelto
            elif act == "start":
                ctrl.trigger(target, cascade=True, depth=ctrl._depth + 1)
            elif act in SCOPE_ACTIONS and scope_applies(target) and c.target_scope == "current":
                # solo la cue del gruppo che sta suonando (nel Loop, nella Playlist… il gruppo va avanti)
                cur = ctrl.group_current(target.id, paused=act == "resume")
                if cur is None:
                    ctrl.message.emit(tr("Comando '{0}': nel gruppo «{1}» non sta suonando nessuna cue", c.label(),
                                         target.label()))
                elif act == "stop":
                    ctrl.stop_cue(cur.cue.id, float(c.stop_fade))
                elif act in ("pause", "resume"):
                    ctrl.pause_cue(cur.cue.id, act == "pause")
                elif not cur.exit_loop():
                    ctrl.message.emit(tr("Esci dal loop: la cue «{0}» non sta suonando in loop", cur.cue.label()))
            elif act == "stop":
                ctrl.stop_cue(target.id, float(c.stop_fade))
            elif act in ("pause", "resume"):
                ctrl.pause_cue(target.id, act == "pause")
                if target.type == "group":            # tutto il gruppo: anche le sue cue
                    for k in ctrl.group_member_ids(target.id):
                        m = ctrl.instances.get(k)
                        if m is not None and not m.done:
                            ctrl.pause_cue(k, act == "pause")
            elif act == "exit_loop":
                inst = ctrl.instances.get(target.id)
                if inst is None or not inst.exit_loop():
                    ctrl.message.emit(tr("Esci dal loop: la cue «{0}» non sta suonando in loop", target.label()))
            elif act == "playhead":
                ctrl.playhead_to(target)
        self.finish()


class FullscreenInstance(Instance):
    """Schermo intero della finestra di uscita: Apri (la mostra a schermo intero), Apri e porta in primo piano
    (anche davanti alle finestre degli altri programmi) o Chiudi (la nasconde: sul
    proiettore non resta una finestra; con «resta aperta in finestra» la riporta in finestra). Chiudi non apre
    mai l'uscita se non è visibile. Blank / Togli blank: uscita nera; Freeze / Unfreeze: immagine bloccata."""

    def start(self, silent=False):
        c = self.cue
        act = getattr(c, "fs_action", "open") or "open"
        comp = self.ctrl.comp
        if act in ("blank", "unblank"):            # uscita nera / di nuovo visibile
            comp.set_blank(act == "blank")
        elif act == "freeze":                      # immagine bloccata: il resto non si vede fino a Unfreeze
            comp.freeze()
        elif act == "unfreeze":
            comp.unfreeze()
        elif act in ("open", "front"):
            self.ctrl.outputRequest.emit(act)
        else:
            self.ctrl.outputRequest.emit("windowed" if getattr(c, "fs_window", False) else "hide")
        self.finish()


class ProjectorInstance(Instance):
    """Invia un comando a un videoproiettore (in un thread: la cue termina subito)."""

    def start(self, silent=False):
        c = self.cue
        pm = getattr(self.ctrl, "projectors", None)
        if pm is None or not c.proj_target:
            self.ctrl.message.emit(tr("Proiettore '{0}': nessun proiettore selezionato", c.label()))
        else:
            pm.run(c.proj_target, c.proj_action, c.proj_value, c.proj_dir, c.proj_steps, c.proj_speed)
        self.finish()


TAP_MODES = ("sequence", "loop", "rloop")       # gruppi in cui il Tap Tempo ha senso
TAP_DIVS = [1 / 16, 1 / 8, 1 / 4, 1 / 2, 1, 2, 4, 8, 16]
TAP_MIN_INTERVAL = 0.05                          # sotto questo intervallo (s) il motore non sta dietro


def tap_active(cue):
    return bool(cue.group_tap) and cue.group_mode in TAP_MODES


def tap_interval(cue):
    """Secondi tra una cue e la successiva: (60 / BPM) × divisore."""
    bpm = max(20.0, min(300.0, float(cue.group_bpm or 120.0)))
    return max(TAP_MIN_INTERVAL, 60.0 / bpm * float(cue.group_tap_div or 1.0))


def fmt_div(d):
    d = float(d or 1)
    return f"1/{int(round(1 / d))}" if d < 1 else f"{d:g}"


class GroupInstance(Instance):
    """Esecuzione di un gruppo di cue.
    sequence: parte la prima cue (le altre con i GO) · random: una cue a caso · all: tutte insieme ·
    loop / rloop: le cue si susseguono da sole con attesa e crossfade (rloop in ordine casuale, oppure
    avanzando col GO) · playlist / rplaylist: le cue si susseguono da sole, una volta ciascuna (rplaylist in
    ordine casuale), ognuna appena finisce la precedente, senza pre-wait né «con/dopo la precedente».
    Resta attiva finché suonano le sue cue; STOP o l'uscita la fermano."""

    def start(self, silent=False):
        import random
        from .groups import members
        c = self.cue
        ctrl = self.ctrl
        self.view = CueView(c)            # correzione dell'immagine del gruppo (con i «Cambia preset»)
        self.morph = None
        self.lst, i = ctrl.show.list_of(c.id)
        self.pool = members(self.lst.cues, i, playable=True) if self.lst is not None else []
        self.pool = [m for m in self.pool if not ctrl.show.cue_disabled(m, self.lst)]   # senza le disabilitate
        self.spawned = set()
        self.current = None
        self.xf = None
        self.next_at = None
        self.k = 0
        self.mode = c.group_mode
        # sequenza casuale riproducibile: le istanze in ridondanza ricevono lo stesso seme dal master
        self.rng = random.Random(f"{ctrl.seed_base}|{c.id}|{ctrl.seed_count}")
        ctrl.seed_count += 1
        if not self.pool:
            ctrl.message.emit(tr("Gruppo '{0}': nessuna cue nel gruppo", c.label()))
            self.cascade = False
            self.finish()
            return
        depth = ctrl._depth + 1
        self.tap = tap_active(c)
        self.beat_next = ctrl.clock + tap_interval(c) if self.tap else None
        if self.mode in ("sequence", "stinger"):
            self.cascade = False          # le «dopo la precedente» seguono l'ultima cue del gruppo
            ctrl.trigger(self.pool[0], cascade=True, depth=depth)
            if self.tap:                  # Tap Tempo: i GO successivi li dà il battito (vedi Controller._tick)
                ctrl.tempo_runs[c.id] = {"lst": self.lst, "next": self.beat_next}
            self.finish()
            return
        if self.mode == "all":
            for m in self.pool:
                ctrl.trigger(m, cascade=False, depth=depth)    # il pre-wait di ognuna è rispettato
                self.spawned.add(m.id)
            return
        if self.mode == "random":
            self._play(self._pick())
            return
        # loop / random loop / playlist / random playlist
        self.order = list(self.pool)
        if self.mode in ("rloop", "rplaylist"):
            self.rng.shuffle(self.order)
        if self.mode == "rloop":               # la prima cue conta come «ultima suonata»: niente ripetizione subito
            ctrl._group_last[c.id] = self.order[0].id
        self._play(self.order[0])

    @property
    def captures_go(self):
        return self.mode == "rloop" and self.cue.group_advance == "go" and not self.done and \
            not getattr(self, "tap", False)

    @property
    def timed(self):
        return self.mode in ("loop", "playlist", "rplaylist") or getattr(self, "tap", False) or \
            (self.mode == "rloop" and self.cue.group_advance != "go")

    @property
    def playlist(self):
        return self.mode in ("playlist", "rplaylist")

    def _pick(self):
        last = self.ctrl._group_last.get(self.cue.id)
        cands = [m for m in self.pool if m.id != last] or self.pool
        m = self.rng.choice(cands)
        self.ctrl._group_last[self.cue.id] = m.id
        return m

    def _play(self, cue, xfade=0.0):
        ctrl = self.ctrl
        old = ctrl.instances.get(self.current) if self.current else None
        if old is not None and old.done:
            old = None
        if self.xf is not None:                       # crossfade precedente non finito: lo chiude
            ctrl._xf_finish(self.xf)
            self.xf = None
        if old is not None and old.cue.id == cue.id:  # stessa cue (gruppo di una sola cue): riparte
            old.stop(0)
            old = None
        ctrl._play_once = cue.id if self.playlist else None
        if xfade > 0 and old is not None:
            ctrl._xf_incoming = cue.id
            try:
                ctrl.start_cue(cue, cascade=False)
            finally:
                ctrl._xf_incoming = None
                ctrl._play_once = None
            new = ctrl.instances.get(cue.id)
            if new is not None:
                self.xf = {"A": [old], "B": [new], "t0": ctrl.clock, "dur": float(xfade)}
                ctrl._xf_apply(self.xf, 0.0)
        else:
            if old is not None and self.timed:
                old.stop(0.05)
            try:
                ctrl.start_cue(cue, cascade=False)
            finally:
                ctrl._play_once = None
        self.current = cue.id
        self.spawned.add(cue.id)
        self._schedule()
        ctrl.changed.emit()

    def _schedule(self):
        c = self.cue
        if getattr(self, "tap", False) and self.mode in ("loop", "rloop"):
            self.next_at = None           # con il Tap Tempo decide il battito (tick)
            return
        if not self.timed:
            self.next_at = None
            return
        hold = float(c.group_hold or 0)
        xf = float(c.group_xfade or 0)
        if self.playlist:
            # la successiva parte alla fine della corrente (o prima, se c'è un crossfade); senza durata
            # nota (es. una cue OSC) si aspetta che la cue finisca da sola
            if xf > 0 and (self.k + 1 < len(self.order) or self.cue.group_loop):
                inst = self.ctrl.instances.get(self.current)
                tot = inst.total() if inst is not None else None
                self.xf_eff = min(xf, tot * 0.5) if tot else 0.0     # mai più di metà della cue
                self.next_at = self.ctrl.clock + (tot - self.xf_eff) if tot else None
            else:
                self.next_at = None
            return
        if hold > 0:
            self.next_at = self.ctrl.clock + hold
            return
        inst = self.ctrl.instances.get(self.current)
        tot = inst.total() if inst is not None else None
        self.next_at = self.ctrl.clock + (max(0.5, tot - xf) if tot else 10.0)

    def advance(self, xfade=None):
        """Cue successiva del loop (o del random loop), con crossfade."""
        if self.done:
            return
        if self.playlist:
            if self.k + 1 >= len(self.order):
                if not self.cue.group_loop:
                    self.next_at = None    # era l'ultima: il gruppo finisce quando finisce lei
                    return
                last = self.order[-1]       # ricomincia; la random playlist rimescola (mai la stessa di fila)
                if self.mode == "rplaylist" and len(self.order) > 1:
                    self.rng.shuffle(self.order)
                    if self.order[0].id == last.id:
                        self.order.append(self.order.pop(0))
                self.k = -1
            self.k += 1
            xf = getattr(self, "xf_eff", 0.0) if self.next_at is not None else 0.0
            self._play(self.order[self.k], xf)
            return
        if self.mode == "loop":
            self.k = (self.k + 1) % len(self.order)
            nxt = self.order[self.k]
        else:
            nxt = self._pick()
        self._play(nxt, float(self.cue.group_xfade or 0) if xfade is None else xfade)

    def tick(self, now, dt):
        m = getattr(self, "morph", None)
        if m is not None and not m.done:
            m.step(dt)
        self._tick_group(now, dt)

    def _tick_group(self, now, dt):
        if self.done or self.paused:
            return
        self.elapsed += dt
        ctrl = self.ctrl
        if self.xf is not None:
            t = (ctrl.clock - self.xf["t0"]) / max(1e-6, self.xf["dur"])
            ctrl._xf_apply(self.xf, t)
            if t >= 1.0:
                ctrl._xf_finish(self.xf)
                self.xf = None
        if self.tap and self.mode in ("loop", "rloop"):
            # Tap Tempo: si cambia cue solo sul battito (una cue più corta lascia silenzio fino al battito,
            # una più lunga viene tagliata con il crossfade, mai più lungo di metà intervallo)
            if self.beat_next is not None and ctrl.clock >= self.beat_next:
                iv = tap_interval(self.cue)
                self.beat_next += iv
                if self.beat_next < ctrl.clock:          # rimasti indietro (pausa, sistema lento): si riallinea
                    self.beat_next = ctrl.clock + iv
                self.advance(min(float(self.cue.group_xfade or 0), iv * 0.5))
            return
        if self.playlist:
            cur = ctrl.instances.get(self.current)
            ended = cur is None or cur.done
            if self.next_at is not None and ctrl.clock >= self.next_at:
                self.advance()
            elif ended and self.xf is None:
                if self.k + 1 < len(self.order) or self.cue.group_loop:
                    self.advance()
                else:
                    self.finish()
            return
        if self.mode in ("loop", "rloop"):
            cur = ctrl.instances.get(self.current)
            if self.timed and self.next_at is not None and ctrl.clock >= self.next_at:
                self.advance()
            elif cur is None and self.xf is None:
                if self.timed:
                    self.advance()          # la cue è finita prima del tempo: si passa alla successiva
            return
        # random / all: il gruppo resta attivo finché suonano le sue cue
        pending = {p[1].id for p in ctrl.pending}
        if not any(k in ctrl.instances or k in pending for k in self.spawned):
            self.finish()

    def exit(self, fade=None):
        """Esce dal gruppo: niente più avanzamenti; la cue corrente sfuma (o finisce da sola)."""
        if self.done:
            return
        ctrl = self.ctrl
        if self.xf is not None:
            ctrl._xf_finish(self.xf)
            self.xf = None
        if fade is None:
            fade = max(0.1, float(self.cue.group_xfade or 0)) if self.cue.group_exit == "fade" else None
        if fade is not None:
            for k in list(self.spawned):
                inst = ctrl.instances.get(k)
                if inst is not None:
                    inst.stop(fade)
        # il playhead lascia il gruppo
        if self.lst is not None:
            from .groups import block_end
            i = self.lst.index_of(self.cue.id)
            ph = ctrl.playhead_of(self.lst)
            end = block_end(self.lst.cues, i)
            if i >= 0 and i <= ph < end:
                ctrl.set_playhead(end, self.lst)
        self.cascade = False
        self.user_stopped = True
        self.finish()

    def stop(self, fade=0.0):
        self.exit(fade)

    def pause(self, on):
        self.paused = on

    def total(self):
        return None


class TextInstance(Instance):
    """Testo in uscita (sottotitoli): con «sequence» ogni GO passa alla frase successiva; dopo l'ultima il
    GO successivo esce (il testo sfuma e il GO va alla cue seguente). ESC esce subito.
    Con «srt» i sottotitoli seguono la posizione del file della cue audio/video agganciata (IN, loop, pausa,
    salti compresi) e la cue finisce quando finisce quella."""

    def start(self, silent=False):
        from .text_render import split_phrases
        c = self.cue
        self.lst, _i = self.ctrl.show.list_of(c.id)
        self.layers = []         # [(layer, chiave, inviluppo)]
        self.n = 0
        self.idx = 0
        if c.text_mode == "srt":
            self.phrases = [""]
            self._srt_seen = False       # la cue agganciata è partita (quando finisce, finiscono i sottotitoli)
            self._srt_text = None        # testo in uscita
            self._srt_pos = None         # posizione del file agganciato
            self._srt_lang = ""
            self._remote = None          # slave normale: (posizione del file sul master, orologio, suona)
            self._srt_tick()
            return
        self.phrases = split_phrases(c.text_content) if c.text_mode == "sequence" else [c.text_content or ""]
        if not self.phrases:
            self.phrases = [""]
        self._rec_start()
        self._show(0, float(c.text_fade or 0))

    # --- tempi memorizzati della sequenza (per i sottotitoli SRT)
    def _rec_start(self):
        """Con «Memorizza i tempi» ogni frase registra quando compare e quando sparisce, in secondi del file
        della cue agganciata (se suona) o dall'avvio della cue. Cambiando riferimento i tempi vecchi si tolgono."""
        c = self.cue
        self._rec = c.text_mode == "sequence" and bool(c.text_rec) and not getattr(self.ctrl, "_mirroring", False)
        self._rec_cur = None
        self._rec_last = None
        if not self._rec:
            return
        tg = self._srt_target()
        ref = c.srt_target if tg is not None else ""
        if ref != (c.text_times_ref or "") and any(c.text_times or []):
            c.text_times = []
        c.text_times_ref = ref
        self._rec_ref = tg

    def _rec_time(self):
        tg = self._rec_ref
        if tg is None:
            return self.elapsed
        if not tg.done:
            try:
                self._rec_last = (float(tg.position()), self.ctrl.clock)
            except Exception:
                pass
        end = getattr(tg, "end_pos", None) if tg.done else None
        if end is not None:
            return end                   # il file agganciato è finito prima: la sua posizione all'ultimo istante
        if self._rec_last is None:
            return 0.0
        pos, at = self._rec_last
        return pos + (self.ctrl.clock - at if tg.done else 0.0)

    def _rec_mark(self, idx):
        """La frase idx compare (None = esce tutto): chiude quella in uscita, apre la nuova."""
        if not getattr(self, "_rec", False):
            return
        c = self.cue
        t = round(self._rec_time(), 3)
        times = [list(x) if isinstance(x, (list, tuple)) and len(x) == 2 else [None, None]
                 for x in (c.text_times or [])]
        need = max(len(self.phrases), (idx + 1) if idx is not None else 0)
        while len(times) < need:
            times.append([None, None])
        if self._rec_cur is not None and self._rec_cur < len(times):
            times[self._rec_cur][1] = t
        if idx is not None:
            times[idx] = [t, None]
        self._rec_cur = idx
        c.text_times = times
        self.ctrl.show.dirty = True

    # --- sottotitoli a tempo (SRT)
    def _srt_target(self):
        """Istanza in corso della cue agganciata (None se non c'è o non suona)."""
        tid = self.cue.srt_target
        inst = self.ctrl.instances.get(tid) if tid else None
        return inst if (inst is not None and not inst.done) else None

    def _srt_parsed(self):
        from . import srt
        tk = srt.pick_track(self.cue, self.ctrl.show)
        if tk is None:
            self._srt_lang = ""
            return None
        self._srt_lang = srt.norm_lang(tk.get("lang"))
        return srt.parse(tk.get("srt") or "")

    def _srt_tick(self):
        tg = self._srt_target()
        rem = getattr(self, "_remote", None)
        if tg is None and rem is not None:           # testo mostrato per il master (slave normale)
            pos = rem[0] + ((self.ctrl.clock - rem[1]) if rem[2] else 0.0)
        elif tg is None:
            if self._srt_seen:                       # la cue agganciata è finita (o è stata fermata)
                self.stop(float(self.cue.text_fade or 0))
            return
        else:
            try:
                pos = float(tg.position())
            except Exception:
                return
        self._srt_seen = True
        p = self._srt_parsed()
        self._srt_pos = pos
        t = pos - float(self.cue.srt_offset or 0)
        text = p.text_at(t) if p is not None else ""
        self.idx = p.index_at(t) if p is not None else 0
        self.phrases = p.entries if p is not None else [""]
        if text != self._srt_text:
            self._srt_text = text
            self._show_text(text, min(float(self.cue.text_fade or 0), 0.25))

    def _image(self, text):
        from .text_render import render_text
        W, H = self.ctrl.comp.out_size
        return render_text(self.cue, text, int(W), int(H))

    def _show(self, idx, fade):
        self._rec_mark(idx)
        self._show_text(self.phrases[idx], fade)
        self.idx = idx
        self.ctrl.changed.emit()

    def _show_text(self, text, fade):
        """Il testo in uscita sfuma, quello nuovo entra (nessun layer per un testo vuoto dei sottotitoli)."""
        ctrl = self.ctrl
        now = ctrl.clock
        for lay, key, env in self.layers:        # la frase precedente sfuma
            env.ramp_to(now, 0.0, fade)
        if not text and self.cue.text_mode == "srt":
            ctrl.comp.changed()
            return
        self.n += 1
        key = f"{self.key}#t{self.n}"
        lay = ctrl.comp.add(key, int(self.cue.layer), "stretch", cue=None)
        lay.preview_only = bool(self.cue.text_no_master)
        lay.image = self._image(text)
        env = Envelope(0.0 if fade > 0 else 1.0)
        if fade > 0:
            env.ramp_to(now, 1.0, fade)
        lay.opacity = env.get(now) * self.trim_op
        self.layers.append((lay, key, env))
        ctrl.comp.changed()

    @property
    def captures_go(self):
        return self.cue.text_mode == "sequence" and not self.done and self.idx < len(self.phrases) - 1 \
            and not getattr(self, "_mirror", False)          # testo mostrato per il master: lo comanda lui

    def next(self):
        if self.cue.text_mode != "srt" and self.idx < len(self.phrases) - 1:
            self._show(self.idx + 1, float(self.cue.text_fade or 0))

    def prev(self):
        if self.cue.text_mode != "srt" and self.idx > 0:
            self._show(self.idx - 1, float(self.cue.text_fade or 0))

    def goto(self, idx):
        if self.cue.text_mode != "srt" and 0 <= idx < len(self.phrases):
            self._show(idx, float(self.cue.text_fade or 0))

    def refresh(self):
        """Testo o stile modificati durante la riproduzione: ridisegna la frase corrente."""
        from .text_render import split_phrases
        c = self.cue
        if c.text_mode == "srt":
            for lay, _k, _e in self.layers:
                lay.preview_only = bool(c.text_no_master)
            if self.layers:
                self.layers[-1][0].image = self._image(self._srt_text or "")
                self.layers[-1][0].z = int(c.layer)
                self.ctrl.comp.changed()
            return
        self.phrases = (split_phrases(c.text_content) if c.text_mode == "sequence" else [c.text_content or ""]) or [""]
        self.idx = min(self.idx, len(self.phrases) - 1)
        for lay, _k, _e in self.layers:
            lay.preview_only = bool(c.text_no_master)
        if self.layers:
            lay = self.layers[-1][0]
            lay.image = self._image(self.phrases[self.idx])
            lay.z = int(c.layer)
            self.ctrl.comp.changed()

    def tick(self, now, dt):
        if self.done:
            return
        if not self.paused:
            self.elapsed += dt
        keep = []
        for lay, key, env in self.layers:
            v = env.get(now)
            lay.opacity = v * self.trim_op
            if v <= 0.001 and (lay, key, env) is not self.layers[-1]:
                self.ctrl.comp.remove(key, lay)
            else:
                keep.append((lay, key, env))
        self.layers = keep
        if getattr(self, "_closing", False) and all(env.get(now) <= 0.001 for _l, _k, env in self.layers):
            self.finish()
            return
        if self.cue.text_mode == "srt":
            if not self.paused and not getattr(self, "_closing", False):
                self._srt_tick()
            return
        if getattr(self, "_rec", False) and self._rec_ref is not None and not self._rec_ref.done:
            self._rec_time()                     # ultima posizione nota del file di riferimento
        d = float(self.cue.duration or 0)
        if self.cue.text_mode == "free" and d > 0 and self.elapsed >= d:
            self.stop(float(self.cue.text_fade or 0))

    def stop(self, fade=0.0):
        if getattr(self, "_rec_cur", None) is not None:
            self._rec_mark(None)
        self.user_stopped = True
        if fade > 0:
            now = self.ctrl.clock
            for lay, key, env in self.layers:
                env.ramp_to(now, 0.0, fade)
            self._closing = True
        else:
            self.finish()

    def total(self):
        return None

    def progress(self):
        if self.cue.text_mode == "srt":
            tg = self._srt_target()
            tot = tg.total() if tg is not None else None
            return min(1.0, max(0.0, self._srt_pos / tot)) if (tot and self._srt_pos is not None) else None
        return (self.idx + 1) / len(self.phrases) if self.cue.text_mode == "sequence" else None

    def status_text(self):
        if self.cue.text_mode == "srt":
            if not self._srt_seen:
                tg = self.ctrl.show.by_id(self.cue.srt_target) if self.cue.srt_target else None
                return tr("SRT: in attesa di «{0}»", tg.label()) if tg is not None else tr("SRT: nessuna cue agganciata")
            return tr("SRT {0} · {1}/{2}", self._srt_lang or "?", self.idx, len(self.phrases))
        if self.cue.text_mode == "sequence":
            return tr("frase {0}/{1}", self.idx + 1, len(self.phrases))
        return "testo"

    def cleanup(self):
        if getattr(self, "_rec_cur", None) is not None:
            self._rec_mark(None)
        for lay, key, env in self.layers:
            self.ctrl.comp.remove(key, lay)
        self.layers = []


def _hex_rgb(c):
    c = str(c or "").lstrip("#")
    if len(c) == 6:
        try:
            return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))
        except ValueError:
            return None
    return None


class ClockMorph:
    """Cambia preset di un orologio: numeri, liste di numeri (area) e colori sfumano nella durata; gli altri
    valori (tipo, carattere, opzioni, cue degli eventi) cambiano subito per le regole e in dissolvenza per
    l'immagine: «old» è la vista con i valori di prima, da mostrare sotto quella nuova che entra (mix 0 → 1)."""

    def __init__(self, view, preset, dur, shape, now):
        import copy as _copy
        self.view = view
        self.t0 = now
        self.dur = max(0.0, float(dur or 0))
        self.shape = "linear" if shape == "db" else (shape or "scurve")
        self.num, self.col = {}, {}
        disc = {}
        for k, v in preset.items():
            cur = getattr(view, k, None)
            if cur == v:
                continue
            if _is_num(cur) and _is_num(v):
                self.num[k] = (float(cur), float(v))
            elif isinstance(cur, list) and isinstance(v, list) and len(cur) == len(v) \
                    and all(_is_num(x) for x in cur + v):
                self.num[k] = ([float(x) for x in cur], [float(x) for x in v])
            elif _hex_rgb(cur) and _hex_rgb(v):
                self.col[k] = (_hex_rgb(cur), _hex_rgb(v), v)
            else:
                disc[k] = (_copy.deepcopy(cur), _copy.deepcopy(v))
        self.old = None
        if disc and self.dur > 0:
            self.old = CueView(view._cue)                 # l'orologio di prima, per la dissolvenza
            for k, ov in view._ov.items():
                self.old.override(k, ov)
            for k, (a, _b) in disc.items():
                self.old.override(k, a)
        for k, (_a, b) in disc.items():
            view.override(k, b)
        self.mix = 0.0 if self.old is not None else 1.0
        self.moving = True
        self.done = False
        self._apply(0.0 if self.dur > 0 else 1.0)
        if self.dur <= 0:
            self.done = True

    def _apply(self, t):
        from .media import fade_shape
        f = float(fade_shape(t, self.shape))
        for k, (a, b) in self.num.items():
            if isinstance(a, list):
                self.view.override(k, [x + (y - x) * f for x, y in zip(a, b)])
            else:
                self.view.override(k, a + (b - a) * f)
        for k, (a, b, final) in self.col.items():
            self.view.override(k, final if f >= 1.0 else
                               "#%02x%02x%02x" % tuple(int(round(x + (y - x) * f)) for x, y in zip(a, b)))
        if self.old is not None:
            # l'orologio di prima segue gli stessi numeri e colori (si muovono insieme) e sfuma via
            for k in list(self.num) + list(self.col):
                self.old.override(k, getattr(self.view, k))
            self.mix = f
        self.moving = bool(self.num or self.col or self.old is not None) and t < 1.0

    def step(self, now):
        if self.done:
            return
        t = (now - self.t0) / self.dur if self.dur > 0 else 1.0
        self._apply(min(1.0, max(0.0, t)))
        if t >= 1.0:
            self.done = True
            self.old = None
            self.mix = 1.0


class ClockInstance(Instance):
    """Cue Orologio. Digitale e analogico mostrano l'ora del computer (la pausa non le ferma); conto alla
    rovescia e cronometro contano il tempo della cue (la pausa li ferma). Dall'avviso — secondi dallo zero nel
    conto alla rovescia, tempo parziale nel cronometro — colore diverso e/o lampeggio, con un beep a ogni
    lampeggio se chiesto; alla partenza, all'avviso e alla fine (zero / tempo massimo) un beep e/o una cue.
    Su uno slave normale (orologio «non inviare allo schermo master») segue il tempo del master e non fa né
    beep né cue: quelli li fa il master."""
    BLINK = 1.0             # periodo del lampeggio (s): acceso nella prima metà di ogni secondo

    def start(self, silent=False):
        ctrl = self.ctrl
        self.view = CueView(self.cue)   # valori di questa esecuzione: quelli della cue, o di un preset richiamato
        self.pmorph = None              # Cambia preset in corso (ClockMorph)
        self.lay_a = None               # orologio di prima durante il cambio di tipo / stile (dissolvenza)
        c = self.view
        self._mirror = bool(getattr(ctrl, "_mirroring", False))
        self._remote = None             # slave: (tempo sul master, orologio locale, sta contando)
        self._fired = set()
        self._tag = None                # secondo dell'ultimo beep di lampeggio
        self._sig = None
        self._beeps = []
        self._closing = False
        self._ended = False
        fade = max(0.0, float(c.clock_fade or 0))
        self.env = Envelope(0.0 if fade > 0 else 1.0)
        if fade > 0:
            self.env.ramp_to(ctrl.clock, 1.0, fade)
        self.lkey = f"{self.key}#clock"
        self.lay = ctrl.comp.add(self.lkey, int(c.layer), "stretch", cue=None)
        self.lay.preview_only = bool(c.clock_no_master)
        self.lay.opacity = self.env.get(ctrl.clock) * self.trim_op
        if not self.wall:
            self._event("start")
        self._update()

    @property
    def wall(self):
        return self.view.clock_mode in ("digital", "analog")

    # --- tempo
    def value(self, view=None):
        """Conto alla rovescia: secondi rimasti; cronometro: secondi passati."""
        c = self.view if view is None else view
        e = self.elapsed
        if c.clock_mode == "countdown":
            return float(c.clock_cd_start or 0) - e
        return e

    def _phase(self, view=None):
        """(fase, frazione del secondo per il lampeggio, secondo intero): fase «run», «warn» o «end»."""
        c = self.view if view is None else view
        e = self.elapsed
        if c.clock_mode == "countdown":
            rem = float(c.clock_cd_start or 0) - e
            if rem <= 0:
                return "end", (-rem) % 1.0, math.floor(rem)
            frac = math.ceil(rem) - rem
            warn = float(c.clock_cd_warn or 0)
            return ("warn" if warn > 0 and rem <= warn + 1e-9 else "run"), frac, math.ceil(rem)
        mx, part = float(c.clock_tm_max or 0), float(c.clock_tm_partial or 0)
        if mx > 0 and e >= mx:
            return "end", (e - mx) % 1.0, math.floor(e)
        return ("warn" if part > 0 and e >= part else "run"), e % 1.0, math.floor(e)

    def _event(self, name):
        """Partenza, avviso o fine: beep e cue (una volta sola; mai sulle copie degli slave)."""
        if name in self._fired:
            return
        self._fired.add(name)
        if self._mirror or self.blind:
            return
        c = self.view
        if getattr(c, f"clock_beep_{name}", False):
            self.beep(1500.0 if name == "end" else 1000.0, 0.6 if name == "end" else 0.2)
        ref = getattr(c, f"clock_cue_{name}", "") or ""
        if ref:
            tg = self.ctrl.show.resolve_target(ref) or self.ctrl.show.by_id(ref)
            if tg is None:
                self.ctrl.message.emit(tr("Orologio «{0}»: cue «{1}» non trovata", c.label(), ref))
            elif tg.id != c.id:
                self.ctrl.trigger(tg, cascade=True, depth=getattr(self.ctrl, "_depth", 0) + 1)

    def beep(self, freq=1000.0, dur=0.15):
        from .live_video import beep as tone
        ctrl = self.ctrl
        lvl = float(self.view.clock_beep_db or 0)
        if lvl <= -60 or ctrl.audio is None:
            return
        v = Voice(tone(freq, dur), 0.0, 0.0, False, 0.0, 0.0, 0, db_to_lin(lvl), None, 0.0, 0.0)
        v.src_id = self.cue.id
        key = f"{self.key}#beep{len(self._beeps)}#{int(ctrl.clock * 1000)}"
        try:
            ctrl.audio.play(key, v, self.view.audio_device or None)
            self._beeps.append(key)
        except Exception as e:  # noqa: BLE001 - scheda assente: l'orologio va avanti lo stesso
            ctrl.message.emit(tr("Orologio «{0}»: beep non riprodotto ({1})", self.cue.label(), e))

    # --- disegno
    def state(self, view=None):
        """Cosa mostrare adesso (e la firma per ridisegnare solo quando cambia). view: i valori da usare
        (di serie quelli di questa esecuzione; durante un cambio di preset anche quelli di prima)."""
        from .clock_render import counter_text
        c = self.view if view is None else view
        if c.clock_mode in ("digital", "analog"):
            t = time.localtime()
            if c.clock_mode == "analog":
                st = {"h": t.tm_hour, "m": t.tm_min, "s": t.tm_sec if c.clock_seconds else 0}
            else:
                st = {"text": time.strftime("%H:%M:%S" if c.clock_seconds else "%H:%M", t)}
            st.update(color=c.clock_color, visible=True)
            return st
        ph, frac, _n = self._phase(c)
        hot = ph in ("warn", "end")
        color = c.clock_warn_color if (hot and c.clock_warn_recolor) else c.clock_color
        visible = not (hot and c.clock_warn_blink) or frac < 0.5
        val = self.value(c)
        if ph == "end" and c.clock_end != "over":         # fermo sullo zero / sul tempo massimo
            val = 0.0 if c.clock_mode == "countdown" else float(c.clock_tm_max or 0)
        return {"text": counter_text(c, val), "color": color, "visible": visible}

    def _update(self):
        c = self.view
        if not self.wall and not self._ended:
            ph, _frac, n = self._phase()
            has_warn = float((c.clock_cd_warn if c.clock_mode == "countdown" else c.clock_tm_partial) or 0) > 0
            if ph in ("warn", "end") and has_warn:
                self._event("warn")
            if ph == "warn" and n != self._tag:            # un beep a ogni lampeggio (a ogni secondo)
                self._tag = n
                if c.clock_blink_beep and not self._mirror and not self.blind:
                    self.beep(1000.0, 0.1)
            if ph == "end":
                self._ended = True
                self._event("end")
                if c.clock_end == "stop" and not self._mirror:
                    self.stop(max(0.0, float(c.clock_fade or 0)))
        from .clock_render import render_clock
        W, H = self.ctrl.comp.out_size
        pm = self.pmorph
        old_view = pm.old if (pm is not None and pm.old is not None) else None
        st = self.state()
        st_a = self.state(old_view) if old_view is not None else None
        geo = tuple((k, str(getattr(c, k))) for k in ("clock_area", "clock_color", "clock_bg", "clock_bg_opacity",
                                                       "clock_accent", "clock_warn_color", "clock_font",
                                                       "clock_bold", "clock_mode"))
        sig = (tuple(sorted(st.items())), geo, tuple(sorted(st_a.items())) if st_a else None)
        if sig != self._sig:
            self._sig = sig
            self.lay.image = render_clock(c, st, int(W), int(H))
            if old_view is not None:
                if self.lay_a is None:
                    self.lay_a = self.ctrl.comp.add(self.lkey + "#a", int(c.layer), "stretch", cue=None)
                    self.lay_a.preview_only = bool(c.clock_no_master)
                self.lay_a.image = render_clock(old_view, st_a, int(W), int(H))
            self.ctrl.comp.changed()
        if old_view is None and self.lay_a is not None:
            self.ctrl.comp.remove(self.lkey + "#a", self.lay_a)
            self.lay_a = None

    def refresh(self):
        """Modificata nell'ispettore mentre va: si ridisegna (anche colori, area, layer, schermo master)."""
        self._sig = None
        self.lay.preview_only = bool(self.view.clock_no_master)
        self.lay.z = int(self.view.layer)
        if not self.wall and self._ended and self._phase()[0] != "end":
            self._ended = False                 # tempo di fine allungato: si torna a contare
            self._fired.discard("end")
        self._update()

    live_edit = refresh

    def tick(self, now, dt):
        if self.done:
            return
        if self._remote is not None:                 # slave: il tempo è quello del master
            e, at, go = self._remote
            self.elapsed = e + ((self.ctrl.clock - at) if go else 0.0)
        elif not self.paused:
            self.elapsed += dt
        pm = self.pmorph
        if pm is not None:
            pm.step(now)
            self._sig = None if pm.moving else self._sig
            if pm.done:
                self.pmorph = None
                self._sig = None
        op = self.env.get(now) * self.trim_op
        f = pm.mix if pm is not None else 1.0
        self.lay.opacity = op * f
        if self.lay_a is not None:
            self.lay_a.opacity = op * (1.0 - f)
        if self._closing and self.env.get(now) <= 0.001:
            self.finish()
            return
        if self._beeps:                              # beep finiti: via dal mixer
            keep = []
            for k in self._beeps:
                v = self.ctrl.audio.get(k)
                if v is None or v.done:
                    self.ctrl.audio.remove(k)
                else:
                    keep.append(k)
            self._beeps = keep
        self._update()

    def wall_tick(self):
        """Pausa generale: l'orologio con l'ora va avanti lo stesso."""
        if not self.done and self.wall:
            self._update()

    def stop(self, fade=0.0):
        self.user_stopped = True
        if fade > 0 and not self._closing:
            self.env.ramp_to(self.ctrl.clock, 0.0, fade)
            self._closing = True
        elif fade <= 0:
            self.finish()

    def total(self):
        c = self.view
        if c.clock_mode == "countdown":
            return float(c.clock_cd_start or 0) or None
        if c.clock_mode == "timer":
            return float(c.clock_tm_max or 0) or None
        return None

    def progress(self):
        t = self.total()
        return max(0.0, min(1.0, self.elapsed / t)) if t else None

    def status_text(self):
        if self.wall:
            return time.strftime("%H:%M:%S")
        return self.state()["text"]

    def morph_to(self, preset, dur, shape):
        """Cambia preset: i numeri (area, opacità dello sfondo, volume dei beep, tempi) e i colori sfumano,
        il resto (tipo di orologio, carattere, opzioni) cambia con una dissolvenza tra l'orologio di prima e
        quello nuovo; le regole del conto (avviso, fine, eventi) sono subito quelle del preset."""
        was_end = self._ended
        self.pmorph = ClockMorph(self.view, preset, dur, shape, self.ctrl.clock)
        self._sig = None
        self.lay.z = int(self.view.layer)
        self.lay.preview_only = bool(self.view.clock_no_master)
        if not self.wall and was_end and self._phase()[0] != "end":
            self._ended = False                         # nuovo tempo: si torna a contare
            self._fired.discard("end")
        self._update()

    def cleanup(self):
        if self.lay_a is not None:
            self.ctrl.comp.remove(self.lkey + "#a", self.lay_a)
            self.lay_a = None
        self.ctrl.comp.remove(self.lkey, self.lay)
        for k in self._beeps:
            try:
                self.ctrl.audio.remove(k)
            except Exception:  # noqa: BLE001
                pass
        self._beeps = []


class MidiOutInstance(Instance):
    """Invia i messaggi MIDI della cue (con le eventuali attese tra un messaggio e l'altro)."""

    def start(self, silent=False):
        from .remote import midi_out
        c = self.cue
        port = c.mo_port or self.ctrl.show.settings.get("midi_out_port", "")
        try:
            n = midi_out.send_script(port, c.mo_msgs)
        except Exception as e:
            self.ctrl.message.emit(tr("MIDI out '{0}': {1}", c.label(), e))
        else:
            from .outputs import held
            self.ctrl.message.emit(tr("MIDI out ← {0}: non inviato (ridondanza: lo invia il master)", c.label())
                                   if held() else tr("MIDI out ← {0}: {1} messaggi", c.label(), n))
        self.finish()


class GroupExitInstance(Instance):
    """«Esci dal gruppo»: chiude il gruppo indicato (utile per i random loop avanzati col GO) e, se il playhead
    è dentro il gruppo, lo porta sulla prima cue da eseguire dopo il gruppo: il GO seguente continua da lì."""

    def start(self, silent=False):
        c = self.cue
        tg = self.ctrl.show.resolve_target(c.target) if c.target else None
        if tg is None and c.group:
            tg = self.ctrl.show.by_id(c.group)
        inst = self.ctrl.instances.get(tg.id) if tg is not None else None
        if tg is None:
            self.ctrl.message.emit(tr("'{0}': gruppo non trovato", c.label()))
        else:
            if isinstance(inst, GroupInstance):
                inst.exit()
                self.ctrl.message.emit(tr("Uscita dal gruppo «{0}»", tg.label()))
            self._after_group(tg)
        self.cascade = False
        self.finish()

    def _after_group(self, tg):
        from .groups import block_end
        ctrl = self.ctrl
        lst, hi = ctrl.show.list_of(tg.id)
        if lst is None:
            return
        end = block_end(lst.cues, hi)
        if not (hi <= ctrl.playhead_of(lst) < end):
            return                                  # playhead già fuori dal gruppo: lo si lascia dov'è
        j = end
        while j < len(lst.cues) and not ctrl._go_ok(lst.cues[j], lst):
            j += 1
        ctrl._ph_moves += 1                         # il GO che l'ha avviata non lo rimette nel gruppo
        ctrl.set_playhead(j, lst)


def stop_panel_targets(show, cue):
    """Liste fermate da una cue «Stop panel»: la MAIN se scelta, poi tutti i PANEL (anche quelli creati
    dopo) oppure quelli scelti."""
    ids = list(cue.sp_panels or [])
    out = [show.main] if show.main.id in ids else []
    if "*" in ids:
        return out + list(show.panels)
    return out + [lst for lst in show.panels if lst.id in ids]


class StopPanelInstance(Instance):
    """Ferma le cue dei PANEL scelti (o di tutti), con un fade facoltativo. Le altre liste continuano."""

    def start(self, silent=False):
        c = self.cue
        ctrl = self.ctrl
        lists = stop_panel_targets(ctrl.show, c)
        fade = float(c.stop_fade or 0)
        ids = {x.id for lst in lists for x in lst.cues} - {c.id}
        ctrl.pending = [p for p in ctrl.pending if p[1].id not in ids]
        for inst in list(ctrl.instances.values()):
            if inst.cue.id in ids and not inst.done:
                inst.stop(fade)
        names = ", ".join(f"«{lst.name}»" for lst in lists) or tr("nessuna lista")
        ctrl.message.emit(tr("Stop panel: {0}", names) + (tr(" (fade {0:g} s)", fade) if fade > 0 else ""))
        ctrl.changed.emit()
        self.finish()


class MixerInstance(Instance):
    """Comando a un mixer: mute/unmute di uno o più canali, oppure fader (con fade facoltativo).
    Con il fade la cue resta attiva per la sua durata (STOP la interrompe)."""

    def start(self, silent=False):
        from .mixers import parse_numbers
        c = self.cue
        mm = getattr(self.ctrl, "mixers", None)
        self.fade = 0.0
        self.handle = None
        conf = mm.find(c.mix_target) if mm is not None else None
        if conf is None:
            self.ctrl.message.emit(tr("Mixer '{0}': nessun mixer selezionato", c.label()))
            self.finish()
            return
        if c.mix_action == "control":
            if not c.mix_ctl:
                self.ctrl.message.emit(tr("Mixer '{0}': nessun controllo scelto", c.label()))
            else:
                mm.set_control(c.mix_target, c.mix_ctl, int(c.mix_ctl_value or 0))
            self.finish()
            return
        if c.mix_action in ("mute", "unmute"):
            from .mixers import mute_states
            states = mute_states(c)
            if not states:
                self.ctrl.message.emit(tr("Mixer '{0}': nessun mute da cambiare", c.label()))
            for kind, st in states.items():
                for flag in (True, False):
                    nums = sorted(n for n, v in st.items() if v is flag)
                    if nums:
                        mm.mute(c.mix_target, kind, nums, flag)
            self.finish()
            return
        nums = parse_numbers(c.mix_channels) or []
        if not nums:
            self.ctrl.message.emit(tr("Mixer '{0}': nessun canale indicato", c.label()))
            self.finish()
            return
        if c.mix_action == "duck":
            # i fader seguono la curva del ducking finché la cue è attiva (STOP li riporta al livello)
            self.hooked = (c.mix_target, c.mix_kind, list(nums))
            self._sent = None
            self._sent_at = -1.0
            duck = self.ctrl.audio.duck
            duck.hook(self.key, True)
            if duck.error:
                self.ctrl.message.emit(tr("Mixer '{0}': ducking — {1}", c.label(), duck.error))
            self._duck_send(force=True)
            return
        self.fade = max(0.0, float(c.mix_fade or 0))
        for n in nums:
            h = mm.fader(c.mix_target, c.mix_kind, n, float(c.mix_level), self.fade)
            self.handle = self.handle or h
        if self.fade <= 0:
            self.finish()

    hooked = None

    @property
    def duck_db(self):
        return float(self.cue.mix_duck_db or 0) if self.hooked else 0.0

    def _duck_send(self, force=False, level_only=False):
        """Porta i fader a «livello − riduzione × inviluppo» (al massimo 25 volte al secondo)."""
        mm = getattr(self.ctrl, "mixers", None)
        if mm is None or not self.hooked:
            return
        c = self.cue
        mid, kind, nums = self.hooked
        env = 0.0 if level_only else (self.ctrl.audio.duck.env if self.ctrl.audio.duck.listening else 0.0)
        v = round(float(c.mix_level) - float(c.mix_duck_db or 0) * env, 1)
        if not force:
            if self._sent is not None and abs(v - self._sent) < 0.3 and not (env == 0.0 and v != self._sent):
                return
            if self.elapsed - self._sent_at < 0.04:
                return
        self._sent, self._sent_at = v, self.elapsed
        for n in nums:
            mm.fader(mid, kind, n, v, 0.0, report=force)

    def tick(self, now, dt):
        super().tick(now, dt)
        if self.hooked:
            if not self.paused:
                self._duck_send()
            return
        if self.elapsed >= self.fade + 0.1:
            self.finish()

    def total(self):
        if self.hooked:
            return None
        return self.fade or None

    def cleanup(self):
        if self.hooked:
            self._duck_send(force=True, level_only=True)      # sganciato: fader al livello normale
            self.ctrl.audio.duck.hook(self.key, False)
            self.hooked = None

    def stop(self, fade=0.0):
        self.user_stopped = True
        if self.hooked:
            self.finish()
            return
        mm = getattr(self.ctrl, "mixers", None)
        if mm is not None:
            from .mixers import parse_numbers
            for n in parse_numbers(self.cue.mix_channels) or []:
                mm._stop_fade(self.cue.mix_target, self.cue.mix_kind, n)
        self.finish()


def osc_target(c, settings):
    """(host, porta, indirizzo, argomenti) di una cue OSC: manuale o da dispositivo con profilo."""
    if c.osc_device:
        dev = next((d for d in settings.get("osc_devices") or [] if d.get("id") == c.osc_device), None)
        if dev is None:
            raise RuntimeError(tr("dispositivo OSC non configurato (Audio › Audio, OSC e MIDI › OSC)"))
        from .osc_profiles import render
        address, args = render(dev.get("profile"), c.osc_cmd, c.osc_params or {})
        return dev.get("host"), int(dev.get("port") or 0), address, args
    return c.osc_host, int(c.osc_port), c.osc_address, c.osc_args


def osc_fade_index_for(c, settings):
    """Indice dell'argomento che sfuma in una cue OSC (comando del profilo con un parametro «fade», o l'argomento
    scelto di un indirizzo scritto a mano), o None se il comando non ha un valore che può sfumare."""
    if c.osc_device:
        dev = next((d for d in settings.get("osc_devices") or [] if d.get("id") == c.osc_device), None)
        if dev is None:
            return None
        from .osc_profiles import fade_param
        return fade_param(dev.get("profile"), c.osc_cmd)[0]
    return max(0, int(c.osc_fade_arg or 1) - 1)


class OscInstance(Instance):
    """Cue OSC: un messaggio, o (fade > 0) una serie di messaggi che portano un valore numerico dal valore di
    prima a quello della cue. Il valore di prima è quello di «da» se attivo, se no l'ultimo mandato da Cuevivo a
    quell'indirizzo (anche da un'altra cue), se no 0. Stop e Panico lo fermano dov'è; una nuova cue sullo stesso
    indirizzo prende il valore intermedio e il fade di prima si ferma."""
    okey = None              # (host, porta, indirizzo, argomento) del valore che sfuma

    def start(self, silent=False):
        c = self.cue
        ctrl = self.ctrl
        try:
            host, port, address, args = osc_target(c, ctrl.show.settings)
        except Exception as e:
            ctrl.message.emit(tr("OSC '{0}': invio fallito ({1})", c.label(), e))
            self.finish()
            return
        from .remote import parse_osc_args
        vals = parse_osc_args(args)
        addr = address if address.startswith("/") else "/" + address
        mem = ctrl.__dict__.setdefault("osc_values", {})
        idx = osc_fade_index_for(c, ctrl.show.settings) if float(c.osc_fade or 0) > 0 else None
        if idx is not None and idx < len(vals) and isinstance(vals[idx], (int, float)) \
                and not isinstance(vals[idx], bool):
            self.okey = (host, int(port), addr, idx)
            for other in list(ctrl.instances.values()):       # vince l'ultimo: il fade di prima si ferma dov'è
                if other is not self and isinstance(other, OscInstance) and other.okey == self.okey and not other.done:
                    other.finish()
            v0 = float(c.osc_fade_from) if c.osc_fade_from_on else float(mem.get(self.okey, 0.0))
            self.target = (host, int(port), addr)
            self.vals, self.idx = vals, idx
            self.v0, self.v1 = v0, float(vals[idx])
            self.is_int = isinstance(vals[idx], int)
            self.dur = float(c.osc_fade)
            self.step = 1.0 / max(1, min(120, int(c.osc_fade_rate or 30)))
            self.last_sent = None
            self._tick_mono = time.monotonic()
            self._send_at(0.0)
            # un timer suo, al ritmo chiesto (il ciclo del motore può essere più lento dei messaggi al secondo)
            self.timer = QTimer()
            self.timer.setTimerType(Qt.PreciseTimer)
            self.timer.setInterval(max(5, int(self.step * 1000)))
            self.timer.timeout.connect(self._on_timer)
            self.timer.start()
            return
        try:
            osc_send(host, port, address, args)
            keys = set()
            for i, v in enumerate(vals):                        # si ricordano i valori numerici mandati
                if isinstance(v, (int, float)) and not isinstance(v, bool):
                    mem[(host, int(port), addr, i)] = float(v)
                    keys.add((host, int(port), addr, i))
            for other in list(ctrl.instances.values()):         # un fade in corso sullo stesso valore si ferma
                if other is not self and isinstance(other, OscInstance) and other.okey in keys and not other.done:
                    other.finish()
        except Exception as e:
            ctrl.message.emit(tr("OSC '{0}': invio fallito ({1})", c.label(), e))
        self.finish()

    def value_at(self, t):
        from .media import fade_shape
        f = float(fade_shape(t / self.dur if self.dur > 0 else 1.0, self.cue.osc_fade_shape or "linear"))
        v = self.v0 + (self.v1 - self.v0) * f
        return int(round(v)) if self.is_int else v

    def _send_at(self, t):
        v = self.value_at(t)
        if v == self.last_sent:
            return
        args = list(self.vals)
        args[self.idx] = v
        from .remote import osc_send_list
        try:
            osc_send_list(*self.target, args)
        except Exception as e:  # noqa: BLE001
            self.ctrl.message.emit(tr("OSC '{0}': invio fallito ({1})", self.cue.label(), e))
            self.finish()
            return
        self.last_sent = v
        self.ctrl.__dict__.setdefault("osc_values", {})[self.okey] = float(v)

    def _on_timer(self):
        if self.done or self.paused or self.okey is None:
            return
        t = self.elapsed + (time.monotonic() - self._tick_mono)
        if t >= self.dur:
            self._send_at(self.dur)                            # sempre esattamente il valore finale
            self.finish()
        else:
            self._send_at(t)

    def tick(self, now, dt):
        if self.done or self.okey is None:
            return
        self._tick_mono = time.monotonic()
        if self.paused:
            return
        self.elapsed += dt
        if self.elapsed >= self.dur:
            self._send_at(self.dur)
            self.finish()

    def cleanup(self):
        t = getattr(self, "timer", None)
        if t is not None:
            t.stop()
            t.deleteLater()
            self.timer = None

    def total(self):
        return self.dur if self.okey is not None else None

    def stop(self, fade=0.0):
        """Fermato durante il fade: il valore resta dov'è."""
        self.user_stopped = True
        self.finish()

    def fade_to(self, gain, opacity, dur, shape, stop_after):
        if stop_after:
            self.finish()


class SwitcherInstance(Instance):
    """Cue «Regia video»: invia in ordine i comandi alla regia (thread della regia: l'ordine è garantito)."""

    def start(self, silent=False):
        c = self.cue
        sm = getattr(self.ctrl, "switchers", None)
        conf = sm.find(c.sw_target) if sm is not None and c.sw_target else None
        cmds = [d for d in (c.sw_cmds or []) if d.get("key")]
        if conf is None:
            self.ctrl.message.emit(tr("Regia video '{0}': nessuna regia selezionata", c.label()))
        elif not cmds:
            self.ctrl.message.emit(tr("Regia video '{0}': nessun comando", c.label()))
        else:
            for d in cmds:
                sm.set_control(c.sw_target, d["key"], int(d.get("value") or 0))
        self.finish()


class MemoInstance(Instance):
    def start(self, silent=False):
        self.finish()


INSTANCE_CLASSES = {
    "audio": AudioInstance, "video": VideoInstance, "image": ImageInstance, "pdf": PdfInstance,
    "live": LiveInstance,
    "wait": WaitInstance, "fade": FadeInstance, "preset": PresetInstance, "control": ControlInstance,
    "osc": OscInstance, "projector": ProjectorInstance, "mixer": MixerInstance, "switcher": SwitcherInstance,
    "memo": MemoInstance, "buscontrol": BusControlInstance, "fullscreen": FullscreenInstance,
    "group": GroupInstance, "groupexit": GroupExitInstance, "stoppanel": StopPanelInstance, "text": TextInstance, "midiout": MidiOutInstance,
    "clock": ClockInstance,
}


# ------------------------------------------------------------------ controller

class Controller(QObject):
    changed = Signal()
    message = Signal(str)
    outputRequest = Signal(str)      # cue «Schermo intero»: "open", "front", "windowed" o "hide" (lo esegue la finestra)
    playheadChanged = Signal(int)
    cueStarted = Signal(str)

    def __init__(self, show, audio, loader, comp):
        super().__init__()
        import collections
        self.log = collections.deque(maxlen=300)        # messaggi ed errori (ora, testo): finestra Diagnostica
        self.bus_over = {}                               # id bus -> stato dal vivo (cue Controllo bus / preset)
        self.message.connect(lambda m: self.log.append((time.time(), str(m))))
        self.show = show
        self.audio = audio
        self.loader = loader
        self.comp = comp
        comp.group_resolver = self.group_states      # correzione dell'immagine dei gruppi (video_output)
        self._gtable = (None, -1.0, {})              # (show, ora, id → gruppo): rifatta ogni mezzo secondo
        self.instances = {}
        self.pending = []      # [scatto_al_clock, cue, cascade]
        self.playheads = {}    # id lista -> indice della cue in standby
        self.paused_all = False
        self._xf_incoming = None   # id delle cue che entrano con un crossfade (partono a zero)
        self.taps = {}             # Tap Tempo: id gruppo -> istanti delle ultime battute
        self.blind_lists = set()   # GRID in BLIND (prova senza audio né video in uscita)
        self.tempo_runs = {}       # gruppi Sequence col Tap Tempo in corso: id -> {"lst", "next"}
        import uuid as _uuid
        self.seed_base = _uuid.uuid4().hex[:8]   # semi dei gruppi casuali (uguali sulle istanze in ridondanza)
        self.seed_count = 0
        self.xfade = None          # crossfade automatico in corso
        self.xf_manual = None      # crossfade manuale (crossfader MIDI) in corso
        self.xf_rest = None        # lato «a riposo» del crossfader (0 o 1)
        self._group_last = {}      # ultimo membro scelto a caso, per gruppo (niente ripetizioni)
        self.clock = 0.0
        self._last = time.monotonic()
        self._depth = 0
        self._images = {}
        self.visual_started = None  # callback: mostra l'uscita
        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.PreciseTimer)
        self.timer.timeout.connect(self._tick)
        self.timer.start(10)

    # ---- testi (anche via rete: un metodo del controller si replica sulle istanze in ridondanza)
    def text_step(self, d, lst=None):
        t = self.text_instance(lst or self.go_list()) or self.text_instance()
        if t is None:
            return False
        (t.next if d > 0 else t.prev)()
        self.changed.emit()
        return True

    def text_goto(self, n):
        t = self.text_instance()
        if t is None:
            return False
        t.goto(int(n))
        self.changed.emit()
        return True

    def set_show(self, show):
        self.stop_all(0)
        self.bus_over = {}
        self._bus_fades = []
        self.show = show
        self.playheads = {}
        self._images.clear()
        self.playheadChanged.emit(0)

    # ---- liste e playhead
    @property
    def playhead(self):
        """Playhead della lista visualizzata."""
        return self.playhead_of(self.show.current)

    @playhead.setter
    def playhead(self, idx):
        self.playheads[self.show.current.id] = idx

    def playhead_of(self, lst):
        return self.playheads.get(lst.id, 0)

    def go_list(self):
        """Lista su cui agisce GO: sempre la MAIN, oppure quella selezionata."""
        if self.show.settings.get("go_target", "main") == "panel":
            return self.show.current
        return self.show.main

    def group_states(self, cue):
        """Gruppi che contengono la cue, dal più interno: per ciascuno la vista dell'istanza in esecuzione (con
        i «Cambia preset» in corso) oppure la cue del gruppo. Serve alla correzione dell'immagine dei gruppi."""
        gid = getattr(cue, "group", "") or ""
        if not gid:
            return []
        show, when, table = self._gtable
        now = time.monotonic()
        if show is not self.show or now - when > 0.5:
            table = {c.id: c for c in self.show.all_cues() if c.type == "group"}
            self._gtable = (self.show, now, table)
        out, seen = [], set()
        while gid and gid not in seen:
            seen.add(gid)
            g = table.get(gid)
            if g is None:
                break
            inst = self.instances.get(gid)
            view = getattr(inst, "view", None) if isinstance(inst, GroupInstance) and not inst.done else None
            out.append(view if view is not None else g)
            gid = getattr(g, "group", "") or ""
        return out

    def image(self, path):
        img = self._images.get(path)
        if img is None and str(path).lower().endswith(".pdf"):
            from . import pdf_doc                 # PDF: la prima pagina (anteprime, crop, dimensioni)
            W, H = self.comp.out_size
            img = pdf_doc.render(path, 0, int(W), int(H)) if pdf_doc.page_count(path) else QImage()
            self._images[path] = img
            return img
        if img is None:
            # QImageReader con autoTransform: applica l'orientamento EXIF (foto del telefono tenuto in verticale);
            # QImage(path) lo ignora e la foto verticale usciva coricata
            from PySide6.QtGui import QImageReader
            reader = QImageReader(str(path))
            reader.setAutoTransform(True)
            img = reader.read()
            if not img.isNull():
                img = img.convertToFormat(QImage.Format_ARGB32_Premultiplied)
            self._images[path] = img
        return img

    # ---------------------------------------------------- comandi principali
    # ---------------------------------------------------- gruppi
    def group_instances(self, lst=None):
        return [i for i in self.instances.values() if isinstance(i, GroupInstance) and not i.done
                and (lst is None or i.lst is lst)]

    def captured_group(self, lst):
        """Gruppo (random loop avanzato col GO) o testo in sequenza che in questo momento usa il GO."""
        for g in self.group_instances(lst):
            if g.captures_go:
                return g
        t = self.text_instance(lst)
        if t is not None and t.captures_go:
            if isinstance(t, PdfInstance) and not t._playhead_here():
                return None                       # playhead spostato su un'altra cue: il GO va alle cue
            return t
        return None

    def text_instance(self, lst=None):
        """Cue di testo in sequenza o cue PDF attiva (la più recente) nella lista: Alt+→ / Alt+← e il GO la fanno
        avanzare."""
        ts = [i for i in self.instances.values() if not i.done and (lst is None or getattr(i, "lst", None) is lst)
              and ((isinstance(i, TextInstance) and i.cue.text_mode == "sequence") or isinstance(i, PdfInstance))]
        return max(ts, key=lambda i: i.started_at) if ts else None

    def exit_captured_groups(self):
        """ESC: esce dai gruppi e dai testi in sequenza che usano il GO. True se ce n'erano."""
        gs = [g for g in self.group_instances() if g.captures_go]
        for g in gs:
            g.exit()
        ts = [i for i in self.instances.values() if isinstance(i, (TextInstance, PdfInstance)) and i.captures_go]
        for t in ts:
            t.stop(float(t.cue.text_fade or 0) if isinstance(t, TextInstance) else float(t.cue.fade_out or 0))
        gs += ts
        if gs:
            self.changed.emit()
        return bool(gs)

    def marker_held(self):
        """Cue ferma su un marker «Pause Cue» che riparte col GO (la più recente), o None."""
        hs = [i for i in self.instances.values() if not i.done and i.paused and i.marker_hold == "go"]
        return max(hs, key=lambda i: i.started_at) if hs else None

    def go(self, lst=None):
        from .groups import block_end
        held = self.marker_held()
        if held is not None:                      # cue ferma su un marker: il GO la fa ripartire
            held.marker_hold = None
            held.pause(False)
            self.changed.emit()
            return
        lst = lst or self.go_list()
        cues = lst.cues
        cap = self.captured_group(lst)
        if cap is not None:                       # random loop / testo: il GO passa all'elemento successivo
            if isinstance(cap, (TextInstance, PdfInstance)):
                cap.next()
            else:
                cap.advance()
            return
        for t in [i for i in self.instances.values() if isinstance(i, TextInstance) and not i.done
                  and i.cue.text_mode == "sequence" and i.lst is lst]:
            t.stop(float(t.cue.text_fade or 0))   # dopo l'ultima frase il GO successivo esce dal testo
        for pd in [i for i in self.instances.values() if isinstance(i, PdfInstance) and not i.done
                   and not i.user_stopped and i.lst is lst and getattr(i.cue, "pdf_stop_next", False)]:
            pd.stop(float(pd.cue.fade_out or 0))  # PDF con «Ferma alla cue successiva»: esce con il GO che va avanti
        i = self.playhead_of(lst)
        if not (0 <= i < len(cues)):
            return
        pdi = self.instances.get(cues[i].id)
        if isinstance(pdi, PdfInstance) and not pdi.done and not pdi.user_stopped:
            # playhead sul PDF in corso, all'ultima pagina: il GO avvia la cue seguente (il PDF non riparte)
            j = i + 1
            while j < len(cues) and not self._go_ok(cues[j], lst):
                j += 1
            self.set_playhead(j, lst)
            if j >= len(cues):
                return
            i = j
        if cues[i].trigger == "trigger" or cues[i].type == "memo" or self.show.cue_disabled(cues[i], lst):
            # «Solo trigger», Memo (solo una nota) o disabilitata: il GO la salta e avvia la prossima manuale
            j = i + 1
            while j < len(cues) and not self._go_ok(cues[j], lst):
                j += 1
            if j >= len(cues):
                return
            i = j
            self.set_playhead(i, lst)
        for g in self.group_instances(lst):       # il GO successivo esce dai loop a tempo
            if g.timed and g.cue is not cues[i]:
                g.exit()
        cue = cues[i]
        moves = self._ph_moves
        self.trigger(cue, cascade=True)
        if self._ph_moves != moves:
            # una cue Comando «Sposta il playhead» partita con questo GO (anche «con la precedente») ha già
            # deciso dove va il playhead: il GO non lo rimette sulla cue seguente
            return
        if len(cues) == 1:
            # una sola cue: resta in standby, così ogni GO la riavvia
            self.playheadChanged.emit(i)
            return
        if cue.type == "group":
            end = block_end(cues, i)
            first = next((k for k in range(i + 1, end) if cues[k].type not in ("groupexit", "memo")
                          and not self.show.cue_disabled(cues[k], lst)), None)
            if cue.group_mode in ("sequence", "stinger") and first is not None:
                j = first + 1                      # dopo la prima cue del gruppo (quella che il gruppo avvia)
            else:
                j = end                            # gli altri tipi: il GO successivo esce dal gruppo
        else:
            j = i + 1
        pd = self.instances.get(cue.id)
        if isinstance(pd, PdfInstance) and pd.captures_go:
            self.set_playhead(i, lst)             # PDF con più pagine: il playhead resta sul PDF mentre lo sfogli
            return
        while j < len(cues) and not self._go_ok(cues[j], lst):
            j += 1
        self.set_playhead(j, lst)

    def _go_ok(self, cue, lst=None):
        """La cue si ferma sotto il playhead (parte col GO)? No le «Solo trigger», le Memo, quelle che seguono la
        precedente e le disabilitate."""
        return _goable(cue) and not self.show.cue_disabled(cue, lst)

    # ---------------------------------------------------- volume / opacità dal vivo (fader MIDI)
    def set_live_level(self, cue, db):
        """Volume dal vivo di una cue in riproduzione (dB assoluti). False se non è in riproduzione."""
        inst = self.instances.get(cue.id)
        if inst is None or inst.done or cue.type not in ("audio", "video", "live"):
            return False
        base = db_to_lin(cue.level_db)
        inst.live_gain = db_to_lin(db) / base if base > 1e-6 else db_to_lin(db)
        return True

    def set_live_opacity(self, cue, op):
        inst = self.instances.get(cue.id)
        if inst is None or inst.done or cue.type not in ("video", "image", "pdf", "live"):
            return False
        base = float(cue.opacity)
        inst.live_op = op / base if base > 1e-3 else op
        return True

    # ---------------------------------------------------- crossfade tra cue corrente e successiva
    XF_TYPES = ("audio", "video", "image", "pdf", "live")

    def current_scene(self, lst=None, exclude=()):
        """Cue «corrente»: le cue audio/video/immagine della lista partite per ultime (insieme)."""
        lst = lst or self.go_list()
        ids = {c.id for c in lst.cues}
        cands = [i for i in self.instances.values() if i.key in ids and i.cue.type in self.XF_TYPES
                 and not i.done and not i.user_stopped and i.key not in exclude]
        if not cands:
            return []
        t = max(i.started_at for i in cands)
        return [i for i in cands if t - i.started_at < 0.1]

    def _xf_begin(self, lst):
        """Avvia la cue in standby (e le sue «con la precedente») a volume/opacità zero."""
        cues = lst.cues
        i = self.playhead_of(lst)
        while 0 <= i < len(cues) and not self._go_ok(cues[i], lst):     # «Solo trigger», Memo, disabilitate
            i += 1
            while i < len(cues) and not self._go_ok(cues[i], lst):
                i += 1
        if not (0 <= i < len(cues)):
            return None
        group = [cues[i]]
        j = i + 1
        while j < len(cues) and cues[j].trigger == "with_prev":
            group.append(cues[j])
            j += 1
        ids = {c.id for c in group}
        A = self.current_scene(lst, exclude=ids)
        try:
            for c in group:
                self._xf_incoming = c.id
                self.pending = [p for p in self.pending if p[1].id != c.id]
                self.start_cue(c, cascade=(c is group[-1]))
        finally:
            self._xf_incoming = None
        while j < len(cues) and cues[j].trigger != "manual":
            j += 1
        self.set_playhead(j if len(cues) > 1 else i, lst)
        B = [self.instances[k] for k in ids if k in self.instances]
        return {"A": A, "B": B, "lst": lst, "index": i}

    def _xf_apply(self, st, t):
        t = max(0.0, min(1.0, t))
        ga, gb = math.cos(t * math.pi / 2), math.sin(t * math.pi / 2)   # potenza costante
        vis_a = [i for i in st["A"] if i.cue.is_visual()]
        vis_b = [i for i in st["B"] if i.cue.is_visual()]
        # dissolvenza senza «buco»: la cue che sta sopra sfuma, quella sotto resta piena
        b_on_top = (not vis_a or not vis_b or
                    max(int(i.cue.layer) for i in vis_b) >= max(int(i.cue.layer) for i in vis_a))
        # la cue che esce resta piena sotto quella che entra solo se questa la copre del tutto (opaca, al 100%,
        # e grande almeno quanto lei): con immagini di forma o misura diverse, PNG trasparenti, testi… deve
        # sfumare anche lei, altrimenti resta visibile intorno e sparisce di colpo alla fine
        covered = {}
        if b_on_top and vis_b:
            from .video_output import layer_covers
            out = getattr(getattr(self, "comp", None), "out_size", None) or (1920, 1080)
            tops = [getattr(b, "layer", None) for b in vis_b]
            for a in vis_a:
                la = getattr(a, "layer", None)
                covered[id(a)] = la is not None and any(lb is not None and layer_covers(lb, la, out) for lb in tops)
        for i in st["A"]:
            if not i.done:
                i.xf_gain = ga
                i.xf_op = 1.0 if (b_on_top and vis_b and covered.get(id(i), False)) else 1.0 - t
        for i in st["B"]:
            if not i.done:
                i.xf_gain = gb
                i.xf_op = t if (b_on_top or not vis_a) else 1.0

    def _xf_finish(self, st):
        for i in st["A"]:
            if not i.done:
                i.stop(0.0)
        for i in st["B"]:
            i.xf_gain = i.xf_op = 1.0
        self.changed.emit()

    def crossfade(self, dur=3.0, lst=None):
        """Crossfade automatico: la cue in standby entra mentre la corrente esce, in «dur» secondi."""
        lst = lst or self.go_list()
        if self.xfade is not None:
            self._xf_finish(self.xfade)
            self.xfade = None
        st = self._xf_begin(lst)
        if st is None:
            return False
        if dur <= 0:
            self._xf_apply(st, 1.0)
            self._xf_finish(st)
            return True
        st.update(t0=self.clock, dur=float(dur))
        self._xf_apply(st, 0.0)
        self.xfade = st
        self.message.emit(tr("Crossfade {0:.1f} s", dur))
        return True

    def set_crossfader(self, p, lst=None):
        """Crossfader manuale (fader MIDI 0..1). Allontanandosi dal lato a riposo parte la cue in
        standby; arrivati in fondo la corrente si ferma e il lato a riposo si inverte; tornando indietro
        fino all'inizio il crossfade si annulla."""
        p = max(0.0, min(1.0, float(p)))
        if self.xf_rest is None:
            self.xf_rest = 0.0 if p < 0.5 else 1.0
        t = abs(p - self.xf_rest)
        st = self.xf_manual
        if st is None:
            if t < 0.02 or self.xfade is not None:
                return
            st = self._xf_begin(lst or self.go_list())
            if st is None:
                return
            self.xf_manual = st
        self._xf_apply(st, t)
        if t >= 0.985:
            self._xf_finish(st)
            self.xf_manual = None
            self.xf_rest = 1.0 - self.xf_rest
        elif t <= 0.01:
            for i in st["B"]:
                if not i.done:
                    i.stop(0.0)
            for i in st["A"]:
                i.xf_gain = i.xf_op = 1.0
            self.set_playhead(st["index"], st["lst"])
            self.xf_manual = None
            self.changed.emit()

    def _xf_tick(self):
        st = self.xfade
        if st is None:
            return
        t = (self.clock - st["t0"]) / st["dur"]
        self._xf_apply(st, t)
        if t >= 1.0:
            self._xf_finish(st)
            self.xfade = None

    def set_playhead(self, idx, lst=None):
        """Sposta il playhead di una lista (di serie quella visualizzata)."""
        lst = lst or self.show.current
        idx = max(0, min(idx, len(lst.cues)))
        self.playheads[lst.id] = idx
        self.playheadChanged.emit(idx)

    def step_playhead(self, delta):
        """Cue successiva/precedente nella lista di GO (OSC/MIDI «next»/«prev»)."""
        lst = self.go_list()
        self.set_playhead(self.playhead_of(lst) + delta, lst)

    _ph_moves = 0                                 # spostamenti del playhead chiesti da cue Comando o OSC

    def playhead_to(self, cue):
        self._ph_moves += 1
        lst, i = self.show.list_of(cue.id)
        if lst is not None:
            self.set_playhead(i, lst)

    def trigger(self, cue, cascade=True, depth=0):
        """Avvia una cue rispettandone il ritardo (pre-wait)."""
        if depth > MAX_CHAIN:
            self.message.emit(tr("Catena di cue troppo lunga o ricorsiva: interrotta"))
            return
        d = float(cue.delay or 0)
        self.pending = [p for p in self.pending if p[1].id != cue.id]
        if d > 0:
            self.pending.append([self.clock + d, cue, cascade])
            self.changed.emit()
        else:
            self.start_cue(cue, cascade, depth=depth)

    SOLO_TYPES = ("audio", "video", "image", "pdf", "text", "clock", "group")

    def _grid_solo(self, cue):
        """GRID in modalità Solo: una cue che parte (audio, video, immagine, testo o gruppo) ferma con il fade
        del GRID le altre cue di quel tipo attive nel GRID. Le cue di controllo (OSC, MIDI, mixer, fade…)
        non fermano nulla; le cue di un gruppo avviate dal gruppo stesso nemmeno."""
        if cue.type not in self.SOLO_TYPES or cue.group:
            return
        lst, _i = self.show.list_of(cue.id)
        if lst is None or not lst.is_grid or not lst.grid_solo:
            return
        keep = {cue.id} | {c.id for c in lst.cues if c.group == cue.id}
        ids = {c.id for c in lst.cues if c.type in self.SOLO_TYPES} - keep
        if not ids:
            return
        self.pending = [p for p in self.pending if p[1].id not in ids]
        fade = float(lst.grid_fade or 0)
        for inst in list(self.instances.values()):
            if inst.cue.id in ids and not inst.done:
                inst.stop(fade)

    def start_cue(self, cue, cascade=True, silent=False, depth=0):
        if self.show.cue_disabled(cue):
            # disabilitata (lei, il suo gruppo o il suo PANEL): non parte; chi la segue «con/dopo la precedente»
            # parte come se non ci fosse
            if cascade and depth <= MAX_CHAIN:
                nxt = self._next(cue)
                if nxt is not None and nxt.trigger in ("with_prev", "after_prev"):
                    self.trigger(nxt, True, depth + 1)
            return None
        self._grid_solo(cue)
        old = self.instances.pop(cue.id, None)
        if old is not None:
            old.user_stopped = True
            old.done = True
            old.cleanup()
        if getattr(cue, "is_link", False) and cue.original() is None:
            self.message.emit(tr("Collegamento '{0}': la cue originale non c'è più", cue.number or cue.id))
            inst = None
        elif cue.is_media() and not cue.file:
            self.message.emit(tr("La cue '{0}' non ha un file", cue.label()))
            inst = None
        else:
            inst = INSTANCE_CLASSES[cue.type](self, cue, cascade)
            self.instances[cue.id] = inst
        prev_depth = self._depth
        self._depth = depth
        try:
            if inst is not None:
                try:
                    inst.start(silent=silent)
                except Exception as e:
                    self.message.emit(tr("Errore avviando '{0}': {1}", cue.label(), e))
                    inst.user_stopped = True
                    inst.finish()
                    inst = None
                if inst is not None:
                    self._play_range_start(cue, inst)
                    self.cueStarted.emit(cue.id)
                    if cue.is_visual() and self.visual_started:
                        self.visual_started()
                    self._group_go_xfade(cue, inst)
                    self._start_subtitles(cue, depth)
            if cascade:
                nxt = self._next(cue)
                if nxt is not None and nxt.trigger == "with_prev":
                    self.trigger(nxt, True, depth + 1)
        finally:
            self._depth = prev_depth
        self.changed.emit()
        return inst if (inst is not None and not inst.done) else None

    # ---------------------------------------------------- Start at / Stop at (finestra delle cue attive)
    def _play_range_times(self, cue):
        from .markers import play_range_file_times
        dur = self.loader.duration(cue.file) if cue.file else 0.0
        return play_range_file_times(cue, dur, self.show.settings)

    def _play_range_start(self, cue, inst):
        """Start at attivo: la cue audio/video parte dal punto scelto (relativo a IN/OUT) invece che dall'IN.
        Prima di tutte le altre opzioni; «Ricomincia da qui» e il play da un marker poi la spostano dove chiedono."""
        if cue.type not in ("audio", "video"):
            return
        st, _sp = self._play_range_times(cue)
        if st is None or st <= max(0.0, float(cue.start or 0)) + 1e-3:
            return
        from .markers import cue_axis, file_to_cue_times
        ax = cue_axis(cue, self.loader.duration(cue.file))
        ts = file_to_cue_times(ax, st) if ax is not None else []
        if ts and hasattr(inst, "seek_to"):
            inst.seek_to(ts[0])

    def _play_range_tick(self):
        """Stop at attivo: la cue audio/video si ferma quando la riproduzione arriva al punto scelto (anche
        dentro un loop: il loop resta, la cue si ferma lì)."""
        from .markers import play_range
        if not play_range(self.show.settings)["stop_on"]:
            return
        for inst in list(self.instances.values()):
            cue = inst.cue
            if inst.done or cue.type not in ("audio", "video") or getattr(inst, "_closing", False) \
                    or getattr(inst, "user_stopped", False):
                continue
            _st, sp = self._play_range_times(cue)
            if sp is None:
                continue
            try:
                ft = float(inst.position())             # posizione nel file (audio e video)
            except Exception:  # noqa: BLE001
                ft = None
            last = getattr(inst, "_range_last_ft", None)
            inst._range_last_ft = ft
            if ft is None or last is None:
                continue
            if last < sp <= ft:
                inst.stop(0.03)                       # al punto di Stop (sfumata cortissima, senza click)
                self.message.emit(tr("Stop at: {0} fermata a {1}", cue.label(), fmt_time(sp)))

    def _start_subtitles(self, cue, depth=0):
        """Una cue audio/video è partita: partono anche le cue SRT agganciate a lei con «parte con la cue»
        (se non sono già in corso)."""
        if cue.type not in ("audio", "video"):
            return
        for c in self.show.all_cues():
            if c.type != "text" or c.text_mode != "srt" or c.srt_target != cue.id or not c.srt_auto:
                continue
            cur = self.instances.get(c.id)
            if cur is not None and not cur.done and not getattr(cur, "_closing", False):
                continue
            self.start_cue(c, cascade=False, depth=depth + 1)

    GO_XFADE_TYPES = ("audio", "video", "image", "pdf", "text")

    def _group_go_xfade(self, cue, inst):
        """Gruppo Sequence con «GO esegue crossfade»: la cue che parte (col GO, non «con/dopo la precedente»)
        ferma le altre cue del gruppo ancora attive, sfumandole con il suo tempo di ingresso."""
        if cue.trigger != "manual" or not cue.group or cue.type not in self.GO_XFADE_TYPES:
            return
        hdr = self.show.by_id(cue.group)
        if hdr is None or hdr.type != "group" or hdr.group_mode not in ("sequence", "stinger") \
                or not getattr(hdr, "group_go_xfade", False):
            return
        blocks = None
        if hdr.group_mode == "stinger":        # Stinger: sfuma i blocchi precedenti (PRE, cue, POST), non il proprio
            from .groups import stinger_blocks
            lst, hi = self.show.list_of(hdr.id)
            blocks = stinger_blocks(lst.cues, hi) if lst is not None else {}
        t = go_xfade_time(cue)
        for other in list(self.instances.values()):
            if other is inst or other.done or other.user_stopped or other.cue.group != hdr.id \
                    or other.cue.type not in self.GO_XFADE_TYPES:
                continue
            if blocks is not None and blocks.get(other.cue.id, -1) == blocks.get(cue.id, -2):
                continue
            other.stop(t)

    def _finished(self, inst):
        if self.instances.get(inst.key) is inst:
            del self.instances[inst.key]
        if inst.cascade and not inst.user_stopped:
            nxt = self._next(inst.cue)
            if nxt is not None and nxt.trigger == "after_prev":
                self.trigger(nxt, True, self._depth + 1)
        self.changed.emit()

    def _next(self, cue):
        """Cue successiva nella stessa lista (MAIN o PANEL). Un gruppo «salta» le sue cue; dentro i gruppi
        non sequenziali le cue non si concatenano."""
        from .groups import block_end
        lst, i = self.show.list_of(cue.id)
        if lst is None:
            return None
        cues = lst.cues
        if cue.type == "group":
            j = block_end(cues, i)
            return cues[j] if j < len(cues) else None
        if cue.group:
            hdr = self.show.by_id(cue.group)
            if hdr is not None and hdr.group_mode not in ("sequence", "stinger"):
                return None
        if i + 1 >= len(cues):
            return None
        return cues[i + 1]

    def group_current(self, gid, paused=False):
        """Istanza della cue del gruppo gid che sta suonando adesso: quella del gruppo (Loop, Playlist, Casuale…)
        o, se no, l'ultima partita fra le sue cue che hanno un contenuto (Sequence, Stinger: non i comandi, come
        la POST che chiede proprio di fermare la cue corrente). paused=True: fra quelle in pausa."""
        g = self.instances.get(gid)
        cur = self.instances.get(getattr(g, "current", None)) if isinstance(g, GroupInstance) and not g.done else None
        if cur is not None and not cur.done and bool(cur.paused) == paused:
            return cur
        ids = self.group_member_ids(gid)
        live = [i for i in self.instances.values() if i.cue.id in ids and not i.done and not i.user_stopped
                and bool(i.paused) == paused and i.cue.type in CONTENT_TYPES]  # i collegamenti: il tipo dell'originale
        return max(live, key=lambda i: i.started_at) if live else None

    def group_member_ids(self, gid):
        """Id delle cue dentro il gruppo gid, anche dentro i gruppi annidati."""
        cues = list(self.show.all_cues())
        parent = {c.id: c.group for c in cues}
        out = set()
        for c in cues:
            p, seen = c.group, set()
            while p and p not in seen:
                if p == gid:
                    out.add(c.id)
                    break
                seen.add(p)
                p = parent.get(p)
        return out

    def stop_cue(self, cue_id, fade=0.0, force=True):
        """Ferma una cue (con fade). Un gruppo si ferma con tutte le sue cue: anche quelle partite da sole (gruppo
        Sequence, che non resta attivo) e quelle in attesa del pre-wait. Il fade vale anche per le cue che stanno
        già sfumando (per esempio la cue precedente di una Sequence); con force=False quelle restano col loro."""
        ids = {cue_id}
        c = self.show.by_id(cue_id)
        if c is not None and c.type == "group":
            ids |= self.group_member_ids(cue_id)
            self.tempo_runs.pop(cue_id, None)
        self.pending = [p for p in self.pending if p[1].id not in ids]
        inst = self.instances.get(cue_id)
        if inst:
            inst.stop(fade)
        for k in ids - {cue_id}:
            m = self.instances.get(k)
            if m is not None and not m.done and (force or not m.user_stopped):
                m.stop(fade)
        self.changed.emit()

    def set_blind(self, list_id, on):
        """BLIND di un GRID: le cue che partono da lì funzionano ma non mandano audio e video in uscita."""
        if on:
            self.blind_lists.add(list_id)
        else:
            self.blind_lists.discard(list_id)
        self.changed.emit()

    # ------------------------------------------------------------------ Tap Tempo
    def group_tap(self, group_id):
        """Una battuta del Tap Tempo di un gruppo: dalle ultime battute calcola i BPM e rimette in fase il
        battito (la prossima cue arriva un intervallo dopo questa battuta)."""
        c = self.show.by_id(group_id)
        if c is None or c.type != "group":
            return None
        t = self.clock
        taps = self.taps.setdefault(group_id, [])
        if taps and t - taps[-1] > 2.5:          # pausa lunga: si ricomincia a contare
            taps.clear()
        taps.append(t)
        del taps[:-8]
        if len(taps) >= 2:
            iv = (taps[-1] - taps[0]) / (len(taps) - 1)
            if iv > 0:
                c.group_bpm = round(max(20.0, min(300.0, 60.0 / iv)), 1)
                self.show.dirty = True
        if tap_active(c):
            nxt = t + tap_interval(c)
            inst = self.instances.get(group_id)
            if isinstance(inst, GroupInstance) and not inst.done and inst.beat_next is not None:
                inst.beat_next = nxt
            if group_id in self.tempo_runs:
                self.tempo_runs[group_id]["next"] = nxt
        self.changed.emit()
        return c.group_bpm

    def _tempo_tick(self):
        """Gruppi Sequence col Tap Tempo: a ogni battito un GO sulla loro lista, finché il playhead è dentro."""
        if not self.tempo_runs:
            return
        from .groups import block_end
        for gid, run in list(self.tempo_runs.items()):
            c = self.show.by_id(gid)
            lst = run["lst"]
            i = lst.index_of(gid) if c is not None else -1
            ph = self.playhead_of(lst)
            if i < 0 or not tap_active(c) or not (i < ph < block_end(lst.cues, i)):
                del self.tempo_runs[gid]            # gruppo finito, uscito o modificato
                continue
            if self.clock >= run["next"]:
                iv = tap_interval(c)
                run["next"] += iv
                if run["next"] < self.clock:
                    run["next"] = self.clock + iv
                self.go(lst)

    def stop_all(self, fade=0.0, exclude=None):
        self.tempo_runs.clear()
        self.pending = []
        self.xfade = None
        self.xf_manual = None
        if self.paused_all:
            self.resume_all()
            fade = 0.0
        if not self.instances and exclude is None:
            self.audio.reset_buses()             # STOP con niente in riproduzione: si spengono anche le code dei bus
        for inst in list(self.instances.values()):
            if inst.key != exclude:
                inst.stop(fade)
        self.changed.emit()

    def list_active(self, lst):
        """Cue attive (o in pre-wait) di una lista."""
        ids = {c.id for c in lst.cues}
        return [i for i in self.instances.values() if i.cue.id in ids] + \
               [p for p in self.pending if p[1].id in ids]

    def stop_list(self, lst, fade=0.0):
        """STOP di un solo PANEL: ferma le cue di quella lista (e i pre-wait), le altre continuano."""
        ids = {c.id for c in lst.cues}
        for gid in [g for g in self.tempo_runs if g in ids]:
            del self.tempo_runs[gid]
        self.pending = [p for p in self.pending if p[1].id not in ids]
        for inst in list(self.instances.values()):     # un crossfade in corso ignora le cue già ferme
            if inst.cue.id in ids:
                inst.stop(fade)
        self.changed.emit()

    @staticmethod
    def find_marker(cue, ref):
        """Marker della cue per id, per nome (maiuscole indifferenti) o per numero d'ordine («1» = il primo);
        anche il dict del marker stesso. None se non c'è."""
        ms = [m for m in (getattr(cue, "markers", None) or []) if isinstance(m, dict)]
        if isinstance(ref, dict):
            return ref if ref in ms else None
        ref = str(ref or "").strip()
        if not ref:
            return None
        for m in ms:
            if str(m.get("id") or "") == ref:
                return m
        for m in ms:
            if str(m.get("name") or "").strip().lower() == ref.lower():
                return m
        if ref.isdigit():
            srt = sorted(ms, key=lambda m: float(m.get("t", 0) or 0))
            k = int(ref) - 1
            if 0 <= k < len(srt):
                return srt[k]
        return None

    def start_at_marker(self, cue, marker):
        """Play della cue dal marker in poi (scorciatoia, MIDI o OSC del marker, cue Comando «dal marker»): se
        suona salta lì, se è in pausa salta e riparte, se è ferma parte da lì. False se il marker non c'è."""
        from .markers import cue_axis, file_to_cue_times
        m = self.find_marker(cue, marker)
        if m is None or cue.type not in ("audio", "video"):
            self.message.emit(tr("Marker «{0}» non trovato nella cue «{1}»", marker if not isinstance(marker, dict)
                                 else marker.get("name"), cue.label()))
            return False
        ft = float(m.get("t", 0) or 0)
        dur = self.loader.duration(cue.file) if cue.file else 0.0
        ax = cue_axis(cue, dur) if dur else None
        ts = file_to_cue_times(ax, ft) if ax is not None else []
        cue_t = ts[0] if ts else max(0.0, ft - float(cue.start or 0))
        ok = self.restart_from(cue, cue_t)
        if ok:
            self.message.emit(tr("▶ {0} dal marker «{1}»", cue.label(), m.get("name") or "M"))
        return ok

    def restart_from(self, cue, cue_t):
        """«Ricomincia da qui»: la cue suona da «cue_t» secondi del suo percorso (loop compresi). Se sta suonando
        salta lì, se è in pausa salta lì e riparte, se è ferma parte da lì (le altre cue continuano)."""
        inst = self.instances.get(cue.id)
        if inst is None or inst.done:
            self.start_cue(cue, cascade=False)
            inst = self.instances.get(cue.id)
            if inst is None:
                return False
        elif inst.paused:
            inst.pause(False)
        inst.seek_to(max(0.0, float(cue_t)))
        self.changed.emit()
        return True

    def pause_cue(self, cue_id, on):
        inst = self.instances.get(cue_id)
        if inst:
            inst.pause(on)
            if not on:
                inst.marker_hold = None
        self.changed.emit()

    def pause_all(self):
        self.paused_all = True
        self.audio.paused_all = True
        for inst in self.instances.values():
            if isinstance(inst, VideoInstance):
                inst._apply_pause()
        self.changed.emit()

    def resume_all(self):
        self.paused_all = False
        self.audio.paused_all = False
        self._last = time.monotonic()
        for inst in self.instances.values():
            if isinstance(inst, VideoInstance):
                inst._apply_pause()
        self.changed.emit()

    # ---------------------------------------------------- stato per la UI
    def cue_state(self, cue_id):
        inst = self.instances.get(cue_id)
        if inst is not None:
            return inst
        for p in self.pending:
            if p[1].id == cue_id:
                return max(0.0, p[0] - self.clock)
        return None

    def waiting(self):
        return [(p[1], max(0.0, p[0] - self.clock)) for p in self.pending]

    # ---------------------------------------------------- clock
    def bus_spec(self, b):
        """Stato in uso di un bus: quello dello show, o quello impostato dal vivo da una cue Controllo bus o da un
        Cambia preset (vale finché non si ricarica lo show o si ripristina dalla finestra dei bus)."""
        return self.bus_over.get(b.get("id")) or b

    @property
    def live_inputs(self):
        """Ingressi video dal vivo dello show (live_video.InputManager), creati alla prima richiesta."""
        m = self.__dict__.get("_live_inputs")
        if m is None:
            from .live_video import InputManager
            m = self.__dict__["_live_inputs"] = InputManager(self)
            self._live_sig = None
            self.sync_live_inputs()
        return m

    def sync_live_inputs(self):
        """Ingressi video dello show → gestore (quando cambiano)."""
        m = self.__dict__.get("_live_inputs")
        if m is None:
            return
        import json as _json
        lst = (self.show.settings.get("video_inputs") or []) if self.show is not None else []
        sig = _json.dumps(lst, sort_keys=True, default=str)
        if sig != getattr(self, "_live_sig", None):
            self._live_sig = sig
            m.set_inputs(lst)

    def sync_buses(self, force=False):
        """Bus effetti dello show → motore audio (quando cambiano: modifiche, annulla, preset, istanze)."""
        specs = [self.bus_spec(b) for b in (self.show.settings.get("buses") or [])] if self.show is not None else []
        import json as _json
        sig = _json.dumps(specs, sort_keys=True, default=str)
        if force or sig != getattr(self, "_bus_sig", None):
            self._bus_sig = sig
            self.audio.set_buses(specs)

    def _tick(self):
        while self.audio.messages:
            self.message.emit(self.audio.messages.pop(0))
        try:
            self.sync_buses()
        except Exception as e:
            self.message.emit(tr("Bus effetti: {0}", e))
        try:
            self.sync_live_inputs()
        except Exception as e:
            self.message.emit(tr("Ingressi video: {0}", e))
        t = time.monotonic()
        dt = t - self._last
        self._last = t
        if self.paused_all:
            # pausa generale: gli orologi con l'ora (digitale, analogico) vanno avanti lo stesso
            for inst in list(self.instances.values()):
                if isinstance(inst, ClockInstance):
                    inst.wall_tick()
            return
        self.clock += dt
        due = [p for p in self.pending if p[0] <= self.clock]
        if due:
            self.pending = [p for p in self.pending if p[0] > self.clock]
            for _, cue, cascade in sorted(due, key=lambda p: p[0]):
                self.start_cue(cue, cascade)
        visual = False
        for inst in list(self.instances.values()):
            try:
                inst.tick(self.clock, dt)
            except Exception as e:
                self.message.emit(tr("Errore in '{0}': {1}", inst.cue.label(), e))
                inst.user_stopped = True
                inst.finish()
            if inst.cue.is_visual():
                visual = True
        self._play_range_tick()
        self._xf_tick()
        self._tempo_tick()
        if visual or self.comp.layers:
            self.comp.changed()
