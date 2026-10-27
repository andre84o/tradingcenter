# Research Knowledge & Strategy Evolution Plan

Status (2026-10-20): planen är en karta, inte lägesrapport. Stegstatusarna
nedan uppdaterades senast 2026-10-08 och saknar Strategy Advisor fas 3–4,
loss-only-forskningen, Autonomous Strategy Evolution v1 och Lifecycle v1 i
produktion. Aktuellt läge per komponent finns i README:s senaste
"Operational checkpoint" och i `docs/architecture.md` under "Current status".

## Syfte

TradingCenter ska utvecklas från ett system som främst kan:

```text
Research-idé
→ extrahera regler
→ historiskt test
→ PASS / FAIL
```

till ett system som kan:

```text
Research + egna trades + historiska resultat
        ↓
permanent kunskap
        ↓
kombinera gamla och nya lärdomar
        ↓
skapa nya hypoteser
        ↓
bygga eller efterfråga saknade verktyg
        ↓
testa
        ↓
lära av resultatet
        ↓
förbättra agentstrategier
        ↓
Challenger → PAPER Shadow → Champion
        ↓
nya trades och ny kunskap
        ↺
```

Målet är **kumulativ forskning**. En idé som misslyckas i ett test ska inte automatiskt betraktas som värdelös. Resultatet ska sparas som evidens och kunna bli relevant senare tillsammans med ny information.

Systemet ska kunna resonera ungefär som en forskare:

> "Den här regeln fungerade inte ensam. Men tillsammans med två nya observationer finns nu en ny testbar hypotes."

Detta dokument beskriver målarkitekturen och den rekommenderade byggordningen. Befintliga Research/PAPER/LIVE-säkerhetsgränser ska bevaras.

---

## Grundprinciper

### 1. Inget seriöst experiment kastas bort

Både positiva och negativa resultat är kunskap.

Exempel:

- `higher_low + support` fungerade dåligt ensamt;
- sena entries korrelerade med förluster;
- en exit-regel kapade vinnare för tidigt;
- en indikator hjälpte endast i bull-regime;
- en regel fungerade på BTC men inte ETH;
- en hypotes var lovande men hade för litet sample.

Det ska finnas kvar och kunna återanvändas.

### 2. Research får experimentera, inte styra execution direkt

Research får:

- analysera;
- skapa hypoteser;
- bygga research-only verktyg;
- köra historiska tester;
- skapa nya strategi-kandidater.

Research får **inte** automatiskt:

- ändra PAPER-agentens aktiva strategi;
- ändra Risk Guard;
- aktivera Champion;
- enable LIVE;
- köpa externa datatjänster;
- ta bort säkerhetsgränser.

### 3. En förändring åt gången när kausalitet testas

Counterfactual-tester ska normalt ändra en regel eller parameter åt gången.

Det minskar risken för överfitting och gör det möjligt att förstå **varför** resultatet förändrades.

### 4. Alla nya verktyg ska vara reproducerbara

En indikator, feature eller timeframe ska vara:

- deterministisk;
- historiskt reproducerbar;
- no-lookahead;
- versionerad;
- testbar;
- registrerad med provenance.

---

# Steg 1 — Knowledge Bank

## Mål

Skapa en permanent kunskapsbank som samlar lärdomar från:

- Research-video;
- YouTube;
- text;
- bilder;
- historiska backtests;
- walk-forward;
- PAPER trades;
- vinnare/förlorare;
- Failure Diagnosis;
- Counterfactual Research;
- Learning Decision Layer;
- Shadow-resultat.

## Vad som ska sparas

Varje knowledge item bör minst innehålla:

- källa;
- symbol;
- timeframe;
- market regime;
- feature/regler;
- påstående/hypotes;
- positiv, negativ eller otillräcklig evidens;
- sample size;
- resultatmått;
- confidence/evidence quality;
- vilka tester som producerade kunskapen;
- vilken strategy version den hör till;
- om observationen är reproducerad;
- om den är motsagd av annan evidens.

## Exempel

```text
Knowledge:
"Late entry efter utsträckt momentum är kopplat till sämre utfall"

Symboler:
BTC/USD, ETH/USD

Regime:
bull / high volatility

Evidence:
association_only

Status:
needs_counterfactual_test
```

## Viktig regel

`REJECTED` betyder:

> Den testade strategiversionen klarade inte kraven.

Det får **inte** betyda:

> All information som ingick i strategin är värdelös.

---

# Steg 2 — Capability Registry

## Mål

TradingCenter ska veta exakt vilka verktyg systemet redan har.

Capability Registry ska beskriva:

### Indicators

Exempel:

- RSI;
- MACD;
- ATR;
- VWAP;
- momentum;
- volatility;
- Supertrend om den senare byggs.

### Market structure

Exempel:

- support;
- resistance;
- confirmed pivots;
- higher high;
- higher low;
- lower high;
- lower low;
- range position;
- regime.

### Timeframes

Exempel:

- 1m;
- 5m;
- 15m;
- 60m;
- 4h;
- 1d;
- syntetiserbara timeframes som 30m eller 3h.

### Data sources

Exempel:

- OHLCV;
- Kraken realtime quote;
- order book;
- news/event context;
- macro context;
- framtida funding-rate-data.

### Execution/research features

Exempel:

- stop-loss;
- take-profit;
- max-hold;
- resistance-room gate;
- entry overlays;
- stateful/history features.

## Varför

När Research säger:

> "Använd 3H Supertrend och funding rate"

ska systemet kunna svara maskinellt:

```text
3H timeframe:
available_via_resample

Supertrend:
missing_but_auto_buildable

Funding rate history:
missing_external_data
```

---

# Steg 3 — Capability Gap Detector

## Mål

Varje ny research-hypotes ska automatiskt jämföras med Capability Registry.

Systemet ska identifiera:

- saknad indikator;
- saknad timeframe;
- saknad feature;
- saknad historik;
- saknad extern datakälla;
- tvetydig definition;
- feature som inte kan göras no-lookahead;
- feature som kräver state/history som runtime ännu inte kan leverera.

## Resultat

Ett strukturerat `CapabilityGap`-objekt bör exempelvis innehålla:

```text
concept
required_by_hypothesis
status
reason
auto_buildable
requires_external_data
requires_operator_approval
requires_paper_change
recommended_next_action
```

---

# Steg 4 — Auto-Build / Approval Gate

## Mål

Systemet ska kunna skilja mellan sådant det får bygga själv i Research och sådant André måste godkänna.

## Auto-buildable

Systemet kan senare tillåtas skapa en research-only implementation när:

- matematiska definitionen är tydlig;
- inputdata redan finns;
- implementationen kan vara deterministisk;
- historisk beräkning kan göras utan future leakage;
- inga PAPER/LIVE-regler ändras;
- kostnaden är rimlig.

Exempel:

- Supertrend med exakt period/multiplier;
- EMA/SMA-variant;
- ny price-action feature;
- 3H candle resampling från befintlig lägre timeframe;
- ny deterministisk kombination av redan registrerade features.

## Kräver godkännande

Systemet ska stanna och begära beslut om:

- ny betald API-tjänst krävs;
- extern datakälla krävs;
- definitionen är tvetydig;
- research-källan använder ett subjektivt koncept utan reproducerbar definition;
- PAPER/LIVE måste ändras;
- Risk Guard måste ändras;
- mycket dyr compute krävs;
- säkerhetsgräns måste ändras.

## Exempel

```text
CAPABILITY GAP

Hypotes kräver:
- 3H candles
- Supertrend 10/3
- historical funding rate

3H:
AUTO-BUILDABLE

Supertrend 10/3:
AUTO-BUILDABLE

Funding rate history:
EXTERNAL DATA REQUIRED

Action:
Operator approval required before external data integration.
```

---

# Steg 5 — Research Knowledge Normalization

## Mål

Kunskap från helt olika källor ska bli jämförbar.

En video kan säga:

> "Köp higher low vid support."

Ett PAPER-resultat kan säga:

> "Vinnande trades hade oftare stark support."

Failure Diagnosis kan säga:

> "Förlustgruppen hade mindre room-to-resistance."

Dessa ska kunna representeras i ett gemensamt format.

## Normaliserad kunskap bör kunna beskriva

- feature;
- direction;
- threshold/range;
- timeframe;
- symbol scope;
- regime scope;
- entry/exit/risk dimension;
- evidence type;
- effect direction;
- confidence;
- provenance.

Detta gör det möjligt att kombinera mänsklig research med systemets egen trade-erfarenhet.

---

# Steg 6 — Hypothesis Synthesis

## Mål

Systemet ska kunna skapa nya testbara hypoteser genom att kombinera kompatibla knowledge items.

## Exempel

Tidigare kunskap:

```text
A: higher low + support verkar lovande
B: tight resistance room är dåligt
C: late entries är ofta förlorare
D: positivt kort momentum förbättrar vinnare
```

Ny hypotes:

```text
BUY only when:

market_structure = uptrend
AND higher_low = true
AND support_distance <= X
AND resistance_room >= Y
AND short_momentum > Z
AND late_entry = false
```

## Syntesregler

Systemet ska inte kombinera allt med allt.

Kombinationer ska kräva:

- logisk kompatibilitet;
- datatillgänglighet;
- tillräcklig evidence quality;
- tydlig provenance;
- begränsad komplexitet;
- definierad testplan.

Systemet ska prioritera enklare hypoteser före stora regelmonster.

---

# Steg 7 — Agent Strategy Evolution

## Mål

Research/Learning ska kunna skapa förbättrade versioner av befintliga agentstrategier.

Exempel:

```text
momentum-day v1
       ↓
+ support gate
+ resistance-room filter
+ late-entry filter
       ↓
momentum-day v2 candidate
```

