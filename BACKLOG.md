# Backlog

Práce, která se zrovna nedělá. Priorita je pořadí sekcí; uzavřený ticket se přesouvá do
`BACKLOG.done.md`. Ticket se bere přes `/feature:start BL-<n>`.

## Vysoká priorita

### BL-12 — Claudemon: vyhodnotit klikatelný prototyp UI
**Oblast:** UX · docs/prototypes/claudemon-ui.html

Prototyp ukazuje cílový stav: chat uprostřed, průběh změny jako trať, požadavky s důkazy,
board a připravenost projektu. Data jsou ukázková a žádný agent neběží. Bez vyhodnocení by se
formát stavu (BL-14) navrhoval naslepo a GUI by si později vynutilo jeho změnu.

Závěry z prvního kola (2026-12-24), zapracované do prototypu i plánu: začíná se chatem
s orchestrátorem a výběr ticketu je až druhý krok; přibyl diff, cena a výstup každého kroku
a vracení mezi kroky. Druhé kolo: přepínání projektů, a pořadí ticketů.
Třetí kolo: volba „kolik najednou“ zrušená, pořadí plyne ze závislostí a stránka Práce má
úzké sloupce chat, diagram běhu a detail ticketu. Čtvrté kolo: práci jde přidat a zadání
změnit i za běhu. Páté kolo: projekt má jedinou obrazovku se stálým chatem, diagram
a board jsou dva pohledy, náležitosti jsou v nastavení a projekt se zakládá nad složkou.
Šesté kolo: návraty kroků jsou vidět
na bloku, hotové tickety mají seznam s hledáním. Sedmé kolo: backlog
z GUI zmizel, tickety přicházejí jen chatem, aby se GUI nevázalo na konkrétní tracker.
Prototyp schválen 2026-12-24. Po
nezávislé revizi je stránka jen pro čtení: diagram, board, detail ticketu a seznam čekajících dotazů. Ovládá se
v terminálu vedle ní. Tato
úprava čeká na potvrzení.

**Hotovo když:** je zapsané, které obrazovky a akce zůstávají, co se mění a jaké údaje musí
BL-13 a BL-14 ukládat, aby je GUI mohlo zobrazit

### BL-13 — Požadavky a scénáře u každého ticketu
**Oblast:** workflow · plugins/feature

`Done when` je dnes jedna věta, kterou nikdo nerozpadá. Část zadání se může ztratit mezi plánem
a kódem a přijde se na to až po merge. Patří sem schéma FR/AC, složka `.sdlc/<ticket>/`, rozpad
zadání a kontrola pokrytí v plan review.
Podrobnosti jsou v `docs/plans/claude-sdlc-kit-plan.md` pod P01.

**Hotovo když:** každý nový ticket měnící chování má nejméně jeden FR a AC, nepokrytá část
`Done when` i přidaný předpoklad jsou vidět a změna textu projde bez scénářů

### BL-14 — Uložený stav běhu a CLI
**Oblast:** workflow · plugins/feature

Stav běhu žije jen v konverzaci. Po pádu session se nedá navázat a orchestrátor ani GUI nemají
co číst. Patří sem SQLite mimo git, revize, výsledky a CLI jako jediný zapisovatel. Závisí na
BL-13. Před návrhem schématu krátký pokus: jak orchestrátor v terminálu spustí ticket v jiném
worktree, dozví se o jeho dotazu a předá mu odpověď.
Podrobnosti jsou v `docs/plans/claude-sdlc-kit-plan.md` pod P02.

**Pozor:** stav zapisuje nástroj, ne agent; claude-monitor databázi jen čte
**Hotovo když:** dva worktrees stejného projektu se nepletou, po restartu lze běh obnovit a každý
pokus kroku má uložený výstup a důvod návratu; schéma počítá s tokeny a otiskem diffu, jejich
sběr přijde až s BL-20

### BL-15 — Výchozí běh testů nad původní verzí
**Oblast:** testy · plugins/feature

Test napsaný až po kódu nedokazuje, že změnu opravdu hlídá: mohl by projít i před ní. Nástroj
spustí nové testy v dočasném worktree z výchozího commitu a výsledky přečte z JUnit XML.
Závisí na BL-14.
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
Jednotkou je ticket ve vlastním worktree, který projde `/feature:start`, a nad ním orchestrátor,
který tickety jen rozdává, sleduje a slévá.

Rozhodnuto:

- **Vlastní vývoj, ne cizí nástroj.** Cizí software factory slouží jen jako inspirace. Rešerše
  z 2026-12-24 (jen z dokumentace, nic nevyzkoušeno) našla nejblíž ClipboardHealth/groundcrew,
  cskwork/oh-my-symphony a cbeeswax/karkhana; celý záměr nepokrýval žádný z nich.
- **Stav.** Požadavky, plán, rozhodnutí a shrnutí verzovaně v `.sdlc/<ticket>/` ve feature
  větvi. Běhový stav v SQLite mimo git, zapisuje ho nástroj z pluginu `feature`, ne agent.
- **Pořadí.** Vydání 1 důkazy (P01–P04), vydání 2 orchestrace s diagramem běhu (P07, P11,
  P10, P08), vydání 3 detail ticketu v GUI (P05, P06).

