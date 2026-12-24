# Backlog

Práce, která se zrovna nedělá. Priorita je pořadí sekcí; uzavřený ticket se přesouvá do
`BACKLOG.done.md`. Ticket se bere přes `/feature:start BL-<n>`.

## Vysoká priorita

## Střední priorita

### BL-11 — Rozhodnout návrh orchestrace nad více tickety
**Oblast:** architektura · plugins/feature (nebo nový plugin nad ním)

`/feature:start` drží úkol, plán, kód, opravy i řízení v jednom kontextu a stav jen
v konverzaci. Pro jeden ticket to stačí. Story s více funkčními celky nebo celá fáze
ticketů naráz se takhle řídit nedá a orchestrátora dělá člověk ručně.

Směr schválený 2026-12-24: rozšířit vlastní kit podle `docs/plans/claude-sdlc-kit-plan.md`.
Jednotkou je ticket ve vlastním worktree, který projde `/feature:start`, a nad ním orchestrátor,
který tickety jen rozdává, sleduje a slévá.

Rozhodnuto:

- **Vlastní vývoj, ne cizí nástroj.** Cizí software factory slouží jen jako inspirace. Rešerše
  z 2026-12-24 (jen z dokumentace, nic nevyzkoušeno) našla nejblíž ClipboardHealth/groundcrew,
  cskwork/oh-my-symphony a cbeeswax/karkhana; celý záměr nepokrýval žádný z nich.
- **Stav.** Požadavky, plán, rozhodnutí a shrnutí verzovaně v `.sdlc/<ticket>/` ve feature
  větvi. Běhový stav v SQLite mimo git, zapisuje ho nástroj z pluginu `feature`, ne agent.
- **Pořadí.** Vydání 1 důkazy (P01–P04), vydání 2 orchestrace (P07, P10, P08), vydání 3 GUI
  (P05, P06).

Zbývá rozhodnout:

1. **Zachovávat analýzy zrušených ticketů?** Ve feature větvi zmizí s jejím smazáním.
2. **Subtasky v Jiře.** Předběžně až po schválení rozpadu, zdrojem zůstává soubor v gitu.
3. **Více repozitářů.** Předběžně složka ticketu v jednom řídicím repu.

**Pozor:** dřívější řetěz samostatných agentů byl drahý dvěma věcmi — každý commitoval svůj
artefakt zvlášť a každý si repo četl od začátku. Nový návrh se k tomu nesmí vrátit
**Hotovo když:** tři zbývající otázky mají zapsané rozhodnutí a P01–P04 z plánu jsou založené
jako samostatné tickety

## Nízká priorita

<!-- last-id: BL-11 -->
