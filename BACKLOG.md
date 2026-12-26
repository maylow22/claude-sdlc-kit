# Backlog

Práce, která se zrovna nedělá. Priorita je pořadí sekcí; uzavřený ticket se přesouvá do
`BACKLOG.done.md`. Ticket se bere přes `/feature:start BL-<n>`.

## Vysoká priorita

### BL-13 — Požadavky a scénáře u každého ticketu
**Oblast:** workflow · plugins/feature

`Done when` je dnes jedna věta, kterou nikdo nerozpadá. Část zadání se může ztratit mezi plánem
a kódem a přijde se na to až po merge. Patří sem schéma FR/AC, složka `.sdlc/<ticket>/`, rozpad
zadání a kontrola pokrytí v plan review.
Podrobnosti jsou v `docs/plans/claude-sdlc-kit-plan.md` pod P01.

**Hotovo když:** každý nový ticket měnící chování má nejméně jeden FR a AC, nepokrytá část
`Done when` i přidaný předpoklad jsou vidět a změna textu projde bez scénářů

### BL-14 — Uložený stav běhu a ověřený výsledek agentů
**Oblast:** workflow · plugins/feature

Stav běhu žije jen v konverzaci. Po pádu session se nedá navázat a factory ani GUI nemají
co číst. Patří sem SQLite mimo git, revize, výsledky a CLI jako jediný zapisovatel. Do stavu patří
i ID session, dotaz s možnostmi a zámek ticketu. Závisí na BL-13.

Dnešní kontrolní agenti vrátí výsledek jako JSON, hook ho ověří a uloží. Testy zapíše nástroj, který
je spustil. Kroky hlavního agenta (plán, kód, opravy) tady ještě hlásí sám přes CLI, spolehlivě je
zachytí až BL-25. Další krok nezačne, dokud předchozí nemá uložený výsledek.
Pokusy jsou v `docs/experiments/README.md`, podrobnosti v `docs/plans/claude-sdlc-kit-plan.md` pod P02.

**Pozor:** stav zapisuje nástroj, ne agent; claude-monitor databázi jen čte. Pokusy zkoušely hook jen
na forcích, u čistých agentů je potřeba ho ověřit
**Hotovo když:** každý kontrolní agent vrací ověřený JSON a neplatný výsledek se neuloží, dva worktrees
stejného projektu se nepletou, po restartu lze běh obnovit, krok bez uloženého výsledku nepustí další
a po konci běhu je přerušený a každý pokus kroku má uložený výstup a důvod návratu; schéma počítá
s tokeny a otiskem diffu, jejich sběr přijde až s BL-20

### BL-25 — Plán, kód a opravy jako fork
**Oblast:** workflow · plugins/feature

Hlavní agent drží analýzu, plán, kód i opravy v jednom kontextu. Hranice těchto kroků zná jen z toho,
co sám nahlásí, a hlášení může zapomenout. Plán, kód a opravy proto poběží jako fork: začne s dosavadní
konverzací i její cache a začátek i konec zapíše stejný hook jako u kontrolních agentů. Hlavní agent
udělá analýzu, mluví s člověkem a kroky spouští. Opravy dostane agent, který psal kód. Závisí na BL-14.
Pokusy jsou v `docs/experiments/README.md`, podrobnosti v `docs/plans/claude-sdlc-kit-plan.md` pod P13.

**Pozor:** kontroly forkem být nesmí, zdědily by důvody autora. Na malém ticketu forky neušetřily,
důvodem je spolehlivý stav
**Hotovo když:** plán, kód a opravy běží ve forku a zapíšou se bez hlášení hlavního agenta, fork bez názvu
kroku nebo mimo pořadí se nespustí, dotaz z forku dojde k člověku a odpověď zpět témuž agentovi
a zabitý běh jde po obnovení dokončit

### BL-24 — Založení projektu: audit a náprava
**Oblast:** workflow · plugins/feature

Kit dnes předpokládá, že projekt má testy, pravidla a dokumentaci, a nikdo to neověří. Když chybí,
E2E se potichu přeskočí a výchozí běh z BL-15 by končil jako BLOCKED, protože přípravný příkaz nemá
kdo zjistit. Patří sem skill `/feature:setup` (pracovní název), agent pro audit a schéma výsledku:
agent zjišťuje, skill se ptá, drobnosti udělá hned a větší práci založí jako tickety. Závisí na
BL-14.
Podrobnosti jsou v `docs/plans/claude-sdlc-kit-plan.md` pod P12.

**Pozor:** schéma hlídá tvar, ne pravdivost; stav `ok` bez důkazu se ukládá jako `unknown`. Ticket,
který testy teprve zavádí, potřebuje vlastní pravidlo dokončení
**Hotovo když:** audit rozezná a doloží projekt bez testů i projekt s rozbitými testy, druhé spuštění
nezaloží stejný ticket znovu ani nepřepíše ruční úpravu a přípravný příkaz projde v čistém worktree

