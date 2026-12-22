"""Modello dati: cue e show, con salvataggio/caricamento JSON."""
from .i18n import tr
import copy
import json
import os
import uuid
import weakref

from .appinfo import PROTOCOL_ID
from .system import local_path, portable_rel

CUE_TYPES = ["audio", "video", "image", "pdf", "live", "text", "clock", "group", "groupexit", "fade", "preset", "control", "stoppanel",
             "osc", "midiout", "projector", "mixer", "switcher", "buscontrol", "fullscreen", "wait", "memo", "link"]
TYPE_LABELS = {
    "audio": tr("Audio"), "video": tr("Video"), "image": tr("Immagine"), "pdf": tr("PDF"), "fade": tr("Fade"),
    "live": tr("Ingresso video"),
    "preset": tr("Cambia preset"), "control": tr("Comando"), "osc": "OSC", "projector": tr("Proiettore"), "mixer": tr("Mixer"),
    "switcher": tr("Regia video"),
    "group": tr("Gruppo"), "groupexit": tr("Esci dal gruppo"), "text": tr("Testo"), "midiout": tr("MIDI out"),
    "clock": tr("Orologio"),
    "wait": tr("Attesa"), "memo": tr("Memo"), "stoppanel": tr("Stop panel"),
    "fullscreen": tr("Schermo intero"), "buscontrol": tr("Controllo bus"), "link": tr("Collegamento"),
}
TYPE_ICONS = {
    "audio": "♪", "video": "▶", "image": "▣", "pdf": "▤", "live": "◉", "fade": "◢", "preset": "⇢", "control": "⌘", "projector": "⌖",
    "osc": "⇄", "wait": "⧗", "memo": "✎", "mixer": "≣", "group": "◫", "groupexit": "⇥", "text": "T", "midiout": "♫", "clock": "◷",
    "stoppanel": "⊠", "switcher": "◧", "fullscreen": "⛶", "buscontrol": "⇶", "link": "↪",
}

# campi salvati nei preset (per tipo di preset)
PRESET_KINDS = {
    "audio": ["level_db", "fade_in", "fade_out", "matrix", "out_levels", "phase_inv", "curve", "fx", "sends"],
    "visual": ["crop_l", "crop_t", "crop_r", "crop_b", "rotation", "off_x", "off_y", "scale", "scale_x", "scale_y", "warp",
               "opacity", "fit", "mask", "mask_space", "mask_invert", "op_curve"],
    # bus effetti (vedi buses.py): rack, matrice d'uscita, volume e mute
    "bus": ["fx", "matrix", "out_levels", "phase_inv", "level_db", "mute", "trims", "input"],
    # cue Orologio: tutti i suoi parametri (anche il tipo di orologio) — riempito sotto, dopo Cue.FIELDS
    "clock": [],
}
# «Copia da un'altra cue»: campi delle schede Audio e Video / Immagine dell'ispettore, e tipi che le hanno
COPY_TABS = {
    "audio": {"fields": ["level_db", "audio_device", "matrix", "out_levels", "phase_inv", "out_trim_db", "duck_db",
                         "video_audio"],
              "types": ("audio", "video", "live")},
    "visual": {"fields": ["layer", "opacity", "fit", "crop_l", "crop_t", "crop_r", "crop_b", "rotation", "off_x",
                          "off_y", "scale", "scale_x", "scale_y", "warp", "mask", "mask_space", "mask_invert"],
               "types": ("video", "image", "pdf", "live")},
    "mask": {"fields": ["mask", "mask_space", "mask_invert"],          # solo la maschera (scheda Maschera)
             "types": ("video", "image", "pdf", "live")},
}


def copy_tab(src, dst, kind):
    """Copia in «dst» i valori della scheda «kind» (COPY_TABS) di «src». Ritorna i campi copiati."""
    done = []
    for k in COPY_TABS[kind]["fields"]:
        if k == "video_audio" and not (src.type == dst.type == "video"):
            continue                                   # solo tra video
        setattr(dst, k, copy.deepcopy(getattr(src, k)))
        done.append(k)
    return done


PRESET_LABELS = {"audio": tr("Preset audio"), "visual": tr("Preset crop / posizione"), "bus": tr("Preset del bus"),
                 "clock": tr("Preset orologio")}
TRIGGERS = ["manual", "with_prev", "after_prev", "trigger"]
TRIGGER_LABELS = {
    "manual": tr("Manuale (GO)"),
    "with_prev": tr("Insieme alla precedente"),
    "after_prev": tr("Alla fine della precedente"),
    "trigger": tr("Solo trigger (non parte col GO)"),
}
EVENT_LABELS = {
    "duck_on": tr("Ducking sopra soglia (attivo)"),
    "duck_off": tr("Ducking sotto soglia (non attivo)"),
    "master_lost": tr("Slave: master perso"),
    "promoted": tr("Slave: promossa a master"),
}
TRIGGER_SHORT = {"manual": "GO", "with_prev": tr("⇉ con prec."), "after_prev": tr("↳ dopo prec."),
                 "trigger": tr("T solo trigger")}
# preset di una cue: tipi di valori salvati insieme in ogni preset (audio e/o video)
PRESET_KINDS_FOR = {"audio": ("audio",), "video": ("audio", "visual"), "image": ("visual",), "pdf": ("visual",),
                    "live": ("audio", "visual"),
                    "clock": ("clock",),
                    "group": ("visual",)}      # gruppo: correzione dell'immagine applicata a tutte le sue cue

CONTROL_ACTIONS = ["start", "stop", "pause", "resume", "exit_loop", "stop_all", "playhead"]
CONTROL_LABELS = {
    "start": tr("Play (avvia target)"), "stop": tr("Stop target"), "pause": tr("Pausa target"),
    "resume": tr("Riprendi target"), "exit_loop": tr("Esci dal loop (il target prosegue fino a OUT)"),
    "stop_all": tr("Stop tutto"), "playhead": tr("Sposta playhead su target"),
}
FADE_SHAPES = ["scurve", "linear", "db"]
FADE_SHAPE_LABELS = {"scurve": tr("Curva S"), "linear": tr("Lineare (guadagno)"), "db": tr("Lineare in dB")}
FIT_MODES = ["fit", "fill", "stretch", "native"]
FIT_LABELS = {"fit": tr("Adatta (contenuto intero)"), "fill": tr("Riempi (ritaglia)"),
              "stretch": tr("Deforma (riempi tutto)"), "native": tr("Dimensione originale")}

MIN_DB = -60.0
MAX_DB = 12.0

MEDIA_EXT = {
    "audio": {".wav", ".mp3", ".flac", ".ogg", ".oga", ".aif", ".aiff", ".m4a", ".aac", ".opus", ".wma"},
    "video": {".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v", ".mpg", ".mpeg", ".wmv", ".ogv"},
    "image": {".png", ".jpg", ".jpeg", ".bmp", ".gif", ".tif", ".tiff", ".webp"},
    "pdf": {".pdf"},
}


