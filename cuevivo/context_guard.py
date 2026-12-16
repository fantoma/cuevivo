"""Menu contestuali «fantasma».

Scegliendo una voce di un menu aperto col tasto destro (premuto, trascinato e rilasciato sulla voce,
oppure cliccata col destro) il sistema può generare il menu contestuale sul rilascio — Windows lo fa
sempre — e consegnarlo al widget che sta SOTTO il menu appena chiuso: per esempio lo spazio vuoto della
lista delle cue, che toglie la selezione e apre «Nuova cue in fondo».

Un menu contestuale dal mouse vale solo per il widget (o un suo antenato/discendente) su cui è stato
premuto l'ultimo tasto destro; gli altri si scartano. Quelli da tastiera passano sempre."""
from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtGui import QContextMenuEvent

try:
    from shiboken6 import isValid as _valid
except Exception:                       # pragma: no cover
    def _valid(_o):
        return True


class ContextMenuGuard(QObject):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.press = None               # widget dell'ultimo tasto destro premuto

    def _related(self, w):
        p = self.press
        if p is None or not _valid(p):
            return False
        return w is p or w.isAncestorOf(p) or p.isAncestorOf(w)

    def eventFilter(self, obj, ev):
        t = ev.type()
        if t == QEvent.MouseButtonPress and ev.button() == Qt.RightButton and obj.isWidgetType():
            # il widget più interno sotto il puntatore (l'evento poi risale ai genitori se ignorato), cercato con
            # le coordinate locali: con Wayland quelle globali non valgono (ogni finestra parte da 0,0 e il
            # puntatore fuori dalle finestre di Cuevivo non si conosce), e il destro restava senza menu
            self.press = obj.childAt(ev.position().toPoint()) or obj
        elif t == QEvent.ContextMenu and obj.isWidgetType() and isinstance(ev, QContextMenuEvent) \
                and ev.reason() == QContextMenuEvent.Mouse and not self._related(obj):
            ev.accept()
            return True
        return False


def install(app):
    """Una volta sola per applicazione."""
    g = getattr(app, "_cs_ctx_guard", None)
    if g is None:
        g = app._cs_ctx_guard = ContextMenuGuard(app)
        app.installEventFilter(g)
    return g
