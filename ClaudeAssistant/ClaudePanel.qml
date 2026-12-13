// Claude Assistant: a panel docked inside Cura's main window, on the left or right edge, below the stage bar.
// The plugin parents it into the main window's content item; width and side are kept in Cura's preferences.
import QtQuick 2.15
import QtQuick.Controls 2.15
import QtQuick.Layouts 1.15
import QtQuick.Dialogs

import UM 1.5 as UM
import Cura 1.0 as Cura

Rectangle
{
    id: panel
    objectName: "claudeAssistantPanel"

    property bool showSettings: false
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
                text: panel.showSettings ? "Chat" : "⚙ Settings"
                onClicked: panel.showSettings = !panel.showSettings
            }
            Cura.TertiaryButton
            {
                text: "New"
                visible: !panel.showSettings
                enabled: !manager.busy && manager.inConversation
                onClicked: manager.newConversation()
            }
            Cura.TertiaryButton
            {
                text: "✕"
                onClicked: manager.panelVisible = false
            }
        }


        // ---- settings ----------------------------------------------------------------------------------------
        ScrollView
        {
            visible: panel.showSettings
            Layout.fillWidth: true
            Layout.fillHeight: true
            clip: true
            contentWidth: availableWidth

            ColumnLayout
            {
                width: parent.width
                spacing: UM.Theme.getSize("default_margin").height

                UM.Label { text: "Model folders"; font: UM.Theme.getFont("default_bold") }
                UM.Label
                {
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    text: "Where Claude looks for models when you don't name a folder. Subfolders are searched too."
                    color: UM.Theme.getColor("text_inactive")
                }
                Repeater
                {
                    model: manager.modelFolderList
                    delegate: RowLayout
                    {
                        Layout.fillWidth: true
                        UM.Label
                        {
                            Layout.fillWidth: true
                            text: modelData
                            elide: Text.ElideMiddle
                            color: manager.folderExists(modelData) ? UM.Theme.getColor("text") : UM.Theme.getColor("error")
                            UM.ToolTip
                            {
                                visible: folderHover.containsMouse
                                text: manager.folderExists(modelData) ? modelData : modelData + " (folder not found)"
                            }
                            MouseArea { id: folderHover; anchors.fill: parent; hoverEnabled: true; acceptedButtons: Qt.NoButton }
                        }
                        Cura.TertiaryButton
                        {
                            text: "Remove"
                            onClicked: manager.removeModelFolder(index)
                        }
                    }
                }
                UM.Label
                {
                    visible: manager.modelFolderList.length === 0
                    text: "No folders yet."
                    color: UM.Theme.getColor("text_inactive")
                }
                RowLayout
                {
                    Layout.fillWidth: true
                    Cura.TextField
                    {
                        id: newFolderField
                        Layout.fillWidth: true
                        placeholderText: "Type or paste a folder path"
                        onAccepted: { manager.addModelFolder(text); text = "" }
                    }
                    Cura.SecondaryButton
                    {
                        text: "Add"
                        enabled: newFolderField.text.trim().length > 0
                        onClicked: { manager.addModelFolder(newFolderField.text); newFolderField.text = "" }
                    }
                    Cura.SecondaryButton
                    {
                        text: "Browse…"
                        onClicked: modelFolderDialog.open()
                    }
                }

                UM.Label { text: "Designs folder"; font: UM.Theme.getFont("default_bold") }
                UM.Label
                {
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    text: "Where Claude saves the OpenSCAD scripts (.scad) and models (.stl) it designs."
                    color: UM.Theme.getColor("text_inactive")
                }
                RowLayout
                {
                    Layout.fillWidth: true
                    Cura.TextField
                    {
                        Layout.fillWidth: true
                        text: manager.designsFolder
                        onEditingFinished: manager.designsFolder = text
                    }
                    Cura.SecondaryButton { text: "Browse…"; onClicked: designsFolderDialog.open() }
                }

                UM.Label { text: "Chat"; font: UM.Theme.getFont("default_bold") }
                UM.CheckBox
                {
                    text: "Show Claude's thinking"
                    checked: manager.showThinking
                    onClicked: manager.showThinking = checked
                }
                UM.Label
                {
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    text: "A short summary of Claude's reasoning, folded under its reply. Turning it off also hides it in the current chat."
                    color: UM.Theme.getColor("text_inactive")
                }

                UM.CheckBox
                {
                    text: "Continue the last conversation when Cura starts"
                    checked: manager.restoreChat
                    onClicked: manager.restoreChat = checked
                }
                UM.CheckBox
                {
                    text: "Put the plate's models back when Cura starts"
                    checked: manager.restorePlate
                    onClicked: manager.restorePlate = checked
                }
                UM.Label
                {
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    text: "Models are reloaded from their files and put back where they were. Objects made inside Cura, and per-object settings, aren't kept."
                    color: UM.Theme.getColor("text_inactive")
                }

                UM.Label { text: "Web"; font: UM.Theme.getFont("default_bold") }
                UM.CheckBox
                {
                    text: "Let Claude search the web and read web pages"
                    checked: manager.allowWeb
                    onClicked: manager.allowWeb = checked
                }
                UM.Label
                {
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    text: "For reference sizes, material and settings advice, and print problems. Takes effect with the next prompt."
                    color: UM.Theme.getColor("text_inactive")
                }

                UM.Label { text: "OpenSCAD"; font: UM.Theme.getFont("default_bold") }
                UM.Label
                {
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    text: "openscad.exe, used to build Claude's designs."
                    color: UM.Theme.getColor("text_inactive")
                }
                RowLayout
                {
                    Layout.fillWidth: true
                    Cura.TextField
                    {
                        Layout.fillWidth: true
                        text: manager.openscadPath
                        onEditingFinished: manager.openscadPath = text
                    }
                    Cura.SecondaryButton { text: "Browse…"; onClicked: openscadDialog.open() }
                    Cura.SecondaryButton { text: "Find"; onClicked: manager.detectOpenscad() }
                }
                UM.Label
                {
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    text: manager.openscadStatus
                    color: UM.Theme.getColor("text_inactive")
                }
            }
        }

        FolderDialog
        {
            id: modelFolderDialog
            title: "Add a model folder"
            onAccepted: manager.addModelFolder(manager.urlToPath(selectedFolder.toString()))
        }
        FolderDialog
        {
            id: designsFolderDialog
            title: "Designs folder"
            onAccepted: manager.designsFolder = manager.urlToPath(selectedFolder.toString())
        }
        FileDialog
        {
            id: openscadDialog
            title: "Find openscad.exe"
            nameFilters: ["OpenSCAD (openscad.exe openscad.com)", "Programs (*.exe)"]
            onAccepted: manager.openscadPath = manager.urlToPath(selectedFile.toString())
        }

        // ---- chat ---------------------------------------------------------------------------------------------
        ColumnLayout
        {
            visible: !panel.showSettings
            Layout.fillWidth: true
            Layout.fillHeight: true
            spacing: UM.Theme.getSize("default_margin").height

            ListModel { id: chatModel }
            Connections
            {
                target: manager
                function onMessageAdded(kind, text, extra)
                {
                    chatModel.append({ "kind": kind, "body": text, "extra": extra, "expanded": false })
                    chatView.stickToEnd()
                }
                function onMessageChanged(row, role, value)
                {
                    if (row < 0 || row >= chatModel.count) return
                    chatModel.setProperty(row, role === "text" ? "body" : "extra", value)
                    chatView.stickToEnd()
                }
                function onChatCleared() { chatModel.clear() }
            }

            Rectangle
            {
                Layout.fillWidth: true
                Layout.fillHeight: true
                color: UM.Theme.getColor("detail_background")
                radius: UM.Theme.getSize("default_radius").width

                UM.Label
                {
                    anchors.fill: parent
                    anchors.margins: panel.margin
                    visible: chatModel.count === 0
                    wrapMode: Text.WordWrap
                    color: UM.Theme.getColor("text_inactive")
                    text: "Ask about the printer, the plate or the settings, ask Claude to change settings, "
                          + "open a model by name, design a part, or ask what a printer is doing.\n\n"
                          + "Examples:\n• Make this stronger: 5 walls and 40% gyroid infill, then slice it.\n"
                          + "• Design a wall hook for a 25 mm rail with two 4 mm screw holes."
                }

                ListView
                {
                    id: chatView
                    anchors.fill: parent
                    anchors.margins: UM.Theme.getSize("narrow_margin").width
                    clip: true
                    spacing: 0
                    model: chatModel
                    boundsBehavior: Flickable.StopAtBounds
                    ScrollBar.vertical: UM.ScrollBar { }
                    property bool atEnd: true
                    onMovementEnded: atEnd = atYEnd
                    function stickToEnd() { if (atEnd) Qt.callLater(positionViewAtEnd) }

                    delegate: Item
                    {
                        width: ListView.view.width - UM.Theme.getSize("default_margin").width
                        height: rowLoader.active ? rowLoader.height + UM.Theme.getSize("default_margin").height : 0
                        visible: rowLoader.active
                        Loader
                        {
                            id: rowLoader
                            width: parent.width
                            property var msg: model
                            property int row: index
                            active: model.kind !== "thinking" || manager.showThinking
                            sourceComponent: model.kind === "user" ? userMsg
                                           : model.kind === "assistant" ? assistantMsg
                                           : model.kind === "thinking" ? thinkingMsg
                                           : model.kind === "tool" ? toolMsg
                                           : model.kind === "image" ? imageMsg
                                           : model.kind === "approval" ? approvalMsg
                                           : statusMsg
                        }
                    }
                }
            }

            Component
            {
                id: userMsg
                Rectangle
                {
                    width: parent ? parent.width : 0
                    height: userText.implicitHeight + 2 * UM.Theme.getSize("default_margin").height
                    radius: UM.Theme.getSize("default_radius").width
                    color: UM.Theme.getColor("main_background")
                    border.width: UM.Theme.getSize("default_lining").width
                    border.color: UM.Theme.getColor("lining")
                    TextEdit
                    {
                        id: userText
                        anchors { left: parent.left; right: parent.right; verticalCenter: parent.verticalCenter
                                  margins: UM.Theme.getSize("default_margin").width }
                        readOnly: true; selectByMouse: true; wrapMode: TextEdit.Wrap
                        font: UM.Theme.getFont("default_bold"); color: UM.Theme.getColor("text")
                        selectionColor: UM.Theme.getColor("text_selection")
                        text: msg.body
                    }
                }
            }

            Component
            {
                id: assistantMsg
                TextEdit
                {
                    width: parent ? parent.width : 0
                    readOnly: true; selectByMouse: true; wrapMode: TextEdit.Wrap
                    textFormat: TextEdit.MarkdownText
                    font: UM.Theme.getFont("default"); color: UM.Theme.getColor("text")
                    selectionColor: UM.Theme.getColor("text_selection")
                    text: msg.body.length > 0 ? msg.body : "…"
                    onLinkActivated: function(link) { Qt.openUrlExternally(link) }
                }
            }

            Component
            {
                id: thinkingMsg
                Column
                {
                    width: parent ? parent.width : 0
                    spacing: UM.Theme.getSize("narrow_margin").height
                    property bool streaming: msg.extra === "streaming"
                    property bool open: msg.expanded || streaming
                    UM.Label
                    {
                        width: parent.width
                        elide: Text.ElideRight
                        color: UM.Theme.getColor("text_inactive")
                        font: UM.Theme.getFont("default_italic")
                        text: (open ? "▾ " : "▸ ") + (streaming ? "Thinking…" : "Thought")
                              + (!open && msg.body.length > 0 ? ": " + msg.body.split("\n")[0] : "")
                        MouseArea
                        {
                            anchors.fill: parent
                            cursorShape: Qt.PointingHandCursor
                            onClicked: chatModel.setProperty(row, "expanded", !msg.expanded)
                        }
                    }
                    TextEdit
                    {
                        visible: open && msg.body.length > 0
                        width: parent.width
                        leftPadding: UM.Theme.getSize("default_margin").width
                        readOnly: true; selectByMouse: true; wrapMode: TextEdit.Wrap
                        font: UM.Theme.getFont("default_italic"); color: UM.Theme.getColor("text_inactive")
                        selectionColor: UM.Theme.getColor("text_selection")
                        text: msg.body
                    }
                }
            }

            Component
            {
                id: toolMsg
                UM.Label
                {
                    width: parent ? parent.width : 0
                    elide: Text.ElideRight
                    color: msg.extra === "error" ? UM.Theme.getColor("error") : UM.Theme.getColor("text_inactive")
                    text: (msg.extra === "running" ? "⋯ " : msg.extra === "error" ? "✗ " : "✓ ") + msg.body
                    UM.ToolTip { visible: toolHover.containsMouse; text: msg.body }
                    MouseArea { id: toolHover; anchors.fill: parent; hoverEnabled: true; acceptedButtons: Qt.NoButton }
                }
            }

            Component
            {
                id: imageMsg
                Column
                {
                    width: parent ? parent.width : 0
                    spacing: UM.Theme.getSize("narrow_margin").height
                    Image
                    {
                        width: parent.width
                        height: status === Image.Ready ? width * implicitHeight / Math.max(1, implicitWidth) : 0
                        fillMode: Image.PreserveAspectFit
                        asynchronous: true
                        cache: false
                        source: msg.extra
                        MouseArea
                        {
                            anchors.fill: parent
                            cursorShape: Qt.PointingHandCursor
                            onClicked: manager.openUrl(msg.extra)
                        }
                    }
                    UM.Label
                    {
                        width: parent.width
                        elide: Text.ElideRight
                        color: UM.Theme.getColor("text_inactive")
                        text: msg.body + "  (click to open)"
                    }
                }
            }

            Component
            {
                id: approvalMsg
                Rectangle
                {
                    property var info: JSON.parse(msg.body)
                    property bool isRestart: info.kind === "restart"
                    width: parent ? parent.width : 0
                    height: approvalColumn.implicitHeight + 2 * UM.Theme.getSize("default_margin").height
                    radius: UM.Theme.getSize("default_radius").width
                    color: UM.Theme.getColor("main_background")
                    border.width: 2 * UM.Theme.getSize("default_lining").width
                    border.color: msg.extra === "pending" ? UM.Theme.getColor("primary") : UM.Theme.getColor("lining")

                    Column
                    {
                        id: approvalColumn
                        anchors { left: parent.left; right: parent.right; top: parent.top
                                  margins: UM.Theme.getSize("default_margin").width }
                        spacing: UM.Theme.getSize("narrow_margin").height

                        UM.Label { text: info.title || ""; font: UM.Theme.getFont("default_bold") }

                        // ---- restart request
                        UM.Label
                        {
                            visible: isRestart && (info.reason || "").length > 0
                            width: parent.width; wrapMode: Text.WordWrap
                            text: info.reason || ""
                        }
                        UM.Label
                        {
                            visible: isRestart
                            width: parent.width; wrapMode: Text.WordWrap
                            color: UM.Theme.getColor("text_inactive")
                            text: "Cura closes when Claude's reply ends and opens again by itself. Settings are kept"
                                  + ((info.files || []).length > 0
                                     ? "; these files are loaded again (positions re-arranged): " + info.files.join(", ")
                                     : "; the plate is empty, so nothing needs reloading") + "."
                        }

                        // ---- plugin install request
                        UM.Label
                        {
                            visible: !isRestart
                            width: parent.width; wrapMode: Text.WordWrap
                            text: "<b>" + (info.name || "") + "</b> " + (info.version || "") + " by " + (info.author || "")
                                  + (info.verified ? " (verified by UltiMaker)" : "")
                            textFormat: Text.StyledText
                        }
                        UM.Label
                        {
                            visible: !isRestart
                            width: parent.width; wrapMode: Text.WordWrap
                            color: UM.Theme.getColor("text_inactive")
                            text: (info.downloads || 0) + " downloads, updated " + (info.last_updated || "?")
                                  + (info.installed_version ? ". Installed now: " + info.installed_version : "")
                        }
                        UM.Label { visible: !isRestart; width: parent.width; wrapMode: Text.WordWrap; text: info.description || "" }
                        UM.Label
                        {
                            width: parent.width; wrapMode: Text.WordWrap
                            visible: !isRestart && (info.reason || "").length > 0
                            text: "Why: " + (info.reason || "")
                            font: UM.Theme.getFont("default_italic")
                        }
                        UM.Label
                        {
                            visible: !isRestart && (info.page || "").length > 0
                            text: "<a href=\"" + (info.page || "") + "\">Marketplace page</a>"
                            textFormat: Text.StyledText
                            onLinkActivated: function(link) { Qt.openUrlExternally(link) }
                        }
                        UM.Label
                        {
                            visible: !isRestart && (info.licence || "").length > 0
                            text: (licenceText.visible ? "▾ " : "▸ ") + "Licence"
                            MouseArea
                            {
                                anchors.fill: parent; cursorShape: Qt.PointingHandCursor
                                onClicked: licenceText.visible = !licenceText.visible
                            }
                        }
                        TextEdit
                        {
                            id: licenceText
                            visible: false
                            width: parent.width
                            readOnly: true; selectByMouse: true; wrapMode: TextEdit.Wrap
                            font: UM.Theme.getFont("small"); color: UM.Theme.getColor("text_inactive")
                            text: info.licence || ""
                        }

                        // ---- buttons and outcome
                        Row
                        {
                            visible: msg.extra === "pending"
                            spacing: UM.Theme.getSize("default_margin").width
                            Cura.PrimaryButton
                            {
                                text: isRestart ? "Restart now" : "Install"
                                onClicked: manager.answerApproval(row, true)
                            }
                            Cura.SecondaryButton
                            {
                                text: isRestart ? "Not now" : "Decline"
                                onClicked: manager.answerApproval(row, false)
                            }
                        }
                        UM.Label
                        {
                            visible: msg.extra !== "pending"
                            width: parent.width; wrapMode: Text.WordWrap
                            color: UM.Theme.getColor("text_inactive")
                            text: isRestart
                                  ? (msg.extra === "approved" ? "Restarting when Claude's reply ends."
                                     : msg.extra === "declined" ? "Not restarting now." : "No answer in time.")
                                  : (msg.extra === "approved" ? "You approved this. It loads after Cura restarts."
                                     : msg.extra === "declined" ? "You declined this." : "No answer in time; not installed.")
                        }
                        Cura.SecondaryButton
                        {
                            visible: !isRestart && msg.extra === "approved"
                            text: "Restart Cura now"
                            onClicked: { manager.restartCura(); enabled = false }
                        }
                    }
                }
            }

            Component
            {
                id: statusMsg
                UM.Label
                {
                    width: parent ? parent.width : 0
                    wrapMode: Text.WordWrap
                    color: msg.kind === "error" ? UM.Theme.getColor("error") : UM.Theme.getColor("text_inactive")
                    font: UM.Theme.getFont("small")
                    text: msg.body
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

                Cura.TextField
                {
                    id: promptField
                    Layout.fillWidth: true
                    placeholderText: manager.inConversation ? "Follow-up…" : "Ask Claude…"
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

            RowLayout
            {
                Layout.fillWidth: true
                spacing: UM.Theme.getSize("narrow_margin").width
                UM.Label { text: "Model"; color: UM.Theme.getColor("text_inactive") }
                Cura.ComboBox
                {
                    id: modelBox
                    Layout.preferredWidth: 140 * screenScaleFactor
                    height: UM.Theme.getSize("setting_control").height
                    model: manager.modelOptions
                    textRole: "label"
                    currentIndex: manager.modelIndex
                    enabled: !manager.busy
                    onActivated: function(index) { manager.modelIndex = index }
                }
                UM.Label
                {
                    Layout.fillWidth: true
                    elide: Text.ElideRight
                    color: UM.Theme.getColor("text_inactive")
                    font: UM.Theme.getFont("small")
                    text: manager.activeModel.length > 0 ? "Last reply: " + manager.activeModel : ""
                }
            }
        }
    }

    onVisibleChanged: if (visible) promptField.forceActiveFocus()
}
