---
id: BL-6
title: "`focus()` nevaliduje `cwd` z requestu"
status: closed
priority:
area: bezpečnost · plugins/claude-monitor/tools/claude_monitor.py
branch:
closed: 2026-09-20 · done · main
---

`focus()` předá `cwd` z těla POSTu rovnou do `_run(["open", "-a", app, cwd])` (ř. 439).
Žádný shell v tom není, takže o injection nejde, ale je to jediná hodnota z requestu,
která se v celém souboru používá jako cesta — a `cwd` začínající pomlčkou `open`
rozparsuje jako přepínač, ne jako cestu. Server přitom `cwd` všech session zná, takže
porovnat je proti čemu.

## Done when

`/api/focus` přijme jen takové `cwd`, které server sám vypsal mezi
session, a odmítnutí vrátí `{"ok": false, "error": ...}` jako ostatní chyby

**Řešení:** `focus()` porovná `cwd` z requestu s adresáři, které server sám vypsal mezi
session (`agents_json()`), a neznámou hodnotu odmítne jako `{"ok": false, "error":
"unknown session directory"}`. Kontrola sedí přímo ve větvi pro editory, tedy na jediném
místě, kde se `cwd` používá jako argument `open` — ostatní cesty (tab přes osascript,
prázdné `cwd`) se nemění.
