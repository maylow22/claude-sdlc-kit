# Backlog — uzavřené

Tickety, které opustily `BACKLOG.md`. Nejnovější nahoře. Nic z toho není práce,
která by čekala na udělání.

### BL-33 — Backlog: jeden soubor na ticket s poli klíč: hodnota
**Closed:** 2026-12-28 · done · feature/BL-33-backlog-soubor-na-ticket
**Oblast:** backlog · plugins/feature, plugins/claude-monitor
**Větev:** feature/BL-33-backlog-soubor-na-ticket

`BACKLOG.md` mění každá větev, která ticket založí nebo uzavře, takže se souběžné větve nedají
sloučit bez ručního zásahu. Priorita, větev a stav jsou navíc jen v textu a program je musí hádat.
S poli nahoře v `backlog/BL-<n>.md` by backlog sloužil jako jednoduchá databáze ticketů v gitu.

Řešení je hotové ve větvi `claude/eloquent-rubin-wdzqbd`, viz `docs/plans/poznatky-z-vetve-factory.md`.

**Pozor:** soubory v gitu neukážou, co právě běží na jiné větvi, od toho je BL-32. Větev starý
formát úplně zrušila; projekty, které se převádět nemají, by s aktualizací pluginu přišly o backlog
**Hotovo když:** dvě větve, z nichž každá založí a uzavře jiný ticket, se sloučí bez konfliktu
a je rozhodnuto a vyzkoušeno, co se stane v projektu, který zůstal u `BACKLOG.md`

Požadavky schválené s plánem 2026-12-28 (user), výsledky před a po z 2026-12-28:

