"""Checks, once Cura's window exists, that the parts of Cura this plugin relies on are there, so a different Cura
version turns a feature off with a plain explanation instead of failing in the middle of a reply.

Some features use Cura's private internals (names starting with "_"), which can change between Cura versions:
the Post Processing plugin's script lists, the slicing backend's state, the layer view. Each check below names the
feature, the tools it turns off when it fails, and whether the feature can't work without it ("off") or only loses
a refinement ("degraded").

run() is called on Cura's main thread. call_tool() in cura_tools refuses a turned-off tool with its reason, the
Follow print button says why it can't start, Settings lists the problems, and Claude is told in its instructions.
"""
from typing import Any, Callable, Dict, List

from cura.CuraApplication import CuraApplication

# feature -> message, filled by run()
problems: Dict[str, str] = {}
# tool name -> message, for tools of features that are off
disabled_tools: Dict[str, str] = {}
FOLLOW = "follow_print"  # the Follow print button (not a tool)


def _need(obj: Any, names: List[str], what: str) -> None:
    missing = [n for n in names if not hasattr(obj, n)]
    if missing:
        raise AssertionError(f"{what} has no {', '.join(missing)}")


def _post_processing() -> None:
    from UM.PluginRegistry import PluginRegistry
    pp = PluginRegistry.getInstance().getPluginObject("PostProcessingPlugin")
    _need(pp, ["_script_list", "_loaded_scripts", "_script_labels", "loadAllScripts", "addScriptToList",
               "removeScriptByIndex", "writeScriptsToStack", "scriptListChanged", "selectedIndexChanged"],
          "Cura's Post Processing plugin")
    if not isinstance(pp._script_list, list) or not isinstance(pp._loaded_scripts, dict):
        raise AssertionError("Cura's Post Processing plugin keeps its scripts differently")


def _layer_view() -> None:
    controller = CuraApplication.getInstance().getController()
    view = controller.getView("SimulationView")
    if view is None:
        raise AssertionError("Cura has no layer view (SimulationView)")
    _need(view, ["setLayer", "setMinimumLayer", "getMaxLayers", "getCurrentLayer", "getMinimumLayer", "isBusy"],
          "Cura's layer view")
    if controller.getStage("PreviewStage") is None:
        raise AssertionError("Cura has no Preview stage")


def _slice_wait() -> None:
    backend = CuraApplication.getInstance().getBackend()
    if not isinstance(getattr(backend, "_slicing", None), bool) or not hasattr(backend, "_backend_state"):
        raise AssertionError("the slicing backend's state isn't readable, so a slice asked for while Cura is "
                             "already slicing may report too early")


def _write_hooks() -> None:
    manager = CuraApplication.getInstance().getOutputDeviceManager()
    if not hasattr(getattr(manager, "writeStarted", None), "emit"):
        raise AssertionError("Cura's file-write signal is missing, so files sent to a printer won't get Post "
                             "Processing, Arc Welder or Klipper Settings changes")


def _restart() -> None:
    _need(CuraApplication.getInstance(), ["checkAndExitApplication"], "Cura")


def _plugin_install() -> None:
    _need(CuraApplication.getInstance().getPackageManager(), ["installPackage", "getPackageLicense"],
          "Cura's package manager")


# (feature, check, "off" or "degraded", tools turned off when "off", what the user loses)
CHECKS: List[tuple] = [
    ("post_processing", _post_processing, "off", ["get_post_processing", "set_post_processing"],
     "Post Processing tools"),
    ("layer_view", _layer_view, "off", ["show_layer", FOLLOW], "showing layers in Preview and Follow print"),
    ("slice_wait", _slice_wait, "degraded", [], "waiting for an automatic slice that's already running"),
    ("write_hooks", _write_hooks, "degraded", [], "plugins' G-code changes on files sent to a printer"),
    ("restart", _restart, "off", ["restart_cura"], "restarting Cura from the chat"),
    ("plugin_install", _plugin_install, "off", ["install_plugin"], "installing Marketplace plugins from the chat"),
]


def run(log: Callable[[str], None] = lambda _m: None) -> Dict[str, str]:
    """Main thread. Returns {feature: problem}; also fills disabled_tools."""
    problems.clear()
    disabled_tools.clear()
    for feature, check, severity, tools, label in CHECKS:
        try:
            check()
        except Exception as e:
            reason = str(e) or type(e).__name__
            message = (f"{label[0].upper() + label[1:]} {'are' if label.endswith('s') else 'is'} turned off: "
                       f"{reason} (this Cura version differs from the ones the plugin was made for)"
                       if severity == "off" else f"Limited in this Cura version: {reason}")
            problems[feature] = message
            if severity == "off":
                for tool in tools:
                    disabled_tools[tool] = message
            log(message)
    return dict(problems)


def summary() -> str:
    if not problems:
        return "Everything the assistant uses is available in this Cura version."
    return " ".join(problems.values())
