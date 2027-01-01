# Handoff: create items and roll tables in world compendiums

**Date:** 2026-12-29
**Project:** ~/devel/foundry-cli
**Status:** not started. Design only.

## Why

The user wanted the Roustabout class (an official Arcane Library PDF, Shadowdark) in their world. The Shadowdark system does not ship it. The CLI could not help: it can read compendiums but not create items, roll tables or packs. As a stopgap, a one-off GM macro built it instead (`~/devel/foundry-homebrew/tools/roustabout/roustabout-macro.js`, gitignored content, not in the module). The goal of this work is that next time an agent can do this with the CLI.

Licensing: class content from Arcane Library PDFs is "personal use only, not for redistribution". It must go into a **world** compendium on the user's server, never into the public foundry-homebrew module or any repo.

## What Shadowdark needs (verified against `third_party/foundryvtt-shadowdark`, system 4.1.0)

- Classes are listed only from compendium packs: `CompendiumsSD._documents("Item", "Class")` iterates `game.packs`. World Items are not seen. So a world pack is required, not just world items.
- Source filter: a doc with `system.source.title === ""` always passes the `sourceFilters` setting.
- A Class item holds UUIDs: `system.talents` (fixed talents), `system.weapons`, `system.armor`, `system.classTalentTable` (RollTable). So the talents and table must exist first and the class refers to their ids. Writes must therefore report created ids.
- Talent table: 2d6, results of `type: "document"` with `documentUuid` pointing at a Talent; several results may share a range (the system uses a `type: "text"` "Choose 1" result to mark a choice). Level-up just draws the table to chat; the player drags a talent into the level-up dialog.
- Talents carry their mechanics as embedded ActiveEffects (e.g. `+1 to Strength` -> effect "Ability Score Improvement (Str)").
- Shadowdarkling importer: finds a class by name across all Item packs, so a world pack works. Rolled talents only import if their bonus key is in the system's `assets/mappings/map-shadowdarkling.json`; we cannot extend that.

## Foundry facts (verified in `~/devel/foundry-homebrew/third_party/foundryvtt`, v14)

- Document ops on a pack: add `"pack": "world.<name>"` to the `modifyDocument` operation (see `docs/foundry-socket-api.md`, "pack"). `Documents.get` already supports this; `create` / `update` / `delete` do not.
- Creating a world pack: socket event `manageCompendium` with `{action: "create", data: {label, type, name?, ownership?}, options: {}}`. GM only. Server side is `World.#C` in `dist/packages/world.mjs`: slugifies `label` into `name` if absent, sets `package = "world"`, errors if `world.<name>` exists. Returns the pack metadata with `id = "world.<name>"`. Client side: `CompendiumCollection.createCompendium` in `public/scripts/foundry.mjs` (~line 28761).
- Pack `ownership` is a `CompendiumOwnershipField` (`common/packages/base-package.mjs:385`), per role. Players need OBSERVER to see a class and draw its talent table.
- Deleting: same event, `action: "delete"`, `data` = the pack name (not the id).

## Proposed work

- [ ] `documents.py`: `create`, `update`, `delete` take `pack=`; keep dry-run and change recording identical.
- [ ] `connection.py`: a call for the `manageCompendium` event (it is not `modifyDocument`, so check how `send` frames events).
- [ ] `pack list`, `pack create --label NAME --type Item|RollTable [--players LEVEL | --public]`. Idempotent: existing pack reports `unchanged`.
- [ ] `item upsert --pack PACK --name NAME --type TYPE --data-file JSON`: match by name inside the pack (never guess on duplicates, see decision 0002), patch semantics (decision 0001). Embedded effects come in the data.
- [ ] `table upsert --pack PACK --name NAME --formula F --results-file JSON`: RollTable with embedded TableResults. Decide how results patch (match on range + name, or replace the result set wholesale; replacing is simpler and a table's results are rarely hand-edited).
- [ ] `item delete`, `table delete` for symmetry.
- [ ] Help text written for agents; MCP tools come from the click tree automatically.
- [ ] Tests against the Docker instance only. Live is read-only for agents (see `CLAUDE.md`): the user runs writes against live.

## Open questions

- Generic `--data-file` vs Shadowdark-aware flags (`--hit-points d4 --weapon Club`). Generic fits "one definition, agent-grade interfaces"; system knowledge, if added, goes under `systems/shadowdark/`.
- Should `item upsert` accept names for UUID fields (resolve "Club" to a gear UUID)? Probably not: the agent can look ids up with `compendium get` and an explicit id never guesses.

## Reference: the Roustabout macro

`~/devel/foundry-homebrew/tools/roustabout/roustabout-macro.js` is a worked example of the exact data a class, its talents and its talent table need. Use it as the fixture shape for tests (with invented content, not the Roustabout text).
