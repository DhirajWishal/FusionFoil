"""Airfoil sketch command for Autodesk Fusion.

Create a Python script named FusionFoil in Utilities > Scripts and Add-Ins.
Replace its generated FusionFoil.py with this file and keep Fusion's manifest.
Edit a sketch and run the script. Use two existing sketch points as the chord
anchors, for example the endpoints of a dimensioned construction line.

For automatic updates, create a Python add-in with the same name instead and
replace its main .py file with this file. Start the add-in and open Sketch >
Create > Airfoil. Enable Auto-update on each airfoil to track. Run on Startup
keeps tracking available after restarting Fusion. Updates run when Fusion
returns to Select after a dimension or parameter edit. While editing a sketch,
only that sketch is refreshed. Compute All also checks every airfoil saved by
the tool in the active design, including airfoils with Auto-update turned off.

Fit points, NACA code and the optional flip override accept unitless Fusion
expressions, for example SectionPoints, SectionCode and FlipSection (0 or 1).
A numeric code of 12 means NACA 0012. Chord dimensions can use length or angle
parameters through the selected sketch points.
"""

from bisect import bisect_right
from dataclasses import dataclass, field
import html
import json
import math
from pathlib import Path
import re
import threading
import traceback
from uuid import uuid4

import adsk
import adsk.core as core
import adsk.fusion as fusion


COMMAND_ID = "FusionFoil_Edit"
REFRESH_ID = "FusionFoil_Refresh"
EVENT_ID = "FusionFoil.CheckTracked"
COMPUTE_ALL_ID = "FusionComputeAllCommand"
GROUP = "FusionFoil"
ATTRIBUTE = "Airfoil.v1"
PREFERENCES = Path.home() / ".fusion-airfoil.json"
MIN_POINTS, MAX_POINTS = 9, 121
TOLERANCE = 1e-6  # Fusion sketch lengths are in cm.
CUSTOM = "Custom NACA 4-digit"
PROFILES = (
    "NACA 0006", "NACA 0009", "NACA 0012", "NACA 0015", "NACA 0018",
    "NACA 1408", "NACA 2412", "NACA 2415", "NACA 4412", "NACA 4415",
    "MH 60", CUSTOM,
)
DEFAULTS = {
    "mode": "Create", "profile": "NACA 2412", "code": "2412",
    "count": "41", "flip": False, "flip_expression": "", "watch": False,
}

# Martin Hepperle's MH 60 section, UIUC Airfoil Coordinates Database.
# https://m-selig.ae.illinois.edu/ads/coord/mh60.dat
MH60 = """
1.00000000  0.00000000
0.99666580 -0.00010721
0.98657699 -0.00021857
0.96985338  0.00016906
0.94694030  0.00139128
0.91831569  0.00361553
0.88456977  0.00701751
0.84646618  0.01162313
0.80476307  0.01726953
0.76017397  0.02372635
0.71339610  0.03070281
0.66509436  0.03783692
0.61580456  0.04470067
0.56592867  0.05096619
0.51585200  0.05640144
0.46593824  0.06087194
0.41660837  0.06433255
0.36833791  0.06674160
0.32159784  0.06804728
0.27685111  0.06819799
0.23450489  0.06712378
0.19489756  0.06480794
0.15834304  0.06127542
0.12511624  0.05659207
0.09547170  0.05085765
0.06963185  0.04419104
0.04775994  0.03671156
0.02991067  0.02861875
0.01614537  0.02022454
0.00650380  0.01192520
0.00155861  0.00520084
0.00063331  0.00307449
0.00010922  0.00111324
0.00000058 -0.00007665
0.00014333 -0.00112647
0.00061755 -0.00210560
0.00141059 -0.00311039
0.00306610 -0.00465456
0.00522627 -0.00623727
0.00629135 -0.00692140
0.01755374 -0.01218235
0.03382614 -0.01721270
0.05485182 -0.02179248
0.08041207 -0.02573528
0.11030623 -0.02887570
0.14435698 -0.03112840
0.18232147 -0.03248771
0.22391347 -0.03299586
0.26875457 -0.03275882
0.31638866 -0.03186979
0.36631877 -0.03043106
0.41801505 -0.02855000
0.47089651 -0.02636136
0.52434002 -0.02397326
0.57770187 -0.02149393
0.63032585 -0.01899669
0.68156522 -0.01655011
0.73078910 -0.01419344
0.77739590 -0.01196792
0.82081805 -0.00989681
0.86051691 -0.00801475
0.89599003 -0.00632325
0.92679048 -0.00482388
0.95253024 -0.00349330
0.97288501 -0.00230894
0.98765801 -0.00120259
0.99681811 -0.00032621
1.00000000  0.00000000
"""


