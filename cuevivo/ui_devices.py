"""Caselle di scelta della scheda audio: voci comuni (schede occupate da altri programmi, schede mancanti)."""
from .i18n import tr

BUSY_TIP = tr("Un altro programma usa questa scheda. Chiudilo, oppure in PulseAudio/PipeWire (pavucontrol › "
              "Configurazione) metti il profilo della scheda su «Spento» e poi Impostazioni › Audio › «Rileggi "
              "le schede collegate». In alternativa scegli una voce «Sistema»: passa dal server audio.")


def missing_label(dev_id, kind="output", busy=None):
    """Testo per una scheda scelta che ora non c'è: «occupata da …» se un altro programma la tiene aperta."""
    from .audio_engine import busy_devices
    name = (dev_id or "").split("|", 1)[-1]
    for b in (busy if busy is not None else busy_devices(kind)):
        if b["name"] == name:
            return tr("{0} — occupata da {1}", name, b["owner"])
    return tr("{0} (non collegata)", name)


def add_busy(combo, kind="output", skip="", busy=None):
    """Aggiunge in fondo le schede occupate da altri programmi: visibili ma non sceglibili."""
    from .audio_engine import busy_devices
    skip_name = (skip or "").split("|", 1)[-1]
    for b in (busy if busy is not None else busy_devices(kind)):
        if b["name"] == skip_name:
            continue
        combo.addItem(tr("{0} ({1}) — occupata da {2}", b["name"], b["hw"], b["owner"]), None)
        it = combo.model().item(combo.count() - 1)
        if it is not None:
            it.setEnabled(False)
            it.setToolTip(BUSY_TIP)


def mark_asio(combo):
    """Schede ASIO: suggerimento con il limite di ASIO (un solo flusso alla volta) e l'invito a usare WASAPI."""
    from PySide6.QtCore import Qt
    from .audio_engine import ASIO_NOTE
    for i in range(combo.count()):
        if str(combo.itemData(i) or "").startswith("ASIO|"):
            combo.setItemData(i, ASIO_NOTE, Qt.ToolTipRole)
    cur = str(combo.currentData() or "")
    combo.setToolTip(ASIO_NOTE if cur.startswith("ASIO|") else "")


def select(combo, dev_id, kind="output"):
    """Seleziona dev_id; se non è nell'elenco lo aggiunge come «non collegata» / «occupata da …»;
    poi le schede occupate (una volta sola)."""
    from .audio_engine import busy_devices
    busy = busy_devices(kind)
    i = combo.findData(dev_id or "")
    if i < 0 and dev_id:
        combo.addItem(missing_label(dev_id, kind, busy), dev_id)
        it = combo.model().item(combo.count() - 1)
        if it is not None:
            it.setToolTip(BUSY_TIP)
        i = combo.count() - 1
    add_busy(combo, kind, skip=dev_id if i == combo.count() - 1 else "", busy=busy)
    combo.setCurrentIndex(max(0, i))
    mark_asio(combo)
    if not combo.property("asio_hint"):
        combo.setProperty("asio_hint", True)
        combo.currentIndexChanged.connect(lambda _i, c=combo: mark_asio(c))