Zbývá rozhodnout:

1. **Zachovávat analýzy zrušených ticketů?** Ve feature větvi zmizí s jejím smazáním.
2. **Subtasky v Jiře.** Předběžně až po schválení rozpadu, zdrojem zůstává soubor v gitu.
3. **Více repozitářů.** Předběžně složka ticketu v jednom řídicím repu.

Položky plánu jsou založené jako BL-12 až BL-23.

**Pozor:** dřívější řetěz samostatných agentů byl drahý dvěma věcmi — každý commitoval svůj
artefakt zvlášť a každý si repo četl od začátku. Nový návrh se k tomu nesmí vrátit
**Hotovo když:** tři zbývající otázky mají zapsané rozhodnutí

### BL-17 — Orchestrátor a worktree pro každý ticket
**Oblast:** workflow · plugins/feature

Víc ticketů naráz dnes řídí člověk ručně mezi terminály. Orchestrátor je rozdá do samostatných
sessions, sleduje je a sám nepíše kód. Co na nic nečeká, spustí souběžně, ostatní až po
dokončení ticketu, na kterém závisí. Závisí na BL-16.

**Pozor:** závislý ticket vychází z nesloučené větve předchůdce; nástroj si pamatuje výchozí
commit, při změně nebo sloučení předchůdce ticket přeskládá a PR míří na větev předchůdce
Podrobnosti jsou v `docs/plans/claude-sdlc-kit-plan.md` pod P07.

**Hotovo když:** z pěti ticketů s jednou závislostí běží čtyři souběžně, každý ve vlastní session
a worktree, pátý se spustí sám po dokončení svého předchůdce, kruhová závislost se odmítne, za
běhu jde ticket přidat i pozastavit, stejný ticket nejde spustit dvakrát, po změně větve
předchůdce se závislý ticket přeskládá a jeho kontroly se zopakují a orchestrátor po restartu
naváže z uloženého stavu

### BL-23 — Claudemon: diagram běhu a náhled orchestrátoru
**Oblast:** UX · plugins/claude-monitor

Při více ticketech naráz není z terminálu vidět, co běží, co čeká a na čem. Stránka Práce
z prototypu: živý stav jako diagram závislostí nebo board, detail jednoho ticketu a seznam toho,
co čeká na člověka. Stojí vedle terminálu s orchestrátorem a je jen pro čtení. Závisí na BL-12 a BL-17.
Podrobnosti jsou v `docs/plans/claude-sdlc-kit-plan.md` pod P11.

**Pozor:** stránka nic nezapisuje ani nespouští; všechno ovládání je v terminálu
**Hotovo když:** stránka ukazuje živý stav dvou běžících ticketů, detail ticketu a čekající
dotazy a při stovkách hotových ticketů zůstane board čitelný

### BL-18 — Fronta dotazů z běžících ticketů
**Oblast:** workflow · plugins/feature

Při souběžném běhu čeká každý agent na odpověď ve svém okně a zapomenutý dotaz ticket zastaví.
Závisí na BL-17.
Podrobnosti jsou v `docs/plans/claude-sdlc-kit-plan.md` pod P10.

**Hotovo když:** dotazy a schválení ze dvou běžících ticketů jsou na jednom místě v terminálu
orchestrátoru, odpověď dojde správnému ticketu a zapíše se do jeho rozhodnutí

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

Bez něj jsou důkazy vidět jen v terminálu. Vychází z prototypu a závisí na BL-12 a BL-16.
Podrobnosti jsou v `docs/plans/claude-sdlc-kit-plan.md` pod P05.

**Hotovo když:** GUI zobrazí požadavky i u jediného FR, počty za FR i AC, původní a poslední
výsledek, konkrétní důvod blokace, diff a u každého kroku pokusy, výstup a cenu

### BL-21 — Claudemon: akce z detailu ticketu
**Oblast:** UX · plugins/claude-monitor

Schvaluje se a odpovídá v terminálu. Akce přímo u detailu s požadavky a diffem by ušetřily
přepínání. Odloženo za třetí vydání: stránka je zatím záměrně jen pro čtení.
Závisí na BL-18, BL-20 a BL-23.
Podrobnosti jsou v `docs/plans/claude-sdlc-kit-plan.md` pod P06.

**Pozor:** jde o zápis přes lokální HTTP server, takže kontrola původu a revize je povinná
**Hotovo když:** uživatel vrátí návrh, schválí revizi, zopakuje kontrolu nebo spustí ticket
přímo z detailu a staré okno nemůže schválit novou revizi

### BL-22 — Další testovací a agentní adaptéry
**Oblast:** workflow · plugins/feature

První vydání umí jen JUnit XML a Claude Code, takže projekty s jiným runnerem zůstanou bez
důkazů. Závisí na BL-17 a BL-20.
Podrobnosti jsou v `docs/plans/claude-sdlc-kit-plan.md` pod P09.

**Hotovo když:** druhý runner a druhý agent prokážou společný formát výsledků bez změny pravidel
uzavření

<!-- last-id: BL-23 -->
