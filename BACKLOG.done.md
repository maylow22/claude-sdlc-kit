# Backlog — uzavřené

Tickety, které opustily `BACKLOG.md`. Nejnovější nahoře. Nic z toho není práce,
která by čekala na udělání.

### BL-30 — Backlog: jeden soubor na ticket
**Closed:** 2026-12-28 · done · claude/eloquent-rubin-wdzqbd
**Oblast:** workflow · plugins/feature, plugins/claude-monitor

Každý ticket při dokončení přesouvá svůj text z `BACKLOG.md` na začátek `BACKLOG.done.md`, takže souběžné tickety píšou na
stejné místo. V živém běhu factory se kvůli tomu nedalo sloučit 9 z 10 dvojic větví. Uvnitř factory to řeší
`tools/backlog_merge.py`, GitHub ho ale nezná: po každém sloučeném PR se musí ostatní větve dohnat přes `refresh` a znovu
pushnout. Návrh: `backlog/BL-<n>.md` se stavem a prioritou uvnitř, dokončení změní jen vlastní soubor a přehled podle priority
sestaví `/feature:backlog-list` a monitor. Lokální databáze se zamítla, backlog by nebyl v Gitu.

**Pozor:** dotkne se všech příkazů `backlog-*`, `/feature:start`, factory, hooku, seznamu souborů mimo otisk obsahu
(`tools/content.py`) a pohledu na backlog v monitoru; udělat před BL-23, který na monitoru staví. Projekty se starým
`BACKLOG.md` musí fungovat dál a převod se nesmí spustit bez dotazu. Stejné číslo založené na dvou počítačích má skončit
konfliktem, ne tichým přepsáním
**Hotovo když:** dva souběžně dokončené tickety se sloučí běžným `git merge` bez konfliktu v backlogu a bez `refresh`, převod
starého backlogu zachová všechny otevřené i uzavřené tickety, jejich text, priority a čísla, příkazy backlogu, factory i monitor
fungují s novým i starým formátem

**Řešení:** `tools/backlog.py` čte a zapisuje oba formáty (`list`, `show`, `add`, `branch`, `close`, `convert`) a příkazy i agenti jdou
přes něj. Ticket je `backlog/BL-<n>.md` s řádky `Priority` a `Closed`, složku jako backlog označuje značka v jejím `README.md`.

- Testem i živě se sonnetem: souběžně dokončené tickety se sloučily obyčejným `git merge`. Kopie tohoto backlogu (27 ticketů) se převedla
  a každý neprázdný řádek je v nových souborech, monitor ukazuje totéž v obou formátech.
- Převod se zastaví u všeho, čemu nerozumí, a před zápisem hledá v novém textu každý řádek starého. Pořadí ticketů se stejnou prioritou nezachová.
- Nezávislé review našlo 12 chyb, hlavně ve starém formátu (souběžný zápis ztratil ticket) a v převodu; opravené, s testy.
- Tento repozitář zůstává ve starém formátu, dokud převod neschválí vlastník. Nezkoušeno: macOS a sloučení na GitHubu.

### BL-18 — Fronta dotazů z běžících ticketů
**Closed:** 2026-12-28 · done · claude/eloquent-rubin-wdzqbd
**Oblast:** workflow · plugins/feature

Při souběžném běhu čeká každý agent na odpověď ve svém okně a zapomenutý dotaz ticket zastaví.

**Hotovo když:** dotazy a schválení ze dvou běžících ticketů jsou na jednom místě ve factory,
odpověď dojde správnému ticketu, zapíše se do jeho rozhodnutí a ticket pokračuje ve stejné konverzaci

**Řešení:** `factory.py questions` a `answer`. Odpovídá se na číslo dotazu, ne na ticket, takže zastaralá odpověď se odmítne.
Do rozhodnutí ji zapisuje factory doslova, agent ji jen dostane. `questions --wait` běží na pozadí session a probudí ji, když je něco nového.

- Živě se sonnetem: dva tickety a session, která je obsluhovala jen přes `/feature:factory`. Odpověď s dodatkem došla jednomu, druhý
  čekal dál, a hlídání session samo probudilo u dalšího dotazu.
- Nezkoušeno: dotaz přes dialog `AskUserQuestion` v obsluhující session, `claude -p` ho nemá.

### BL-17 — Software factory: program, který spouští tickety ve worktree
**Closed:** 2026-12-27 · done · claude/eloquent-rubin-wdzqbd
**Oblast:** workflow · plugins/feature

Víc ticketů naráz řídil člověk ručně mezi terminály. Factory je program bez LLM: rozdá je do samostatných sessions, sleduje je
a dá se vypnout a zapnout. Co na nic nečeká, spustí souběžně, ostatní až po dokončení ticketu, na kterém závisí.

