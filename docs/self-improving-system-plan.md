# TradingCenter – Från AI-agenter till ett självförbättrande handelssystem

> **Status:** Förslag och gap-rapport (fas 1 i `docs/autonomous-ai-evolution-masterplan.md`).
> Inget i detta dokument ändrar kod, flaggor, PAPER/LIVE, Risk Guard eller ett ägarbeslut.
> **Skapad:** 2026-10-27, från en genomgång av `main` (`047dbf4`), alla `docs/` och backend-koden.
> **Mål:** Spot och Futures LONG/SHORT. Förbättring ska mätas över månader. Systemet ska inte kunna fuska.

---

## 1. Sammanfattning på en minut

TradingCenter har redan nästan alla delar: walk-forward-validering med holdout,
Challenger-gate, Promotion Gate, PAPER Shadow, Knowledge Bank, Strategy Advisor,
Strategy Lab, lifecycle och en futures-motor. Det är inte delarna som saknas.

Det som saknas är tre saker:

1. **Mätningen går att ifrågasätta.** Det finns ingen oföränderlig, daglig
   equity-kurva per agent mot en fast baslinje. Ingen kan om sex månader bevisa
   att systemet blev bättre, bara att de överlevande agenterna ser bra ut.
2. **Det finns sidodörrar till handel.** En agent som nått 3× kapital föder ett
   muterat barn som handlar direkt, utan validering, och mutationen rör
   riskparametrar. Champion-baslinjen seedas från "agenten med mest tur".
   Trösklar ligger i env-variabler.
