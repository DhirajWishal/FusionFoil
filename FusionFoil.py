"""Autodesk Fusion entry point for the repository layout."""

from pathlib import Path

from .Source import lifecycle


def run(context):
    lifecycle.run(context, manifest_path=Path(__file__).with_suffix(".manifest"))


def stop(context):
    lifecycle.stop(context)
