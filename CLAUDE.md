# CLAUDE.md

The working conventions for PDA-Next live in [`AGENTS.md`](AGENTS.md), the tool-agnostic file read
by Claude Code, Codex, OpenCode and other coding agents. This file exists only for tools that look
for `CLAUDE.md` specifically; keep it in sync by editing `AGENTS.md`, not this one.

The line below imports `AGENTS.md` whole, so Claude Code has all of it in context from the start of
every session. A pointer alone is not enough: a session that never opens `AGENTS.md` breaks rules it
states plainly.

@AGENTS.md
