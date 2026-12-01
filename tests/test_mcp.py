"""The MCP server is generated from the CLI; check the mapping and run it for real."""

import json
import os
import sys
from pathlib import Path

import anyio
import click
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from test_hexmap import _setup, scene  # noqa: F401  (scene is a fixture)

import foundry
import foundry_mcp

SPECS = {s.name: s for s in foundry_mcp.build_specs()}


def _leaf_paths(cmd, path=()):
    if isinstance(cmd, click.Group):
        for name, sub in cmd.commands.items():
            yield from _leaf_paths(sub, path + (name,))
    else:
        yield path


def test_every_cli_command_is_a_tool():
    assert sorted(SPECS) == sorted("_".join(p) for p in _leaf_paths(foundry.cli))


def test_parameters_map_back_to_cli():
    label = SPECS["hexmap_label"]
    assert label.argv({"hex": "816", "text": "Wormden Keep", "scene": "Landel"}) == [
        "hexmap", "label", "816", "Wormden Keep", "--scene", "Landel"]
    assert label.argv({"hex": "816", "scene": "Landel", "public": True})[-1] == "--public"
    assert label.argv({"hex": "816", "scene": "Landel", "public": False})[-1] == "--hidden"


def test_human_only_options_and_repeated_options():
    assert SPECS["hexmap_list"].argv({"scene": "X"}) == ["hexmap", "list", "--scene", "X"]
    for spec in SPECS.values():
        assert "format" not in spec.input_schema()["properties"], spec.name
    assert SPECS["journal_delete"].argv({"title": "X"}) == ["journal", "delete", "--title", "X"]
    assert SPECS["journal_delete"].input_schema()["properties"]["dry_run"]["type"] == "boolean"
    reorder = SPECS["journal_page_reorder"]
    assert reorder.argv({"journal": "J", "title": ["A", "B"]}) == [
        "journal", "page", "reorder", "--journal", "J", "--title", "A", "--title", "B"]
    assert reorder.input_schema()["properties"]["title"]["type"] == "array"


def test_schemas_are_typed():
    props = SPECS["hexmap_label"].input_schema()["properties"]
    assert props["public"]["type"] == "boolean"
    assert props["pos"]["enum"] == ["top", "center", "bottom"]
    page = SPECS["journal_page_upsert"].input_schema()["properties"]
    assert page["players"]["enum"] == ["inherit", "none", "limited", "observer", "owner"]
    assert "public" not in page and "public_alias" not in page   # --public is for people
    level = page["level"]
    assert (level["type"], level["minimum"], level["maximum"]) == ("integer", 1, 6)


def test_hexmap_workflow_is_in_the_instructions_once():
    instructions = foundry_mcp.build_instructions()
    workflow = foundry.cli.commands["hexmap"].epilog.strip().splitlines()[0].strip()
    assert instructions.count(workflow) == 1
    assert "\b" not in instructions
    for name in ("hexmap_label", "hexmap_list"):
        assert workflow not in SPECS[name].description


def test_every_parameter_is_described():
    for spec in SPECS.values():
        for name, schema in spec.input_schema()["properties"].items():
            assert schema.get("description"), f"{spec.name}.{name}"


def _call(tool: str, args: dict) -> tuple[bool, str, list[str]]:
    """Start the real MCP server over stdio, list tools, call one."""
    async def go():
        params = StdioServerParameters(command=sys.executable,
                                       args=[str(Path(foundry_mcp.__file__))],
                                       env=dict(os.environ))
        async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
            await session.initialize()
            names = [t.name for t in (await session.list_tools()).tools]
            result = await session.call_tool(tool, args)
            return not result.isError, result.content[0].text, names
    return anyio.run(go)


def test_mcp_round_trip_hexmap(client, scene):  # noqa: F811
    _setup(client, scene)
    ok, text, names = _call("hexmap_label", {"hex": "816", "text": "Wormden Keep", "scene": scene})
    assert ok, text
    assert "hexmap_label" in names and "journal_page_upsert" in names
    ok, text, _ = _call("hexmap_label", {"hex": "816", "scene": scene, "public": True})
    assert ok, text
    ok, text, _ = _call("hexmap_list", {"scene": scene})
    assert ok
    assert json.loads(text)[0] | {"id": None} == {
        "hex": "0816", "text": "Wormden Keep", "hidden": False, "id": None}


def test_hung_tool_is_stopped(monkeypatch, hung_foundry):
    monkeypatch.setenv("FOUNDRY_URL", hung_foundry)
    ok, text = foundry_mcp.run_tool(SPECS["journal_list"], {}, timeout=1)
    assert not ok and "stopped after 1s" in text and "safe to retry" in text
    ok, text = foundry_mcp.run_tool(SPECS["journal_delete"], {"title": "X"}, timeout=1)
    assert not ok and "may or may not" in text


def test_mcp_errors_come_back_as_tool_errors(client):
    ok, text, _ = _call("hexmap_list", {"scene": "_pytest_no_such_scene"})
    assert not ok
    assert "not found" in text