## Viktigt

Den aktiva parent-strategin ändras aldrig direkt.

I stället:

```text
parent strategy
      ↓
immutable candidate version
      ↓
historical validation
      ↓
Challenger
      ↓
Shadow
      ↓
eventuell Champion
```

## Evolution kan använda

- research-derived rules;
- post-trade learning;
- counterfactual evidence;
- bounded genome parameters;
- entry overlays;
- exit hypotheses;
- regime-specific evidence.

---

# Steg 8 — Historical Research Loop

## Mål

Varje ny strategi/hypotes ska testas mot historisk marknad innan den får gå vidare.

Flöde:

```text
Candidate
   ↓
logical consistency
   ↓
feature/history availability
   ↓
historical preflight
   ↓
purged walk-forward
   ↓
BTC + ETH
   ↓
regime analysis
   ↓
benchmarks
   ↓
eligibility
```

## Vid misslyckande

Systemet ska inte stanna vid:

```text
REJECTED
```

utan gå vidare till:

```text
REJECTED
   ↓
Failure Diagnosis
   ↓
nya knowledge items
   ↓
nya counterfactual hypotheses
   ↓
Knowledge Bank
```

---

# Steg 9 — Counterfactual Learning

## Mål

Systemet ska försöka förstå **varför** en strategi eller trade förlorade.

Exempel:

- Vad händer om den här entryn blockeras?
- Vad händer om entry kräver mer room-to-resistance?
- Vad händer om stop-loss flyttas?
- Vad händer om exit väntar längre?
- Vad händer om strategin endast körs i ett visst regime?

## Princip

Ett dåligt resultat ska generera en konkret fråga, inte bara en etikett.

```text
Trade lost
   ↓
why?
   ↓
candidate cause
   ↓
single-rule counterfactual
   ↓
better / same / worse
   ↓
new evidence
```

---

# Steg 10 — Challenger → PAPER Shadow

## Mål

Strategier som klarar historisk validering ska testas på ny, riktig marknadsdata utan execution authority.

PAPER Shadow ska:

- ge Champion och Challenger samma marknadsinformation;
- jämföra signalerna;
- samla framåtriktad evidens;
- mäta signal quality;
- mäta disagreement;
- mäta ekonomisk/strategisk kvalitet enligt Promotion Gate;
- aldrig placera orders.

Detta skyddar mot strategier som bara såg bra ut historiskt.

---

# Steg 11 — Champion Promotion

## Mål

En ny strategi får endast bli Champion efter tillräcklig evidens.

Promotion ska fortsatt kräva:

- historisk kvalitet;
- walk-forward consistency;
- drawdown-kontroll;
- benchmark evidence;
- regime evidence;
- Evidence Policy;
- PAPER Shadow forward evidence;
- Promotion Gate.

Promotion betyder fortfarande inte automatiskt PAPER execution.

Aktivering ska fortsatt vara separat och explicit.

---

# Steg 12 — Continuous Learning Loop

## Mål

Systemet ska fortsätta lära även efter att en Champion finns.

```text
Champion / agents
      ↓
PAPER trades
      ↓
trade episodes
      ↓
MFE / MAE
entry / exit snapshots
post-exit movement
regime
feature values
      ↓
Learning / Failure Diagnosis
      ↓
Knowledge Bank
      ↓
Hypothesis Synthesis
      ↓
new candidate
      ↺
```

Systemet blir då en kontinuerlig forskningsloop i stället för en engångspipeline.

---

# Steg 13 — Research Memory Re-evaluation

## Mål

Gamla misslyckade idéer ska kunna återbesökas när ny kunskap kommer.

## Exempel

För sex månader sedan:

```text
higher_low + support
→ not beneficial alone
```

Senare lär systemet:

```text
tight resistance room
→ strong negative evidence

late entry
→ strong negative evidence
```

Systemet ska då kunna skapa:

```text
higher_low + support
+ minimum resistance room
+ late-entry exclusion
```

utan att ändra det gamla testresultatet.

Det gamla resultatet ska förbli immutable provenance. Den nya kombinationen är en ny hypotes.

---

# Steg 14 — Safety & Authority

## Research authority

Research får:

- läsa kunskap;
- skapa hypoteser;
- skapa research-only features;
- skapa research-only strategy candidates;
- köra backtests;
- köra walk-forward;
- skapa diagnostic evidence.

## Research får inte

- aktivera PAPER-strategi direkt;
- ändra Risk Guard;
- ändra PAPER execution;
- slå på LIVE;
- köpa externa datakällor;
- ignorera no-lookahead;
- ändra historiska resultat;
- förfalska saknad provenance.

## Fail-closed

Om systemet saknar:

- feature semantics;
- history;
- provenance;
- data;
- runtime support;
- entydig definition;

ska det stoppa den delen och registrera ett capability/evidence gap.

Det ska inte gissa.

---

# Capability Decision Matrix

| Situation | Systemets åtgärd |
| --- | --- |
| Indikator finns | Använd registrerad version |
| Indikator saknas men är exakt definierad och data finns | Skapa research-only implementation + tester |
| Ny timeframe kan deterministiskt resamplas | Skapa research-only timeframe support |
| Feature kräver saknad historisk data | Registrera data gap |
| Extern betald API krävs | Begär operator approval |
| Definition är tvetydig | Begär förtydligande / fail closed |
| PAPER/LIVE måste ändras | Begär separat explicit beslut |
| Risk Guard måste ändras | Begär separat explicit beslut |
| Feature riskerar future leakage | Blockera tills no-lookahead kan bevisas |

---

# Knowledge Statuses

Kunskap bör inte reduceras till bara PASS/FAIL.

Föreslagna statusar:

```text
OBSERVED
ASSOCIATION_ONLY
NEEDS_COUNTERFACTUAL
COUNTERFACTUAL_SUPPORTED
COUNTERFACTUAL_NOT_BENEFICIAL
REPLICATED
CONTRADICTED
INSUFFICIENT_EVIDENCE
DATA_QUALITY_BLOCKED
SUPERSEDED
```

En knowledge item kan fortfarande vara värdefull även om den är negativ eller motsagd.

---

# Hypothesis Lifecycle

```text
DRAFT
  ↓
CAPABILITY_CHECK
  ↓
READY_FOR_RESEARCH
  ↓
HISTORICAL_VALIDATION
  ↓
DIAGNOSIS
  ↓
COUNTERFACTUAL
  ↓
EVIDENCE_REVIEW
  ↓
CANDIDATE
  ↓
CHALLENGER
  ↓
PAPER_SHADOW
  ↓
PROMOTION_DECISION
```

En hypotes som misslyckas ska avslutas som ett experiment men dess evidence ska leva vidare i Knowledge Bank.

---

# Exempel: komplett framtida flöde

En video säger:

> "I en uptrend, köp retest av higher low nära support. Använd 3H Supertrend som filter och undvik entry om resistance ligger nära."

## 1. Extraction

Systemet extraherar:

```text
direction = long
market_structure = uptrend
higher_low = true
support proximity required
3H Supertrend bullish required
resistance room required
```

## 2. Capability check

```text
market_structure: available
higher_low: available
support: available
resistance room: available
3H timeframe: missing but buildable
Supertrend: missing but buildable
```

## 3. Auto-build

Research bygger:

- deterministic 3H resampling;
- Supertrend 10/3;
- unit tests;
- no-lookahead tests;
- historical feature generation;
- registry entries.

Inget PAPER-beteende ändras.

## 4. Historical validation

Strategin körs på BTC och ETH med walk-forward.

Resultat:

```text
bull regime: positive
range regime: neutral
bear regime: poor
```

## 5. Learning

Knowledge Bank sparar:

```text
"Strategy appears regime-sensitive"
"Bear-regime entries are harmful"
"Resistance room is beneficial"
```

## 6. Hypothesis synthesis

Ny hypotes:

```text
same strategy
+ block entry in bear regime
```

## 7. Counterfactual

Systemet testar endast bear-regime-filtret.

Om resultatet förbättras och replikerar:

```text
new strategy candidate
→ Challenger
→ PAPER Shadow
```

Detta är den önskade självlärande loopen.

---

# Rekommenderad implementationsordning

## Fas A — Minne och självinsikt

### A1. Knowledge Bank
Permanent strukturerad lagring av positiva, negativa och otillräckliga lärdomar.

**Implementationsstatus: ✅ v1 foundation implementerad; alla idag körbara Knowledge-källor är repo/CI- och VPS-verifierade.** Learning Analysis projector v1.1 projekterar strukturerade feature/outcome-observationer med append-only projector revisions och `SUPERSEDES`-relationer. Historical Validation projector v1, Failure Diagnosis projector v1 och Counterfactual Rule Decision projector v1 är verifierade på VPS inklusive idempotens. PAPER Trade Forward projector v1 är VPS-verifierad inklusive idempotens på riktig `trade_learning_outcomes`-data; den sammanfattar per lineage+symbol och regime utan att duplicera råtrades, och växande snapshots ersätter äldre aggregat via `SUPERSEDES`. **Automatisk PAPER → Knowledge runtime-wiring är ✅ VPS-verifierad.** Full backend-CI på PR #183 passerade **1095 passed, 2 warnings**. På VPS den 2026-10-06 projicerade Learning-workern automatiskt de 7 saknade lineage+symbol-snapshotsen med `paper_knowledge_errors=0` och `paper_knowledge_closed_loop_errors=0`; totalt fanns därefter 8 completed PAPER snapshots och 14 current PAPER Knowledge-items. F5 skapade 18 `SUPPORTS`-relationer och C4 skapade korrekt 0 triggers eftersom ingen ny actionable motsägande evidens fanns. Learning-workern hittar lineage+symbol-snapshots där `trade_learning_outcomes.updated_at` är nyare än senaste completed `paper_trade_snapshot`, återanvänder samma snapshot-projector och skickar den persistade Knowledge-projektionen vidare genom befintlig F5/C4/F4-path. Lookupen är idempotent och retrybar efter tillfälliga projektionsfel; ett Knowledge/F4-fel får inte rulla tillbaka det redan persistade trade outcome. Runtime-wiringen köar inte D4/E-evolution direkt och ger ingen PAPER/Risk Guard/promotion/LIVE-authority. PAPER Shadow Forward projector v1 är implementerad och CI-verifierad men väntar fortsatt på naturlig VPS-evidens eftersom produktionen ännu saknar `challengers`, `paper_shadow_runs` och `paper_shadow_results`. Shadow-projectorn projekterar endast redan persistade, append-only `paper_shadow_results` som deskriptiv Champion-vs-Challenger forward-evidens utan att köra om Shadow eller ge promotion/execution authority.

