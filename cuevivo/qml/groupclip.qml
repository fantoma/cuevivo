// Ritaglio della correzione di un gruppo nell'uscita su GPU: un riquadro (la parte del quadro del gruppo che
// resta dopo il ritaglio) che taglia quello che contiene; la matrice lo porta al livello di sopra (un altro
// ritaglio di un gruppo più esterno, oppure l'uscita con la correzione a 4 angoli).
import QtQuick

Item {
    id: g
    property matrix4x4 m
    clip: true
    transform: Matrix4x4 { matrix: g.m }
}