### BL-15 — Výchozí běh testů nad původní verzí
**Oblast:** testy · plugins/feature

Test napsaný až po kódu nedokazuje, že změnu opravdu hlídá: mohl by projít i před ní. Nástroj
spustí nové testy v dočasném worktree z výchozího commitu a výsledky přečte z JUnit XML.
Závisí na BL-14 a BL-24.
Podrobnosti jsou v `docs/plans/claude-sdlc-kit-plan.md` pod P03.

**Pozor:** dočasný worktree nemá závislosti; bez přípravného příkazu je výsledek BLOCKED, nikdy RED
**Hotovo když:** pilotní chyba je RED, chybějící nová funkce MISSING, nedostupný runner BLOCKED,
funkční kontrola PASS a výsledek je stejný před implementací i po ní

### BL-16 — Finální běh a podmínka uzavření
**Oblast:** workflow · plugins/feature

Ticket jde dnes uzavřít i s přeskočeným nebo zastaralým testem. Celá sada poběží jednou až po
security a uzavření odmítne cokoli neprokázaného. Patří sem i pravidla vracení mezi kroky, dnes
neomezená a popsaná jen v próze: levné kontroly po každé změně vždy, review a security nad
rozdílem, druhé kolo vrací jen blokující nálezy. Závisí na BL-15.
Podrobnosti jsou v `docs/plans/claude-sdlc-kit-plan.md` pod P04.

**Pozor:** zákaz uzavření stavět na výchozím běhu až poté, co BL-15 na skutečném projektu nekončí
většinou jako BLOCKED
**Hotovo když:** jediný neúspěšný, přeskočený nebo zastaralý scénář zabrání uzavření i s
`--yolo`, návrat spustí jen předepsaný okruh, po dvou kolech téhož kroku nebo při překročení
cenového stropu se zastaví u člověka a proběhl pilot z části 7 plánu s porovnáním tokenů a času

## Střední priorita

### BL-11 — Rozhodnout návrh orchestrace nad více tickety
**Oblast:** architektura · plugins/feature (nebo nový plugin nad ním)

`/feature:start` drží úkol, plán, kód, opravy i řízení v jednom kontextu a stav jen
v konverzaci. Pro jeden ticket to stačí. Story s více funkčními celky nebo celá fáze
ticketů naráz se takhle řídit nedá a orchestrátora dělá člověk ručně.

Směr schválený 2026-12-24: rozšířit vlastní kit podle `docs/plans/claude-sdlc-kit-plan.md`.
Jednotkou je ticket ve vlastním worktree, který projde `/feature:start`, a nad ním software
factory, která tickety jen rozdává, sleduje a slévá.

Rozhodnuto:

- **Vlastní vývoj, ne cizí nástroj.** Cizí software factory slouží jen jako inspirace. Rešerše
  z 2026-12-24 (jen z dokumentace, nic nevyzkoušeno) našla nejblíž ClipboardHealth/groundcrew,
  cskwork/oh-my-symphony a cbeeswax/karkhana; celý záměr nepokrýval žádný z nich.
- **Stav.** Požadavky, plán, rozhodnutí a shrnutí verzovaně v `.sdlc/<ticket>/` ve feature
  větvi. Běhový stav v SQLite mimo git, zapisuje ho nástroj z pluginu `feature`, ne agent.
- **Orchestrátor je program, ne LLM** (2026-12-25). Smyčku, závislosti a limity řídí pravidla, LLM
  pracuje uvnitř ticketů a převádí volné zadání na příkazy.
- **Pořadí.** Vydání 1 důkazy (P01–P04), vydání 2 orchestrace s diagramem běhu (P07, P10,
  P11, P08), vydání 3 detail ticketu v GUI (P05, P06).

Zbývá rozhodnout:

1. **Zachovávat analýzy zrušených ticketů?** Ve feature větvi zmizí s jejím smazáním.
2. **Subtasky v Jiře.** Předběžně až po schválení rozpadu, zdrojem zůstává soubor v gitu.
3. **Více repozitářů.** Předběžně složka ticketu v jednom řídicím repu.

Položky plánu jsou založené jako BL-12 až BL-23.

**Pozor:** dřívější řetěz samostatných agentů byl drahý dvěma věcmi — každý commitoval svůj
artefakt zvlášť a každý si repo četl od začátku. Nový návrh se k tomu nesmí vrátit
**Hotovo když:** tři zbývající otázky mají zapsané rozhodnutí

### BL-17 — Software factory: program, který spouští tickety ve worktree
**Oblast:** workflow · plugins/feature

Víc ticketů naráz dnes řídí člověk ručně mezi terminály. Factory je program bez LLM: rozdá
je do samostatných sessions, sleduje je a dá se vypnout a zapnout. Co na nic nečeká, spustí souběžně, ostatní až po
dokončení ticketu, na kterém závisí. Závisí na BL-16.
Podrobnosti jsou v `docs/plans/claude-sdlc-kit-plan.md` pod P07.