def type_for_file(path):
    ext = os.path.splitext(path)[1].lower()
    for t, exts in MEDIA_EXT.items():
        if ext in exts:
            return t
    return None


def db_to_lin(db):
    if db <= MIN_DB + 1e-6:
        return 0.0
    return 10.0 ** (db / 20.0)


LEGACY_TYPES = ("fsclose",)     # tipi di versioni precedenti, convertiti in from_dict


class Cue:
    FIELDS = {
        # comuni
        "number": "", "name": "", "trigger": "manual", "delay": 0.0, "notes": "",
        # disabilitata: non parte in nessun modo (GO, MIDI, OSC, tasto, Comando, GRID); in un gruppo vale per tutte
        # le sue cue. Il GO la salta e le cue che la seguono «con/dopo la precedente» partono come se non ci fosse
        "disabled": False,
        "midi": "",              # trigger MIDI per questa cue (es. "note 1 60")
        "midi_vol": "",          # controllo MIDI continuo per il volume (es. "cc 1 7")
        "midi_op": "",           # controllo MIDI continuo per la trasparenza (es. "cc 1 8")
        "osc_trigger": "",       # indirizzo OSC aggiuntivo che avvia questa cue
        "target_marker": "",     # cue Comando «Play»: id del marker del target da cui partire ("" = dall'inizio)
        # eventi che avviano la cue: «duck_on» il ducking riceve segnale (sopra soglia), «duck_off» smette
        # (sotto soglia); «master_lost» (istanza secondaria) il master non risponde più; «promoted» questa
        # secondaria diventa indipendente / master
        "event_trig": [],
        # audio / video
        "file": "", "start": 0.0, "end": 0.0, "loop": False, "loop_start": 0.0,
        "loop_end": 0.0, "loop_count": 0, "loop_xfade": 0.0, "loop_stop": False,
        # video: crossfade del loop e fade dell'immagine separati dall'audio (di serie uguali all'audio)
        "loop_xfade_video": 0.0, "loop_xfade_link": True, "fs_action": "open",
        # Schermo intero › Chiudi: nasconde l'uscita; con fs_window resta aperta in finestra (fs_hide: vecchio
        # campo, non più usato, conservato per gli show salvati prima)
        "fs_window": False, "fs_hide": False,
        # pulsante del GRID e della scorciatoia: "" = come il PANEL, "toggle", "push" (attiva finché premuto);
        # in «push» al rilascio si può avviare un'altra cue
        "grid_button": "", "grid_release": "", "grid_release_wait": False, "v_fade_in": 0.0, "v_fade_out": 0.0, "fade_link": True, "level_db": 0.0, "fade_in": 0.0,
        "fade_out": 0.0, "curve": [],
        # gain d'ingresso (clip gain) a zone sul file, prima del rack effetti, del volume e dei fade:
        # [{"t0", "t1": secondi del file, "db": −24…+24, "fade_in", "fade_out": secondi, "shape": FADE_SHAPES}]
        "in_gain": [],
        # firma della cue al momento di Normalizza (file, IN/OUT, gain d'ingresso): se cambia va rifatta
        "norm_sig": "",
        # video: curva di opacità [[secondi del file, opacità 0…1]] (come la curva di volume)
        "op_curve": [],
        # marker dell'utente sul file: [{"t": secondi del file, "name": testo}]
        "markers": [],
        # uscita audio (audio e video): scheda ("" = predefinita), matrice sorgente×uscita in dB
        # (None = incrocio spento; lista vuota = routing predefinito), volume per uscita in dB
        "audio_device": "", "matrix": [], "out_levels": [], "phase_inv": [],
        "video_audio": "engine",   # video: "engine" = motore Cuevivo, "system" = lettore di sistema
        # video: tenuto pronto in anticipo (file aperto, fermo sul primo fotogramma) e loop senza attesa
        "preload": True,
        # ducking: riduzione in dB (positiva, 0 = spento) quando l'ingresso del ducking supera la soglia;
        # su un gruppo vale per tutte le sue cue (che non ne hanno uno proprio)
        "duck_db": 0.0,
        # OUT TRIM (dB): guadagno in più dopo volume, curva e fade; lo imposta Normalizza (LUFS)
        "out_trim_db": 0.0,
        # rack effetti della cue (gate, EQ, compressore: vedi dsp.py) e mandate ai bus effetti
        # [{"bus": id, "db": livello o None = spenta, "pre": prima del volume e dei fade}]
        "fx": [], "sends": [],
        # cue «Controllo bus»: bus e cambiamenti {level_db, mute, input_on, input_trim, fx: {id: {on, param}}}
        "bus_target": "", "bus_set": {},
        # preascolto: la cue (o tutte le cue del gruppo) va solo alla scheda/canali del preascolto
        "pfl": False,
        # video / immagine
        "layer": 1, "opacity": 1.0, "fit": "fit", "duration": 0.0,
        # crop: pixel del sorgente da tagliare per lato
        "crop_l": 0, "crop_t": 0, "crop_r": 0, "crop_b": 0,
        "rotation": 0.0,              # rotazione dell'immagine in uscita (gradi, senso orario) attorno al centro
        # spostamento in pixel dell'uscita (risoluzione reale dello schermo/proiettore)
        "off_x": 0, "off_y": 0,
        "scale": 100.0,               # dimensione: % rispetto all'adattamento scelto
        # deformazione: larghezza e altezza in % della dimensione (100/100 = proporzioni originali)
        "scale_x": 100.0, "scale_y": 100.0,
        # deformazione prospettica: spostamento (px uscita) dei 4 angoli alto-sx, alto-dx, basso-dx, basso-sx
        "warp": [[0, 0], [0, 0], [0, 0], [0, 0]],
        # maschera vettoriale in scala di grigi (masks.py): forme, riferimento («image» segue l'immagine, «screen»
        # ferma sullo schermo) e inversione
        "mask": [], "mask_space": "image", "mask_invert": False,
        # cue «Ingresso video»: id dell'ingresso (settings["video_inputs"]) e se suona anche il suo audio
        "live_input": "", "live_audio": True,
        # fade
        "target": "", "fade_duration": 3.0, "fade_shape": "scurve",
        "fade_level": True, "target_db": MIN_DB, "fade_opacity": True,
        "target_opacity": 0.0, "stop_when_done": False, "start_if_idle": False,
        # preset propri di questa cue: tipo -> nome -> {campo: valore}
        "presets": {"audio": {}, "visual": {}},
        # keyframe di preset nel tempo della cue: [{"t": s dall'avvio, "kind": "visual"|"audio",
        # "preset": nome o "__base__"}] — tra due keyframe i valori sfumano dall'uno all'altro
        "preset_points": [],
        # cambia preset (usa anche target, fade_duration, fade_shape): nomi di preset della cue target
        "preset_audio": "", "preset_visual": "",
        # comando
        "action": "start", "stop_fade": 0.0,
        # target gruppo (non «Tutte insieme»): «group» = tutto il gruppo, «current» = solo la cue che sta suonando
        "target_scope": "group",
        # stop panel: id dei PANEL da fermare ("*" = tutti, anche quelli creati dopo); fade = stop_fade
        "sp_panels": [],
        # proiettore (via rete, driver/plugin)
        "proj_target": "", "proj_action": "power_on", "proj_value": "", "proj_dir": 1,
        "proj_steps": 1, "proj_speed": "normal",
        # cue Mixer: mixer, azione (mute / unmute / fader), sezione, canali («1-4, 7»), livello dB, fade s
        "mix_target": "", "mix_action": "mute", "mix_kind": "ch", "mix_channels": "1",
        "mix_level": 0.0, "mix_fade": 0.0,
        # azione «duck»: i fader seguono la curva del ducking; mix_level = livello normale, riduzione in dB
        "mix_duck_db": 10.0,
        # mute a scena: {sezione: {"mute": "1-4", "on": "7"}} (i canali non elencati non si toccano)
        "mix_states": {},
        # azione «control» (schede audio): chiave del controllo e valore grezzo
        "mix_ctl": "", "mix_ctl_value": 0,
        # cue Regia video: regia (id in settings["switchers"]) e comandi eseguiti in ordine al GO
        # [{"key": controllo, "value": valore grezzo}]
        "sw_target": "", "sw_cmds": [],
        # aspetto e comandi rapidi: colore (casella della griglia e riga della lista, "#rrggbb" o vuoto),
        # scorciatoia da tastiera (QKeySequence in formato portabile, es. "F5", "Ctrl+1"),
        # posizione nella griglia del PANEL GRID: [pagina, riga, colonna] (vuota = da assegnare)
        "color": "", "hotkey": "", "grid_pos": [],
        # gruppi: «group» = id della cue Gruppo a cui appartiene la cue (vuoto = nessuno)
        "group": "",
        "group_mode": "sequence",   # sequence · random · loop · rloop · all · playlist · rplaylist
        "group_hold": 10.0,         # loop: secondi di permanenza di ogni cue (0 = la sua durata)
        "group_xfade": 2.0,         # loop: crossfade tra una cue e la successiva (s)
        "group_advance": "time",    # rloop: «time» avanzamento a tempo · «go» avanza col GO
        "group_loop": False,        # playlist / random playlist: ricomincia dopo l'ultima cue
        # sequence: «GO esegue crossfade» — una cue del gruppo che parte col GO ferma le altre del gruppo
        # ancora attive, sfumandole con il proprio tempo di ingresso (fade in)
        "group_go_xfade": False,
        # stinger: ogni cue del gruppo è preceduta da un collegamento PRE e seguita da un collegamento POST
        # (id delle cue originali, "" = nessuna) con la loro partenza: «with» assieme · «after» alla fine ·
        # «go» con un GO; si può saltare la PRE della prima cue e la POST dell'ultima
        "st_pre": "", "st_pre_start": "with", "st_post": "", "st_post_start": "after",
        "st_skip_first_pre": False, "st_skip_last_post": False,
        # cue di un gruppo Stinger: la partenza la decide il gruppo; qui quella di prima, da rimettere se esce
        "st_saved_trigger": "",
        # Tap Tempo (sequence, loop, random loop): una cue ogni «div» battiti al tempo «bpm», come un GO;
        # il tempo si batte con un tasto, una nota/CC MIDI o un messaggio OSC
        "group_tap": False, "group_tap_div": 1.0, "group_bpm": 120.0,
        "group_tap_key": "", "group_tap_midi": "", "group_tap_osc": "",
        "group_exit": "fade",       # uscita da un loop: «fade» sfuma la cue corrente · «finish» la lascia finire
        "collapsed": False,
        # cue Testo (sottotitoli / sopratitoli): «sequence» = una frase per GO (frasi separate da una riga
        # vuota), «free» = tutto il testo insieme, «srt» = sottotitoli a tempo (vedi sotto)
        "text_mode": "sequence", "text_content": "",
        "text_area": [5.0, 78.0, 90.0, 18.0],      # x, y, larghezza, altezza in % dell'uscita
        "text_halign": "center", "text_valign": "bottom",
        "text_font": "Sans Serif", "text_size": 48.0, "text_bold": False, "text_italic": False,
        "text_color": "#ffffff", "text_outline": 2.0, "text_outline_color": "#000000",
        "text_bg": "", "text_bg_opacity": 60.0, "text_bg_mode": "block", "text_padding": 12.0,
        "text_fit": "shrink", "text_max_lines": 2, "text_spacing": 100.0, "text_fade": 0.3,
        # «srt» = sottotitoli a tempo agganciati alla posizione di una cue audio/video (srt_target, id):
        # una traccia per lingua [{lang, name, srt (testo del file)}]; srt_lang «» = lingua dello show
        # (settings["sub_lang"]); srt_offset sposta tutti i tempi (s, positivo = più tardi)
        # (srt_auto: la cue parte da sola quando parte quella agganciata)
        "srt_target": "", "srt_tracks": [], "srt_lang": "", "srt_offset": 0.0, "srt_auto": True,
        # «sequence»: con text_rec ogni frase mostrata memorizza [inizio, fine] in text_times (indice = frase),
        # in secondi del file della cue agganciata srt_target se suona, altrimenti dall'avvio della cue;
        # text_times_ref = id della cue di riferimento dei tempi memorizzati («» = avvio della cue)
        "text_rec": False, "text_times": [], "text_times_ref": "",
        # «non inviare allo schermo master»: sullo schermo di questa istanza il testo non va (si vede solo
        # nell'anteprima) a meno che sia uno slave collegato non di ridondanza, che lo mostra
        "text_no_master": False,
        # cue Orologio: «digital» / «analog» (ora del computer, la pausa non conta), «countdown» (conto alla
        # rovescia da clock_cd_start s), «timer» (cronometro fino a clock_tm_max s, 0 = senza fine)
        "clock_mode": "digital",
        "clock_area": [35.0, 40.0, 30.0, 20.0],        # x, y, larghezza, altezza in % dell'uscita
        "clock_color": "#ffffff", "clock_bg": "#000000", "clock_bg_opacity": 60.0,
        "clock_accent": "#ff3b30",                      # lancetta dei secondi (analogico)
        "clock_font": "Sans Serif", "clock_bold": True,
        "clock_seconds": True,                          # digitale e analogico: secondi visibili
        "clock_fade": 0.5,                              # dissolvenza di entrata e di uscita (s)
        # come i testi: non va sullo schermo di questa istanza (solo anteprima), sì sugli slave normali
        "clock_no_master": False,
        "clock_cd_start": 300.0, "clock_cd_warn": 10.0,     # conto alla rovescia: partenza e avviso (s da zero)
        "clock_tm_max": 0.0, "clock_tm_partial": 0.0,       # cronometro: tempo massimo e parziale (0 = nessuno)
        # dall'avviso (o dal parziale): colore diverso e/o lampeggio, beep a ogni lampeggio
        "clock_warn_color": "#ff3030", "clock_warn_recolor": True, "clock_warn_blink": True,
        "clock_blink_beep": False,
        # alla fine (zero / tempo massimo): «hold» resta fermo, «stop» la cue finisce, «over» continua a contare
        "clock_end": "hold",
        # eventi: beep e cue da avviare alla partenza, all'avviso (parziale) e alla fine (zero / massimo)
        "clock_beep_start": False, "clock_beep_warn": False, "clock_beep_end": True,
        "clock_cue_start": "", "clock_cue_warn": "", "clock_cue_end": "",
        "clock_beep_db": -6.0,                          # volume dei beep (uscita: audio_device della cue)
        # cue PDF: pagine mostrate (indici da 0, nell'ordine; vuoto = tutte) e dissolvenza tra le pagine (s)
        "pdf_pages": [], "pdf_fade": 0.3,
        # cue PDF: dopo l'ultima pagina il GO che passa alla cue successiva la ferma (con il suo fade out)
        "pdf_stop_next": False,
        # cue MIDI out: porta (vuota = predefinita delle impostazioni) e messaggi, uno per riga
        "mo_port": "", "mo_msgs": "",
        # osc
        "osc_host": "127.0.0.1", "osc_port": 53000, "osc_address": "/", "osc_args": "",
        # OSC da profilo: dispositivo (id in settings["osc_devices"]), comando e parametri
        "osc_device": "", "osc_cmd": "", "osc_params": {},
        # fade di un valore OSC: dal valore di prima (quello di «da» se attivo, se no l'ultimo mandato da Cuevivo a
        # quell'indirizzo, se no 0) a quello della cue in osc_fade secondi, osc_fade_rate messaggi al secondo;
        # osc_fade_arg: quale argomento sfuma negli indirizzi scritti a mano (1 = il primo)
        "osc_fade": 0.0, "osc_fade_shape": "linear", "osc_fade_rate": 30, "osc_fade_from_on": False,
        "osc_fade_from": 0.0, "osc_fade_arg": 1,
    }

    def __init__(self, type="audio", **kw):
        for k, v in self.FIELDS.items():
            setattr(self, k, copy.deepcopy(v))
        self.id = uuid.uuid4().hex
        self.type = type
        for k, v in kw.items():
            setattr(self, k, v)

    def label(self):
        n = f"{self.number} " if self.number else ""
        return f"{n}{self.name or TYPE_LABELS.get(self.type, self.type)}"

    def is_media(self):
        return self.type in ("audio", "video", "image", "pdf")

    def is_visual(self):
        return self.type in ("video", "image", "pdf", "live", "text", "clock")

    def to_dict(self, base_dir=None):
        d = {"id": self.id, "type": getattr(self, "_orig_type", None) or self.type}
        for k in self.FIELDS:
            d[k] = copy.deepcopy(getattr(self, k))
        if self.file and base_dir:
            try:
                d["file_rel"] = portable_rel(os.path.relpath(self.file, base_dir))
            except ValueError:
                pass
        if base_dir:
            from .masks import file_shapes
            for s in file_shapes(d):                    # immagini PNG delle maschere: anche relative
                try:
                    s["file_rel"] = portable_rel(os.path.relpath(s["file"], base_dir))
                except ValueError:
                    pass
        for k, v in (getattr(self, "_extra", None) or {}).items():   # campi di una versione più recente
            d.setdefault(k, copy.deepcopy(v))
        return d

    @classmethod
    def from_dict(cls, d, base_dir=None):
        t = d.get("type", "memo")
        if t == "link":
            return LinkCue.from_link_dict(d)
        known = t in CUE_TYPES or t in LEGACY_TYPES
        c = cls(t if known else "memo")
        if not known:
            # tipo di una versione più recente: qui è un Memo (non parte), e si salva com'era
            c._orig_type = t
        extra = {k: copy.deepcopy(v) for k, v in d.items()
                 if k not in cls.FIELDS and k not in ("id", "type", "file_rel")}
        if extra:
            c._extra = extra
        c.id = d.get("id") or c.id
        for k in cls.FIELDS:
            if k in d:
                setattr(c, k, d[k])
        if c.type == "fsclose":                  # show precedenti: «Chiudi schermo intero» -> Schermo intero › Chiudi
            c.type = "fullscreen"
            c.fs_action = "close"
        from .keyframes import migrate_points
        c.preset_points = migrate_points(c.preset_points)
        if c.type == "mixer" and "mix_states" not in d:
            from .mixers import migrate_mute_cue
            migrate_mute_cue(c)
        if c.file and not os.path.exists(c.file) and base_dir and d.get("file_rel"):
            alt = os.path.normpath(os.path.join(base_dir, local_path(d["file_rel"])))
            if os.path.exists(alt):
                c.file = alt
        if base_dir:
            from .masks import file_shapes
            for s in file_shapes({"mask": c.mask, "presets": c.presets}):
                if not os.path.exists(s["file"]) and s.get("file_rel"):
                    alt = os.path.normpath(os.path.join(base_dir, local_path(s["file_rel"])))
                    if os.path.exists(alt):
                        s["file"] = alt
        return c

    # ---- video: fade e crossfade del loop dell'immagine (uguali all'audio se collegati)
    def video_fades(self):
        if getattr(self, "fade_link", True):
            return float(self.fade_in or 0), float(self.fade_out or 0)
        return float(self.v_fade_in or 0), float(self.v_fade_out or 0)

    def video_loop_xfade(self):
        if getattr(self, "loop_xfade_link", True):
            return float(self.loop_xfade or 0)
        return float(self.loop_xfade_video or 0)

    # ---- preset della cue
    def preset_dict(self, kind):
        if not isinstance(self.presets, dict):
            self.presets = {}
        return self.presets.setdefault(kind, {})

    def preset_values(self, kind):
        return {k: copy.deepcopy(getattr(self, k)) for k in PRESET_KINDS[kind]}

    def apply_preset(self, kind, name):
        p = self.preset_dict(kind).get(name)
        if p is None:
            return False
        for k, v in p.items():
            if k in PRESET_KINDS[kind]:
                setattr(self, k, copy.deepcopy(v))
        return True

    def clone(self):
        c = Cue.from_dict(self.to_dict())
        c.id = uuid.uuid4().hex
        return c

    is_link = False