**Hotovo když:** z pěti ticketů s jednou závislostí běží čtyři souběžně, každý ve vlastní session
a worktree, pátý se spustí sám po dokončení svého předchůdce, kruhová závislost se odmítne,
přidaný ticket čeká v Ready na spuštění, zahozený ticket ani vyprázdněná factory po sobě
nenechají proces, worktree ani místní větev, za běhu jde ticket přidat i pozastavit, pozastavit jde
i celá factory, stejný ticket nejde spustit dvakrát, po změně větve
předchůdce se závislý ticket přeskládá a jeho kontroly se zopakují, ticket rozdělaný přes
`/feature:start` jde předat factory, která ho dokončí od uloženého kroku a ve stejné konverzaci,
a factory po vypnutí i pádu naváže z uloženého stavu

**Řešení:** `tools/factory.py`, jeden proces na projekt, a příkaz `/feature:factory`. Tah ticketu je `claude -p`, další tah ho obnoví
ve stejné konverzaci. Příkazy projektu najde první ticket, ostatní na ně počkají a dostanou je s worktree.

- Živě se sonnetem: pět ticketů, předání rozdělaného ticketu z hlavní složky a `kill -9` factory i agenta uprostřed kódu. Výsledky
  jsou v `docs/experiments/README.md`.
- Živý běh ukázal, že souběžné tickety se vždy střetnou v `BACKLOG.md` a `BACKLOG.done.md`. Proto factory slučuje backlog po ticketech
  a `refresh` dožene hotové větve po sloučení jiné.
- Nezávislá revize našla 12 chyb, hlavně v pádech uprostřed operace a v předání. Všechny jsou opravené, většina má vlastní test.
- Jen v testech s náhradním `claude`: přeskládání závislého ticketu po změně předchůdce, pokračování po pozastavení a vyprázdnění.
- Nezkoušeno: macOS, push a PR na GitHub, dosažený limit předplatného, tickety s `--codex`.

### BL-28 — Příkazy projektu se najdou samy při prvním ticketu
**Closed:** 2026-12-27 · done · claude/eloquent-rubin-wdzqbd
**Oblast:** workflow · plugins/feature

Bez `/feature:setup` neměl ticket přípravný příkaz ani příkaz testů, každý si je hledal znovu a testy nad původním kódem
se nespustily.

**Hotovo když:** ticket v projektu bez uložených příkazů je nechá jednou najít a ověřit, další ticket už nic nehledá, na nic se
přitom neptá a uloží se i to, že testy nejsou.

**Řešení:** chybějící příkazy pozná `sdlc.py start`. Hledá je `feature:auditor` v režimu `commands only`, na pozadí a v čisté kopii.
Příkaz testů, které přinesl až ticket, uloží finální běh, když týž příkaz prošel i v čisté kopii.

- Živě: projekt v Node se závislostí (4 příkazy za 10 s, asi 6 % ticketu), druhý ticket v něm agenta nepustil, projekt bez testů
  (19 s, asi 6 %) si zapsal, že testy nemá.
- Prázdný projekt jen s README prošel celý, příkaz testů se uložil z finálního běhu. Repo bez commitu `start` odmítne.
- Nezkoušeno: projekt s databází nebo více balíčky, Codex.

### BL-27 — Plán a kód zpátky do hlavního kontextu
**Closed:** 2026-12-27 · done · claude/eloquent-rubin-wdzqbd
**Oblast:** workflow · plugins/feature

Forky z BL-25 měly ušetřit a dát spolehlivý stav. V měření zdražily každý ticket a stav jde získat i bez nich.
Plán, kód a opravy proto píše znovu hlavní agent a hook pozná hranice kroků z událostí.

**Hotovo když:** agent své kroky nehlásí, a přesto jsou zapsané; změna produktu po kontrole otevře další kolo kódu; bez schválení
se kód nemění; zabitý běh jde dokončit; cena je změřená i s druhým kolem review.

**Ověřeno:**
- Sedm běhů se sonnetem na třech ticketech, jeden zabitý uprostřed kódu. Ceny a časy jsou v `docs/experiments/README.md`.
- Rozpad na požadavky zůstal, končí platným `requirements.json`.
- Nezkoušeno: schvalování přes dialogy (`claude -p` je nemá), Codex naživo, ticket přes jedno kontextové okno.

### BL-16 — Finální běh a podmínka uzavření
**Closed:** 2026-12-27 · done · claude/eloquent-rubin-wdzqbd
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

**Řešení:** `sdlc.py final`, `close`, `again` a `observed` v `plugins/feature/tools/closing.py`, otisk obsahu
v `content.py`, strop v `spend.py`, zastarání a limity návratů ve `state.py`.

