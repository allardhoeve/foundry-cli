"""Actors: list them, show what feeds a Shadowdark character's attack rolls,
and set their artwork and token image."""

import io
import random as _random

import click
from PIL import Image, UnidentifiedImageError

from foundry_cli import lookup
from foundry_cli import scene as scenes
from foundry_cli.commands import read_command, write_command
from foundry_cli.documents import Documents
from foundry_cli.systems.shadowdark.actor import attack_inputs, attack_table


def list_(docs: Documents) -> list[dict]:
    return docs.get("Actor")


def show(docs: Documents, name: str | None = None) -> list[dict]:
    """Attack-relevant inputs per Player actor (Shadowdark). Raw values, no math."""
    actors = list_(docs)
    if name is not None:
        actors = [lookup.one(actors, name, "actor", describe=_describe)]
    else:
        actors = [a for a in actors if a.get("type") == "Player"]
    return [attack_inputs(a) for a in sorted(actors, key=lambda a: a["name"])]


# CONST.TOKEN_SHAPES.ELLIPSE_1: a round border and hit area for a placed token.
# A prototype token has no shape; Foundry picks one when a token is placed
# (round on hex grids, square otherwise).
_ELLIPSE = 0


def _describe(a: dict) -> str:
    return f"type {a.get('type')}, {lookup.modified(a)}"


def _art(docs: Documents, path: str) -> bytes:
    """The file at this Data-relative path; fails if the server has none."""
    data = docs.connection.fetch(path)
    if data is None:
        raise click.ClickException(
            f"No file '{path}' on the Foundry server. Paths are relative to "
            "Foundry's Data directory, such as assets/tokens/goblin.png.")
    return data


def _token_files(docs: Documents, token: str, random: bool) -> list[str]:
    """The files a token path stands for: itself, or with random what its
    wildcard matches. Fails if there are none."""
    if random != ("*" in token):
        raise click.UsageError(
            "A wildcard (*) in --token needs --random, and --random needs a wildcard: "
            "--token assets/tokens/goblin_*.png --random.")
    if not random:
        return [token]
    files = docs.connection.browse(token)
    if not files:
        raise click.ClickException(f"No file matches '{token}' on the Foundry server.")
    return files


def image(docs: Documents, name: str, img: str | None = None, token: str | None = None,
          ring: bool | None = None, random: bool = False, placed: bool = False) -> dict:
    """Set an actor's artwork and its prototype token's image. Without ring
    given, the ring follows from the token art: on for square art, off for
    art that is already round. With random, token is a wildcard and each
    token placed gets one of the files it matches. With placed, the tokens
    already on scenes get the new token image and ring too, and a round shape."""
    if random and token is None:
        raise click.UsageError("--random needs --token with a wildcard.")
    if placed and token is None and ring is None:
        raise click.UsageError("--placed needs --token, --ring or --no-ring to copy to the placed tokens.")
    a = lookup.one(list_(docs), name, "actor", describe=_describe)
    update: dict = {"_id": a["_id"]}
    if img is not None:
        _art(docs, img)
        update["img"] = img
    proto: dict = {}
    files: list[str] = []
    if token is not None:
        files = _token_files(docs, token, random)
        data = _art(docs, files[0])
        if ring is None:
            ring = not is_round(data)
        proto |= {"texture": {"src": token}, "randomImg": random}
    if ring is not None:
        proto["ring"] = {"enabled": ring}
    if proto:
        update["prototypeToken"] = proto
    [a] = docs.update("Actor", [update])
    if placed:
        _update_placed(docs, a["_id"], files, ring)
    return _actor_summary(a)


def _update_placed(docs: Documents, actor_id: str, files: list[str], ring: bool | None) -> None:
    """Give every token of the actor on every scene, linked or not, one of
    the token files and the ring, and make it round. Overwrites whatever
    image a token had."""
    for scene in docs.get("Scene"):
        updates = []
        for t in scene.get("tokens") or []:
            if t.get("actorId") != actor_id:
                continue
            u: dict = {"_id": t["_id"], "shape": _ELLIPSE}
            if files:
                u["texture"] = {"src": _random.choice(files)}
            if ring is not None:
                u["ring"] = {"enabled": ring}
            updates.append(u)
        if updates:
            docs.update("Token", updates, parent=scenes.uuid(scene))