class AirfoilError(ValueError):
    pass


def mh60_surfaces():
    rows = [tuple(map(float, line.split())) for line in MH60.strip().splitlines()]
    nose = min(range(len(rows)), key=lambda index: rows[index][0])
    x0, y0 = rows[nose]
    dx, dy = 1.0 - x0, -y0
    scale = dx * dx + dy * dy

    def normalize(rows):
        return [
            (math.sqrt(max(0.0, ((x - x0) * dx + (y - y0) * dy) / scale)),
             ((y - y0) * dx - (x - x0) * dy) / scale)
            for x, y in rows
        ]

    return normalize(rows[nose::-1]), normalize(rows[nose:])


MH60_SURFACES = mh60_surfaces()


def interpolate_surface(surface, x):
    # Interpolate in sqrt(x/c) to resolve the nearly vertical nose.
    u = math.sqrt(x)
    index = min(bisect_right(surface, (u, math.inf)) - 1, len(surface) - 2)
    x0, y0 = surface[index]
    x1, y1 = surface[index + 1]
    width = x1 - x0
    slope = (y1 - y0) / width
    left_slope = right_slope = slope
    if index:
        x_prev, y_prev = surface[index - 1]
        left_slope = limited_slope((y0 - y_prev) / (x0 - x_prev), slope)
    if index + 2 < len(surface):
        x_next, y_next = surface[index + 2]
        right_slope = limited_slope(slope, (y_next - y1) / (x_next - x1))
    fraction = (u - x0) / width
    complement = 1.0 - fraction
    return (complement ** 2 * ((1.0 + 2.0 * fraction) * y0
                              + fraction * width * left_slope)
            + fraction ** 2 * ((3.0 - 2.0 * fraction) * y1
                               - complement * width * right_slope))


def limited_slope(left, right):
    return 2.0 * left * right / (left + right) if left * right > 0.0 else 0.0


def section_point(profile, x, upper):
    if x == 0.0 or x == 1.0:
        return x, 0.0
    if profile == "MH 60":
        return x, interpolate_surface(MH60_SURFACES[0 if upper else 1], x)

    # NACA 4-digit mean line and thickness, using the closed trailing edge.
    camber, location = int(profile[0]) / 100.0, int(profile[1]) / 10.0
    thickness = int(profile[2:]) / 100.0
    mean_y = angle = 0.0
    if camber:
        span = location if x < location else 1.0 - location
        mean_y = camber * x * (2.0 * location - x) / span ** 2
        if x >= location:
            mean_y += camber * (1.0 - 2.0 * location) / span ** 2
        angle = math.atan(2.0 * camber * (location - x) / span ** 2)
    half = 5.0 * thickness * (0.2969 * math.sqrt(x) - 0.1260 * x
                              - 0.3516 * x ** 2 + 0.2843 * x ** 3 - 0.1036 * x ** 4)
    side = half if upper else -half
    return x - side * math.sin(angle), mean_y + side * math.cos(angle)


def outline(profile, count, flipped, nose, tail):
    dx, dy = tail.x - nose.x, tail.y - nose.y
    if max(abs(nose.z), abs(tail.z)) > TOLERANCE:
        raise AirfoilError("Select chord points on the sketch plane.")
    if math.hypot(dx, dy) <= TOLERANCE:
        raise AirfoilError("The leading and trailing edge points must be distinct.")
    first = count // 2
    last = count - first

    def point(x, upper):
        x, y = section_point(profile, x, upper != flipped)
        if flipped:
            y = -y
        return core.Point3D.create(nose.x + dx * x - dy * y, nose.y + dy * x + dx * y, 0)

    points = [
        point((1.0 + math.cos(math.pi * index / first)) / 2.0, True)
        for index in range(first)
    ]
    points += [
        point((1.0 - math.cos(math.pi * index / last)) / 2.0, False)
        for index in range(last + 1)
    ]
    if any(a.distanceTo(b) <= TOLERANCE for a, b in zip(points, points[1:])):
        raise AirfoilError("Fit points are too close together. Use fewer points or a longer chord.")
    return points, first