### A2. Capability Registry
Maskinläsbart register över indicators, features, timeframes, data och runtime capabilities.

**Implementationsstatus: ✅ v1 implementerad och VPS-verifierad.** Migration 049 är applicerad; research-runtime synkade Capability Registry på VPS med append-only snapshot/fingerprint och `execution_authority=false`. Registret bygger vidare på befintliga Research Feature Registry via deklarativa providers för native features, timeframes, historisk coverage, datafält, datakällor/API:er, analys och execution-capabilities. Det sparar provenance, separata definition/availability-fingerprints och append-only globala snapshots. Historical Research 30m registreras korrekt som deterministisk syntes från 15m i stället för att låtsas vara native Quant-runtime. Registry är endast deskriptivt och ger ingen PAPER/LIVE-authority.

### A3. Capability Gap Detector
Automatisk jämförelse mellan ny hypotes och systemets faktiska verktyg.

**Implementationsstatus: ✅ KLAR I KOD OCH VPS-RUNTIME.** Capability Gap Detector/Observation v1 är fullt implementerad ovanpå Capability Registry v1. Migration 050 är applicerad och Gap Detector/reporting har körts mot riktig VPS-data. Requirement Resolver härleder ett strikt Capability IR från typed feature specs och beräknar requirements mot Registry-API:t. Gap Detector separerar `EXTERNAL_GAP` från `INTERNAL_DEFECT`, sparar current projection i befintliga `research_feature_gaps` och append-only historik i `research_capability_gap_events`. Observation mode genererar inga operationalization proposals, bygger inga primitives och ger ingen PAPER/LIVE-authority. Exit-rapportens human-audit-villkor är också implementerat: `observation_phase_complete` kan endast bli true när både de automatiska kriterierna och `human_audit_passed=true` är uppfyllda. Själva 20-item human audit är medvetet en manuell evidens/verifieringsaktivitet och är **inte kvarvarande kod- eller arkitekturarbete**. Ett idempotent historiskt backfill kan klassificera äldre `research_feature_gaps` mot aktuell Registry-fingerprint utan att ändra candidate-status, köra om backtests eller ge execution authority.

**Detta är första byggblocket.**

---

## Fas B — Verktygsbyggande

**Fasstatus: ✅ KLAR. B1–B4 är implementerade, mergade och verifierade.** B1 operationalization-policy, B2 Approval Gate och B3 Feature/Indicator Generator är verifierade i repo/CI och på VPS. B4 Timeframe Synthesis är verifierad i repo, full backend-CI, fokuserad VPS-testsvit (43/43) och aktiv research/runtime efter kontrollerad service-restart. Fas B ger fortfarande ingen direkt PAPER/LIVE- eller Risk Guard-authority.

### B1. Auto-build policy
Definiera exakt vad Research får skapa automatiskt.

**Implementationsstatus: ✅ v1 implementerad och VPS-verifierad som ett deterministiskt operationalization-policy-lager ovanpå A3.** Varje current capability-gap får ett versionerat, append-only policybeslut med `build_disposition`, `next_action`, dependency class, approval class och full provenance tillbaka till A3-observationen/Registry-fingerprint. `AUTO_BUILDABLE` kräver en strukturellt verifierad, auto-implementerbar research-feature spec, inga arbitrary-code vägar och inga saknade beroenden utöver target-feature. Saknade source-parametrar får aldrig uppfinnas utan routas till re-extraction; saknade deterministiska definitioner blockeras; nya primitives och external data kräver operator-spår; interna defekter routas tillbaka till fix-spåret. B1 skapar endast policybeslut: `proposal_generation=false`, `capability_building=false`, ingen strategy/Risk Guard-mutation och ingen PAPER/LIVE-authority. B1 är VPS-verifierad och dess downstream-kedja fortsätter via implementerade B2/B3.

### B2. Approval Gate
Separera auto-build från operator-required förändringar.

**Implementationsstatus: ✅ v1 implementerad och VPS-verifierad som en fail-closed gate ovanpå B1.** Varje current operationalization decision får ett fingerprint-bundet approval-gate-record och append-only event. Endast ett giltigt B1-`AUTO_BUILDABLE`-kontrakt blir `AUTO_APPROVED` och `generator_eligible=true`; B2 bygger fortfarande ingenting själv. `NEEDS_APPROVAL` blir `PENDING_OPERATOR_APPROVAL` och kräver explicit review med exakt request-fingerprint och auditerbar operator-identitet. Ett manuellt godkännande öppnar endast den operator-krävda remediation-åtgärden och sätter **inte** generator eligibility; capabilityn måste därefter passera A3/B1 igen och bli `AUTO_BUILDABLE`. `CANNOT_BUILD` och `INTERNAL_FIX` blockeras, `NO_ACTION` förblir no-op. Gate:n fail-closed om ett B1-beslut oväntat bär downstream authority. Ingen capability byggs i B2 och ingen strategy/Risk Guard/PAPER/LIVE-authority ges. B2 är VPS-verifierad inklusive riktig operator-approval; generator-handoff går endast vidare genom implementerade B3 när `generator_eligible=true`.

### B2.1 Capability remediation

**Implementationsstatus: ✅ KLAR I KOD, CI OCH VPS-RUNTIME.** Migration `061_capability_remediation_events.sql` är applicerad; fokuserad VPS-svit gav **19 passed, 1 skipped**. B2.1 happy path är implementerad end-to-end: en giltig persistad `OPERATOR_APPROVED` request för den allow-listade åtgärden `REVIEW_FEATURE_SPEC` kan hittas av research-workern, fail-closed verifieras, reopen:a en tidigare `rejected` candidate endast när rejection reason är exakt `insufficient_source_evidence`, köa bounded schema re-extraction, tvinga fokuserad provider-extraction och därefter återgå till ordinarie `needs_feature → draft → extract_rules → Feature Builder/A3/B1`-kedja. Repo/integrationstester verifierar även faktisk reopen/requeue, approval-provenance och att samma approval inte kan konsumeras två gånger. En riktig VPS-runtime-körning har dessutom verifierat den blockerade vägen (`processed=1`, `remediation_blocked`, `rejected_candidate_not_remediable`, `execution_authority=false`). Ett framtida naturligt kvalificerat produktionsfall är endast **produktionsevidens/observation**, inte kvarvarande implementation. Approvals för external data, nya primitives eller andra åtgärder blockeras och får inte låtsas vara lösta genom re-extraction. Approval-events `remediation_queued / remediation_blocked / remediation_noop` ger append-only audit; ingen remediation ger direkt B3-generator, candidate, PAPER, Risk Guard eller LIVE-authority.

### B2.2 Capability Center (dashboard, diagnosis and AI repair)
**Implementationsstatus: implementerad i repo 2026-10-21, ej driftsatt/VPS-verifierad.** Kapabilitetscenter visar A3/B1/B2/B2.1/B3-evidensen per kandidat med evidensbaserad status (aldrig "Pågår" utan köat eller leasat jobb), skiljer saknad definition, ofullständigt underlag, registerkoppling och föråldrad metadata från kodfel, genererar en deterministisk prompt och kan efter operatörens "Godkänn AI-fix" köra en avgränsad AI-kodreparation i GitHub Actions som slutar i en utkast-PR (avstängd som standard). B1/B2/B3 är oförändrade och körs fortfarande manuellt. Se `docs/capability-center.md`.

### B3. Feature/Indicator generator
Skapa versionerade research-only implementationer för tydligt definierade concepts.

**Implementationsstatus: ✅ v1 implementerad och VPS-verifierad som en deklarativ research-only generator ovanpå B2 och befintliga Feature Engine v2.** B3 tar endast `AUTO_APPROVED` B2-records med `generator_eligible=true` och exakt `GENERATE_RESEARCH_FEATURE`. Generatorn re-verifierar alltid target-specen med aktuell `verify_feature_spec` i stället för att lita på historiska flags, kräver exakt en saknad target-feature, förbjuder arbitrary code och unresolved `required_context`, och fail-closed på B1/B2-version/authority/fingerprint-mismatch. En godkänd spec blir ett immutable, append-only generation-artifact samt en `verified`, `derived`, research-only entry i befintliga `research_feature_registry`; ingen ny runtime/codegen-motor införs eftersom den befintliga Feature DSL/Feature Engine redan exekverar dessa specs. Persistence låser registry-raden och kräver att dess fingerprint fortfarande matchar den B1 observerade proposed-versionen, så en gammal request inte kan skriva över en nyare spec. B3 muterar inte candidates/strategies, startar inte validation/backtests och ger ingen Risk Guard/PAPER/LIVE-authority. Automatisk closed-loop wiring hör till senare fas F.

### B4. Timeframe synthesis
Stöd för säkra, deterministiska syntetiska timeframes.