def is_round(data: bytes) -> bool:
    """Whether image art is already round: all four corners transparent, as
    on a portrait cut into a circle. Square art has opaque corners."""
    try:
        img = Image.open(io.BytesIO(data)).convert("RGBA")
    except UnidentifiedImageError:
        raise click.ClickException(
            "Cannot read the token image to tell whether it is round. "
            "Pass --ring (square art) or --no-ring (art that is already round).") from None
    w, h = img.size
    corners = [(0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1)]
    return all(img.getpixel(c)[3] < 16 for c in corners)


def _actor_summary(a: dict) -> dict:
    token = a.get("prototypeToken") or {}
    return {"id": a["_id"], "name": a["name"], "type": a.get("type"),
            "folder": a.get("folder"), "img": a.get("img"),
            "token": (token.get("texture") or {}).get("src"),
            "ring": (token.get("ring") or {}).get("enabled", False)}


@click.group("actor")
def group():
    """Read actors, and set their artwork and token image."""


@group.command("list")
@read_command(_actor_summary)
def list_cmd(docs: Documents):
    """List all actors.

    Fields: id, name, type (e.g. Player, NPC), folder (id or null), img (the
    artwork), token (the prototype token's image) and ring (whether Foundry
    draws the token round, inside a ring).
    """
    return list_(docs)


@group.command("show")
@click.option("--name", default=None,
              help="Actor name, exact, or its id. Omit for every actor of type Player.")
@read_command(layout=attack_table)
def show_cmd(docs: Documents, name: str | None):
    """Show what feeds a Shadowdark character's attack rolls.

    Per actor: name, type, level, abilities (base score and the modifier
    computed from it), weapons (type, range, equipped, attack bonuses) and
    every effect whose key touches roll.*, bonuses.*attack* or an ability
    score, with its source item and flags for disabled and not transferred.
    Values are as stored: ability scores are before effects, and effect
    formulas are not evaluated.
    """
    return show(docs, name)


@group.command("image")
@click.option("--name", required=True,
              help="Actor name, exact, or its id. Several actors often share a name "
                   "(19 x Goblin): pass the id.")
@click.option("--img", default=None,
              help="Artwork path, relative to Foundry's Data directory "
                   "(assets/portraits/goblin.png). Any shape.")
@click.option("--token", default=None,
              help="Token image path, relative to Foundry's Data directory. "
                   "With --random, a wildcard: assets/tokens/goblin_*.png.")
@click.option("--ring/--no-ring", default=None,
              help="Draw the token round, inside Foundry's ring. Default with --token: "
                   "on for square art, off for art that is already round.")
@click.option("--random", is_flag=True,
              help="--token is a wildcard; each token placed from now on gets one of "
                   "the files it matches.")
@click.option("--placed", is_flag=True,
              help="Also give the actor's tokens already on scenes the new token image "
                   "(a random one each with --random), the ring and a round shape. "
                   "Overwrites their current image.")
@write_command
def image_cmd(docs: Documents, name: str, img: str | None, token: str | None,
              ring: bool | None, random: bool, placed: bool):
    """Set an actor's artwork and its token image.

    Files must already be on the Foundry server; nothing is uploaded. Each
    path is checked first, also on --dry-run, and a missing file writes nothing.

    Tokens on the map are round. Square art (most portraits) gets Foundry's
    dynamic ring, which crops it into a circle with a frame. Art that is
    already round (a circle with its own border on transparent corners)
    gets no ring, so there is no second ring around the first. The command
    measures which it is from the image's corners; --ring or --no-ring
    overrides that.

    Several actors that differ only in their face: either give each its own
    --token, or give one actor --token with a wildcard and --random so every
    placed token gets a different face. Both are fine; choose.

    Options left out stay as they are. The result's state is the actor in
    the fields of actor list.
    """
    return image(docs, name, img, token, ring, random, placed)
