---
id: BL-3
title: Refresh stránky vždy zahodí rozdělaný pohled
status: closed
priority:
area: UX · plugins/claude-monitor/tools/claude_monitor.py
branch:
closed: 2026-09-20 · done · main
---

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

## Done when

po refreshi zůstane otevřený stejný view, a v backlogu i stejný projekt
a tiket; neplatný uložený projekt nebo tiket dashboard tiše přepne na první existující místo
toho, aby zůstal prázdný

**Řešení:** dvojice pomocníků `load()`/`save()` nad `localStorage` pod prefixem
`claude-monitor:`; přes ně jdou `view`, `ivIdx`, `kpisAll` a `blProj`/`blSel`. Projekt
a ticket se zapisují přes `setProj()`/`setSel()`, takže korekci, kterou dnes dělá `board()`
u neplatné hodnoty, uloží taky — načtený mrtvý projekt nebo zavřený ticket tichounce spadne
na první existující. Načtené hodnoty se validují (`view` jen sessions/backlog, `ivIdx` proti
délce `INTERVALS`), zápis i čtení jsou v `try`/`catch`, aby zakázané úložiště stránku
nezastavilo. Boot volá `setView(view)` místo `tick()`, protože markup se rodí se sessions.