def integer_expression(design, expression, label, minimum, maximum):
    range_error = f"{label} must be a whole number from {minimum} to {maximum}."
    if re.fullmatch(r"[+-]?[0-9]+", expression):
        digits = expression.lstrip("+-").lstrip("0") or "0"
        if len(digits) > len(str(maximum)):
            raise AirfoilError(range_error)
        value = -int(digits) if expression.startswith("-") else int(digits)
    else:
        param = design.allParameters.itemByName(expression)
        units = design.unitsManager
        if param and param.unit == "":
            value = param.value
        elif not param and expression and units.isValidExpression(expression, ""):
            value = units.evaluateExpression(expression, "")
        else:
            raise AirfoilError(f"{label} needs a unitless number or Fusion parameter expression.")
    if (not math.isfinite(value) or value < minimum or value > maximum
            or abs(value - round(value)) > 1e-8):
        raise AirfoilError(range_error)
    return round(value)


def resolve_settings(design, settings):
    profile = settings["profile"]
    if profile == CUSTOM:
        code = integer_expression(design, settings["code"], "NACA code", 1, 9999)
        profile = f"{code:04d}"
    elif profile.startswith("NACA "):
        profile = profile[5:]
    if profile != "MH 60" and (profile[2:] == "00" or (profile[0] != "0" and profile[1] == "0")):
        raise AirfoilError("Use nonzero NACA thickness and a camber location for a cambered section.")
    count = integer_expression(design, settings["count"], "Fit points", MIN_POINTS, MAX_POINTS)
    flip = settings["flip"]
    if settings["flip_expression"]:
        flip = bool(integer_expression(design, settings["flip_expression"], "Flip override", 0, 1))
    return profile, count, flip


def native(entity):
    return entity.nativeObject or entity


def fit_points(spline):
    collection = spline.fitPoints
    points = [collection.item(i) for i in range(collection.count)]
    # Fusion can represent the seam with one SketchPoint shared by both ends.
    end = spline.endSketchPoint
    if points and end == points[0] and points[-1] != end:
        points.append(end)
    return points


def create_spline(sketch, targets):
    points = core.ObjectCollection.create()
    for point in targets[:-1]:
        points.add(point)
    # Create an open spline, then join the ends to preserve the trailing-edge
    # corner. Supplying the same point twice can create a periodic spline.
    near, tail = targets[-2:]
    points.add(core.Point3D.create((near.x + tail.x) / 2,
                                  (near.y + tail.y) / 2, 0))
    spline = sketch.sketchCurves.sketchFittedSplines.add(points)
    if not spline or not spline.startSketchPoint.merge(spline.endSketchPoint):
        raise AirfoilError("Fusion could not close the new spline at the trailing edge.")
    if spline.isClosed:
        raise AirfoilError("Fusion made the trailing-edge joint periodic.")
    return spline


def point_is_free(point, spline, allowed_constraint=None):
    connections = point.connectedEntities
    constraints = point.geometricConstraints
    return (not point.isFixed and not point.isReference and not point.isLinked
            and all(constraints.item(i) == allowed_constraint for i in range(constraints.count))
            and all(connections.item(i) == spline for i in range(connections.count)))


def dimensioned_points(sketch):
    points = []
    for dimension in sketch.sketchDimensions:
        linear = fusion.SketchLinearDimension.cast(dimension)
        if linear:
            points.extend((linear.entityOne, linear.entityTwo))
        else:
            distance = fusion.SketchDistanceBetweenPointAndSurfaceDimension.cast(dimension)
            if distance:
                points.append(distance.point)
    return points


def insert_point(spline, points, first, last):
    evaluator = spline.geometry.evaluator
    ok, start, end = evaluator.getParameterExtents()
    if not ok:
        raise AirfoilError("Fusion could not evaluate the selected spline.")
    parameters = []
    for index in range(first, last + 1):
        if index == 0 or index == len(points) - 1:
            parameters.append(start if index == 0 else end)
        else:
            ok, parameter = evaluator.getParameterAtPoint(points[index].geometry)
            if not ok:
                raise AirfoilError("Fusion could not locate an existing fit point on the spline.")
            parameters.append(parameter)
    low, high = max(zip(parameters, parameters[1:]), key=lambda pair: pair[1] - pair[0])
    if high <= low:
        raise AirfoilError("Fusion could not find room for another fit point.")
    point = spline.addFitPoint((low + high) / 2)
    if not point:
        raise AirfoilError("Fusion could not add a fit point to the existing spline.")
    return point


