#!/usr/bin/env python3
"""MCP server for Foundry VTT, generated from the foundry CLI.

Every CLI command becomes one MCP tool, so the two never drift apart: add a
command to foundry_cli/cli.py and it is a tool here too. `foundry hexmap label`
becomes `hexmap_label`; its arguments and options become the tool's
parameters; its help text becomes the tool's description. A group's
workflow (its epilog) goes into the server instructions once, and each tool
in that group points there. Calling a tool runs the command in a subprocess.

Generic handling:
  --format        for people; tools always run with json (FOUNDRY_FORMAT=json).
  JSON output     returned without indentation.
  --flag/--other  boolean switches with no default become an optional boolean.
  --opt (multiple) repeatable options become an array parameter.

Run with:
    uv run python foundry_mcp.py

Or register in an MCP client config:
    {"command": "uv", "args": ["run", "python", "/path/to/foundry_mcp.py"]}
"""

import inspect
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

import anyio
import click
from mcp import types
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server

import foundry

CLI_PATH = Path(foundry.__file__).resolve()

INSTRUCTIONS = """\
Tools for a Foundry VTT world: journals, actors, compendiums, and labels on
hex-map scenes. Each tool runs the matching `foundry` CLI command, so help
texts show CLI syntax: `--scene Landel` is the `scene` parameter, and
`foundry hexmap label 0816 "Wormden Keep"` is hexmap_label(hex="0816",
text="Wormden Keep").

Documents are found by name, matched exactly (case-sensitive), or by id when
no name matches. A name several documents share fails with their ids; repeat
the call with the id.

Every write tool takes dry_run and returns {"dry_run", "changes", "state"}.
Each change is {"action": create|update|delete|unchanged, "kind", "id",
"name", "fields": {"field": [old, new]}}; long text shows as {"chars": n}.
"state" is the document afterwards, in the same fields as the list tools."""


def build_instructions(group: click.Group = foundry.cli) -> str:
    """Server instructions: the overview plus each group's workflow, once."""
    parts = [INSTRUCTIONS]

    def walk(cmd: click.Command, path: list[str]):
        if not isinstance(cmd, click.Group):
            return
        if path and cmd.epilog:
            parts.append(f"## foundry {' '.join(path)} workflow\n\n{_clean_help(cmd.epilog)}")
        for name, sub in cmd.commands.items():
            walk(sub, path + [name])

    walk(group, [])
    return "\n\n".join(parts)

# Click parameter names agents never need: --format, and --public where it
# is short for --players observer (hexmap label's --public/--hidden stays).
_HUMAN_ONLY = {"fmt", "public_alias"}


@dataclass
class _Param:
    name: str                 # MCP parameter name
    param: click.Parameter
    schema: dict
    required: bool


@dataclass
class ToolSpec:
    name: str
    path: list[str]           # CLI words, e.g. ["hexmap", "label"]
    description: str
    params: list[_Param] = field(default_factory=list)

    def input_schema(self) -> dict:
        props = {p.name: p.schema for p in self.params}
        required = [p.name for p in self.params if p.required]
        return {"type": "object", "properties": props, "required": required,
                "additionalProperties": False}

    def argv(self, arguments: dict) -> list[str]:
        """CLI arguments for a tool call."""
        args = list(self.path)
        for p in self.params:
            value = arguments.get(p.name)
            if value is None:
                continue
            cp = p.param
            if isinstance(cp, click.Argument):
                args.append(str(value))
            elif cp.is_flag and cp.secondary_opts:          # --public/--hidden
                args.append(_long(cp.opts) if value else _long(cp.secondary_opts))
            elif cp.is_flag:
                if value:
                    args.append(_long(cp.opts))
            elif cp.multiple:
                for v in value:
                    args += [_long(cp.opts), str(v)]
            else:
                args += [_long(cp.opts), str(value)]
        return args


def _long(opts: list[str]) -> str:
    return max(opts, key=len)


