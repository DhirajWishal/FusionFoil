"""Fusion command dialog for creating and updating airfoils."""

import html
from pathlib import Path
import traceback

import adsk
import adsk.core as core
import adsk.fusion as fusion

from . import AirfoilError
from .database import UIUC_PREFIX, catalog, read_dat, search_profiles
from .fusion_utils import listen, native
from .profiles import CUSTOM, DAT, coordinate_surfaces
from .settings import (
    DEFAULTS, PREFERENCES, fit_point_limits, input_signature, read_json,
    resolve_settings, save_airfoil, save_preferences,
)
from .sketch import TOLERANCE, create_spline, outline, set_spline_fixed, update_spline, verify_outline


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
        dat_file = defaults.get("dat_file")
        self.dat_file = dat_file if isinstance(dat_file, dict) and isinstance(dat_file.get("name"), str) else None
        if defaults["mode"] not in ("Create", "Update"):
            defaults["mode"] = DEFAULTS["mode"]
        database_message = ""
        try:
            self.profile_entries = catalog()
        except AirfoilError as error:
            self.profile_entries = {}
            database_message = str(error)
        preferred = defaults["profile"]
        if preferred == DAT and not self.dat_file:
            preferred = CUSTOM
        if not isinstance(preferred, str) or (preferred not in (CUSTOM, DAT) and preferred not in self.profile_entries):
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
        browse = self.inputs.addBoolValueInput("browse_dat", "Open .dat File…", False, "", False)
        browse.isFullWidth = True
        if database_message:
            self.inputs.addTextBoxCommandInput("database_status", "", html.escape(database_message), 2, True)
        self.code = self.inputs.addStringValueInput("code", "NACA code", defaults["code"])
        self.count = self.inputs.addStringValueInput("count", "Fit points", defaults["count"])
        self.taper = self.inputs.addBoolValueInput("taper", "Taper trailing edge", True, "", defaults["taper"])
        self.taper.tooltip = "Blend both surfaces to the trailing point. Clear this to preserve a blunt edge from the coordinates."
        self.flip = self.inputs.addBoolValueInput("flip", "Flip up direction", True, "", defaults["flip"])
        self.flip_expression = self.inputs.addStringValueInput(
            "flip_expression", "Flip override", defaults["flip_expression"]
        )
        self.flip_expression.tooltip = "Optional unitless expression. 0 uses standard up and 1 flips it."
        self.create_fixed = defaults["fixed"]
        self.fixed = self.inputs.addBoolValueInput("fixed", "Fixed spline", True, "", self.create_fixed)
        self.fixed.tooltip = "Lock the spline in the sketch. Auto-update can still refresh it."
        self.watch = self.inputs.addBoolValueInput("watch", "Auto-update", True, "", defaults["watch"])
        self.watch.tooltip = "Refresh this spline when its inputs change. Requires the add-in to be running."
        self.status = self.inputs.addTextBoxCommandInput("status", "", "", 2, True)
        self.update_visibility()
        self.update_fixed_toggle()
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
        if self.dat_file:
            self.profile_ids = {f"{self.dat_file['name']} (local file)": DAT, **self.profile_ids}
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
        profile = self.selected_profile() or ""
        self.code.isVisible = profile == CUSTOM
        self.taper.isVisible = profile == DAT or profile.startswith(UIUC_PREFIX)
        minimum, maximum = fit_point_limits(self.dat_file if profile == DAT else None)
        self.count.tooltip = f"{minimum} to {maximum} distinct fit points. Accepts a unitless Fusion expression."
        self.flip.isEnabled = not self.flip_expression.value.strip()
        self.command.okButtonText = "Update" if update else "Create"

    def update_fixed_toggle(self):
        updating = self.mode.selectedItem.name == "Update"
        spline = self.selected(self.spline, fusion.SketchFittedSpline) if updating else None
        self.fixed.isEnabled = not updating or spline is not None
        self.fixed.value = spline.isFixed if spline else self.create_fixed

    def settings(self):
        profile = self.selected_profile()
        if profile is None:
            raise AirfoilError("No airfoils match this search.")
        settings = {
            "mode": self.mode.selectedItem.name, "profile": profile,
            "code": self.code.value.strip(), "count": self.count.value.strip(),
            "flip": self.flip.value, "flip_expression": self.flip_expression.value.strip(),
            "watch": self.watch.value, "taper": self.taper.value, "fixed": self.fixed.value,
        }
        if profile == DAT:
            settings["dat_file"] = self.dat_file
        return settings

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
        if field.id == "browse_dat":
            self.browse_dat()
            return
        if field.id == "profile_search":
            self.populate_profiles(self.selected_profile())
        if field.id in ("mode", "profile", "profile_search", "flip_expression"):
            self.update_visibility()
        if field.id in ("mode", "spline"):
            self.update_fixed_toggle()
        if field.id == "fixed" and self.mode.selectedItem.name == "Create":
            self.create_fixed = self.fixed.value
        selection = core.SelectionCommandInput.cast(field)
        if field.id == "mode" or (selection and selection.selectionCount):
            self.focus_next_selection()
        self.show_status(self.validation_message())

    def browse_dat(self):
        ui = self.session.ui
        picker = ui.createFileDialog()
        picker.title = "Open Airfoil Coordinates"
        picker.filter = "Airfoil coordinate files (*.dat)"
        picker.isMultiSelectEnabled = False
        if picker.showOpen() != core.DialogResults.DialogOK:
            return
        path = Path(picker.filename)
        try:
            points, coordinate_count = read_dat(path)
            coordinate_surfaces(points)
        except AirfoilError as error:
            ui.messageBox(str(error), "FusionFoil")
            return
        self.dat_file = {"name": path.name, "points": points, "coordinate_count": coordinate_count}
        self.profile_search.value = ""
        self.populate_profiles(DAT)
        self.count.value = str(coordinate_count)
        self.update_visibility()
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
                update_spline(spline, leading, trailing, targets, nose_index, fixed=settings["fixed"])
            else:
                spline = create_spline(self.sketch, targets)
                verify_outline(spline, targets)
                set_spline_fixed(spline, settings["fixed"])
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
