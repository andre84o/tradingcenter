# TradingCenter – Masterplan för autonom AI och självevolution

> **Status:** Planerad, ej implementerad genom detta dokument  
> **Version:** 1.0 | **Skapad:** 2026-10-26  
> **Omfattning:** Endast TradingCenter (`andre84o/tradingcenter`)  
> **Säkerhetsläge:** PAPER. LIVE får inte aktiveras av denna plan.

## 1. Mål

TradingCenter ska kunna upptäcka svagheter, välja och vikta indikatorer utifrån symbol, tidsram och marknadsregim, formulera hypoteser, genomföra forskning, lära av resultat och föreslå eller genomföra säkra PAPER-förbättringar genom befintlig validering. **Självevolution är inte liktydigt med garanterad lönsamhet.**

## 2. Principer

1. Återanvänd Quant, Strategy Advisor, Strategy Lab, Research Hub, Learning Worker, Knowledge Bank, Champion/Challenger och Promotion Gate. Undvik parallella motorer och dubbla kunskapskällor.
2. AI får ändra strategiparametrar endast inom godkända gränser. Global Risk Guard, godkännandeprocesser, säkerhetsspärrar och LIVE-läge är inte AI-redigerbara.
3. Separera forskning, isolerad validering, PAPER-shadow, promotion och eventuell produktion. Ingen direkt promotion från backtest.
4. Använd tidsordnad walk-forward, oberoende holdout, avgifter/slippage, riskjusterad avkastning, statistisk osäkerhet och jämförelse med Champion samt enkla baslinjer.
5. Undvik look-ahead, data leakage, multipla testers falska vinnare, survivorship bias och överanpassning.
6. Varje beslut ska kunna spåras till kodversion, data, indikatorer, parametrar, agentversion, experiment och valideringsresultat.
7. Alla ändringar görs i TradingCenter-repot och granskas via PR före merge. Ingen ändring på VPS eller andra projekt utan uttryckligt beslut.

## 3. Befintlig grund att inventera

| Komponent | Roll | Verifiering som återstår |
|---|---|---|
| Quant | Beräknar marknadsindikatorer | Datakvalitet, warmup, stängda candles, symboler/tidsramar |
| Agentgenome / Autonomous Trader | Indikatorvikter, regler, tidsramar | Vilka agenter har faktiskt denna förmåga aktiverad? |
| Strategy Advisor | Problemidentifiering och hypoteser | Hur når hypoteser tester och lärande? |
| Strategy Lab | Strategiförslag och experiment | Stöd för automatiskt indikatorval och kombinationer |
| Research Hub / Runner | Backtest och robusthetskontroll | Holdout, kostnader, testbudget och reproducerbarhet |
| Learning Worker / Knowledge Bank | Lagrar och återanvänder lärdomar | Återkoppling till framtida val och kandidater |
| Promotion Gate / Champion | Kontrollerad uppgradering | Vilka krav gäller faktiskt och vem godkänner? |
| Capability Center | Identifierar saknade förmågor | Separering mellan AI-förslag och kodändringar |

**Observera:** Implementerat i koden, konfigurerat, driftsatt och faktiskt aktivt är fyra olika saker. Fas 1 måste verifiera dem separat.

### Fas 1 – verifierade kodfynd (2026-10-26)

- **Agent #1:** `autonomous_trader.py` använder versionsstyrt genome med indikatorvikter och tidsramsvikter, men RSI-score läser `rsi_14`. Quant och Strategy Lab stödjer även RSI 7/9/10/12. **Gap:** adaptivt val av RSI-period i denna runtime-signal är inte visat.
- **Agent #1 Learning:** `autonomous_trader_learning.py` läser aktivt genome, PAPER-utfall, hold-review och Knowledge Bank-referenser; skapar deterministiska hypoteser och högst en ny validering per 24 timmar med högst en öppen. Kör ingen backtest eller AI-provider och aktiverar inte genome själv.
- **Övriga seed-lineages:** `agent_strategy_research.py` innehåller forskningsprofiler för momentum-day, balanced-day, news-reactive-day, conservative-day och macro-swing. Profilerna bevisar inte att samtliga agenter kan välja indikatorer autonomt i drift.
- **Advisor:** `agent_advisor_autonomy.py` kan under separat feature flag skicka begränsade hypoteser via befintlig valideringskö; ingen direkt genome-/risk-/promotion-ändring.
- **Evolution:** `autonomous_strategy_evolution.py` producerar avgränsade forskningshypoteser från sparad PAPER Learning-evidens. Koden väljer inte godtyckligt nya parametervärden och saknar direkt promotion-behörighet.
- **Strategy Lab:** `docs/strategy-lab-ai-discovery.md` beskriver kunskapsdriven AI-upptäckt, godkännande/autopilot och research-only-testning. Det är en separat forskningsväg, inte bevis för att agenternas live-PAPER-genomes automatiskt tar över resultaten.
- **Ägarskap:** `AGENTS.md` anger att Learning Worker äger automatiska learning-spår, medan isolerad Research Runner äger tunga valideringar. Denna gräns ska bevaras.

