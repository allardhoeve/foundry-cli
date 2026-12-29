"""actor image: an actor's artwork and token, made round on the map."""

import io
import shutil
import uuid
from pathlib import Path

import click
import pytest
from PIL import Image, ImageDraw

from foundry_cli import actor


def _png(round_: bool, size: int = 64) -> bytes:
    """A square portrait, or the same cut into a circle on transparency."""
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0) if round_ else (200, 150, 100, 255))
    if round_:
        ImageDraw.Draw(img).ellipse((0, 0, size - 1, size - 1), fill=(200, 150, 100, 255))
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def test_square_art_is_not_round():
    assert actor.is_round(_png(round_=False)) is False


def test_art_with_transparent_corners_is_round():
    assert actor.is_round(_png(round_=True)) is True


# Foundry serves its Data directory, which docker/compose.yml mounts from here.
DATA = Path(__file__).parent.parent / "docker" / "data" / "Data"


@pytest.fixture(scope="module")
def art():
    """Data-relative paths of art on the test server: a square portrait, and
    three round tokens matching faces/round_*.png."""
    folder = f"assets/_pytest_{uuid.uuid4().hex[:8]}"
    (DATA / folder / "faces").mkdir(parents=True)
    paths = {"square": f"{folder}/square.png"}
    (DATA / paths["square"]).write_bytes(_png(round_=False))
    for i in (1, 2, 3):
        (DATA / folder / "faces" / f"round_{i}.png").write_bytes(_png(round_=True))
    paths |= {"round": f"{folder}/faces/round_1.png", "faces": f"{folder}/faces/round_*.png"}
    yield paths
    shutil.rmtree(DATA / folder)


@pytest.fixture
def npc(client):
    """A throwaway NPC; yields its id."""
    [a] = client.create("Actor", [{"name": f"_pytest_{uuid.uuid4().hex[:8]}", "type": "NPC"}])
    yield a["_id"]
    client.delete("Actor", [a["_id"]])


def _actor(client, actor_id):
    return next(a for a in client.get("Actor") if a["_id"] == actor_id)


def test_square_token_art_gets_a_ring(client, art, npc):
    state = actor.image(client, npc, token=art["square"])
    assert state["token"] == art["square"]
    assert state["ring"] is True
    token = _actor(client, npc)["prototypeToken"]
    assert token["texture"]["src"] == art["square"]
    assert token["ring"]["enabled"] is True


def test_round_token_art_gets_no_second_ring(client, art, npc):
    actor.image(client, npc, token=art["square"])
    assert actor.image(client, npc, token=art["round"])["ring"] is False


def test_ring_flag_overrides_what_the_art_says(client, art, npc):
    assert actor.image(client, npc, token=art["round"], ring=True)["ring"] is True


def test_artwork_is_only_the_image(client, art, npc):
    state = actor.image(client, npc, img=art["square"])
    assert state["img"] == art["square"]
    assert state["ring"] is False


def test_missing_file_is_refused_and_nothing_written(client, art, npc):
    before = _actor(client, npc)
    with pytest.raises(click.ClickException, match="No file 'assets/nope.png'"):
        actor.image(client, npc, img=art["square"], token="assets/nope.png")
    assert _actor(client, npc)["img"] == before["img"]


def test_random_faces_from_a_wildcard(client, art, npc):
    state = actor.image(client, npc, token=art["faces"], random=True)
    assert state["token"] == art["faces"]
    assert state["ring"] is False                       # the faces are round
    assert _actor(client, npc)["prototypeToken"]["randomImg"] is True


def test_a_wildcard_that_matches_nothing_is_refused(client, art, npc):
    with pytest.raises(click.ClickException, match="No file matches"):
        actor.image(client, npc, token=art["faces"].replace("round_", "nope_"), random=True)


def test_wildcard_and_random_go_together(client, art, npc):
    with pytest.raises(click.UsageError, match="--random"):
        actor.image(client, npc, token=art["faces"])
    with pytest.raises(click.UsageError, match="wildcard"):
        actor.image(client, npc, token=art["square"], random=True)


def test_a_single_image_switches_random_off(client, art, npc):
    actor.image(client, npc, token=art["faces"], random=True)
    actor.image(client, npc, token=art["square"])
    assert _actor(client, npc)["prototypeToken"]["randomImg"] is False


@pytest.fixture
def square_scene(client, npc):
    """A square-grid scene with two tokens of the NPC and one of another
    actor; yields the scene id."""
    [other] = client.create("Actor", [{"name": f"_pytest_{uuid.uuid4().hex[:8]}", "type": "NPC"}])
    [s] = client.create("Scene", [{"name": f"_pytest_{uuid.uuid4().hex[:8]}",
                                   "width": 1000, "height": 1000, "grid": {"type": 1, "size": 100}}])
    mystery = "icons/svg/mystery-man.svg"
    client.create("Token", [
        {"actorId": npc, "x": 0, "y": 0, "texture": {"src": mystery}},
        {"actorId": npc, "x": 100, "y": 0, "texture": {"src": mystery}},
        {"actorId": other["_id"], "x": 200, "y": 0, "texture": {"src": mystery}},
    ], parent=f"Scene.{s['_id']}")
    yield s["_id"]
    client.delete("Scene", [s["_id"]])
    client.delete("Actor", [other["_id"]])


def _tokens(client, scene_id, actor_id):
    scene = next(s for s in client.get("Scene") if s["_id"] == scene_id)
    return [t for t in scene["tokens"] if t["actorId"] == actor_id]


def test_placed_tokens_left_alone_by_default(client, art, npc, square_scene):
    actor.image(client, npc, token=art["square"])
    assert {t["texture"]["src"] for t in _tokens(client, square_scene, npc)} == {"icons/svg/mystery-man.svg"}


def test_placed_tokens_get_the_new_round_token(client, art, npc, square_scene):
    actor.image(client, npc, token=art["square"], placed=True)
    mine = _tokens(client, square_scene, npc)
    assert [t["texture"]["src"] for t in mine] == [art["square"]] * 2
    assert all(t["ring"]["enabled"] for t in mine)
    assert all(t["shape"] == 0 for t in mine)           # CONST.TOKEN_SHAPES.ELLIPSE_1
    scene = next(s for s in client.get("Scene") if s["_id"] == square_scene)
    others = [t for t in scene["tokens"] if t["actorId"] != npc]
    assert others[0]["texture"]["src"] == "icons/svg/mystery-man.svg"


def test_placed_tokens_each_get_a_random_face(client, art, npc, square_scene):
    actor.image(client, npc, token=art["faces"], random=True, placed=True)
    faces = {art["faces"].replace("*", str(i)) for i in (1, 2, 3)}
    assert all(t["texture"]["src"] in faces for t in _tokens(client, square_scene, npc))


def test_placed_needs_something_to_copy(client, art, npc):
    with pytest.raises(click.UsageError, match="--placed"):
        actor.image(client, npc, img=art["square"], placed=True)


def test_dry_run_checks_paths_and_writes_nothing(client, art, npc, square_scene):
    client.changes.clear()                               # the fixtures' writes
    client.dry_run = True
    try:
        with pytest.raises(click.ClickException, match="No file"):
            actor.image(client, npc, token="assets/nope.png")
        actor.image(client, npc, token=art["square"], placed=True)
        records = list(client.changes)
    finally:
        client.dry_run = False
        client.changes.clear()
    assert [r["kind"] for r in records] == ["actor", "token", "token"]
    assert records[0]["fields"]["prototypeToken.ring.enabled"] == [False, True]
    assert _actor(client, npc)["prototypeToken"]["ring"]["enabled"] is False