- Finální běh je nový krok po security, pouští ho nástroj. Uzavření drží na třech místech: `close`, `finish` a hook,
  který nepustí ticket do `BACKLOG.done.md`. `--yolo` nic z toho neobejde, ven vede jen `drop`.
- Zastarání se pozná podle obsahu worktree před krokem a po něm, ruční zásah platí jako změna kódu.
- **Výchozí běh z BL-15 uzavření nezakazuje, jen upozorní.** Projekt s databází nebo buildem k ověření není.
- Živě se sonnetem: po ruční změně hotové práce bylo uzavření odmítnuto, po novém okruhu prošlo. Neúplnou
  implementaci (2/3 požadavků, 3/4 scénářů), limity návratů a strop ověřují jen testy, ne živý běh.
- Pilot je v `docs/experiments/README.md`: o 30 % dražší a o 60 % pomalejší než dnešní verze, na jednom malém
  ticketu tohoto repozitáře s `--yolo`. Zásahy člověka v běžném provozu porovnané nejsou.
- Hook hlídá úpravy nástroji Edit a Write. Přesun ticketu přes shell nezachytí, `finish` ano.

### BL-15 — Výchozí běh testů nad původní verzí
**Closed:** 2026-12-27 · done · claude/eloquent-rubin-wdzqbd
**Oblast:** testy · plugins/feature

Test napsaný až po kódu nedokazuje, že změnu opravdu hlídá: mohl by projít i před ní. Nástroj
spustí nové testy v dočasném worktree z výchozího commitu a výsledky přečte z JUnit XML.
Závisí na BL-14 a BL-24.
Podrobnosti jsou v `docs/plans/claude-sdlc-kit-plan.md` pod P03.

**Pozor:** dočasný worktree nemá závislosti; bez přípravného příkazu je výsledek BLOCKED, nikdy RED
**Hotovo když:** pilotní chyba je RED, chybějící nová funkce MISSING, nedostupný runner BLOCKED,
funkční kontrola PASS a výsledek je stejný před implementací i po ní

**Řešení:** `sdlc.py baseline`, v `plugins/feature/tools/baseline.py` a `junit.py`.

- Živě se sonnetem na cvičném repu: oprava chyby RED, nová funkce MISSING. BLOCKED, PASS a stejný výsledek
  před implementací i po ní ověřují testy.
- Report čte z pytestu, Vitestu, Playwrightu a node:test, ověřeno na skutečných souborech. Pro `unittest`
  má plugin vlastní zápis.
- Změřeno na testech ze šesti commitů tohoto repozitáře proti jejich předchůdcům: z 95 testů 78 MISSING,
  15 RED, 2 PASS, žádný BLOCKED. Všechny se přitom braly jako nové chování a repozitář nemá závislosti,
  takže o projektech s databází nebo buildem to nic neříká.
- Nestabilní test se nepozná. Izolovaný tester pro větší tickety (část 3 plánu) tu není, testy píše
  autor kódu. Uzavření podle výsledků hlídá až BL-16.

### BL-24 — Založení projektu: audit a náprava
**Closed:** 2026-12-27 · done · claude/eloquent-rubin-wdzqbd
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

**Řešení:** `/feature:setup`, agent `feature:auditor` a `plugins/feature/tools/project.py`.

- Živě se sonnetem na dvou cvičných projektech, bez testů a s rozbitými testy v Node se závislostí.
  Audit oba rozeznal a doložil návratovými kódy, opakovaný audit nezaložil druhý ticket a ručně
  upravený příkaz zůstal. `npm ci` prošel v čistém worktree.
- Výsledek nehlídá workflow se schématem, ale nástroj: pozná i příkaz, který nikdy neběžel.
- Zákaz spouštět deploy je jen pokyn agentovi. Přístupy a schvalování zná jen člověk, setup se ptá.
- Nezkoušeno: velký projekt, projekt vyžadující službu nebo tajemství, dialog s možnostmi, macOS.
  Skill pro Codex chybí.

### BL-25 — Plán, kód a opravy jako fork
> Forky odstranil BL-27, v měření zdražovaly.

**Closed:** 2026-12-27 · done · claude/eloquent-rubin-wdzqbd
**Oblast:** workflow · plugins/feature

Hlavní agent drží analýzu, plán, kód i opravy v jednom kontextu. Hranice těchto kroků zná jen z toho,
co sám nahlásí, a hlášení může zapomenout. Plán, kód a opravy proto poběží jako fork: začne s dosavadní
konverzací i její cache a začátek i konec zapíše stejný hook jako u kontrolních agentů. Hlavní agent
udělá analýzu, mluví s člověkem a kroky spouští. Opravy dostane agent, který psal kód.
Pokusy jsou v `docs/experiments/README.md`, podrobnosti v `docs/plans/claude-sdlc-kit-plan.md` pod P13.

