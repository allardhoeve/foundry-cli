# 1. Upserts change only what they are given

Status: accepted, 2026-12-01 (issue #3)

## Context

An agent keeps the Foundry world in step with campaign notes by re-running
upserts. The GM also changes things in Foundry by hand, most often revealing a
page or journal to the players. `page upsert` used to send every field on every
run: without `--public` it set the page back to `inherit`, and without `--level`
back to level 1. `journal upsert` without `--public` set the journal to `none`.
So re-syncing a page from the notes quietly hid what the GM had revealed.

## Decision

An upsert is a patch. On an existing document it changes only the fields given
and leaves the rest as they are. On a new document an omitted field gets the
default from the table.

| Field | Option | On create | On update if omitted |
|---|---|---|---|
| page content | `--content`, `--content-file` | required | kept: metadata-only updates work |
| what players may do | `--players LEVEL`, `--public` | page `inherit`, journal `none` | kept |
| page level | `--level` | 1 | kept |
| page category | `--category`, `--no-category` | none | kept; `--no-category` clears it |
| page position | `--before`, `--after` | last in its category | kept |
| journal folder | `--folder` | none | kept |
| page title | `--rename NEW` | refused: a rename never creates | kept; `--rename` sets it, same id |

What players may do is set with `--players`, one of Foundry's ownership levels
as a word: `inherit` (pages only), `none`, `limited`, `observer`, `owner`. It
sets `ownership.default`, leaving per-user entries alone. `--public` is a
shorthand for people, the same as `--players observer`. The MCP tools leave it
out, so agents have one parameter with one exact meaning.

A page upsert with nothing to change is a usage error. One that would change
nothing reports `unchanged`, as before.

`hexmap label` already worked this way: `--public/--hidden`, and keep the
label's visibility when neither is given. Drawings have a `hidden` flag, not
ownership levels, so it keeps that pair.

## Why

- Patch semantics are what makes re-running safe (principle 6 in `scope.md`):
  a sync from the notes never undoes a change the GM made in Foundry.
- A flag like `--public` can only say yes or "not given". Its absence cannot
  mean both "keep" and "private". The levels are not a yes/no either: `owner`
  lets players edit, `limited` hides a journal from the sidebar, and a page has
  two kinds of private (`none`, hidden even in a public journal; `inherit`,
  hidden while the journal is). So the exact option is an enum.
- The option is named for whom it is about. "Access" alone did not say whose;
  Foundry's ownership dialog calls the `default` row "All Players".
  `--player NAME=LEVEL` for one player's entry can follow if it is needed.
- `--public[=LEVEL]` with an optional value reads well but is ambiguous on the
  command line (`--public owner`), and would need a parameter that is either
  a boolean or a string in the generated MCP tools.

## Consequences

- To hide something again, give `--players none` (or `inherit` for a page).
  Leaving `--public` off no longer hides anything.
- Output names the field after the option: `players` in list summaries and
  change records (`"fields": {"players": ["inherit", "observer"]}`).
- The Foundry facts behind this are in `foundry-model.md`.