def _clean_help(text: str | None) -> str:
    """Click help text, dedented, without its \\b (backspace) no-rewrap markers."""
    lines = [ln for ln in inspect.cleandoc(text or "").splitlines() if ln.strip() != "\b"]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def _schema(p: click.Parameter) -> dict:
    t = p.type
    if isinstance(p, click.Option) and p.is_flag:
        schema = {"type": "boolean"}
    elif isinstance(t, click.Choice):
        schema = {"type": "string", "enum": list(t.choices)}
    elif isinstance(t, click.IntRange):
        schema = {"type": "integer"}
        if t.min is not None:
            schema["minimum"] = t.min
        if t.max is not None:
            schema["maximum"] = t.max
    elif isinstance(t, click.types.IntParamType):
        schema = {"type": "integer"}
    elif isinstance(t, click.types.FloatParamType):
        schema = {"type": "number"}
    else:
        schema = {"type": "string"}
    if getattr(p, "multiple", False):
        schema = {"type": "array", "items": schema, "minItems": 1}
    help_text = getattr(p, "help", None)
    if isinstance(p, click.Option) and p.is_flag and p.secondary_opts:
        help_text = (f"true = {_long(p.opts)}, false = {_long(p.secondary_opts)}, "
                     f"omit to leave as is. {help_text or ''}").strip()
    if help_text:
        schema["description"] = help_text
    return schema


def _param_name(p: click.Parameter) -> str:
    if isinstance(p, click.Argument):
        return (p.metavar or p.name).lower()
    return _long(p.opts).lstrip("-").replace("-", "_")


def build_specs(group: click.Group = foundry.cli) -> list[ToolSpec]:
    """One ToolSpec per leaf command of the CLI."""
    specs = []

    def walk(cmd: click.Command, path: list[str], workflows: list[str]):
        if isinstance(cmd, click.Group):
            # The root group's epilog is the command overview; skip it. Other
            # epilogs are workflows, which live in the server instructions.
            flow = workflows + ([" ".join(path)] if path and cmd.epilog else [])
            for name, sub in cmd.commands.items():
                walk(sub, path + [name], flow)
            return
        spec = ToolSpec(name="_".join(path), path=path, description="")
        for p in cmd.params:
            if p.name in _HUMAN_ONLY:
                continue
            tri_state = isinstance(p, click.Option) and p.is_flag and p.secondary_opts
            spec.params.append(_Param(
                name=_param_name(p), param=p, schema=_schema(p),
                required=bool(p.required) and not tri_state))
        parts = [_clean_help(cmd.help)] + [
            f"Workflow: see 'foundry {w} workflow' in the server instructions."
            for w in workflows]
        spec.description = "\n\n".join(x for x in parts if x)
        specs.append(spec)

    walk(group, [], [])
    return specs


# Seconds a tool call may take before its subprocess is stopped. Generous:
# the CLI has its own, shorter timeouts on every request to Foundry, so this
# only catches a command that hangs anyway.
TOOL_TIMEOUT = 120


def run_tool(spec: ToolSpec, arguments: dict, timeout: float = TOOL_TIMEOUT) -> tuple[bool, str]:
    """Run the CLI command for a tool call. Returns (ok, output)."""
    try:
        proc = subprocess.run([sys.executable, str(CLI_PATH), *spec.argv(arguments)],
                              stdin=subprocess.DEVNULL, capture_output=True, text=True,
                              check=False, timeout=timeout,
                              env=os.environ | {"FOUNDRY_FORMAT": "json"})
    except subprocess.TimeoutExpired:
        writes = any(p.name == "dry_run" for p in spec.params)
        return False, (
            f"foundry {' '.join(spec.path)} was stopped after {timeout:g}s without finishing. " + (
                "Its writes may or may not have been applied; read the documents "
                "before retrying." if writes else "It only reads; it is safe to retry."))
    out = proc.stdout.strip()
    if proc.returncode != 0:
        return False, "\n".join(x for x in (out, proc.stderr.strip()) if x)
    return True, out


def make_server() -> Server:
    specs = {s.name: s for s in build_specs()}
    server = Server("foundry", instructions=build_instructions())

    @server.list_tools()
    async def list_tools() -> list[types.Tool]:
        return [types.Tool(name=s.name, description=s.description,
                           inputSchema=s.input_schema()) for s in specs.values()]

    @server.call_tool()
    async def call_tool(name: str, arguments: dict) -> list[types.TextContent]:
        spec = specs.get(name)
        if spec is None:
            raise ValueError(f"Unknown tool: {name}")
        ok, out = await anyio.to_thread.run_sync(run_tool, spec, arguments or {})
        if not ok:
            raise RuntimeError(out or f"foundry {' '.join(spec.path)} failed")
        try:
            out = json.dumps(json.loads(out), separators=(",", ":"), ensure_ascii=False)
        except ValueError:
            pass   # not JSON: a write's change report
        return [types.TextContent(type="text", text=out or "OK")]

    return server


async def _main():
    server = make_server()
    async with stdio_server() as (read, write):
        await server.run(read, write, server.create_initialization_options())


if __name__ == "__main__":
    anyio.run(_main)