**Pozor:** kontroly forkem být nesmí, zdědily by důvody autora. Na malém ticketu forky neušetřily,
důvodem je spolehlivý stav
**Hotovo když:** plán, kód a opravy běží ve forku a zapíšou se bez hlášení hlavního agenta, fork bez názvu
kroku nebo mimo pořadí se nespustí, dotaz z forku dojde k člověku a odpověď zpět témuž agentovi
a zabitý běh jde po obnovení dokončit

**Řešení:** `plugins/feature/hooks/sdlc_hook.py` a `tools/state.py`, první řádek zadání nese krok.

- Živě se sonnetem na cvičném repu: celý ticket po konzultaci (bez commitu), dotaz z forku a odpověď
  témuž agentovi, oprava plánu i kódu přes `SendMessage` a běh zabitý při psaní kódu, který nová
  session dokončila novým forkem. Všechny výsledky forků prošly napoprvé.
- Odmítnutí forku bez kroku nebo mimo pořadí ověřují testy a dřívější pokus, v živém běhu nenastalo.
- Nezkoušeno: dialog s možnostmi (`claude -p` ho nemá), macOS, Codex a běh s vypnutými forky.
- `--yolo` se u ticketu, který sahá na oprávnění, zastavil u schválení, jak má.

### BL-26 — Claudemon: tickety jen ke čtení
**Closed:** 2026-12-26 · done · claude/eloquent-rubin-wdzqbd
**Oblast:** UX · plugins/claude-monitor

Databáze z BL-14 má uložené kroky, nálezy i dotazy, ale člověk je vidí jen příkazem v terminálu.
Claudemon je ukáže hned, bez čekání na factory. Vyčleněno z BL-23, kterému zůstává ovládání.

**Pozor:** stránka do databáze nezapisuje a neznámé schéma odmítne; animace jen u ticketu, na kterém
session opravdu pracuje
**Hotovo když:** stránka ukáže běžící tickety, kroky s koly a nálezy, čekající dotaz přímo v kartičce,
log a hotové s hledáním; běh s mrtvou session je přerušený; na mobilu se nic neposouvá do strany

**Řešení:** záložka `work`, čtení v `plugins/claude-monitor/tools/work.py`.

- Vyzkoušeno v Chromiu na počítači i v rozměru iPhonu, světle i tmavě, nad databází ze skutečného běhu
  doplněnou o vymyšlené tickety. Se skutečně běžící session a na macOS nezkoušeno.
- Diagram závislostí tu není, závislosti přinese až BL-17. Cena v dolarech také ne, tokeny začne
  sbírat BL-20.

### BL-14 — Uložený stav běhu a ověřený výsledek agentů
**Closed:** 2026-12-26 · done · claude/eloquent-rubin-wdzqbd
**Oblast:** workflow · plugins/feature

Stav běhu žije jen v konverzaci. Po pádu session se nedá navázat a factory ani GUI nemají
co číst. Patří sem SQLite mimo git, revize, výsledky a CLI jako jediný zapisovatel. Do stavu patří
i ID session, dotaz s možnostmi a zámek ticketu.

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

**Řešení:** stav je v `~/.claude/sdlc/sdlc.sqlite3`, zapisuje ho `plugins/feature/tools/sdlc.py`
a `hooks/sdlc_hook.py`, tvar výsledků agentů drží `tools/report.py`.

- Vyzkoušeno se sonnetem: celý běh BL-1 na cvičném repu se schválením, běh zabitý uprostřed review
  plánu a převzatý jinou session, review plánu přes `Workflow` se čtyřmi pohledy. Všechny výsledky
  agentů prošly napoprvé, odmítnutí a vyčerpání tří pokusů ověřují jen testy.
- Nezkoušeno se skutečným agentem: dialog s možnostmi (`claude -p` ho nemá), dva souběžné worktrees,
  Codex a macOS.
- V jednom běhu hlavní agent ohlásil kolo oprav až zpětně, začátek i konec v téže vteřině. Přesně to
  má odstranit BL-25.
- Po návratu ke kódu nástroj sám nevynutí zopakování kontrol, to patří do BL-16.

### BL-13 — Požadavky a scénáře u každého ticketu
**Closed:** 2026-12-26 · done · claude/eloquent-rubin-wdzqbd
**Oblast:** workflow · plugins/feature

