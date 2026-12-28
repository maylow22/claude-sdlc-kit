# Pokus: factory jako program

`factory_probe.py` zkouší, jestli tickety může řídit obyčejný program bez LLM. Spouští skutečné
agenty v dočasném repozitáři a není součástí žádného pluginu.

    python3 docs/experiments/factory_probe.py            # model haiku, řádově centy
    python3 docs/experiments/factory_probe.py --model sonnet

Spuštěno 2026-12-25 v cloudové session, Claude Code 2.1.358, čtyřikrát s modelem haiku a jednou se sonnet; souběh dvou `--resume` dvakrát, jen haiku.

| Zkouška | Výsledek |
|---|---|
| Dva tickety naráz se zeptají, skončí a po odpovědi pokračují | Ano. Stejná konverzace, pamatuje si zadání, odpověď použije v kódu. |
| Dotaz v pevném tvaru (stav, text, možnosti) | Ano, přes `--json-schema`. Program nemusí číst volný text. |
| Zpráva agentovi během práce | Ano, přes `--input-format stream-json`. Dorazí mezi příkazy, ještě v témže kroku. |
| Pád uprostřed kroku | Ano, `--resume` naváže. |
| Nepovolený příkaz | Nezasekne se. Je v `permission_denials` a agent o něj požádá dotazem. |
| Druhé spuštění téhož ticketu | `--session-id` ho odmítne, **`--resume` ne**: dva procesy píší do jedné konverzace. |
| Session podle názvu | Ano, `--resume BL-1` ve worktree ticketu. |
| Session na pozadí (`--bg`) | Nezkoušeno. Složku musí nejdřív potvrdit člověk, zřejmě i každý nový worktree. |

Co z toho plyne:

- Factory pouští běhy `claude -p` a sessions na pozadí nepotřebuje.
- Zámek ticketu si musí držet sama, i vůči člověku, který session otevřel v terminálu.
- `claude -p` se na důvěru ve složku neptá a spustí i hooky a MCP servery z repozitáře. Factory
  proto smí pracovat jen ve složkách, které člověk výslovně přidal.

Neověřeno: jak se běhy počítají do předplatného, otevření session v cmuxu a skutečný `/feature:start`
místo cvičného ticketu.

# Pokus: krok jako fork

`fork_probe.py` zkouší, jestli krok může provést jiný agent, aniž by začínal bez kontextu, a jestli
jeho začátek a konec pozná hook. Fork je agent, který zdědí celou dosavadní konverzaci.

    python3 docs/experiments/fork_probe.py               # model haiku, řádově centy

Spuštěno 2026-12-26 v cloudové session, Claude Code 2.1.358, dvakrát s modelem haiku a kontextem asi
41 000 tokenů. Čísla jsou z druhého běhu.

| Zkouška | Výsledek |
|---|---|
| Fork uvnitř běhu (`Agent`, typ `fork`) | Ano, i v `claude -p`. Znal obsah souboru bez čtení. První požadavek vzal z cache 41 838 tokenů a zapsal 521. |
| Fork session (`--resume <id> --fork-session`) | Ano. Z cache 41 776, zapsáno 154. |
| Totéž z jiného worktree | Ano. Z cache 41 776, zapsáno 461. |
| Studená session pro srovnání | Soubor musela přečíst znovu, zapsala 24 487. |
| Hooky `SubagentStart` a `SubagentStop` | Spustí se oba s `agent_type: fork`. Který krok to je, z nich nevyplývá. |

Co z toho plyne: plán, kód a opravy mohou běžet jako fork a stav nemusí hlásit agent. Název kroku je
potřeba předat při spuštění.

Neověřeno: ve které složce fork session z jiného worktree opravdu pracuje. Zbytek ověřují další dva
pokusy.

# Pokus: stav kroku jen z hooků

`step_state_probe.py` zkouší, jestli jde z hooků jednoznačně určit krok ticketu. Hook zapisuje do SQLite
a odmítá špatné pořadí, agent databázi nevidí.

    python3 docs/experiments/step_state_probe.py         # model haiku, řádově centy

Spuštěno 2026-12-26, Claude Code 2.1.358, výsledná podoba jednou s haiku a jednou se sonnet, vše prošlo.

