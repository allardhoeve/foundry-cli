# Scope and principles

## Purpose

foundry-cli helps maintain a Foundry VTT campaign next to the notes in Notion and a short, terse PDF with the campaign setting. An agent reads the notes and keeps the Foundry world in step with them (journals, hex-map labels, actor artwork and tokens, reading actors and compendiums). The GM reviews the result in the Foundry UI.

## Principles

1. **The agent is the primary user.** The CLI is the same interface, usable by a human, but it is designed for an agent first. Human conveniences (aligned tables, confirmation prompts, shell-pipe input) are secondary and must not cost the agent tokens or clarity.
2. **Agent-grade interfaces.** Agents handle long, exact command lines well, so prefer explicit and unambiguous interfaces over ones that are easy to type. Document ids, long options and structured parameters are fine. Names stay as a convenience, and an id is always available as the exact alternative.
3. **One definition.** The Click command tree is the source of truth. The MCP server is generated from it (`foundry_mcp.py`); never hand-write MCP tools.
4. **Help text is the contract.** A command's help text is the tool description the agent sees. Write it for an agent, keep it accurate, and put behaviour rules there rather than only in separate docs.
5. **Never guess.** When a name matches more than one document, fail with the candidates (including ids) and the exact command that fixes it. Do not take the first match.
6. **Idempotent, patch semantics.** Safe to retry and to run in parallel. An upsert changes only the fields it is given; omitted fields are left as they are, so a re-run never undoes a change the GM made in Foundry.
7. **Private by default.** New content is not visible to players. Revealing it is an explicit act.
8. **Compact, verifiable output.** Output is compact by default, with the full raw document behind an explicit option. Writes report the resulting state so the agent need not read back, and a dry-run shows what would change.

## Related

- Live Foundry is read-only for agents: see `CLAUDE.md`.
- Foundry facts (documents, ownership, what players see): `foundry-model.md`.
- The socket protocol: `foundry-socket-api.md`.
- Decisions and why: `decisions/`.