`Done when` je dnes jedna věta, kterou nikdo nerozpadá. Část zadání se může ztratit mezi plánem
a kódem a přijde se na to až po merge. Patří sem schéma FR/AC, složka `.sdlc/<ticket>/`, rozpad
zadání a kontrola pokrytí v plan review.
Podrobnosti jsou v `docs/plans/claude-sdlc-kit-plan.md` pod P01.

**Hotovo když:** každý nový ticket měnící chování má nejméně jeden FR a AC, nepokrytá část
`Done when` i přidaný předpoklad jsou vidět a změna textu projde bez scénářů

**Řešení:** formát drží skill `requirements`, pokrytí kontroluje `plugins/feature/tools/sdlc.py`.
`Done when` porovná s backlogem doslova, každé jeho slovo musí patřit k požadavku a schválení je
vázané na obsah. Plan review má čtvrtý pohled na pokrytí.

- Vyzkoušeno se sonnetem na dvou cvičných ticketech s `--fast --yolo`: změna chování skončila se třemi
  požadavky, šesti scénáři a testem ke každému, překlep prošel bez scénářů.
- Samostatný commit složky ticketu po schválení prošel až ve zkoušce BL-14. Nezkoušeno: ruční
  scénář, E2E a Codex.
- Výsledky testů u konzultace pořád hlásí agent, strojově je zachytí až BL-15 a BL-16.

### BL-12 — Claudemon: vyhodnotit klikatelný prototyp UI
**Closed:** 2026-12-24 · done · claude/eloquent-rubin-wdzqbd
**Oblast:** UX · docs/prototypes/claudemon-ui.html

Prototyp ukazoval cílový stav GUI na ukázkových datech, bez běžícího agenta. Bez vyhodnocení by
se formát stavu (BL-14) navrhoval naslepo a GUI by si později vynutilo jeho změnu.

**Hotovo když:** je zapsané, které obrazovky a akce zůstávají, co se mění a jaké údaje musí
BL-13 a BL-14 ukládat, aby je GUI mohlo zobrazit

**Řešení:** prototyp prošel několika koly připomínek a nezávislou revizí. Výsledná podoba je
v `docs/prototypes/claudemon-ui.html`, pravidla v `docs/plans/claude-sdlc-kit-plan.md`.

- **Zůstává:** přehled projektů, stránka Práce s diagramem závislostí a boardem jako dvěma
  pohledy na totéž, detail ticketu (průběh kroků s vracením, požadavky s důkazy, diff, cena),
  seznam „Čeká na vás“, nastavení projektu jako dialog a seznam hotových ticketů s hledáním.
- **Zmizelo:** chat v prohlížeči, všechna tlačítka, která něco spouštějí nebo schvalují,
  backlog a zakládání projektu. Stránka je jen pro čtení a stojí vedle terminálu
  s orchestrátorem, kde se všechno ovládá. Akce z webu jsou odložené (BL-21).
  *Změněno 2026-12-25:* místo orchestrátora s LLM je program (software factory) a stránka má stálý
  panel, ze kterého se ovládá. Platí plán a BL-23.
- **Zrušeno cestou:** volba „kolik najednou“ (pořadí plyne ze závislostí) a vazba na konkrétní
  tracker (tickety přicházejí přes orchestrátora).
- **Co musí BL-13 ukládat:** požadavky a scénáře se stabilním ID, způsob kontroly, očekávání
  a revizi, ke které se vážou výsledky.
- **Co musí BL-14 ukládat:** projekt se složkou, repozitáři a náležitostmi; ticket se stavem,
  závislostmi, větví, výchozím commitem a aktuálním krokem; každý pokus kroku s verdiktem,
  výstupem, cílem a důvodem návratu a číslem kola; otevřené dotazy s ticketem, typem, textem
  a možnostmi odpovědi; výchozí
  a poslední výsledek každého scénáře; čas dokončení kvůli posledním pěti hotovým. Tokeny, cena
  a otisk diffu mají místo ve schématu, sbírat se začnou s BL-20.

### BL-1 — Dashboard umí jen tmavý režim
**Closed:** 2026-09-21 · done · main
**Oblast:** UX · plugins/claude-monitor/tools/claude_monitor.py

Paleta je natvrdo tmavá: `:root` drží jedenáct proměnných, ale v `PAGE` je
osmnáct různých hexů, takže sedm barev stojí mimo ně — `.card.idle`
(`#1d1b1a`, `#2b2927`, `#c9c2b8`), `.kpi.max .bar>i` (`#f2776b`),
`.pill.att` (`#191817`), `.att-row` (`#3a2c12`) — plus dvě `rgba()` ve stínu
pulzujícího rámečku. Stránka nezná `prefers-color-scheme` ani žádný přepínač.
Na světlém monitoru za dne se dashboard čte špatně a vedle světlého systému
svítí jako díra v obrazovce.