### Fördjupad granskning: forskning till agent (2026-10-26)

- `strategy_proposal.py` beskriver uttryckligen **research-only** behörighet: den skapar inte PAPER-shadow, ändrar inte PAPER-agenter och promoverar inte Champion. Därför kan inte Strategy Lab-förslag behandlas som direkt aktiva agentförbättringar.
- `autonomous_trader_learning.py` läser aktiva agent #1-genome och sparade lärdomar, härleder hypoteser och bygger barnkandidater för separat validering. Detta är en **befintlig partiell återkopplingskedja**, inte en fullständig generell AI-väljare för alla agenter.
- `knowledge_retrieval.py` har fokusbaserad retrieval för forskningsresultat och källor, men en retrieval-funktion i sig bevisar inte att agenternas runtime-vikter uppdateras.
- `docs/agent1-autonomous-trader.md` anger att agent #1:s tre autonoma flaggor är avstängda enligt dokumentets status och beskriver tidigare aktivering/rollback. **Detta är historisk dokumentationsstatus, inte liveverifiering på VPS.**
- Kodens behörighetsgräns mellan forskning och promotion ska bevaras. Nästa granskning ska spåra exakt anropskedja till Promotion Gate och eventuella operatörsgodkännanden.

### Fas 1 – Promotion Gate och operatörsväg (2026-10-26)

- `backend/app/workers/paper_shadow.py` har separat PAPER Shadow-utvärdering och anropar Promotion Gate när `PAPER_PROMOTION_GATE_ENABLED` är aktiv. `paper_activation.py` kräver verifierbar Promotion Gate-proveniens för Champion-aktivering.
- **Viktig separat väg:** `backend/app/services/operator_strategy.py` (beslut 2026-10-25) låter en **mänsklig operatör** tilldela en validerad forskningsstrategi direkt till en PAPER-agent, utan Champion/PAPER Shadow/Promotion Gate. Kräver uttryckligt `--operator-approved`, särskild feature flag och säkerhetskontroller; AI, Advisor och Evolution har **inte** denna behörighet. Det är inte autonom promotion och får inte göras till sådan i denna plan.
- `docs/agent1-autonomous-trader.md` anger att agent #1:s autonoma generationsaktivering ännu är **manuell** och saknar per-agent PAPER Shadow. Dokumentets senaste status säger att tre autonoma flaggor är avstängda; måste kontrolleras mot VPS innan nutidsanspråk.
- `docs/advisor-autonomous-activation.md` beskriver befintlig kedja för fem PAPER-agenter via Learning → Research Runner → Challenger → PAPER Shadow → Promotion Gate, med separat flaggstyrning och operatörsgrindar. Dokumentationen bevisar inte att hela kedjan körs idag.
- **Designkonsekvens:** Framtida självförbättring ska återanvända Promotion Gate för automatisk promotion och får inte återanvända operatörens direkttilldelning som AI-genväg. Agent #1:s separata generationsväg kräver egen shadow-/rollback- och godkännandegenomgång.

### Fas 1 – agentmatris och aktiveringsgränser (2026-10-26)

| Agent/linje | Forskningsprofil | Autonomt indikatorval i PAPER-runtime | Status |
|---|---|---|---|
| #1 conservative-day | Ja | Eget versionsstyrt `autonomous_trader_v1`-genome med indikatorvikter, **endast när separat aktiverat** | Dokumenterad senaste status: autonoma flaggor av, VPS ej verifierad |
| #2 news-reactive-day | Ja | Inte bevisat av forskningsprofilen | Behöver kod-/VPS-spårning |
| #3 balanced-day | Ja | Inte bevisat av forskningsprofilen | Behöver kod-/VPS-spårning |
| #4 macro-swing | Ja | Inte bevisat av forskningsprofilen | Behöver kod-/VPS-spårning |
| #5 momentum-day | Ja | Inte bevisat av forskningsprofilen | Behöver kod-/VPS-spårning |

