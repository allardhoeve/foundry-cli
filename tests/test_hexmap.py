"""hexmap commands against the Docker test instance, on a throwaway hex scene."""

import uuid

import click
import pytest

from foundry_cli import hexmap
from foundry_cli import scene as scenes
from foundry_cli.hexmap import hexgrid as hg
from foundry_cli.hexmap import textbox


@pytest.fixture
def scene(client):
    """A Landel-like hex scene: pointy-top (HEXODDR), size 217, 25% padding."""
    name = f"_pytest_hex_{uuid.uuid4().hex[:8]}"
    [s] = client.create("Scene", [{
        "name": name, "width": 2583, "height": 3632, "padding": 0.25,
        "grid": {"type": 2, "size": 217},
    }])
    yield name
    client.delete("Scene", [s["_id"]])


def _drag_anchors(client, scene_name, true_cal, size=(10, 17)):
    """Simulate the GM dragging each anchor onto its true hex centre."""
    s = hexmap.find_scene(client, scene_name)
    updates = []
    for d in hexmap.drawings(s, "anchor"):
        c, r = hg.parse_hex(d["flags"]["world"]["hexmap"]["hex"])
        x, y = hg.hex_center(true_cal, c, r)
        updates.append({"_id": d["_id"],
                        "x": round(x - d["shape"]["width"] / 2),
                        "y": round(y - d["shape"]["height"] / 2)})
    client.update("Drawing", updates, parent=scenes.uuid(s))


TRUE = {"orientation": "rows", "shifted": "even", "col_step": 217.0,
        "row_step": 0.75 * 217 * 2 / 3 ** 0.5, "origin": [1000.0, 1200.0]}


def _setup(client, scene):
    hexmap.init(client, scene, (10, 17), "even")
    _drag_anchors(client, scene, TRUE)
    return hexmap.calibrate(client, scene)


def test_scene_not_found(client):
    with pytest.raises(click.ClickException, match="not found"):
        hexmap.list_(client, "_pytest_no_such_scene")


def test_init_places_two_hidden_anchor_hexagons(client, scene):
    anchors = hexmap.init(client, scene, (10, 17), "even")
    assert sorted(d["flags"]["world"]["hexmap"]["hex"] for d in anchors) == ["0101", "1017"]
    for d in anchors:
        assert d["hidden"] is True
        assert d["shape"]["type"] == "p"
        assert d["shape"]["width"] == 217


def test_init_keeps_dragged_anchors(client, scene):
    hexmap.init(client, scene, (10, 17), "even")
    _drag_anchors(client, scene, TRUE)
    before = {d["_id"]: (d["x"], d["y"])
              for d in hexmap.drawings(hexmap.find_scene(client, scene), "anchor")}
    hexmap.init(client, scene, (10, 17), "even")
    after = {d["_id"]: (d["x"], d["y"])
             for d in hexmap.drawings(hexmap.find_scene(client, scene), "anchor")}
    assert before == after


def test_label_requires_calibration(client, scene):
    hexmap.init(client, scene, (10, 17), "even")
    with pytest.raises(click.ClickException, match="calibrate"):
        hexmap.label(client, scene, "0507", "Wormden Keep", None, None)


def test_finish_removes_anchors_and_keeps_calibration(client, scene):
    hexmap.init(client, scene, (10, 17), "even")
    with pytest.raises(click.ClickException, match="calibrate"):
        hexmap.finish(client, scene)
    _drag_anchors(client, scene, TRUE)
    hexmap.calibrate(client, scene)
    assert hexmap.finish(client, scene) == 2
    assert hexmap.drawings(hexmap.find_scene(client, scene), "anchor") == []
    assert hexmap.finish(client, scene) == 0          # safe to re-run
    hexmap.label(client, scene, "0507", "Wormden Keep", None, None)


def test_calibrate_recovers_grid(client, scene):
    r = _setup(client, scene)
    cal = r["calibration"]
    assert cal["col_step"] == pytest.approx(217, abs=0.2)
    assert cal["row_step"] == pytest.approx(TRUE["row_step"], abs=0.2)
    assert r["warnings"] == []


def test_calibrate_warns_on_wrong_hex(client, scene):
    hexmap.init(client, scene, (10, 17), "even")
    wrong = dict(TRUE, col_step=180.0)   # anchors one hex short of where they belong
    _drag_anchors(client, scene, wrong)
    assert hexmap.calibrate(client, scene)["warnings"]