# preset degli orologi: tutti i campi clock_*, il layer e la scheda audio dei beep
PRESET_KINDS["clock"][:] = [k for k in Cue.FIELDS if k.startswith("clock_")] + ["layer", "audio_device"]


FILE_CUE_TYPES = ("audio", "video", "image", "pdf")    # cue che usano un file (si possono creare senza)


def new_cue(ctype, **kw):
    """Nuova cue del tipo indicato (un Collegamento è una LinkCue)."""
    if ctype == "link":
        return LinkCue(**kw)
    return Cue(ctype, **kw)


def link_target_ok(cue):
    """Una cue può essere l'originale di un collegamento? (no i gruppi, no altri collegamenti)"""
    return cue is not None and not getattr(cue, "is_link", False) and cue.type not in ("group", "groupexit", "link")


_SHOWS = weakref.WeakSet()       # show aperti: un collegamento cerca l'originale nel suo show


class LinkCue(Cue):
    """Cue «Collegamento»: una riga della scaletta che esegue un'altra cue (l'originale) esattamente com'è.

    Ha di suo solo identità e posto nella scaletta (id, numero, gruppo, casella del GRID) e il riferimento
    all'originale (link_target = id). Tutto il resto — tipo, nome, file, tempi, trigger, pre-wait, volumi,
    preset, effetti… — si legge dall'originale: cambiando l'originale cambiano tutti i suoi collegamenti, e le
    modifiche fatte sul collegamento vengono ignorate. Nel motore suona con una sua esecuzione (chiave = id del
    collegamento): originale e collegamenti possono suonare anche insieme. I comandi esterni che avviano una cue
    (MIDI, OSC, tasto, eventi) restano solo all'originale, per non farla partire più volte."""
    is_link = True
    OWN = frozenset({"id", "number", "group", "grid_pos", "link_target", "midi", "midi_vol", "midi_op",
                     "osc_trigger", "event_trig", "hotkey", "collapsed", "st_role", "st_trigger", "disabled"})
    ROLE_LABELS = {"pre": "PRE", "post": "POST"}
    FWD = frozenset(set(Cue.FIELDS) - OWN) | {"type"}

    def __init__(self, link_target="", **kw):
        object.__setattr__(self, "_ready", False)
        object.__setattr__(self, "_orig", None)
        object.__setattr__(self, "_show_ref", None)
        super().__init__("link", **{k: v for k, v in kw.items() if k in self.OWN})
        self.link_target = str(link_target or "")
        self.st_role = str(kw.get("st_role") or "")         # «pre» / «post»: riga gestita da un gruppo Stinger
        self.st_trigger = str(kw.get("st_trigger") or "")   # partenza decisa dal gruppo Stinger
        object.__setattr__(self, "_ready", True)

    def __setattr__(self, name, value):
        if name in LinkCue.OWN or name.startswith("_") or not self.__dict__.get("_ready"):
            object.__setattr__(self, name, value)
        # gli altri campi sono dell'originale: sul collegamento non si cambiano

    def __getattribute__(self, name):
        if name in LinkCue.FWD:
            if name == "trigger":
                st = object.__getattribute__(self, "__dict__").get("st_trigger")
                if st:
                    return st
            orig = object.__getattribute__(self, "original")()
            if name == "name":
                role = LinkCue.ROLE_LABELS.get(object.__getattribute__(self, "__dict__").get("st_role"), "")
                pre = f"↪ {role} · " if role else "↪ "
                if orig is None:
                    return pre + "⚠ " + tr("collegamento rotto")
                return pre + (orig.name or TYPE_LABELS.get(orig.type, orig.type))
            if orig is not None:
                return getattr(orig, name)
        return object.__getattribute__(self, name)

    def __deepcopy__(self, memo):
        c = LinkCue.from_link_dict(self.to_dict())
        memo[id(self)] = c
        return c

    def __copy__(self):
        return self.__deepcopy__({})

    def _show(self):
        ref = self.__dict__.get("_show_ref")
        sh = ref() if ref is not None else None
        if sh is not None and any(c is self for c in sh.all_cues()):
            return sh
        for sh in list(_SHOWS):
            if any(c is self for c in sh.all_cues()):
                object.__setattr__(self, "_show_ref", weakref.ref(sh))
                return sh
        return None

    def original(self):
        """La cue originale (None se non c'è più, se è un gruppo o un altro collegamento: collegamento rotto)."""
        tid = self.__dict__.get("link_target") or ""
        if not tid:
            return None
        cached = self.__dict__.get("_orig")
        if cached is not None and cached.id == tid:
            return cached
        sh = self._show()
        orig = sh.by_id(tid) if sh is not None else None
        if not link_target_ok(orig):
            orig = None
        object.__setattr__(self, "_orig", orig)
        return orig

    def forget_original(self):
        """Da richiamare quando la scaletta cambia (originale cancellato o sostituito)."""
        object.__setattr__(self, "_orig", None)

    def set_target(self, cue):
        """Fa puntare il collegamento a un'altra cue (id)."""
        self.link_target = cue.id if cue is not None else ""
        object.__setattr__(self, "_orig", cue if link_target_ok(cue) else None)

    def is_broken(self):
        return self.original() is None

    def label(self):
        return f"{self.number} {self.name}" if self.number else self.name

    def to_dict(self, base_dir=None):
        d = {"id": self.id, "type": "link", "number": self.number, "group": self.group,
             "grid_pos": copy.deepcopy(self.__dict__.get("grid_pos") or []), "link_target": self.link_target}
        if self.__dict__.get("disabled"):
            d["disabled"] = True
        if self.st_role:
            d["st_role"] = self.st_role
        if self.st_trigger:
            d["st_trigger"] = self.st_trigger
        for k, v in (self.__dict__.get("_extra") or {}).items():
            d.setdefault(k, copy.deepcopy(v))
        return d

    @classmethod
    def from_link_dict(cls, d):
        c = cls(link_target=d.get("link_target", ""), st_role=d.get("st_role", ""), st_trigger=d.get("st_trigger", ""))
        c.id = d.get("id") or c.id
        c.number = str(d.get("number") or "")
        c.group = d.get("group") or ""
        c.grid_pos = list(d.get("grid_pos") or [])
        c.disabled = bool(d.get("disabled", False))
        extra = {k: copy.deepcopy(v) for k, v in d.items()
                 if k not in ("id", "type", "number", "group", "grid_pos", "link_target", "st_role", "st_trigger",
                              "disabled")}
        if extra:
            c._extra = extra
        return c