**Implementationsstatus: ✅ v1 implementerad och verifierad för Research.** Den tidigare speciallösningen 30m-from-15m är flyttad till en gemensam versionerad synthesis-policy som delas av candidate preflight och den isolerade/shared walk-forward process-runnern. V1 allow-list:ar uttryckligen 30m←15m och roadmapens 3h/180m←60m. Endast kompletta UTC-linjerade closed-candle buckets accepteras; luckor/ofullständiga buckets droppas, syntetiska candles skapas endast i minnet och skrivs aldrig till historical archive. Capability Registry beskriver source timeframe, ratio, synthesis-version och faktisk historical availability. Research rule-schema accepterar 180m, och syntetiska kandidater kan nu använda samma max-3 process-pool workers eftersom båda execution paths använder exakt samma loader/aggregation. Validation-checkpoint fingerprint inkluderar synthesis-version endast när kandidaten faktiskt använder en syntetisk timeframe, så native checkpoints påverkas inte. B4 v1 ger ingen PAPER/LIVE runtime-authority; sådan aktivering måste fortsatt gå via befintliga activation/runtime-kontrakt.

**Verifieringsstatus: ✅ KLAR i repo + CI + VPS + runtime.** PR #159 är mergad. Den fokuserade VPS-sviten passerade 43/43 tester för synthesis, checkpointing, Capability Registry, Research Validation och shared walk-forward runner. Efter verifierad idle research-queue startades `tradingcenter-research.service` och `tradingcenter-research-runner.service` om kontrollerat; båda startade normalt, runnern rapporterade `walk_forward_workers=3`, `restart_recovered=0` och `execution_authority=false`, och Capability Registry synkades utan traceback/errors.

---

## Fas C — Kumulativ intelligens

**Fasstatus: ✅ KLAR I IMPLEMENTATION OCH VPS-VERIFIERING.** C1 Knowledge Normalization och C2 Knowledge Retrieval är VPS-verifierade mot riktig Knowledge Bank-data. C3 Contradiction Detection är VPS-verifierad i både audit- och persist-mode och skrev korrekt 0 relationer när inga direkta contradictions fanns. C4 Re-evaluation Triggers är VPS-verifierad i fail-closed/no-op-läget mot riktig produktionsevidens: retrieval var komplett, 2 relevanta äldre/newer-par utvärderades, båda blockerades som `NEW_EVIDENCE_NOT_ACTIONABLE`, 0 triggers skrevs och all candidate/test/Risk Guard/PAPER/promotion/LIVE-authority förblev false. Den positiva trigger-vägen är täckt av CI/integrationstest men väntar på naturlig actionable produktionsevidens för live VPS-verifiering.

### C1. Knowledge Normalization
Gör video/text/trade/backtest-evidens jämförbar.

**Implementationsstatus: ✅ v1 implementerad, VPS-verifierad och komplett.** Alla knowledge-typer som i dag persisteras av Learning Analysis, Historical Validation, Failure Diagnosis, Counterfactual Rule Decision, PAPER Forward och PAPER Shadow normaliseras deterministiskt till ett gemensamt, read-only Knowledge IR. IR:t separerar feature/rule/strategy-concept från evidence och beskriver direction, operator, threshold/range, canonical timeframe, symbol/regime scope, entry/exit/risk/strategy-dimension, evidence type/state/effect, confidence/sample size och immutable provenance. Historical- och PAPER-evidens för samma lineage får samma strategy-concept key, medan source-specifika claims och provenance förblir oförändrade. Scope-konflikter, okända knowledge-typer och okända evidenssemantiker fail-closed i stället för att normaliseraren gissar. C1 muterar inga knowledge-items och ger ingen candidate/PAPER/promotion/LIVE-authority. C1 är VPS-verifierad och komplett.

### C2. Knowledge Retrieval
Hämta relevanta gamla lärdomar när en ny idé analyseras.

**Implementationsstatus: ✅ v1 implementerad, VPS-verifierad och komplett.** Retrieval använder C1:s normaliserade Knowledge IR och ett read-only, strukturellt prefilter över current/non-superseded Knowledge Bank-items. Kandidater hämtas deterministiskt via persisted subject, symbol, timeframe, regime och lineage; ett separat lineage-index stöder strategy-context utan att ändra Knowledge Bank-semantiken. Ranking skiljer mellan `direct_evidence` för samma normaliserade concept och kompatibel `strategy_context` för samma lineage. Cross-symbol direct evidence behålls så att C3 senare kan upptäcka replikerad eller motsägande evidens i stället för att retrieval gömmer den. Positiv och negativ effect-direction behandlas lika i relevance-score; evidence quality/state/sample size används endast som deterministiska tie-breakers och ingen freshness decay används i v1. Scope-only likhet räcker inte för att kalla två olika feature/rule concepts relevanta. Retrieval fail-closed om candidate-prefiltret når sin bound eller om ett item inte längre kan C1-normaliseras. C2 är read-only och ger ingen candidate/PAPER/promotion/LIVE-authority. C2 är VPS-verifierad och komplett.

### C3. Contradiction detection
Identifiera när två knowledge items motsäger varandra.

**Implementationsstatus: v1 implementerad och VPS-verifierad.** C3 bygger direkt ovanpå C1 Normalization och C2 Retrieval och jämför endast current/non-superseded direct evidence. En `CONTRADICTS`-relation skapas endast när två persistade items har samma normaliserade concept-definition och samma `semantic_fingerprint` (samma regeldefinition, symbol/timeframe/regime, lineage, strategy-version/context) men motsatt actionable `positive/negative` effect-direction. `INSUFFICIENT`, neutral/mixed/unknown direction, olika thresholds och scope-varianter fail-closed som icke-direkta motsägelser i stället för att systemet övergeneraliserar. Relationsfingerprint är order-oberoende och persistence är idempotent/append-only i befintliga `knowledge_relations`; ingen ny migration behövs. VPS-audit kördes mot 83 current Knowledge Items med `SCAN_COMPLETE`, 0 incomplete anchors och 0 faktiska direkta contradictions. Persist-mode verifierades därefter mot samma dataset och skrev korrekt 0 relationer eftersom inga `CONTRADICTS`-fall fanns. C3 skapar inga hypoteser, startar inga tester och ger ingen candidate/Risk Guard/PAPER/promotion/LIVE-authority. C3 är VPS-verifierad och komplett.

### C4. Re-evaluation triggers
Ny evidens ska kunna väcka gamla idéer till liv som nya hypoteser.

**Implementationsstatus: v1 implementerad och VPS-verifierad i fail-closed/no-op-läget.** C4 bygger på C1 Normalization, C2 Retrieval och C3 Contradiction Detection och skapar append-only, idempotenta re-evaluation triggers när en nyare, oberoende knowledge-item gör ett äldre concept värt att pröva igen. V1 triggar konservativt på fyra fall: exakt ny `CONTRADICTS`-evidens; positiv användbar evidens efter tidigare `INSUFFICIENT`; mogen positiv evidens efter en äldre positiv `ASSOCIATION_ONLY`; samt mogen positiv evidens i ny scope/context efter tidigare negativ evidens inom samma explicit lineage. Samma source-evidens, äldre/equal anchor, icke-actionable ny evidens och concept-mismatch blir no-op. Varje trigger fryser anchor/prior IDs, concept fingerprint, reason, priority och ett research-only hypothesis-seed med krav på ny D1 Combination Policy-evaluering. C4 kan audit-köras utan writes eller explicit persistera triggern; exakt contradiction persistence återanvänder C3:s relation identity. VPS-verifieringen körde mot riktig Knowledge Bank-data med komplett retrieval: 62 kandidater skannades, 5 relevanta items matchades och 2 äldre/newer-par utvärderades för `feature:bounce_confirmation_count`. Båda gav `NO_TRIGGER / NEW_EVIDENCE_NOT_ACTIONABLE`, vilket är korrekt eftersom den nyare evidensen fortfarande var `INSUFFICIENT`; 0 triggers och 0 contradiction-relations persisterades och all downstream authority förblev false. Den positiva trigger-vägen är redan täckt av CI/integrationstest och ska verifieras på VPS först när naturlig actionable evidens faktiskt finns, inte genom fabricerad testdata. C4 är därmed implementationellt komplett. Migration `055_knowledge_reevaluation_triggers.sql` är dessutom verifierad på VPS genom att `public.knowledge_reevaluation_triggers` finns och kan resolve:as korrekt. Automatisk new-evidence → synthesis wiring hör fortsatt till F4.

---

## Fas D — Hypothesis Synthesis

**Fasstatus: ✅ KLAR. D1–D4 är implementerade, mergade och verifierade på VPS.** Den sammanhållna verifieringen efter merge körde D1 Combination Policy, D2 Complexity Budget, D3 Hypothesis Ranking och D4 Test Plan Generation tillsammans med angränsande knowledge/E1-tester och slutade med `65 passed`. Fas D kräver därmed inget ytterligare implementationsarbete innan fortsatt Agent Evolution i Fas E.

### D1. Combination policy
Regler för vilka knowledge items som får kombineras.

**Implementationsstatus: ✅ KLAR OCH VERIFIERAD — v1 policy implementerad, mergad och VPS-testad.** Den deterministiska policyn arbetar direkt på persistade Knowledge Bank-items och fail-closed innan någon hypotes, candidate eller test får skapas. Den kräver minst två distinkta claims, godkänd evidence state/quality, komplett immutable provenance och kompatibla symbol/timeframe/regime/lineage/strategy-version scopes. Den blockerar uttryckliga `CONTRADICTS`-relationer, superseded knowledge, motsatta effect-directions för samma subject och icke-actionable rule-signal evidence. Association-only evidence får endast bilda ett research seed och får ingen kausal eller execution authority. Godkänd kombination går endast vidare till D2 `complexity_budget`; candidate creation, automatisk teststart, PAPER, promotion och LIVE förblir explicit förbjudna.

