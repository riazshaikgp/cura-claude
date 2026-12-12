// Claude Assistant panel: conversation log, prompt box, Send / Stop / New conversation.
import QtQuick 2.15
import QtQuick.Controls 2.15
import QtQuick.Layouts 1.15
import QtQuick.Window 2.2

import UM 1.5 as UM

UM.Dialog
{
    id: dialog
    title: "Claude Assistant"
    width: 520 * screenScaleFactor
    height: 640 * screenScaleFactor
    minimumWidth: 360 * screenScaleFactor
    minimumHeight: 320 * screenScaleFactor
    modality: Qt.NonModal
    // Floating tool window over Cura (not a separate app window), and Enter sends instead of closing it.
    flags: Qt.Tool | Qt.WindowTitleHint | Qt.WindowCloseButtonHint | Qt.CustomizeWindowHint
    closeOnAccept: false
    backgroundColor: UM.Theme.getColor("main_background")

    onVisibleChanged: if (visible) promptField.forceActiveFocus()

    ColumnLayout
    {
        anchors.fill: parent
        spacing: UM.Theme.getSize("default_margin").height

        ScrollView
        {
            id: scroller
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
                      : "Ask about the printer, the objects on the plate or the settings, or ask for a slice estimate.\n"
                        + "Example: \"What's the layer height and infill, and how long will this take?\""
                onTextChanged: cursorPosition = length
                background: Rectangle { color: UM.Theme.getColor("detail_background"); radius: 3 }
            }
        }

        Label
        {
            Layout.fillWidth: true
            visible: manager.busy
            text: "Claude is working…"
            color: UM.Theme.getColor("text_inactive")
            font: UM.Theme.getFont("default_italic")
        }

        RowLayout
        {
            Layout.fillWidth: true
            spacing: UM.Theme.getSize("narrow_margin").width

            TextField
            {
                id: promptField
                Layout.fillWidth: true
                placeholderText: manager.inConversation ? "Follow-up…" : "Ask Claude about this print…"
                selectByMouse: true
                enabled: !manager.busy
                onAccepted: sendButton.clicked()
            }

            Button
            {
                id: sendButton
                text: "Send"
                enabled: !manager.busy && promptField.text.trim().length > 0
                onClicked: { manager.send(promptField.text); promptField.text = ""; promptField.forceActiveFocus() }
            }

            Button
            {
                text: "Stop"
                enabled: manager.busy
                onClicked: manager.stop()
            }
        }

        Button
        {
            text: "New conversation"
            enabled: !manager.busy && manager.inConversation
            onClicked: manager.newConversation()
        }
    }
}
