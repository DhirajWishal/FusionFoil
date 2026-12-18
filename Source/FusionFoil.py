"""Autodesk Fusion entry points for the FusionFoil add-in and script."""

from pathlib import Path
import traceback

import adsk
import adsk.core as core
import adsk.fusion as fusion

from .airfoil.session import Session
from .airfoil.settings import read_json


_session = None


def run(context):
    global _session
    app = core.Application.get()
    manifest = read_json(Path(__file__).with_suffix(".manifest"))
    is_addin = manifest.get("type") == "addin"
    if not is_addin and not fusion.Sketch.cast(app.activeEditObject):
        app.userInterface.messageBox("Edit a sketch before running Airfoil.", "Airfoil")
        return
    try:
        _session = Session(is_addin)
        startup = isinstance(context, dict) and context.get("IsApplicationStartup", False)
        _session.start(startup)
    except Exception as error:
        app.log(traceback.format_exc())
        app.userInterface.messageBox(str(error), "Airfoil")
        stop(context)
        if not is_addin:
            adsk.terminate()


def stop(_context):
    global _session
    if _session:
        _session.stop()
        _session = None
