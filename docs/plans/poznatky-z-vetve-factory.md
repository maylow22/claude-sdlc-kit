# Co zůstalo z větve factory

2026-12-28. Od 24. do 28. 12. vznikla na větvi `claude/eloquent-rubin-wdzqbd` velká verze pluginů `feature` a `claude-monitor`:
požadavky s důkazy, uložený stav, software factory a nový backlog. Do `main` se neslučuje, PR
[#12](https://github.com/maylow22/claude-sdlc-kit/pull/12) je zavřený. **Větev se nemaže, slouží jako zásoba nápadů a hotových řešení.**
Odkazy níže vedou na její poslední commit [`d6f99b9`](https://github.com/maylow22/claude-sdlc-kit/tree/d6f99b9fccf66210b697415f5e7f3091c94ec1bf).

## Proč se neslučuje

Cílem byl přehled o nočních sessions, které řeší několik věcí za sebou. Z toho se stal plán „prokázat splnění každého požadavku, pak
řídit víc ticketů, nakonec stránka“ a přehled se odsunul na konec.

| | `main` | Větev |
|---|---|---|
| Python v pluginu `feature`, bez testů | 0 řádků | asi 5 000 řádků a databáze SQLite |
| Zadání `/feature:start` | 448 řádků | 601 řádků |
| Malý ticket | 0,95 USD, 190 s | 1,15 USD, 250 s |
| Střední ticket | 1,09 USD, 220 s | 1,38 USD, 314 s |
| Větší ticket | 2,48 USD, 624 s | 2,81 USD, 699 s |

Při zkoušce se v ní vlastník ztratil a větší projekty na ni převádět nechce. Že by psala lepší kód, měření neukázalo.

## Zásady pro další krok

- **Základem zůstává jednoduchý `/feature:start`**, který pouští agenty. Nesmí potřebovat databázi, běžící program ani monitor.
- **Po jedné věci.** Každá se nejdřív pár dní používá, až pak přijde další.
- **Projekty se nepřevádějí naráz.** Co mění formát souborů, musí jít zavést v jednom projektu a ostatní nechat být.
- **Přehled se odvozuje z toho, co Claude Code ukládá sám.** Agent nic nehlásí a nic dalšího se nezapisuje.

## Kde je stav

Rozhodnuto 2026-12-28: **průběžný stav se neudržuje, jen dovozuje.** Zapisuje se pouze to, co se odvodit nedá.

| Co chci vědět | Odkud | Zapisuje se |
|---|---|---|
| Co běží, jaký je krok a kdo čeká na člověka | přepisy sessions, které ukládá Claude Code | ne |
| Co je hotové | Git: větev, commity, rozdělané změny | ne |
| Co se má udělat, co je schválené a jak dopadly testy | ticket | po schválení plánu a na konci |

Složka `.sdlc/` nevznikne. Zapisovat by do ní musel agent, který na to zapomíná, po pádu by v ní zůstalo „běží“ a v Gitu by byla vidět
jen na jedné větvi. Záznam v ticketu zastarat nemůže a po uzavření slouží jako doklad. Práce bez ticketu ho má v popisu commitu nebo PR.

Slabiny, se kterými se počítá:

- Plán a psaní kódu se od sebe poznají jen odhadem.
- Přepisy jsou jen na jednom počítači a Claude Code je po čase maže. Na přehled stačí, na historii ne.
- Jejich formát se může s novou verzí Claude Code změnit a monitor se pak musí upravit.
- Po pádu se pokračuje přes `claude --resume`. Bez uložené konverzace zbývají požadavky v ticketu a kód ve větvi, plán se dělá znovu.
  Ukládat ho zvlášť má smysl, až kdyby to nestačilo.

## Co stojí za použití

Pořadí je návrh, nic z toho není rozhodnuté.

| Ticket | Nápad | Co převzít z větve |
|---|---|---|
| BL-31 | Požadavky na začátku, červené testy, na konci zelené | tvar požadavků a pravidla, bez skriptů |
| BL-32 | Ticket a krok u session v monitoru | jen myšlenku, větev bere krok z databáze |
| BL-33 | Jeden soubor na ticket s poli `klíč: hodnota` | skoro celé řešení |
| BL-34 | Pole `depends_on` a řetězení ticketů | pravidla závislostí z factory |
| BL-35 | Noční běh několika ticketů za sebou | poznatky o `claude -p` |
| BL-36 | Součet tokenů a hledání v backlogu | nic, jsou to PR #9 a #10 |

### Požadavky a červené testy (BL-31)

Zadání se před plánem rozpadne na funkční požadavky a každý dostane aspoň jeden scénář ve tvaru dáno / když / pak. Test ke scénáři
vznikne **před** kódem a musí selhat. Na konci se pustí znovu a souhrn ukáže u každého požadavku stav před a po.

Co se osvědčilo:

- Malému ticketu stačí jeden nebo dva požadavky. Jednoznačné `Hotovo když` je samo prvním požadavkem.
- Co zadání neříká, patří mezi předpoklady, které člověk potvrdí spolu s plánem.
- Změna bez vlivu na chování, třeba překlep nebo styl, žádný scénář nemá.
- Test, který spadne kvůli chybějícímu prostředí, není červený. Musí selhat na očekávaném chování, nebo proto, že nová věc ještě neexistuje.
- Test zelený už před změnou nic nedokazuje, hlídá jen to, aby se chování nerozbilo.

Větev to vynucovala skripty, schváleními vázanými na obsah a databází. Návrh je začít jen pokyny v `start.md`. Pokyny agent může obejít,
skript ne. Přidat by se měl, až když se ukáže, že se to opravdu děje.

Předlohy: [formát požadavků](https://github.com/maylow22/claude-sdlc-kit/blob/d6f99b9fccf66210b697415f5e7f3091c94ec1bf/plugins/feature/skills/requirements/SKILL.md),
[význam červené a zelené](https://github.com/maylow22/claude-sdlc-kit/blob/d6f99b9fccf66210b697415f5e7f3091c94ec1bf/docs/plans/claude-sdlc-kit-plan.md#4-co-znamená-červená-a-zelená),
[testy nad původním kódem](https://github.com/maylow22/claude-sdlc-kit/blob/d6f99b9fccf66210b697415f5e7f3091c94ec1bf/plugins/feature/tools/baseline.py).

### Backlog jako databáze (BL-33, BL-34)

```markdown
---
id: BL-7
title: Export faktur do CSV
status: open
priority: medium
depends_on: BL-3, BL-5
branch:
closed:
---

Text pro lidi.

## Done when

ověřitelná podmínka
```

- Program čte jen pole nahoře. Příklad v textu tak nejde splést s hodnotou, na čemž starší parser několikrát chyboval.
- Soubor na ticket se nehádá při slučování. Jeden společný JSON nebo XML skončí konfliktem, jakmile dvě větve založí ticket. U
  `BACKLOG.md` se kvůli backlogu nedalo sloučit 9 z 10 dvojic větví.
- **Databází je jen pro zadání, ne pro to, co právě běží.** Soubory jsou v gitu, takže změna stavu na jedné větvi není z jiné vidět, dokud
  se nesloučí. Běžící práce se proto má číst ze sessions (BL-32).
- Dokud pracuje jeden člověk po jednom ticketu, `BACKLOG.md` stačí. Převod se vyplatí až se souběžnými větvemi nebo kvůli `depends_on`.
- `depends_on` ve větvi jako pole ticketu nebylo, závislosti držela databáze factory.

Předlohy: [čtení a zápis polí](https://github.com/maylow22/claude-sdlc-kit/blob/d6f99b9fccf66210b697415f5e7f3091c94ec1bf/plugins/feature/tools/ticket.py),
[příkazy](https://github.com/maylow22/claude-sdlc-kit/blob/d6f99b9fccf66210b697415f5e7f3091c94ec1bf/plugins/feature/tools/backlog.py),
[převod ze staršího formátu](https://github.com/maylow22/claude-sdlc-kit/blob/d6f99b9fccf66210b697415f5e7f3091c94ec1bf/plugins/feature/tools/backlog_convert.py).

### Přehled a noční běh (BL-32, BL-35)

- Monitor už čte přepisy sessions a zná jejich agenty. Review, lint nebo security z toho pozná, plán a psaní kódu jen odhadne.
- `claude -p` se zvládne zeptat, skončit a po odpovědi přes `--resume` pokračovat v téže konverzaci, i po pádu.
- `--resume` pustí dva procesy do jedné konverzace naráz. Hlídat to musí ten, kdo je spouští.
- `claude -p` se neptá na důvěru ve složku a spustí hooky i MCP servery z repozitáře.
- Commit a push `/feature:start` bez člověka neudělá ani s `--yolo`. Noční běh proto potřebuje předem daný souhlas s commitem.

## Co zatím nechat být

Bez ticketu, dokud to nebude opravdu chybět. Hotové řešení je ve větvi.

| Nápad | Proč ne teď | Kde je |
|---|---|---|
| Software factory: souběžné tickety ve vlastních worktree | největší kus kódu a běžící program navíc | [factory.py](https://github.com/maylow22/claude-sdlc-kit/blob/d6f99b9fccf66210b697415f5e7f3091c94ec1bf/plugins/feature/tools/factory.py) |
| Fronta dotazů ze všech ticketů | má smysl jen s factory | tamtéž |
| Stav běhu v SQLite, zapisovaný hooky | databáze, o kterou vlastník nestojí | [state.py](https://github.com/maylow22/claude-sdlc-kit/blob/d6f99b9fccf66210b697415f5e7f3091c94ec1bf/plugins/feature/tools/state.py) |
| Uzavření ticketu jen s doloženým výsledkem | vynucuje skript, nejdřív zkusit pokyny z BL-31 | [closing.py](https://github.com/maylow22/claude-sdlc-kit/blob/d6f99b9fccf66210b697415f5e7f3091c94ec1bf/plugins/feature/tools/closing.py) |
| `/feature:setup`: audit projektu, testů a lintu | samostatně použitelný nápad, zatím bez potřeby | [setup.md](https://github.com/maylow22/claude-sdlc-kit/blob/d6f99b9fccf66210b697415f5e7f3091c94ec1bf/plugins/feature/commands/setup.md) |
| Samostatná aplikace | musela by sama spouštět sessions a řešit oprávnění, dotazy a pády, tedy totéž co factory | – |

## Slepé uličky

- **Plán a kód ve forku nebo u zvláštního agenta.** Jeden kontext vyšel nejlevněji i nejrychleji ve všech třech měřených ticketech a kvalita byla
  stejná. Uložený kontext se čte za desetinu ceny, takže jeho zmenšení ušetří málo.
- **Krok hlášený agentem.** Plán často zapsal až dodatečně. Spolehlivější je odvodit ho z událostí.
- **Stavět od důkazů k přehledu.** To, kvůli čemu se začalo, přišlo na řadu poslední.

## Kde hledat podrobnosti

- [Pokusy a měření](https://github.com/maylow22/claude-sdlc-kit/blob/d6f99b9fccf66210b697415f5e7f3091c94ec1bf/docs/experiments/README.md)
- [Původní plán v poslední podobě](https://github.com/maylow22/claude-sdlc-kit/blob/d6f99b9fccf66210b697415f5e7f3091c94ec1bf/docs/plans/claude-sdlc-kit-plan.md)
- [Klikatelný prototyp stránky](https://github.com/maylow22/claude-sdlc-kit/blob/d6f99b9fccf66210b697415f5e7f3091c94ec1bf/docs/prototypes/claudemon-ui.html)
- [Tickety větve](https://github.com/maylow22/claude-sdlc-kit/tree/d6f99b9fccf66210b697415f5e7f3091c94ec1bf/backlog), BL-11 až BL-30. Čísla v `main`
  proto pokračují od BL-31.
