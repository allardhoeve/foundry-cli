"""Scenes: what is true of any Foundry scene, whatever is drawn on it."""

import click

from foundry_cli import lookup
from foundry_cli.documents import Documents


def _describe(s: dict) -> str:
    active = "active, " if s.get("active") else ""
    return f"{active}{s.get('width')}x{s.get('height')} px, {lookup.modified(s)}"


def find(docs: Documents, name: str) -> dict:
    """The scene with this exact name, or this id; fails if none or several
    have the name."""
    scenes = docs.get("Scene")
    scene = lookup.find(scenes, name, "scene", describe=_describe)
    if scene is None:
        names = ", ".join(sorted(s["name"] for s in scenes)) or "(none)"
        raise click.ClickException(f"Scene '{name}' not found. Scenes: {names}")
    return scene


def uuid(scene: dict) -> str:
    """The scene's uuid, the parent of documents embedded in it, such as Drawings."""
    return f"Scene.{scene['_id']}"
