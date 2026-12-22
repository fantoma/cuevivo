"""Segnali di prova (Impostazioni › Audio): rumore bianco, rosa e marrone, sinusoide, delta di Dirac.
Suonano in loop sul mixer di Cuevivo, su tutti i canali della scheda scelta."""
import numpy as np

from .i18n import tr
from .media import SR

SINE_FREQS = (50, 100, 500, 1000, 5000, 10000, 15000)
NOISE_S = 10          # rumore: 10 s che si ripetono senza giunte (generato in frequenza, periodico)


def kinds():
    """[(chiave, etichetta)] nell'ordine del menu."""
    out = [("white", tr("Rumore bianco")), ("pink", tr("Rumore rosa")), ("brown", tr("Rumore marrone"))]
    for f in SINE_FREQS:
        out.append((f"sine:{f}", tr("Sinusoidale {0}", f"{f / 1000:g} kHz" if f >= 1000 else f"{f} Hz")))
    out.append(("dirac", tr("Delta di Dirac (1 al secondo)")))
    return out


def generate(kind, sr=SR, seed=1):
    """Un giro del segnale (mono float32) a 0 dBFS: valore efficace 1 per i rumori, picco 1 per sinusoide e
    delta di Dirac. Il giro si ripete senza scatti."""
    if kind.startswith("sine:"):
        f = float(kind.split(":", 1)[1])
        n = sr                                      # 1 s: un numero intero di periodi per tutte le frequenze
        return np.sin(2 * np.pi * f * np.arange(n) / sr).astype(np.float32)
    if kind == "dirac":
        x = np.zeros(sr, np.float32)
        x[0] = 1.0
        return x
    n = NOISE_S * sr
    rng = np.random.default_rng(seed)
    spec = rng.standard_normal(n // 2 + 1) + 1j * rng.standard_normal(n // 2 + 1)
    f = np.fft.rfftfreq(n, 1.0 / sr)
    f[0] = f[1]
    if kind == "pink":
        spec /= np.sqrt(f)                          # −3 dB/ottava
    elif kind == "brown":
        spec /= f                                   # −6 dB/ottava
    spec[0] = 0.0                                   # niente continua
    spec[f < 10.0] *= 0.0 if kind == "brown" else 1.0
    x = np.fft.irfft(spec, n)
    x /= max(1e-12, float(np.sqrt(np.mean(x ** 2))))
    return x.astype(np.float32)


class TestSignal:
    """Un segnale di prova alla volta sul motore audio (AudioEngine)."""
    KEY = "__test_signal__"

    def __init__(self, audio):
        self.audio = audio
        self.kind = None
        self.dev = None
        self.db = -20.0
        self._cache = {}

    def _gain(self):
        m = float(getattr(self.audio, "master", 1.0) or 0.0)
        g = 10.0 ** (self.db / 20.0)
        return g / m if m > 1e-6 else 0.0           # il livello scelto all'uscita, qualunque sia il Master

    def start(self, kind, dev, db):
        from .audio_engine import SYSTEM, Voice
        self.stop()
        if self.audio is None:
            return False
        self.kind, self.dev, self.db = kind, dev, float(db)
        data = self._cache.get(kind)
        if data is None:
            data = self._cache[kind] = np.clip(generate(kind), -8.0, 8.0)
        v = Voice(data, 0.0, 0.0, True, 0.0, 0.0, 0, self._gain(), None, 0.02, 0.0,
                  gains_fn=lambda n_out: np.ones((1, n_out), np.float32))
        self.audio.play(self.KEY, v, dev or SYSTEM)
        return True

    def set_level(self, db):
        self.db = float(db)
        v = self.audio.voices.get(self.KEY) if self.audio is not None else None
        if v is not None:
            with self.audio.lock:
                v.ramp = [v.env, self._gain(), 0, int(0.03 * SR), "scurve", False]

    def playing(self):
        return self.kind is not None and self.audio is not None and self.KEY in self.audio.voices

    def stop(self):
        """Spegne con una sfumata di 20 ms; poi la voce si toglie dal mixer (le voci finite le toglie chi le ha
        avviate)."""
        a = self.audio
        v = a.voices.get(self.KEY) if a is not None else None
        self.kind = None
        if v is None:
            return
        a.stop_voice(self.KEY, 0.02)

        def drop():
            if a.voices.get(self.KEY) is v:
                with a.lock:
                    if a.voices.get(self.KEY) is v:
                        a.voices.pop(self.KEY, None)
        from PySide6.QtCore import QTimer
        QTimer.singleShot(80, drop)
