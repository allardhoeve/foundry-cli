# foundry-cli

CLI for managing Foundry VTT world content via Socket.io. Targets Foundry v14.

## Principles

This tool is agent-first: compact output, no guessing on ambiguous names, idempotent patch-style upserts, private by default, one Click definition behind both the CLI and the MCP server. The full list and the reasoning are in `docs/scope.md`; read it before changing command behaviour.

## Running

```
uv run python foundry.py [COMMAND] --help
```

Credentials are loaded from `.env` (see `.env` for required keys). The active world must match `FOUNDRY_WORLD` — the tool errors clearly if it does not.

## Code layout

`foundry.py` is only the entry script; the code is in `foundry_cli/`. It has a small core, and one module per feature on top of it.

The core, each layer building on the one before:

- `connection.py`: config, login, world check, connect retry, and `send`, the only code that talks to Foundry
- `documents.py`: `get`, `create`, `update` and `delete`, named after Foundry's document actions. Every read and write goes through these. They keep the cache of documents read so far, record what each write changes, and implement `--dry-run`. Embedded documents (pages, categories, drawings) take `parent`, the uuid of the document that holds them, such as `"Scene.<id>"`.
- `lookup.py`: `find` / `one`, the only way to pick a document by name or id: name first, then id; several with the name fail with the candidates
- `render.py`: the json and table renderers
- `commands.py`: `read_command` / `write_command`, the one CLI seam. They hand each command a `Documents` as its first argument.
- `cli.py`: the root click group; it registers each feature's group

The features are `actor.py`, `compendium.py`, `journal.py` and `hexmap/`. `scene.py` holds what is true of any scene (finding one by name, its uuid); `hexmap/` is the hex-map workflow on top of it, with the hex geometry in `hexgrid.py` and text measuring in `textbox.py`. Each holds its operations as plain functions taking a `Documents` (`journal.page_upsert(docs, ...)`), its summaries, and its click `group` with the commands, which only forward to the operations. Features import the core, never the other way round. Game-system knowledge lives apart from Foundry knowledge, in `systems/` (`systems/shadowdark/actor.py`).

A leading underscore means internal to its module, nothing else. Anything another module or a test imports gets a plain name.

## Live Foundry is read-only for agents

`.env` points at the user's live game. Never write to it: no `upsert`, `delete` or `reorder` commands, no `actor image`, no `hexmap` commands other than `list`, no write MCP tools (`*_upsert`, `*_delete`, `journal_page_reorder`, `actor_image`, and every `hexmap_*` tool except `hexmap_list`), and no `create`, `update` or `delete` through `Documents`. This also applies to "just testing" a change or fixing data you found broken. Report what needs changing and let the user do it.

Reads (`list`, `show`, `get`) against live are fine. Anything that writes runs against the Docker test instance (`tests/.env.test`, via `uv run pytest`). The test suite refuses to start unless `FOUNDRY_URL` is localhost (`tests/conftest.py`).

## Data model

A **JournalEntry** is a named container in the Foundry sidebar. Each journal holds:

- **JournalEntryCategory** — named groups that organize pages (tabs/sections in the UI). Created explicitly; pages reference them by id.
- **JournalEntryPage** — content pages (text, image, pdf, video). Each page belongs to at most one category and has a `title.level` (1–6) controlling visual indentation in the page list. Level 1 is top-level; level 2 is indented beneath it.

What players may do is Foundry's ownership level, set with `--players LEVEL` (`--public` is short for `observer`). Pages default to `inherit` (follow the journal), journals to `none`. Foundry facts, including how page and journal levels combine: `docs/foundry-model.md`.

## Command structure

```
foundry actor list [--full]
foundry actor show [--name NAME]   (read-only; Shadowdark attack inputs)
foundry actor image --name NAME [--img PATH] [--token PATH] [--ring | --no-ring]
                    [--random] [--placed]   (round tokens: see its --help)

foundry compendium get UUID                 (read-only; raw JSON)

foundry journal list [--full]
foundry journal upsert  --title NAME [--folder FOLDER] [--players LEVEL | --public]
foundry journal delete  --title NAME

foundry journal category list   --journal NAME [--full]
foundry journal category upsert --journal NAME --name NAME
foundry journal category delete --journal NAME --name NAME

foundry journal page list    --journal NAME [--full]
foundry journal page show    --journal NAME --title NAME [--full]
foundry journal page upsert  --journal NAME --title NAME
                             [--content HTML | --content-file PATH]
                             [--category NAME | --no-category] [--level 1-6]
                             [--players LEVEL | --public]
                             [--before TITLE | --after TITLE]
foundry journal page reorder --journal NAME --title NAME [--title NAME ...]
foundry journal page delete  --journal NAME --title NAME

foundry hexmap init|calibrate|numbers|finish|fog|label|unlabel|list --scene NAME ...
                             (see `foundry hexmap --help` for the workflow)
```

