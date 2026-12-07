pragma Singleton
import QtQuick

// Design tokens for the unified `strand` window (dark slate / carbon, cyan + amber accents).
QtObject {
    readonly property color canvas: "#070a0e"
    readonly property color surface: "#0d1117"
    readonly property color surfaceRaised: "#141922"
    readonly property color border: "#1e2631"
    readonly property color borderStrong: "#2c323a"

    readonly property color text: "#e6e9ed"
    readonly property color muted: "#94a3b8"
    readonly property color dim: "#64748b"
    readonly property color onAccent: "#070a0e"

    readonly property color cyan: "#38bdf8"
    readonly property color amber: "#f59e0b"
    readonly property color ok: "#34d399"
    readonly property color danger: "#f87171"
    readonly property color slate: "#475569"

    readonly property int radius: 10
    readonly property int controlRadius: 6
    readonly property int gap: 12
    readonly property int pad: 14

    readonly property int bodySize: 13
    readonly property int captionSize: 11
    readonly property int titleSize: 15
    readonly property string monoFamily: "monospace"
}
