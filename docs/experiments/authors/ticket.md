### BL-90 — Statistics of tokens by project and over time
**Area:** plugins/claude-monitor

The dashboard shows only what runs now. Nobody can see how many tokens a project has cost in total and how it went over time, although
every transcript is still under `~/.claude/projects`.

A third view behind a `statistics` tab, next to sessions and backlog:

- `GET /api/stats?days=<n>` (`days=0` is everything) returns `{"projects": [{"root", "tokens", "output"}], "days": [{"day": "YYYY-MM-DD", "tokens",
  "output"}]}`. `tokens` is input + cache write + cache read + output of `message.usage`, `output` the output alone. Projects from the most expensive, days in order, by local
  calendar day; a day with no work is left out. `days=30` means today and the 29 days before.
- A project is the repository, not the directory: a linked worktree and a subdirectory of the same checkout count into one row. A `cwd` that no longer exists or is in no repository
  is a row of its own.
- Transcripts of subagents and workflows, nested at any depth, belong to the project too.
- The view has tiles with totals, a column chart by day and a table of projects. The range (30 days / 90 days / all) and the metric (all tokens / output only) change all three at once.
- A click on a row of the table highlights the share of that project in the chart.
- The archive has half a gigabyte: a second read takes only what was added since, and the view does not reload it on every tick.

**Watch out:** one API request is written as several consecutive lines with the same `requestId`, each repeating the whole `usage`; a half-written last line of a live transcript must not break anything or get lost
**Done when:** the numbers from `/api/stats` are right for all of the above, both filters move the tiles, the chart and the table, a clicked project is highlighted, and the README of claude-monitor describes the view