All upsert operations are idempotent patches — safe to re-run, and they change only the options given; omitted fields stay as they are (`docs/decisions/0001-upsert-semantics.md`). Entities are matched by name, or by id when no name matches; a name several documents have fails with their ids and enough detail to tell them apart (`docs/decisions/0002-names-and-ids.md`). Deletes remove exactly one document. An update that would change nothing is not sent and reports `unchanged`.

Every write command takes `--dry-run`: it shows what would change and writes nothing. A write returns `{"dry_run", "changes", "state"}`. Each change is a record such as `{"action": "update", "kind": "page", "id": "…", "name": "Overview", "fields": {"players": ["inherit", "observer"]}}`, and `state` is the document afterwards in the list fields. With `--format table` the same result reads `~ updated page "Overview" (id)` with one indented line per field below it (`players  inherit -> observer`), coloured in a terminal. Deletes do not ask for confirmation.

## MCP server

`foundry_mcp.py` is generated from the CLI: every click command is a tool (`foundry hexmap label` → `hexmap_label`), its help text is the tool description, and a call runs the command in a subprocess. Never hand-write MCP tools; add or change the CLI command. Commands take all input as arguments and options, never stdin; a repeatable option becomes an array parameter. `tests/test_mcp.py` fails if a command has no tool.

## Hex maps and the companion module

`foundry hexmap` draws labels, hex numbers and calibration anchors as Drawings tagged `flags.world.hexmap.kind` = `label` | `number` | `anchor`. The Foundry module in `module/` (released separately via `module-v*` tags) relies on that flag to toggle labels and numbers per user. Change the flag on one side and you must change it on the other: `foundry_cli/hexmap/` and `module/src/hexmap.js`.

Text boxes are sized by measuring with the Shadowdark submodule's font files (`foundry_cli/hexmap/textbox.py`, Pillow). There is one style on purpose (bold, readable zoomed out); don't add presets without asking.

## Images: `visualize.py`

`uv run python visualize.py` paints items, characters, locations and creatures locally with FLUX.2 klein 4B (distilled, 8-bit) through mflux; the `visualize` skill drives it. It is a separate CLI from `foundry.py` and has no MCP tools. Kinds live in `visualize_kinds/<kind>.toml` (template, size, suggested moodbook). Moodbooks (`moodbooks/`) and results (`output/`) stay out of git: the repo is public and Foundry's icons are licensed art. FLUX.2 has no negative prompt in mflux, so templates are worded positively.

## Error handling

- Wrong or inactive world → explicit message naming the active world vs expected
- Authentication failure → explicit message; do not swallow Socket.io errors
- Category not found on `page upsert` → error with the exact `category upsert` command to fix it
- Journal/category/page not found on delete → clear not-found message, exit 1
- Name shared by several documents → fail with the candidates (id plus distinguishing details); never act on the first match

## Output: commands return data, renderers decide the look

Commands never print. A read command (`@read_command`) returns documents, which become a compact summary each (`page list`: `id`, `name`, `type`, `category`, `level`, `players`, `sort`), or the raw documents with `--full`. A write command (`@write_command`) returns its resulting state; the decorator adds the change records `Documents` collected. A renderer then formats the result: `json` (the default when stdout is not a terminal, and the only one MCP tools use) or `table` for people (the default in a terminal), overridden with `--format` or `FOUNDRY_FORMAT`. A command can give the table renderer its own `layout` (see `actor show`). `Documents` records changes as data; wording them is the table renderer's job.

## Conventions (not enforced by the tool)

- One journal per campaign, e.g. `"Revenge of the Ravens — Lore"`
- Categories map to entity types: `Settlements`, `NPCs`, `Factions`, etc.
- Settlement overview pages: level 1. District/sub-pages: level 2.
- Create categories explicitly with `category upsert` before assigning pages.