def test_label_lifecycle(client, scene):
    _setup(client, scene)
    d = hexmap.label(client, scene, "507", "Wormden Keep", None, None)
    assert d["_created"] and d["hidden"] is True and d["_hex"] == "0507"
    assert d["interface"] is True   # Drawing Role "Information": above the fog

    # Box visibly centred on the label point of 0507, in the label style.
    x, y = hg.label_point(TRUE, 5, 7, "bottom")
    assert textbox.box_centre(d) == pytest.approx((x, y), abs=1)
    assert d["fontFamily"] == "JSL Blackletter"

    hexmap.label(client, scene, "0507", None, True, None)
    assert hexmap.list_(client, scene) == [
        {"hex": "0507", "text": "Wormden Keep", "hidden": False, "id": d["_id"]}]

    # New text keeps visibility and doesn't create a second label.
    hexmap.label(client, scene, "0507", "Wormden (ruined)", None, None)
    [l] = hexmap.list_(client, scene)
    assert (l["text"], l["hidden"]) == ("Wormden (ruined)", False)

    assert hexmap.unlabel(client, scene, "0507") is True
    assert hexmap.list_(client, scene) == []
    assert hexmap.unlabel(client, scene, "0507") is False


def test_label_keeps_manual_position(client, scene):
    _setup(client, scene)
    d = hexmap.label(client, scene, "0507", "Wormden Keep", None, None)
    s = hexmap.find_scene(client, scene)
    client.update("Drawing", [{"_id": d["_id"], "x": 5, "y": 6}], parent=scenes.uuid(s))
    dragged = textbox.box_centre(d | {"x": 5, "y": 6})
    hexmap.label(client, scene, "0507", "Wormden", None, None)
    [moved] = hexmap.drawings(hexmap.find_scene(client, scene), "label")
    # New text, narrower box, same visible centre as where it was dragged.
    assert moved["shape"]["width"] < d["shape"]["width"]
    assert textbox.box_centre(moved) == pytest.approx(dragged, abs=1)


def test_label_update_moves_old_label_above_fog(client, scene):
    _setup(client, scene)
    d = hexmap.label(client, scene, "0507", "Wormden Keep", None, None)
    s = hexmap.find_scene(client, scene)
    client.update("Drawing", [{"_id": d["_id"], "interface": False}], parent=scenes.uuid(s))
    hexmap.label(client, scene, "0507", "Wormden Keep", None, None)
    [l] = hexmap.drawings(hexmap.find_scene(client, scene), "label")
    assert l["interface"] is True


def test_label_off_map(client, scene):
    _setup(client, scene)
    with pytest.raises(click.ClickException, match="off the map"):
        hexmap.label(client, scene, "1101", "Nowhere", None, None)


def test_numbers_and_remove_leave_labels_alone(client, scene):
    _setup(client, scene)
    hexmap.label(client, scene, "0507", "Wormden Keep", None, None)
    assert hexmap.numbers(client, scene) == 170
    assert hexmap.numbers(client, scene) == 170   # re-run replaces, doesn't double
    s = hexmap.find_scene(client, scene)
    numbers = hexmap.drawings(s, "number")
    assert len(numbers) == 170
    assert not any(n["hidden"] for n in numbers)   # numbers aren't secret
    assert all(n["interface"] for n in numbers)    # above the fog
    hexmap.numbers(client, scene, remove=True)
    s = hexmap.find_scene(client, scene)
    assert hexmap.drawings(s, "number") == []
    assert len(hexmap.list_(client, scene)) == 1



def test_fog_sets_up_a_hexcrawl_and_is_idempotent(client, scene):
    s = hexmap.find_scene(client, scene)
    client.create("Token", [{"name": "Party", "x": 0, "y": 0}], parent=scenes.uuid(s))
    client.changes.clear()

    client.dry_run = True
    try:
        hexmap.fog(client, scene, "Party", 1)
    finally:
        client.dry_run = False
    assert [c["action"] for c in client.changes] == ["update", "update"]
    s = hexmap.find_scene(client, scene)
    assert not s.get("flags", {}).get("hexploration")          # dry run wrote nothing

    client.changes.clear()
    warnings = hexmap.fog(client, scene, "Party", 1)
    s = hexmap.find_scene(client, scene)
    assert s["tokenVision"] is True
    assert s["fog"]["mode"] == 2
    assert s["flags"]["hexploration"] == {"enabled": True, "range": 1}
    [token] = s["tokens"]
    assert token["sight"]["enabled"] is True
    assert any("Hexploration module is not active" in w for w in warnings)
    assert any("has no actor" in w for w in warnings)

    client.changes.clear()
    hexmap.fog(client, scene, "Party", None)                   # no --range: keeps 1
    assert [c["action"] for c in client.changes] == ["unchanged", "unchanged"]
    assert hexmap.find_scene(client, scene)["flags"]["hexploration"]["range"] == 1


def test_fog_unknown_token(client, scene):
    with pytest.raises(click.ClickException, match="Token 'Nobody' not found"):
        hexmap.fog(client, scene, "Nobody", None)
