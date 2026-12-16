"""Ingresso audio fisico (microfono, linea) per i bus effetti: un flusso PortAudio in ingresso aperto in un
thread (se la scheda non risponde l'interfaccia non si blocca) e una coda di campioni letta dal mixer.

La coda tiene al massimo ~100 ms: se l'ingresso corre più dell'uscita (schede o orologi diversi) i campioni
più vecchi si scartano; se resta indietro si riparte con un piccolo margine. Così la latenza resta bassa e
costante anche senza ricampionamento."""
import threading
import time

import numpy as np

from .i18n import tr
from .media import SR

MAX_LAG = SR // 10          # 100 ms al massimo in coda
MARGIN = 512                # margine prima di cominciare a leggere (contro i buchi)


# ---------------------------------------------------------------- un solo flusso per scheda
# Una scheda «hw:» di ALSA (e alcune su Windows/macOS) si apre in ingresso una volta sola: se ingresso di un bus,
# ducking e audio di una cue dal vivo aprissero ognuno il proprio flusso, solo il primo funzionerebbe. Si apre
# quindi un flusso per scheda, con i canali che servono a tutti, e lo si condivide.
class _SharedCard:
    def __init__(self, index):
        self.index = index
        self.stream = None
        self.channels = 0
        self.subs = ()
        self.borrowed = False       # ingresso di un flusso full duplex dell'uscita (ASIO): non è nostro da chiudere

    def cb(self, indata, frames, t, st):
        for s in self.subs:
            try:
                s.callback(indata, frames, t, st)
            except Exception:  # noqa: BLE001 - un lettore non deve fermare gli altri
                pass


_CARDS = {}                 # indice PortAudio della scheda (None = predefinita) -> _SharedCard


class InputShare:
    """Quello che riceve chi apre un ingresso: si usa come un flusso di PortAudio (latency, start, stop, close),
    ma chiuderlo libera solo la propria parte; la scheda si chiude quando nessuno la usa più."""

    def __init__(self, card, channels, callback):
        self.card, self.channels, self.callback = card, channels, callback

    @property
    def latency(self):
        st = self.card.stream
        if st is None:
            return 0.0
        lat = st.latency
        return lat[0] if isinstance(lat, (tuple, list)) else lat   # flusso duplex: (ingresso, uscita)

    @property
    def device(self):
        return self.card.index

    def start(self):
        pass

    def stop(self):
        pass

    def close(self):
        from .audio_engine import PA_LOCK
        with PA_LOCK:
            card = self.card
            card.subs = tuple(s for s in card.subs if s is not self)
            if card.subs or card.borrowed:        # il flusso duplex lo chiude l'uscita
                return
            if _CARDS.get(card.index) is card:
                del _CARDS[card.index]
            st, card.stream = card.stream, None
            if st is not None:
                try:
                    st.stop()
                    st.close()
                except Exception:  # noqa: BLE001
                    pass


def open_shared(index, channels, callback):
    """Ingresso della scheda «index» con almeno «channels» canali: riusa il flusso già aperto, o lo riapre con più
    canali (chiudendo prima il vecchio: la scheda non risulta occupata da noi stessi). Errori come PortAudio."""
    from .audio_engine import PA_LOCK, sd
    with PA_LOCK:
        card = _CARDS.get(index)
        if card is None:
            card = _CARDS[index] = _SharedCard(index)
        need = max([int(channels)] + [s.channels for s in card.subs])
        if card.borrowed and card.stream is not None:
            # ingresso dell'uscita ASIO in full duplex: ci si aggancia (ASIO non aprirebbe un secondo flusso)
            if card.channels < need:
                raise RuntimeError(tr("la scheda ha {0} canali in ingresso: il canale {1} non esiste",
                                      card.channels, need))
        elif card.stream is None or card.channels < need:
            old, old_ch = card.stream, card.channels
            card.stream = None
            if old is not None:
                try:
                    old.stop()
                    old.close()
                except Exception:  # noqa: BLE001
                    pass
            err = None
            for n in ([need, old_ch] if old is not None else [need]):
                try:
                    st = sd.InputStream(samplerate=SR, channels=n, dtype="float32", blocksize=256,
                                        device=index, callback=card.cb)
                    st.start()
                    card.stream, card.channels = st, n
                    break
                except Exception as e:  # noqa: BLE001
                    err = err or e
            if card.stream is None or card.channels < need:
                if not card.subs:
                    _CARDS.pop(index, None)
                raise err or RuntimeError("input")
        share = InputShare(card, int(channels), callback)
        card.subs = card.subs + (share,)
        return share


