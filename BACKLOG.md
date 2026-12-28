# Backlog

Práce, která se zrovna nedělá. Priorita je pořadí sekcí; uzavřený ticket se přesouvá do
`BACKLOG.done.md`. Ticket se bere přes `/feature:start BL-<n>`.

## Vysoká priorita

### BL-31 — /feature:start: požadavky na začátku, červené testy a na konci zelené
**Oblast:** workflow · plugins/feature/commands/start.md

Zadání se dnes na funkční požadavky nerozpadá a testy vznikají až po kódu, nebo vůbec. Kdo chce
nejdřív červené testy, musí si o ně pokaždé říct. Bez toho se část zadání ztratí mezi plánem
a kódem a test psaný po kódu snadno ověřuje jen to, co kód dělá.

Návrh: jen pokyny v `start.md`, bez skriptů a databáze. V plánu tabulka požadavků se scénáři
dáno / když / pak, před kódem testy, které selžou, a v souhrnu stejná tabulka s výsledkem před a po.

Rozhodnuto: průběžný stav se nikam nezapisuje a složka `.sdlc/` nevznikne. Do ticketu se píše jen
dvakrát, po schválení plánu požadavky se scénáři a na konci výsledek testu před a po u každého
z nich. Práce bez ticketu v backlogu má totéž v popisu commitu nebo PR.
Podrobnosti jsou v `docs/plans/poznatky-z-vetve-factory.md`.

**Pozor:** test, který spadl na chybějícím prostředí, není červený. Změna bez vlivu na chování
a projekt bez testů potřebují výjimku, jinak se kvůli překlepu bude stavět testovací prostředí.
**Hotovo když:** běh nad cvičným ticketem ukáže bez vyzvání požadavky v plánu, testy spuštěné
a červené před změnou kódu a na konci u každého požadavku výsledek před a po, a uzavřený ticket
obsahuje schválené požadavky i tyto výsledky

## Střední priorita

### BL-32 — Claudemon: ticket a krok u každé session
**Oblast:** přehled · plugins/claude-monitor

Když běží víc sessions nebo noční práce, z karty není poznat, na kterém ticketu session dělá a jak
je daleko. Člověk ji musí otevřít a číst. Údaj se má odvodit z přepisů, které Claude Code ukládá sám,
bez databáze a bez hlášení od agenta.

**Pozor:** review, lint nebo security jdou poznat podle spuštěných agentů, plán a psaní kódu jen
odhadem, a karta to musí přiznat. Pojmenování kroků už řeší plugin `flow-status`, nemá vzniknout podruhé
**Hotovo když:** karta session s `/feature:start BL-<n>` ukazuje ticket a poslední krok, který je
z přepisu doložený, a session bez ticketu vypadá jako dnes

### BL-33 — Backlog: jeden soubor na ticket s poli klíč: hodnota
**Oblast:** backlog · plugins/feature, plugins/claude-monitor

`BACKLOG.md` mění každá větev, která ticket založí nebo uzavře, takže se souběžné větve nedají
sloučit bez ručního zásahu. Priorita, větev a stav jsou navíc jen v textu a program je musí hádat.
S poli nahoře v `backlog/BL-<n>.md` by backlog sloužil jako jednoduchá databáze ticketů v gitu.

Řešení je hotové ve větvi `claude/eloquent-rubin-wdzqbd`, viz `docs/plans/poznatky-z-vetve-factory.md`.

**Pozor:** soubory v gitu neukážou, co právě běží na jiné větvi, od toho je BL-32. Větev starý
formát úplně zrušila; projekty, které se převádět nemají, by s aktualizací pluginu přišly o backlog
**Hotovo když:** dvě větve, z nichž každá založí a uzavře jiný ticket, se sloučí bez konfliktu
a je rozhodnuto a vyzkoušeno, co se stane v projektu, který zůstal u `BACKLOG.md`

### BL-36 — Převzít PR #9 a #10 do monitoru
**Oblast:** přehled · plugins/claude-monitor

PR #9 přidává na kartu součet tokenů session včetně subagentů, #10 hledání v záložce backlogu.
Jsou hotové a čekají od listopadu, s každou změnou monitoru se víc rozcházejí s `main`.

**Pozor:** oba zvedají verzi z 0.10.3, druhý slučovaný ji musí zvednout znovu
**Hotovo když:** #9 i #10 jsou sloučené, nebo zavřené s důvodem

## Nízká priorita

### BL-34 — Backlog: pole depends_on a řetězení ticketů
**Oblast:** backlog · plugins/feature

Že jeden ticket stojí na jiném, je dnes nanejvýš věta v textu. Snadno se začne dřív, než je hotové
to, co potřebuje, a noční běh by neznal pořadí. Pole `depends_on: BL-3, BL-5` by ho určilo.
Staví na BL-33.

**Pozor:** uzavřený ticket ještě neznamená, že je jeho kód v základní větvi. Následující ticket musí
vyjít z větve předchozího, nebo počkat na sloučení. Závislost v kruhu a na neexistující ticket
se musí ohlásit
**Hotovo když:** `/feature:start` upozorní na nesplněnou závislost a výpis backlogu ukáže, které
tickety jdou vzít hned

### BL-35 — Noční běh několika ticketů za sebou
**Oblast:** workflow · plugins/feature

Několik ticketů přes noc dnes znamená jednu dlouhou session, ve které kontext roste a po chybě se
zastaví všechno. Krátký skript by pouštěl tickety po jednom, každý v nové session a vlastní větvi,
a ráno nechal souhrn. Souběh není potřeba. Přehled o běhu dá BL-32, pořadí BL-34.

**Pozor:** `/feature:start` necommitne bez člověka ani s `--yolo`, takže druhý ticket by narazil na
rozdělané změny. Souhlas s commitem do větve ticketu musí dát člověk při spuštění, push nikdy
**Hotovo když:** dva cvičné tickety doběhnou za sebou bez člověka, každý ve své větvi, chyba prvního
nezastaví druhý a souhrn řekne, co se povedlo a co čeká na rozhodnutí

<!-- last-id: BL-36 -->
