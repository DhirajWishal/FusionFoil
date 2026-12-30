"""Resolve input expressions and persist airfoil settings and defaults."""

from hashlib import sha256
import json
import math
from pathlib import Path
import re
from uuid import uuid4

import adsk.fusion as fusion

from . import AirfoilError
from .database import UIUC_PREFIX, profile_entry
from .fusion_utils import native
from .profiles import CUSTOM, DAT


GROUP = "FusionFoil"
ATTRIBUTE = "Airfoil.v1"
PREFERENCES = Path.home() / ".fusion-airfoil.json"
MIN_POINTS, MAX_POINTS = 9, 121
DEFAULTS = {
    "mode": "Create", "profile": "uiuc:naca2412", "code": "2412",
    "count": "41", "flip": False, "flip_expression": "", "watch": False, "taper": True, "fixed": False,
}


def fit_point_limits(dat_file=None):
    file_count = dat_file.get("coordinate_count") if dat_file else None
    if isinstance(file_count, int) and file_count >= 5:
        return min(MIN_POINTS, file_count), max(MAX_POINTS, file_count)
    return MIN_POINTS, MAX_POINTS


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
    if not isinstance(profile, str):
        raise AirfoilError("Choose an airfoil profile.")
    if profile == CUSTOM:
        code = integer_expression(design, settings["code"], "NACA code", 1, 9999)
        profile = f"{code:04d}"
    elif profile.startswith("NACA "):
        profile = profile[5:]
    if profile == DAT:
        try:
            profile = tuple((float(x), float(y)) for x, y in settings["dat_file"]["points"])
        except (KeyError, TypeError, ValueError) as error:
            raise AirfoilError("Open a .dat file to supply the airfoil coordinates.") from error
        if len(profile) < 5:
            raise AirfoilError("The .dat file has too few airfoil coordinates.")
    elif profile.startswith(UIUC_PREFIX):
        profile_entry(profile)
    elif profile != "MH 60":
        if not re.fullmatch(r"[0-9]{4}", profile):
            raise AirfoilError("Choose an airfoil profile.")
        if profile[2:] == "00" or (profile[0] != "0" and profile[1] == "0"):
            raise AirfoilError("Use nonzero NACA thickness and a camber location for a cambered section.")
    limits = fit_point_limits(settings.get("dat_file") if isinstance(profile, tuple) else None)
    count = integer_expression(design, settings["count"], "Fit points", *limits)
    flip = settings["flip"]
    if settings["flip_expression"]:
        flip = bool(integer_expression(design, settings["flip_expression"], "Flip override", 0, 1))
    # Existing records without this setting retain the supplied tail endpoints.
    taper = bool(settings.get("taper")) and (isinstance(profile, tuple) or profile.startswith(UIUC_PREFIX))
    return profile, count, flip, taper


def input_signature(resolved, leading, trailing):
    profile, count, flip, taper = resolved
    if isinstance(profile, tuple):
        # The coordinates are already stored in settings. Only their digest belongs in the signature.
        profile = "dat:" + sha256(json.dumps(profile, separators=(",", ":")).encode()).hexdigest()
    signature = [profile, count, flip, *[round(value, 9) for point in (leading, trailing)
                                        for value in (point.x, point.y, point.z)]]
    # Keep the chord coordinates at the same offsets in old and new records.
    if taper:
        signature.append(True)
    return signature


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