| Zkouška | Výsledek |
|---|---|
| Kód bez hotového plánu | Hook ho odmítne a agent dostane důvod. |
| Fork bez názvu kroku | Hook ho odmítne. |
| Dotaz z forku | Uloží se `question`, ne `done`. Po odpovědi pokračuje týž agent, i v novém procesu. |
| Opravy | Dostane je agent, který psal kód. Název kroku nese zpráva. |
| Výsledek kroku jako JSON | Ano. Tvar dostane fork na začátku od hooku `SubagentStart`, `SubagentStop` ho ověří. Všechny čtyři výsledky v obou modelech vyšly napoprvé. |
| Agent vrátí text místo JSON | Hook ho nepustí skončit a řekne proč, nejvýš třikrát, pak je krok `failed`. První odmítnutí stačilo, vyčerpání pokusů se nezkoušelo. |
| Výsledek uvádí soubor, který neexistuje | Kontrola ho odmítne (zkoušená přímo, bez agenta). |
| Zabitý proces | Hook konce nepřijde, krok zůstane `running` a další start session ho označí `interrupted`. |
| Dva forky naráz | Přiřadí se správně (jednorázová zkouška s haiku, ve skriptu není). |

Na co si dát pozor:

- **Konec forku neznamená hotovo.** Rozhoduje až `status` v JSON, konec s dotazem vypadá stejně.
- **Dokud session po pádu nikdo neobnoví, krok vypadá jako běžící.** Čtenář stavu musí ověřit i to, že
  proces žije.
- Po `SendMessage` běží fork na pozadí a hlavní agent mezitím ohlásí `Stop`. Ten konec kroku neznamená.

# Pokus: jeden kontext proti forkům na skutečném ticketu

Hotový ticket BL-3 (rozdělaný pohled přežije refresh) se v kopii repa z doby před ním udělal znovu,
2026-12-26, model sonnet, dvakrát po dnešku v jednom kontextu a dvakrát s forky. Zadání kroků bylo
stejné: analýza, plán, kód, nezávislé review a opravy. Nešlo o celý `/feature:start`. Jednotky jsou
tisíce vstupních tokenů po přepočtu na ceny (zápis do cache 1,25 nebo 2, čtení 0,1, výstup 5), bez review.

| Běh | Jednotky | Největší hlavní kontext | Čas s review | Zkouška v prohlížeči |
|---|---|---|---|---|
| Jeden kontext 1 | 444 | 98 tisíc | 323 s | 8 z 8 |
| Jeden kontext 2 | 398 | 94 tisíc | 253 s | 8 z 8 |
| Forky 1 | 406 | 61 tisíc | 280 s | 8 z 8 |
| Forky 2 | 486 | 71 tisíc | 281 s | 8 z 8 |

Původní kód v téže zkoušce neprošel v pěti ze sedmi tehdejších bodů, osmý (sbalení dlaždic) přibyl až pak.
V obou bězích s forky se všechny tři kroky zapsaly správně.

- **Forky na malém ticketu neušetřily.** Rozdíl je v rozptylu mezi běhy. Kvalita vyšla stejně.
- **Hlavní kontext byl asi o třetinu menší.** U většího ticketu to může znamenat i úsporu, změřeno to není.
- Důvod pro forky je tedy zatím spolehlivý stav, ne cena.

Skripty tohoto porovnání uložené nejsou.

# Pokus: hooky u čistých agentů

Jednorázová zkouška před BL-14, 2026-12-26, haiku, skript uložený není. `SubagentStart` a `SubagentStop`
se spustí i u čistých agentů z pluginu, samostatně i uvnitř `Workflow`. Kontext ze startu k agentovi
dorazí, odmítnutý výsledek agent opraví a skript workflow dostane až ten opravený. Výjimka: agent se
schématem ve workflow vrací výsledek nástrojem `StructuredOutput` a hook konce jeho text nevidí.

# Pokus: hooky u pokračujícího forku

Jednorázová zkouška k BL-25, 2026-12-26, Claude Code 2.1.358, haiku, skript uložený není.