**Viktigt:** Nummerkopplingen i tabellen är enligt projektets dokumenterade seed-agentordning; verkliga agent-ID, nummer, strategi och exekveringsroll måste hämtas från aktuell databas. `agent_strategy_research.py` ger bara lineage-profiler. `strategy_registry.py` har särskild `autonomous_trader_v1`, medan övriga seed-genomes går via den gemensamma strategikedjan. `agent_advisor_autonomy.py` skapar forskningsköer men ändrar inte själv aktiva genomes.

**VPS-begränsning:** Ingen VPS/SSH-kommandokanal finns tillgänglig i denna session. Därför har varken `/etc/tradingcenter/.env`, körande service-releaser eller aktuella agent-/promotion-rader verifierats. Ändra inga flaggor för att fylla luckan.

### VPS-kontroll 2026-10-26 19:42 CET (användarens skrivskyddade utskrift)

- **Aktiva flaggor (`true`):** `PAPER_SHADOW_ENABLED`, `PAPER_PROMOTION_GATE_ENABLED`, `PAPER_CHAMPION_ACTIVATION_ENABLED`, `LEARNING_AUTO_PAPER_ANALYSIS_ENABLED`, `ADVISOR_AUTO_HYPOTHESIS_ENABLED`, `RESEARCH_AUTO_PARAMETER_EVOLUTION_ENABLED`, `LEARNING_AUTO_STRATEGY_EVOLUTION_ENABLED`, `RESEARCH_AUTO_CHALLENGER_ENABLED`, `LEARNING_AUTO_LOSS_RESEARCH_ENABLED`, `LEARNING_AUTO_HISTORICAL_RESEARCH_ENABLED`, `LEARNING_AUTO_HISTORICAL_CANDIDATE_PRECOMMIT_ENABLED`, `PAPER_OPERATOR_STRATEGY_EXECUTION_ENABLED`.
- **Avstängda flaggor (`false`):** `AGENT1_AUTONOMOUS_TRADER_ENABLED`, `AGENT1_AUTONOMOUS_LEARNING_ENABLED`, `AGENT1_AUTONOMOUS_VALIDATION_ENABLED`. Agent #1:s separata autonomi är alltså faktiskt av enligt visad `.env`, även om den gemensamma forskningskedjan är på.
- `systemctl list-units` visade 14 laddade TradingCenter-tjänster, men enhetsnamn var trunkerade och en tjänst `activating`; därför är individuella servicehälsan ännu okänd.
- **Akut driftvarning:** rotpartitionen `/` är **98,8 %** använd av 95,82 GB och swap **100 %** enligt Ubuntu-inloggningsstatus. Stoppa inga tjänster och radera inget utan separat diskdiagnos. Kör inga stora backtester eller imports innan lagringsläget bedömts. VPS har flera projekt; all eventuell åtgärd måste begränsas till TradingCenter efter kontroll.
- **Verifieringsgräns:** flaggor visar konfiguration, inte att learning, validering, promotion eller faktisk agenthandel lyckas. Nästa steg är läs-only diskdiagnos och icke-trunkerad tjänst-/databasstatus.

**Prioriterade öppna gap:** (1) kartlägg den faktiska dataöverföringen från Strategy Lab/Knowledge Bank till agentgenomes; (2) fastställ vilka av fem agenter som kan adaptivt välja indikatorer i runtime; (3) granska Promotion Gate och PAPER-shadow samt godkännandekrav; (4) verifiera feature flags, körande release och databas på VPS med endast läsrättigheter; (5) inventera tester som täcker återkopplingskedjan. Ingen av dessa punkter kan markeras klar från dokumentation ensam.

## 4. Indikatorer att utvärdera

RSI(7/9/10/12/14), MACD(12/26/9), EMA(20/50/200), ADX(14), +DI/-DI(14), ATR(14), Bollinger(20,2), VWAP(20), Momentum(10), Volume Ratio(20), Choppiness(14), volatilitet(20) och SMA-benchmark. Marknadsstruktur, stöd/motstånd och divergens utvärderas separat.