DEFAULT_SETTINGS = {
    "audio_device": None,      # id della scheda predefinita del progetto (None = di sistema)
    "device_channels": {},     # id scheda -> canali usati (0/assente = automatico)
    "device_keepalive": {},    # id scheda -> «tieni sveglio» (rumore impercettibile; assente = dal nome)
    "master_db": 0.0,
    "stop_fade": 0.3,
    "audio_buffer": "normale",
    "ducking": {},
    "preview": {},
    # bus effetti interni: [{id, name, device, fx, matrix, out_levels, level_db, mute, presets}] (buses.py)
    "buses": [],             # preascolto: {enabled, device, ch_l, ch_r, db} (vedi audio_engine.preview_settings)             # ingresso, canale, soglia, attacco, rilascio, Master ducking (vedi ducking.py)
    # istanze secondarie: questa istanza accetta slave / ridondanze sulla porta TCP indicata
    "cluster_enabled": False, "cluster_port": 53900, "cluster_name": "", "cluster_slave_edit": False,
    "osc_in_enabled": True,
    "osc_in_port": 53000,
    # comandi OSC in testo semplice via UDP (come QLab): «/go», «/cue/1/start», un pacchetto = un comando
    "osc_text_enabled": True, "osc_text_port": 53535,
    "osc_devices": [],          # [{id, name, profile, host, port}] dispositivi OSC da profilo
    "midi_in_port": "",
    "midi_map": {
        "go": "", "stop_all": "", "pause_all": "", "resume_all": "",
        "next": "", "prev": "", "xfade_go": "", "dim": "", "duck": "",
    },
    # controlli MIDI continui (fader/potenziometri): "cc 1 7", "pb 1 0" (pitch bend), "pc 1 *"
    "midi_in_ports": [],
    "midi_out_port": "",   # uscita MIDI predefinita delle cue «MIDI out»
    "midi_filters": {},    # scheda -> {types, channels, ignore_cc, ignore_notes, no_learn}   # porte MIDI in ingresso aperte insieme
    "midi_controls": {"vol_selected": "", "op_selected": "", "xfade": "", "master": ""},
    "midi_feedback": {},   # scheda MIDI in ingresso -> porta di ritorno ("auto" = stessa scheda): anelli, fader, LED
    "xfade_time": 3.0,     # durata del crossfade automatico (s)
    "output_screen": -1,
    "output_fullscreen": True,
    "output_corners": [[0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 1.0]],
    "output_opengl": True,
    "output_grid": False,
    "video_preload": True,     # tiene pronti i video delle cue con «Precarica» (vedi video_deck.py)
    "edit_blind": False,
    "go_target": "main",
    "web_enabled": False,  # interfaccia web
    "web_port": 8080,
    "web_pin": "",
    "web_projectors": True,  # pannello proiettori nell'interfaccia web   # GO su: "main" = sempre la MAIN · "panel" = la lista selezionata
    "projectors": [],
    "switchers": [],       # regie video: [{id, name, driver, midi_out, midi_ch}]
    "mixers": [],          # [{id, name, driver, host, port, midi_ch, model, fader_law, midi_out, midi_in, device}]      # [{id, name, driver, host, port, user, password, proj_id}]   # True = le modifiche nella scheda crop non vanno sull'uscita
}