def resize_side(spline, nose_point, wanted, before_nose, protected):
    while True:
        points = fit_points(spline)
        nose_index = points.index(nose_point)
        first, last = (0, nose_index) if before_nose else (nose_index, len(points) - 1)
        current = last - first
        if current == wanted:
            return
        if current < wanted:
            insert_point(spline, points, first, last)
        else:
            removable = [
                index for index in range(first + 1, last)
                if points[index].isDeletable and not points[index].isFullyConstrained
                and points[index] not in protected and point_is_free(points[index], spline)
            ]
            if not removable:
                raise AirfoilError("Constraints or other geometry prevent removing the extra fit points.")
            nearest_spacing = min(
                removable, key=lambda i: points[i - 1].geometry.distanceTo(points[i + 1].geometry)
            )
            if not points[nearest_spacing].deleteMe():
                raise AirfoilError("Fusion could not remove an extra fit point.")
        new_points = fit_points(spline)
        split = new_points.index(nose_point)
        new_count = split if before_nose else len(new_points) - 1 - split
        if abs(wanted - new_count) >= abs(wanted - current):
            raise AirfoilError("Fusion could not resize this side of the spline.")


def move_point(point, target, spline, protected, allowed_constraint=None):
    current = point.geometry
    if current.distanceTo(target) > TOLERANCE:
        if (point in protected or not point_is_free(point, spline, allowed_constraint)
                or not point.move(current.vectorTo(target))):
            raise AirfoilError("A fit point is fixed, constrained, or shared with other sketch geometry.")


def endpoint_coincidence(start, end):
    constraints = start.geometricConstraints
    for index in range(constraints.count):
        constraint = fusion.CoincidentConstraint.cast(constraints.item(index))
        if constraint and ((constraint.point == start and constraint.entity == end)
                           or (constraint.point == end and constraint.entity == start)):
            return constraint
    return None


def trailing_edge_matches(spline, target):
    start, end = spline.startSketchPoint, spline.endSketchPoint
    return (start.geometry.distanceTo(target) <= TOLERANCE
            and end.geometry.distanceTo(target) <= TOLERANCE
            and (start == end or spline.isClosed or spline.geometry.isClosed
                 or endpoint_coincidence(start, end) is not None))


def update_trailing_edge(spline, target, protected):
    if trailing_edge_matches(spline, target):
        return
    start, end = spline.startSketchPoint, spline.endSketchPoint
    if start == end or spline.isClosed:
        move_point(start, target, spline, protected)
    else:
        coincidence = endpoint_coincidence(start, end)
        if coincidence:
            # The solver moves both ends when their only constraint is the joint.
            for point in (start, end):
                if (point.geometry.distanceTo(target) > TOLERANCE
                        and (point in protected or not point_is_free(point, spline, coincidence))):
                    raise AirfoilError("A constrained spline endpoint cannot reach the selected trailing edge.")
            move_point(start, target, spline, protected, coincidence)
        else:
            # Keep a point already at the requested trailing edge as the anchor.
            # A coincident constraint can join the ends without merging their IDs.
            if end.geometry.distanceTo(target) <= TOLERANCE:
                start, end = end, start
            move_point(start, target, spline, protected)
            if trailing_edge_matches(spline, target):
                return
            if end in protected or not point_is_free(end, spline):
                raise AirfoilError("A constrained spline endpoint cannot reach the selected trailing edge.")
            try:
                coincidence = spline.parentSketch.geometricConstraints.addCoincident(end, start)
            except RuntimeError:
                coincidence = None
            if not trailing_edge_matches(spline, target):
                if coincidence:
                    move_point(start, target, spline, protected, coincidence)
                else:
                    move_point(end, target, spline, protected)
    if not trailing_edge_matches(spline, target):
        raise AirfoilError("Fusion could not close the spline at the selected trailing edge.")


def outline_matches(points, targets):
    return len(points) == len(targets) and all(
        point.geometry.distanceTo(target) <= TOLERANCE for point, target in zip(points, targets)
    )


def verify_outline(spline, targets):
    if not outline_matches(fit_points(spline), targets):
        raise AirfoilError("Fusion did not put every fit point at its requested location.")


def signed_area(points):
    # The sign keeps the existing direction of travel around the spline.
    origin = points[0]
    return sum((a.x - origin.x) * (b.y - origin.y) - (b.x - origin.x) * (a.y - origin.y)
               for a, b in zip(points, points[1:]))