### D2. Complexity budget
Begränsa antalet samtidiga regeländringar.

**Implementationsstatus: ✅ KLAR OCH VERIFIERAD — v1 policy implementerad ovanpå D1, mergad och VPS-testad.** Budgeten återanvänder den befintliga säkerhetsprincipen `one_rule_change_per_test=true` och tillåter därför högst en unik rule-signal-förändring per syntetiserad research-hypotes. Flera oberoende knowledge items får stödja samma rule subject utan att öka change-count, medan strategy/historical/regime-items behandlas som context evidence och inte som egna regeländringar. Kombinationer med flera rule subjects skickas inte vidare som ett regelmonster utan returnerar deterministiskt `SPLIT_REQUIRED` med en single-rule split per subject. D2 rankar inte evidens och skapar inte testplaner; godkänd budget går endast vidare till D3 `hypothesis_ranking`. Candidate creation, automatisk teststart, PAPER, promotion och LIVE förblir förbjudna.

### D3. Hypothesis ranking
Prioritera hypoteser efter evidence quality, novelty, expected information gain och testkostnad.

**Implementationsstatus: ✅ KLAR OCH VERIFIERAD — v1 policy implementerad ovanpå D1+D2, mergad och VPS-testad.** Rankingen accepterar endast D2-beslut med exakt en godkänd rule-change och verifierar D1↔D2-fingerprint-kedjan innan scoring. Varje hypothesis seed får en deterministisk identity-fingerprint baserad på rule subject, effect direction och gemensamt scope. Rankingen är lexikografisk och versionerad i ordningen evidence quality → novelty → expected information gain → test cost → source diversity. Novelty jämförs mot en explicit prior-hypothesis-snapshot; expected information gain är en konservativ proxy baserad på evidence uncertainty och oberoende source-diversity, inte ett kausalt/Bayesianskt påstående. Testkostnad är tills D4 finns en fail-closed scope-breadth-proxy där saknat symbol- eller timeframe-scope behandlas som hög kostnad. D3 väljer endast vilken research-fråga som bör få en testplan; ingen candidate, automatisk teststart, PAPER, promotion eller LIVE-authority ges.

### D4. Test plan generation
Varje hypotes måste ha explicit historiskt test och success criteria.

**Implementationsstatus: ✅ KLAR OCH VERIFIERAD — v1 testplan implementerad ovanpå D1–D3, mergad och VPS-testad.** D4 accepterar endast den eligible rank-1-hypotes som D3 valt och verifierar hela provenance-kedjan tillbaka till D1 Combination Policy och D2 Complexity Budget. Planen fryser explicit symbol/timeframe/regime-scope, per-symbol historical validation protocol, purged walk-forward/embargo, execution/cost assumptions och samma Challenger-gates som `research_validation.py` använder. Testkontraktet är paired mot en framtida immutable parent-baseline och tillåter exakt en rule-change; D4 väljer inte parameter/threshold och ändrar inte exit- eller Risk Guard-logik. Success/failure/inconclusive-regler är explicit strukturerade. Planen får ett deterministiskt fingerprint och är inte exekverbar förrän E1/E2 binder immutable parent + exakt single-rule mutation. Ingen candidate, automatisk teststart, PAPER, promotion eller LIVE-authority ges.

---

## Fas E — Agent Evolution

**Fasstatus: ✅ E1–E5 är implementerade och schema/runtime-verifierade på VPS.** E1–E4 verifierades tillsammans med angränsande D4/research/backtest/walk-forward-kontrakt; E5 Agent Upgrade/Lifecycle och Clone Child strategy provenance är separat CI/VPS-verifierade. Naturlig produktionsevidens för `real Champion promotion → same-agent upgrade → senare reproduction vid 300%` återstår medvetet som observation och ska inte tvingas fram syntetiskt. Den samlade VPS-körningen på `main` commit `918ef13` körde `test_agent_evolution_e2_e4.py`, `test_parent_strategy_selection.py`, `test_hypothesis_test_plan.py`, `test_research_validation.py`, `test_walk_forward_runner_parallel.py` och `test_backtest.py` och slutade med `81 passed` på 23.82 s. Ingen PAPER/LIVE/Risk Guard-authority aktiverades av dessa research-only flöden.

### E1. Parent strategy selection
Välj vilken agent/Champion som hypotesen försöker förbättra.

**Implementationsstatus: ✅ v1 implementerad och VPS-verifierad som ett deterministiskt, fail-closed binding-lager ovanpå D4.** E1 accepterar endast en aktuell, fingerprint-intakt D4-plan i `READY_FOR_PARENT_SELECTION` utan downstream authority. Om D4 redan har explicit `strategy_version`-scope måste den resolve:a till exakt en immutable `strategy_versions`-rad; annars krävs explicit lineage och den senaste append-only Champion-transitionen för den lineagen. E1 verifierar strategy/version ↔ genome-identitet, registrerad strategy type och eventuella explicit deklarerade symbol/timeframe/regime-scope. Den fryser parent strategy-version-ID, immutable parent genome, genome fingerprint, strategy-version-row fingerprint, D4 `plan_fingerprint` och baseline provenance i ett deterministiskt `parent_binding_fingerprint`. E1 muterar inte parent, väljer ingen parameter/threshold, skapar inget child, startar inget historiskt test och ger ingen Risk Guard/PAPER/promotion/LIVE-authority. Godkänd binding går endast vidare till E2 `immutable_child_candidate`.

### E2. Immutable child candidate
Skapa `parent → child` provenance.

**Implementationsstatus: ✅ v1 implementerad och VPS-verifierad som ett deterministiskt, fail-closed child-binding-lager ovanpå D4+E1.** E2 laddar exakt de rule-knowledge-items som D4 frusit, normaliserar dem genom Knowledge Normalization och kräver en explicit exekverbar feature/operator/value-parameterisering; saknat värde, scope-mismatch, unsupported runtime-feature eller motstridiga parametrar blockeras i stället för att systemet gissar. Parent-genomen bevaras exakt oförändrad, även för runtime-typen `weighted_signal_v1`; child-skillnaden representeras i stället av en separat fingerprintad research-only entry-gate-spec som använder den befintliga backtestmotorns `entry_gate`-hook. Därmed ändras endast entry-beteendet under research, inte strategy type, exit-logik, Risk Guard eller parent-genome. E2 startar inget test och skapar ingen Strategy Version/PAPER/LIVE/promotion-authority. Research Child är uttryckligen ett research-artifact, inte en Colony-agent: den har inget agent-ID, inget birth capital/PAPER-account och ingen lifecycle/execution-role. Detta kontrakt är testskyddat separat från Clone Child-provenance.

### E3. Research-only execution
Barnet får endast research authority.

**Implementationsstatus: ✅ v1 implementerad och VPS-verifierad som ett explicit paired execution-contract ovanpå befintliga `execute_walk_forward`.** E3 re-verifierar D4/E1/E2-fingerprint-kedjan, kräver D4:s paired purged walk-forward-design och fryser samma symbol, datum, train/test, purge, embargo, benchmark, cost/execution-protokoll och structure-cache-mode för parent och child. Parent och child kör exakt samma immutable genome; endast child-körningen får den fingerprintade E2 entry-gate-specen. Walk-forward-runnern kompilerar gaten inne i research-workern, laddar även gate-required timeframes och tillåter den endast i `BacktestMode.RESEARCH`. Själva kontraktet startar inget jobb och AI-provider-calls förblir 0. Ingen strategy-, Risk Guard-, PAPER-, promotion- eller LIVE-mutation tillåts.

### E4. Historical comparison
Child jämförs mot parent, benchmarks och andra relevanta baselines.

**Implementationsstatus: ✅ v1 implementerad och VPS-verifierad som en fail-closed paired comparison-policy.** E4 kräver exakt samma walk-forward-window-identiteter mellan parent och child, återanvänder befintliga `research_validation.challenger_eligibility`-gates för minimum windows/trades, positiv mean return, benchmark-delta och max drawdown, och lägger därutöver ett explicit parent-krav: mean child-minus-parent return över de parade fönstren måste vara strikt positiv (>0). Saknat/misaligned historical evidence eller otillräckligt sample blir `INCONCLUSIVE`; full gate + positiv parent-delta blir `SUCCESS`; adekvat sample som missar något krav blir `FAILED_SUCCESS_CRITERIA`. E4 klassificerar endast research-evidens och skapar inte Challenger eller execution authority.

### E5. Agent Upgrade / Lifecycle
En Champion-strategi ska kunna uppgradera samma långlivade agent utan att nollställa dess ekonomiska eller evolutionära historik.

**Implementationsstatus: ✅ implementerad, mergad och VPS-schema/runtime-verifierad.** PR #177 mergades till `main` på commit `1bda768`. En operator-godkänd `PENDING → ACTIVE` Champion-aktivering uppgraderar nu den befintliga incumbent-agenten in-place till exakt immutable `strategy_version.config_snapshot` i stället för att skapa en ny agent eller ett nytt PAPER-konto. Agentens `id`, permanenta `agent_number`, lineage, generation, parent, `born_at`, `birth_capital_usd`, aktuella kapital/PAPER-account, peak equity, lifecycle state/policy, Risk Guard-policy och reproduction history bevaras. Strategy swap kräver att agenten kan resolve:as från immutable Champion/activation provenance, är PAPER-agent, inte execution-halted och helt flat; annars fail-closed. Varje byte sparas append-only i `agent_strategy_assignments`, medan `agents.strategy_version_id` endast är current pointer.