MAIN_ID = "main"


class CueList:
    """Una lista di cue: la MAIN oppure un PANEL."""

    GRID_DEFAULTS = {"kind": "list", "grid_rows": 4, "grid_cols": 6, "grid_pages": [tr("Pagina 1")],
                     "grid_click": "toggle",
                     "grid_solo": False,     # Solo: una cue che parte ferma le altre attive del GRID
                     "grid_fade": 0.5,       # fade out (s) degli stop del GRID (clic, Solo, STOP del PANEL)
                     "disabled": False}      # PANEL disabilitato: nessuna sua cue parte

    def __init__(self, name, cues=None, list_id=None, kind="list"):
        self.id = list_id or uuid.uuid4().hex[:8]
        self.name = name
        self.cues = cues if cues is not None else []
        for k, v in self.GRID_DEFAULTS.items():
            setattr(self, k, copy.deepcopy(v))
        self.kind = kind            # «list» = lista classica · «grid» = caselle (con pagine)

    @property
    def is_grid(self):
        return self.kind == "grid"

    def grid_data(self):
        return {k: copy.deepcopy(getattr(self, k)) for k in self.GRID_DEFAULTS}

    def set_grid_data(self, d):
        for k, v in self.GRID_DEFAULTS.items():
            val = d.get(k, v)
            setattr(self, k, copy.deepcopy(val))
        self.grid_rows = max(1, min(16, int(self.grid_rows or 4)))
        self.grid_cols = max(1, min(16, int(self.grid_cols or 6)))
        if not isinstance(self.grid_pages, list) or not self.grid_pages:
            self.grid_pages = [tr("Pagina 1")]
        self.grid_solo = bool(self.grid_solo)
        try:
            self.grid_fade = max(0.0, min(60.0, float(self.grid_fade)))
        except (TypeError, ValueError):
            self.grid_fade = 0.5

    @property
    def is_main(self):
        return self.id == MAIN_ID

    def index_of(self, cue_id):
        for i, c in enumerate(self.cues):
            if c.id == cue_id:
                return i
        return -1


