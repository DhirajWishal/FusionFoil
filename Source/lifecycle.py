"""Manage the FusionFoil add-in or script session."""

import traceback

import adsk
import adsk.core as core
import adsk.fusion as fusion

from .airfoil.session import Session
from .airfoil.settings import read_json


_session = None


def run(context, *, manifest_path):
    global _session
    app = core.Application.get()
    manifest = read_json(manifest_path)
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