def release_for_duplex(index):
    """Prima di aprire l'uscita ASIO in full duplex: chiude l'eventuale flusso di solo ingresso della stessa
    scheda (ASIO ne permette uno solo); chi lo usava resta agganciato e riceverà dal flusso duplex."""
    from .audio_engine import pa_lock
    with pa_lock():    # anche dal thread dell'interfaccia (uscite): non resta appeso
        card = _CARDS.get(index)
        if card is None or card.borrowed or card.stream is None:
            return
        st, card.stream = card.stream, None
        try:
            st.stop()
            st.close()
        except Exception:  # noqa: BLE001
            pass


def bind_duplex(index, stream, channels):
    """L'uscita ASIO ha aperto il flusso duplex: il suo ingresso diventa la scheda condivisa. Restituisce la
    scheda: il callback dell'uscita le passa i campioni in ingresso (card.cb)."""
    from .audio_engine import pa_lock
    with pa_lock():    # anche dal thread dell'interfaccia (uscite): non resta appeso
        card = _CARDS.get(index)
        if card is None:
            card = _CARDS[index] = _SharedCard(index)
        card.stream, card.channels, card.borrowed = stream, int(channels), True
        return card


def unbind_duplex(index, stream):
    """L'uscita ASIO si chiude: il suo ingresso non c'è più (chi lo usava resta agganciato e riprende quando
    l'uscita si riapre)."""
    from .audio_engine import pa_lock
    with pa_lock():    # anche dal thread dell'interfaccia (uscite): non resta appeso
        card = _CARDS.get(index)
        if card is None or card.stream is not stream:
            return
        card.stream, card.borrowed = None, False
        if not card.subs:
            del _CARDS[index]


def reset_shared():
    """Dopo la rilettura delle schede gli indici cambiano: i flussi vecchi non valgono più."""
    _CARDS.clear()


class LiveTap:
    """Coda propria di un lettore dello stesso ingresso (es. due cue sullo stesso ingresso video): ognuno riceve
    tutti i campioni. Stesse regole della coda principale (massimo ~100 ms, margine all'avvio)."""

    def __init__(self):
        self.lock = threading.Lock()
        self.buf = np.zeros((0, 2), np.float32)
        self.primed = False
        self.lag = MARGIN / SR          # campioni in coda dopo la lettura (s, media): fa parte della latenza

    def push(self, x):
        with self.lock:
            buf = np.concatenate((self.buf, x))
            if len(buf) > MAX_LAG:
                buf = buf[-(MARGIN + 256):]
            self.buf = buf

    def read(self, frames):
        with self.lock:
            buf = self.buf
            if not self.primed:
                if len(buf) < frames + MARGIN:
                    return None
                self.primed = True
            if len(buf) < frames:
                out = np.zeros((frames, 2), np.float32)
                out[:len(buf)] = buf
                self.buf = np.zeros((0, 2), np.float32)
                self.primed = False
                return out
            out, self.buf = buf[:frames], buf[frames:]
            self.lag = self.lag * 0.98 + (len(self.buf) / SR) * 0.02
            return out