def _now():
    import time
    return time.strftime("%Y-%m-%d %H:%M:%S")


def copy_lists(lists):
    """Copia indipendente di MAIN e PANEL (stessi id di liste e cue)."""
    out = []
    for l in lists:
        n = CueList(l.name, [Cue.from_dict(c.to_dict(None), None) for c in l.cues], l.id)
        n.set_grid_data(l.grid_data())
        out.append(n)
    return out


def lists_to_data(lists, base_dir):
    """MAIN e PANEL nel formato del file: (cue della MAIN, PANEL)."""
    main = lists[0] if lists else CueList("MAIN", list_id=MAIN_ID)
    return ([c.to_dict(base_dir) for c in main.cues], [panel_data(l, base_dir) for l in lists[1:]])


def panel_data(lst, base_dir):
    """Un PANEL nel formato del file (con i campi sconosciuti di una versione più recente)."""
    d = copy.deepcopy(getattr(lst, "extra", None) or {})
    d.update({"id": lst.id, "name": lst.name, "cues": [c.to_dict(base_dir) for c in lst.cues]})
    d.update(lst.grid_data())
    return d


def lists_from_data(cues, panels, base):
    main = CueList("MAIN", [Cue.from_dict(d, base) for d in cues or []], MAIN_ID)
    out = [main]
    for p in panels or []:
        if isinstance(p, dict):
            lst = CueList(str(p.get("name") or "PANEL"), [Cue.from_dict(d, base) for d in p.get("cues", [])],
                          p.get("id") if p.get("id") != MAIN_ID else None)
            lst.set_grid_data(p)
            lst.extra = {k: copy.deepcopy(v) for k, v in p.items()
                         if k not in ("id", "name", "cues") and k not in CueList.GRID_DEFAULTS}
            out.append(lst)
    return out


class ShowVersion:
    """Una versione dello show: nome, annotazioni e le sue liste (MAIN e PANEL).
    La versione attiva ha lists = None: le sue liste sono quelle dello show (Show.lists).
    Le impostazioni (schede, mixer, proiettori, OSC, MIDI…) sono comuni a tutte le versioni."""

    def __init__(self, name, notes="", version_id=None, lists=None, created=None, modified=None):
        self.id = version_id or uuid.uuid4().hex[:8]
        self.name = name
        self.notes = notes
        self.lists = lists
        self.created = created or _now()
        self.modified = modified or self.created

    VERSION_KEYS = ("id", "name", "notes", "created", "modified", "cues", "panels")

    def meta(self):
        d = copy.deepcopy(getattr(self, "extra", None) or {})
        d.update({"id": self.id, "name": self.name, "notes": self.notes,
                  "created": self.created, "modified": self.modified})
        return d


def _ver_tuple(v):
    """«1.0.13» → (1, 0, 13) per confrontare le versioni (le parti non numeriche valgono 0)."""
    out = []
    for p in str(v or "").split("."):
        digits = "".join(ch for ch in p if ch.isdigit())
        out.append(int(digits) if digits else 0)
    return tuple(out)


