// AI Print Assistant: a panel docked inside Cura's main window, on the left or right edge, below the stage bar.
// The plugin parents it into the main window's content item; width and side are kept in Cura's preferences.
import QtQuick 2.15
import QtQuick.Controls 2.15
import QtQuick.Layouts 1.15

import UM 1.5 as UM
import Cura 1.0 as Cura

Rectangle
{
    id: panel
    objectName: "aiPrintAssistantPanel"

    property bool showSettings: false
    property bool dockRight: UM.Preferences.getValue("ai_print_assistant/dock_right")
    property int margin: UM.Theme.getSize("default_margin").width
    // Room for Cura's own controls: the tool bar on the left, the slice panel / object list at the bottom.
    property int leftReserve: UM.Theme.getSize("button").width + 3 * margin
    property int topReserve: UM.Theme.getSize("main_window_header").height + UM.Theme.getSize("stage_menu").height + margin
    property int bottomReserve: 3 * UM.Theme.getSize("action_button").height + 4 * UM.Theme.getSize("thick_margin").height

    visible: manager.panelVisible
    z: 5
    width: Math.max(300 * screenScaleFactor,
                    Math.min(Number(UM.Preferences.getValue("ai_print_assistant/width")) * screenScaleFactor,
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

    // Drop pictures anywhere on the panel to attach them.
    DropArea
    {
        anchors.fill: parent
        keys: ["text/uri-list"]
        onDropped: function(drop)
        {
            if (!drop.hasUrls) return
            for (var i = 0; i < drop.urls.length; i++) manager.addAttachment(drop.urls[i].toString())
            drop.acceptProposedAction()
        }
        Rectangle
        {
            anchors.fill: parent
            visible: parent.containsDrag
            color: "transparent"; radius: panel.radius
            border.width: 3; border.color: UM.Theme.getColor("primary")
            z: 100
        }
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
            UM.Preferences.setValue("ai_print_assistant/width", Math.max(300, Math.min(w, 1200)))
        }
    }
    Connections
    {
        target: UM.Preferences
        function onPreferenceChanged(preference)
        {
            if (preference === "ai_print_assistant/width")
                panel.width = Qt.binding(function() {
                    return Math.max(300 * screenScaleFactor,
                                    Math.min(Number(UM.Preferences.getValue("ai_print_assistant/width")) * screenScaleFactor,
                                             panel.parent ? panel.parent.width * 0.6 : 600)) })
            else if (preference === "ai_print_assistant/dock_right")
                panel.dockRight = UM.Preferences.getValue("ai_print_assistant/dock_right")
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
                text: "AI Print Assistant"
                font: UM.Theme.getFont("medium_bold")
            }
            Cura.TertiaryButton
            {
                text: panel.dockRight ? "◀ Dock left" : "Dock right ▶"
                onClicked: UM.Preferences.setValue("ai_print_assistant/dock_right", !panel.dockRight)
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


        // The chat and the settings share the space below the header: one StackLayout shows one of them (two
        // fillHeight items switched with `visible` made Qt 6.6 report a layout polish loop).
        StackLayout
        {
            Layout.fillWidth: true
            Layout.fillHeight: true
            currentIndex: panel.showSettings ? 0 : 1

        // ---- settings ----------------------------------------------------------------------------------------
        ScrollView
        {
            Layout.fillWidth: true
            Layout.fillHeight: true
            clip: true
            contentWidth: availableWidth

            ColumnLayout
            {
                width: parent.width
                spacing: UM.Theme.getSize("default_margin").height

                UM.Label { text: "Claude Code"; font: UM.Theme.getFont("default_bold") }
                RowLayout
                {
                    Layout.fillWidth: true
                    UM.Label
                    {
                        Layout.fillWidth: true
                        wrapMode: Text.WordWrap
                        text: manager.setupChecking ? "Checking…" : manager.setupSummary
                        color: manager.setupProblemShown ? UM.Theme.getColor("error") : UM.Theme.getColor("text")
                    }
                    Cura.SecondaryButton { text: "Check again"; enabled: !manager.setupChecking; onClicked: manager.checkSetup() }
                }
                UM.Label
                {
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    text: manager.compatSummary
                    color: manager.compatProblems ? UM.Theme.getColor("error") : UM.Theme.getColor("text_inactive")
                }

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
                        onClicked: manager.browseModelFolder()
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
                    Cura.SecondaryButton { text: "Browse…"; onClicked: manager.browseDesignsFolder() }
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

                UM.Label { text: "Notes for Claude"; font: UM.Theme.getFont("default_bold") }
                UM.Label
                {
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    text: "Anything Claude should know about your setup: your printers and nozzles, materials you use, how you like parts designed. Kept in your Cura preferences; used from the next prompt."
                    color: UM.Theme.getColor("text_inactive")
                }
                Rectangle
                {
                    Layout.fillWidth: true
                    Layout.preferredHeight: 110 * screenScaleFactor
                    color: UM.Theme.getColor("setting_control")
                    border.color: notesField.activeFocus ? UM.Theme.getColor("text_field_border_active")
                                                         : UM.Theme.getColor("setting_control_border")
                    border.width: UM.Theme.getSize("default_lining").width
                    radius: UM.Theme.getSize("setting_control_radius").width
                    ScrollView
                    {
                        anchors.fill: parent
                        clip: true
                        TextArea
                        {
                            id: notesField
                            text: manager.userNotes
                            placeholderText: "e.g. My Prusa MK4 has a 0.6 mm nozzle; I mostly print PETG."
                            placeholderTextColor: UM.Theme.getColor("text_inactive")
                            wrapMode: TextEdit.Wrap
                            selectByMouse: true
                            font: UM.Theme.getFont("default")
                            color: UM.Theme.getColor("setting_control_text")
                            selectionColor: UM.Theme.getColor("text_selection")
                            background: null
                            onActiveFocusChanged: if (!activeFocus && text !== manager.userNotes) manager.userNotes = text
                        }
                    }
                }

                UM.Label { text: "Spending"; font: UM.Theme.getFont("default_bold") }
                UM.Label
                {
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    text: "Stop sending prompts once a conversation or the day reaches this estimated cost, in US dollars. Leave empty for no limit. Claude Code also stops a reply that goes over, after its current step, so a reply can end a little above the limit. A conversation's first reply costs the most."
                    color: UM.Theme.getColor("text_inactive")
                }
                GridLayout
                {
                    columns: 2
                    columnSpacing: UM.Theme.getSize("default_margin").width
                    UM.Label { text: "Per conversation ($)" }
                    Cura.TextField
                    {
                        Layout.preferredWidth: 90 * screenScaleFactor
                        text: manager.limitConversation
                        placeholderText: "no limit"
                        validator: RegularExpressionValidator { regularExpression: /^\d{0,4}([.,]\d{0,2})?$/ }
                        onEditingFinished: manager.limitConversation = text
                    }
                    UM.Label { text: "Per day ($)" }
                    Cura.TextField
                    {
                        Layout.preferredWidth: 90 * screenScaleFactor
                        text: manager.limitDay
                        placeholderText: "no limit"
                        validator: RegularExpressionValidator { regularExpression: /^\d{0,4}([.,]\d{0,2})?$/ }
                        onEditingFinished: manager.limitDay = text
                    }
                }
                UM.Label
                {
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    text: manager.spendingSummary
                    color: UM.Theme.getColor("text_inactive")
                    font: UM.Theme.getFont("small")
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

                UM.Label { text: "Other AI apps (MCP)"; font: UM.Theme.getFont("default_bold") }
                UM.CheckBox
                {
                    text: "Let other AI apps on this computer use these Cura tools"
                    checked: manager.mcpEnabled
                    onClicked: manager.mcpEnabled = checked
                }
                UM.Label
                {
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    text: "For Claude Desktop, Cursor, VS Code or Claude Code in a terminal. Only apps on this computer that have the token can connect. Their tool calls show in this chat, and printing, G-code changes and plugin installs still wait for your click here. Undo this reply doesn't cover them."
                    color: UM.Theme.getColor("text_inactive")
                }
                RowLayout
                {
                    visible: manager.mcpEnabled
                    spacing: UM.Theme.getSize("default_margin").width
                    UM.Label { text: "Port" }
                    Cura.TextField
                    {
                        Layout.preferredWidth: 80 * screenScaleFactor
                        text: manager.mcpPort
                        validator: RegularExpressionValidator { regularExpression: /^\d{4,5}$/ }
                        onEditingFinished: if (text !== manager.mcpPort) manager.mcpPort = text
                    }
                    Cura.SecondaryButton { text: "New token"; onClicked: manager.newMcpToken() }
                }
                UM.Label
                {
                    visible: manager.mcpEnabled
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    text: manager.mcpStatus
                    color: manager.mcpRunning ? UM.Theme.getColor("text") : UM.Theme.getColor("error")
                }
                Repeater
                {
                    model: manager.mcpRunning ? manager.mcpApps : []
                    delegate: RowLayout
                    {
                        Layout.fillWidth: true
                        spacing: UM.Theme.getSize("default_margin").width
                        UM.Label
                        {
                            Layout.fillWidth: true
                            wrapMode: Text.WordWrap
                            text: "<b>" + modelData.label + "</b>: " + modelData.where
                        }
                        Cura.SecondaryButton { text: "Copy setup"; onClicked: manager.copyMcpSetup(modelData.key) }
                    }
                }
                UM.Label
                {
                    visible: manager.mcpRunning
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    font: UM.Theme.getFont("small")
                    color: UM.Theme.getColor("text_inactive")
                    text: "The copied setup contains the token: keep it private. New token disconnects every app until you copy the setup again."
                }

                UM.Label { text: "Self-test"; font: UM.Theme.getFont("default_bold") }
                UM.Label
                {
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    color: UM.Theme.getColor("text_inactive")
                    text: "Runs every tool once: adds a small test part and a support blocker to the plate, rotates, slices, "
                          + "changes a setting and undoes it, then removes everything it added. Your models and settings stay as they are."
                }
                UM.CheckBox { id: selfTestClaude; text: "Include a quick Claude test (Haiku, a few tokens)"; checked: true }
                Cura.SecondaryButton
                {
                    text: manager.selfTestRunning ? "Testing…" : "Run self-test"
                    enabled: !manager.selfTestRunning && !manager.busy
                    onClicked: manager.runSelfTest(selfTestClaude.checked)
                }
                TextEdit
                {
                    Layout.fillWidth: true
                    visible: manager.selfTestReport.length > 0
                    readOnly: true; selectByMouse: true; wrapMode: TextEdit.Wrap
                    font: UM.Theme.getFont("small"); color: UM.Theme.getColor("text")
                    selectionColor: UM.Theme.getColor("text_selection")
                    text: manager.selfTestReport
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
                    Cura.SecondaryButton { text: "Browse…"; onClicked: manager.browseOpenscad() }
                    Cura.SecondaryButton { text: "Find"; onClicked: manager.detectOpenscad() }
                }
                UM.Label
                {
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    text: manager.openscadStatus
                    color: UM.Theme.getColor("text_inactive")
                }
                UM.Label
                {
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    visible: manager.openscadInstallStatus.length > 0
                    text: manager.openscadInstallStatus
                    color: UM.Theme.getColor("text_inactive")
                }
                Cura.SecondaryButton
                {
                    visible: manager.openscadInstallerAvailable && (!manager.openscadInstalled || manager.openscadInstalling)
                    enabled: !manager.openscadInstalling
                    text: manager.openscadInstalling ? "Installing…" : "Install OpenSCAD " + manager.openscadPortableVersion
                    tooltip: "Downloads the portable OpenSCAD from openscad.org, checks its checksum and unpacks it into the plugin's own folder (no administrator rights needed)"
                    onClicked: manager.installOpenscad()
                }
                UM.Label
                {
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    text: manager.bosl2Status
                    color: UM.Theme.getColor("text_inactive")
                }
                Cura.SecondaryButton
                {
                    visible: !manager.bosl2Installed || manager.bosl2Installing
                    enabled: !manager.bosl2Installing && manager.openscadPath.length > 0
                    text: manager.bosl2Installing ? "Installing…" : "Install BOSL2"
                    tooltip: "Downloads the latest BOSL2 release from GitHub into OpenSCAD's library folder"
                    onClicked: manager.installBosl2()
                }
            }
        }

        // ---- chat ---------------------------------------------------------------------------------------------
        ColumnLayout
        {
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

            // First-run check: what to do when Claude Code is missing or signed out
            Rectangle
            {
                visible: manager.setupProblemShown
                Layout.fillWidth: true
                Layout.preferredHeight: setupColumn.implicitHeight + 2 * panel.margin
                color: UM.Theme.getColor("detail_background")
                border.color: UM.Theme.getColor("warning")
                border.width: UM.Theme.getSize("default_lining").width
                radius: UM.Theme.getSize("default_radius").width
                ColumnLayout
                {
                    id: setupColumn
                    anchors.fill: parent
                    anchors.margins: panel.margin
                    spacing: UM.Theme.getSize("narrow_margin").height
                    UM.Label { text: "Set up Claude Code"; font: UM.Theme.getFont("default_bold") }
                    UM.Label { Layout.fillWidth: true; wrapMode: Text.WordWrap; text: manager.setupProblem }
                    Rectangle
                    {
                        visible: manager.setupCommand.length > 0
                        Layout.fillWidth: true
                        Layout.preferredHeight: commandText.implicitHeight + 2 * UM.Theme.getSize("narrow_margin").height
                        color: UM.Theme.getColor("main_background")
                        radius: UM.Theme.getSize("default_radius").width
                        TextEdit
                        {
                            id: commandText
                            anchors.fill: parent
                            anchors.margins: UM.Theme.getSize("narrow_margin").width
                            text: manager.setupCommand
                            readOnly: true
                            selectByMouse: true
                            wrapMode: TextEdit.WrapAnywhere
                            font.family: "Consolas"
                            font.pixelSize: UM.Theme.getFont("default").pixelSize
                            color: UM.Theme.getColor("text")
                        }
                    }
                    RowLayout
                    {
                        spacing: UM.Theme.getSize("narrow_margin").width
                        Cura.SecondaryButton
                        {
                            text: "Copy commands"
                            visible: manager.setupCommand.length > 0
                            onClicked: manager.copyText(manager.setupCommand)
                        }
                        Cura.SecondaryButton
                        {
                            text: manager.setupChecking ? "Checking…" : "Check again"
                            enabled: !manager.setupChecking
                            onClicked: manager.checkSetup()
                        }
                        Cura.TertiaryButton { text: "Setup guide"; onClicked: Qt.openUrlExternally("https://code.claude.com/docs/en/setup") }
                    }
                }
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
                                           : model.kind === "design" ? designMsg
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
                        text: (msg ? msg.body : "")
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
                    text: (msg ? msg.body : "").length > 0 ? (msg ? msg.body : "") : "…"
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
                    property bool streaming: (msg ? msg.extra : "") === "streaming"
                    property bool open: (msg ? msg.expanded : false) || streaming
                    UM.Label
                    {
                        width: parent.width
                        elide: Text.ElideRight
                        color: UM.Theme.getColor("text_inactive")
                        font: UM.Theme.getFont("default_italic")
                        text: (open ? "▾ " : "▸ ") + (streaming ? "Thinking…" : "Thought")
                              + (!open && (msg ? msg.body : "").length > 0 ? ": " + (msg ? msg.body : "").split("\n")[0] : "")
                        MouseArea
                        {
                            anchors.fill: parent
                            cursorShape: Qt.PointingHandCursor
                            onClicked: chatModel.setProperty(row, "expanded", !(msg ? msg.expanded : false))
                        }
                    }
                    TextEdit
                    {
                        visible: open && (msg ? msg.body : "").length > 0
                        width: parent.width
                        leftPadding: UM.Theme.getSize("default_margin").width
                        readOnly: true; selectByMouse: true; wrapMode: TextEdit.Wrap
                        font: UM.Theme.getFont("default_italic"); color: UM.Theme.getColor("text_inactive")
                        selectionColor: UM.Theme.getColor("text_selection")
                        text: (msg ? msg.body : "")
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
                    color: (msg ? msg.extra : "") === "error" ? UM.Theme.getColor("error") : UM.Theme.getColor("text_inactive")
                    text: ((msg ? msg.extra : "") === "running" ? "⋯ " : (msg ? msg.extra : "") === "error" ? "✗ " : "✓ ") + (msg ? msg.body : "")
                    UM.ToolTip { visible: toolHover.containsMouse; text: (msg ? msg.body : "") }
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
                        source: (msg ? msg.extra : "")
                        MouseArea
                        {
                            anchors.fill: parent
                            cursorShape: Qt.PointingHandCursor
                            onClicked: manager.openUrl((msg ? msg.extra : ""))
                        }
                    }
                    UM.Label
                    {
                        width: parent.width
                        elide: Text.ElideRight
                        color: UM.Theme.getColor("text_inactive")
                        text: (msg ? msg.body : "") + "  (click to open)"
                    }
                }
            }

            Component
            {
                id: approvalMsg
                Rectangle
                {
                    property var info: JSON.parse((msg && (msg ? msg.body : "")) || "{}")
                    width: parent ? parent.width : 0
                    height: approvalColumn.implicitHeight + 2 * UM.Theme.getSize("default_margin").height
                    radius: UM.Theme.getSize("default_radius").width
                    color: UM.Theme.getColor("main_background")
                    border.width: 2 * UM.Theme.getSize("default_lining").width
                    border.color: (msg ? msg.extra : "") === "pending" ? UM.Theme.getColor("primary") : UM.Theme.getColor("lining")

                    Column
                    {
                        id: approvalColumn
                        anchors { left: parent.left; right: parent.right; top: parent.top
                                  margins: UM.Theme.getSize("default_margin").width }
                        spacing: UM.Theme.getSize("narrow_margin").height

                        UM.Label { width: parent.width; wrapMode: Text.WordWrap; text: info.title || ""; font: UM.Theme.getFont("default_bold") }
                        Repeater
                        {
                            model: info.lines || []
                            UM.Label { width: approvalColumn.width; wrapMode: Text.WordWrap; textFormat: Text.StyledText; text: modelData }
                        }
                        UM.Label
                        {
                            visible: (info.link || "").length > 0
                            text: "<a href=\"" + (info.link || "") + "\">" + (info.link_label || "Open page") + "</a>"
                            textFormat: Text.StyledText
                            onLinkActivated: function(link) { Qt.openUrlExternally(link) }
                        }
                        UM.Label
                        {
                            id: detailToggle
                            property bool open: info.detail_open === true
                            visible: (info.detail || "").length > 0
                            text: (open ? "▾ " : "▸ ") + (info.detail_label || "Details")
                            MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: detailToggle.open = !detailToggle.open }
                        }
                        Rectangle
                        {
                            visible: detailToggle.visible && detailToggle.open
                            width: parent.width
                            height: Math.min(detailText.implicitHeight + 8, 260 * screenScaleFactor)
                            color: UM.Theme.getColor("detail_background")
                            radius: 3
                            Flickable
                            {
                                anchors.fill: parent; anchors.margins: 4
                                clip: true
                                contentHeight: detailText.implicitHeight
                                ScrollBar.vertical: UM.ScrollBar { }
                                TextEdit
                                {
                                    id: detailText
                                    width: parent.width
                                    readOnly: true; selectByMouse: true; wrapMode: TextEdit.Wrap
                                    font.family: "Consolas"; font.pixelSize: UM.Theme.getFont("small").pixelSize
                                    color: UM.Theme.getColor("text")
                                    text: info.detail || ""
                                }
                            }
                        }
                        Row
                        {
                            visible: (msg ? msg.extra : "") === "pending"
                            spacing: UM.Theme.getSize("default_margin").width
                            Cura.PrimaryButton { text: info.accept || "Approve"; onClicked: manager.answerApproval(row, true) }
                            Cura.SecondaryButton { text: info.decline || "Decline"; onClicked: manager.answerApproval(row, false) }
                        }
                        UM.Label
                        {
                            visible: (msg ? msg.extra : "") !== "pending"
                            width: parent.width; wrapMode: Text.WordWrap
                            color: UM.Theme.getColor("text_inactive")
                            text: (msg ? msg.extra : "") === "approved" ? (info.approved || "Approved.")
                                : (msg ? msg.extra : "") === "declined" ? (info.declined || "Declined.") : "No answer in time."
                        }
                        Cura.SecondaryButton
                        {
                            visible: info.after_approve === "restart" && (msg ? msg.extra : "") === "approved"
                            text: "Restart Cura now"
                            onClicked: { manager.restartCura(); enabled = false }
                        }
                    }
                }
            }

            Component
            {
                id: designMsg
                Column
                {
                    id: designColumn
                    property var info: JSON.parse((msg && (msg ? msg.extra : "")) || "{}")
                    property bool building: info.state === "building"
                    width: parent ? parent.width : 0
                    spacing: UM.Theme.getSize("narrow_margin").height

                    function values()
                    {
                        var v = {}
                        for (var i = 0; i < sliders.count; i++)
                        {
                            var item = sliders.itemAt(i)
                            v[item.paramName] = item.paramValue
                        }
                        return v
                    }

                    Image
                    {
                        width: parent.width
                        height: status === Image.Ready ? width * implicitHeight / Math.max(1, implicitWidth) : 0
                        fillMode: Image.PreserveAspectFit
                        asynchronous: true; cache: false
                        source: info.image || ""
                        opacity: designColumn.building ? 0.4 : 1.0
                        MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: if (info.image) manager.openUrl(info.image) }
                    }
                    UM.Label
                    {
                        width: parent.width; elide: Text.ElideRight
                        color: info.state === "error" ? UM.Theme.getColor("error") : UM.Theme.getColor("text_inactive")
                        text: designColumn.building ? "Rebuilding " + info.name + "…"
                              : info.state === "error" ? "Rebuild failed: " + (info.note || "")
                              : (msg ? msg.body : "") + (info.note ? " · " + info.note : "")
                    }
                    Repeater
                    {
                        id: sliders
                        model: info.params || []
                        RowLayout
                        {
                            property string paramName: modelData.name
                            property real paramValue: slider.value
                            width: designColumn.width
                            UM.Label
                            {
                                Layout.preferredWidth: designColumn.width * 0.35
                                elide: Text.ElideRight
                                text: modelData.label
                                UM.ToolTip { visible: labelHover.containsMouse; text: modelData.label + " (" + modelData.name + ")" }
                                MouseArea { id: labelHover; anchors.fill: parent; hoverEnabled: true; acceptedButtons: Qt.NoButton }
                            }
                            Slider
                            {
                                id: slider
                                Layout.fillWidth: true
                                from: modelData.min; to: modelData.max; stepSize: modelData.step
                                value: modelData.value
                                snapMode: Slider.SnapAlways
                                enabled: !manager.busy && !designColumn.building
                                onPressedChanged: if (!pressed && value !== modelData.value) manager.rebuildDesign(row, JSON.stringify(designColumn.values()))
                            }
                            UM.Label
                            {
                                Layout.preferredWidth: 48 * screenScaleFactor
                                horizontalAlignment: Text.AlignRight
                                text: Number(slider.value.toFixed(modelData.step < 1 ? 2 : 0)).toString()
                            }
                        }
                    }
                    UM.Label
                    {
                        visible: (info.params || []).length > 0
                        width: parent.width; wrapMode: Text.WordWrap
                        font: UM.Theme.getFont("small"); color: UM.Theme.getColor("text_inactive")
                        text: manager.busy ? "Sliders work when Claude isn't busy." : "Drag a slider and let go to rebuild (no Claude needed)."
                    }
                }
            }

            Component
            {
                id: statusMsg
                Column
                {
                    width: parent ? parent.width : 0
                    property string extra: msg ? msg.extra : ""
                    UM.Label
                    {
                        width: parent.width
                        wrapMode: Text.WordWrap
                        color: (msg ? msg.kind : "") === "error" ? UM.Theme.getColor("error") : UM.Theme.getColor("text_inactive")
                        font: UM.Theme.getFont("small")
                        text: msg ? msg.body : ""
                    }
                    UM.Label
                    {
                        visible: parent.extra.indexOf("snap:") === 0 || parent.extra === "undone"
                        font: UM.Theme.getFont("small")
                        textFormat: Text.StyledText
                        linkColor: manager.busy ? UM.Theme.getColor("text_inactive") : UM.Theme.getColor("text_link")
                        text: parent.extra === "undone" ? "↶ undone"
                              : "<a href=\"undo\">↶ Undo this reply</a>"
                        onLinkActivated: function(link)
                        {
                            if (!manager.busy && parent.extra.indexOf("snap:") === 0)
                                manager.undoReply(row, parseInt(parent.extra.substring(5)))
                        }
                        UM.ToolTip
                        {
                            visible: undoHover.containsMouse && parent.extra.indexOf("snap:") === 0
                            text: "Put the plate and settings back as they were before this prompt. Changes from later replies are undone too."
                        }
                        MouseArea { id: undoHover; anchors.fill: parent; hoverEnabled: true; acceptedButtons: Qt.NoButton; cursorShape: Qt.PointingHandCursor }
                    }
                }
            }

            UM.Label
            {
                Layout.fillWidth: true
                visible: manager.busy
                text: "Claude is working…"
                color: UM.Theme.getColor("text_inactive")
            }

            Flow
            {
                Layout.fillWidth: true
                visible: manager.attachments.length > 0
                spacing: UM.Theme.getSize("narrow_margin").width
                Repeater
                {
                    model: manager.attachments
                    Rectangle
                    {
                        width: chipRow.implicitWidth + 12; height: chipRow.implicitHeight + 6
                        radius: height / 2
                        color: UM.Theme.getColor("detail_background")
                        border.width: 1; border.color: UM.Theme.getColor("lining")
                        Row
                        {
                            id: chipRow
                            anchors.centerIn: parent
                            spacing: 4
                            UM.Label { text: "🖼 " + modelData; font: UM.Theme.getFont("small") }
                            UM.Label
                            {
                                text: "✕"; font: UM.Theme.getFont("small")
                                MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: manager.removeAttachment(index) }
                            }
                        }
                    }
                }
            }

            RowLayout
            {
                Layout.fillWidth: true
                spacing: UM.Theme.getSize("narrow_margin").width

                Rectangle
                {
                    Layout.fillWidth: true
                    Layout.preferredHeight: Math.min(Math.max(promptField.implicitHeight, UM.Theme.getSize("setting_control").height),
                                                     6 * UM.Theme.getSize("setting_control").height)
                    color: UM.Theme.getColor("setting_control")
                    border.width: UM.Theme.getSize("default_lining").width
                    border.color: promptField.activeFocus ? UM.Theme.getColor("text_field_border_active")
                                                          : UM.Theme.getColor("setting_control_border")
                    radius: UM.Theme.getSize("setting_control_radius").width

                    ScrollView
                    {
                        anchors.fill: parent
                        clip: true
                        TextArea
                        {
                            id: promptField
                            property string placeholderTextValue: manager.inConversation ? "Follow-up… (Shift+Enter for a new line)"
                                                                                       : "Ask Claude… (Shift+Enter for a new line)"
                            placeholderText: placeholderTextValue
                            placeholderTextColor: UM.Theme.getColor("text_inactive")
                            wrapMode: TextEdit.Wrap
                            selectByMouse: true
                            enabled: !manager.busy
                            font: UM.Theme.getFont("default")
                            color: UM.Theme.getColor("setting_control_text")
                            selectionColor: UM.Theme.getColor("text_selection")
                            background: null
                            Keys.onReturnPressed: function(event)
                            {
                                if (event.modifiers & Qt.ShiftModifier) { event.accepted = false; return }
                                event.accepted = true
                                sendButton.clicked()
                            }
                            Keys.onEnterPressed: function(event)
                            {
                                if (event.modifiers & Qt.ShiftModifier) { event.accepted = false; return }
                                event.accepted = true
                                sendButton.clicked()
                            }
                            Keys.onEscapePressed: focus = false
                        }
                    }
                }
                Cura.SecondaryButton
                {
                    text: "📎"
                    enabled: !manager.busy
                    tooltip: "Attach pictures (or drag them onto this panel)"
                    onClicked: manager.browsePictures()
                }
                Cura.PrimaryButton
                {
                    id: sendButton
                    text: "Send"
                    enabled: !manager.busy && promptField.text.trim().length > 0
                    onClicked: { if (manager.send(promptField.text)) promptField.text = ""; promptField.forceActiveFocus() }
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
                // Follow print progress: the Preview slider tracks the active printer's current layer
                Layout.fillWidth: true
                spacing: UM.Theme.getSize("narrow_margin").width
                Cura.SecondaryButton
                {
                    text: manager.following ? "Stop following" : "Follow print"
                    onClicked: manager.toggleFollow()
                }
                UM.Label
                {
                    Layout.fillWidth: true
                    elide: Text.ElideRight
                    color: UM.Theme.getColor("text_inactive")
                    font: UM.Theme.getFont("small")
                    text: manager.followStatus.length > 0 ? manager.followStatus
                          : "Show the printer's current layer in Preview"
                    MouseArea { id: followHover; anchors.fill: parent; hoverEnabled: true; acceptedButtons: Qt.NoButton }
                    UM.ToolTip
                    {
                        visible: followHover.containsMouse && parent.truncated
                        text: parent.text
                    }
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
                UM.Label { text: "Effort"; color: UM.Theme.getColor("text_inactive") }
                Cura.ComboBox
                {
                    Layout.preferredWidth: 110 * screenScaleFactor
                    height: UM.Theme.getSize("setting_control").height
                    model: manager.effortOptions
                    textRole: "label"
                    currentIndex: manager.effortIndex
                    enabled: !manager.busy
                    onActivated: function(index) { manager.effortIndex = index }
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
    }

    onVisibleChanged: if (visible) promptField.forceActiveFocus()
}
