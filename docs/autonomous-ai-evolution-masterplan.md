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

## 4. Indikatorer att utvärdera

RSI(7/9/10/12/14), MACD(12/26/9), EMA(20/50/200), ADX(14), +DI/-DI(14), ATR(14), Bollinger(20,2), VWAP(20), Momentum(10), Volume Ratio(20), Choppiness(14), volatilitet(20) och SMA-benchmark. Marknadsstruktur, stöd/motstånd och divergens utvärderas separat.

**Valprincip:** Välj inte flest indikatorer. Välj en liten, robust uppsättning med kompletterande information, där varje extra indikator måste visa mätbar nytta. RSI-perioder per tidsram och 80/20-gränser är hypoteser att verifiera, inte universella sanningar.

## 5. Faser och acceptanskriterier

### Fas 1 – Kodbaserad nuläges- och gap-analys
- [ ] Inventera kod, konfiguration, databasschema och körningskedja per komponent.
  - Pågående kodinventering 2026-10-26: Quant exponerar RSI(7/9/10/12/14), medan Autonomous Trader RSI-score läser `rsi_14` (`backend/app/services/autonomous_trader.py`). Verifiera vilka perioder som verkligen används i varje agent, och skilj forskningsfunktioner från aktiv runtime.
  - `backend/app/services/agent_strategy_research.py` innehåller forskningsprofiler för fem seed-lineages; dessa profiler bevisar inte aktiv runtime-konfiguration.
  - Agent #1 har valbara indikatorvikter och tidsramar inom ett versionsstyrt genome. Kod och dokumentation måste jämföras med driftstatus innan aktivering påstås.
- [ ] Kartlägg varje agents faktiska indikatorer, vikter, signalvillkor och genome.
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
| 1. Nulägesanalys | Pågår (delgranskning av kod, ej driftverifierad) | Inventera faktiskt aktiva agentindikatorer och lärandekedjan |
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