- Zpráva přes `SendMessage` spustí u téhož agenta znovu `SubagentStart` i `SubagentStop`, ID zůstává
  stejné. Platí to i v novém procesu po `--resume`.
- Hook před `SendMessage` vidí adresáta v `to` a text v `message`.
- Zpráva nedosažitelnému agentovi není selhání nástroje: přijde běžný `PostToolUse` a v odpovědi je
  `success: false`. `PostToolUseFailure` se nespustí.

# Pilot: dnešní `/feature:start` proti nové verzi

Ticket BL-3 znovu v kopii repa z doby před ním, celý `/feature:start BL-3 --fast --yolo`, 2026-12-27, sonnet,
všechny čtyři běhy naráz. Stará verze je `feature` 0.8.0 z `main`, nová 0.11.0 z větve. Tokeny jsou v ceně
vstupních (cache 1,25 a 0,1, výstup 5) včetně agentů.

| Běh | Tokeny | Cena | Čas do konzultace | Testy v repu | Oprava po review |
|---|---|---|---|---|---|
| Stará 1 | 678 tisíc | 1,30 USD | 197 s | žádné | ne |
| Stará 2 | 708 tisíc | 1,36 USD | 251 s | žádné | jedna drobnost |
| Nová 1 | 1,0 M | 1,72 USD | 369 s | 9 | ano, druhé kolo |
| Nová 2 | 1,0 M | 1,73 USD | 349 s | 9 | ano, druhé kolo |

- **Nová verze stojí asi o 30 % víc peněz a trvá o 60 % déle.** Za to přibyly testy ke každému scénáři a
  doložený výsledek. Stará verze skončila bez testu, ověřil ji jen autor v prohlížeči.
- **Že by nový kód byl lepší, z toho neplyne.** Všechny čtyři verze řeší totéž podobně. Testy nové verze na
  kód staré použít nejde, čtou jiné klíče úložiště.
- Zásahy člověka do konzultace nebyly žádné, `--yolo` je vypíná. Běžný provoz s dialogy porovnaný není.
- **Pilot našel chybu:** projekt bez testů neměl příkaz pro finální běh a nešel si ho uložit, dokud testy nebyly
  v commitu. Proto je `sdlc.py final --junit`. S ním se oba nové běhy uzavřely (cena navíc asi 0,15 USD).
- Strop 5 M tokenů odpovídá zhruba pěti takovým ticketům.
- Je to malý ticket tohoto repozitáře. O projektu s databází, buildem nebo pomalou sadou testů to nic neříká.

Skripty uložené nejsou.

# Pokus: kdo má být autorem a odkud brát stav

2026-12-27, sonnet, základ je `feature` 0.8.0 z `main` a v každé variantě se změnil jen autor. Každý ticket dvakrát.
Kontroly byly všem předepsané stejně: review plánu, review kódu, dokumentace a security, každá jedním agentem.

- **A** původní verze, analýza, plán i kód v hlavním kontextu
- **B** plán a kód píšou dva forky, opravy dostane fork s kódem
- **C** hlavní agent jen řídí, čistý agent `author` udělá analýzu, rozpad a plán jako jeden krok a po schválení i kód

| Ticket | | Tokeny | Hlavní + autor | Cena | Čas |
|---|---|---|---|---|---|
| BL-3, malý | A | 470 tisíc | 239 | 0,95 USD | 190 s |
| | B | 675 | 376 | 1,23 USD | 286 s |
| | C | 578 | 300 | 1,09 USD | 340 s |
| BL-1, střední | A | 552 | 272 | 1,09 USD | 220 s |
| | B | 692 | 406 | 1,26 USD | 270 s |
| | C | 640 | 388 | 1,19 USD | 324 s |
| BL-90, větší, se schvalováním a připomínkou na konci | A | 1384 | 664 | 2,48 USD | 624 s |
| | B | 1754 | 810 | 3,02 USD | 818 s |
| | C | 1874 | 926 | 3,23 USD | 1076 s |

- **Jeden kontext vyšel nejlevněji i nejrychleji v každém ticketu.** Hlavní kontext se rozdělením zmenšil ze 146 na 70 až
  75 tisíc, ale platí se za dva. Jednou uložený kontext se čte za desetinu ceny, takže zmenšení ušetří málo.
