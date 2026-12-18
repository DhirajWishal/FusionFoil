"""Fusion command dialog for creating and updating airfoils."""

import html
import traceback

import adsk
import adsk.core as core
import adsk.fusion as fusion

from . import AirfoilError
from .database import catalog, search_profiles
from .fusion_utils import listen, native
from .profiles import CUSTOM
from .settings import (
    DEFAULTS, MAX_POINTS, MIN_POINTS, PREFERENCES, input_signature, read_json,
    resolve_settings, save_airfoil, save_preferences,
)
from .sketch import TOLERANCE, create_spline, outline, update_spline, verify_outline


PROFILE_LIST_LIMIT = 60


class AirfoilDialog:
    def __init__(self, session, command, sketch):
        self.session, self.command = session, command
        self.sketch = native(sketch)
        self.design = fusion.Design.cast(session.app.activeProduct)
        self.handlers = []
        self.saved_settings = None
        self.selection_started = False
        self.inputs = command.commandInputs
        defaults = {**DEFAULTS, **read_json(PREFERENCES)}
        if defaults["mode"] not in ("Create", "Update"):
            defaults["mode"] = DEFAULTS["mode"]
        database_message = ""
        try:
            self.profile_entries = catalog()
        except AirfoilError as error:
            self.profile_entries = {}
            database_message = str(error)
        preferred = defaults["profile"]
        if not isinstance(preferred, str) or (preferred != CUSTOM and preferred not in self.profile_entries):
            preferred = DEFAULTS["profile"] if self.profile_entries else CUSTOM

        self.mode = self.dropdown("mode", "Mode", ("Create", "Update"), defaults["mode"])
        self.spline = self.selection("spline", "Fit-point spline", "Select the spline to update.", "SketchCurves")
        self.leading = self.selection("leading", "Leading edge", "Select the first chord point.", "SketchPoints")
        self.trailing = self.selection("trailing", "Trailing edge", "Select the second chord point.", "SketchPoints")
        self.profile_search = self.inputs.addStringValueInput("profile_search", "Find airfoil", "")
        self.profile_search.tooltip = f"Search by name or filename. Up to {PROFILE_LIST_LIMIT} matches are shown."
        self.profile_search.isVisible = bool(self.profile_entries)
        self.profile = self.dropdown("profile", "Airfoil", (), None)
        self.populate_profiles(preferred)
        if database_message:
            self.inputs.addTextBoxCommandInput("database_status", "", html.escape(database_message), 2, True)
        self.code = self.inputs.addStringValueInput("code", "NACA code", defaults["code"])
        self.count = self.inputs.addStringValueInput("count", "Fit points", defaults["count"])
        self.count.tooltip = f"{MIN_POINTS} to {MAX_POINTS} distinct fit points. Accepts a unitless Fusion expression."
        self.flip = self.inputs.addBoolValueInput("flip", "Flip up direction", True, "", defaults["flip"])
        self.flip_expression = self.inputs.addStringValueInput(
            "flip_expression", "Flip override", defaults["flip_expression"]
        )
        self.flip_expression.tooltip = "Optional unitless expression. 0 uses standard up and 1 flips it."
        self.watch = self.inputs.addBoolValueInput("watch", "Auto-update", True, "", defaults["watch"])
        self.watch.tooltip = "Refresh this spline when its inputs change. Requires the add-in to be running."
        self.status = self.inputs.addTextBoxCommandInput("status", "", "", 2, True)
        self.update_visibility()
        listen(command.activate, core.CommandEventHandler, self.activate, self.handlers)
        listen(command.inputChanged, core.InputChangedEventHandler, self.changed, self.handlers)
        listen(command.preSelect, core.SelectionEventHandler, self.preselect, self.handlers)
        listen(command.validateInputs, core.ValidateInputsEventHandler, self.validate, self.handlers)
        listen(command.execute, core.CommandEventHandler, self.execute, self.handlers)
        listen(command.destroy, core.CommandEventHandler, self.destroy, self.handlers)

    def dropdown(self, identifier, label, choices, value):
        menu = self.inputs.addDropDownCommandInput(identifier, label, core.DropDownStyles.TextListDropDownStyle)
        for choice in choices:
            menu.listItems.add(choice, choice == value)
        return menu

    def selection(self, identifier, label, prompt, selection_filter):
        field = self.inputs.addSelectionInput(identifier, label, prompt)
        field.addSelectionFilter(selection_filter)
        field.setSelectionLimits(1, 1)
        return field

    def selected_profile(self):
        choice = self.profile.selectedItem
        return self.profile_ids.get(choice.name) if choice else None

    def populate_profiles(self, preferred):
        query = self.profile_search.value.strip()
        matches = search_profiles(self.profile_entries.values(), query)
        shown = matches[:PROFILE_LIST_LIMIT]
        current = self.profile_entries.get(preferred)
        if current in matches and current not in shown:
            shown[-1] = current
        self.profile_ids = {entry.label: entry.identifier for entry in shown}
        if not query:
            self.profile_ids[CUSTOM] = CUSTOM
        items = self.profile.listItems
        items.clear()
        selected = preferred if preferred in self.profile_ids.values() else next(iter(self.profile_ids.values()), None)
        if selected is None:
            items.add("No matching airfoils", True)
        else:
            for label, identifier in self.profile_ids.items():
                items.add(label, identifier == selected)

    def update_visibility(self):
        update = self.mode.selectedItem.name == "Update"
        if self.spline.isVisible != update:
            self.spline.isVisible = update
        self.spline.setSelectionLimits(int(update), 1)
        self.code.isVisible = self.selected_profile() == CUSTOM
        self.flip.isEnabled = not self.flip_expression.value.strip()
        self.command.okButtonText = "Update" if update else "Create"

    def settings(self):
        profile = self.selected_profile()
        if profile is None:
            raise AirfoilError("No airfoils match this search.")
        return {
            "mode": self.mode.selectedItem.name, "profile": profile,
            "code": self.code.value.strip(), "count": self.count.value.strip(),
            "flip": self.flip.value, "flip_expression": self.flip_expression.value.strip(),
            "watch": self.watch.value,
        }

    def selected(self, field, cls):
        if field.selectionCount:
            entity = cls.cast(field.selection(0).entity)
            if entity and native(entity.parentSketch) == self.sketch:
                return native(entity)
        return None

    def preselect(self, args):
        field = args.firingEvent.activeInput
        if not field or field.id not in ("spline", "leading", "trailing"):
            return
        cls = fusion.SketchFittedSpline if field.id == "spline" else fusion.SketchPoint
        entity = cls.cast(args.selection.entity)
        args.isSelectable = bool(entity and native(entity.parentSketch) == self.sketch)

    def focus_next_selection(self):
        for field in (self.spline, self.leading, self.trailing):
            if field.isVisible and field.selectionCount == 0:
                field.hasFocus = True
                return

    def activate(self, _args):
        if not self.selection_started:
            self.selection_started = True
            self.focus_next_selection()

    def changed(self, args):
        field = args.input
        if field.id == "profile_search":
            self.populate_profiles(self.selected_profile())
        if field.id in ("mode", "profile", "profile_search", "flip_expression"):
            self.update_visibility()
        selection = core.SelectionCommandInput.cast(field)
        if field.id == "mode" or (selection and selection.selectionCount):
            self.focus_next_selection()
        self.show_status(self.validation_message())

    def show_status(self, message):
        formatted = html.escape(message)
        if formatted != self.status.formattedText:
            self.status.formattedText = formatted

    def validation_message(self):
        try:
            settings = self.settings()
            resolve_settings(self.design, settings)
            if settings["mode"] == "Update" and not self.selected(self.spline, fusion.SketchFittedSpline):
                return "Select a fit-point spline in this sketch."
            leading = self.selected(self.leading, fusion.SketchPoint)
            trailing = self.selected(self.trailing, fusion.SketchPoint)
            if not leading or not trailing:
                return "Select the leading and trailing edge sketch points."
            if leading.geometry.distanceTo(trailing.geometry) <= TOLERANCE:
                return "Select two distinct chord points."
        except AirfoilError as error:
            return str(error)
        return ""

    def validate(self, args):
        message = self.validation_message()
        self.show_status(message)
        args.areInputsValid = not message

    def execute(self, args):
        try:
            message = self.validation_message()
            if message:
                raise AirfoilError(message)
            settings = self.settings()
            leading = self.selected(self.leading, fusion.SketchPoint)
            trailing = self.selected(self.trailing, fusion.SketchPoint)
            resolved = resolve_settings(self.design, settings)
            nose, tail = leading.geometry, trailing.geometry
            targets, nose_index = outline(*resolved, nose, tail)
            if settings["mode"] == "Update":
                spline = self.selected(self.spline, fusion.SketchFittedSpline)
                update_spline(spline, leading, trailing, targets, nose_index)
            else:
                spline = create_spline(self.sketch, targets)
                verify_outline(spline, targets)
            save_airfoil(spline, settings, leading, trailing, input_signature(resolved, nose, tail))
            self.saved_settings = settings
        except Exception as error:
            args.executeFailed = True
            args.executeFailedMessage = str(error)
            if not isinstance(error, AirfoilError):
                self.session.app.log(traceback.format_exc())

    def destroy(self, args):
        try:
            if (self.saved_settings
                    and args.terminationReason == core.CommandTerminationReason.CompletedTerminationReason):
                save_preferences(self.session.app, self.saved_settings)
        finally:
            self.handlers.clear()
            self.session.dialog = None
            if not self.session.is_addin:
                self.session.stop()
                adsk.terminate()
