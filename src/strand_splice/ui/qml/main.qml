import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

ApplicationWindow {
    id: win
    title: "Strand"
    width: 760
    height: 720
    minimumWidth: 560
    minimumHeight: 480
    visible: startVisible
    color: Theme.canvas

    // With a tray icon the window hides instead of quitting; without one, closing quits.
    onClosing: function (close) {
        if (bridge.hideOnClose) {
            close.accepted = false
            win.hide()
        }
    }

    readonly property var b: bridge
    readonly property var brief: b.briefResult
    readonly property var triage: b.triageResult
    readonly property var lookup: b.lookupResult

    Component.onCompleted: {
        b.refreshSplices()
        b.refreshStatus()
    }

    // ---- reusable pieces -------------------------------------------------------
    component Badge: Rectangle {
        property alias label: badgeText.text
        property color tone: Theme.cyan
        implicitWidth: badgeText.implicitWidth + 12
        implicitHeight: 18
        radius: 9
        color: Qt.alpha(tone, 0.14)
        border.color: Qt.alpha(tone, 0.5)
        Text {
            id: badgeText
            anchors.centerIn: parent
            color: parent.tone
            font.pixelSize: Theme.captionSize
        }
    }

    component Pill: Button {
        id: pill
        property bool primary: false
        implicitHeight: 30
        leftPadding: 12
        rightPadding: 12
        contentItem: Text {
            text: pill.text
            color: pill.primary ? Theme.onAccent : Theme.text
            font.pixelSize: Theme.bodySize
            horizontalAlignment: Text.AlignHCenter
            verticalAlignment: Text.AlignVCenter
        }
        background: Rectangle {
            radius: Theme.controlRadius
            color: pill.primary ? (pill.down ? Qt.darker(Theme.cyan, 1.2) : Theme.cyan)
                                : (pill.hovered ? Theme.surfaceRaised : Theme.surface)
            border.color: pill.primary ? Theme.cyan : Theme.borderStrong
            opacity: pill.enabled ? 1 : 0.5
        }
    }

    component Card: Rectangle {
        default property alias content: cardColumn.data
        property color accent: Theme.border
        Layout.fillWidth: true
        implicitHeight: cardColumn.implicitHeight + 2 * Theme.pad - 4
        radius: Theme.radius
        color: Theme.canvas
        border.color: accent
        ColumnLayout {
            id: cardColumn
            anchors.fill: parent
            anchors.margins: Theme.pad - 2
            spacing: 6
        }
    }

    component SectionTitle: Text {
        color: Theme.muted
        font.pixelSize: Theme.captionSize
        font.bold: true
        font.letterSpacing: 1
    }

    component Body: Text {
        color: Theme.text
        font.pixelSize: Theme.bodySize
        wrapMode: Text.Wrap
        Layout.fillWidth: true
    }

    component HostCards: Flow {
        id: hostFlow
        property var cards: []
        Layout.fillWidth: true
        spacing: 8
        visible: cards.length > 0
        Repeater {
            model: hostFlow.cards
            delegate: Rectangle {
                required property var modelData
                width: Math.min(hostText.implicitWidth + 16, hostFlow.width)
                height: hostText.implicitHeight + 12
                radius: Theme.controlRadius
                color: Theme.surface
                border.color: modelData.alert ? Theme.amber : Theme.border
                Text {
                    id: hostText
                    anchors.centerIn: parent
                    width: parent.width - 12
                    text: modelData.title + ": " + modelData.detail
                    color: modelData.alert ? Theme.amber : Theme.muted
                    font.pixelSize: Theme.captionSize
                    wrapMode: Text.Wrap
                }
            }
        }
    }

    component EpisodeList: ColumnLayout {
        id: episodeCol
        property var rows: []
        Layout.fillWidth: true
        spacing: 4
        Repeater {
            model: episodeCol.rows
            delegate: Text {
                required property var modelData
                Layout.fillWidth: true
                text: (modelData.timestamp ? String(modelData.timestamp).slice(0, 10) + "  " : "")
                      + modelData.narrative
                      + (modelData.entities.length ? "  [" + modelData.entities.join(", ") + "]" : "")
                color: Theme.muted
                font.pixelSize: Theme.captionSize
                wrapMode: Text.Wrap
            }
        }
    }

    component MatchList: ColumnLayout {
        id: matchCol
        property var rows: []
        Layout.fillWidth: true
        spacing: 6
        Repeater {
            model: matchCol.rows
            delegate: ColumnLayout {
                required property var modelData
                Layout.fillWidth: true
                spacing: 2
                RowLayout {
                    spacing: 8
                    Text { text: modelData.name; color: Theme.cyan; font.pixelSize: Theme.bodySize; font.bold: true }
                    Badge { visible: modelData.archetype !== ""; label: modelData.archetype; tone: Theme.muted }
                    Text {
                        visible: modelData.confidence >= 0
                        text: Math.round(modelData.confidence * 100) + "%"
                        color: Theme.dim
                        font.pixelSize: Theme.captionSize
                    }
                }
                Text {
                    visible: modelData.summary !== ""
                    text: modelData.summary
                    color: Theme.muted
                    font.pixelSize: Theme.captionSize
                    wrapMode: Text.Wrap
                    Layout.fillWidth: true
                }
                Text {
                    visible: modelData.edgeCount > 0
                    text: modelData.edgeCount + " relationship(s): " + modelData.relations.join(", ")
                    color: Theme.dim
                    font.pixelSize: Theme.captionSize
                    wrapMode: Text.Wrap
                    Layout.fillWidth: true
                }
            }
        }
    }

    // ---- layout ------------------------------------------------------------------
    ColumnLayout {
        anchors.fill: parent
        anchors.margins: Theme.gap
        spacing: Theme.gap

        // Top status bar
        Rectangle {
            Layout.fillWidth: true
            implicitHeight: 52
            radius: Theme.radius
            color: Theme.surface
            border.color: Theme.border
            RowLayout {
                anchors.fill: parent
                anchors.leftMargin: Theme.pad
                anchors.rightMargin: Theme.pad
                spacing: 12
                ConduitGlyph { active: b.busy || b.refreshing; width: 30; height: 30 }
                ColumnLayout {
                    spacing: 0
                    Text { text: "Strand"; color: Theme.text; font.pixelSize: Theme.titleSize; font.bold: true }
                    RowLayout {
                        spacing: 6
                        Rectangle { width: 8; height: 8; radius: 4; color: b.connected ? Theme.ok : Theme.danger }
                        Text {
                            objectName: "statusLabel"
                            text: "Strand Core: " + b.statusText
                            color: b.connected ? Theme.ok : Theme.danger
                            font.pixelSize: Theme.captionSize
                        }
                    }
                }
                Item { Layout.fillWidth: true }
                Repeater {
                    model: [
                        { label: "entities", value: b.entities },
                        { label: "edges", value: b.edges },
                        { label: "episodes", value: b.episodes }
                    ]
                    delegate: ColumnLayout {
                        required property var modelData
                        spacing: 0
                        Text {
                            Layout.alignment: Qt.AlignHCenter
                            text: modelData.value
                            color: Theme.cyan
                            font.pixelSize: Theme.titleSize
                            font.bold: true
                        }
                        Text {
                            Layout.alignment: Qt.AlignHCenter
                            text: modelData.label
                            color: Theme.dim
                            font.pixelSize: Theme.captionSize
                        }
                    }
                }
                Pill { text: "Refresh"; enabled: !b.refreshing; onClicked: b.refreshStatus() }
                Pill { text: "Open Workbench"; onClicked: b.openWorkbench() }
            }
        }

        // Installed splices: full-width responsive plugin grid
        Rectangle {
            Layout.fillWidth: true
            implicitHeight: plateColumn.implicitHeight + 2 * Theme.pad - 4
            radius: Theme.radius
            color: Theme.surface
            border.color: Theme.border
            ColumnLayout {
                id: plateColumn
                anchors.fill: parent
                anchors.margins: Theme.pad - 2
                spacing: 8
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8
                    SectionTitle { text: "INSTALLED SPLICES" }
                    Badge {
                        objectName: "activeBadge"
                        label: b.activeSummary
                        tone: b.activeCount === b.spliceCount && b.spliceCount > 0 ? Theme.ok : Theme.amber
                    }
                    Item { Layout.fillWidth: true }
                }
                GridLayout {
                    id: spliceGrid
                    objectName: "spliceGrid"
                    Layout.fillWidth: true
                    columns: win.width >= 960 ? 3 : 2
                    columnSpacing: 8
                    rowSpacing: 8
                    uniformCellWidths: true
                    Repeater {
                        id: spliceRepeater
                        objectName: "spliceRepeater"
                        model: b.splices
                        delegate: Rectangle {
                            id: tile
                            required property var modelData
                            Layout.fillWidth: true
                            Layout.preferredWidth: 1
                            Layout.alignment: Qt.AlignTop
                            implicitHeight: 88
                            radius: Theme.controlRadius
                            color: tileHover.hovered ? "#161b22" : "#11161f"
                            border.color: !modelData.enabled ? Theme.border
                                          : (tileHover.hovered ? Theme.cyan : Theme.borderStrong)
                            HoverHandler { id: tileHover }
                            ColumnLayout {
                                anchors.fill: parent
                                anchors.margins: 10
                                spacing: 4
                                opacity: tile.modelData.enabled ? 1 : 0.5
                                RowLayout {
                                    Layout.fillWidth: true
                                    spacing: 6
                                    Text {
                                        text: tile.modelData.name
                                        color: Theme.text
                                        font.pixelSize: Theme.bodySize
                                        font.bold: true
                                    }
                                    Badge {
                                        label: tile.modelData.intent
                                        tone: tile.modelData.intent === "write" ? Theme.amber : Theme.cyan
                                    }
                                    Item { Layout.fillWidth: true }
                                    Switch {
                                        id: spliceSwitch
                                        objectName: "spliceSwitch"
                                        implicitWidth: 34
                                        implicitHeight: 18
                                        padding: 0
                                        checked: tile.modelData.enabled
                                        onToggled: b.toggleSplice(tile.modelData.name, checked)
                                        contentItem: Item {}
                                        indicator: Rectangle {
                                            implicitWidth: 34
                                            implicitHeight: 18
                                            x: spliceSwitch.leftPadding
                                            y: (spliceSwitch.height - height) / 2
                                            radius: height / 2
                                            color: spliceSwitch.checked ? Qt.alpha(Theme.cyan, 0.22) : Theme.surfaceRaised
                                            border.color: spliceSwitch.checked ? Theme.cyan : Theme.borderStrong
                                            Rectangle {
                                                width: 12
                                                height: 12
                                                radius: 6
                                                anchors.verticalCenter: parent.verticalCenter
                                                x: spliceSwitch.checked ? parent.width - width - 3 : 3
                                                color: spliceSwitch.checked ? Theme.cyan : Theme.muted
                                                Behavior on x { NumberAnimation { duration: 90 } }
                                            }
                                        }
                                    }
                                }
                                Text {
                                    text: tile.modelData.description
                                    color: Theme.muted
                                    font.pixelSize: Theme.captionSize
                                    wrapMode: Text.WordWrap
                                    maximumLineCount: 2
                                    elide: Text.ElideRight
                                    Layout.fillWidth: true
                                    Layout.fillHeight: true
                                    verticalAlignment: Text.AlignTop
                                }
                            }
                        }
                    }
                }
            }
        }

        // Quick lookup & action bar
        RowLayout {
            Layout.fillWidth: true
            spacing: 8
            TextField {
                id: search
                objectName: "lookupField"
                Layout.fillWidth: true
                implicitHeight: 32
                placeholderText: "Quick lookup: entity or phrase…"
                placeholderTextColor: Theme.dim
                color: Theme.text
                font.pixelSize: Theme.bodySize
                selectByMouse: true
                background: Rectangle {
                    radius: Theme.controlRadius
                    color: Theme.surface
                    border.color: search.activeFocus ? Theme.cyan : Theme.borderStrong
                }
                onAccepted: b.quickLookup(text)
            }
            Pill { text: "Lookup"; onClicked: b.quickLookup(search.text) }
            CheckBox {
                id: noLlm
                objectName: "noLlmBox"
                text: "--no-llm"
                contentItem: Text {
                    text: noLlm.text
                    color: Theme.muted
                    font.pixelSize: Theme.captionSize
                    leftPadding: noLlm.indicator.width + 6
                    verticalAlignment: Text.AlignVCenter
                }
            }
            Pill { text: "Run Brief"; primary: true; onClicked: b.runBrief(noLlm.checked) }
            Pill { text: "Run Host Triage"; primary: true; onClicked: b.runHostTriage(!noLlm.checked) }
        }

        Text {
            objectName: "messageLabel"
            visible: b.message !== ""
            text: b.message
            color: Theme.amber
            font.pixelSize: Theme.captionSize
            wrapMode: Text.Wrap
            Layout.fillWidth: true
        }

        RowLayout {
            Layout.fillWidth: true
            Layout.fillHeight: true
            spacing: Theme.gap

            // Right pane: live situational feed
            Rectangle {
                Layout.fillWidth: true
                Layout.fillHeight: true
                radius: Theme.radius
                color: Theme.surface
                border.color: Theme.border
                clip: true

                ColumnLayout {
                    anchors.fill: parent
                    anchors.margins: Theme.pad - 2
                    spacing: 8
                    SectionTitle { text: "SITUATIONAL FEED" }

                    RowLayout {
                        visible: b.busy
                        spacing: 8
                        BusyIndicator { running: b.busy; implicitWidth: 22; implicitHeight: 22 }
                        Text { objectName: "busyLabel"; text: b.busyLabel; color: Theme.amber; font.pixelSize: Theme.bodySize }
                    }

                    Text {
                        visible: !b.busy && b.feedKind === ""
                        text: "Run a brief, host triage or quick lookup to see results here."
                        color: Theme.dim
                        font.pixelSize: Theme.bodySize
                        wrapMode: Text.Wrap
                        Layout.fillWidth: true
                    }

                    ScrollView {
                        id: feedScroll
                        Layout.fillWidth: true
                        Layout.fillHeight: true
                        contentWidth: availableWidth
                        clip: true
                        visible: b.feedKind !== ""

                        ColumnLayout {
                            width: feedScroll.availableWidth
                            spacing: 8

                            // Brief
                            Card {
                                visible: b.feedKind === "brief" && brief.ok === true
                                accent: Theme.cyan
                                SectionTitle { text: brief.llmUsed ? "BRIEF" : "BRIEF (NO LLM)" }
                                Body { text: brief.text ? brief.text : "" }
                                SectionTitle { text: "HOST"; visible: !!brief.hostCards && brief.hostCards.length > 0 }
                                HostCards { cards: brief.hostCards ? brief.hostCards : [] }
                                SectionTitle { text: "RECENT EPISODES"; visible: !!brief.episodeCards && brief.episodeCards.length > 0 }
                                EpisodeList { rows: brief.episodeCards ? brief.episodeCards : [] }
                            }

                            // Host triage
                            Card {
                                visible: b.feedKind === "triage" && triage.ok === true
                                accent: triage.clean ? Theme.ok : Theme.amber
                                SectionTitle { text: "HOST PULSE" }
                                Body {
                                    text: triage.clean ? "No anomalies detected."
                                          : (triage.anomalies ? triage.anomalies.join("\n") : "")
                                    color: triage.clean ? Theme.ok : Theme.amber
                                }
                                HostCards { cards: triage.hostCards ? triage.hostCards : [] }
                                SectionTitle { text: "SYNTHESIS"; visible: !!triage.summary }
                                Body { visible: !!triage.summary; text: triage.summary ? triage.summary : "" }
                            }
                            Repeater {
                                model: b.feedKind === "triage" && triage.ok === true && triage.investigations ? triage.investigations : []
                                delegate: Card {
                                    required property var modelData
                                    Text { text: "▸ " + modelData.target; color: Theme.amber; font.pixelSize: Theme.bodySize; font.bold: true }
                                    SectionTitle { text: "DOSSIER"; visible: modelData.dossier.length > 0 }
                                    MatchList { rows: modelData.dossier }
                                    SectionTitle { text: "RECALL"; visible: modelData.recall.length > 0 }
                                    EpisodeList { rows: modelData.recall }
                                    Text {
                                        visible: modelData.dossier.length === 0 && modelData.recall.length === 0
                                        text: modelData.errors.length ? modelData.errors.join("; ") : "No related memory."
                                        color: Theme.dim
                                        font.pixelSize: Theme.captionSize
                                    }
                                }
                            }

                            // Quick lookup
                            Card {
                                visible: b.feedKind === "lookup" && lookup.ok === true
                                accent: Theme.cyan
                                SectionTitle { text: "LOOKUP: " + (lookup.query ? lookup.query : "") }
                                SectionTitle { text: "DOSSIER"; visible: !!lookup.entities && lookup.entities.length > 0 }
                                MatchList { rows: lookup.entities ? lookup.entities : [] }
                                SectionTitle { text: "RECALL"; visible: !!lookup.episodes && lookup.episodes.length > 0 }
                                EpisodeList { rows: lookup.episodes ? lookup.episodes : [] }
                                Text {
                                    visible: !!lookup.entities && lookup.entities.length === 0 && lookup.episodes.length === 0
                                    text: "Nothing in memory matches."
                                    color: Theme.dim
                                    font.pixelSize: Theme.bodySize
                                }
                            }

                            // Errors
                            Card {
                                id: errorCard
                                property var failed: b.feedKind === "brief" ? brief : (b.feedKind === "triage" ? triage : lookup)
                                visible: b.feedKind !== "" && failed.ok === false
                                accent: Theme.danger
                                Body { text: errorCard.failed.error ? errorCard.failed.error : "Request failed"; color: Theme.danger }
                            }
                        }
                    }
                    Item { Layout.fillHeight: true; visible: b.feedKind === "" }
                }
            }
        }
    }
}
