# Claude SDLC Kit a Claudemon
## Plán vývoje od zadání po prokázané splnění požadavků

Návrh k rozhodnutí · 24. 12. 2026 · [maylow22/claude-sdlc-kit](https://github.com/maylow22/claude-sdlc-kit)

**Cíl první verze** — u každé změny chování ukázat, který požadavek ji vyvolal, jak se projevovalo původní chování a jaký výsledek má stejná kontrola nad finální změnou. Výsledek i důkaz si uživatel přečte v terminálu. Claudemon je zobrazí ve třetím vydání. O uzavření rozhoduje člověk.

Zachovat vlastní pluginy, lokální provoz, Git a Python se standardní knihovnou. Cizí orchestrátory slouží pouze jako inspirace. Všechno, co umí stránka, jde i příkazem z terminálu bez běžícího webu.

**Pořadí** — nejdřív prokazatelné splnění jednoho ticketu, pak orchestrace více ticketů, nakonec GUI. Factory potřebuje spolehlivé „splněno“, jinak by jen věřil tvrzení agentů. GUI potřebuje hotová data.

## 1. Co se mění

Dnes [feature:start](https://github.com/maylow22/claude-sdlc-kit/blob/main/plugins/feature/commands/start.md) používá Done when při plánování a při uzavření backlogu. [E2E tester](https://github.com/maylow22/claude-sdlc-kit/blob/main/plugins/feature/agents/e2e-tester.md) pracuje po implementaci a může vrátit SKIPPED. [Monitor](https://github.com/maylow22/claude-sdlc-kit/blob/main/plugins/claude-monitor/tools/claude_monitor.py) zobrazuje sessions a backlog. Nově vznikne trvalý záznam požadavků, předepsaných kontrol a jejich výsledků.

| Úroveň | Otázka | Příklad |
|---|---|---|
| Ticket | Jaký výsledek chce uživatel? | Správce stáhne přehled faktur za období. |
| Funkční požadavek (FR) | Co musí produkt umět? | Export respektuje zvolené období. |
| Akceptační scénář (AC) | V jaké situaci a s jakým očekávaným výsledkem? | Obě krajní data patří do exportu. |
| Kontrola | Jak to ověříme? | Integrační test porovná přesnou množinu ID. |
| Implementační úkol | Co je potřeba naprogramovat? | Upravit filtr dotazu. |

Požadavek může mít více scénářů. Jeden test může pokrýt více scénářů, pokud report rozlišuje jejich výsledky. Dokončení programátorských úkolů samo o sobě žádný scénář nesplní. Zpočátku zůstávají FR uvnitř jednoho ticketu. Samostatné podtickety vznikají pouze pro nezávisle dodávatelné části.

## 2. Požadavky u každého ticketu

**Každý ticket, který mění chování, má alespoň jeden požadavek a každý požadavek alespoň jeden ověřitelný scénář.** Platí i pro drobnou opravu a režim --fast. Malému ticketu zpravidla stačí jeden nebo dva požadavky. Pokud je Done when jednoznačné, použije se přímo jako FR-01. Schválení je součástí plánu bez dalšího dialogu.

**Výjimka: změna bez dopadu na chování** — překlep, text, styl, komentář. Stačí Done when a ruční potvrzení při konzultaci. Soubor požadavků ani výchozí běh nevznikají a ticket nese štítek „Bez scénářů“. Výjimku navrhne agent ve skladbě kroků a schválí ji uživatel v kroku 3. Pokud finální diff chování změní, výjimka padá a požadavky se doplní.

Zobrazení v Claudemonu (třetí vydání, do té doby stejné údaje vypíše CLI):

- V backlogu má každá karta počítadlo splněných požadavků. Před rozpadem ukáže „Čeká na rozpad“, nikdy 0/0 splněno.
- Detail ticketu má vždy viditelnou sekci Požadavky, od návrhu přes testování až po archivaci. U jednoho či dvou požadavků rovnou zobrazit očekávání, výchozí a poslední výsledek. U větších zobrazit seznam FR s rozbalovacími scénáři a filtrem nesplněných.
- Postup workflow a splněné požadavky zobrazit zvlášť. Fáze „Review“ nevypovídá o tom, zda je splněno 1/2 nebo 2/2.
- U starého ticketu bez struktury nabídnout převod z Done when při prvním spuštění. Historicky uzavřené tickety bez důkazů označit „Bez záznamu“.

**Drobná oprava** — „Enter odesílá formulář dvakrát“. FR-01 vyžaduje, aby jedno stisknutí Enter vytvořilo právě jednu objednávku. V jednom řádku uvidí uživatel „Před úpravou 2 objednávky · Po úpravě 1 objednávka · Splněno 1/1“. Kliknutím otevře konkrétní test.

### Pilotní ticket s více požadavky

**Ilustrační příklad** — faktury lze exportovat do CSV za vybrané období. Přístup má jen správce. Následující hodnoty simulují stav po prvním pokusu o implementaci.

| Požadavek | Scénář | Kontrola | Před | Nyní |
|---|---|---|---|---|
| FR-01 Období | AC-01 První i poslední den jsou zahrnuty | API test | RED | GREEN |
| FR-01 Období | AC-02 Faktury mimo rozsah chybí | API test | RED | RED |
| FR-02 Oprávnění | AC-03 Uživatel bez oprávnění dostane 403 a žádná data | Integrační test | PASS | GREEN |
| FR-03 Formát | AC-04 CSV zachová diakritiku i čárku v názvu | Test parserem | RED | GREEN |

**2 ze 3 požadavků splněny · 3 ze 4 scénářů prošly · uzavření blokuje AC-02.** Kliknutí na AC-02 ukáže vstupní data, očekávané a skutečné ID, verzi testu, příkaz, čas, výstup a tlačítko pro opakování. FR-02 byl funkční už před změnou. Započítá se jako ochrana proti regresi.

## 3. Průchod jedním ticketem

1. **Rozpad na požadavky.** Hlavní agent načte Jira, BL nebo volný text. Každou část zadání a Done when propojí se stabilním ID požadavku. Navrhne pozitivní, hraniční a relevantní negativní scénáře ve formátu dáno / když / pak. Doplněné předpoklady označí k potvrzení. Nejasný výsledek vrátí jako otázku.
2. **Kontrola a schválení.** Rozšířit stávající plan review o kontrolu pokrytí v obou směrech. Každá povinnost má scénář a každý scénář má oporu v zadání nebo schváleném upřesnění. Uživatel schválí rozsah, scénáře, způsob ověření a plán v dnešním kroku 3. Uloží se revize. Ve stejném kroku se rozhodne, zda testy píše autor kódu, nebo izolovaný tester.
3. **Testy a výchozí běh.** U malého ticketu píše testy autor kódu. U většího je před krokem 4 napíše izolovaný tester, který dostane schválené scénáře a výchozí revizi, smí přidat testy a fixture a produktový kód měnit nesmí. Výchozí výsledek v obou případech pořizuje **nástroj, ne agent**: založí dočasný worktree z výchozího commitu, přenese do něj pouze testy, fixture a konfiguraci testů, spustí cílené testy, zaznamená výsledek a worktree uklidí. Běh nezávisí na stavu implementace, proto jde provést i po ní. Využije se nejnižší vhodná úroveň, která skutečně ověří uživatelský výsledek. E2E zůstává pro celý průchod aplikací.
4. **Implementace.** Fork hlavního agenta (část 5) postupuje po funkčních celcích, průběžně spouští dotčené scénáře a po opravách kontroluje regrese. Zachovat stávající rozdělení kontextu, lint, E2E, nezávislé review, opravy a dokumentaci.
5. **Finální kontrola.** Security zůstává poslední kontrolou diffu. Teprve po ní a po opravách jejích nálezů se jednou spustí celá schválená sada včetně dříve zelených scénářů a dohodnuté regresní sady. Jakákoli další změna kódu, testů či dokumentace produktu zneplatní výsledek finálního běhu a sada se spustí znovu. Která automatická kontrola je změnou „dotčená“, se neodhaduje. Review a security se před sadou zopakují nad rozdílem od verze, kterou viděly naposledy. Celý okruh popisuje Vracení mezi kroky v části 4.
6. **Konzultace a uzavření.** Krok 11 ukáže výsledky i při blokaci. Krok 12 znovu ověří shodu schválené revize, obsahu a důkazů před přesunem do BACKLOG.done.md. Samotný administrativní přesun ticketu evidovat odděleně. Zachovat výslovný souhlas s commitem a pushem i ruční otevření PR přes URL.

## 4. Co znamená červená a zelená

| Výchozí stav | Význam | Další postup |
|---|---|---|
| RED | Test skutečně proběhl a selhal na očekávaném chování | Povolit implementaci |
| PASS | Chování už funguje | Ověřit citlivost testu, ponechat jako regresi. U údajně reprodukované chyby vyjasnit rozpor |
| MISSING | Scénář je v plánu označený jako nové chování a test spadl, protože endpoint, modul nebo prvek ještě neexistuje | Povolit implementaci. Platí jako RED, jakmile tentýž test nad finální verzí projde |
| BLOCKED | Chybí prostředí, test nespadl na očekávané podmínce nebo je nestabilní | Odstranit překážku, opakovat |
| MANUAL | Automatické ověření není účelné nebo dostupné | Člověk předem schválí postup, zaznamená výchozí a finální pozorování |

MISSING od BLOCKED odliší kontrolní běh: ve stejném dočasném worktree musí projít alespoň jeden existující test. Pokud neprojde nebo projekt žádný nemá, ověří se aspoň start runneru a výsledek nese poznámku. Bez označení „nové chování“ v plánu je chyba importu nebo 404 vždy BLOCKED.

GREEN vyžaduje úspěch všech povinných automatických kontrol scénáře nad aktuálním obsahem. Ruční výsledek má vlastní štítek „Ručně potvrzeno“ se jménem a časem. SKIPPED, chybějící výsledek, nulový počet spuštěných testů ani starší výsledek se nezapočítají. Požadavek je splněn jen při splnění všech jeho scénářů. Ticket lze uzavřít jen při splnění všech schválených požadavků a ostatních povinných kontrol.

- Změnu scénáře, odstranění testu či oslabení očekávání zobrazit jako diff. Vyžádat schválení a nový výchozí běh dotčených kontrol proti původnímu produktu. Historii zachovat.
- --fast může zkrátit volitelné kontroly. --full je rozšíří. Ani jeden nepřeskočí akceptaci. Výjimka pro změnu bez dopadu na chování z části 2 je samostatné rozhodnutí, nikoli důsledek --fast. --yolo může pokračovat se schválenou sadou, nesmí sám schválit změnu rozsahu, manuální výsledek ani obejít konzultaci.
- U čistého refaktoringu chránit chování průchodem PASS → GREEN. U čisté dokumentace použít schválenou kontrolu dokumentu. Nevyrábět umělé selhání.
- U podticketů spustit nad společnou výslednou verzí i scénáře rodiče. Pouhý součet úspěchů jednotlivých větví nestačí.

### Vracení mezi kroky

Kontrolní agent kód neopravuje. Vydá verdikt CHANGES s nálezem a ticket se vrátí tomu, kdo ho umí vyřešit. Návrat spouští workflow podle verdiktu, agenti si práci nepředávají mezi sebou.

| Kdo vrací | Komu | Co poběží znovu |
|---|---|---|
| Review plánu | Plán | Plán a jeho review |
| E2E, Lint | Kód | Kód, E2E, Lint |
| Review | Kód | Kód, E2E, Lint, Review nad rozdílem |
| Security, nález v kódu | Kód | Kód, E2E, Lint, Review a Security nad rozdílem |
| Security, nález v dokumentaci | Dokumentace | Dokumentace, Security nad rozdílem |
| Finální běh | Kód | Kód, E2E, Lint, Review a Security nad rozdílem, Finální běh |
| Člověk u schválení nebo konzultace | krok, který vybere, s povinným komentářem | vše od vybraného kroku, Review a Security nad rozdílem |
| Kdokoli, když je chybné samotné zadání | Rozpad na požadavky | nová revize požadavků a nové schválení člověkem |

- **Levné automatické kontroly běží po každé změně vždy:** E2E, lint a finální běh, pokud už proběhl. Co je změnou dotčené, se neodhaduje.
- **Drahé kontroly se opakují nad rozdílem.** Review, security a dokumentace, pokud už proběhly, dostanou diff od verze, kterou viděly naposledy. Žádná změna kódu tak nezůstane bez review, ani oprava po security nebo zásah člověka, a celý diff se nečte znovu.
- **Druhý pokus kontroly je nový agent s čistým kontextem a seznamem předchozích nálezů.** Ověří, že jsou opravené. Nově smí vrátit jen blokující nález, tedy nesplněný scénář, chybu v chování nebo security critical a high. Ostatní nové postřehy zapíše do shrnutí. Historii sporu nedostane. Bez tohoto omezení každé kolo najde jiné drobnosti a vracení neskončí.
- **Po dvou automatických kolech téhož kroku rozhoduje člověk:** ještě jedno kolo, nebo odložit nález. Odložený nález se zapíše do shrnutí ticketu. Odložit nejde nesplněný scénář ani security nález critical a high. Limit se počítá pro každý vracející krok zvlášť a návrat člověkem ho vynuluje.
- **Dvě pojistky navíc.** Stejný nález podruhé jde k člověku hned. Ticket má cenový strop a při jeho překročení se zastaví u člověka také. Výchozí hodnotu stropu určí pilot.
- **V GUI je návrat vidět na třech místech.** Blok v diagramu ukáže u stavu dole i kolo, například „Lint, round 2“, a po najetí směr a důvod. Detail přidá důvod, co poběží znovu, a oblouk mezi kroky. Mezi čekající věci se dostane až rozhodnutí člověka, automatická kola ho neruší.
- **Každé kolo zůstává v historii** s důvodem, výstupem a cenou. Nic se nepřepisuje.

## 5. Technický návrh

- **Specifikace v Gitu.** Zachovat stručné Done when. Každý ticket má složku .sdlc/<ticket>/ s požadavky (requirements.json), schváleným plánem, rozhodnutími z bran a závěrečným shrnutím. Složka cestuje ve feature větvi. Soubory po schválení plánu jsou jeden commit, shrnutí jde do commitu s kódem. Agenti sami necommitují a oba commity podléhají dnešnímu výslovnému souhlasu. První z nich se schvaluje spolu s plánem v kroku 3. S --yolo se neprovede a jeho soubory jdou až do závěrečného commitu. requirements.json nese ID, zdroj, revizi, požadavky, scénáře, očekávání a odkazy na testy. GUI ho vykreslí čitelně. Staré BL tickety načítat beze změny. Volný text dostane lokální ID. Citlivá data z Jiry nekopírovat automaticky.
- **Stav běhu.** Lokální SQLite mimo worktree, například ~/.claude/sdlc/sdlc.sqlite3. Oddělit projekt, ticket, revizi zadání, běh, pokusy, schválení a důkazy. **Zapisující modul vlastní plugin feature**, protože se oba pluginy instalují a verzují zvlášť. claude-monitor databázi pouze čte a kontroluje verzi schématu. Akce ze stránky volají program factory z pluginu feature. Bez něj monitor nabízí jen čtení. Stavové přechody ověří Python. Model dodává návrhy a vysvětlení.
- **Co zápis stavu spustí.** Agent do databáze nezapisuje nikdy, všechny cesty vedou přes stejné CLI:

  | Situace | Co zápis spustí |
  |---|---|
  | Start, pauza, odpověď, schválení a konec běhu ve factory | Factory, protože to sama provádí |
  | Schválení při ručním /feature:start v terminálu | Hlavní agent zavolá CLI po odpovědi člověka. Zápis nese revizi, kterou člověk viděl |
  | Krok ve forku: plán, implementace, opravy | Hook Claude Code na začátku a konci forku. Název kroku dostane fork při spuštění, hook sám zná jen typ agenta |
  | Krok v čistém subagentovi, například review, lint nebo security | Stejný hook |
  | Testy | Nástroj, který je spustil |
  | Analýza v hlavním agentovi | Začíná spuštěním ticketu a končí uložením requirements.json přes CLI, které ho ověří |

- **Kroky autora běží jako fork (P13).** Dnes hlavní agent drží analýzu, plán, kód i opravy v jednom kontextu, ten roste a hranice kroků nejsou vidět. Fork je agent, který začne s celou dosavadní konverzací a s její už načtenou cache.
  - **Hlavní agent** načte zadání, udělá analýzu, mluví s člověkem a spouští kroky. Je to společný základ všech forků.
  - **Plán** napíše fork do souboru, schvaluje se v hlavní konverzaci. **Kód** píše další fork, který zná analýzu i schválený plán. Do hlavního kontextu se vrátí jen závěrečná zpráva.
  - **Opravy** dostane znovu agent, který psal kód. Když už není k dispozici, udělá je nový fork nad diffem a nálezy.
  - **Plan review, E2E, lint, review, dokumentace a security zůstávají čistí agenti.** Fork by zdědil důvody autora a kontrola by přišla o nezávislost.
  - **Dotaz** fork položit přímo nemá. Vrátí ho hlavnímu agentovi, ten se zeptá člověka a fork pokračuje s odpovědí.
  - **Omezení.** Fork podle dokumentace dědí model i nástroje, levnější model na kód tak nepůjde. Cache forků vydrží ve výchozím nastavení 5 minut, po delší pauze se kontext načte znovu za plnou cenu.
  - [Pokusy](../experiments/README.md) potvrdily teplý start, dotaz z forku, návrat k němu i po restartu a zápis stavu jen z hooků. Na malém skutečném ticketu forky neušetřily, vyšly stejně draho a stejně kvalitně. Hlavní kontext byl asi o třetinu menší. Důvodem je tedy spolehlivý stav, úspora u velkého ticketu změřená není.
  - **Konec forku neznamená hotovo,** může skončit i dotazem. Rozhoduje výsledek, který vrátí.
- **Každý agent vrací data, ne text.** Platí pro forky i čisté agenty. Výsledek je jeden JSON: stav done nebo question, shrnutí, změněné soubory a dotaz s možnostmi. Kontroly k tomu přidají verdikt a seznam nálezů se závažností, souborem a řádkem.
  - Tvar dostane agent na začátku od hooku, na konci ho hook ověří a uloží. Neplatný výsledek odmítne s důvodem, nejvýš třikrát, pak je krok neúspěšný. Kde agenta pouští workflow nebo claude -p, hlídá tvar jejich vlastní schéma.
  - **JSON zaručí tvar, ne pravdu.** Co jde ověřit, ověří program: zda soubory existují a diff odpovídá. Výsledek testů se nebere z agenta, ale z nástroje, který je spustil.
  - Člověk dál čte text. Shrnutí a nálezy z dat vykreslí Claudemon nebo hlavní agent.
- **Pojistka proti zapomenutému hlášení.** Další krok nezačne, dokud předchozí nemá uložený výsledek. Skončí-li běh bez něj, krok se označí jako přerušený. Po pádu to udělá až další start session, do té doby musí čtenář stavu ověřit, že proces žije. Zapomenutí tak ticket viditelně zastaví a stav potichu nelže. Dnešní flow-status takovou pojistku nemá a kroky hlavního agenta závisí jen na tom, že je model nahlásí. S forky už krok nejde zapomenout nahlásit, ale hlavní agent ho pořád může zapomenout spustit. Samostatný běh pro každý krok by hranice znal vždy, ale ruční /feature:start by neřešil a první vydání factory nemá. Zůstává jako záložní řešení, kdyby forky, hooky nebo pojistka v pokusu neobstály.
- **Důkaz.** Ukládat výchozí commit, otisk relevantního obsahu včetně necommitnutých a nových souborů, verzi testu, ID scénáře, identitu runneru, počet testů, čas, výsledek a cestu k lokálnímu reportu. Zahrnout konfiguraci a fixture. Samotné HEAD nestačí, protože kód se commituje až na konci. Z otisku vynechat závěrečné shrnutí a administrativní přesun ticketu, které vznikají až po finálním běhu. Revize requirements.json se hlídá zvlášť.
- **Formát výsledků.** První adaptér čte JUnit XML, které umí pytest, Playwright i Vitest a které Python zpracuje standardní knihovnou. Scénář se s testem páruje přes ID v názvu testu, například AC-02. Runner bez JUnit výstupu, například unittest, dostane vlastní adaptér až podle potřeby.
- **Výstup kroku.** U každého pokusu uložit verdikt, závěrečnou zprávu agenta nebo report nástroje, cílový krok návratu a otisk diffu před krokem a po něm. Z otisků GUI složí celý diff i samotnou poslední opravu. Celý přepis práce agenta se nekopíruje, uloží se jen odkaz na transcript, který může časem zmizet.
- **Cena kroku.** U každého pokusu uložit model, čas a tokeny rozdělené na vstup, výstup a cache. Subagent má vlastní součet. Kroky hlavního agenta se oddělí podle začátku a konce kroku v transcriptu, takže jde o přibližnou hodnotu. Částka v dolarech je odhad podle ceníku API, u předplatného se neúčtuje. Neznámý model ukáže jen tokeny. Neměřený krok má „neměřeno“, nikdy nulu. Detail ukáže i průběh spotřeby v čase práce s vyznačenými návraty. Čekání na člověka se do osy nepočítá, jinak by křivku zploštilo.
- **Prostředí výchozího běhu.** Dočasný worktree nemá nainstalované závislosti ani lokální konfiguraci. Projekt proto určí přípravný příkaz. Když chybí nebo selže, výsledek je BLOCKED, nikdy RED.
- **Založení projektu (pracovně /feature:setup).** Skill, který člověk spustí v nové session při založení projektu a kdykoli znovu. Sám se nespouští.
  1. **Audit** udělá agent s čistým kontextem. Soubory projektu nemění. Projde pravidla, testy, E2E, lint, CI, dokumentaci, backlog a deploy a příkazy opravdu spustí v dočasném worktree.
  2. **Skill** ukáže výsledek a zeptá se, co narovnat, a na to, co z kódu nejde zjistit, hlavně přístupy a povinná schválení.
  3. **Drobnosti** udělá hned na jedné větvi: nastavení projektu v .sdlc/project.json včetně přípravného příkazu a backlog přes /feature:backlog-init, pokud projekt nemá vlastní tracker. Commit podléhá běžnému souhlasu.
  4. **Větší práci**, například zavedení E2E nebo doplnění testů, založí jako tickety pro /feature:start. První wiki vytvoří /feature:wiki.
- **Výsledek auditu jsou data, ne stať.** Agent výsledek předá přímo nástroji `sdlc.py project audit`, který špatný tvar odmítne a řekne proč. Workflow se schématem by hlídal jen tvar, nástroj porovná i důkaz: počítá se jen příkaz, který sám spustil v čistém worktree nad stejným commitem. Každá položka nese stálé ID, stav ok, missing, broken nebo unknown, důkaz, dopad a návrh nápravy: hned, ticket, nebo rozhodnutí člověka. Důkaz je spuštěný příkaz s návratovým kódem nebo cesta k souboru. Stav ok bez důkazu se uloží jako unknown, schéma totiž hlídá tvar, ne pravdivost. Podle ID opakovaný audit nezaloží stejný ticket znovu. Ruční úpravy nastavení nepřepíše bez dotazu. Samostatný program na zjišťování faktů se nedělá: musel by znát každý stack, což LLM zvládne, a přípravný příkaz i testy stejně strojově prověří první výchozí běh.
- **Ticket, který testy teprve zavádí,** nemá co spustit před změnou a výchozí běh by ho vždy označil BLOCKED. Hotový je, když testy projdou a záměrně rozbitý kód prokazatelně odhalí. Chybějící testy projekt nezamknou, jen je u výsledku vidět, že není ověřený.
- **Obnova.** Po pádu označit nedokončený pokus jako přerušený. Před pokračováním porovnat worktree, revizi a otisky. Znovu spustit neplatné kontroly. flow-status může zobrazovat stav i nadále, rozhoduje uložený výsledek.
- **Orchestrátor je program, ne LLM (druhé vydání).** Software factory je proces v Pythonu z pluginu feature. Drží frontu, závislosti, počty kol, cenový strop a stav, spouští sessions ticketů a po pádu naváže z SQLite. Rozhodnutí „BL-3 je hotový, spusť BL-4“ je pravidlo a LLM by na něm utrácel tokeny, ztrácel kontext a občas se spletl. LLM pracuje uvnitř ticketů. Volné zadání, výběr z trackeru a rozpad story dělá běžná session Clauda, která výsledek předá příkazy /factory:*.
- **Session hlásí, program ověřuje.** O stavu rozhoduje uložený výsledek kroku a konec procesu, ne věta agenta „je hotovo“.
- **Předání rozdělaného ticketu factory (druhé vydání).** Ticket začatý přes /feature:start jde předat factory, typicky po schválení plánu, pracovně /factory:start BL-3. Factory převezme uložený stav, naváže za posledním hotovým krokem a obnoví stejnou konverzaci. Předat jde jen ticket, který nedrží otevřená session. Session, která ho předává sama, proto nejdřív skončí. Je-li ticket rozdělaný v hlavní složce, přesune se jeho větev i s rozpracovanými změnami do worktree. Když to nejde celé, předání se odmítne a nic se nezmění. Opačný směr je Vstup do session ticketu.
- **Dotaz ticketu.** Ticket dotaz s možnostmi vrátí v pevném tvaru, jeho běh skončí a program ho po odpovědi obnoví ve stejné konverzaci. [Pokus](../experiments/README.md) to potvrdil. Není tak potřeba posílat text do živého terminálu. /feature:start se dnes ptá v živém okně a musí se to naučit. Sessions na pozadí v Claude Code nejsou potřeba. Nepovolený příkaz běh nezasekne, agent o něj požádá dotazem.
- **Stránka Práce i ovládá (druhé vydání).** Claudemon čte stav z SQLite a sám do něj nezapisuje, akce předává programu factory. Jen pevná sada: přidat, spustit, pozastavit, pokračovat, zastavit, zahodit, vyprázdnit factory, vypnout, zapnout, odpovědět, poslat zprávu, schválit a vrátit. Server ověří původ požadavku, jinak by mohla příkazy posílat i cizí stránka v prohlížeči. Schválení nese revizi, kterou člověk viděl, a zastaralé se odmítne.
- **Zpráva pracujícímu agentovi.** Detail ticketu má dole pole, jehož text patří vždy tomu ticketu. Čeká-li ticket na odpověď, je to odpověď, u schválení důvod vrácení, jinak zpráva, kterou agent dostane mezi příkazy. Běh, který po dotazu skončil, program s textem obnoví. Běžícímu ji předá otevřeným vstupem (stream-json).
- **Vstup do session ticketu.** Detail nabídne příkaz ke zkopírování a otevření nové záložky terminálu s ním. Session se jmenuje podle ticketu, takže stačí claude --resume BL-3 v jeho worktree. Dokud je v ní člověk, program ticket znovu nespustí. Claude Code dvěma procesům nad jednou konverzací nezabrání, zámek proto drží factory. Pracuje jen ve složkách, které člověk výslovně přidal, protože běh na pozadí se na důvěru neptá. Otevření záložky v cmuxu je potřeba vyzkoušet, kopírování funguje všude.
- **Přepis session ticketu (druhé vydání).** Detail má záložku Session: co by bylo vidět v terminálu daného ticketu, rozdělené podle kroků, včetně práce subagentů. Claudemon transcript jen čte, nekopíruje ho ani neukládá. Načítá konec souboru a starší část až na vyžádání, protože transcript dlouhého ticketu má megabajty. Hodnoty, které vypadají jako tajemství, zakryje. Když transcript zmizí, zůstane výstup kroku a záložka to řekne.
- **Rozhraní je anglicky**, stejně jako zdrojové kódy a dnešní monitor. Názvy kroků v GUI: Requirements, Plan, Plan review, Approval, Baseline run, Code, E2E, Lint, Review, Docs, Security, Final run, Consultation, Commit and PR. Obsah ticketů, dotazů a přepisu zůstává v jazyce, ve kterém vznikl.
- **Otevřený dotaz je nahoře v detailu**, nad záložkami, i s možnostmi odpovědi. Vidět jsou nejvýš čtyři řádky textu, zbytek se rozbalí na vyžádání. Schválení k němu přidá odkaz na plán nebo diff. Odpovídá se přímo tam. Text dotazu a možnosti se ukládají ke stavu ticketu. Dotaz položený přímo v session jde přečíst i z transcriptu, kam se volání nástroje zapisuje ještě před odpovědí.
- **Známka života.** Běžící blok má animaci jen tehdy, když ho monitor vyhodnotí jako pracující. Použije se jeho dnešní rozpoznání, které počítá i s dlouhým příkazem bez zápisu do transcriptu. Čekající na člověka, pozastavený ani zaseknutý ticket se nehýbe, jinak by animace lhala.
- **Detail v GUI (třetí vydání).** Přes existující lokální HTTP server. Nespouštět libovolný shellový příkaz z ticketu nebo browseru. Logy filtrovat a omezit jejich životnost.
- **Vymahatelnost.** První verze blokuje dokončení uvnitř kitu. Pokud bude třeba vynucení mimo něj, doplnit stejnou kontrolu do CI. Ruční Git operace mimo kit lokální dashboard nezastaví.

## 6. Backlog v pořadí realizace

Pracovní ID neurčují pořadí. To určuje sloupec Vydání. V backlogu jim odpovídají tickety P01 = BL-13, P02 = BL-14, P13 = BL-25, P12 = BL-24, P03 = BL-15, P04 = BL-16, P07 = BL-17, P11 = BL-23 (část jen ke čtení je hotová jako BL-26), P10 = BL-18, P08 = BL-19, P05 = BL-20, P06 = BL-21, P09 = BL-22. Před nimi se v BL-12 vyhodnotil [klikatelný prototyp UI](../prototypes/claudemon-ui.html). Co z něj plyne pro formát stavu, je zapsané u BL-12 v BACKLOG.done.md.

| Vydání | ID | Dodávka | Závisí na | Hotovo, když |
|---|---|---|---|---|
| 1 | P01 | Schéma FR/AC, složka ticketu, rozpad na požadavky a rozšíření plan review | — | Každý nový ticket měnící chování má nejméně jeden FR a AC. Nepokrytá část Done when i přidaný předpoklad jsou vidět. Změna textu projde bez scénářů. |
| 1 | P02 | SQLite, revize, výsledky a CLI v pluginu feature | P01 | Dva worktrees stejného projektu se nepletou a po restartu lze obnovit běh. Kontrolní agenti vracejí ověřený JSON, neplatný se neuloží. Krok bez uloženého výsledku nepustí další a po konci běhu je přerušený. Každý pokus kroku má uložený výstup a důvod návratu. Schéma počítá s tokeny a otiskem diffu, jejich sběr přijde až s P05. |
| 1 | P13 | Plán, kód a opravy jako fork | P02 | Tyto kroky se zapíšou bez hlášení hlavního agenta. Fork bez názvu kroku nebo mimo pořadí se nespustí. Dotaz dojde k člověku a odpověď zpět témuž agentovi. Zabitý běh jde po obnovení dokončit. |
| 1 | P12 | Založení projektu: audit se strukturovaným výsledkem a náprava | P02 | Na projektu bez testů a na projektu s rozbitými testy audit pozná obojí a doloží to. Položka ok bez důkazu skončí jako unknown. Druhé spuštění nezaloží stejný ticket znovu ani nepřepíše ruční úpravu. Přípravný příkaz z nastavení projde v čistém worktree. |
| 1 | P03 | Výchozí běh v dočasném worktree a adaptér JUnit XML | P02, P12 | Pilotní chyba je RED, chybějící nová funkce MISSING, nedostupný runner BLOCKED a již funkční kontrola PASS. Výsledek je stejný před implementací i po ní. Na jednom skutečném projektu je změřeno, jak často skončí BLOCKED. |
| 1 | P04 | Finální běh po security a podmínka uzavření v krocích 11 a 12 | P03 | Jediný neúspěšný, přeskočený nebo zastaralý scénář zabrání uzavření i s --yolo. Návrat spustí jen předepsaný okruh a po dvou kolech téhož kroku nebo při překročení cenového stropu se zastaví u člověka. |
| 2 | P07 | Software factory: program, který spouští tickety ve worktree | P04 | Z pěti ticketů, kde BL-4 závisí na BL-3, se čtyři spustí souběžně, každý ve vlastní session a worktree, a BL-4 až po dokončení BL-3. Kruhovou závislost odmítne. Přidaný ticket čeká v Ready, dokud ho člověk nespustí. Zahozený ticket po sobě nenechá proces, worktree ani místní větev a vyprázdnění factory také ne. Za běhu jde ticket přidat i pozastavit a ostatní se nezdrží, pozastavit jde i celá factory. Stejný ticket nejde spustit dvakrát. Krok 2 umí převzít připravenou větev. Když se větev předchůdce změní nebo sloučí, závislý ticket se přeskládá na nový základ a jeho kontroly se zopakují. Factory běží bez LLM, jde vypnout a zapnout a po pádu naváže z uloženého stavu. |
| 2 | P11 | Stránka Práce v Claudemonu: factory, dotazy, log a detail ticketu | P07, P10 | Tlačítko pro nový ticket a stav factory jsou vidět v každém pohledu, dotaz je přímo v kartičce, pod nimi factory jako diagram nebo log a vedle detail ticketu s živým přepisem jeho session. Ticket jde ze stránky přidat, spustit, zodpovědět, schválit, vrátit i po potvrzení zahodit, na mobilu bez posouvání do strany, cizí stránka to nedokáže a staré okno neschválí novou revizi. Běžící ticket se pozná podle animace. Se stovkami hotových ticketů zůstane diagram čitelný a starší jde najít hledáním. |
| 2 | P10 | Fronta dotazů | P07 | Dotazy a schválení ze dvou běžících ticketů jsou na jednom místě ve factory a jde na ně odpovědět příkazem. Po odpovědi ticket pokračuje ve stejné konverzaci. Odpověď dojde správnému ticketu a zapíše se do jeho rozhodnutí. |
| 2 | P08 | Rozpad story na podtickety, závislosti a společné ověření | P07, P10 | Podticket se spustí až po splnění závislostí. Dvě zelené větve s nefunkční integrací nechají rodiče otevřeného. Závislý podticket začíná z větve story s kódem předchozích. Do větve story slévá nástroj po schválení commitu podticketu, konflikt řeší člověk. |
| 3 | P05 | Detail požadavků v Claudemonu | P04 | GUI vždy zobrazí požadavky i u jediného FR, počty za FR i AC, původní a poslední výsledek a konkrétní důvod blokace. Mezi projekty jde přepínat. Detail se otevře kliknutím na ticket v diagramu běhu. Kliknutí na krok ukáže jeho pokusy, výstup a cenu, diff lze zúžit na poslední opravu. |
| později | P06 | Další akce z detailu ticketu: zopakování kontroly a vrácení s komentářem k řádku diffu | P05, P11 | Uživatel zopakuje jednu kontrolu a vrátí ticket s poznámkou přímo u řádku diffu. |
| později | P09 | Další testovací a agentní adaptéry, historie a editor | P05, P07 | Druhý runner a druhý agent prokážou společný formát výsledků bez změny pravidel uzavření. |

**Pořadí uvnitř prvního vydání.** P01 je užitečný sám a může vyjít samostatně. Pokus, jak program spustí ticket na pozadí, dozví se o jeho dotazu a předá mu odpověď, proběhl 2026-12-25 a vyšel. Zbývá ověřit dopad na předplatné na počítači uživatele. Zda jde stav kroku určit jen z hooků, ověřily pokusy z 2026-12-26 a vyšly. P02 uloží stav a výsledky dnešních kontrolních agentů, P13 pak převede plán, kód a opravy na forky. Jdou tak vydat i vrátit zvlášť. Mezi nimi hlásí kroky autora hlavní agent přes CLI a hlídá je pojistka. P04 postaví zákaz uzavření na výchozím běhu teprve tehdy, když P03 na skutečném projektu nekončí většinou jako BLOCKED.

**Orchestrace ve druhém vydání.** Jednotkou je ticket ve vlastním worktree, který projde celým /feature:start v jednom vlákně. Factory nad ním tickety pouze rozdává, sleduje a slévá. Seznam ticketů dodá uživatel nebo rozpad story, dál je postup stejný. Analýza proběhne jednou za story, ne znovu u každého podticketu. Nevracíme se k řetězu samostatných agentů, kde každý četl repo od začátku a commitoval vlastní artefakt.

**Projekt.** Jeden produkt s vlastními tickety, pravidly, náležitostmi a vlastní factory. Projekty běží nezávisle na sobě. GUI mezi nimi přepíná a přehled projektů ukazuje, kde se čeká na člověka.

- **Projekt začíná složkou.** V ní běží factory a v ní leží jeden nebo víc repozitářů. Vzniká v terminálu, zapnutím factory ve složce. Stránka projekty jen vypisuje. Složka se vybere existující, naklonuje z Gitu, nebo vytvoří nová. Bez ní projekt nevznikne a jedna složka patří nejvýš jednomu projektu. Složce bez Gitu se repozitář založí před prvním ticketem, protože bez něj nejde vytvořit worktree.
- **Projekt má jednu obrazovku bez postranního panelu.** Shora: přepínač Diagram a Log a vedle něj plus, které otevře dialog pro nový ticket, a pod ním rám factory. Ovládání factory (spustit, pozastavit, vypnout, vyprázdnit) je jako ikony v pravém rohu rámu a je vidět v obou pohledech. Vpravo se otevírá detail ticketu. Náležitosti jsou v dialogu nastavení projektu.
- **Pravý horní roh kartičky má pevné pořadí.** Úplně vpravo ikona stavu, vlevo od ní název kroku a před ním případné kolo. Běžící ticket má animaci, čekající na člověka otazník. V diagramu na počítači je v rohu jen ikona a krok s kolem zůstává dole, do úzké kartičky by se nevešel.
- **Dotaz je přímo v kartičce ticketu** v diagramu, místo obecného stavu. Odpovídá se v detailu, který kartička otevře, protože tam jsou souvislosti. Po odpovědi detail nabídne další čekající ticket. Kolik jich čeká, je v hlavičce rámu factory, vidět i v logu. Každý plán se schvaluje zvlášť, hromadné schválení není.
- **Log je záznam událostí s časem,** nejnovější nahoře: výsledky kroků, vrácení, dotazy a akce člověka, jeden řádek na událost. Celý přepis session je v detailu ticketu.
- **Mobil má stejné uspořádání.** Místo kresleného diagramu jsou řádky, závislý ticket je odsazený pod tím, na který čeká, detail i dialog pro nový ticket se vysunou zdola a zavřou se tažením dolů, křížkem nebo klepnutím nad něj.

**Pořadí určují závislosti, ne nastavení.** Člověk vyjmenuje tickety a řekne, co na čem závisí, například „udělej BL-1 až BL-5, BL-4 závisí na BL-3“. Závislost je náležitost ticketu. Co na nic nečeká, běží souběžně. Pět ticketů po sobě vznikne tak, že každý závisí na předchozím.

- **Software factory běží pořád, nemá začátek ani konec.** Ticket projde třemi místy: Ready před ní, vlastní práce uvnitř, seznam hotových za ní. Ready znamená přidaný a čekající na pokyn člověka. Waiting znamená spuštěný a čekající na jiný ticket, rozjede se sám.
- **Pole pro nový ticket je obyčejný text.** Factory z něj založí ticket a text předá beze změny příkazu /feature:start. Jediná výjimka: samotné klíče, například „BL-6, BL-7“, znamenají každý jeden ticket. Nic dalšího pole nerozpoznává. Závislost se nastaví v detailu ticketu, volné zadání a rozpad jsou věc Clauda v terminálu.
- **Start, nebo Add.** Start (i Enter) ticket založí a hned spustí i s tím, na čem závisí. Add ho jen odloží do Ready, kde čeká na člověka. Uvnitř factory je tak jen spuštěná práce. V terminálu jsou to /factory:start a /factory:add, dále /factory:pause, /factory:resume, /factory:discard a /factory:empty (pracovní názvy). Kruhovou závislost factory odmítne.
- **Stav factory se odvozuje z ticketů:** Idle, když uvnitř nic není, Running, když aspoň jeden pracuje, Needs you, když nic nepracuje a čeká se na člověka. Ručně se přepíná Paused a Off. Paused zastaví běžící tickety a nic nového nezačne, odpovědi a schválení se přitom přijímají. Off ukončí celý program, stránka pak ukazuje uložený stav a po zapnutí factory naváže.
- **Ticket závislý na nespuštěném se sám nespustí.** Factory proto spustí oba a napíše to, jinak by čekal donekonečna.
- **Spuštění bez čísla spustí všechny tickety z Ready**, s číslem jen vyjmenované. Každý bez nesplněné závislosti běží jako samostatný proces ve vlastním worktree. Další se spustí sám, jakmile skončí poslední ticket, na který čeká.
- **Hotový je ticket po schválení commitu a pushe.** Závislý ticket se spustí hned, na sloučení do základní větve nečeká. Výjimkou je ticket s více závislostmi, viz Z čeho ticket vychází. Ticket čekající na člověka zdrží jen ty, které na něm závisí.
- **Tickety se přidávají kdykoli**, běžící práci nezdrží a objeví se v Ready. Závislost na běžícím i hotovém ticketu je v pořádku, rozběhnutému ticketu se závislost už nemění.
- **Změna zadání běžícího ticketu** se napíše do jeho detailu. Když mění schválený rozsah, vrátí se ticket k rozpadu na požadavky a novou revizi člověk schválí. Nový ticket, který na něj naváže, založí člověk polem pro nový ticket. U hotového ticketu je to jediná cesta.
- **Běžící ticket jde pozastavit a znovu spustit.** Rozdělaná práce zůstane ve worktree, závislé tickety čekají a ostatní pokračují. Zastavený ticket se vrátí do Ready a po spuštění pokračuje stejným krokem.
- **Zahodit je víc než zastavit.** Běh se přeruší a smaže se worktree, místní větev i session ticketu, včetně necommitnuté práce. Zadání v trackeru, odeslaná větev a PR zůstanou. Závislé čekající tickety se bez této závislosti vrátí do Ready. Vyprázdnění factory udělá totéž se vším uvnitř, Ready a hotové nechá být. Obojí se předem ptá a vypíše, co zmizí. Záznam o zahození a cena zůstanou v historii.
- **Strop souběžných procesů je pojistka stroje a limitů účtu, ne volba v GUI.** Hodnota vzejde z pilotu. Když se uplatní, ticket ukáže důvod „čeká na volné místo“.
- **Diagram je hlavní přehled:** nahoře Ready, pod ním rám factory s jejím stavem, souběžnými bloky a závislostmi, dole tlačítko s počtem hotových. Board se sloupci není, ukazoval by totéž bez závislostí. Stav factory je i v přehledu projektů.

**Backlog v GUI není.** Claudemon zná jen tickety, které už jsou v Ready, uvnitř factory nebo hotové. Díky tomu se neváže na Jiru ani na jiný tracker.

- **Tickety přicházejí z pole na stránce nebo přes Clauda v terminálu.** Do pole se napíše klíč nebo popis práce. Zadání ticketu z klíče načte agent až při startu prostředky, které má projekt připojené, například Atlassian MCP nebo BACKLOG.md. Když je načíst nejde, požádá o vložení textu.
- **Výběr z trackeru dělá Claude v terminálu.** Na „ukaž moje nehotové tasky“ vypíše přiřazené neuzavřené tickety a vybrané přidá do Ready. Nic se nesynchronizuje ani neukládá předem.
- **Zadání se uloží do složky ticketu**, až ticket opravdu začíná. Je tak zpětně vidět, z čeho agent vycházel.
- **Do trackeru GUI nic nezapisuje.** Příkazy /feature:backlog-* nad lokálním BACKLOG.md zůstávají beze změny. Přehled backlogu a změny stavu v trackeru se mohou doplnit později.
- **Diagram není archiv.** U hotových ukáže jen počet a poslední ticket. Všechny jsou v seznamu s hledáním.
- **Diagram ukazuje jen nedokončenou práci.** Hotový ticket z factory hned zmizí, i když na něm něco záviselo. Všechny hotové jsou v dialogu od nejnovějšího, s hledáním, a otevře ho tlačítko pod diagramem i počet v záhlaví.
- **Historie nemizí.** Požadavky, plán a shrnutí jsou v Gitu ve složce ticketu, výsledky a cena v SQLite. Lokální ticket se přesune do BACKLOG.done.md, u Jiry zůstává v Jiře.

**Z čeho ticket vychází.** Podticket ze story začíná z větve story, do které se slévají hotové podtickety. Závislý samostatný ticket začíná z větve ticketu, na kterém závisí, dokud není sloučená. Ostatní začínají ze základní větve.

- **Nástroj si pamatuje commit, ze kterého závislý ticket vyšel.** Bez něj nejde poznat, že se předchůdce změnil, ani ticket po sloučení správně přeskládat.
- **Předchůdce se po review PR změní.** Nástroj závislý ticket označí, přeskládá ho na novou špičku předchůdce a zopakuje automatické kontroly. Review a security poběží nad rozdílem. Konflikt řeší člověk.
- **Předchůdce se sloučí.** Závislý ticket se přeskládá na základní větev od zapamatovaného commitu, protože po squash merge by jinak nesl staré commity předchůdce.
- **PR závislého ticketu míří na větev předchůdce**, dokud není sloučená, jinak by ukazoval změny obou ticketů. Stejný základ dostane review i security.
- **Nejvýš jedna nesloučená závislost.** Ticket s více závislostmi začne, až je nesloučená nejvýš jedna z nich. Spojovací větev bez vlastníka nevzniká.

**Odložené mimo tato vydání**

- Náležitosti projektu v GUI: dialog nastavení a ukazatel připravenosti. Zjistí a uloží je už P12 v prvním vydání, zatím jen přes terminál a pro jeden repozitář.
- Změna napříč více repozitáři. Předběžně by složka ticketu žila v jednom řídicím repozitáři.
- Zakládání subtasků v Jiře. Předběžně až po schválení rozpadu, zdrojem zůstává soubor v Gitu.
- Vizuální editor workflow.
- Přehled backlogu v GUI, napojení na konkrétní tracker a zápis stavu do něj.

## 7. Přejímka prvního vydání

Na malém testovacím repozitáři s exportem CSV nejdřív zaznamenat tři očekávaná selhání a jednu fungující kontrolu. Záměrně implementovat jen část. CLI musí vypsat 2/3 FR a 3/4 AC a workflow odmítnout uzavření. Po restartu doplnit chybějící filtr, ověřit 3/3 a 4/4. Změnit produkt bez commitu a zkontrolovat, že předchozí zelené výsledky přestaly platit. Po novém úspěšném běhu dojít ke konzultaci bez automatického commitu.

Samostatně ověřit nulový počet testů, výpadek prostředí, změnu očekávání, manuální scénář, zcela novou funkci bez existujícího modulu, změnu textu bez scénářů, současné spuštění ve dvou worktrees a původní ticket s jedinou větou Done when.

**Měření dnešního stavu.** Tokeny, čas a počet zásahů člověka u dnešního /feature:start změřit hned, před P01. Bez toho nebude s čím srovnávat.

**Pilot na skutečném ticketu.** Stejně velký ticket ze skutečného projektu projít dnešním /feature:start a novou verzí. Porovnat tokeny, čas a počet zásahů člověka. Druhé vydání začne až po vyhodnocení, zda přínos odpovídá ceně.