```
FR-01 · Ticket může žít v backlog/<ID>.md: nahoře pole klíč: hodnota mezi ---, pod nimi text a ## Done when; příkazy backlogu i /feature:start s ním umí zakládat, číst, měnit a uzavírat · z: popis ticketu
FR-02 · Dvě větve, z nichž každá založí a uzavře jiný ticket, se sloučí bez konfliktu · z: Hotovo když (1)
FR-03 · Projekt, který zůstal u BACKLOG.md, funguje po aktualizaci pluginů beze změny (příkazy i monitor) · z: Hotovo když (2), rozhodnutí „oba vedle sebe"
FR-04 · Převod: skript udělá z BACKLOG.md + BACKLOG.done.md složku backlog/ se všemi otevřenými i uzavřenými tickety, jejich čísly, názvy, prioritami a textem; čemu nerozumí, u toho se zastaví a nic nezapíše · z: zadání uživatele (migrace), Pozor ticketu
FR-05 · Převod se spustí jen na souhlas, přes /feature:backlog-init nad existujícím BACKLOG.md: nanečisto, souhrn, dotaz, převod; zbytky mimo tickety dořeší model · z: zadání uživatele, A-01
FR-06 · Monitor ukazuje backlog v novém formátu stejně jako starý: otevřené podle priority, uzavřené ztlumené na konci, rozpracovaný ticket podle pole branch · z: Oblast ticketu (plugins/claude-monitor)

AC-01 · FR-02 · dočasný repozitář s backlog/README.md; větve a a b, každá s vlastním CLAUDE_CONFIG_DIR (jako dva klony); na každé skript čísla z backlog-add.md, soubor ticketu, pak uzavření v něm · sloučení obou do main · bez konfliktu, různá čísla · unit: plugins/feature/tests/test_backlog_format.py · před: red (obě větve dostaly BL-1) · po: green
AC-02 · FR-02 · totéž nad BACKLOG.md + BACKLOG.done.md (přesun do archivu) · sloučení · konflikt (dokládá, proč nový formát) · unit: tamtéž, regrese · před: green (regrese) · po: green
AC-03 · FR-01 · repo s backlog/, na jiné větvi backlog/BL-5.md, prázdný CLAUDE_CONFIG_DIR · skript čísla · BL-6 · unit: tamtéž · před: red · po: green
AC-04 · FR-01 · main v novém formátu, jiná větev ještě se starým BACKLOG.md s BL-12, prázdný CLAUDE_CONFIG_DIR · skript čísla · BL-13 · unit: tamtéž · před: green (dnešní skript staré soubory na větvích čte už teď, hlídá regresi) · po: green
AC-05 · FR-03 · repo jen s BACKLOG.md (last-id BL-4, na jiné větvi archiv s BL-9) · skript čísla · BL-10 jako dnes · unit: tamtéž (regrese) · před: green (regrese) · po: green
AC-06 · FR-03 · dočasný kořen jen s fixture BACKLOG.md + BACKLOG.done.md (kopie dnešních souborů repa v tests/) · backlog_root, load_backlog, build_backlog, počet backlogs · open/done ve stejném tvaru jako dnes parse_backlog, projekt se počítá, live podle Větev · unit: plugins/claude-monitor/tests/test_backlog.py · před: red (load_backlog neexistoval; část nad parse_backlog green) · po: green
AC-07 · FR-03 · kořen s backlog/README.md i BACKLOG.md · load_backlog · čte se nový formát, výsledek nese upozornění na pozůstatek · unit: tamtéž · před: red · po: green
AC-08 · FR-06 · backlog/ s otevřenými high/low, uzavřeným, ticketem s branch: = aktuální větev, ticketem s title: "A: \"b\"" a souborem bez platného bloku polí · load_backlog / build_backlog · sekce high/medium/low, done s uzavřenými, live s ticketem, název odkódovaný, rozbitý soubor ukázaný pod jménem s důvodem · unit: tamtéž · před: red · po: green
AC-09 · FR-06 · jen backlog/README.md s <!-- last-id: BL-0 --> · build_backlog, počet backlogs · projekt na desce s 0 tickety, backlogs = 1 · unit: tamtéž · před: red · po: green
AC-10 · FR-04 · BACKLOG.md s prioritami cs i en, ticketem s Pozor hned nad víceřádkovým Hotovo když, Větev, blokem požadavků v plotu, názvem s ": " a '"', ticketem bez Hotovo když; archiv s Uzavřeno · převod · soubor na ticket s poli, každý řádek textu zachovaný, ## Done when, README s last-id; čtečka monitoru vrátí stejná ID, názvy a priority · unit: plugins/feature/tests/test_backlog_convert.py · před: red (skript neexistoval) · po: green
AC-11 · FR-04 · neznámý nadpis priority / nečitelný nadpis ticketu / duplicitní ID / existující backlog/ · převod · chyba s důvodem, nic nezapsáno · unit: tamtéž · před: red (skript neexistoval) · po: green
AC-12 · FR-04 · kopie BACKLOG.md + .done.md šesti místních projektů v scratchpadu · převod nanečisto i naostro · všechny projdou, nebo se zastaví s pochopitelným důvodem; počty sedí · command: skript v scratchpadu, nikdy do projektů samotných · před: — skript neexistoval · po: manual: 7 z 8 projektů sedí ID po ID (474 ticketů); gemchat2 převod odmítne s důvodem (neuzavřený ``` na ř. 2413, dvojí BL-91)
AC-13 · FR-01, FR-03, FR-05 · dočasná repa, plugin přes claude -p --plugin-dir · (a) nové repo: backlog-add, backlog-list, uzavření přes backlog-groom; (b) repo s BACKLOG.md: backlog-add, pak backlog-init · (a) vznikne a uzavře se backlog/BL-1.md, git status ukáže jen ten soubor, README netknutý; (b) ticket v BACKLOG.md, značka zvednutá, backlog/ nevznikne; init nabídne převod · manual: zapsat, co se stalo · před: nespuštěno · po: manual: (a) backlog-add vytvořil jen backlog/BL-1.md, list ho ukázal, groom ho uzavřel na místě, git diff jen ten soubor; (b) ticket v BACKLOG.md, značka zvednutá, backlog/ nevznikl, init nabídl převod nanečisto
AC-14 · FR-06 · deska monitoru nad backlog/ z AC-10 · otevřít ticket v prohlížeči · ## Done when a další nadpisy jako nadpisy, ne doslova · manual: snímek obrazovky · před: podle kódu by se nadpis vypsal doslova (nespuštěno) · po: manual: Done when jako nadpis, branch jako pole, rozpracovaný ticket se točí, upozornění na pozůstatek nad seznamem

