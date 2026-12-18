"""Register Fusion commands and refresh tracked airfoils when Fusion is idle."""

from dataclasses import dataclass, field
import json
from pathlib import Path
import threading
import traceback

import adsk
import adsk.core as core
import adsk.fusion as fusion

from . import AirfoilError
from .dialog import AirfoilDialog
from .fusion_utils import listen, native
from .settings import (
    ATTRIBUTE, GROUP, anchor_from_token, input_signature, resolve_settings, save_airfoil,
)
from .sketch import fit_points, outline, outline_matches, trailing_edge_matches, update_spline


COMMAND_ID = "FusionFoil_Edit"
COMMAND_RESOURCES = Path(__file__).resolve().with_name("resources")
REFRESH_ID = "FusionFoil_Refresh"
EVENT_ID = "FusionFoil.CheckTracked"
COMPUTE_ALL_ID = "FusionComputeAllCommand"


@dataclass
class ComputeRefresh:
    document: object
    visited: list = field(default_factory=list)
    errors: list = field(default_factory=list)


class Session:
    def __init__(self, is_addin):
        self.app = core.Application.get()
        self.ui = self.app.userInterface
        self.is_addin = is_addin
        self.handlers = []
        self.refresh_handlers = []
        self.dialog = self.button = self.command = self.refresh = self.event = None
        self.pending = None
        self.document = None
        self.observations = []
        self.compute_request = None
        self.stop_signal = threading.Event()
        self.worker = None

    def start(self, startup):
        self.command = self.ui.commandDefinitions.addButtonDefinition(
            COMMAND_ID, "FusionFoil", "Create or update a sketch airfoil.", str(COMMAND_RESOURCES)
        )
        listen(self.command.commandCreated, core.CommandCreatedEventHandler, self.open_dialog, self.handlers)
        if self.is_addin:
            panel = self.ui.allToolbarPanels.itemById("SketchCreatePanel")
            if not panel:
                raise AirfoilError("Fusion's Sketch Create panel is unavailable.")
            self.button = panel.controls.addCommand(self.command)
            self.button.isPromotedByDefault = True
            self.button.isPromoted = True
            self.refresh = self.ui.commandDefinitions.addButtonDefinition(
                REFRESH_ID, "Refresh Airfoil", "Update a tracked sketch airfoil.", ""
            )
            listen(self.refresh.commandCreated, core.CommandCreatedEventHandler, self.start_refresh, self.handlers)
            self.event = self.app.registerCustomEvent(EVENT_ID)
            listen(self.event, core.CustomEventHandler, self.check_tracked, self.handlers)
            listen(self.ui.commandStarting, core.ApplicationCommandEventHandler,
                   self.on_command_starting, self.handlers)
            self.worker = threading.Thread(target=self.poll, name="Fusion airfoil watcher", daemon=True)
            self.worker.start()
        else:
            adsk.autoTerminate(False)
        if not startup and fusion.Sketch.cast(self.app.activeEditObject):
            if not self.command.execute():
                raise AirfoilError("Fusion could not open the Airfoil command.")

    def open_dialog(self, args):
        sketch = fusion.Sketch.cast(self.app.activeEditObject)
        if sketch:
            self.dialog = AirfoilDialog(self, args.command, sketch)
        else:
            self.ui.messageBox("Edit a sketch before running Airfoil.", "Airfoil")

    def poll(self):
        # Fusion model and UI calls belong on the main thread.
        while not self.stop_signal.wait(1.5):
            self.app.fireCustomEvent(EVENT_ID, "")

    def on_command_starting(self, args):
        args = core.ApplicationCommandEventArgs.cast(args)
        if args.commandId == COMPUTE_ALL_ID and self.app.activeDocument:
            self.compute_request = ComputeRefresh(self.app.activeDocument)
            # A custom event runs when Fusion is idle. Do not start a modeling
            # command from the Compute All command's starting callback.
            self.app.fireCustomEvent(EVENT_ID, "")

    def check_tracked(self, _args):
        if self.pending or self.ui.activeCommand not in ("SelectCommand", ""):
            return
        design = fusion.Design.cast(self.app.activeProduct)
        document = self.app.activeDocument
        if not design or not document:
            return
        edit_target = self.app.activeEditObject
        editing_sketch = fusion.Sketch.cast(edit_target)
        if edit_target and not editing_sketch and not fusion.Component.cast(edit_target):
            return
        if editing_sketch:
            editing_sketch = native(editing_sketch)
        if document != self.document:
            self.document = document
            self.observations.clear()
        request = self.compute_request
        if request and request.document != document:
            self.compute_request = request = None
        self.observations = [(spline, key) for spline, key in self.observations if spline.isValid]
        try:
            for attr in design.findAttributes(GROUP, ATTRIBUTE):
                if self.queue_refresh(design, attr, editing_sketch, request):
                    return
        except Exception:
            self.pending = None
            self.app.log(traceback.format_exc())

        if request and not editing_sketch:
            self.compute_request = None
            if request.errors:
                details = "\n".join(request.errors[:6])
                if len(request.errors) > 6:
                    details += f"\nSee Text Commands for the remaining {len(request.errors) - 6} errors."
                self.ui.messageBox(f"Compute All could not refresh some airfoils.\n\n{details}", "Airfoil")

    def queue_refresh(self, design, attr, editing_sketch, request):
        spline = fusion.SketchFittedSpline.cast(attr.parent)
        if not spline or not spline.isValid:
            return False
        spline = native(spline)
        if request and spline in request.visited:
            return False
        sketch = spline.parentSketch
        if editing_sketch and sketch != editing_sketch:
            return False
        timeline = sketch.timelineObject
        if not editing_sketch and timeline and timeline.isRolledBack:
            return False
        previous = next((key for entity, key in self.observations if entity == spline), None)
        try:
            record = json.loads(attr.value)
            settings = record["settings"]
            if not request and not settings["watch"]:
                return False
            leading = anchor_from_token(design, record["leading"], sketch)
            trailing = anchor_from_token(design, record["trailing"], sketch)
            resolved = resolve_settings(design, settings)
            nose, tail = leading.geometry, trailing.geometry
            signature = input_signature(resolved, nose, tail)
            applied = record["applied"]
        except Exception as error:
            key = (attr.value, str(error))
            if request:
                request.visited.append(spline)
                self.report_refresh_error(sketch, error, request)
            elif key != previous:
                self.observe(spline, key)
                self.report_refresh_error(sketch, error, None)
            return False
        # Suppress repeated failures and respect Undo of a refresh until its
        # resolved inputs change. An explicit Compute All also checks geometry.
        if not request:
            key = (settings, signature)
            if signature == applied:
                if previous != key:
                    self.observe(spline, key)
                return False
            if key == previous:
                return False
        self.pending = (spline, settings, leading, trailing, resolved, signature, applied, request)
        try:
            if self.refresh.execute():
                return True
        except RuntimeError as error:
            failure = str(error)
        else:
            failure = "Fusion could not start the airfoil refresh."
        self.pending = None
        if request:
            request.visited.append(spline)
        self.report_refresh_error(sketch, failure, request)
        return False

    def observe(self, spline, key):
        self.observations = [(entity, old) for entity, old in self.observations if entity != spline]
        self.observations.append((spline, key))

    def start_refresh(self, args):
        args.command.isAutoExecute = True
        args.command.isRepeatable = False
        listen(args.command.execute, core.CommandEventHandler, self.execute_refresh, self.refresh_handlers)
        listen(args.command.destroy, core.CommandEventHandler, self.finish_refresh, self.refresh_handlers)

    def execute_refresh(self, args):
        if not self.pending or self.app.activeDocument != self.document:
            return
        spline, settings, leading, trailing, resolved, signature, applied, request = self.pending
        if not spline.isValid:
            return
        self.observe(spline, (settings, signature))
        if request:
            request.visited.append(spline)
        try:
            nose, tail = leading.geometry, trailing.geometry
            signature = input_signature(resolved, nose, tail)
            targets, nose_index = outline(*resolved, nose, tail)
            points = fit_points(spline)
            matches = trailing_edge_matches(spline, targets[0]) and (
                outline_matches(points, targets) or outline_matches(points, targets[::-1])
            )
            if not matches:
                previous_nose = core.Point3D.create(*applied[3:6])
                update_spline(spline, leading, trailing, targets, nose_index, previous_nose)
            if signature != applied:
                save_airfoil(spline, settings, leading, trailing, signature)
        except Exception as error:
            args.executeFailed = True
            self.report_refresh_error(spline.parentSketch, error, request)

    def report_refresh_error(self, sketch, error, request):
        message = f"{sketch.name} — {error}"
        self.app.log(f"Airfoil update in {message}")
        if request:
            request.errors.append(message)

    def finish_refresh(self, _args):
        self.pending = None
        self.refresh_handlers.clear()
        if self.compute_request and not self.stop_signal.is_set():
            self.app.fireCustomEvent(EVENT_ID, "")

    def stop(self):
        self.stop_signal.set()
        if self.worker:
            self.worker.join(timeout=0.25)
        for event, handler in reversed(self.handlers):
            if event.isValid:
                event.remove(handler)
        self.handlers.clear()
        if self.event:
            self.app.unregisterCustomEvent(EVENT_ID)
        for item in (self.button, self.refresh, self.command):
            if item and item.isValid:
                item.deleteMe()