En exakt `ACTIVE` Champion-agent går genom befintlig lifecycle/reproduction och kan reproducera vid oförändrad tröskel `net_equity >= 3.0 × birth_capital`. `DRAINING`, `SUSPENDED` och övriga icke-ACTIVE Champion-states får inte reproducera. Child ärver inte Champion-authority utan föds som vanlig `execution_role=evolution`, så Challenger → Shadow → Promotion → Activation-kedjan kan inte kringgås.

**Clone Child strategy provenance v1 är ✅ repo/CI- och VPS-verifierad.** Full backend-CI på PR #184 passerade **1103 passed, 2 warnings**. Migration `062_clone_child_strategy_provenance.sql` är applicerad på VPS; `reproduction_events`, nullable `agents.strategy_version_id_at_birth`, immutable/append-only triggers och exakt runtime-signatur `clone_paper_agent(uuid,jsonb)` är verifierade. De fem befintliga PAPER-agenterna förblev oförändrade (`generation=0`, `execution_role=evolution`, `lifecycle_state=ACTIVE`, `reproduction_count=0`) och `reproduction_events` var korrekt tom eftersom ingen naturlig reproduction ännu inträffat. Reproduction fortsätter använda samma tvåarguments-`clone_paper_agent(uuid,jsonb)` som Colony redan anropar. Funktionen läser förälderns aktuella `agents.strategy_version_id` direkt i samma låsta transaktion och fryser den som immutable, nullable `strategy_version_id_at_birth` på barnet samt i append-only `reproduction_events`. Barnets current `strategy_version_id` sätts fortsatt till `NULL` och `execution_role='evolution'`, så provenance är inte execution authority. Legacy/evolution-föräldrar utan Strategy Version får `NULL` provenance i stället för fabricerad identitet.

Migration `060_agent_strategy_upgrade_lifecycle.sql` är applicerad på VPS. `agent_strategy_assignments` och activation-bindningarna verifierades efter migrationen, och den gamla unika spärren som hindrade samma agent från flera immutable activation-bindningar är borttagen. Fokuserad VPS-svit gav `10 passed, 5 skipped`; de fem DB-integrationstesterna skippades eftersom produktion inte används som `TEST_DATABASE_URL`. Full backend-CI på slutlig PR-head passerade `1072 passed, 2 warnings`. `tradingcenter-colony.service` och `tradingcenter-paper-shadow.service` är `active`. De fem nuvarande produktionsagenterna låg kvar som `ACTIVE`, `execution_role=evolution`, med oförändrat birth capital/lifecycle och utan påtvingad `strategy_version_id`, vilket verifierar att migrationen inte retroaktivt muterade befintliga agenter. Den återstående produktionsevidensen är naturlig E2E-observation: `real Champion promotion → samma agent strategy upgrade → senare reproduction vid 300%`. Den vägen är CI/integrationstäckt men ska inte tvingas fram med syntetisk produktionsdata.

---

## Fas F — Closed Learning Loop

### F1. Failure → Knowledge
Automatiskt skriva diagnostiska slutsatser tillbaka till Knowledge Bank.

**Implementationsstatus: ✅ closed-loop wiring v1 implementerad och VPS-verifierad.** När historical validation avslutar en candidate som `rejected` och den befintliga Failure Diagnosis v1 kan skapa en completed diagnosis, projiceras samma persistade diagnosis nu automatiskt till Knowledge Bank med den redan verifierade `failure-diagnosis:v1`-adaptern. VPS-verifieringen använde en riktig rejected candidate och completed diagnosis, skapade 10 Knowledge-items och verifierade idempotency genom att andra projektionen återanvände samma projection run med `reused=true`. Wiring använder exakt samma source fingerprint, run-key och idempotenta Knowledge Repository-kontrakt som den manuella backfillen, så en replay skapar inte en parallell kunskapstolkning. Detta gäller både vanliga Research-workern och den isolerade Research Runnern eftersom båda använder samma candidate-validation path. Knowledge-write sker först efter att diagnosen har sparats; ett projektionsfel får aldrig ändra candidate validation eller radera diagnosen utan loggas med den befintliga backfillen som repair path. F1 skapar inga nya hypoteser eller tester och ger ingen Risk Guard/PAPER/promotion/LIVE-authority. Historical diagnoses kan fortsatt backfillas separat.

### F2. Success → Knowledge
Även positiva resultat lagras med scope och begränsningar.

**Implementationsstatus: ✅ closed-loop wiring v1 implementerad och VPS-verifierad.** Den befintliga och redan VPS-verifierade `historical-validation:v1`-adaptern är nu kopplad till den gemensamma walk-forward completion-pathen. VPS-verifieringen använde ett riktigt `completed` research experiment med 24 walk-forward windows, skapade 7 Knowledge-items och verifierade idempotency genom att andra projektionen återanvände samma `projection_run_id` med `reused=true`. När ett persistat research experiment har fått slutstatus `completed` laddas det och dess slutliga persisted windows tillbaka från databasen och projiceras automatiskt till Knowledge Bank med exakt samma source fingerprint, run-key, aggregate/regime-items och idempotenta repository-kontrakt som den manuella historical-validation-backfillen. Därmed lagras både positiva och negativa completed outcomes med symbol/timeframe/regime/lineage/strategy-version scope; F2 skapar ingen selektiv "vinnarbias". Wiring gäller candidate validation, post-trade, profit-protection och replay-flöden som använder samma `execute_walk_forward()` med persisted experiment. Knowledge-projektionen sker först efter att experimentet markerats `completed`; ett projektionsfel får inte ändra experimentresultatet utan loggas med `backfill_knowledge_historical_validation` som repair path. F2 skapar inga hypotheses/candidates eller tester och ger ingen Risk Guard/PAPER/promotion/LIVE-authority.

### F3. Counterfactual → Knowledge
Resultatet från varje single-rule test blir permanent evidence.

**Implementationsstatus: ✅ closed-loop wiring v1 implementerad och VPS-verifierad på persisted decision → Knowledge-kontraktet.** En riktig candidate/decision-projektion på VPS skapade 3 Knowledge-items och idempotency verifierades genom samma `projection_run_id` med `reused=true`. Den naturliga framtida runtime-observationen av ett helt nytt counterfactual-beslut återstår som produktionsevidens, inte som implementationsarbete. Den redan VPS-verifierade Counterfactual Rule Decision-adaptern är kopplad direkt efter den persistade decision-gränsen. Single-rule replay/review/decision körs oförändrat; först skrivs `counterfactual_rule_decision_v1` till den rejected candidate-raden, därefter laddas den persistade candidate/decision tillbaka och projiceras automatiskt till Knowledge Bank. Projectorn är reviderad till `counterfactual-rule-decision:v1.1`: `TESTED_SUPPORTED` och `TESTED_NOT_SUPPORTED` får deterministisk `medium` evidence quality i stället för `unknown`, medan `INSUFFICIENT` förblir insufficient. D1 Combination Policy accepterar nu Counterfactual Rule Decision/Symbol Result som rule-signal evidence när state, quality, scope och provenance passerar samma fail-closed krav som övriga rule-signaler. Runtime och manuell backfill använder samma projection-service. Ett Knowledge/F4-fel får inte rulla tillbaka det persistade counterfactual-beslutet. Ingen counterfactual-recompute, candidate, automatisk teststart eller Risk Guard/PAPER/promotion/LIVE-authority skapas.

### F4. New evidence → new hypotheses
Loopa tillbaka till synthesis.

**Implementationsstatus: ✅ closed-loop synthesis v1 implementerad, VPS-verifierad och runtime-wiring verifierad ovanpå C4 + D1–D3.** VPS-verifieringen kördes på `main` commit `7466a87` mot F4 + C4 + D1–D3 + F2/F3-kontrakten och slutade med `54 passed, 1 skipped` på 1.35 s. `public.knowledge_reevaluation_triggers` verifierades samtidigt finnas på VPS. Efter aktivering på senare `main` (`d4e9b9d`) startade både `tradingcenter-research.service` och `tradingcenter-research-runner.service` rent med `execution_authority=false`. En riktig replay av en befintlig Failure → Knowledge-projection körde `closed_learning_loop` över 10 persistade Knowledge-items utan fel (`closed_learning_loop_error=null`) och stannade korrekt med `trigger_count=0`, `selected_hypothesis_count=0` och `next_stage=stop` eftersom evidensen inte var nyare än tidigare Knowledge. Därefter dry-run-skannades 100 aktuella, icke-superseded Knowledge-items utan persistens; inga var C4-triggerbara. Detta verifierar runtime-wiring, retrieval/scanning och fail-closed/no-op-vägen på riktig VPS-data. Den positiva naturliga vägen `ny evidens → C4 trigger → D1 → D2 → D3 → hypothesis seed` är fortsatt CI/testtäckt men har ännu inte observerats med naturligt kvalificerande produktionsdata; ingen syntetisk produktionsdata skapades för att tvinga fram en trigger. Varje ny Knowledge-projection från F1 Failure, F2 Historical Validation och F3 Counterfactual laddar de faktiskt persistade projection-items och kör C4 Re-evaluation Trigger-scan i persist-mode. F4 syntetiserar endast när C4 faktiskt triggar en omvärdering; en ny Knowledge-rad i sig skapar alltså inte en hypotes. För varje trigger utvärderas den nya anchor-evidensen mot högst de 20 högst rankade C2-partners genom exakt D1 Combination Policy → D2 Complexity Budget → D3 Hypothesis Ranking. D1/D2-blockeringar, ranking, vald hypothesis seed, fingerprints och provenance fryses i samma append-only C4-trigger `basis`. F4 stannar alltid före D4 med `automatic_test_plan_generation=false`: ingen testplan, candidate eller historical execution startas och ingen Risk Guard/PAPER/promotion/LIVE-authority ges. F4-fel får aldrig rulla tillbaka en redan lyckad F1/F2/F3 Knowledge-projection. Hypothesis History/Dedup-Retest v1 återanvänder den kanoniska append-only-historiken i `knowledge_reevaluation_triggers.basis.hypothesis_synthesis` och eventuella `closed_learning_evolution_runs`; ingen separat hypothesis-registry skapas. D3 får den tidigare historiken för novelty, varefter en separat gate klassificerar vald hypotes som `NOVEL`, `VARIANT`, `RETEST_ELIGIBLE` eller `DUPLICATE_NOOP`. Samma hypothesis identity + samma persistade evidence IDs stoppas som no-op, medan samma identity med genuint nya evidence IDs får gå vidare som retest.