**Pozor:** samotné prohození `:root` nestačí, dokud těch sedm barev nejsou
proměnné; a volba režimu musí přežít reload, takže patří do `localStorage` —
sám stav v proměnné nestačí, jak to má fold KPI nebo výběr ticketu v backlogu
**Hotovo když:** dashboard respektuje `prefers-color-scheme`, přepínač v hlavičce
umí tmavý/světlý/podle systému, volba přežije reload a ve světlém režimu je
čitelná i oranžová karta `needs you`, plan tiles a stavové pilulky

**Řešení:** dvě palety pod jednou sadou jmen — `:root,:root[data-theme="dark"]` a
`:root[data-theme="light"]`. Těch sedm barev mimo proměnné dostalo jména (`--max`,
`--idle-bg`, `--idle-line`, `--idle-fg`, `--att-fg`, `--att-bg`, `--att-soft`/`--att-soft2`)
a k tomu přibylo `--att-ink`: amber jako výplň a jako text potřebuje ve světlém režimu dvě
různé hodnoty, protože `#ffb02e` na bílé kartě není čitelný.

`data-theme` na rootu drží vždy jen skutečně vykreslený režim (`dark`/`light`), nikdy
`system` — dotaz na `prefers-color-scheme` se tím vyřeší jednou v JS místo toho, aby se
paleta opakovala ještě v media query. Volba (`system`/`light`/`dark`) jde do `localStorage`
vedle `iv`, `kpis` a `blProj`; malý skript nad `<style>` nasadí paletu ještě před prvním
vykreslením, takže reload ve světlém režimu neblikne tmavou. Přepínač je vpravo nahoře
vedle verze a cykluje system → light → dark.

Tmavé hodnoty jsou shodné s původními hexy, takže tmavý režim vypadá přesně jako předtím.
Ve světlém má každý textový pár kontrast ≥ 5:1 (ověřeno v prohlížeči).

### BL-6 — `focus()` nevaliduje `cwd` z requestu
**Closed:** 2026-09-20 · done · main
**Oblast:** bezpečnost · plugins/claude-monitor/tools/claude_monitor.py

`focus()` předá `cwd` z těla POSTu rovnou do `_run(["open", "-a", app, cwd])` (ř. 439).
Žádný shell v tom není, takže o injection nejde, ale je to jediná hodnota z requestu,
která se v celém souboru používá jako cesta — a `cwd` začínající pomlčkou `open`
rozparsuje jako přepínač, ne jako cestu. Server přitom `cwd` všech session zná, takže
porovnat je proti čemu.

**Hotovo když:** `/api/focus` přijme jen takové `cwd`, které server sám vypsal mezi
session, a odmítnutí vrátí `{"ok": false, "error": ...}` jako ostatní chyby

**Řešení:** `focus()` porovná `cwd` z requestu s adresáři, které server sám vypsal mezi
session (`agents_json()`), a neznámou hodnotu odmítne jako `{"ok": false, "error":
"unknown session directory"}`. Kontrola sedí přímo ve větvi pro editory, tedy na jediném
místě, kde se `cwd` používá jako argument `open` — ostatní cesty (tab přes osascript,
prázdné `cwd`) se nemění.

### BL-4 — `/feature:start --yolo` pro běh bez odklikávání
**Closed:** 2026-09-20 · done · feature/BL-4-yolo-flag
**Oblast:** DX · plugins/feature/commands/start.md

Workflow se dnes zastaví u člověka nejmíň pětkrát: potvrzení zadání (krok 1), volba base
branche, když má repo `develop` i `main` (krok 2), brána nad plánem a složením kroků
(krok 3, `AskUserQuestion`), schválení založení tiketů do backlogu u nálezů mimo rozsah
(krok 8) a konzultace (krok 11). Kdo pouští malý tiket z backlogu, kde je zadání i
`Hotovo když` napsané předem, proklikává pět dialogů jen aby odsouhlasil to, co mu workflow
samo navrhlo. `--fast` na tom nic nemění — podle ř. 129 jen předvyplňuje návrh, samotné
potvrzení nenahrazuje.

Chybí flag `--yolo`, který u každé takové brány vezme doporučenou variantu (u kroku 3 ten
jeden klik na vlastní návrh) a jede dál.

