"""Place airfoil profiles on a sketch chord and edit fit-point splines."""

import math

import adsk.core as core
import adsk.fusion as fusion

from . import AirfoilError
from .profiles import section_outline


TOLERANCE = 1e-6  # Fusion sketch lengths are in cm.


def outline(profile, count, flipped, taper, nose, tail):
    dx, dy = tail.x - nose.x, tail.y - nose.y
    if max(abs(nose.z), abs(tail.z)) > TOLERANCE:
        raise AirfoilError("Select chord points on the sketch plane.")
    if math.hypot(dx, dy) <= TOLERANCE:
        raise AirfoilError("The leading and trailing edge points must be distinct.")

    section, nose_index = section_outline(profile, count, flipped, taper)
    points = [
        core.Point3D.create(nose.x + dx * x - dy * y, nose.y + dy * x + dx * y, 0)
        for x, y in section
    ]
    if any(a.distanceTo(b) <= TOLERANCE for a, b in zip(points, points[1:])):
        raise AirfoilError("Fit points are too close together. Use fewer points or a longer chord.")
    return points, nose_index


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
    # Split the largest physical gap. Equal parameter intervals can represent very different lengths.
    gap = max(
        range(first, last), key=lambda index: points[index].geometry.distanceTo(points[index + 1].geometry)
    )
    parameters = []
    for index in (gap, gap + 1):
        if index == 0 or index == len(points) - 1:
            parameters.append(start if index == 0 else end)
        else:
            ok, parameter = evaluator.getParameterAtPoint(points[index].geometry)
            if not ok:
                raise AirfoilError("Fusion could not locate an existing fit point on the spline.")
            parameters.append(parameter)
    low, high = parameters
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
    return (not spline.isClosed and start.geometry.distanceTo(target) <= TOLERANCE
            and end.geometry.distanceTo(target) <= TOLERANCE
            and (start == end or spline.geometry.isClosed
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


def set_spline_fixed(spline, fixed):
    if spline.isFixed != fixed:
        spline.isFixed = fixed
        if spline.isFixed != fixed:
            action = "fix" if fixed else "unfix"
            raise AirfoilError(f"Fusion could not {action} the spline.")


def update_spline(spline, leading, trailing, targets, nose_index, previous_nose=None, *, fixed=None):
    """Reshape a spline, preserving its current fixed state for automatic refreshes."""
    if spline.isReference or spline.isLinked or not spline.is2D:
        raise AirfoilError("Select an editable, planar fit-point spline.")
    was_fixed = spline.isFixed
    try:
        set_spline_fixed(spline, False)
        _reshape_spline(spline, leading, trailing, targets, nose_index, previous_nose)
        set_spline_fixed(spline, was_fixed if fixed is None else fixed)
    except Exception:
        set_spline_fixed(spline, was_fixed)
        raise


def _reshape_spline(spline, leading, trailing, targets, nose_index, previous_nose):
    if spline.isClosed:
        spline.isClosed = False  # A periodic joint forces both trailing tangents to agree.
        if spline.isClosed:
            raise AirfoilError("Fusion could not open the periodic spline at the trailing edge.")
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
