// Claude Assistant: a panel docked inside Cura's main window, on the left or right edge, below the stage bar.
// The plugin parents it into the main window's content item; width and side are kept in Cura's preferences.
import QtQuick 2.15
import QtQuick.Controls 2.15
import QtQuick.Layouts 1.15

import UM 1.5 as UM
import Cura 1.0 as Cura

Rectangle
{
    id: panel
    objectName: "claudeAssistantPanel"

    property bool dockRight: UM.Preferences.getValue("claude_assistant/dock_right")
    property int margin: UM.Theme.getSize("default_margin").width
    // Room for Cura's own controls: the tool bar on the left, the slice panel / object list at the bottom.
    property int leftReserve: UM.Theme.getSize("button").width + 3 * margin
    property int topReserve: UM.Theme.getSize("main_window_header").height + UM.Theme.getSize("stage_menu").height + margin
    property int bottomReserve: 3 * UM.Theme.getSize("action_button").height + 4 * UM.Theme.getSize("thick_margin").height

    visible: manager.panelVisible
    z: 5
    width: Math.max(300 * screenScaleFactor,
                    Math.min(Number(UM.Preferences.getValue("claude_assistant/width")) * screenScaleFactor,
                             parent ? parent.width * 0.6 : 600))
    x: !parent ? 0 : (dockRight ? parent.width - width - margin : leftReserve)
    y: topReserve
    height: parent ? Math.max(240 * screenScaleFactor, parent.height - topReserve - bottomReserve) : 400

    color: UM.Theme.getColor("main_background")
    border.width: UM.Theme.getSize("default_lining").width
    border.color: UM.Theme.getColor("lining")
    radius: UM.Theme.getSize("default_radius").width

    // Swallow clicks and wheel events so they don't reach the 3D view underneath.
    MouseArea
    {
        anchors.fill: parent
        acceptedButtons: Qt.AllButtons
        hoverEnabled: true
        onWheel: function(wheel) { wheel.accepted = true }
    }

    // Drag the inner edge to resize.
    MouseArea
    {
        id: resizer
        width: 6 * screenScaleFactor
        anchors { top: parent.top; bottom: parent.bottom }
        x: panel.dockRight ? 0 : panel.width - width
        cursorShape: Qt.SizeHorCursor
        property real startX: 0
        property real startW: 0
        onPressed: function(mouse) { startX = mapToItem(null, mouse.x, 0).x; startW = panel.width }
        onPositionChanged: function(mouse)
        {
            if (!pressed) return
            var dx = mapToItem(null, mouse.x, 0).x - startX
            var w = Math.round((panel.dockRight ? startW - dx : startW + dx) / screenScaleFactor)
            UM.Preferences.setValue("claude_assistant/width", Math.max(300, Math.min(w, 1200)))
        }
    }
    Connections
    {
        target: UM.Preferences
        function onPreferenceChanged(preference)
        {
            if (preference === "claude_assistant/width")
                panel.width = Qt.binding(function() {
                    return Math.max(300 * screenScaleFactor,
                                    Math.min(Number(UM.Preferences.getValue("claude_assistant/width")) * screenScaleFactor,
                                             panel.parent ? panel.parent.width * 0.6 : 600)) })
            else if (preference === "claude_assistant/dock_right")
                panel.dockRight = UM.Preferences.getValue("claude_assistant/dock_right")
        }
    }

    ColumnLayout
    {
        anchors.fill: parent
        anchors.margins: panel.margin
        spacing: UM.Theme.getSize("default_margin").height

        RowLayout
        {
            Layout.fillWidth: true
            UM.Label
            {
                Layout.fillWidth: true
                text: "Claude"
                font: UM.Theme.getFont("medium_bold")
            }
            Cura.TertiaryButton
            {
                text: panel.dockRight ? "◀ Dock left" : "Dock right ▶"
                onClicked: UM.Preferences.setValue("claude_assistant/dock_right", !panel.dockRight)
            }
            Cura.TertiaryButton
            {
                text: "New"
                enabled: !manager.busy && manager.inConversation
                onClicked: manager.newConversation()
            }
            Cura.TertiaryButton
            {
                text: "✕"
                onClicked: manager.panelVisible = false
            }
        }

        ScrollView
        {
            Layout.fillWidth: true
            Layout.fillHeight: true
            clip: true

            TextArea
            {
                id: logView
                readOnly: true
                selectByMouse: true
                wrapMode: TextEdit.Wrap
                textFormat: TextEdit.PlainText
                font: UM.Theme.getFont("default")
                color: UM.Theme.getColor("text")
                text: manager.log.length > 0 ? manager.log
                      : "Ask about the printer, the plate or the settings, ask Claude to change settings, "
                        + "open a model by name, or ask what a printer is doing.\n"
                        + "Example: \"Make this stronger: 5 walls and 40% gyroid infill, then slice it.\""
                onTextChanged: cursorPosition = length
                background: Rectangle { color: UM.Theme.getColor("detail_background"); radius: 3 }
            }
        }

        UM.Label
        {
            Layout.fillWidth: true
            visible: manager.busy
            text: "Claude is working…"
            color: UM.Theme.getColor("text_inactive")
        }

        RowLayout
        {
            Layout.fillWidth: true
            spacing: UM.Theme.getSize("narrow_margin").width

            TextField
            {
                id: promptField
                Layout.fillWidth: true
                placeholderText: manager.inConversation ? "Follow-up…" : "Ask Claude…"
                selectByMouse: true
                enabled: !manager.busy
                onAccepted: sendButton.clicked()
                Keys.onEscapePressed: focus = false
            }
            Cura.PrimaryButton
            {
                id: sendButton
                text: "Send"
                enabled: !manager.busy && promptField.text.trim().length > 0
                onClicked: { manager.send(promptField.text); promptField.text = ""; promptField.forceActiveFocus() }
            }
            Cura.SecondaryButton
            {
                text: "Stop"
                visible: manager.busy
                onClicked: manager.stop()
            }
        }
    }

    onVisibleChanged: if (visible) promptField.forceActiveFocus()
}
