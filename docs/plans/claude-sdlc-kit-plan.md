# Claude SDLC Kit a Claudemon
## Plán vývoje od zadání po prokázané splnění požadavků

> **Neplatí, nestaví se podle něj.** Co z něj zbylo, je v [poznatcích z větve factory](poznatky-z-vetve-factory.md).

Návrh k rozhodnutí · 24. 12. 2026 · [maylow22/claude-sdlc-kit](https://github.com/maylow22/claude-sdlc-kit)

**Cíl první verze** — u každé změny chování ukázat, který požadavek ji vyvolal, jak se projevovalo původní chování a jaký výsledek má stejná kontrola nad finální změnou. Uživatel v Claudemonu rozklikne konkrétní důkaz. O uzavření rozhoduje člověk.

Zachovat vlastní pluginy, lokální provoz, Git a Python se standardní knihovnou. Cizí orchestrátory slouží pouze jako inspirace. První verze funguje i z terminálu bez běžícího webu.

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

## 2. Požadavky v GUI u každého ticketu

**Každý ticket má alespoň jeden požadavek a každý požadavek alespoň jeden ověřitelný scénář.** Platí i pro drobnou opravu a režim --fast. Malému ticketu zpravidla stačí jeden nebo dva požadavky. Pokud je Done when jednoznačné, použije se přímo jako FR-01. Schválení je součástí plánu bez dalšího dialogu.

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

1. **Rozpad zadání.** Hlavní agent načte Jira, BL nebo volný text. Každou část zadání a Done when propojí se stabilním ID požadavku. Navrhne pozitivní, hraniční a relevantní negativní scénáře ve formátu dáno / když / pak. Doplněné předpoklady označí k potvrzení. Nejasný výsledek vrátí jako otázku.
2. **Kontrola a schválení.** Rozšířit stávající plan review o kontrolu pokrytí v obou směrech. Každá povinnost má scénář a každý scénář má oporu v zadání nebo schváleném upřesnění. Uživatel schválí rozsah, scénáře, způsob ověření a plán v dnešním kroku 3. Uloží se revize.
3. **RED před krokem 4.** Izolovaný tester dostane schválené scénáře a výchozí revizi. Smí přidat testy a fixture. Změny produktového kódu jsou v této fázi zakázané. Spustí cílené testy nad původním produktem. Zaznamená konkrétní očekávané selhání. Využije nejnižší vhodnou úroveň, která skutečně ověří uživatelský výsledek. E2E zůstává pro celý průchod aplikací.
4. **Implementace.** Hlavní agent postupuje po funkčních celcích, průběžně spouští dotčené scénáře a po opravách kontroluje regrese. Zachovat stávající rozdělení kontextu, lint, E2E, nezávislé review, opravy a dokumentaci.
5. **Finální kontrola.** Po poslední změně spustit celou schválenou sadu včetně dříve zelených scénářů a dohodnutou regresní sadu. Security ponechat jako poslední kontrolu diffu. Následná změna kódu, testů či dokumentace zneplatní dotčené výsledky a kontrolu finálního diffu.
6. **Konzultace a uzavření.** Krok 11 ukáže výsledky i při blokaci. Krok 12 znovu ověří shodu schválené revize, obsahu a důkazů před přesunem do BACKLOG.done.md. Samotný administrativní přesun ticketu evidovat odděleně. Zachovat výslovný souhlas s commitem a pushem i ruční otevření PR přes URL.

## 4. Co znamená červená a zelená

| Výchozí stav | Význam | Další postup |
|---|---|---|
| RED | Test skutečně proběhl a selhal na očekávaném chování | Povolit implementaci |
| PASS | Chování už funguje | Ověřit citlivost testu, ponechat jako regresi. U údajně reprodukované chyby vyjasnit rozpor |
| BLOCKED | Chybí prostředí, test nespadl na očekávané podmínce nebo je nestabilní | Odstranit překážku, opakovat |
| MANUAL | Automatické ověření není účelné nebo dostupné | Člověk předem schválí postup, zaznamená výchozí a finální pozorování |

GREEN vyžaduje úspěch všech povinných automatických kontrol scénáře nad aktuálním obsahem. Ruční výsledek má vlastní štítek „Ručně potvrzeno“ se jménem a časem. SKIPPED, chybějící výsledek, nulový počet spuštěných testů ani starší výsledek se nezapočítají. Požadavek je splněn jen při splnění všech jeho scénářů. Ticket lze uzavřít jen při splnění všech schválených požadavků a ostatních povinných kontrol.

- Změnu scénáře, odstranění testu či oslabení očekávání zobrazit jako diff. Vyžádat schválení a nový výchozí běh dotčených kontrol proti původnímu produktu. Historii zachovat.
- --fast může zkrátit volitelné kontroly. --full je rozšíří. Ani jeden nepřeskočí akceptaci. --yolo může pokračovat se schválenou sadou, nesmí sám schválit změnu rozsahu, manuální výsledek ani obejít konzultaci.
- U čistého refaktoringu chránit chování průchodem PASS → GREEN. U čisté dokumentace použít schválenou kontrolu dokumentu. Nevyrábět umělé selhání.
- U podticketů spustit nad společnou výslednou verzí i scénáře rodiče. Pouhý součet úspěchů jednotlivých větví nestačí.

## 5. Technický návrh

- **Specifikace v Gitu.** Zachovat stručné Done when. Pro každý ticket navrhuji soubor .sdlc/requirements/<ticket>.json s ID, zdrojem, revizí, požadavky, scénáři, očekáváním a odkazy na testy. GUI ho vykreslí čitelně. Staré BL tickety načítat beze změny. Volný text dostane lokální ID. Citlivá data z Jiry nekopírovat automaticky.
- **Stav běhu.** Lokální SQLite mimo worktree, například ~/.claude/monitor/sdlc.sqlite3. Oddělit projekt, ticket, revizi zadání, běh, pokusy, schválení a důkazy. Jeden zapisující modul poskytne CLI pro feature i API monitoru. Stavové přechody ověří Python. Model dodává návrhy a vysvětlení.
- **Důkaz.** Ukládat výchozí commit, otisk relevantního obsahu včetně necommitnutých a nových souborů, verzi testu, ID scénáře, identitu runneru, počet testů, čas, výsledek a cestu k lokálnímu reportu. Zahrnout konfiguraci a fixture. Samotné HEAD nestačí, protože workflow commituje až na konci.
- **Obnova.** Po pádu označit nedokončený pokus jako přerušený. Před pokračováním porovnat worktree, revizi a otisky. Znovu spustit neplatné kontroly. flow-status může zobrazovat stav i nadále, rozhoduje uložený výsledek.
- **GUI.** Začít čtením přes existující lokální HTTP server. Později přidat povolené akce s kontrolou původu, oprávnění a očekávané revize. Nespouštět libovolný shellový příkaz z ticketu nebo browseru. Logy filtrovat a omezit jejich životnost.
- **Vymahatelnost.** První verze blokuje dokončení uvnitř kitu. Pokud bude třeba vynucení mimo něj, doplnit stejnou kontrolu do CI. Ruční Git operace mimo kit lokální dashboard nezastaví.

## 6. Backlog v pořadí realizace

Pracovní ID nejsou přidělená čísla BL. Každý řádek lze založit jako samostatný ticket.

| ID | Dodávka | Závisí na | Hotovo, když |
|---|---|---|---|
| P01 | Schéma FR/AC, rozpad zadání a rozšíření plan review | — | Každý nový ticket má nejméně jeden FR a AC. Nepokrytá část Done when i přidaný předpoklad jsou vidět. |
| P02 | SQLite, revize, výsledky a CLI | P01 | Dva worktrees stejného projektu se nepletou a po restartu lze obnovit běh. |
| P03 | Izolovaný tester před implementací a první adaptér pro Python unittest | P02 | Pilotní chyba je RED, nedostupný runner je BLOCKED a již funkční kontrola je PASS. |
| P04 | Finální běh a podmínka uzavření v krocích 11 a 12 | P03 | Jediný neúspěšný, přeskočený nebo zastaralý scénář zabrání uzavření i s --yolo. |
| P05 | Detail požadavků v Claudemonu | P02–P04 | GUI vždy zobrazí požadavky i u jediného FR, počty za FR i AC, původní a poslední výsledek a konkrétní důvod blokace. |
| P06 | Schvalování a opakování z GUI | P05 | Uživatel vrátí návrh, schválí revizi nebo zopakuje kontrolu. Staré okno nemůže schválit novou revizi. |
| P07 | Spouštění z backlogu, fronta a worktrees | P04, P06 | Dva nezávislé tickety běží souběžně. Stejný ticket nejde spustit dvakrát. Krok 2 umí převzít připravenou větev. |
| P08 | Závislosti podticketů a společné ověření | P07 | Dvě zelené větve s nefunkční integrací nechají rodiče otevřeného. |
| P09 | Další testovací a agentní adaptéry, historie a editor | P05, P07 | Druhý runner a druhý agent prokážou společný formát výsledků bez změny pravidel uzavření. |

**První vydání zahrnuje P01–P05.** P06–P08 přidají řízení přímo z webu. P09 rozšiřuje záběr podle zkušeností z pilotu. Vizuální editor má smysl po stabilizaci stavových přechodů.

## 7. Přejímka prvního vydání

Na malém testovacím repozitáři s exportem CSV nejdřív zaznamenat tři očekávaná selhání a jednu fungující kontrolu. Záměrně implementovat jen část. Claudemon musí zobrazit 2/3 FR a 3/4 AC a odmítnout uzavření. Po restartu doplnit chybějící filtr, ověřit 3/3 a 4/4. Změnit produkt bez commitu a zkontrolovat, že předchozí zelené výsledky přestaly platit. Po novém úspěšném běhu dojít ke konzultaci bez automatického commitu.

Samostatně ověřit nulový počet testů, výpadek prostředí, změnu očekávání, manuální scénář, současné spuštění ve dvou worktrees a původní ticket s jedinou větou Done when.