**Pozor:** závislý ticket vychází z nesloučené větve předchůdce; nástroj si pamatuje výchozí
commit, při změně nebo sloučení předchůdce ticket přeskládá a PR míří na větev předchůdce
**Hotovo když:** z pěti ticketů s jednou závislostí běží čtyři souběžně, každý ve vlastní session
a worktree, pátý se spustí sám po dokončení svého předchůdce, kruhová závislost se odmítne,
přidaný ticket čeká v Ready na spuštění, zahozený ticket ani vyprázdněná factory po sobě
nenechají proces, worktree ani místní větev, za běhu jde ticket přidat i pozastavit, pozastavit jde
i celá factory, stejný ticket nejde spustit dvakrát, po změně větve
předchůdce se závislý ticket přeskládá a jeho kontroly se zopakují a factory po vypnutí i pádu
naváže z uloženého stavu

### BL-23 — Claudemon: factory, dotazy, log a detail ticketu
**Oblast:** UX · plugins/claude-monitor

Při více ticketech naráz není z terminálu vidět, co běží, co čeká a na čem. Stránka Práce
z prototypu: nahoře tlačítko pro nový ticket, dotaz v kartičce ticketu, pod nimi Ready a rám factory
s ovládáním a prací uvnitř jako diagram závislostí nebo log, hotové v seznamu a detail ticketu
s ovládáním, odpověďmi, zprávou agentovi a vstupem do jeho session. Vychází z vyhodnoceného prototypu (BL-12) a závisí na BL-17 a BL-18.
Podrobnosti jsou v `docs/plans/claude-sdlc-kit-plan.md` pod P11.

**Pozor:** stránka do databáze nezapisuje, jen předává pevnou sadu akcí programu factory; kontrola
původu a revize je povinná; rozhraní je anglicky
**Hotovo když:** stránka ukazuje živý stav dvou běžících ticketů a detail s přepisem session, ticket
jde ze stránky přidat, spustit, zodpovědět, schválit i zahodit, factory jde pozastavit, vypnout
i vyprázdnit, na mobilu se nic neposouvá do strany, cizí stránka
akci nevyvolá, staré okno neschválí novou revizi, animace běží jen u ticketu, který opravdu pracuje,
a při stovkách hotových ticketů zůstane diagram čitelný

### BL-18 — Fronta dotazů z běžících ticketů
**Oblast:** workflow · plugins/feature

Při souběžném běhu čeká každý agent na odpověď ve svém okně a zapomenutý dotaz ticket zastaví.
Závisí na BL-17.
Podrobnosti jsou v `docs/plans/claude-sdlc-kit-plan.md` pod P10.

**Hotovo když:** dotazy a schválení ze dvou běžících ticketů jsou na jednom místě ve factory,
odpověď dojde správnému ticketu zapíše se do jeho rozhodnutí a ticket pokračuje ve stejné konverzaci

### BL-19 — Rozpad story, závislosti a společné ověření
**Oblast:** workflow · plugins/feature

Větší story se dnes musí rozdělit ručně a nikdo neověří, že hotové části fungují dohromady.
Závisí na BL-17 a BL-18.
Podrobnosti jsou v `docs/plans/claude-sdlc-kit-plan.md` pod P08.

**Hotovo když:** podticket se spustí až po splnění závislostí a dvě zelené větve s nefunkční
integrací nechají rodiče otevřeného

## Nízká priorita

### BL-20 — Claudemon: detail požadavků
**Oblast:** UX · plugins/claude-monitor

Bez něj jsou důkazy vidět jen v terminálu. Vychází z vyhodnoceného prototypu (BL-12) a závisí na BL-16.
Podrobnosti jsou v `docs/plans/claude-sdlc-kit-plan.md` pod P05.

**Hotovo když:** GUI zobrazí požadavky i u jediného FR, počty za FR i AC, původní a poslední
výsledek, konkrétní důvod blokace, diff, u každého kroku pokusy, výstup a cenu a spotřebu tokenů v čase

### BL-21 — Claudemon: další akce z detailu ticketu
**Oblast:** UX · plugins/claude-monitor

Základní akce přinese BL-23. Zopakovat jednu kontrolu nebo vrátit ticket s poznámkou u konkrétního
řádku diffu půjde i potom jen příkazem. Závisí na BL-20 a BL-23.
Podrobnosti jsou v `docs/plans/claude-sdlc-kit-plan.md` pod P06.

**Hotovo když:** uživatel z detailu zopakuje jednu kontrolu a vrátí ticket s poznámkou u řádku diffu

### BL-22 — Další testovací a agentní adaptéry
**Oblast:** workflow · plugins/feature

První vydání umí jen JUnit XML a Claude Code, takže projekty s jiným runnerem zůstanou bez
důkazů. Závisí na BL-17 a BL-20.
Podrobnosti jsou v `docs/plans/claude-sdlc-kit-plan.md` pod P09.

**Hotovo když:** druhý runner a druhý agent prokážou společný formát výsledků bez změny pravidel
uzavření

<!-- last-id: BL-23 -->
