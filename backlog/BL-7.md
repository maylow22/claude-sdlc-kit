---
id: BL-7
title: "`.gitignore` nepokrývá `.claude/` ani `.playwright-mcp/`"
status: closed
priority:
area: dluh · .gitignore
branch:
closed: 2026-09-20 · done · main
---

`.gitignore` drží jen `.DS_Store` a `__pycache__/`, ale v pracovním stromu sedí
neignorované `.claude/` (plány a `settings.local.json` s absolutními cestami domovského
adresáře) a `.playwright-mcp/` (snapshoty stránek a konzolové logy z ověřování
v prohlížeči — vykreslený dashboard obsahuje absolutní cesty projektů i výstup agentů).
`origin` je veřejný GitHub, takže jediný `git add -A` to publikuje.

**Pozor:** `.claude/` se nedá ignorovat celé bez rozmyslu — plány v `.claude/plans/`
můžou být něco, co do repa patří. Je to rozhodnutí, co se verzuje, ne řádek k zametení.

## Done when

`git add -A` nemůže publikovat lokální cesty ani snapshoty z prohlížeče,
a to, co se verzovat má, verzované zůstane

**Řešení:** `.gitignore` rozšířený o `.claude/` a `.playwright-mcp/`. Rozhodnutí, které
ticket nechával otevřené, padlo na ignorování celého `.claude/` — plány v `.claude/plans/`
se tedy neverzují, jsou to lokální pracovní materiály.
