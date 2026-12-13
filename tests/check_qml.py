"""Parse the plugin's QML with the Qt version Cura 5.11 ships (6.6), to catch syntax errors before installing.

    uv run --python 3.12 --with "PyQt6==6.6.1" --with "PyQt6-Qt6==6.6.1" python tests/check_qml.py

"module Cura is not installed" is expected (Cura registers that module from Python at runtime); anything else
is a real error. Exit code 1 if any file has other errors.
"""
import glob
import os
import sys

from PyQt6.QtCore import QUrl
from PyQt6.QtGui import QGuiApplication
from PyQt6.QtQml import QQmlComponent, QQmlEngine

CURA = r"C:\Program Files\UltiMaker Cura 5.11.0"
app = QGuiApplication(sys.argv[:1])
engine = QQmlEngine()
engine.addImportPath(os.path.join(CURA, "UM", "Qt", "qml"))
bad = 0
for path in sorted(glob.glob(os.path.join(os.path.dirname(__file__), "..", "AIPrintAssistant", "*.qml"))):
    component = QQmlComponent(engine, QUrl.fromLocalFile(os.path.abspath(path)))
    errors = [e.toString() for e in component.errors() if 'module "Cura" is not installed' not in e.toString()]
    print(("FAIL " if errors else "ok   ") + os.path.basename(path))
    for e in errors:
        print("     " + e)
    bad += bool(errors)
sys.exit(1 if bad else 0)
