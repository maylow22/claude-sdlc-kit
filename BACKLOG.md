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

Směr z diskuze, zatím neschválený: jednotkou je ticket ve vlastním worktree, který projde
dnešním `/feature:start`, a nad ním orchestrátor, který tickety jen rozdává, sleduje a slévá.

Otevřené otázky:

1. **Kde žije stav.** Návrh: zadání a byznysový stav v Jiře; analýza, schválený plán,
   rozhodnutí a závěrečné shrnutí verzovaně ve složce podle ID ticketu; běhový stav mimo git,
   sdílený všemi worktrees, zapisuje ho nástroj, ne agent.
2. **Kde žije složka ticketu.** Návrh: feature větev u jednoho repa, řídicí repo u více rep.
3. **Zachovávat analýzy zrušených ticketů?** Ve feature větvi zmizí s jejím smazáním.
4. **Výstup analytika.** Návrh: nejdřív soubor v gitu, subtasky v Jiře až po schválení.
5. **Vlastní vývoj, nebo existující nástroj.** Rešerše z 2026-12-24 (jen
   z dokumentace, nic nevyzkoušeno): nejblíž jsou ClipboardHealth/groundcrew (rozdávání
   ticketů do worktrees), cskwork/oh-my-symphony (totéž s webovým boardem) a
   cbeeswax/karkhana (celá factory s rozpadem; bez Bitbucketu, Jira neověřená naostro).
6. **Další krok:** návrhový dokument, nebo prototyp (nástroj na stav, 2–3 tickety paralelně,
   fronta dotazů). GUI až nakonec.

**Pozor:** dřívější řetěz samostatných agentů byl drahý dvěma věcmi — každý commitoval svůj
artefakt zvlášť a každý si repo četl od začátku. Nový návrh se k tomu nesmí vrátit
**Hotovo když:** každá ze šesti otázek má zapsané rozhodnutí a na ně navazují tickety
k realizaci, nebo je zapsané, že se vlastní orchestrace stavět nebude a proč

## Nízká priorita

<!-- last-id: BL-11 -->