class Show:
    VERSION = 2          # 2: prospettiva della cue (warp) relativa alla dimensione (vedi _migrate_warp)

    def __init__(self):
        _SHOWS.add(self)
        self.on_change = None          # chiamata a ogni modifica (dirty = True): cronologia undo/redo
        self.lists = [CueList("MAIN", list_id=MAIN_ID)]   # [0] = MAIN, poi i PANEL
        self.view = 0                                      # lista visualizzata/modificata
        self.settings = copy.deepcopy(DEFAULT_SETTINGS)
        self.path = None
        self.dirty = False
        first = ShowVersion(tr("Versione {0}", 1))
        self.versions = [first]        # versioni dello show (almeno una); quella attiva è in self.lists
        self.active_version = first.id

    @property
    def dirty(self):
        return self._dirty

    @dirty.setter
    def dirty(self, value):
        self._dirty = bool(value)
        if value and self.on_change is not None:
            self.on_change()

    # ---- versioni
    @property
    def active(self):
        return self.version_by_id(self.active_version) or self.versions[0]

    def version_by_id(self, vid):
        return next((v for v in self.versions if v.id == vid), None)

    def version_lists(self, vid):
        """Liste di una versione (quelle dello show per la versione attiva)."""
        v = self.version_by_id(vid)
        if v is None:
            return []
        return self.lists if v.id == self.active_version else (v.lists or [])

    def every_cue(self):
        """Tutte le cue di tutte le versioni (per i file multimediali da copiare)."""
        yield from self.all_cues()
        for v in self.versions:
            if v.id != self.active_version:
                for lst in v.lists or []:
                    yield from lst.cues

    def _unique_version_name(self, name):
        names = {v.name for v in self.versions}
        base, n = name, 2
        while name in names:
            name = f"{base} ({n})"
            n += 1
        return name

    def add_version(self, name, source=None, lists=None, notes=""):
        """Nuova versione (non attiva), copia della versione «source» (o delle liste date)."""
        if lists is None:
            lists = copy_lists(self.version_lists(source or self.active_version))
        v = ShowVersion(self._unique_version_name(name), notes, lists=lists)
        self.versions.append(v)
        self.dirty = True
        return v

    def switch_version(self, vid):
        """Rende attiva la versione vid: le liste correnti restano nella versione che si lascia."""
        if vid == self.active_version:
            return False
        target = self.version_by_id(vid)
        if target is None:
            return False
        view_id = self.current.id
        cur = self.active
        cur.lists = self.lists
        self.lists = target.lists or [CueList("MAIN", list_id=MAIN_ID)]
        target.lists = None
        self.active_version = target.id
        self.view = next((i for i, l in enumerate(self.lists) if l.id == view_id), 0)
        self.dirty = True
        return True

    def remove_version(self, vid):
        if vid == self.active_version or len(self.versions) < 2:
            return False
        self.versions = [v for v in self.versions if v.id != vid]
        self.dirty = True
        return True

    def versions_data(self, base_dir):
        out = []
        for v in self.versions:
            d = v.meta()
            if v.id != self.active_version:
                d["cues"], d["panels"] = lists_to_data(v.lists or [], base_dir)
            out.append(d)
        return out

    def set_versions_data(self, items, active, base):
        vs = []
        for d in items or []:
            if not isinstance(d, dict):
                continue
            vid = str(d.get("id") or "") or None
            v = ShowVersion(str(d.get("name") or tr("Versione {0}", len(vs) + 1)), str(d.get("notes") or ""),
                            vid, None, d.get("created"), d.get("modified"))
            if v.id != active:
                v.lists = lists_from_data(d.get("cues"), d.get("panels"), base)
            v.extra = {k: copy.deepcopy(x) for k, x in d.items() if k not in ShowVersion.VERSION_KEYS}
            vs.append(v)
        if not vs or not any(v.id == active for v in vs):
            # nessuna versione salvata (show di una versione precedente) o attiva mancante
            first = next((v for v in vs if v.id == active), None)
            if first is None:
                first = ShowVersion(tr("Versione {0}", 1)) if not vs else ShowVersion(
                    self._unique_version_name(tr("Versione {0}", len(vs) + 1)))
                vs.insert(0, first)
            active = first.id
        self.versions = vs
        self.active_version = active

    # ---- liste
    @property
    def main(self):
        return self.lists[0]

    @property
    def current(self):
        if not (0 <= self.view < len(self.lists)):
            self.view = 0
        return self.lists[self.view]

    @property
    def cues(self):
        """Le cue della lista visualizzata (la MAIN o il PANEL scelto)."""
        return self.current.cues

    @cues.setter
    def cues(self, value):
        self.current.cues = value

    @property
    def panels(self):
        return self.lists[1:]

    def list_by_id(self, list_id):
        for lst in self.lists:
            if lst.id == list_id:
                return lst
        return None

    def list_of(self, cue_id):
        """(lista, indice) della cue in tutto lo show; (None, -1) se non c'è."""
        for lst in self.lists:
            i = lst.index_of(cue_id)
            if i >= 0:
                return lst, i
        return None, -1

    def all_cues(self):
        for lst in self.lists:
            yield from lst.cues

    def add_panel(self, name=None, kind="list"):
        n = len(self.lists)
        names = {l.name for l in self.lists}
        name = name or f"PANEL {n}"
        while name in names:
            n += 1
            name = f"PANEL {n}"
        lst = CueList(name, kind=kind)
        self.lists.append(lst)
        self.dirty = True
        return lst

    # ---- ricerca (in tutto lo show: i target possono stare in un'altra lista)
    def index_of(self, cue_id):
        """Indice nella lista visualizzata."""
        return self.current.index_of(cue_id)

    def cue_disabled(self, cue, lst=None):
        """La cue non può partire? (disabilitata lei, il suo gruppo o il suo PANEL)"""
        if getattr(cue, "disabled", False):
            return True
        if lst is None:
            lst, _i = self.list_of(cue.id)
        if lst is not None and getattr(lst, "disabled", False) and lst is not self.main:
            return True
        if cue.group:
            cues = lst.cues if lst is not None else self.all_cues()
            hdr = next((c for c in cues if c.id == cue.group), None)
            if hdr is not None and getattr(hdr, "disabled", False):
                return True
        return False

    def refresh_links(self):
        """I collegamenti ritrovano il loro originale (dopo cancellazioni, annulla, sincronizzazione)."""
        for c in self.every_cue():
            if getattr(c, "is_link", False):
                c.forget_original()

    def links_to(self, cue_ids):
        """Collegamenti (in tutte le liste della versione attiva) che puntano a una di queste cue."""
        ids = set(cue_ids)
        return [c for c in self.all_cues() if getattr(c, "is_link", False) and c.link_target in ids]

    def by_id(self, cue_id):
        for c in self.all_cues():
            if c.id == cue_id:
                return c
        return None

    def by_number(self, number):
        number = str(number).strip()
        if not number:
            return None
        for lst in self.lists:      # MAIN prima, poi i PANEL: non dipende dalla lista visualizzata
            for c in lst.cues:
                if str(c.number).strip() == number:
                    return c
        return None

    def resolve_target(self, ref):
        """Un target può essere il numero della cue o il suo id."""
        return self.by_number(ref) or self.by_id(ref)

    def next_number(self):
        best = 0
        for c in self.all_cues():          # numeri unici in tutto lo show
            try:
                best = max(best, int(float(c.number)))
            except (TypeError, ValueError):
                pass
        return str(best + 1)

    PRESET_TYPES = {"audio": ("audio", "video", "live"), "visual": ("video", "image", "pdf", "live")}

    def _migrate_warp(self):
        """Show fino alla versione 1: gli angoli della prospettiva erano in px d'uscita fissi; ora valgono alla
        dimensione 100% e seguono la dimensione. Divisi per la dimensione salvata: l'uscita resta identica."""
        from .video_output import warp_factors

        def conv(warp, fx, fy):
            return [[int(round(float(a) / fx)), int(round(float(b) / fy))] for a, b in warp]
        for c in self.every_cue():
            if any(a or b for a, b in (getattr(c, "warp", None) or [])):
                c.warp = conv(c.warp, *warp_factors(c))
            for p in ((getattr(c, "presets", None) or {}).get("visual") or {}).values():
                if isinstance(p, dict) and p.get("warp") and any(a or b for a, b in p["warp"]):
                    class _S:
                        scale = p.get("scale", c.scale)
                        scale_x = p.get("scale_x", getattr(c, "scale_x", 100))
                        scale_y = p.get("scale_y", getattr(c, "scale_y", 100))
                    p["warp"] = conv(p["warp"], *warp_factors(_S))

    def _migrate_global_presets(self, legacy):
        """Show salvati con i preset globali (versione precedente): ogni preset va nelle cue
        a cui serve — target delle cue «Cambia preset» che lo usano, oppure la cue che ha
        esattamente quei valori (quella da cui era stato creato); se nessuna, a tutte le cue
        compatibili, così non si perde nulla."""
        for kind, items in legacy.items():
            if kind not in PRESET_KINDS or not isinstance(items, dict):
                continue
            field = "preset_audio" if kind == "audio" else "preset_visual"
            compatible = [c for c in self.all_cues() if c.type in self.PRESET_TYPES[kind]]
            for name, values in items.items():
                owners = []
                for pc in self.all_cues():
                    if pc.type == "preset" and getattr(pc, field) == name:
                        t = self.resolve_target(pc.target)
                        if t is not None and t.type in self.PRESET_TYPES[kind] and t not in owners:
                            owners.append(t)
                if not owners:
                    owners = [c for c in compatible
                              if all(getattr(c, k, None) == v for k, v in values.items())]
                if not owners:
                    owners = compatible
                for c in owners:
                    c.preset_dict(kind).setdefault(name, copy.deepcopy(values))
        if legacy:
            self.dirty = True

    TOP_KEYS = ("app", "version", "app_version", "settings", "original_path", "cues", "panels", "active_version",
                "versions", "presets")

    def to_data(self, base_dir):
        from . import __version__
        d = copy.deepcopy(getattr(self, "extra", None) or {})   # campi di una versione più recente
        d.update({
            "app": PROTOCOL_ID, "version": self.VERSION, "app_version": __version__,
            "settings": self.settings,
            "original_path": self.path,
            "cues": [c.to_dict(base_dir) for c in self.main.cues],
            "panels": [panel_data(l, base_dir) for l in self.panels],
            # le cue della versione attiva sono quelle qui sopra («cues» e «panels»): un Cuevivo
            # precedente apre la versione attiva e ignora le altre
            "active_version": self.active_version,
            "versions": self.versions_data(base_dir),
        })
        return d

    def newer_info(self):
        """Lo show viene da una versione più recente di Cuevivo? → {app_version, newer, unknown_types,
        unknown_fields} (campi e tipi sconosciuti: si conservano salvando), oppure None se niente di nuovo."""
        return getattr(self, "load_info", None)

    def save(self, path, copy_only=False):
        """Salva lo show. Con copy_only (autosave) non cambia percorso né stato «modificato»."""
        base = os.path.dirname(os.path.abspath(path))
        data = self.to_data(base)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
        if not copy_only:
            self.path = path
            self.dirty = False

    @classmethod
    def load(cls, path):
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        s = cls.from_data(data, os.path.dirname(os.path.abspath(path)))
        s.path = path
        return s

    @classmethod
    def from_data(cls, data, base):
        """Show dai dati di to_data (file o rete); i percorsi relativi si risolvono rispetto a «base»."""
        s = cls()
        s.settings.update(data.get("settings", {}))
        mm = copy.deepcopy(DEFAULT_SETTINGS["midi_map"])
        mm.update(s.settings.get("midi_map") or {})
        s.settings["midi_map"] = mm
        mc = copy.deepcopy(DEFAULT_SETTINGS["midi_controls"])
        mc.update(s.settings.get("midi_controls") or {})
        s.settings["midi_controls"] = mc
        if not s.settings.get("midi_in_ports") and s.settings.get("midi_in_port"):   # versioni precedenti
            s.settings["midi_in_ports"] = [s.settings["midi_in_port"]]
        s.lists = lists_from_data(data.get("cues", []), data.get("panels"), base)
        s.set_versions_data(data.get("versions"), str(data.get("active_version") or ""), base)
        s._migrate_global_presets(data.get("presets") or {})
        try:
            file_version = int(data.get("version") or 0)
        except (TypeError, ValueError):
            file_version = Show.VERSION
        if file_version < 2:
            s._migrate_warp()
        s.original_path = data.get("original_path")
        s.extra = {k: copy.deepcopy(v) for k, v in data.items() if k not in cls.TOP_KEYS}
        s.load_info = s._check_newer(data)
        return s

    def _check_newer(self, data):
        from . import __version__
        file_ver = str(data.get("app_version") or "")
        newer = _ver_tuple(file_ver) > _ver_tuple(__version__) if file_ver else False
        try:
            newer = newer or int(data.get("version") or 0) > self.VERSION
        except (TypeError, ValueError):
            pass
        cues = list(self.every_cue())
        types = sorted({c._orig_type for c in cues if getattr(c, "_orig_type", None)})
        n_types = sum(1 for c in cues if getattr(c, "_orig_type", None))
        fields = set(self.extra)
        for c in cues:
            fields.update(getattr(c, "_extra", None) or {})
        for lst in self.lists + [x for v in self.versions for x in (v.lists or [])]:
            fields.update(getattr(lst, "extra", None) or {})
        for v in self.versions:
            fields.update(getattr(v, "extra", None) or {})
        if not (newer or n_types or fields):
            return None
        return {"app_version": file_ver, "newer": newer, "unknown_types": types, "unknown_type_cues": n_types,
                "unknown_fields": sorted(fields)}
