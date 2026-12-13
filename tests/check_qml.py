"""Parse the plugin's QML with the Qt version Cura 5.11 ships (6.6), to catch syntax errors before installing.

    uv run --python 3.12 --with "PyQt6==6.6.1" --with "PyQt6-Qt6==6.6.1" python tests/check_qml.py

"module Cura is not installed" is expected (Cura registers that module from Python at runtime). Without a Cura
install (e.g. on GitHub), "module UM is not installed" is expected too; syntax errors are still caught. Anything
else is a real error. Exit code 1 if any file has other errors. Set QT_QPA_PLATFORM=offscreen on a server.
"""
import glob
import os
import sys

from PyQt6.QtCore import QUrl
from PyQt6.QtGui import QGuiApplication
from PyQt6.QtQml import QQmlComponent, QQmlEngine

CURA = os.environ.get("CURA_DIR", r"C:\Program Files\UltiMaker Cura 5.11.0")
UM_QML = os.path.join(CURA, "UM", "Qt", "qml")
EXPECTED = ['module "Cura" is not installed'] + ([] if os.path.isdir(UM_QML) else ['module "UM" is not installed'])
app = QGuiApplication(sys.argv[:1])
engine = QQmlEngine()
engine.addImportPath(UM_QML)
if not os.path.isdir(UM_QML):
    print("(no Cura install found: checking QML syntax without Cura's UM module)")
bad = 0
for path in sorted(glob.glob(os.path.join(os.path.dirname(__file__), "..", "AIPrintAssistant", "*.qml"))):
    component = QQmlComponent(engine, QUrl.fromLocalFile(os.path.abspath(path)))
    errors = [e.toString() for e in component.errors() if not any(x in e.toString() for x in EXPECTED)]
    print(("FAIL " if errors else "ok   ") + os.path.basename(path))
    for e in errors:
        print("     " + e)
    bad += bool(errors)
sys.exit(1 if bad else 0)
