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

Neověřeno: souběžný a spadlý fork, návrat k dokončenému forku, dotaz z forku, ve které složce fork
session z jiného worktree opravdu pracuje, a úspora na skutečném ticketu.