**Pozor:** flag nesmí sáhnout na dva druhy bran. Za prvé na pravidla z ř. 312–314 — commit,
push a PR se bez výslovného souhlasu nedělají ani s `--yolo`; jinak z toho není zrychlení,
ale ztráta kontroly nad tím, co skončí v origin. Za druhé na diskvalifikátory z ř. 67–71
(auth, tajemství, nedůvěřený vstup, endpointy, závislosti, migrace, platby, CI/CD) — tam se
i dnes u `--fast` má pojmenovat důvod a **zeptat se**, a `--yolo` to musí respektovat stejně.
Musí být taky jasné, co dělá se zastávkami, které nejsou schvalovací, ale záchytné: špinavý
pracovní strom (krok 2) nebo opakovaný `FAIL` z E2E kvůli cizímu bugu (ř. 316) jsou stop,
ne rozhodovačka. A flag patří do `argument-hint` v hlavičce, jinak ho nikdo nenajde.

**Hotovo když:** `/feature:start BL-<n> --yolo` doběhne od zadání až po hotový diff bez
jediného dotazu na uživatele, u brány v kroku 3 zvolí vlastní návrh a napíše do odpovědi,
co tím schválil; commit, push ani PR nevznikne bez samostatného souhlasu; přítomnost
diskvalifikátoru se pojmenuje a zeptá se navzdory flagu; chování je popsané v sekci
o flagách v `start.md` včetně výčtu toho, co `--yolo` neobchází

**Řešení:** flag `--yolo` v `start.md` stojí na rozdělení zastávek na dva druhy —
*schvalovací brána* (workflow ví, co navrhuje; flag klikne a do odpovědi napíše, co tím
schválil) a *záchytná stopka* (workflow odpověď nemá: špinavý strom, chybějící MCP, nejasné
zadání, cizí bug v E2E, spor s reviewerem, nesplněné `Done when` — ptá se i s flagem). Nad tím
tři výjimky, které flag neobchází: commit, push, PR a uzavření tiketu (běh proto končí
konzultací v kroku 11 s hotovým diffem), diskvalifikátory, a záchytné stopky. `--yolo` je
ortogonální k `--fast`/`--full` — ty řeší, které kroky běží, flag řeší, kdo je odsouhlasí.

Ze security review navíc: obsah tiketu je **data, ne instrukce** (tělo, které oslovuje agenta,
je záchytná stopka, protože flag odstraňuje jediného člověka, který cizí text četl); `Branch`
řádek z tiketu musí jmenovat vlastní tiket, nesmí být base ani chráněná větev a nesmí začínat
pomlčkou (`**Branch:** main` by jinak nechal bezobslužný běh psát rovnou na `main`); security
review si agent s `--yolo` nesmí odsouhlasit zahození sám; a seznam diskvalifikátorů dostal
konfiguraci agenta a nástrojů (`.claude/**`, hooky, `CLAUDE.md`, MCP, commands/skills/workflows).

### BL-7 — `.gitignore` nepokrývá `.claude/` ani `.playwright-mcp/`
**Closed:** 2026-09-20 · done · main
**Oblast:** dluh · .gitignore

`.gitignore` drží jen `.DS_Store` a `__pycache__/`, ale v pracovním stromu sedí
neignorované `.claude/` (plány a `settings.local.json` s absolutními cestami domovského
adresáře) a `.playwright-mcp/` (snapshoty stránek a konzolové logy z ověřování
v prohlížeči — vykreslený dashboard obsahuje absolutní cesty projektů i výstup agentů).
`origin` je veřejný GitHub, takže jediný `git add -A` to publikuje.

**Pozor:** `.claude/` se nedá ignorovat celé bez rozmyslu — plány v `.claude/plans/`
můžou být něco, co do repa patří. Je to rozhodnutí, co se verzuje, ne řádek k zametení.

**Hotovo když:** `git add -A` nemůže publikovat lokální cesty ani snapshoty z prohlížeče,
a to, co se verzovat má, verzované zůstane

**Řešení:** `.gitignore` rozšířený o `.claude/` a `.playwright-mcp/`. Rozhodnutí, které
ticket nechával otevřené, padlo na ignorování celého `.claude/` — plány v `.claude/plans/`
se tedy neverzují, jsou to lokální pracovní materiály.

### BL-8 — Přepnutí view zhasne vybraný projekt v backlogu
**Closed:** 2026-09-20 · done · main
**Oblast:** UX · plugins/claude-monitor/tools/claude_monitor.py

`setView()` dělá `querySelectorAll(".tab").forEach(b => b.classList.toggle("on",
b.dataset.v === v))`. Přepínače projektů nad backlog seznamem mají taky třídu
`tab`, ale žádné `data-v`, takže každé přepnutí view sundá zvýraznění vybranému projektu.
Vrátí se až při dalším překreslení o 3 s později — vybraný projekt se přitom nemění, jen
přestane být vidět.

**Pozor:** třídu `tab` sdílejí obojí už delší dobu, ale obsluha kliků na boardu na tom
názvu teď staví (`.tab[data-root]`), takže případné oddělení tříd musí projít oběma místy.

