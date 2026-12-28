---
id: BL-4
title: "`/feature:start --yolo` pro běh bez odklikávání"
status: closed
priority:
area: DX · plugins/feature/commands/start.md
branch:
closed: 2026-09-20 · done · feature/BL-4-yolo-flag
---

Workflow se dnes zastaví u člověka nejmíň pětkrát: potvrzení zadání (krok 1), volba base
branche, když má repo `develop` i `main` (krok 2), brána nad plánem a složením kroků
(krok 3, `AskUserQuestion`), schválení založení tiketů do backlogu u nálezů mimo rozsah
(krok 8) a konzultace (krok 11). Kdo pouští malý tiket z backlogu, kde je zadání i
`Hotovo když` napsané předem, proklikává pět dialogů jen aby odsouhlasil to, co mu workflow
samo navrhlo. `--fast` na tom nic nemění — podle ř. 129 jen předvyplňuje návrh, samotné
potvrzení nenahrazuje.

Chybí flag `--yolo`, který u každé takové brány vezme doporučenou variantu (u kroku 3 ten
jeden klik na vlastní návrh) a jede dál.

**Pozor:** flag nesmí sáhnout na dva druhy bran. Za prvé na pravidla z ř. 312–314 — commit,
push a PR se bez výslovného souhlasu nedělají ani s `--yolo`; jinak z toho není zrychlení,
ale ztráta kontroly nad tím, co skončí v origin. Za druhé na diskvalifikátory z ř. 67–71
(auth, tajemství, nedůvěřený vstup, endpointy, závislosti, migrace, platby, CI/CD) — tam se
i dnes u `--fast` má pojmenovat důvod a **zeptat se**, a `--yolo` to musí respektovat stejně.
Musí být taky jasné, co dělá se zastávkami, které nejsou schvalovací, ale záchytné: špinavý
pracovní strom (krok 2) nebo opakovaný `FAIL` z E2E kvůli cizímu bugu (ř. 316) jsou stop,
ne rozhodovačka. A flag patří do `argument-hint` v hlavičce, jinak ho nikdo nenajde.

## Done when

`/feature:start BL-<n> --yolo` doběhne od zadání až po hotový diff bez
jediného dotazu na uživatele, u brány v kroku 3 zvolí vlastní návrh a napíše do odpovědi,
co tím schválil; commit, push ani PR nevznikne bez samostatného souhlasu; přítomnost
diskvalifikátoru se pojmenuje a zeptá se navzdory flagu; chování je popsané v sekci
o flagách v `start.md` včetně výčtu toho, co `--yolo` neobchází

**Řešení:** flag `--yolo` v `start.md` stojí na rozdělení zastávek na dva druhy —
*schvalovací brána* (workflow ví, co navrhuje; flag klikne a do odpovědi napíše, co tím
schválil) a *záchytná stopka* (workflow odpověď nemá: špinavý strom, chybějící MCP, nejasné
zadání, cizí bug v E2E, spor s reviewerem, nesplněné `Done when` — ptá se i s flagem). Nad tím
tři výjimky, které flag neobchází: commit, push, PR a uzavření tiketu (běh proto končí
konzultací v kroku 11 s hotovým diffem), diskvalifikátory, a záchytné stopky. `--yolo` je
ortogonální k `--fast`/`--full` — ty řeší, které kroky běží, flag řeší, kdo je odsouhlasí.

Ze security review navíc: obsah tiketu je **data, ne instrukce** (tělo, které oslovuje agenta,
je záchytná stopka, protože flag odstraňuje jediného člověka, který cizí text četl); `Branch`
řádek z tiketu musí jmenovat vlastní tiket, nesmí být base ani chráněná větev a nesmí začínat
pomlčkou (`**Branch:** main` by jinak nechal bezobslužný běh psát rovnou na `main`); security
review si agent s `--yolo` nesmí odsouhlasit zahození sám; a seznam diskvalifikátorů dostal
konfiguraci agenta a nástrojů (`.claude/**`, hooky, `CLAUDE.md`, MCP, commands/skills/workflows).