### F5. Knowledge Update — relations, consolidation och re-evaluation

**Implementationsstatus: ✅ KLAR OCH VPS-VERIFIERAD — Knowledge Update v1 är mergad och verifierad på riktig produktionsdata.** Knowledge Update v1 återanvänder befintliga C1–C4- och F1–F4-komponenter i stället för att skapa en parallell pipeline. Varje ny Knowledge-projection från F1 Failure, F2 Historical Validation och F3 Counterfactual går genom en gemensam event-driven path där en C2-lookup återanvänds först för deterministisk relation inference och därefter för C4 Re-evaluation. `SUPPORTS`, `REPLICATES` och `REFINES` persisteras append-only och idempotent endast för oberoende, kompatibel och tillräcklig evidens; motsatt riktning lämnas fortsatt till befintlig `CONTRADICTS`-logik.

VPS-verifieringen kördes på merge commit `7ecfece`. De riktade Knowledge Update-testerna slutade med **18 passed, 1 skipped**. En read-only real-data-körning med produktionsgränsen `candidate_limit=500` verifierade komplett C2-retrieval mot aktuell Knowledge Bank (`candidate_count=88`, `blocked_count=0`, `retrieval_complete=true`), komplett relation-scan och komplett C4-scan. För det verifierade ankaret hittades 5 giltiga relationer: 1 `REFINES`, 1 `REPLICATES` och 3 `SUPPORTS`, utan C4-trigger och med all execution/promotion-authority `false`.

Första riktiga daily consolidation behandlade **100 current Knowledge-items** och persisterade **37 nya relationer**: 6 `REFINES`, 7 `REPLICATES` och 24 `SUPPORTS`; `trigger_count=0`. En omedelbar andra daily-körning verifierade checkpoint/watermark genom `item_count=0`, `relation_count=0` och `trigger_count=0`, alltså ingen omprocessning av de gamla 100 posterna. Weekly broad re-evaluation kördes därefter över samma 100 current Knowledge-items och hittade samma 37 relationer, men persisterade **0** nya och återanvände samtliga **37**, vilket verifierar idempotens i production. Daily och weekly systemd-timers är installerade och aktiva på VPS. Migration `058_knowledge_maintenance_runs.sql` används för append-only audit/checkpoints. Jobben är Python/DB-only utan AI-API och ger ingen PAPER/LIVE/Risk Guard/promotion-authority. PAPER Trade Forward använder samma `process_projection_for_closed_learning_loop()` efter en ny eller uppdaterad lineage+symbol-snapshot, så ny forward-PAPER-evidens går genom samma relation/C4/F4-kontrakt utan en separat Knowledge-pipeline.