- Kvalita vyšla stejně: nezávislé zkoušky BL-1 a BL-90 prošly u všech. U BL-3 se pět běhů ze šesti ve dvou bodech lišilo od
  tehdejšího řešení, ticket je ale výslovně neurčuje.
- **Stav jde odvodit z událostí bez forků a bez jediného tokenu.** Hook zapisuje, kdo se spustil, kdo skončil a kdo změnil
  obsah worktree. Kroky všech šesti běhů A z toho vyšly bez rozporu, včetně návratů a čekání na uživatele.
- Z událostí samotných se nepozná, zda odpověď uživatele plán schvaluje, nebo ho vrací. To musí zapsat jeden výslovný záznam.
- Dva běhy na variantu jsou málo na přesná procenta. Pád session, dlouhé pauzy s vychladlou cache a tickety, které přesáhnou jedno
  okno, zkoušené nejsou. Právě u posledních by rozdělení mohlo mít smysl.

V `authors/` je záznam událostí, odvození stavu, výroba variant, zadání BL-90 a jeho kontrola. Cesty v nich odpovídají zkušebnímu adresáři.

## Dodatek: kolik stojí samotné forky

Stejné podmínky, tentýž den. P je `feature` 0.10.0 těsně před forky (BL-13 a BL-14), N je 0.11.0 s forky a X je
táž 0.11.0 s forky vypnutými (`CLAUDE_CODE_FORK_SUBAGENT=0`). Průměr z běhů BL-3 1, BL-3 2 a BL-1 2, A je původní 0.8.0.

| Verze | Cena | Čas |
|---|---|---|
| A · 0.8.0 | 0,94 USD | 186 s |
| P · 0.10.0 před forky | 1,14 USD | 303 s |
| N · 0.11.0 s forky | 1,30 USD | 285 s |
| X · 0.11.0 bez forků | 1,08 USD | 230 s |

- **Zdražují forky, ne to, co přišlo po nich.** Bez nich stojí dnešní verze asi o 15 % víc než původní, s nimi asi o 40 %.
- Mezi P a X je rozdíl v rozptylu běhů, neplyne z něj, že by X byla levnější.
- První běh BL-1 se nepočítá u žádné verze: v N a X ho po opravě zastavilo zadání pokusu („review neopakuj“) proti pravidlu, že
  změněný kód musí review vidět. Druhé kolo review tedy v těchto cenách není.
- Plán a kód hlásí v P i X agent sám. Plán přitom často zapsal až dodatečně, s nulovou délkou. Stav je proto lepší odvodit z událostí.

## Po odstranění forků

`feature` 0.11.0 bez forků, stav odvozený z událostí (M). Ostatní podmínky stejné, jen zmizel zákaz opakovat review po
opravě, takže **ceny M obsahují i druhé kolo review, když k němu došlo**. V bězích A druhé kolo zakázané bylo. Dva běhy na ticket.

| Ticket | A · 0.8.0 | M | M, čas | Druhé kolo v M |
|---|---|---|---|---|
| BL-3, malý | 0,95 USD, 190 s | 1,15 USD | 250 s | ne |
| BL-1, střední | 1,09 USD, 220 s | 1,38 USD | 314 s | ano, v obou |
| BL-90, větší | 2,48 USD, 624 s | 2,81 USD | 699 s | ano, v obou |

- Proti původní verzi je M dražší asi o 21, 27 a 13 %. Forky (B) byly dražší o 29, 16 a 22 %, ovšem bez druhého kola, takže se obě řady
  přímo srovnat nedají. U BL-3, kde druhé kolo nebylo, vychází M na 1,15 USD proti 1,24 USD verze 0.11.0 s forky.
- Kroky všech sedmi běhů se zapsaly samy, včetně návratů z review a připomínky uživatele. Plán ale trvá v záznamu jen 0 až 4 s: agent ho
  píše zároveň s požadavky, takže většina jeho času patří ke kroku `requirements`.
- Sedmý běh byl zabitý uprostřed kódu a po obnovení se dokončil. Ukázal chybu (vynechaný krok zakryl rozdělaný kód a ten dostal
  druhé kolo), opravenou a ověřenou testem.