3. **Kedjan är aldrig sluten.** Inget automatiskt steg har någonsin ändrat en
   handlande agent. Evolutionsspåren är **på** i produktion (verifierat
   2026-10-27, inventory #115), men `PAPER_CHAMPION_EXECUTION_ENABLED` är av,
   Promotion Gate har bara fattat två `DEFERRED`-beslut och den positiva vägen
   (lärdom → kandidat → Challenger → Shadow → Champion) har aldrig observerats
   (`docs/research-knowledge-strategy-evolution-plan.md`, fas H).

Planen nedan gör därför detta, i den ordningen: **mät oföränderligt → stäng
sidodörrarna → gör validering omöjlig att spela → kräv framåtriktad tid i
PAPER → slut kedjan en gång på riktigt → bygg ut till futures LONG/SHORT →
först därefter dynamiskt indikatorval.** Första beviset på förbättring kan
komma omkring dag 180 efter att första kandidaten gått in i Shadow, och
kandidaten kan gå in vecka 1 (avsnitt 7). Dagarna är det enda som inte går
att korta utan att öppna för brus.

---

## 2. Nuläge (verifierat i koden 2026-10-27)

Kort. Detaljer och radreferenser finns i avsnitt 8.

| Område | Finns | Status |
| --- | --- | --- |
| Strategirepresentation | Fem olika: `weighted_signal_v1` (seed-genom), `research_rule_spec_v1`, `trend_pullback_v1`, `autonomous_trader_v1` (Agent #1), operatörstilldelning | Alla handlande agenter kör i dag operatörstilldelade research-strategier (Ellen #4, Selma #1, Rut #3) |
| Validering | Walk-forward 365/90 d, purge 1 d, embargo 7 d; block 1–4 (2020–2024) + holdout block 5 (2025-01 – 2026-06) | Aktiv i Test-Robot; holdouten visas men styr aldrig domen |
| Challenger-gate | ≥ 4 fönster, ≥ 10 trades, positiv medelavkastning, slår buy&hold och SMA, max DD 20 %, eller Sharpe ≥ 0,5 | Trösklarna är env-variabler |
| PAPER Shadow | 192 observationer / 24 signaler per sida (dagsprofil 60/10), mäter framåtavkastning på signaler, inte fills eller kostnader | Aktiv; fyra Challengers i Shadow (alla `manual`): `trend-following-1d` sedan 2026-10-20, två `multi-factor-trend-a-4h` sedan 2026-10-26 (inventory #115) och #364 `multi-factor-trend-a-4h-partial` sedan 2026-10-27 (första kandidaten i planen) |
| Promotion Gate v2 | Historik + Shadow + Evidence Policy; ger bara PENDING | Aktiv; två beslut, båda `DEFERRED` (för få handlingsbara signaler); inga aktiveringar; `PAPER_CHAMPION_EXECUTION_ENABLED=false` |
| Champion-baslinje | `champion_history` | En rad: seedad 2026-10-04 från agenten i lineage `news-reactive-day`, som i dag är pausad (hål 2) |
| Lifecycle | v1: PROBATION/RETIRED på expectancy; reproduktion vid 3× kapital med ±5 % mutation | Aktiv; mutationen rör `risk_per_trade_pct`, `max_position_pct`, `max_drawdown_pct` |
| Learning | Loop B (PAPER-analys → en parameterhypotes → historiskt test → Challenger-brygga) | **Alla flaggor på i produktion** (`LEARNING_AUTO_*`, `RESEARCH_AUTO_*`, `ADVISOR_*`, Strategy Lab-autopiloten; inventory #115); aldrig positiv i produktion |
| Knowledge Bank | 13 itemtyper, normalisering, omprövning, dedup | Aktiv; saknar holdout-filter och venue/market_type-nyckel |
| Futures | Motor med margin, funding, likvidation, SL/TP, Risk Guard, backtest LONG/SHORT | Driftsatt utan anropare; ingen agent har behörighet; inga futures-rader i `trades`/`agent_decisions` |
| Mätning i drift | `agents.gross/net/peak` (nuvärde), `agent_ledger` (PnL-rader) | Ingen daglig equity-serie, ingen benchmark-serie, inget skrivskydd på spot-ledgern |
| Agent #1 | Egen strategityp, fasta riskgränser, generationer | **Verifierat 2026-10-27 (inventory #114):** alla tre `AGENT1_*`-flaggor `false`, G0 aktiv, G1:s validering `failed:1`. Experimentet är avslutat enligt ägarbeslutet 2026-10-25 |

---

## 3. Mina synpunkter

1. **Masterplanens fas 2 (dynamiskt indikatorval) kommer för tidigt.** Att låta
   systemet välja indikatorer innan mätningen är oföränderlig och validerings-
   kedjan är sluten ger fler kandidater på en grind som redan går att spela.
   Fas 2 bör flyttas till efter fas 5.
2. **Systemet producerar mycket som ingen använder.** Confidence calibration,
   experience recall, learning decision layer, historical discovery och
   strategy recommendations beräknas men påverkar inget beslut. Antingen kopplas
   de in med evidens eller tas bort. Varje död kanal kostar underhåll och gör
   det svårare att se vad som faktiskt styr.
3. **Fem strategirepresentationer är fyra för många.** Allt som ska kunna
   evolvera, valideras och handla bör vara en `research_rule_spec`-liknande,
   fryst, versionerad representation med `venue`, `market_type` och `side`.
   Seed-genomen kan leva kvar som frysta versioner men inte som eget spår.
4. **Shadow mäter fel sak.** Framåtavkastning på signaler utan kostnader,
   sizing, fills eller funding säger inte om strategin tjänar pengar. Shadow
   måste vara ett riktigt PAPER-konto.
5. **"Delta > 0" är inte ett bevis.** Ett godkännande måste bygga på en
   statistisk jämförelse med osäkerhet, på minst ett visst antal kalenderdagar
   och minst två regimer.
6. **Historik kan bara avvisa.** Det som godkänner en strategi är tid i PAPER
   på data som inte fanns när strategin frystes. Det är det enda som inte går
   att fuska med, och det är därför förbättring tar månader.
7. **LLM i handelsvägen är ett reproducerbarhetsproblem.** News/Macro/Critic
   påverkar score, veto och storlek, men kan inte spelas upp i backtest
   (Critic-veto spelas inte upp). Det som inte kan spelas upp kan inte
   valideras. Behåll som tillägg, men mät strategin utan det och visa skillnaden.
8. **Dokumenten säger emot varandra på några punkter** (autopilot-status,
   Agent #1-flaggor, migration 114, fas H "aktiverad/ej aktiverad", AI-roller i
   diagrammen). Det är inte farligt i sig, men ett självförbättrande system
   måste kunna lita på sin egen status. Rättas i S0.

---

## 4. Hålen: var systemet kan fuska eller lura sig självt

Ordnade efter allvar. "Fuska" betyder här både en AI, en operatör och ren slump.

| # | Hål | Var | Varför det spelar roll |
| --- | --- | --- | --- |
| 1 | **Reproduktion utan grind.** 3× kapital → muterat barn handlar direkt; mutationen rör riskparametrar (DD upp till 50 %, position 75 %). Döda agenter försvinner, vinnare kopieras. | `lifecycle.py:49-137`, `strategy_parameter_registry.py:121-131`, `colony.py:1347-1368` | Inbyggd survivorship. En tur-period kan ge en mer riskabel avkomma. |
| 2 | **Champion-baslinjen är "mest tur".** Första Champion seedas från agenten med högst `net_equity/birth_capital`. | `paper_shadow.py:388-535` | Allt mäts mot slumpen, inte mot en validerad strategi. |
| 3 | **Shadow är litet och mäter signaler, inte pengar.** 192 obs vid 4 h ≈ 8 dagar per symbol; dagsprofil 60/10; ingen kostnad, ingen signifikans; delta > 0 räcker. | `promotion_gate.py:18-44`, `paper_shadow.py:220-352` | Brus kan promoveras. |
| 4 | **Holdouten styr aldrig.** Domen = Challenger-gate över block 1–4; holdoutresultatet visas bara. Full validering (Research Hub → Challenger) inkluderar holdout-åren. CLI `add --start/--end` tar valfri period. Kedjeminnet ligger i en JSON-kö som kan redigeras. | `research_validation_batches.py:402-460, 631`, `full_candidate_validation.py:3-10`, `run_research_orchestrator.py:1578-1616`, `research_hub_queue.py:48` | En strategi kan trimmas i generationer på block 1–4 och godkännas trots usel holdout. |
| 5 | **Ingen kontroll av antal försök.** Obegränsade generationer och familjer på samma data; `trial_count=1`; deflated Sharpe beräknas men påverkar inget; PBO saknas. | `selection_bias.py:21-31, 73`, `promotion_gate.py:160, 366-370` | Med tillräckligt många försök passerar något av slump. |
| 6 | **Trösklar och kostnader i env.** `RESEARCH_CHALLENGER_*`, `PAPER_FEE_BPS`, `PAPER_SLIPPAGE_BPS`, symbolläge. | `config.py:359-374, 399-400` | En ändring syns inte i kod eller PR; checkpoint-fingerprint ändras men ingen grind kräver ägarspår. |
| 7 | **Spot-ledgern kan skrivas om.** Inga triggers skyddar `trades`, `paper_accounts`, `agent_ledger`, `agent_decisions`, `paper_positions`. Inga dagliga equity-snapshots per agent. Ingen benchmark-serie i drift. | `postgres_repositories.py:3792-4420`; migrationerna 023/068/108 skyddar bara shadow/experiment/futures | Förbättring över månader kan inte bevisas i efterhand. |
| 8 | **Backtest är lite för snäll.** Fill på beslutscandlens close ± 5 bps (SMA-benchmarken fyller nästa open); `vwap` i historiken är (H+L+C)/3 men live är Krakens vwap; orderboks-imbalance = 0 i research men live i PAPER; ingen candle-hash i checkpoint-fingerprint. | `backtest.py:2085-2603`, `walk_forward.py:304-416`, `postgres_repositories.py:985-996`, `research_validation_checkpoint.py:79-212` | Research och PAPER ser olika världar; en rättad candle ogiltigförklarar inget. |
| 9 | **LLM-utdata i handelsvägen.** News (Gemini med webbsök), Macro, Critic flyttar score, vetar BUY och halverar storlek. Spelas inte upp i backtest. | `agent_strategy.py:610-646, 1089-1160` | Det som valideras är inte det som handlar. |
| 10 | **Knowledge Bank utan holdout-filter och utan venue.** Projektionerna tar med alla fönster; bara Strategy Lab-läsarna filtrerar. Regelspåret C4→F4 läser utan kontroll. Ingen `venue/market_type/side`-nyckel. | `knowledge_historical_validation.py`, `strategy_lab_knowledge.py:43-46`, `hypothesis_combination_policy.py` | Holdout-lärdom kan så en hypotes. Kraken-evidens kan bli OKX-evidens. |
| 11 | **Futures/SHORT är osynligt för lärandet.** Noll träffar på futures/short i `learning*`, `knowledge_*`, `autonomous_strategy_evolution`. Strategy Lab är long-only. | grep | Inget lär sig av futures förrän det byggs. |
| 12 | **Stale data utan spärr.** Quant-snapshots har ingen åldersgräns vid läsning; exits saknar färskhetskrav; den pågående candlen ligger i tabellen. | `postgres_repositories.py:1529-1549`, `kraken.py:89-100` | Beslut på gammal data vid ett worker-stopp. |

---

## 5. Principer för ombyggnaden

1. **Mät först, förbättra sedan.** Ingen ny evolution innan mätningen är
   oföränderlig och baslinjen är fast.
2. **En väg till handel.** Varje handlande agent kör en fryst
   `strategy_version_id`. Genome-ändring utan ny version vägras. Lifecycle,
   operatörstilldelning, Champion och Agent #1 går samma väg.
3. **Historik avvisar, tid godkänner.** Backtest och holdout kan bara stoppa.
   Godkännande kräver kalenderdagar i PAPER på data efter frysdatumet.
4. **Allt som styr evidens är kod + migration.** Trösklar, avgifter, slippage,
   fönster och budgetar är versionerade konstanter, inte env.
5. **Räkna försöken.** Varje test mot samma data ökar en global räknare per
   idéfamilj; grinden stramas åt med antalet.
6. **Separera forskningsbudget från handelsrätt.** AI får forska fritt inom
   kostnadsbudget. Handelsrätt ges bara av tid i PAPER och ägarbeslut.
7. **Per venue, per marknadstyp, per sida.** Kraken Spot LONG, OKX Spot LONG,
   OKX Futures LONG, OKX Futures SHORT är fyra separata bevisbördor. Inget
   ärvs (masterplanen avsnitt 9).
   **Ägarbeslut 2026-10-27:** kostnaden är alltid OKX:s. Kraken är bara en
   candle-källa (OKX saknar historiken 2019–2020). Se avsnitt 6b.
8. **Ingen förändring av Risk Guard, LIVE eller behörigheter av systemet
   självt.** Oförändrat från `AGENTS.md` och masterplanen.

---

## 6. Planen i ordning

Varje steg är en eller flera PR:er, en i taget, ägaren godkänner merge,
driftsättning och aktivering separat (masterplanen avsnitt 21.7). "Klart när"
är acceptanskriteriet. Storlek: S = dagar, M = en till två veckor, L = flera
veckor.

### S0. Gap-rapport, statusrättning och verifierad flaggbild (S)

- Detta dokument är utkastet till fas 1-rapporten. Ägaren godkänner eller
  korrigerar.
- Rätta dokumentmotsägelserna: autopilot-status (`strategy-lab-ai-discovery.md`
  vs inventeringen), Agent #1-flaggor (`agent1-autonomous-trader.md` vs
  inventory #109), migration 114 i README, fas H i
  `research-knowledge-strategy-evolution-plan.md` vs README punkt 13,
  AI-rollerna i diagrammen i `architecture.md`.
- Utöka inventeringens flagg-lista så att `LEARNING_*`, `RESEARCH_AUTO_*`,
  `ADVISOR_*`, `STRATEGY_LAB_*`, `PAPER_OPERATOR_STRATEGY_EXECUTION_ENABLED`
  syns i en skrivskyddad `inventory`-körning. I dag vet ingen säkert vad som är på.
- **Klart när:** en inventory-körning visar alla lärande-flaggor, och
  masterplanens fas 1-rutor kan kryssas med belägg.

### S1. Oföränderlig mätning (fundamentet) (M)

**Status 2026-10-27: S1-lite i drift (PR #503, migration 116; första
mätningen 14:00Z med alla 5 agenter och 2 baslinjepriser, kedjan
verifierad utan brutna länkar).** Detaljer: `docs/multi-venue-inventory.md`,
"Equity-snapshots med hash-kedja". Kvar av S1: skrivskydd på handelstabellerna,
en rad per fill, `improvement_score_v1` och dashboardkurvan. Avvikelse från
texten nedan: timvis i stället för daglig rad (bättre drawdown-upplösning),
och benchmarkkurvorna räknas ur de lagrade priserna i stället för egna rader
per benchmarkstrategi.

- Ny tabell `agent_equity_snapshots` (append-only, trigger mot UPDATE/DELETE,
  som futures-ledgern i migration 108): en rad per agent och dag (UTC 00:00)
  och en rad per fill, med cash, positionsvärde, reserverad margin, avgifter,
  funding, AI-kostnad separat, `venue`, `market_type`, `strategy_version_id`.
- Samma tabell får benchmark-rader: buy&hold BTC, buy&hold ETH, 50/50,
  SMA(20) 4h, "cash". Beräknas från samma prisobservationer som fills.
- Skrivskydd (triggers) på `trades`, `agent_ledger`, `agent_decisions`,
  `paper_positions`-historik och `champion_history`. `paper_accounts` får en
  historiktabell. En hash-kedja per agent (varje rad bär hash av föregående).
- **Definition av "förbättring", i kod och versionerad**
  (`improvement_score_v1`): rullande 90-dagars nettoavkastning efter alla
  kostnader, riskjusterad (Sharpe och max DD), mot benchmarkens samma period,
  per agent, per strategiversion och för kolonin som helhet, inklusive döda
  och pensionerade agenter (ingen survivorship).
- Dashboard: en kurva per agent och för kolonin mot benchmark, plus
  "aktiv strategiversion sedan datum".
- **Klart när:** ett historiskt värde inte kan ändras ens med DB-access utan
  att hash-kedjan bryts, och kurvan finns för varje agent från S1-datumet.

### S2. Stäng sidodörrarna (M)

**Status 2026-10-27:** S2a (reproduktion utan validering) implementerad bakom
`LIFECYCLE_GATED_REPRODUCTION_ENABLED` (av som standard; påslag är ägarens
beslut eftersom det ändrar PAPER). **På i produktionen sedan 2026-10-27
15:30Z** (ägarens ja; colony på `eb291ef0`). Med flaggan på klonar ingen livscykelväg
ett muterat barn; evolution når PAPER bara via den validerade vägen, som
redan är påslagen. S2b (trösklar i kod, `evidence-floors-v1`): forskningsgrindens
trösklar (fönster, trades, Sharpe, golv per symbol, drawdown,
volymandel) är kodgolv i `backend/app/config.py`; ett env-värde får bara
skärpa dem och ett lösare värde vägrar ladda (`docs/architecture.md`,
"Evidensgolv i kod"). Kvar: riskklasser i kod, kolonins tak (värden är
ägarens beslut), validerad Champion-baslinje (ägarens val), strategiversion
för alla agenter, Shadow-golven och slippage i kod (med OKX-avgifterna).

- **Lifecycle-reproduktion:** barnet föds som Shadow-kandidat (ny
  strategiversion → S4-vägen), inte som handlande agent. Riskparametrarna
  (`risk_per_trade_pct`, `entry_cash_pct`, `max_position_pct`,
  `max_drawdown_pct`) tas bort ur `LIFECYCLE_MUTATION_PARAMETERS` och ur allt
  evolutionen får röra. De blir riskklasser i kod (som Agent #1:s fasta policy).
- **Kolonins tak:** `COLONY_MAX_DAILY_LOSS_PCT` och
  `COLONY_MAX_TOTAL_EXPOSURE_PCT` får riktiga värden (ägarbeslut), och
  portfolio heat / korrelerad exponering blir grindar, inte observationer.
  **Status 2026-10-27 (ägarens ja till förslaget):** systemet väljer själv.
  Riskklasser LOW/NORMAL/HIGH i kod bakom `PAPER_RISK_CLASSES_ENABLED`
  (migration 117, `docs/architecture.md`, "Risk classes"): klassen ersätter
  genomets risk per affär och största position, en ny strategi börjar i LOW,
  30 dagar och 20 stängda affärer med vinst efter avgifter ger ett steg upp,
  halva klassens drawdown ett steg ned, hela klassens drawdown (v2: LOW
  15 %, NORMAL 25 %, HIGH 35 %) betyder att strategin misslyckats i PAPER:
  agenten pausas och versionen får en oföränderlig `failed_in_paper`-dom
  (migration 118) som förbjuder varje senare tilldelning. Kolonins tak
  räknas ur klasserna med hårda tak i kod (5 % / 60 %); inställningarna får
  bara skärpa. **På i produktionen sedan 2026-10-27 18:10Z.** Portfolio heat
  och korrelerad exponering är fortfarande observationer.
- **Champion-seed:** baslinjen är en validerad strategiversion (ägarens val),
  aldrig "högst equity".
  **Status 2026-10-27 (ägarens alternativ A):** Promotion Gate behandlar
  den automatiska seeden som "ingen validerad Champion": den första Champion
  bedöms bara på de absoluta kraven och kan aldrig rullas tillbaka till
  seeden (`docs/architecture.md`, "Första Champion utan validerad
  baslinje"). Rättelse 2026-10-28: dess `PENDING → ACTIVE` tar över
  seedens agent (aldrig nytt kapital, aldrig en RETIRED agent); tidigare
  vägrade aktiveringen för att det saknades en föregående Champion.
- **Strategiversion för alla:** varje handlande agent, även legacy, får en
  `strategy_version_id`; colonyn vägrar handla en agent vars genome inte
  matchar versionen. Legacy-runtime-defaults (`legacy_genome.py`) fryses in i
  versionen så att "sparat genome = effektivt beteende".
  **Status 2026-10-27:** kontrollen finns bakom
  `PAPER_STRATEGY_VERSION_REQUIRED` (av som standard; `docs/architecture.md`,
  "Strategy version binding"): ett köp hålls om agentens genome inte är exakt
  dess version; utgångar hålls aldrig. I produktionen har de tre aktiva
  agenterna redan en version som stämmer, och de två legacy-agenterna utan
  version är pausade, så någon backfill behövs inte nu. En legacy-agent som
  ska handla igen får sin version via operatörstilldelningen.
- **Avgiftsmodell = OKX (ägarbeslut 2026-10-27, avsnitt 6b):** `PAPER_FEE_BPS`
  och Kraken-grenen i `backtest_fees.py` tas bort som kostnadskälla; PAPER,
  research och Shadow hämtar avgiften från OKX:s verifierade kontovärden
  per marknadstyp. Varje fill och varje checkpoint bär `fee_source`.
- **Trösklar till kod:** `RESEARCH_CHALLENGER_*`,
  `PAPER_SLIPPAGE_BPS`, `RESEARCH_MAX_VOLUME_PARTICIPATION_PCT`,
  Shadow-golven och fönsterinställningarna flyttas till en versionerad
  `evidence_policy_v2` (kodkonstanter + migrationsrad). En env-override vägras
  i produktion.
- **Klart när:** inget barn, ingen tilldelning, ingen aktivering kan ge en
  agent ett genome utan version, och ett env-värde inte kan sänka en tröskel.

### 6b. Ägarbeslut 2026-10-27: bara OKX-avgifter i hela systemet

Kraken används enbart för candlar, eftersom OKX inte har hela historiken
2019–2020. Alla kostnader i systemet är OKX:s: PAPER på Kraken-priser,
research på Kraken-historik, Shadow, och senare OKX Spot/Futures PAPER.

Så tolkar jag beslutet (säg till om något är fel):

| Del av systemet | I dag | Efter beslutet |
| --- | --- | --- |
| Kraken Spot PAPER (fills i `paper.py`) | `PAPER_FEE_BPS` (10 bps på VPS:en, standard 40) | OKX Spot taker-avgift, verifierad från kontot, som `PAPER_FUTURES_*_FEE_RATE` |
| Research på Kraken-historik | `okx:FUTURES` (beslut 2026-10-25) för LONG och SHORT | Oförändrat för strategier med futures som mål; SPOT-strategier räknar OKX Spot taker |
| OKX Spot research | `RESEARCH_OKX_SPOT_TAKER_FEE_RATE` (inte satt, vägrar) | Satt och verifierad från kontot |
| OKX Futures (PAPER och research) | `PAPER_FUTURES_MAKER/TAKER_FEE_RATE` (0,0002 / 0,0005, verifierade) | Oförändrat |
| Shadow (S4, riktigt PAPER-konto) | Mäter utan kostnad | Samma OKX-avgift som PAPER |
| Slippage | `PAPER_SLIPPAGE_BPS` = 5 | Kvar som en OKX-parameter per marknadstyp (S3: spread-modell) |

Konkreta ändringar, i ordning:

1. Ägaren verifierar OKX Spot maker/taker från kontot (som gjordes för
   futures 2026-10-25) och sätter `RESEARCH_OKX_SPOT_TAKER_FEE_RATE`.
2. `backtest_fees.py` får en enda regel: SPOT → OKX Spot taker, FUTURES →
   OKX Futures taker, oavsett vilken börs candlarna kommer från; Kraken
   finns bara som `history_source`. `PAPER_FEE_BPS` försvinner ur
   avgiftsvägen (en kvarvarande env-variabel får inte kunna sänka avgiften).
3. `paper.py` tar avgiften från samma ägare som research, så PAPER och
   backtest räknar identiskt. Varje fill sparar `fee_source` och `fee_bps`.
4. Checkpoint-fingerprintet ändras av bytet (det gör det redan i dag), så
   gamla research-resultat med Kraken-avgift ligger kvar märkta, men ingen
   ny grind läser dem utan ommätning.
5. PAPER-historiken före bytet behåller sina avgifter (ingen omskrivning av
   ledgern, masterplanen avsnitt 14); S1:s equity-snapshots bär
   `fee_model_version`, så kurvan före och efter kan skiljas åt.
6. Dokumenten som beskriver Kraken-avgiften (`AGENTS.md` P8b-raden,
   `docs/multi-venue-inventory.md` P8b, `docs/okx-cutover-and-ai-trading-pnl.md`)
   uppdateras i samma PR som koden.

Det som inte ändras: priserna. Kraken-priset prissätter fortfarande bara
Kraken Spot PAPER, aldrig en OKX-order (masterplanen avsnitt 2).

Placering i planen: steg 1 kan ägaren göra direkt; steg 2–6 går in i S2
(vecka 2–3) som en egen PR före trösklarna.

**Status 2026-10-27:** steg 1 klart (ägaren bekräftade OKX Spot 0,08 /
0,10 % och Futures 0,02 / 0,05 %; spot-profilen i `.env` har 8 / 10 bps).
Steg 2, 3, 4 och 6 är implementerade bakom `FEE_MODEL=okx-fees-v1`
(standard `legacy`); spot-avgiften tas ur den verifierade spot-profilen
(`OKX_SHADOW_TAKER_FEE_BPS`) i stället för en ny variabel, och `fee_source`
sparas i fill-händelsens detaljer (ingen migration). Steg 5:
equity-snapshots bär ingen modellversion; bytets tidpunkt dokumenteras i
inventeringen. **På i produktionen sedan 2026-10-27 17:11:54Z** (ägarens ja).

### 6c. Ägarbeslut 2026-10-27: OKX blir börsen för PAPER och LIVE, Kraken bara candlar

WebSocket- och API-flödena i PAPER och LIVE byter från Kraken till OKX.
Kraken används bara som historisk candle-källa för research (2019–2020 och
framåt), eftersom OKX saknar den historiken. LIVE förblir avstängt och
oimplementerat, men när det byggs är det mot OKX.

**Vad beslutet ersätter i masterplanen** (`docs/multi-venue-masterplan.md`;
noterat där med datum, texten ändras i en egen dokument-PR efter ditt ok):
- Avsnitt 1 "Befintlig Kraken Spot PAPER ska fortsätta fungera" och
  avsnitt 14 "Ersätta Kraken med OKX" (förbjudet). Nu: Kraken Spot PAPER
  avvecklas kontrollerat när OKX Spot PAPER är verifierad.
- Avsnitt 18 (OKX Spot PAPER som separat kedja vid sidan av Kraken). Nu: OKX
  Spot PAPER är den enda spot-kedjan.
- Avsnitt 2 (venue-integritet) gäller oförändrat: ett Kraken-pris får
  aldrig prissätta en OKX-order. Det blir enklare, inte svårare, när Kraken
  inte längre prissätter något.

**Vad som redan finns i koden** (verifierat 2026-10-27):
- OKX REST + WebSocket för Spot BTC/USDC och ETH/USDC: tickers, stängda
  candlar 1m–1440m, orderbok, realtids-bid/ask
  (`market_data/okx.py`, `okx_websocket.py`, `okx_ticker_websocket.py`).
- OKX Futures REST: instrument, tiers, mark/index, funding, orderbok,
  kontoavgifter (`okx_futures.py`); futures PAPER-motorn (fas C, P3–P5).
- OKX-historikimport (P7) och OKX venue observer (BTC-USDT/ETH-USDT, bara
  observation).
- Den gamla globala omställningen (`MARKET_DATA_PROVIDER=okx`,
  `OKX_PAPER_CUTOVER_ENABLED`): adaptern och en fail-closed-spärr, eftersom
  PAPER-ledgern är i USD och OKX handlar i USDC (`okx.listed.USDC-USD=no`
  i inventory #114). Den spärren är precis den fråga som måste avgöras.

**Vad som saknas:**
1. **Kontovaluta: beslutat 2026-10-27, USDC** (se tillägget nedan). Kräver
   migration: kontovaluta-kolumn på `paper_accounts`, befintliga USD-konton
   fryses som historik, nya konton och alla nya rader i USDC; Risk Guard,
   `min_notional`, kolonins tak och `agent_birth_capital` får USDC-värden.
   Masterplanens öppna FX-fråga (avsnitt 17) stängs: FX används aldrig.
2. Colony på OKX Spot: `ExecutionContext` med `venue=okx`, Quant på OKX
   candlar (adaptern finns), realtids-exits på OKX WS-ticker (observer-koden
   finns, exekveringskopplingen saknas), market-data-workern på OKX.
3. Avveckling av Kraken-positioner: de två öppna SPOT-positionerna stängs
   eller löper ut på Kraken-priser innan bytet (ingen flytt av en position
   mellan börser).
4. Research-vs-PAPER: research på Kraken-candlar (USD), PAPER på OKX (USDC).
   Skillnaden är liten men ska mätas: S1:s benchmark-rader skrivs från
   OKX-priser, och en nattlig jämförelse Kraken-candle mot OKX-candle per
   timeframe loggas (prisavvikelse i bps). Avviker den systematiskt är det
   ett fynd, inte ett fel att dölja.
5. LIVE: ingen orderendpoint finns. Byggs inte nu. När det byggs: OKX
   privat API, egen fas, eget ägarbeslut, oförändrade regler.

**Placering i planen: nytt steg S2c "Börsbyte till OKX" efter S2 och före
S3**, i tre PR:er med varsitt ägarbeslut om driftsättning:
- S2c-1: kontovaluta (migration) + Quant/market-data på OKX candlar i
  Shadow-läge parallellt med Kraken (inget byte av exekvering).
- S2c-2: colony och realtids-exits på OKX för en agent (Shadow-konto,
  S4-reglerna), jämförelse mot samma agent på Kraken i 14 dagar.
- S2c-3: alla agenter på OKX, Kraken-flödena stängs av, Kraken-workern
  behålls bara för candle-import till research.

**Ägarens beslut 2026-10-27 (tillägg):**

1. **Kontovaluta: USDC i hela systemet.** PAPER-konton, trades, ledger,
   equity, Risk Guard-gränser, Shadow, benchmark och dashboard räknas i USDC.
   USD finns bara som historik före bytet och som visning. Ingen FX i någon
   order eller bokföring. Futures är redan USDC-settlade, så valutan blir
   samma överallt. Kraken-candlar (USD) används bara i research; research-
   resultat märks `price_currency=USD`, PAPER-resultat `USDC`, och de blandas
   aldrig i en summa utan märkning.
2. **Första kandidatens klocka räknar Kraken-dagarna.** Dag 0 är dagen
   kandidaten går in i Shadow på Kraken-priser. Varje Shadow-dag bär
   `venue` (kraken/okx), så andelen OKX-dagar syns i domen. Inget startas om
   vid bytet.
3. **OKX-candlar sparas löpande från nu**, eftersom OKX bara erbjuder cirka
   tre månader bakåt. Se S0b nedan. Varje dag som går utan arkivering är en
   dag OKX-historik som aldrig går att få tillbaka.

### S0b. OKX-candlearkiv (starta vecka 1, före allt annat som kan vänta)

**Status 2026-10-27: mergat (PR #501) och driftsatt; timern kör var 15:e
minut sedan 13:17Z (första körningen 30 532 nya candlar), ägarens
engångs-backfill på 400 dagar startad 13:22Z.** Detaljer, drift och verifiering:
`docs/multi-venue-inventory.md`, "Löpande OKX-candlearkiv". Avvikelser från
texten nedan: 30m är med (Strategy Lab), och ägarens engångs-backfill är
`--backfill-days N --long-range-approved` i arkivläget i stället för en
separat import per mål.

- En liten tjänst (`tradingcenter-okx-candle-archive.timer`, var 15:e minut)
  som läser **stängda** OKX-candlar bakåt i sidor med den befintliga
  läsaren i `market_data/okx_history.py` och skriver dem append-only till
  `venue_historical_candles` (P7-tabellen, migration 111). Samma kontrakt
  som importskriptet: bara stängda candlar, inget fylls, inget konverteras,
  dubbletter avvisas av nyckeln, en lucka loggas som lucka.
- Omfång: Spot BTC/USDC och ETH/USDC 1m, 5m, 15m, 60m, 240m, 1440m; Futures
  BTC/ETH X-Perps trade-, mark- och index-candlar 1m–1440m; funding-historik
  till `venue_funding_history`. Första körningen hämtar de ~3 månader OKX
  har (ägarens `--long-range-approved` en gång), därefter bara det nya.
- Inget läser tabellen för handel. Research läser den som OKX-historik
  (`history_source=okx`) när den är lång nog; Kraken-historiken förblir
  researchens långa serie. Den nattliga jämförelsen Kraken-candle mot
  OKX-candle (punkt 4 ovan) körs på detta arkiv.
- **Klart när:** arkivet växer varje dag utan luckor, en återstart hämtar
  bara det som saknas, och antalet rader per instrument/intervall syns i
  `inventory`.

**Konsekvens för första kandidaten (alternativ C):** klockan startar vecka 1
på Kraken-priser. Kraken-dagarna räknas (beslut 2 ovan), märkta per venue.
När S2c-2 är i drift fortsätter kandidaten i Shadow på OKX utan omstart.

**Första kandidaten, dag 0 = 2026-10-27 14:29:40Z (ägarens val "Kör på
364"):** strategi #364 Anna Lindqvist (`multi-factor-trend-a-4h-partial`,
candidate `7151277c-532e-5482-aa93-c066795ca4c4`) befordrad till Challenger
via operatörsvägen `operator-manual-challenger-v1`
(`promote_manual_candidate_to_challenger.py`, torrkörning `allowed = true`,
fönster-Sharpe BTC/USD 0,657, ETH/USD 0,619) 14:28:53Z; Challenger
`20517f53-3c4f-4d31-8b09-82ed0870cee1`, strategiversion
`255c1fbf-4057-406f-9627-e9523790c403`, evidensfingeravtryck `8f4efb10…`.
PAPER Shadow-körning `d56421dd-c926-4a61-a8e6-10b4d70a9ade` startade
14:29:40Z (`paper-shadow-v1`, BTC/USD och ETH/USD, horisont 240 min,
golv 192 observationer) mot den seedade Champion-versionen `f82e7a66…`
(hål 2). Kända begränsningar som följer med: valideringsperioden innehåller
holdout-åren; strategin slår varken buy-and-hold eller SMA i valideringen
(godkänd på den riskjusterade vägen); samma familj som två andra
Challengers i Shadow; dagens Shadow mäter signalkvalitet utan kostnader
(S4 är inte byggt), och kontraktsraden är inte frusen än (S4). Varje
Shadow-dag på Kraken-priser räknas (beslut 2 ovan).

### S3. Validering som inte går att spela (L)

- **Försöksräknare:** tabell `research_trials` (datafamilj = symbol,
  tidsram, period, venue, market_type, side). Varje körning ökar räknaren för
  sin idéfamilj och globalt. Deflated Sharpe och PBO (CPCV) blir grind:
  tröskeln stiger med antalet försök. Max 3 generationer per idé.
- **Holdout får en roll:** holdouten körs en gång per idéfamilj, spärren
  ligger i databasen (inte i JSON-kön), och en strategi som faller på
  holdouten är ute. Den kan avvisa, aldrig godkänna.
- Fritt `add --start/--end` i orkestratorn vägras utanför profilerna, eller
  kräver `--operator-approved` och loggas som en försöksrad.
- **Realism:** fill på nästa candles open (eller close + halv spread per venue),
  `vwap` från samma källa i research och PAPER (eller `vwap_20` bort ur
  genomet), orderboks-imbalance antingen i båda eller i ingen, candle-hash i
  checkpoint-fingerprintet, spread-modell per venue.
- **Kostnader i kod, bara OKX:** OKX Spot och OKX Futures (maker/taker,
  slippage, funding-modell), verifierade från kontot. Kraken-candlar är
  data, aldrig en kostnadskälla. Ingen fallback.
- **Rullande forward-block:** valideringsslutet (i dag fast 2026-07-01) flyttas
  fram ett kvartal i taget, bara via migration. Varje nytt kvartal blir ett
  forward-block som ingen AI, ingen discovery och inget lärande har sett.
- **Klart när:** en syntetisk serie med känd nolledge inte passerar grinden
  efter 50 försök, och en strategi med usel holdout aldrig når Challenger.

### S4. Framåtriktad bevisning i PAPER (det som tar månader) (L)

- **Shadow blir ett riktigt PAPER-konto:** egna fills via samma
  `execute_paper_order`, samma Risk Guard, kostnader, funding, egen
  equity-serie i S1-tabellen. Inte "signalkvalitet".
  **Status 2026-10-28, steg A byggt:** varje Shadow-körning håller ett
  virtuellt PAPER-konto per sida (Risk Guard med riskklasser, ATR-plan och
  trail, `execute_paper_order`, PAPER:s avgift och slippage) med egna
  append-only-steg och fyllningar (migration 120,
  `PAPER_SHADOW_LEDGER_ENABLED`, `docs/architecture.md`, "PAPER Shadow
  ledger"). I produktionen sedan 2026-10-28 14:54Z (migration 120
  applicerad), flaggan på sedan 15:55:20Z.
  **Steg B byggt 2026-10-28** (ägarens siffror, avsnitt 8 punkt 5):
  kontraktet (migration 121) och grinden bakom
  `PAPER_SHADOW_LEDGER_GATE_ENABLED` (`docs/architecture.md`, "Strategy
  contract and the Shadow ledger gate"). **Steg C byggt 2026-10-28:**
  provtiden i PAPER mot samma kontrakt bakom
  `PAPER_STRATEGY_PROBATION_ENABLED` ("PAPER probation against the strategy
  contract"): efter 90 dagar på en version fälls en strategi vars löpande
  90 dagar förlorat mer än valideringens sämsta fönster eller handlat under
  70 % av kontraktet, och agenten får nästa validerade strategi.
  **I drift sedan 2026-10-28 17:18Z** (båda flaggorna, ägarens ja). Kvar: raderna i S1-tabellens
  hashkedja, funding (först för futures), steg B (grinden nedan, ägarens
  siffror) och steg C (kontraktet).
- **Minimikrav i tid och antal, i kod:** minst 90 kalenderdagar, minst N trades
  per symbol (förslag 30), minst två regimer, och ett bootstrap-test (95 %)
  som visar att Challenger slår både Champion och benchmark netto. Inte
  "delta > 0".
- **Kontraktet:** när en strategi valideras fryses dess förväntan (avkastning,
  DD, trades/månad). Efter aktivering gäller 90 dagars probation med
  `PAPER_CHAMPION_HEALTH_HALT_ENABLED` och
  `PAPER_AUTOMATIC_ROLLBACK_ENABLED` på: levererar den under en i förväg satt
  gräns mot kontraktet, rullas den tillbaka automatiskt. Rollback-målet är den
  senaste validerade versionen, aldrig en seedad agent.
- **Ingen manuell genväg:** `operator`-Challenger ersätter inte Evidence
  Policy; operatören kan bara avvisa eller pausa, aldrig korta tiden.
- **Klart när:** en simulerad försämring upptäcks och rullas tillbaka utan
  ingripande, och en Challenger inte kan bli PENDING före dag 90.

### S5. Slut kedjan en gång, på riktigt (M + 90 + 90 dagars väntan; klockan startar vecka 1, se avsnitt 7)

- Loop B:s flaggor är redan på i produktion (inventory #115), men inget har
  gått hela vägen. Första uppgiften är därför diagnos: varför har spåren
  inte gett en enda Challenger (alla tre är `manual`), med Advisor- och
  learning-loggarna som underlag. Därefter, efter ägarbeslut,
  `PAPER_CHAMPION_EXECUTION_ENABLED` för **en** lineage.
- Följ en kandidat hela vägen: PAPER-fynd → en parameterhypotes → historiskt
  test med försöksräknare → Challenger → 90 dagar Shadow → PENDING → ägarens
  aktivering → 90 dagar probation → dom i S1-måttet.
- Dokumentera varje steg med tidsstämpel, version och siffror i masterplanen.
- **Ägarbeslut 2026-10-27, "bygg kedjan helt självgående":** systemet ska
  självt skapa nya strategier, validera dem och ha dem förberedda att ersätta
  en strategi som misslyckats i PAPER (riskklassernas `failed_in_paper`,
  S2). Byggt i den PR:en: autopilotens steg 0 (avvisa teslösa förslag efter
  7 dagar) och steg 5 (köa full validering när båda standardsymbolerna
  passerat) samt paper-shadow-arbetarens systembeslut som befordrar en
  validerad kandidat till Challenger
  (`AUTONOMOUS_CHALLENGER_PROMOTION_ENABLED`, `docs/architecture.md`,
  "The chain without clicks") och, i nästa PR, den automatiska ersättningen:
  en agent som riskklasserna pausat får nästa validerade strategi genom
  operatörstilldelningens väg och oförändrade avvisningar, rangordnad efter
  bevis (PROMOTED > avslutad Shadow > Challenger > validerad), återupptas och
  startar i LOW; finns ingen väntar den (`agent_strategy_replacements`,
  `PAPER_AUTONOMOUS_REPLACEMENT_ENABLED`, migration 119,
  `docs/architecture.md`, "Autonomous replacement"). **I drift sedan
  2026-10-27 21:07:59Z** (båda flaggorna, ägarens beslut); första
  Challengern som systemet befordrat själv är #371 (Multi-factor A 4h,
  1.9 x 4h ATR trail) 21:08:00Z, i PAPER Shadow sedan 21:08:01Z. Kvar hos en
  person: PENDING → ACTIVE-aktiveringen (rättad 2026-10-28: en första
  Champion tar över seedens agent, `docs/architecture.md`, "Första Champion
  utan validerad baslinje"), `PAPER_CHAMPION_EXECUTION_ENABLED`,
  `.env` och LIVE.
- **Klart när:** masterplanens fas 3-kriterium är uppfyllt med belägg: en hel
  cykel utan manuella mellansteg utöver ägarens aktivering, och
  `improvement_score_v1` visar skillnaden mot baslinjen över minst 90 dagar
  (positiv eller negativ; även ett negativt utfall som rullades tillbaka är
  ett lyckat test av systemet).

### S6. Kunskapsåterföring på riktigt (M, parallellt med S5:s väntan)

- Knowledge Bank får `venue`, `market_type`, `side` i scope-nyckeln och ett
  holdout- och forward-block-filter i **projektionerna**, inte bara i läsarna.
- En gemensam sök-ledger över alla spår (Advisor, Strategy Lab, Learning,
  Agent #1, historical discovery) med budget per 24 h och 30 dagar och
  dedup på `logic_fingerprint`. Samma hypotes testas inte två gånger utan
  ny evidens.
- Döda kanaler kopplas in med evidens eller tas bort: confidence calibration,
  experience recall, learning decision layer, strategy recommendations.
- **Klart när:** en ny kandidat kan spåras till de kunskapsposter som
  påverkade den, och en upprepad hypotes vägras med hänvisning till den
  tidigare.

### S7. Futures LONG/SHORT i research på riktigt (L, ägarbeslut)

- Flerårig OKX-historik (trade, mark, index, funding) importeras med
  `--long-range-approved`; blockkedja 1–4 + holdout + forward-block byggs för
  OKX Futures på samma sätt som Kraken.
- `research_rule_spec` och Strategy Lab får `venue`, `market_type`, `side`;
  SHORT är en egen sida med egen bevisbörda; tvåsidiga strategier kräver
  positivt netto per sida (som i dag).
- Kraken-proxyn för SHORT (`funding_model = not_modelled`) får bara ge
  idéer, aldrig evidens (som i dag), och märks så i Knowledge Bank.
- **Läget 2026-10-28:** OKX:s historik räcker inte till en flerårig kedja.
  Perparnas trade- och mark-candles finns från 2026-04-01, och funding
  lämnas bara ut cirka 3 månader bakåt (äldre funding kan inte hämtas i
  efterhand); bara indexpriset går tillbaka till 2018. Ägaren valde
  alternativ A: testa SHORT på perparnas cirka 7 månader, där fönstren före
  den första fundingraden körs utan funding och märks så
  (`--funding-gaps not-modelled`, utforskande, lagras aldrig; se
  `docs/multi-venue-inventory.md`, "Futures-validering (P8c2)"). Ger det
  inget bra resultat blir det alternativ C: vänta tills den löpande
  insamlingen ger lång nog fundinghistorik. **Utfall samma kväll:** ingen
  SHORT- eller tvåsidig strategi såg lovande ut (de flesta 0–7 affärer på
  5,5 månader; den enda som klarade grinden, `bearish-trend v5-4h` på BTC,
  gav −1,45 % och +0,22 % i fönstren med publicerad funding och förlorade
  på ETH). S7 vilar därför enligt alternativ C.
- Resultat i `futures_research_validations` får samma försöksräknare och
  samma holdout-regel som spot.
- **Klart när:** en SHORT-kandidat kan gå från Strategy Lab → Test-Robot →
  Challenger-gate på OKX-historik utan att en Kraken-siffra någonsin ingår.

### S8. Futures PAPER-exekvering med lärande (L, ägarbeslut per steg)

- Beslutsproducent i colonyn för agenter med behörighet: samma
  `evaluate_agent_signal` → futures-engine via `ExecutionContext`, egna
  `agent_decisions`/`trades`-rader med `market_type = FUTURES` och `side`.
- Futures-workern startas (P10) först som Shadow (S4-kravet: 90 dagar, egna
  fills, funding, likvidation) innan någon agent får en behörighet.
- Learning, Knowledge Bank, Advisor och S1-mätningen läser futures-raderna
  separat per sida.
- Allt bakom befintliga flaggor och `agent_trading_permissions`; leverage ≤ 3;
  inga tak höjs. Ingen futures-Champion automatiskt (ägarbeslut 2026-10-22).
- **Klart när:** en futures-agent har en egen oföränderlig equity-kurva mot
  sin benchmark (sell&hold för SHORT), och Risk Guard, funding och
  likvidation är verifierade i drift under watchdog.

### S9. Dynamiskt indikatorval (masterplanens fas 2) (L)

- Först nu. Byggs som en kandidatgenerator inuti S3-ramen: regime-taggade
  featureset per symbol, tidsram, venue, market_type och sida; en ändring per
  generation; korrelerade indikatorer slås ihop; samma försöksräknare och
  grind.
- Jämförs alltid mot den fasta baslinjen och mot "samma strategi utan
  indikatorn". En indikator som inte ger mätbar nytta tas bort.
- **Klart när:** masterplanens fas 2-kriterium: automatiskt val slår
  baslinjen på forward-block eller avvisas med dokumenterad orsak.

### S10. Övervakning och självkorrigering (masterplanens fas 6) (M)

- Drift-detektor mot kontraktet (S4) per strategiversion; skiljer tekniskt
  fel (data, worker, färskhet) från marknad via Advisor-diagnoserna.
- Teknisk avvikelse → issue-ledger; marknadsavvikelse → forskningskö.
  Kodfix kräver alltid separat godkännande (Capability Center-regeln).
- Åldersgräns på Quant-snapshots och färskhetskrav på exits (hål 12).
- **Klart när:** en simulerad försämring och ett simulerat datafel ger två
  olika, korrekta åtgärder utan att någon gräns kringgås.

### S11. Löpande drift (varje kvartal)

- Nytt forward-block läggs till via migration; ingen AI har sett det.
- Evidensrevision: varje aktiv strategiversion omprövas mot sitt kontrakt på
  det nya blocket. Underkänd → probation.
- AI-kostnad rapporteras per spår, separat från trading-PnL.
- Masterplanen uppdateras med belägg.

---

## 7. Tidslinje: snabbspår (första kandidat i Shadow vecka 1)

Klockan som tar tid är dagarna i PAPER på data som inte fanns när strategin
frystes. Den klockan kan starta vecka 1, och allt annat (S2–S4) byggs medan
den går. Det fungerar därför att Shadow redan finns och redan har en
Challenger (trend-following-1d v3, i Shadow sedan 2026-10-20), och därför att
S1 sparar rådata (fills, equity per dag), inte färdiga omdömen. S4:s grind
räknas sedan i efterhand över den sparade rådatan.

**Vecka 1 – starta klockan**

- S1-lite: tabellen `agent_equity_snapshots` (append-only, trigger, hash-kedja)
  och benchmark-raderna. Bara det. Dashboard-kurvan kan vänta.
- Välj första kandidat. **Ägarens val 2026-10-27: alternativ C.** De tre alternativen var:
  - A. Challengern som redan ligger i Shadow (ingen ny kod, klockan går redan).
  - B. En av de tre validerade operatörsstrategierna (Ellen #4, Selma #1,
    Rut #3) som Challenger mot en fryst baslinje.
  - C. En ny kandidat från Test-Robot-kön (en validerad strategi som ännu inte
    fått Challenger-status; promoteras av `CHALLENGER_APPROVER_EMAILS`).
- Frys kandidatens kontrakt (förväntad avkastning, DD, trades/månad från
  valideringen) i en rad i databasen. Dag 0 = den dagen.
- Med alternativ C blir vecka 1-PR:en konkret: (1) lista de `validated`
  strategierna utan Challenger ur kön (`GET /v1/research/strategies`,
  Strategy Lab "Vägen till Challenger"); (2) ägaren väljer en som passerat
  på både BTC/USD och ETH/USD; (3) promotion till Challenger på den vanliga
  vägen (`CHALLENGER_APPROVER_EMAILS`, evidensfingerprint); (4) Shadow
  startar automatiskt (`PAPER_SHADOW_ENABLED` är på); (5) kontraktsraden och
  S1-tabellen skrivs samma dag. Ingen ny genväg: samma Challenger-väg som i
  dag, bara med klockan och mätningen på plats från dag 0.
- Rätta de fyra dokumentmotsägelserna (S0) i samma PR.

**Vecka 2–3 – stäng sidodörrarna (S2)** medan klockan går. Kandidaten i
Shadow påverkas inte av lifecycle-mutationen, så den behöver inte vänta.

**Vecka 3–6 – S3** (försöksräknare, holdout som avvisar, realistiska fills).
Gäller nya kandidater framåt; den första kandidatens historiska evidens
märks som "validerad före S3" och får inte väga tyngre än Shadow-tiden.

**Vecka 4–8 – S4** (Shadow som PAPER-konto, 90-dagarskrav, bootstrap-test,
kontrakt med auto-rollback). Grinden körs i efterhand över snapshots från
dag 0. Om kandidaten gick in via alternativ A räknas Shadow-fills från dag 0
i S1-tabellen, inte de gamla "signalkvalitets"-observationerna.

| När | Händelse | Vad ägaren ser |
| --- | --- | --- |
| Vecka 1 | S0b OKX-candlearkiv (**i drift 2026-10-27**) + S1-lite (**i drift 2026-10-27**) + första kandidat i Shadow (**#364, dag 0 = 2026-10-27**) | OKX-historiken växer; equity-kurva börjar; kontraktet fryst |
| Vecka 2–3 | S2 | Inga sidodörrar; strategiversion på alla agenter; OKX-avgifter |
| Vecka 3–6 | S2c | Börsbyte till OKX i tre steg (Shadow-candlar → en agent → alla); Kraken bara candle-import |
| Vecka 3–8 | S3, S4 | Grind och kontrakt på plats; räknas över dag 0 och framåt |
| Dag 90 (≈ månad 3) | Shadow-dom | PENDING eller avvisad, med bootstrap-test mot Champion och benchmark |
| Månad 3 | Ägarens aktivering, probation startar | Kandidaten handlar; auto-rollback på |
| Dag 180 (≈ månad 6) | Första beviset | `improvement_score_v1` över 90 dagars probation |
| Månad 3–6 parallellt | S6, S7 | Knowledge Bank per venue/sida; OKX-historik och futures-blockkedja |
| Månad 6–9 | S8 | Futures Shadow, sedan behörighet |
| Månad 6+ | S9, S10 | Indikatorval och självkorrigering ovanpå bevisad kedja |

Vill ägaren ha beviset tidigare är det bara dagarna som kan kortas: med
60 dagar Shadow och 60 dagar probation kommer första beviset runt månad 4.
Under 60 dagar per fas avråder jag; då räcker en enda stark marknadsvecka för
att godkänna brus. Siffran är ägarens beslut (avsnitt 8, punkt 5).

**Vad snabbspåret kostar:** den första kandidatens historiska validering
gjordes före försöksräknaren och holdout-regeln (S3). Därför är dess
Shadow- och probationtid det enda som räknas, och den får inte bli
Champion-baslinje för senare kandidater förrän den klarat båda.

---

## 8. Beslut som bara ägaren kan ta

0. **Beslutat 2026-10-27:** bara OKX-avgifter i hela systemet; Kraken är
   candle-källa (avsnitt 6b). Kvar att göra: verifiera OKX Spot-avgiften från
   kontot.
00. **Beslutat 2026-10-27:** WebSocket och API i PAPER och LIVE byter från
   Kraken till OKX (avsnitt 6c); kontovalutan är USDC i hela systemet;
   första kandidatens klocka räknar Kraken-dagarna; OKX-candlar arkiveras
   löpande från vecka 1 (S0b). Kvar att besluta: `--long-range-approved`
   för arkivets första hämtning.
1. Flytta masterplanens fas 2 efter fas 5 (avsnitt 3, punkt 1).
2. Riskklasser i kod i stället för riskparametrar i genomet (S2).
3. Värden för kolonins dagliga förlust- och exponeringstak (S2).
4. Vilken validerad strategiversion som är Champion-baslinje (S2).
5. Minimidagar och minsta antal trades i Shadow och probation (S4).
   **Beslutat 2026-10-28:** 90 dagar; affärerna mäts mot strategins eget
   kontrakt (minst 70 % av den förväntade takten, aldrig färre än 10), och
   bootstraptestet (95 %) görs på dagliga resultat mot köp-och-behåll och
   en validerad Champion. Ursprungsförslaget "30 per symbol" var inte
   nåbart för långsamma trendstrategier (cirka 4 affärer per kvartal och
   symbol) och ersattes före bygget.
6. Första lineage för S5 och aktivering av `PAPER_CHAMPION_EXECUTION_ENABLED`.
7. Flerårig OKX-import och futures-blockkedja (S7).
8. Start av futures-workern som Shadow och första behörighet (S8).

---

## 9. Verifiering av nuläget (2026-10-27)

Alla tre punkterna är nu verifierade på VPS:en med skrivskyddade
`inventory`-körningar: run 40498462599 (#114, 11:45Z) och, efter att ägaren
installerat om entrypointen, run 40508700638 (#115, 13:03Z, `main` `75337b2b`).
Detaljer: `docs/multi-venue-inventory.md`, "Verifierad driftbild 2026-10-27
13:03Z".

| Punkt | Resultat |
| --- | --- |
| Agent #1:s flaggor efter ägarbeslutet 2026-10-25 | Alla tre `AGENT1_*` är `false`; G0 aktiv, G1 `failed:1`. |
| Lärande-flaggor | Nästan alla är **på**: `LEARNING_AUTO_*` (fyra spår), `RESEARCH_AUTO_PARAMETER_EVOLUTION_ENABLED`, `RESEARCH_AUTO_CHALLENGER_ENABLED`, alla `ADVISOR_*`, `STRATEGY_LAB_DISCOVERY_ENABLED`, `STRATEGY_LAB_AUTOPILOT_ENABLED`, `PAPER_AUTOMATIC_ROLLBACK_ENABLED`, `PAPER_CHAMPION_HEALTH_HALT_ENABLED`, `PAPER_EXPERIMENT_RUNTIME_ENABLED`, `CAPABILITY_REPAIR_AGENT_ENABLED`. Av: `PAPER_CHAMPION_EXECUTION_ENABLED`. Kolonins tak = 0 (av). |
| Promotion Gate-beslut om Challengerna i Shadow | Två beslut, båda `DEFERRED insufficient_actionable_signals`; inga `PROMOTED` eller `REJECTED`; inga aktiveringar. Tre Challengers i Shadow, alla skapade manuellt. |

**Vad det betyder för planen:** självförbättringen är inte avstängd, den är
påslagen och producerar ingenting som når handel. Det gör S5 till en
diagnos av en körande kedja snarare än en aktivering, och det gör hål 1–3
akuta: en påslagen evolution mot en tur-seedad baslinje, med kolonins tak
avstängda och `PAPER_EXPERIMENT_RUNTIME_ENABLED` på (storleksöverlägg i
PAPER, hål 8).

---

## 10. Referenser till koden (för den som vill kontrollera)

Alla sökvägar under `backend/app/`.

- Genome och beslut: `services/agent_strategy.py:43-176, 861-1282`,
  `services/strategy_registry.py:32-92`, `workers/colony.py:1513-2397`.
- Lifecycle och mutation: `services/lifecycle.py:49-137`,
  `services/lifecycle_v2.py:14-35`, `services/strategy_parameter_registry.py:121-131`.
- Champion-seed och Shadow: `services/paper_shadow.py:388-535, 989-1040`,
  `workers/paper_shadow.py:296-392`.
- Promotion Gate: `services/promotion_gate.py:18-69, 160-165, 366-370, 543-566`.
- Validering: `services/research_validation.py:404-470, 620-888`,
  `services/walk_forward.py:95-168`, `services/research_test_profiles.py:109-126`,
  `services/research_validation_batches.py:402-460, 631, 721-749`.
- Holdout-luckor: `scripts/run_research_orchestrator.py:1578-1616`,
  `services/full_candidate_validation.py:3-10`, `services/research_hub_queue.py:48, 475-568`.
- Försök och selection bias: `services/selection_bias.py:21-31, 73`.
- Backtest-realism: `services/backtest.py:1470-1520, 2085-2603`,
  `services/paper.py:17-27`, `services/postgres_repositories.py:985-996`,
  `services/research_validation_checkpoint.py:79-212`.
- PAPER-fills och ledger: `services/execution.py:103-175`, `services/risk.py:564-828`,
  `services/postgres_repositories.py:3138-3185, 3792-4420`.
- Learning-kedjan: `workers/learning.py:140-470, 725`,
  `services/autonomous_strategy_evolution.py:62-100, 1169`,
  `services/autonomous_challenger_bridge.py:381-600`, `workers/research_runner.py:30-74`.
- Knowledge Bank: `services/knowledge_normalization.py:8-22`,
  `services/strategy_lab_knowledge.py:43-46`, `services/hypothesis_combination_policy.py`.
- Futures: `services/futures_paper_engine.py`, `services/futures_risk_guard.py:133-252, 423-774`,
  `services/futures_backtest.py:1-31`, `workers/futures_paper.py:139`,
  `services/trading_permissions.py:23`, `config.py:1778-1810`.
- AI-roller: `ai/catalog.py:38-150`, `services/intelligence.py:84-431`,
  `services/ai_contamination_probe.py`.
