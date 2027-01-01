# 2. Names or ids, never the first match

Status: accepted, 2026-12-01 (issue #4)

## Context

Foundry lets several documents have the same name: two journals called
"Lore", two pages titled "Wormden" in one journal, usually a copy or a
doubled import. foundry-cli found documents by name only. Upserts updated
the first match and `journal delete` and `page delete` removed every match,
both against "never guess" (principle 5 in `scope.md`).

## Decision

Every option that names a document takes its name or its id: `--journal`,
`--title`, `--name`, `--category`, `--before`/`--after`, the reorder
`--title`s, `--folder`, `--scene` and `actor show --name`. One rule, in
`foundry_cli/lookup.py`:

1. One document has the name: that one.
2. Several have it: fail. The error lists each with its id and what tells
   them apart (a page's category, level, last change and first words; a
   journal's folder, page count and players), and says to repeat the command
   with the id in place of the name.
3. None has the name: the document with that id.
4. Neither: not found, or on an upsert, create one with that name.

Names are matched within their scope: journals, folders, scenes and actors in
the world; pages and categories within their journal; `--before`/`--after`
within the page's category. Folders are matched case-insensitively, the rest
exactly. Ids are whole Foundry ids; there is no prefix matching.

A delete removes exactly one document. Lists show `id` (including
`hexmap list`, which called it `_id`).

## Why

- Names stay the convenience. Duplicates are rare, so an id is needed only
  after an error that hands it over, or to clean up the stray copy.
- One option per document, taking either, instead of an `--id` twin for every
  option: no new options, the MCP schemas stay as they were, and the fix in
  the error is just "put the id where the name was".
- The id is tried after the name. A Foundry id is 16 random letters and
  digits, so a name that equals another document's id does not happen in
  practice, and the order does not matter.

## Consequences

- An upsert given an id that does not exist (deleted, or from another
  journal) creates a document named after that id. The write reports
  `create`, so it shows. We accept that rather than guess from what a value
  looks like.
- An upsert's `--title`/`--name` only finds the document. Renaming is its
  own option, `page upsert --rename NEW`: it keeps the id (so `@UUID` links
  keep working) and refuses a title another page of the journal already has,
  so names stay unique. Journals and categories have no rename yet.
