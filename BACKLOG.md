# Backlog

Práce, která se zrovna nedělá. Priorita je pořadí sekcí; uzavřený ticket se přesouvá do
`BACKLOG.done.md`. Ticket se bere přes `/feature:start BL-<n>`.

## Vysoká priorita

_Nic._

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

### BL-23 — Claudemon: factory, dotazy, log a detail ticketu
**Oblast:** UX · plugins/claude-monitor

Při více ticketech naráz není z terminálu vidět, co běží, co čeká a na čem. Stránka Práce
z prototypu: nahoře tlačítko pro nový ticket, dotaz v kartičce ticketu, pod nimi Ready a rám factory
s ovládáním a prací uvnitř jako diagram závislostí nebo log, hotové v seznamu a detail ticketu
s ovládáním, odpověďmi, zprávou agentovi a vstupem do jeho session. Pohled jen ke čtení (kartičky,
log, hotové, detail s kroky a nálezy) už stojí z BL-26, tady přibude ovládání a diagram. Vychází z vyhodnoceného prototypu (BL-12) a závisí na BL-17 a BL-18.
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

### BL-30 — Backlog: jeden soubor na ticket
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

### BL-29 — Claudemon: přetažení ticketu z Ready do factory
**Oblast:** UX · plugins/claude-monitor

Ticket z Ready se dnes spouští příkazem, na stránce to bude tlačítko z BL-23. Přetažení kartičky do rámu factory je
rychlejší a je z něj hned vidět, co se stane. Závisí na BL-23.

**Pozor:** přetažení je jen zkratka za tlačítko Start, to musí zůstat kvůli mobilu a klávesnici; ticket s nespuštěnou
závislostí spustí i ji, stránka to má ukázat už při tažení
**Hotovo když:** přetažení ticketu z Ready do rámu factory ho spustí stejně jako Start, puštění mimo rám nic neudělá a
totéž jde i bez přetahování

<!-- last-id: BL-30 -->
