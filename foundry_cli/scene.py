"""Scenes: what is true of any Foundry scene, whatever is drawn on it."""

import click

from foundry_cli.documents import Documents


def find(docs: Documents, name: str) -> dict:
    """The one scene with this exact name; fails if there is none or several."""
    scenes = docs.get("Scene")
    matches = [s for s in scenes if s["name"] == name]
    if not matches:
        names = ", ".join(sorted(s["name"] for s in scenes)) or "(none)"
        raise click.ClickException(f"Scene '{name}' not found. Scenes: {names}")
    if len(matches) > 1:
        raise click.ClickException(
            f"{len(matches)} scenes are named '{name}'; rename one so the name is unique")
    return matches[0]


def uuid(scene: dict) -> str:
    """The scene's uuid, the parent of documents embedded in it, such as Drawings."""
    return f"Scene.{scene['_id']}"
