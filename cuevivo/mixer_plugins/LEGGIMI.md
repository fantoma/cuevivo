# Plugin dei mixer

Un plugin è un file `.py` in `~/.local/share/cuevivo/mixer_plugins/` (o in questa cartella) con una classe
derivata da `cuevivo.mixers.MixerDriver`. «Ricarica plugin» in Impostazioni › Mixer… lo carica.

```python
from cuevivo.mixers import MixerDriver, MixerError, OscLink, TcpMidiLink, NrpnParser, nrpn

class MioMixer(MixerDriver):
    ID = "mio_mixer"                 # univoco
    VERSION = "1.0"                  # da aumentare a ogni modifica
    NAME = "Marca Modello"
    DEFAULT_PORT = 10023
    FIELDS = ("host", "port")        # tra host, port, midi_ch, model, fader_law, midi_out, midi_in, device
    PLATFORMS = ()                   # ("linux",), ("win", "mac")… : vuoto = tutti i sistemi
    MODELS = []                      # [(codice, etichetta)] se FIELDS contiene "model"
    SECTIONS = [("ch", 32, {"mute", "fader"}), ("aux", 16, {"mute", "fader"}), ("mgrp", 6, {"mute"})]
    NOTES = "testo mostrato nel dialogo"

    def set_mute(self, kind, n, muted): ...      # muted=True = muto
    def get_mute(self, kind, n): ...             # -> bool
    def set_fader(self, kind, n, db): ...        # dB, -90 = -∞
    def get_fader(self, kind, n): ...            # -> dB (serve per «Leggi dal mixer» e per i fade)
    def status(self): return {"modello": "..."}  # «Prova connessione»
    def close(self): ...                         # chiude socket/porte

    @classmethod
    def discover(cls, local_ips, timeout=1.5):   # facoltativo: ricerca in rete
        return [{"host": "192.168.1.20", "port": 10023, "name": "FOH", "model": "..."}]
```

Tipi di sezione: `ch` canali, `st` canali stereo, `auxin` aux in, `fx` ritorni effetti, `aux` aux/mix,
`grp` gruppi, `fxs` mandate effetti, `mtx` matrici, `main` master, `dca` DCA, `mgrp` mute group, `ply` player USB.
Nomi dei canali: `NAMES = True` e `get_name(kind, n)` (facoltativo).
Ogni mixer ha il suo thread: i metodi possono bloccare (attese di risposta) senza fermare lo show.
Un driver resta aperto tra un comando e l'altro: tenere socket/porte negli attributi e riaprirli se cadono.
Utilità: `OscLink` (OSC su UDP con richiesta/risposta), `TcpMidiLink` + `NrpnParser` + `nrpn()` (MIDI su
TCP), `udp_discover()` e `tcp_scan()` per la ricerca, `interp()` per tabelle di conversione dei fader.

## Versione del plugin (`VERSION`)

Ogni plugin dichiara la sua versione: `VERSION = "1.0"` nella classe. **Aumentala a ogni modifica: il sito la usa
per proporre gli aggiornamenti** (1.0 → 1.1 → 1.2…). La finestra *Periferiche › Profili e plugin dal sito…* (e
*Mixer e schede audio… › Aggiornamenti dal sito…*) confronta la versione installata con quella pubblicata sul sito
e propone l'aggiornamento solo se quella del sito è maggiore. Se un file contiene più driver (es. X32 e M32), la
versione del file è la più alta tra quelle dei suoi driver: aumentale insieme. Senza `VERSION` vale la versione
registrata all'installazione dal sito, altrimenti «1.0».

Chi pubblica un plugin sul sito indica tutti gli `ID` delle classi del file (`plugin_ids`): Cuevivo riconosce ciò
che è installato dall'`ID`, non dal nome del file. Un plugin installato dal sito va nella cartella dei tuoi plugin,
con lo stesso nome di file (un aggiornamento di un plugin incluso sostituisce quello incluso, perché la cartella
dell'utente si carica dopo); il file che sostituisce viene prima copiato in `_backup/<nome>.<AAAAMMGG-HHMMSS>.bak`
(né la sottocartella né l'estensione vengono caricate). Se il file nuovo non si carica, torna subito quello di
prima. «Ripristina l'integrato» toglie la copia dell'utente (che passa in `_backup/`). Un plugin con `PLATFORMS`
che esclude il sistema in uso compare come «Non disponibile su questo sistema».

## Schede audio (controlli generici)

Un driver con `CONTROLS = True` espone controlli qualsiasi (interruttori, menu, volumi) che compaiono nel
pannello mixer e nelle cue Mixer › «Imposta un controllo»:

```python
    def list_controls(self):   # -> [{"key", "name", "type": "int"|"bool"|"enum", "min", "max", "items",
                               #      "db": (dB_min, dB_passo) o ("minmax", min, max) o None, "value",
                               #      "writable", "group"}]
    def set_control(self, key, value): ...
```
Tipi: `int` (cursore; `"fmt": (scostamento, moltiplicatore, unità, decimali)` per mostrare il valore, es.
`(0, 0.1, " s", 1)`), `bool`, `enum`, `action` (comando senza valore: pulsante «Esegui», la cue lo esegue al GO).
Regie video: `SWITCHER = True` (con `CONTROLS = True`) — il driver compare in Impostazioni › Regie video… invece
che tra i mixer, i comandi nel pannello delle regie (F11) e nelle cue «Regia video» (elenco di comandi eseguiti in
ordine). `roland_video.py` (Roland V-8HD e V-1HD via MIDI su USB) è l'esempio; `obs_studio.py` (WebSocket) e
`blackmagic_atem.py` (protocollo ATEM su UDP, con un thread di ricezione che conferma i pacchetti) quelli in rete.
`schede_audio_alsa.py` (Focusrite Scarlett/Clarett e qualsiasi scheda ALSA) usa `cuevivo.alsactl`
(lettura e scrittura con «amixer») e il campo di configurazione `card` (id della scheda ALSA).
