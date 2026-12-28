---
id: BL-8
title: Přepnutí view zhasne vybraný projekt v backlogu
status: closed
priority:
area: UX · plugins/claude-monitor/tools/claude_monitor.py
branch:
closed: 2026-09-20 · done · main
---

`setView()` dělá `querySelectorAll(".tab").forEach(b => b.classList.toggle("on",
b.dataset.v === v))`. Přepínače projektů nad backlog seznamem mají taky třídu
`tab`, ale žádné `data-v`, takže každé přepnutí view sundá zvýraznění vybranému projektu.
Vrátí se až při dalším překreslení o 3 s později — vybraný projekt se přitom nemění, jen
přestane být vidět.

**Pozor:** třídu `tab` sdílejí obojí už delší dobu, ale obsluha kliků na boardu na tom
názvu teď staví (`.tab[data-root]`), takže případné oddělení tříd musí projít oběma místy.

## Done when

přepnutí sessions ↔ backlog nechá zvýrazněný projekt zvýrazněný

**Řešení:** selektor v `setView()` zúžený na `.tab[data-v]`, tedy jen na view taby
v hlavičce. Třídy `tab` zůstaly sdílené a obsluha kliků na boardu (`.tab[data-root]`)
se nemění — jediné místo, které o oba druhy tlačítek zakoplo, byl ten `forEach`.
