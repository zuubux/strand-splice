import QtQuick
import QtQuick.Shapes

// Strand's enclosed squircle glyph (matches assets/strand.svg). Geometry lives in a 128x128
// design space scaled to the item size. While `active` the stream's lit dash travels along
// the conduit and tints amber; idle it is a static cyan swell.
Item {
    id: glyph
    width: 28
    height: 28

    property bool active: false
    readonly property color tint: active ? Theme.amber : Theme.cyan
    property real phase: 0

    NumberAnimation on phase {
        from: 0
        to: 1
        duration: 1100
        loops: Animation.Infinite
        running: glyph.active
    }

    Item {
        width: 128
        height: 128
        scale: glyph.width / 128
        transformOrigin: Item.TopLeft

        Rectangle {
            x: 4; y: 4; width: 120; height: 120; radius: 28
            border.width: 1.2
            border.color: Qt.rgba(1, 1, 1, 0.08)
            gradient: Gradient {
                GradientStop { position: 0.0; color: "#141922" }
                GradientStop { position: 1.0; color: "#0d1117" }
            }
        }
        Rectangle { x: 20; y: 31; width: 88; height: 2; radius: 1; color: Theme.borderStrong; opacity: 0.72 }
        Rectangle { x: 20; y: 87; width: 88; height: 2; radius: 1; color: Theme.borderStrong; opacity: 0.72 }

        Shape {
            width: 128
            height: 128
            preferredRendererType: Shape.CurveRenderer
            ShapePath {
                strokeColor: Qt.alpha(glyph.tint, glyph.active ? 0.25 : 1.0)
                strokeWidth: 3.8
                fillColor: "transparent"
                capStyle: ShapePath.RoundCap
                joinStyle: ShapePath.RoundJoin
                startX: 20; startY: 64
                PathLine { x: 28; y: 64 }
                PathCubic { x: 64; y: 48; control1X: 44; control1Y: 64; control2X: 50; control2Y: 48 }
                PathCubic { x: 100; y: 64; control1X: 78; control1Y: 48; control2X: 84; control2Y: 64 }
                PathLine { x: 108; y: 64 }
            }
            ShapePath {
                strokeColor: glyph.active ? glyph.tint : "transparent"
                strokeWidth: 3.8
                fillColor: "transparent"
                capStyle: ShapePath.RoundCap
                joinStyle: ShapePath.RoundJoin
                strokeStyle: ShapePath.DashLine
                dashPattern: [2, 6]
                dashOffset: -glyph.phase * 8
                startX: 20; startY: 64
                PathLine { x: 28; y: 64 }
                PathCubic { x: 64; y: 48; control1X: 44; control1Y: 64; control2X: 50; control2Y: 48 }
                PathCubic { x: 100; y: 64; control1X: 78; control1Y: 48; control2X: 84; control2Y: 64 }
                PathLine { x: 108; y: 64 }
            }
        }

        Rectangle { x: 64 - 9; y: 48 - 9; width: 18; height: 18; radius: 9; color: glyph.tint; opacity: 0.35 }
        Rectangle { x: 64 - 2.2; y: 48 - 2.2; width: 4.4; height: 4.4; radius: 2.2; color: "#ffffff" }
    }
}
