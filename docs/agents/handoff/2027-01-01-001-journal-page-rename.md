# Handoff: rename a journal page

**Date:** 2027-01-01
**Project:** ~/devel/foundry-cli
**From:** the Claude in ~/devel/shadowdark-campaigns
**Status:** not started.

## Why

The `sync-foundry` skill in shadowdark-campaigns keeps the player journal "Landel" in line with Notion. On its first run, it had to rename two pages:

- "The Old Lighthouse (1003)" → "The Old Lighthouse". This one is urgent. The campaign rule is that no hex number appears until the party reaches a place, and this title gives the location away.
- "The Saltmarket - Artisan" → "The Saltmarket - Market".

It couldn't. `journal page upsert --title` (`foundry_cli/journal.py:157`, `page_upsert`) uses the title only to **find** the page. There is no way to set a new `name` on an existing page. Deleting the page and creating it again would give it a new id, which breaks every `@UUID[JournalEntry.….JournalEntryPage.…]` link to it from other pages. So the user has to rename the pages by hand in Foundry for now.

## Proposed change

Add `--rename NEW` to `journal page upsert`. MCP: `journal_page_upsert(..., rename=...)`.

- Find the page by `--title` (title or id) as now, then set `name` to NEW.
- Refuse if the page does not exist. A rename never creates a page.
- Refuse if another page in the same journal already has the name NEW, so lookups by name stay unique (decision 0002).
- It shows up in the `changes` output as `"name": [old, new]`, and `--dry-run` works as for any other field.

Please check whether `journal upsert` and `journal category upsert` have the same gap. A `--rename` on those would follow the same pattern. This handoff doesn't need them.

## Test case

Use the dev world. Create a page "Rename Me (1)". Link to it from a second page with `@UUID[...]`. Run `journal page upsert --journal X --title "Rename Me (1)" --rename "Rename Me"`. The page keeps its id, the link on the second page still resolves and shows the new name, and `page list` shows "Rename Me".

## After it lands

Tell the user. The shadowdark-campaigns Claude will rename the two pages above, unless the user has already done it by hand.
