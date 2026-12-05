// Come layer.qml, con la maschera della cue (che segue l'immagine): il contenuto passa per MultiEffect, che
// usa l'alfa dell'immagine della maschera (precorretto in masks.py perché i grigi diano un'opacità lineare).
import QtQuick
import QtQuick.Effects
import QtMultimedia

Item {
    id: lay
    property matrix4x4 m
    property bool isVideo: true
    property real srcX: 0
    property real srcY: 0
    property real fullW: 1
    property real fullH: 1
    property string maskSrc: ""
    clip: true
    transform: Matrix4x4 { matrix: lay.m }

    Item {
        id: content
        anchors.fill: parent
        visible: false
        VideoOutput {
            objectName: "vo"
            visible: lay.isVideo
            x: -lay.srcX; y: -lay.srcY
            width: lay.fullW; height: lay.fullH
            fillMode: VideoOutput.Stretch
        }
        Image {
            objectName: "img"
            visible: !lay.isVideo
            x: -lay.srcX; y: -lay.srcY
            width: lay.fullW; height: lay.fullH
            fillMode: Image.Stretch
            cache: false
            smooth: true
            asynchronous: false
        }
    }
    Image {
        id: maskImg
        objectName: "mask"
        anchors.fill: parent
        source: lay.maskSrc
        visible: false
        cache: false
        smooth: true
        asynchronous: false
        layer.enabled: true
    }
    MultiEffect {
        anchors.fill: parent
        source: content
        maskEnabled: true
        maskSource: maskImg
        // alfa della maschera → smoothstep(0, 1, alfa): i valori arrivano già con la smoothstep inversa
        maskThresholdMin: 0.5
        maskSpreadAtMin: 1.0
        maskThresholdMax: 1.0
        maskSpreadAtMax: 1.0
    }
}