def update_spline(spline, leading, trailing, targets, nose_index, previous_nose=None):
    if spline.isFixed or spline.isReference or spline.isLinked or not spline.is2D:
        raise AirfoilError("Select an editable, planar fit-point spline.")
    points = fit_points(spline)
    if signed_area([point.geometry for point in points]) * signed_area(targets) < 0:
        targets = list(reversed(targets))
        nose_index = len(targets) - 1 - nose_index
    if leading in (points[0], points[-1]) or trailing in points[1:-1]:
        raise AirfoilError("Use the spline seam for its trailing point and an interior fit point for its nose.")
    if len(points) < 3:
        insert_point(spline, points, 0, len(points) - 1)
        points = fit_points(spline)
    nose_reference = previous_nose if previous_nose is not None else targets[nose_index]
    nose_point = leading if leading in points else min(
        points[1:-1], key=lambda point: point.geometry.distanceTo(nose_reference)
    )
    protected = dimensioned_points(spline.parentSketch)
    resize_side(spline, nose_point, nose_index, True, protected)
    resize_side(spline, nose_point, len(targets) - 1 - nose_index, False, protected)

    points = fit_points(spline)
    for point, target in zip(points[1:-1], targets[1:-1]):
        move_point(point, target, spline, protected)
    update_trailing_edge(spline, targets[0], protected)
    verify_outline(spline, targets)
    if (leading.geometry.distanceTo(targets[nose_index]) > TOLERANCE
            or trailing.geometry.distanceTo(targets[0]) > TOLERANCE):
        raise AirfoilError("A spline constraint moved a selected chord point.")


def input_signature(resolved, leading, trailing):
    return [*resolved, *[round(value, 9) for point in (leading, trailing)
                         for value in (point.x, point.y, point.z)]]


def save_airfoil(spline, settings, leading, trailing, signature):
    record = {
        "settings": settings, "leading": leading.entityToken, "trailing": trailing.entityToken,
        "applied": signature,
    }
    if not spline.attributes.add(GROUP, ATTRIBUTE, json.dumps(record)):
        raise AirfoilError("Fusion could not store the airfoil settings with the spline.")


def anchor_from_token(design, token, sketch):
    for entity in design.findEntityByToken(token) or ():
        point = fusion.SketchPoint.cast(entity)
        if point and point.isValid and native(point.parentSketch) == sketch:
            return native(point)
    raise AirfoilError("A saved chord point is missing. Select new anchors in Update mode.")


def read_json(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_preferences(app, settings):
    temporary = PREFERENCES.with_name(f"{PREFERENCES.name}.{uuid4().hex}.tmp")
    try:
        temporary.write_text(json.dumps(settings), encoding="utf-8")
        temporary.replace(PREFERENCES)
    except OSError as error:
        app.log(f"Airfoil could not save dialog defaults: {error}")
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass


def listen(event, handler_type, callback, handlers):
    class Handler(handler_type):
        def __init__(self):
            super().__init__()

        def notify(self, args):
            callback(args)

    handler = Handler()
    if not event.add(handler):
        raise RuntimeError("Fusion could not attach an airfoil event handler.")
    handlers.append((event, handler))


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
        if defaults["profile"] not in PROFILES:
            defaults["profile"] = DEFAULTS["profile"]

        self.mode = self.dropdown("mode", "Mode", ("Create", "Update"), defaults["mode"])
        self.spline = self.selection("spline", "Fit-point spline", "Select the spline to update.", "SketchCurves")
        self.leading = self.selection("leading", "Leading edge", "Select the first chord point.", "SketchPoints")
        self.trailing = self.selection("trailing", "Trailing edge", "Select the second chord point.", "SketchPoints")
        self.profile = self.dropdown("profile", "Airfoil", PROFILES, defaults["profile"])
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

    def update_visibility(self):
        update = self.mode.selectedItem.name == "Update"
        if self.spline.isVisible != update:
            self.spline.isVisible = update
        self.spline.setSelectionLimits(int(update), 1)
        self.code.isVisible = self.profile.selectedItem.name == CUSTOM
        self.flip.isEnabled = not self.flip_expression.value.strip()
        self.command.okButtonText = "Update" if update else "Create"

    def settings(self):
        return {
            "mode": self.mode.selectedItem.name, "profile": self.profile.selectedItem.name,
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
        if field.id in ("mode", "profile", "flip_expression"):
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
            COMMAND_ID, "Airfoil", "Create or update a sketch airfoil.", ""
        )
        listen(self.command.commandCreated, core.CommandCreatedEventHandler, self.open_dialog, self.handlers)
        if self.is_addin:
            panel = self.ui.allToolbarPanels.itemById("SketchCreatePanel")
            if not panel:
                raise AirfoilError("Fusion's Sketch Create panel is unavailable.")
            self.button = panel.controls.addCommand(self.command)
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