class LiveInput:
    def __init__(self, device="", ch=1, ch2=0):
        self.device, self.ch, self.ch2 = device or "", max(1, int(ch or 1)), max(0, int(ch2 or 0))
        self.stream = None
        self.error = ""
        self.lock = threading.Lock()
        self.buf = np.zeros((0, 2), np.float32)
        self.primed = False
        self.meter = np.zeros(2, np.float32)
        self._gen = 0
        self.taps = []              # altri lettori (LiveTap)
        self.listeners = []         # funzione(blocco, istante di acquisizione del primo campione): misure
        self.in_latency = 0.0       # latenza d'ingresso della scheda (s, da PortAudio)

    @property
    def in_latency(self):
        """Latenza d'ingresso della scheda (s), dal flusso in uso: cambia se l'ingresso passa al flusso duplex
        dell'uscita ASIO."""
        st = self.stream
        if st is not None:
            try:
                lat = st.latency
                return float(lat[0] if isinstance(lat, (tuple, list)) else lat)
            except (AttributeError, TypeError, ValueError):
                pass
        return self._in_lat

    @in_latency.setter
    def in_latency(self, v):
        self._in_lat = float(v or 0.0)

    def tap(self):
        t = LiveTap()
        with self.lock:
            self.taps.append(t)
        return t

    def untap(self, t):
        with self.lock:
            if t in self.taps:
                self.taps.remove(t)

    def same(self, device, ch, ch2):
        return (device or "", max(1, int(ch or 1)), max(0, int(ch2 or 0))) == (self.device, self.ch, self.ch2)

    # ---------------------------------------------------------------- apertura / chiusura
    OPEN_TIMEOUT = 2.0

    def open(self):
        self._gen += 1
        gen = self._gen
        done = threading.Event()

        def job():
            try:
                self._open_now(gen)
            finally:
                done.set()
        threading.Thread(target=job, daemon=True, name="bus-input-open").start()
        if not done.wait(self.OPEN_TIMEOUT):
            self.error = tr("l'ingresso non risponde: si riprova in sottofondo")

    def _open_now(self, gen):
        from .audio_engine import PA_LOCK
        with PA_LOCK:                           # una sola chiamata a PortAudio alla volta
            self._open_locked(gen)

    def _open_locked(self, gen):
        from .audio_engine import sd
        from .ducking import find_input
        if sd is None:
            self.error = tr("PortAudio non installato")
            return
        dev = find_input(self.device) if self.device else None
        if self.device and dev is None:
            self.error = tr("Scheda in ingresso «{0}» non trovata", self.device.split('|', 1)[-1])
            return
        try:
            if dev is None:
                info = sd.query_devices(kind="input")
                max_ch = int(info.get("max_input_channels") or 0)
            else:
                max_ch = dev["max_ch"]
            need = max(self.ch, self.ch2)
            if need > max_ch:
                self.error = tr("la scheda ha {0} canali in ingresso: il canale {1} non esiste", max_ch, need)
                return
            err = None
            for n in dict.fromkeys((need, max_ch)):   # alcune schede «hw:» vogliono tutti i canali
                try:
                    st = open_shared(dev["index"] if dev else None, n, self._cb)
                    if gen != self._gen:
                        _close(st)
                        return
                    try:
                        self.in_latency = float(st.latency)
                    except (TypeError, ValueError):
                        self.in_latency = 0.0
                    self.stream = st
                    self.error = ""
                    return
                except Exception as e:
                    err = e
            raise err
        except Exception as e:
            if gen == self._gen:
                from .audio_engine import asio_hint
                self.error = tr("Impossibile aprire l'ingresso: {0}", e) + asio_hint(dev)

    def close(self):
        self._gen += 1
        s, self.stream = self.stream, None
        if s is not None:
            threading.Thread(target=_close, args=(s,), daemon=True, name="bus-input-close").start()
        with self.lock:
            self.buf = np.zeros((0, 2), np.float32)
            self.primed = False

    # ---------------------------------------------------------------- campioni
    def _cb(self, indata, frames, t, st):
        a = indata[:, self.ch - 1] if indata.ndim == 2 else indata.reshape(-1)
        b = indata[:, self.ch2 - 1] if (self.ch2 and indata.ndim == 2 and indata.shape[1] >= self.ch2) else a
        t_cap = None
        try:                                    # istante di acquisizione (orologio di PortAudio → monotonic)
            adc, cur = float(t.inputBufferAdcTime), float(t.currentTime)
            if adc > 0 and cur > 0 and 0 <= cur - adc < 1.0:
                t_cap = time.monotonic() - (cur - adc)
        except (AttributeError, TypeError, ValueError):
            pass
        self.push(np.stack((a, b), axis=1), t_cap)

    def push(self, block, t_cap=None):
        """Un blocco d'ingresso (frames × 2, o mono): in coda per il mixer (usato anche dalle prove).
        t_cap: istante (time.monotonic) del primo campione; senza, si stima dall'arrivo e dalla latenza."""
        x = np.asarray(block, np.float32)
        if x.ndim == 1:
            x = np.stack((x, x), axis=1)
        if len(x):
            self.meter = np.maximum(np.abs(x).max(axis=0), self.meter * 0.85).astype(np.float32)
        if t_cap is None:
            t_cap = time.monotonic() - len(x) / SR - self.in_latency
        with self.lock:
            buf = np.concatenate((self.buf, x))
            if len(buf) > MAX_LAG:
                buf = buf[-(MARGIN + 256):]
            self.buf = buf
            taps = list(self.taps)
            listeners = list(self.listeners)
        for tp in taps:
            tp.push(x)
        for fn in listeners:
            try:
                fn(x, t_cap)
            except Exception:  # noqa: BLE001 - una misura non deve mai fermare l'audio
                pass

    def read(self, frames):
        """frames × 2 campioni per il mixer, o None se non c'è (ancora) nulla."""
        with self.lock:
            buf = self.buf
            if not self.primed:
                if len(buf) < frames + MARGIN:
                    return None
                self.primed = True
            if len(buf) < frames:                     # in ritardo: quel che c'è, poi si riparte con il margine
                out = np.zeros((frames, 2), np.float32)
                out[:len(buf)] = buf
                self.buf = np.zeros((0, 2), np.float32)
                self.primed = False
                return out
            out, self.buf = buf[:frames], buf[frames:]
            return out


def _close(st):
    from .audio_engine import pa_lock
    try:
        with pa_lock():
            st.stop()
            st.close()
    except Exception:
        pass
