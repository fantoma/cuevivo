// Maschera ferma sullo schermo (uscita su GPU): un foglio grande quanto il quadro dell'uscita che contiene il
// layer della cue; MultiEffect lo taglia con la maschera e la matrice lo porta al livello di sopra (ritaglio di
// un gruppo o uscita con la correzione a 4 angoli).
import QtQuick
import QtQuick.Effects

Item {
    id: box
    property matrix4x4 m
    property string maskSrc: ""
    transform: Matrix4x4 { matrix: box.m }

    Item {
        id: sheet
        objectName: "sheet"
        anchors.fill: parent
        visible: false
    }
    Image {
        id: maskImg
        anchors.fill: parent
        source: box.maskSrc
        visible: false
        cache: false
        smooth: true
        asynchronous: false
        layer.enabled: true
    }
    MultiEffect {
        anchors.fill: parent
        source: sheet
        maskEnabled: true
        maskSource: maskImg
        maskThresholdMin: 0.5
        maskSpreadAtMin: 1.0
        maskThresholdMax: 1.0
        maskSpreadAtMax: 1.0
    }
}