A-01 · Nový projekt dostane z /feature:backlog-init nový formát. Starý žije dál jen tam, kde už je.
A-02 · Názvy polí, pevné hodnoty (open/closed, high/medium/low) a nadpis ## Done when jsou anglicky v každém jazyce; text, README a další nadpisy v jazyce repa.
A-03 · Aktivní backlog v novém formátu = backlog/README.md se značkou <!-- last-id: BL-N -->. Značka určuje prefix a dno číslování, zapíše ji jen init nebo převod a pak se už nemění. Když jsou oba formáty, platí nový a BACKLOG.md je pozůstatek, na který se upozorní.
A-04 · Převod zachová text ticketu v původním pořadí; řádek „Hotovo když“ se na svém místě změní v ## Done when. Pořadí ticketů v jedné prioritě se ztratí — v novém formátu žádné není.
A-05 · Backlog tohoto repa se v této větvi nepřevádí. Převod přijde po sloučení vlastním příkazem, aby otevřené větve (PR #9, #10) nedostaly konflikt smazání proti úpravě a BL-33 se uzavřel známou cestou.
A-06 · Testy jsou stdlib unittest (python3 -m unittest), nic se neinstaluje. V main dnes žádné testy v Pythonu nejsou; přidávají se tři testy a fixture níže.
A-07 · Větve založené před převodem dostanou při sloučení konflikt smazání proti úpravě BACKLOG.md. Řeší ho model podle skillu: tickety, které v backlog/ chybí, převede ručně a BACKLOG.md smaže. Převod takové větve vypíše (jen ty, jejichž starý backlog má ID, které HEAD nemá).
```

### BL-31 — /feature:start: požadavky na začátku, červené testy a na konci zelené
**Closed:** 2026-12-28 · done · feature/BL-31-pozadavky-cervene-testy
**Oblast:** workflow · plugins/feature/commands/start.md
**Větev:** feature/BL-31-pozadavky-cervene-testy

Zadání se dnes na funkční požadavky nerozpadá a testy vznikají až po kódu, nebo vůbec. Kdo chce
nejdřív červené testy, musí si o ně pokaždé říct. Bez toho se část zadání ztratí mezi plánem
a kódem a test psaný po kódu snadno ověřuje jen to, co kód dělá.

Návrh: jen pokyny v `start.md`, bez skriptů a databáze. V plánu tabulka požadavků se scénáři
dáno / když / pak, před kódem testy, které selžou, a v souhrnu stejná tabulka s výsledkem před a po.

Rozhodnuto: průběžný stav se nikam nezapisuje a složka `.sdlc/` nevznikne. Do ticketu se píše jen
dvakrát, po schválení plánu požadavky se scénáři a na konci výsledek testu před a po u každého
z nich. Práce bez ticketu v backlogu má totéž v popisu commitu nebo PR.
Podrobnosti jsou v `docs/plans/poznatky-z-vetve-factory.md`.

Požadavky schválené s plánem 2026-12-28 (uživatel); FR-02 zúžený uživatelem při konzultaci 2026-12-28 —
mezihlášení červeného stavu v odpovědi model ve dvou cvičných bězích obešel, zůstal samostatný běh:

```
FR-01 · plán /feature:start obsahuje bez vyzvání požadavky se scénáři dáno / když / pak a předpoklady; schvalují se na bráně v kroku 3 · z: Hotovo když
FR-02 · před první změnou zdroje jsou testy ke scénářům napsané, spuštěné a červené, a to samostatným během; pád na chybějícím prostředí za červený neplatí · z: Hotovo když, Pozor
FR-03 · konzultace v kroku 11 ukáže u každého požadavku výsledek před a po · z: Hotovo když
FR-04 · ticket dostane po schválení požadavky a při uzavření výsledky před a po; práce bez ticketu je má v těle commitu · z: Hotovo když, Rozhodnuto
FR-05 · změna bez vlivu na chování nemá scénáře; projekt bez testů ověřuje příkazem nebo ručně, bez stavění testovacího prostředí · z: Pozor
A-01 · Jira issue se nezapisuje zpět do Jiry, požadavky a výsledky jdou do těla commitu
A-02 · pod --yolo se požadavky schvalují jako plán, vlastním návrhem zveřejněným v odpovědi, a blok v ticketu nese --yolo
A-03 · testy ke scénářům píše hlavní kontext v kroku 4; feature:e2e-tester zůstává nezávislým testem zlaté cesty

AC    FR     dáno                               když                                 pak                                                         ověření                před   po
AC-01 FR-01  cvičné repo s BL-1 a testy         /feature:start BL-1 --fast --yolo   plán v .claude/plans/ obsahuje FR a dáno / když / pak       cvičný běh (claude -p)  red    green
AC-02 FR-02  týž běh                            přepis běhu                          test selhal dřív než první úprava slug.py                   cvičný běh             red    green
AC-03 FR-03  týž běh                            závěrečná odpověď                    u každého FR výsledek před a po                             cvičný běh             red    green
AC-04 FR-04  týž běh + „uzavři ticket“          BACKLOG.done.md                      ticket BL-1 nese požadavky i výsledky před a po             cvičný běh             red    green
AC-05 FR-05  —                                  čtení start.md                       výjimky jsou v textu a schvalují se na bráně                ručně                  —      manual: výjimky v textu start.md i na bráně
```

**Pozor:** test, který spadl na chybějícím prostředí, není červený. Změna bez vlivu na chování
a projekt bez testů potřebují výjimku, jinak se kvůli překlepu bude stavět testovací prostředí.
**Hotovo když:** běh nad cvičným ticketem ukáže bez vyzvání požadavky v plánu, testy spuštěné
a červené před změnou kódu a na konci u každého požadavku výsledek před a po, a uzavřený ticket
obsahuje schválené požadavky i tyto výsledky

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
