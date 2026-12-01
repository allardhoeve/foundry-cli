# The Foundry model

Facts about Foundry v14 that foundry-cli relies on, checked against the Foundry
source (`resources/app/common` and `client` in the Docker test image). How to
talk to Foundry is in `foundry-socket-api.md`; what the tool does with these
facts is in `decisions/`.

## Documents

Top-level documents (Actor, Item, JournalEntry, Scene, Folder, ...) live in the
world. Embedded documents live inside one: a JournalEntry holds its
JournalEntryPages and JournalEntryCategories, a Scene holds its Drawings,
Tokens, Notes and so on. An embedded document is written with the `parentUuid`
of its parent, such as `JournalEntry.<id>`.

A **JournalEntry** is a named container in the sidebar. Its **categories** are
named groups of pages (sections in the journal sheet); a page refers to at most
one by id, or has `category: null`. Its **pages** carry `title.level` (1–6,
indentation in the page list) and `sort` (order; foundry-cli numbers in steps
of 100000).

## What players may see or do

Foundry has two mechanisms, depending on the document type.

**Ownership levels.** Actor, Item, JournalEntry, JournalEntryPage, Scene,
Playlist, RollTable, Macro, Cards, Region and CombatantGroup have an
`ownership` field:

```json
{"default": 0, "<userId>": 3}
```

`default` applies to every user not listed by id. The levels:

| Value | Name | foundry-cli word | Meaning |
|------:|------|------------------|---------|
| `-1` | `INHERIT` | `inherit` | Use the parent document's level. Embedded documents only. |
| `0` | `NONE` | `none` | No access. |
| `1` | `LIMITED` | `limited` | Type-dependent; for an actor, its name and image but not the sheet. |
| `2` | `OBSERVER` | `observer` | Can view. |
| `3` | `OWNER` | `owner` | Can view and edit. |

A user's level on a document (`ClientDocument.getUserLevel`): their own entry,
else `default`, else `NONE`. On an embedded document, `INHERIT` resolves to the
parent's level; a top-level document can never inherit. GMs always have `OWNER`
and banned users `NONE`, whatever the field says. A player character is an
Actor whose ownership gives its player `OWNER`.

**A `hidden` flag.** Canvas objects (Token, Tile, Drawing, Region, AmbientLight,
AmbientSound) and Combatant have `hidden: true|false` instead: hidden ones are
seen only by GMs. foundry-cli's hex-map labels are Drawings.

**Neither.** Folder, JournalEntryCategory, ChatMessage (which whispers
instead) and User have no per-document visibility. A User has a `role`
(player, trusted, assistant, GM): what that person may do, not who may see it.

## Journals and pages for players

- A journal shows in a player's sidebar only at `OBSERVER` or above
  (`JournalEntry.visible`). `LIMITED` on a journal hides it like `NONE`.
- In the journal sheet, a page shows to a player at `OBSERVER` or above on the
  page (`JournalEntryPageSheet` `viewPermission`); a page set to `INHERIT`
  takes the journal's level.
- So with the journal at `OBSERVER`, an `INHERIT` page is visible and a `NONE`
  page is hidden. With the journal at `NONE`, an `OBSERVER` page is visible only
  when the player opens the journal some other way: a link, a map Note (which
  grants temporary `OBSERVER`), or the GM showing it to them.
- Categories and folders have no permissions of their own.

## Defaults

A new JournalEntry has `ownership.default` `NONE` (Foundry may omit the field
when it is the default). A new JournalEntryPage has `INHERIT`.
