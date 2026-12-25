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