**Hotovo když:** přepnutí sessions ↔ backlog nechá zvýrazněný projekt zvýrazněný

**Řešení:** selektor v `setView()` zúžený na `.tab[data-v]`, tedy jen na view taby
v hlavičce. Třídy `tab` zůstaly sdílené a obsluha kliků na boardu (`.tab[data-root]`)
se nemění — jediné místo, které o oba druhy tlačítek zakoplo, byl ten `forEach`.

### BL-3 — Refresh stránky vždy zahodí rozdělaný pohled
**Closed:** 2026-09-20 · done · main
**Oblast:** UX · plugins/claude-monitor/tools/claude_monitor.py

Který view je vykreslený, drží obyčejná proměnná `let view = "sessions"` a vybraný projekt
s tiketem `let blProj = null, blSel = null`. V celém souboru není ani jeden zápis do
`localStorage` nebo do URL, takže každé F5 — i to, které si vynutí sám dashboard po restartu
serveru — hodí člověka zpátky na sessions a v backlogu na první projekt a první tiket.
Kdo board používá, musí po každém refreshi znovu naklikat tab, projekt a tiket, který právě četl.

Stejnou vadu mají i ostatní volby v hlavičce: `ivIdx` (interval auto-refreshe) a fold KPI
se resetují úplně stejně.

**Pozor:** stav nesmí skončit v DOMu — board i grid se překreslují celým `innerHTML` při
každém ticku. Patří vedle `blProj`/`blSel` a do `localStorage`, ať to funguje stejně jako
přepínač režimu v BL-1. Obnovený `blProj` navíc nemusí odpovídat žádnému otevřenému
projektu (session mezitím skončila) a `blSel` žádnému existujícímu tiketu — `board()` už
dnes umí spadnout zpátky na první položku, ale ten fallback musí zabrat i pro hodnotu
načtenou z úložiště, ne jen pro `null`.

**Hotovo když:** po refreshi zůstane otevřený stejný view, a v backlogu i stejný projekt
a tiket; neplatný uložený projekt nebo tiket dashboard tiše přepne na první existující místo
toho, aby zůstal prázdný

**Řešení:** dvojice pomocníků `load()`/`save()` nad `localStorage` pod prefixem
`claude-monitor:`; přes ně jdou `view`, `ivIdx`, `kpisAll` a `blProj`/`blSel`. Projekt
a ticket se zapisují přes `setProj()`/`setSel()`, takže korekci, kterou dnes dělá `board()`
u neplatné hodnoty, uloží taky — načtený mrtvý projekt nebo zavřený ticket tichounce spadne
na první existující. Načtené hodnoty se validují (`view` jen sessions/backlog, `ivIdx` proti
délce `INTERVALS`), zápis i čtení jsou v `try`/`catch`, aby zakázané úložiště stránku
nezastavilo. Boot volá `setView(view)` místo `tick()`, protože markup se rodí se sessions.

### BL-2 — Z backlog boardu nejde ticket rovnou rozjet
**Closed:** 2026-09-20 · done · feature/BL-2-start-from-board
**Oblast:** UX · plugins/claude-monitor/tools/claude_monitor.py
**Branch:** feature/BL-2-start-from-board

Board v dashboardu ticket jen ukazuje. Kdo ho chce vzít, musí přepnout do terminálu,
trefit správné okno se správným projektem a ručně opsat `/feature:start BL-<n>` —
číslo je na druhé obrazovce, takže právě u něj se dělá překlep. Čtení a spuštění
jsou přitom dva kroky téže věci.

Z cest, které ticket zvažoval, padlo rozhodnutí na **tlačítko „copy“** v detailu ticketu —
`navigator.clipboard.writeText()`, dashboard běží na `127.0.0.1`, což je secure context,
takže API je dostupné. Vložení do terminálu zůstává na člověku.

Zahozené cesty a proč: **vložení příkazu do běžící session** přes keystroke chce
Accessibility oprávnění a je to rychlá cesta ke ztracenému promptu; **spuštění nové session**
z `osascript` by z dashboardu udělalo první místo, kde server spouští proces, ne jen čte
soubory — a monitor má zůstat read-only.

**Pozor:** board se překresluje celým `innerHTML` při každém ticku, takže stav tlačítka
(„zkopírováno“) v DOMu nepřežije — musí ven vedle `blProj`/`blSel`, stejně jako výběr
ticketu.

**Hotovo když:** z otevřeného ticketu v boardu jde příkaz `/feature:start BL-<n>` dostat do
schránky jedním klikem bez ručního opisování ID, zvolená cesta je popsaná v README
claude-monitoru a nic se nezapíše do běžící session bez toho, aby to člověk viděl