**Kandidatskanningen (2026-10-25).** Daily-körningen 02:30 CEST föll med `KnowledgeMaintenanceError: relation inference retrieval was incomplete`: banken hade vuxit till 1 559 poster (618 nya på ett dygn, mest Research Hub-resultat) och relevanssökningen (`subject_key` ELLER symbol ELLER tidsram ELLER regim ELLER lineage) gav över 500 träffar för en BTC/USD-post, så den enda sidan på `DAILY_CANDIDATE_LIMIT = 500` kapades och körningen stoppade med flit. Rättning: `retrieve_relevant_knowledge` läser kandidaterna i keyset-sidor om 500 (`RETRIEVAL_PAGE_SIZE`, `find_retrieval_candidates(before_created_at, before_id)`, nyaste först) upp till `candidate_limit`, och skanningen räknas som avkapad bara när fler poster än gränsen faktiskt finns (en extra rad bevisar det); en sida som upprepar en redan sedd post räknas som ofullständig (fail closed). Gränserna är nu `DAILY_CANDIDATE_LIMIT = 10000` och `WEEKLY_CANDIDATE_LIMIT = 20000`. Retrievalversionen är oförändrad: en komplett skanning ger samma kandidater som förut. Tjänsterna fästs vid en release med `deploy/setup-knowledge-maintenance.sh <sha>` (tidigare körde de från app-checkouten). **Driftsatt 2026-10-25** (PR #469, `f75a2cc7`): båda fästa; en manuell daglig körning 13:08:51–13:13:14Z gick igenom (686 poster, 1 628 relationer varav 207 nya, 1 359 triggers varav 358 nya, all authority `false`).

**Closed Learning Evolution runtime v1: ✅ repo/CI- och VPS-verifierad.** PR #178 är mergad; full backend-CI passerade **1080 passed, 2 warnings**. Migration `059_closed_learning_evolution_runs.sql` är applicerad på VPS och fokuserad runtime-svit gav **31 passed**. `tradingcenter-research.service` och `tradingcenter-research-runner.service` var aktiva, runnern rapporterade `processed=0` och `execution_authority=false`, och inga aktiva/stale leases fanns. Den naturliga positiva C4-trigger → D4/E1–E4-körningen har ännu inte uppstått i produktion och ska inte fabriceras. En ny, icke-reused F1/F2/F3-projektion eller färdig E4 comparison-projektion vars persistade F4-trigger har en vald D3-hypotes köas idempotent i `closed_learning_evolution_runs`; backfill/replay får inte automatiskt starta tung evolution. Den isolerade research-runnern behandlar evolution endast när vanlig candidate-validation är tom och återanvänder befintliga D4/E1/E2/E3/E4-kontrakt: D4 fryser testplanen, E1 binder immutable parent, E2 binder exakt single-rule research-child, E3 kör paired historical research med gemensam walk-forward-motor och E4 klassificerar child mot parent + benchmarks. Parent/child-experimenten persisteras separat men deras vanliga F2-projektion skjuts upp så att endast den färdiga parade E4-jämförelsen skrivs tillbaka som Knowledge och kan trigga nästa F4-varv. Kedjan skapar ingen Strategy Version/Challenger och har fortsatt `PAPER=false`, `Risk Guard=false`, `promotion=false`, `LIVE=false`.


---

## Tvärgående hardening — Controlled PAPER Experiments, Decision Provenance & Market Intel Snapshots

De här tre kontrakten ligger **bredvid** F/G-kedjan. De får förbättra experimentkvalitet, provenance och point-in-time input, men får inte skapa en ny väg till Challenger, Champion eller execution.

### PAPER Experiment Framework v1

**Implementationsstatus: 🟡 repo- och CI-verifierad på draft PR #217; VPS-verifiering återstår. Full backend-CI passerade 1265 tests, 2 warnings, och PostgreSQL 17 applicerade hela migrationskedjan 001–069 från tom databas.**

Implementerat i feature-branchen:

- immutable `paper_experiments` med definition fingerprint;
- frusna viktade Control/Treatment-varianter;
- deterministisk stabil assignment från experiment-ID + frusen salt + permanent agent-UUID;
- DB-guard som kräver att assignment-varianten faktiskt finns i experimentdefinitionen;
- composite FK som binder varje exposure till exakt experiment, agent, assignment och variant;
- append-only lifecycle events, assignments och decision exposures;
- Colony loggar exposure först **efter** normal persisted `agent_decisions`;
- outcome-mått återanvänder befintlig `trade_learning_outcomes`: win/loss, net return, economic PnL efter entry-AI-kostnad, MFE/MAE, fees och slippage;
- protected read-only API + dashboard-panel;
- explicit `execution_authority=false`, `paper_mutation_authority=false`, `risk_guard_mutation_authority=false`, `promotion_authority=false`, `live_execution_authority=false`.

V1 assignment/exposure-kontraktet muterar fortfarande inte PAPER direkt. Den separata versionerade runtime-policyn `paper-experiment-runtime-sizing-v1` kan däremot, efter explicit operatorbeslut via `PAPER_EXPERIMENT_RUNTIME_ENABLED=true`, applicera endast bounded `entry_cash_pct` (5–10 %) på en ephemeral Risk Guard-genome-view för evolution-agenter. Stored genome, signal, Strategy Version, Champion identity och Risk Guard-regler ändras inte. Overlapping/unsupported runtime-parametrar fail-closed och exposures skrivs endast för assignments vars treatment faktiskt applicerades.

### Decision Provenance v1

**Implementationsstatus: 🟡 repo- och CI-verifierad på draft PR #217; VPS-verifiering återstår. Full backend-CI passerade 1265 tests, 2 warnings.**

Read-modelen länkar endast sådant databasen faktiskt kan bevisa:

~~~text
Learning Analysis / Knowledge provenance
        -> immutable Strategy Version
        -> PAPER decision

runtime Intelligence outputs
        -> PAPER decision
        -> Risk Guard
        -> PAPER fill
        -> trade_learning_outcome
~~~

Dessutom visas eventuell controlled-experiment exposure på decisionen.

Semantisk säkerhetsregel: Knowledge som ligger bakom en Strategy Version betyder **strategy provenance**. Det är inte automatiskt bevis för att samma Knowledge-item skickades till DeepSeek, Claude eller OpenAI vid runtime. `knowledge_runtime_consumption_proven` förblir därför false tills systemet har en separat explicit persisted runtime-länk.

### Market Intelligence Snapshot Contract v1

**Implementationsstatus: 🟡 repo- och CI-verifierad på draft PR #217; VPS-verifiering återstår. Runtime-läget är fortsatt default-off. Full backend-CI passerade 1265 tests, 2 warnings.**

Implementerat:

- immutable `market_intelligence_snapshots`;
- `observed_at`, `available_at`, symbol-scope, source manifest och deterministic snapshot fingerprint;
- befintliga Market Event Feed- och point-in-time FRED-klienter återanvänds av en separat worker;
- protected read-only latest-snapshot API + dashboard-kort;
- `MARKET_INTEL_SNAPSHOT_ENABLED=false` som default;
- när snapshot mode är ON läser Intelligence senaste fresh persisted snapshot i stället för att hämta Market Event/FRED under Intelligence-körningen;
- saknad/stale required snapshot får inte trigga en dold direct-provider fallback;
- snapshoten har ingen execution/PAPER/Risk Guard/promotion/LIVE-authority.

Målet är att news/macro-input ska bli lika auditerbar och point-in-time som resten av evidenskedjan i stället för att externa API-svar råkar bli flytande runtime-materia som ingen senare kan rekonstruera.

---

## Fas G — Challenger / Shadow / Champion

**Fasstatus: ✅ huvudkedjan och Automatic Champion Rollback v1 är implementerade, mergade, CI- och VPS-verifierade.** Rollback v1 mergades via PR #173 med trigger-korrigering i PR #175. VPS-verifieringen på `main` gav **19 passed, 2 skipped**; rollback-flaggan var medvetet OFF/`NOT_SET`, dry-run gav `NO_ACTION`, `tradingcenter-paper-shadow.service` var `active`, `automatic_rollback=false` och `execution_authority=false`. Rollback v1 använder den befintliga hårda `execution_halted=true`-signalen från den exakt ACTIVE promoverade Champion-agenten; `execution_halt_reason` sparas som audit/provenance men filtrerar inte triggern. Den återställer föregående immutable Champion i registry och låter befintlig Activation Authority skapa endast PENDING rollback-activation. Rollback till den ursprungliga seeded incumbent stöds med immutable seed-provenance. Featureflaggen är default-off; ingen automatisk ACTIVE/PAPER-authority införs.

Den befintliga säkerhetskedjan återanvänds:

```text
validated candidate
→ Strategy Version
→ Evidence Policy
→ Challenger
→ PAPER Shadow
→ Promotion Gate
→ Champion
→ explicit PAPER Activation
```

Ingen parallell genväg ska byggas.

---

## Fas H — Autonomous Strategy Evolution v1 (PAPER)

**Implementationsstatus: implementerad i repository-kod, default-off i koden. Historiskt: inte aktiverad på VPS. Aktuellt (verifierat 2026-10-27, inventory #115, `docs/multi-venue-inventory.md`): `LEARNING_AUTO_STRATEGY_EVOLUTION_ENABLED`, `RESEARCH_AUTO_PARAMETER_EVOLUTION_ENABLED` och `RESEARCH_AUTO_CHALLENGER_ENABLED` är `true` på VPS:en; ingen Challenger har ännu skapats den vägen (alla tre i registret är `manual`).** Målet är inte att agenterna ska handla mer, utan att TradingCenter själv ska upptäcka en möjlig förbättring, formulera en begränsad hypotes, testa den reproducerbart och bara föra en bevisad förbättring vidare genom den befintliga Challenger/Shadow/Promotion-kedjan. Räcker inte evidensen gör systemet ingenting.

**Root cause till att PAPER-lärandet tidigare stannade:** learning-workern projicerade PAPER-Knowledge med `queue_evolution=False`; Automatic PAPER Learning Analysis var hårdkodad till `candidate_creation_allowed=False` / `historical_validation_allowed=False`; post-trade-sweepen fanns bara som manuell CLI; E4 `SUCCESS` returnerade `challenger_creation=false` utan brygga; Strategy Proposal-bryggan accepterade bara `research_source`-kandidater. Dessutom avvisade `research_experiments.experiment_type`-checken `closed_learning_evolution`, så en riktig E3-körning kunde inte persistera sina experiment (rättat additivt i migration `076`).

Två spår, en arkitektur:

```text
Regel/knowledge-evidens:   Knowledge → C4 → F4 → D4 → E1 → E2 (immutable child) → E3 → E4
Parameter-evidens:         PAPER Learning Analyzer → post_trade candidate
                           → P1 plan → P2 discovery-sweep → P3 urval → P4 holdout
                           → P5 jämförelse → P6 Historical Validation Adapter + Evidence Policy
Gemensamt:                 closed_learning_evolution_runs (evolution_track)
                           → Autonomous Challenger Bridge (låst ordning)
                           → Strategy Version + Challenger (marked_eligible)
                           → PAPER Shadow → Promotion Gate → PENDING
                           → ACTIVE endast med operator_approved=true + no_lookahead_approved=true
```

Bryggans låsta ordning före Challenger: historisk `SUCCESS` → runtime-trogen replay → purged walk-forward → regimanalys → regim-säkerhetsgate (ingen regimgrupp där child är sämre än parent) → konsistens (varje symbol förbättras, challenger-gate, positiv median-fönsteravkastning) → Evidence Policy `EVIDENCE_SUPPORTED` för exakt child-version. `NOT_ENOUGH_EVIDENCE` ger WAITING; allt annat stopp ger BLOCKED. Regelspårets children stoppas i replay-gaten eftersom PAPER-runtime/Shadow inte kan utvärdera en `research_entry_gate_spec`; deras E4-resultat blir fortfarande Knowledge.

Parameterspåret: evidensgolv `autonomous-parameter-evidence-v1` (≥30 utfall, ≥10 vinster/förluster, ≥80 % täckning, |effekt| ≥ 0,30, riktningskonsistens ≥ 0,60, rank-IC-tecken samstämmigt, ≥2 IC-partitioner med ≥0,60 teckenkonsistens) och PAPER-genomet måste vara exakt den frysta seed-parenten. Golven styr bara om forskning får *starta*, aldrig promotion. Auto-forskning v1: `entry_threshold`, `min_confidence`, `weights.quant`, `timeframe_weights.<befintlig nyckel>` och den kategoriska `score_normalization_policy` (`legacy-retained-v1` → `active-contributors-v2`, bara för lineages vars required-kontrakt historisk replay kan uppfylla, i dag `momentum-day`). Registret har sweep-stöd även för `exit_threshold`, `stop_loss_pct`, `take_profit_rr`, `cooldown_minutes`, men utan robust PAPER-evidensriktning stannar de (fail closed). `weights.news/macro/chief` stannar eftersom FAITHFUL replay saknar historisk News/Macro/Chief. **Förbjudet:** `risk_per_trade_pct`, `entry_cash_pct`, `max_position_pct`, `max_drawdown_pct`, Risk Guard-policy, daily-loss, exponering, positionstak, venue-behörigheter och LIVE.

En parameter per child, max fyra children, kanoniska hårda gränser, urval bara på första halvan och bekräftelse mot parent på den orörda andra halvan med samma kostnader, data och protokoll på alla symboler. Experiment-fingerprint bygger enbart på exekveringssemantik, så parent-baselines och identiska children återanvänds i stället för att köra om BTC/ETH-historiken. Idempotens: unik dataset-fingerprint per analys, en kandidat per analys, unik hypotes-identitet per parameter_genome-körning, en körning per kandidat, unika autonomous-fingerprint-index för Strategy Version och Challenger, `DUPLICATE_CHILD_GENOME` för identiska children från olika körningar och högst en Shadow-start per eligible Challenger.

Flaggor (alla `false`): `LEARNING_AUTO_STRATEGY_EVOLUTION_ENABLED`, `RESEARCH_AUTO_PARAMETER_EVOLUTION_ENABLED`, `RESEARCH_AUTO_CHALLENGER_ENABLED`. Seeds, Risk Guard-gränser, PAPER-aktiveringens operatörskrav och LIVE ändras inte.

---

# Definition of Done för hela initiativet

Systemet är inte "klart" bara för att Knowledge Bank-tabeller finns.

Målet är uppnått först när följande E2E fungerar:

1. En ny research-källa innehåller en idé.
2. Systemet extraherar hypotesen.
3. Systemet upptäcker ett saknat verktyg.
4. Ett säkert research-only verktyg byggs eller ett approval request skapas.
5. Hypotesen testas historiskt.
6. Resultatet producerar strukturerad kunskap.
7. Kunskapen sparas permanent.
8. En senare research-källa eller trade-resultat matchas mot den gamla kunskapen.
9. Systemet kombinerar kompatibla pusselbitar till en ny hypotes.
10. En ny immutable agent/strategy candidate skapas.
11. Candidate testas mot parent och benchmarks.
12. Failure skapar ny kunskap eller success går vidare.
13. En tillräckligt stark kandidat kan bli Challenger.
14. PAPER Shadow samlar forward evidence.
15. Promotion Gate avgör om den förtjänar Champion-status.
16. Ingen research-komponent har fått kringgå Risk Guard, PAPER Activation eller LIVE-gränsen.

---

# Slutmål

TradingCenter ska inte bara fråga:

> "Fungerade den här strategin?"

Det ska successivt kunna fråga:

> "Vad lärde vi oss?"

> "Vilken gammal kunskap är relevant nu?"

> "Vad saknar jag för verktyg?"

> "Kan jag bygga verktyget säkert?"

> "Vilka pusselbitar kan kombineras?"

> "Vilken enskild förändring bör testas härnäst?"

> "Blev den nya versionen faktiskt bättre än den gamla?"

Det är skillnaden mellan ett system som bara backtestar idéer och ett system som **bygger en växande forskningskunskap och använder den för kontrollerad strategi-evolution**.
