// "Claude" toggle button, placed by Cura next to the Slice button (the "saveButton" area for plugins).
import QtQuick 2.15
import UM 1.5 as UM
import Cura 1.0 as Cura

Item
{
    Cura.SecondaryButton
    {
        objectName: "claudeAssistantButton"
        height: UM.Theme.getSize("action_button").height
        text: "Claude"
        tooltip: manager.panelVisible ? "Hide the Claude panel" : "Show the Claude panel"
        onClicked: manager.panelVisible = !manager.panelVisible
    }
}
