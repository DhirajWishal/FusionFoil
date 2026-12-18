"""Sample normalized airfoil profiles using standard Python."""

from bisect import bisect_right
from functools import lru_cache
from itertools import accumulate
import math

from . import AirfoilError
from .database import UIUC_PREFIX, coordinates


CUSTOM = "Custom NACA 4-digit"
DAT = "Custom DAT file"
NOSE = (0.0, 0.0)
TAIL = (1.0, 0.0)
TRAILING_EDGE_TOLERANCE = 1e-5  # Fraction of the chord.


@lru_cache(maxsize=1)
def mh60_surfaces():
    # Preserve the interpolation used by previously saved MH 60 airfoils.
    rows = coordinates(UIUC_PREFIX + "mh60")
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
    return cubic_value(y0, y1, width * left_slope, width * right_slope, (u - x0) / width)


def cubic_value(start, end, start_tangent, end_tangent, fraction):
    complement = 1.0 - fraction
    return (complement ** 2 * ((1.0 + 2.0 * fraction) * start + fraction * start_tangent)
            + fraction ** 2 * ((3.0 - 2.0 * fraction) * end - complement * end_tangent))


def limited_slope(left, right):
    return 2.0 * left * right / (left + right) if left * right > 0.0 else 0.0


def section_point(profile, x, upper):
    if x == 0.0 or x == 1.0:
        return x, 0.0
    if profile == "MH 60":
        return x, interpolate_surface(mh60_surfaces()[0 if upper else 1], x)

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


@lru_cache(maxsize=64)
def coordinate_surfaces(points):
    tail_x, tail_y = ((a + b) / 2 for a, b in zip(points[0], points[-1]))
    nose_index = max(range(len(points)), key=lambda index: math.dist(points[index], (tail_x, tail_y)))
    nose_x, nose_y = points[nose_index]
    dx, dy = tail_x - nose_x, tail_y - nose_y
    scale = dx * dx + dy * dy
    if not math.isfinite(scale) or not scale or not 0 < nose_index < len(points) - 1:
        raise AirfoilError("The coordinate file must trace both sides of an airfoil from the trailing edge.")

    normalized = [
        (((x - nose_x) * dx + (y - nose_y) * dy) / scale,
         ((y - nose_y) * dx - (x - nose_x) * dy) / scale)
        for x, y in points
    ]
    # Some files run clockwise. Use upper-to-lower order for every profile.
    area = sum(x1 * y2 - x2 * y1 for (x1, y1), (x2, y2)
               in zip(normalized, normalized[1:] + normalized[:1]))
    if not math.isfinite(area) or not area:
        raise AirfoilError("The coordinate file must enclose an airfoil with nonzero thickness.")
    before_nose = tuple(normalized[nose_index::-1])
    after_nose = tuple(normalized[nose_index:])
    return (after_nose, before_nose) if area < 0 else (before_nose, after_nose)


@lru_cache(maxsize=128)
def surface_interpolation(points):
    # Interpolate both axes over distance so a rounded nose can overhang the chord.
    widths = [math.dist(a, b) for a, b in zip(points, points[1:])]
    distances = tuple(accumulate(widths, initial=0.0))
    secants = [tuple((end - start) / width for start, end in zip(a, b))
               for a, b, width in zip(points, points[1:], widths)]
    tangents = [secants[0]]
    for left, right, left_width, right_width in zip(secants, secants[1:], widths, widths[1:]):
        # The weighted harmonic mean keeps each coordinate within its source span.
        left_weight = 2.0 * right_width + left_width
        right_weight = right_width + 2.0 * left_width
        tangents.append(tuple(
            (left_weight + right_weight) / (left_weight / a + right_weight / b)
            if a * b > 0.0 else 0.0
            for a, b in zip(left, right)
        ))
    return distances, (*tangents, secants[-1])


def sample_surface(points, intervals, taper):
    distances, tangents = surface_interpolation(points)
    tip = points[-1]
    keep_blunt = not taper and math.dist(tip, TAIL) > TRAILING_EDGE_TOLERANCE
    if keep_blunt:
        intervals -= 1  # Reserve one interval from the surface endpoint to the seam.
    samples = [NOSE]
    for index in range(1, intervals):
        fraction = index / intervals
        cosine = (1.0 - math.cos(math.pi * fraction)) / 2.0
        # Keep extra resolution near the ends with a minimum step proportional to 1/N.
        progress = (fraction + cosine) / 2.0
        distance = distances[-1] * progress
        after = bisect_right(distances, distance)
        before = after - 1
        width = distances[after] - distances[before]
        local = (distance - distances[before]) / width
        # Blend the tip correction in gradually so there is no separate cap or kink.
        correction = progress ** 3 if taper else 0.0
        samples.append(tuple(
            cubic_value(a, b, da * width, db * width, local) + correction * (target - source)
            for a, b, da, db, target, source in zip(
                points[before], points[after], tangents[before], tangents[after], TAIL, tip
            )
        ))
    if keep_blunt:
        samples.append(tip)
    samples.append(TAIL)
    return samples


def section_outline(profile, count, flipped, taper=False):
    first = count // 2
    last = count - first

    if isinstance(profile, tuple) or profile.startswith(UIUC_PREFIX):
        points = profile if isinstance(profile, tuple) else coordinates(profile)
        upper, lower = coordinate_surfaces(points)
        if flipped:
            upper, lower = lower, upper
        points = sample_surface(upper, first, taper)[:0:-1] + sample_surface(lower, last, taper)
        if flipped:
            points = [(x, -y) for x, y in points]
        return points, first

    def point(x, upper):
        x, y = section_point(profile, x, upper != flipped)
        return x, -y if flipped else y

    points = [
        point((1.0 + math.cos(math.pi * index / first)) / 2.0, True)
        for index in range(first)
    ]
    points += [
        point((1.0 - math.cos(math.pi * index / last)) / 2.0, False)
        for index in range(last + 1)
    ]
    return points, first