**Valprincip:** Välj inte flest indikatorer. Välj en liten, robust uppsättning med kompletterande information, där varje extra indikator måste visa mätbar nytta. RSI-perioder per tidsram och 80/20-gränser är hypoteser att verifiera, inte universella sanningar.

## 5. Faser och acceptanskriterier

### Fas 1 – Kodbaserad nuläges- och gap-analys
- [ ] Inventera kod, konfiguration, databasschema och körningskedja per komponent.
  - Pågående kodinventering 2026-10-26: Quant exponerar RSI(7/9/10/12/14), medan Autonomous Trader RSI-score läser `rsi_14` (`backend/app/services/autonomous_trader.py`). Verifiera vilka perioder som verkligen används i varje agent, och skilj forskningsfunktioner från aktiv runtime.
  - `backend/app/services/agent_strategy_research.py` innehåller forskningsprofiler för fem seed-lineages; dessa profiler bevisar inte aktiv runtime-konfiguration.
  - Agent #1 har valbara indikatorvikter och tidsramar inom ett versionsstyrt genome. Kod och dokumentation måste jämföras med driftstatus innan aktivering påstås.
- [ ] Kartlägg varje agents faktiska indikatorer, vikter, signalvillkor och genome. (Forskningsprofiler och agent #1:s genome kodgranskade; faktisk runtime för samtliga agenter återstår.)
- [ ] Identifiera dubblering, saknade återkopplingslänkar och säkerhetsrisker.
- [ ] Dokumentera evidens med filväg, commit och vid behov verifierad driftstatus.

**Klart när:** Gap-rapport med prioriterad ändringslista och verifierade källor finns. Ingen ny motor byggs innan detta.

### Fas 2 – Dynamiskt indikatorval
- [ ] Definiera versionsstyrd representation av indikatorval per symbol, tidsram och regim.
- [ ] Inför eller återanvänd begränsad kandidatgenerering och viktsökning.
- [ ] Hantera korrelerade indikatorer, saknad data och regime-osäkerhet.
- [ ] Testa mot fasta indikatorvikter och enkla baslinjer.

**Klart när:** Automatiskt val överträffar relevant baslinje på oberoende data eller avvisas med dokumenterad orsak.

### Fas 3 – Autonom forskningscykel
- [ ] Koppla problem → hypotes → kandidat → Research Hub-test → diagnos.
- [ ] Inför budget, kögränser, deduplicering och stoppvillkor.
- [ ] Säkerställ reproducerbara experiment och tidsordnad validering.

**Klart när:** En fullständig cykel kan köras utan manuella mellansteg, men utan att kringgå godkännande eller riskspärrar.

### Fas 4 – Kunskapsåterföring
- [ ] Lagra hypotes, experiment, marknadsregim, resultat och osäkerhet.
- [ ] Återanvänd lärdomar vid nästa kandidatgenerering.
- [ ] Hindra återupprepning av likvärdiga misslyckade experiment.
- [ ] Kontrollera att kunskap inte läcker holdout-resultat in i träning.

**Klart när:** Spårbar evidens visar att tidigare lärdomar påverkar nya förslag.

### Fas 5 – Kontrollerad självevolution
- [ ] Skapa Challenger-versioner med versionslåsta genomes.
- [ ] Kräv robusthet, riskgränser, PAPER-shadow och Promotion Gate.
- [ ] Definiera rollback och frysning vid försämring.
- [ ] Behåll oförändrad global Risk Guard och låst LIVE.

**Klart när:** En kandidat kan uppgraderas eller avvisas reproducerbart, och rollback är testad.

### Fas 6 – Övervakning och självkorrigering
- [ ] Upptäck prestationsdrift, datakvalitetsfel och uteblivna signaler.
- [ ] Skilj marknadsproblem från tekniska fel.
- [ ] Starta diagnos/forskning automatiskt; kodreparation kräver separat godkännande.
- [ ] Visa status, motivering, evidens och åtgärd i UI.

**Klart när:** Systemet kan upptäcka och hantera en simulerad försämring utan att kringgå säkerhetsgränser.

## 6. Arbetsordning

Arbeta en uppgift i taget. För varje uppgift: läs relevant kod → redovisa nuläge → föreslå minsta ändring → testa → granska resultat → PR → godkännande/merge → uppdatera detta dokument. Ändra inte PAPER/LIVE, riskpolicy eller andra projekt av misstag.

## 7. Uppdateringsregel (obligatorisk)

**Detta dokument är projektets levande masterplan.** Efter varje färdig uppgift ska samma PR, eller en separat dokumentations-PR om nödvändigt, uppdatera:

- Kryssrutan för uppgiften: `[ ]` → `[x]` endast när acceptanskriteriet är uppfyllt.
- Status och faktiskt resultat, inklusive eventuella begränsningar.
- Referenser till commit/PR, testresultat och migrationsnummer om relevant.
- Nästa konkreta uppgift.
- En daterad rad i ändringsloggen nedan.

En PR räknas inte som färdig förrän dokumentationen är uppdaterad. Uppdatera aldrig status baserat enbart på AI:s påstående.

## 8. Status och nästa steg

| Fas | Status | Nästa steg |
|---|---|---|
| 1. Nulägesanalys | Pågår (VPS-feature-flaggor verifierade; akut diskbrist upptäckt) | Läs-only diskdiagnos och servicehälsa före ytterligare forskning |
| 2. Indikatorval | Väntar | Efter fas 1 |
| 3. Autonom forskning | Väntar | Efter fas 1–2 |
| 4. Kunskapsåterföring | Väntar | Efter fas 3 |
| 5. Självevolution | Väntar | Efter validering |
| 6. Övervakning | Väntar | Efter kärnflödet |

## 9. Ändringslogg

| Datum | Ändring | Evidens | Nästa uppgift |
|---|---|---|---|
| 2026-10-26 | Masterplan v1.0 skapad; ingen implementation påstås vara färdig | Dokumentations-PR | Fas 1: inventering och gap-analys |
| 2026-10-26 | Fas 1 påbörjad: kodbaserad delinventering av RSI, Autonomous Trader och seed-agenternas forskningsprofiler; driftstatus återstår | `quant.py`, `autonomous_trader.py`, `agent_strategy_research.py`, `docs/agent1-autonomous-trader.md` | Kartlägg runtime- och learning-kedjorna, verifiera aktiva konfigurationer |
| 2026-10-26 | Fas 1 fortsatt: verifierade learning-, advisor-, evolution- och Strategy Lab-vägar; dokumenterade integrationsgap och återstående kontroller | `autonomous_trader_learning.py`, `autonomous_strategy_evolution.py`, `agent_advisor_autonomy.py`, `AGENTS.md`, `docs/strategy-lab-ai-discovery.md` | Spåra genomgående kunskapsöverföring, promotion och driftstatus |
| 2026-10-26 | Fas 1 fördjupad: bekräftat att Strategy Lab-förslag är research-only och att agent #1:s learning kan skapa kandidater utan direkt promotion; driftstatus fortfarande okänd | `strategy_proposal.py`, `knowledge_retrieval.py`, `autonomous_trader_learning.py`, `docs/agent1-autonomous-trader.md` | Promotion Gate, agent #2–5 och VPS-läsning |
| 2026-10-26 | Fas 1: identifierat separat manuell PAPER-strategitilldelning som inte får bli AI-genväg; bekräftat Shadow/Gate-kedjan i kod | `operator_strategy.py`, `paper_activation.py`, `workers/paper_shadow.py`, `docs/advisor-autonomous-activation.md` | Driftverifiering och agentmatris |
| 2026-10-26 | Fas 1: agentmatris och begränsning för autonom runtime dokumenterade; ingen VPS-kanal tillgänglig, driftstatus obekräftad | `agent_strategy_research.py`, `strategy_registry.py`, `agent_advisor_autonomy.py`, `docs/agent1-autonomous-trader.md` | Läs-only VPS-granskning av flaggor, agenter och aktiveringskedja |
| 2026-10-26 | VPS-utskrift verifierar påslagna gemensamma AI-/Shadow-/Gate-flaggor och avstängd agent #1-autonomi; kritisk diskbrist (98,8 %) och full swap upptäckta | Användarens `.env`-utskrift och Ubuntu-systemstatus 19:42 CET | Prioritera läs-only diskdiagnos, sedan tjänster/DB |