- Nezávislé zkoušky BL-1 a BL-90 prošly. BL-3 se liší v týchž dvou bodech, které ticket neurčuje.
- V jednom běhu BL-90 skončilo poslední review závažným nálezem v README. Opravil ho krok dokumentace a review už znovu neběželo, agent to v souhrnu přiznal.

### Proč má nová verze víc volání

Volání hlavního agenta po jednom, jeden běh A a jeden M na ticketech BL-1 a BL-3. Většinu rozdílu dělá oprava po review s druhým kolem, finální běh a
souhrn. Zbytek bylo zakopávání o nástroj: `--flags "--yolo"` příkaz odmítl, nespárovaný test neřekl, jak se má zapsat, a
testy nad původním kódem se v projektu bez `/feature:setup` nespustily **ani v jednom ze čtyř běhů, které je zkusily**. Přípravný příkaz nebylo kam zadat.

Po opravě (`--prepare`, výpis nalezených testů, `--flags=`) prošly tři běhy: oba s testy došly k `RED` na původním kódu a k `GREEN` ve finálním
běhu. BL-3 stál 1,21 a 1,26 USD a 222 a 270 s, BL-1 1,24 USD a 263 s, vždy i s druhým kolem, protože se opravují i drobné nálezy.
Druhé review stojí zhruba polovinu prvního, 4 až 6 % běhu. Úspora z oprav nástroje se v rozptylu běhů nepozná.

## Software factory

Malý projekt v Node, pět ticketů, BL-4 závisí na BL-3, sonnet, `--fast`. Schvaloval skript, a to hned, čas tedy neobsahuje čekání na člověka.

| Ticket | Cena | Poznámka |
|---|---|---|
| BL-1 | 1,25 USD | našel příkazy projektu, ostatní na ně asi 20 s čekaly |
| BL-2 | 1,38 USD | |
| BL-3 | 1,12 USD | |
| BL-5 | 1,27 USD | |
| BL-4 | 1,03 USD | spustil se do 2 s po dokončení BL-3 |

- Ceny jsou dopočtené z tokenů v přepisech sazbou 3 a 15 USD za milion, ne z výpisu Claude Code.
- Po schválení plánů doběhlo všech pět za 248 s. Čas z práce všech dohromady jsme neměřili, zrychlení proto neuvádíme.
- První verze pravidel nechala tři ze čtyř ticketů zastavit už na potvrzení zadání, před plánem. Teď se zadání potvrzuje spolu s plánem.
- **9 z 10 dvojic hotových větví se nedalo sloučit**, pokaždé jen kvůli `BACKLOG.md` a `BACKLOG.done.md`. Se sloučením po ticketech a
  `refresh` prošlo všech pět squash mergem za sebou bez ručního zásahu, na `main` pak prošlo všech 20 testů.
- Ticket začatý v hlavní složce se přesunul s necommitnutou prací a pokračoval ve stejné konverzaci. Po `kill -9` factory i agenta uprostřed
  kódu ho nová factory dokončila. Tento běh ukázal chybu, factory zapnutá na větvi ticketu ji brala jako základní; opraveno.
- Zahození ukončilo i příkaz, který agent zrovna spouštěl ve vlastní skupině procesů.

### Jeden soubor na ticket (BL-30)

Stejný projekt, sonnet, pole `klíč: hodnota` nahoře v souboru: `/feature:backlog-init` převedl `BACKLOG.md` s pěti tickety, `/feature:backlog-add`
založil šestý a BL-2 a BL-5 pak běžely souběžně ve factory, obě hotové za 188 s se skriptem, který hned schvaloval. Každá větev změnila
z backlogu jen svůj soubor a obě se sloučily obyčejným `git merge` bez `refresh`. Dříve skončilo konfliktem 9 z 10 dvojic.

Dvě větve proti sobě v Gitu, bez agentů:

| Co větve udělaly | Jeden JSON | Jeden XML | Soubor na ticket |
|---|---|---|---|
| každá uzavřela jiný ticket | v pořádku | v pořádku | v pořádku |
| každá založila nový ticket | konflikt | konflikt | v pořádku |
| každá jeden uzavřela a jeden založila | konflikt | konflikt | v pořádku |
