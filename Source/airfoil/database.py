"""Read bundled and local airfoil coordinate files."""

from dataclasses import dataclass
from functools import lru_cache
import math
from pathlib import Path

from . import AirfoilError


ADDIN_DIRECTORY = Path(__file__).resolve().parents[1]
# In a checkout the Database folder sits beside Source. In Fusion it sits beside the entry script.
DATA_DIRECTORY = (ADDIN_DIRECTORY.parent if ADDIN_DIRECTORY.name == "Source" else ADDIN_DIRECTORY) / "Database"
UIUC_PREFIX = "uiuc:"
# The assembly has three separate elements. The cowl file is a single surface.
UNSUPPORTED = {"30p-30n", "naca1"}


def search_key(text):
    return "".join(char for char in text.casefold() if char.isalnum())


@dataclass(frozen=True)
class Profile:
    identifier: str
    path: Path
    label: str
    search_text: str


def data_lines(raw):
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("cp1252", errors="replace")
    for line in text.splitlines():
        line = line.split("#", 1)[0].strip(" \t\x1a")
        if line:
            yield line


@lru_cache(maxsize=1)
def catalog():
    profiles = {}
    try:
        for path in sorted(DATA_DIRECTORY.iterdir(), key=lambda file: file.name.casefold()):
            key = path.stem.casefold()
            if path.suffix.casefold() != ".dat" or key in UNSUPPORTED or not path.is_file():
                continue
            name = " ".join(next(data_lines(path.read_bytes()), key).split())
            label = f"{name} ({key})"
            identifier = UIUC_PREFIX + key
            if identifier in profiles:
                raise AirfoilError(f"The UIUC database has duplicate profile filenames for {key}.dat.")
            profiles[identifier] = Profile(identifier, path, label, search_key(label))
    except OSError as error:
        raise AirfoilError("Copy the Database folder beside FusionFoil.py.") from error
    if not profiles:
        raise AirfoilError("The Database folder contains no airfoil coordinate files.")
    return profiles


def profile_entry(identifier):
    entry = catalog().get(identifier)
    if entry is None:
        filename = identifier[len(UIUC_PREFIX):]
        raise AirfoilError(f"The UIUC database does not contain a selectable {filename} profile.")
    return entry


def search_profiles(entries, query):
    terms = [key for word in query.split() if (key := search_key(word))]
    matches = [entry for entry in entries if all(term in entry.search_text for term in terms)]
    if terms:
        exact = search_key(query)
        matches.sort(key=lambda entry: search_key(entry.identifier[len(UIUC_PREFIX):]) != exact)
    return matches


def coordinate_pair(line):
    x, y = map(float, line.replace(",", " ").split())
    return x, y


def distinct_coordinates(rows, label):
    points = []
    for x, y in rows:
        if not (math.isfinite(x) and math.isfinite(y)):
            raise ValueError("Non-finite coordinate")
        if not points or (x, y) != points[-1]:
            points.append((x, y))
    if len(points) < 5:
        raise AirfoilError(f"{label} has too few airfoil coordinates.")
    return tuple(points)


def read_dat(path):
    """Return the ordered outline and the coordinate row count in the file."""
    if path.suffix.casefold() != ".dat":
        raise AirfoilError("Choose a .dat airfoil coordinate file.")
    try:
        lines = data_lines(path.read_bytes())
        first = next(lines)
        try:
            first_pair = coordinate_pair(first)
        except ValueError:
            rows = list(map(coordinate_pair, lines))  # An optional airfoil name precedes the coordinates.
        else:
            rows = [first_pair, *map(coordinate_pair, lines)]
        if rows:
            upper, lower = rows[0]
            if upper >= 2 and lower >= 2 and upper.is_integer() and upper + lower == len(rows) - 1:
                # Lednicer lists each surface from nose to tail. Join them at the nose.
                split = 1 + int(upper)
                rows = rows[1:split][::-1] + rows[split:]
        return distinct_coordinates(rows, path.name), len(rows)
    except AirfoilError:
        raise
    except OSError as error:
        raise AirfoilError(f"Could not open {path.name}. {error.strerror or ''}".rstrip()) from error
    except (StopIteration, ValueError) as error:
        message = f"Could not read {path.name}. Expected two finite numbers per coordinate row."
        raise AirfoilError(message) from error


@lru_cache(maxsize=64)
def coordinates(identifier):
    entry = profile_entry(identifier)
    try:
        lines = data_lines(entry.path.read_bytes())
        next(lines)  # The first data line is the name.
        return distinct_coordinates(map(coordinate_pair, lines), entry.label)
    except AirfoilError:
        raise
    except (OSError, StopIteration, ValueError) as error:
        raise AirfoilError(f"Could not read coordinates for {entry.label}.") from error
