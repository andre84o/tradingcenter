# Multi-venue-plan: Kraken + OKX, Spot, Futures, LONG/SHORT

Status: **styrande plan, antagen av ägaren 2026-10-22.** Alla som arbetar i
TradingCenter, människor som kodagenter, ska läsa hela dokumentet innan de
börjar koda eller ändra något. Det gäller särskilt marknadsdata, exekvering,
Risk Guard, kapital, futures, agenternas behörigheter, research och
driftsättning.

Commits, faser, migreringsnummer och releaser i dokumentet är
ögonblicksbilder från när planen skrevs, inte verifierad driftstatus.
Kontrollera aktuell `main`, `docs/okx-futures-long-short.md` och VPS:en innan
du drar slutsatser.

Repository: `andre84o/tradingcenter`, huvudbranch `main`. Senast verifierade
main-commit när planen skrevs: `533777a562d23d96dd3e4913ebbed48e0097f20c`.

## Innehåll

1. Mål
2. Venue-integritet: Kraken-priser används aldrig för OKX-order
3. Befintlig arkitektur som bevaras
4. OKX Futures-planen är styrande
5. Datamodell och handelslogik
6. Gemensam marknadsdatamodell
7. Futures LONG/SHORT i PAPER
8. Agenternas handelsbehörigheter
9. Research, backtesting och lärande
10. Agent #1 och autonomt lärande
11. Ansvarsområden för kodagenterna
12. Samarbete och mergeregler
13. VPS-regler
14. Det här får inte göras
15. Etapper
16. Första leverans: inventeringsrapport

Planen har en samordnare (Lead Architect, Technical Coordinator och
Integration Owner) som fördelar arbetet, äger integrationsspecifikationen och
kontrollerar konflikter mellan kodagenternas PR:er. Ingen implementation
påbörjas förrän systemet är inventerat och planen i avsnitt 16 är godkänd av
ägaren.

---

## 1. Mål

TradingCenter utvecklas till ett autonomt multi-venue-system för handel och
forskning med stöd för:

- Kraken Spot, LONG.
- OKX Spot, LONG.
- OKX Futures/X-Perps, LONG.
- OKX Futures/X-Perps, SHORT.
- Oberoende WebSocket-prisflöden från respektive börs.
- Börsspecifika handelsbeslut och orderexekvering.
- Gemensam AI-, research- och lärandeinfrastruktur.
- Separat riskhantering för Spot och Futures.
- Automatisk strategiutveckling och evidensbaserad promotion.
- PAPER Shadow innan någon strategi får utökad handelsbehörighet.
- Kontrollerad och verifierbar driftsättning.

**Ingen LIVE-handel aktiveras.**

Vi vidareutvecklar den befintliga arkitekturen. Inget parallellt
handelssystem byggs.

## 2. Venue-integritet: Kraken-priser används aldrig för OKX-order

Den största risken i en multi-venue-arkitektur är att en agent analyserar
BTC/USD via Kraken och sedan lägger en order på OKX, där pris, spread,
orderbok och handelsvillkor skiljer sig. Det får aldrig ske utan uttrycklig
och korrekt modellering.

### Krav

Varje exekverbart handelsbeslut är kopplat till:

- `venue`
- `market_type`
- `instrument_id`
- `position_side`
- `position_effect`
- datakällans identitet och observationstid
- relevant bid/ask/marknadspris
- version av execution protocol
- riskbedömning
- eventuell order- och fill-proveniens

Ett OKX-beslut använder OKX:s egna marknadsdata för exekverbara prisnivåer och
riskbedömning. En Kraken-signal kan användas som kompletterande
marknadsevidens, aldrig som orderpris på OKX. Saknas ett korrekt OKX-pris nekas
ordern; systemet faller aldrig tillbaka till Kraken.

### Kontroller

1. Datakällans venue matchar orderns venue.
2. Market type matchar.
3. Instrument-ID matchar.
4. Priset är inte för gammalt.
5. Bid/ask är giltiga.
6. Spread och likviditet kontrolleras.
7. Risk Guard använder samma exekveringskontext.
8. Ingen automatisk fallback mellan börser.
9. Spot-priser ersätter aldrig futures-priser.
10. Inkonsekvent eller saknad proveniens avvisas.

Kontrollerna gäller även automatiska strategier, AI-genererade beslut och
återstartade orderflöden.

## 3. Befintlig arkitektur som bevaras

### Kraken

Kraken WebSocket används för TradingCenters befintliga spotmarknadsdata och
PAPER-exekvering. Det behålls. Krakens aktiva exekveringsflöde ändras inte i
onödan, och gemensamma gränssnitt införs bakåtkompatibelt.

### OKX

Moduler i huvudreleasen:

- `backend/app/services/market_data/okx.py`
- `backend/app/services/market_data/okx_futures.py`
- `backend/app/services/market_data/okx_ticker_websocket.py`
- `backend/app/services/market_data/okx_websocket.py`
- `backend/app/services/okx_adapter.py`
- `backend/app/workers/okx_venue_observer.py`

VPS-inställningar verifierade när planen skrevs:

- `OKX_VENUE_OBSERVER_ENABLED=true`
- `OKX_VENUE_OBSERVER_INSTRUMENTS=BTC-USDT,ETH-USDT`
- `OKX_VENUE_OBSERVER_PERSIST_SECONDS=10`

Avgifts-, slippage- och Shadow-inställningar är också konfigurerade.

Releaser när planen skrevs:

| Tjänst | Release |
| --- | --- |
| OKX Observer | `7def6fcdb1c1e8f9bd9eec3f58be73390919561f` |
| Realtime Execution | `b1bca989c04a40d380396437804fd5c6af38072d` |
| Research Runner | `533777a562d23d96dd3e4913ebbed48e0097f20c` |

Tjänsterna kör medvetet olika releaser; anta inte att alla ska ligga på samma
commit. Kontrollera den faktiska driftsituationen.

## 4. OKX Futures-planen är styrande

`docs/okx-futures-long-short.md` är den godkända arkitekturen för OKX EEA
X-Perps och ska läsas i sin helhet. Dokumenterad status när planen skrevs:

| Fas | Innehåll | Dokumenterad status |
| --- | --- | --- |
| A | Arkitektur och beslut | Klar |
| B | Domänmodell, migrationsschema, agentbehörigheter, read-only futures-adapter | Mergad och driftsatt |
| C | Futures PAPER-exekvering, margin, PnL, funding, liquidation, Risk Guard | Implementerad på separat branch (`claude/brave-ritchie-gheoyr`), under granskning |
| D | LONG/SHORT research, backtest, walk-forward och learning | Inte påbörjad |
| E | UI, regressionstester och deployment | Inte påbörjad |

Migration 107 är rapporterad som installerad; migration 108 var inte
installerad.

**Verifiera detta mot aktuell GitHub- och VPS-status innan du beslutar vad som
återstår.** Dokumenterad status är inte verifierad driftstatus. Befintlig kod
och fattade beslut återanvänds.

## 5. Datamodell och handelslogik

Den befintliga domänmodellen behålls:

- `MarketType = SPOT | FUTURES`
- `PositionSide = LONG | SHORT`
- `OrderSide = BUY | SELL`
- `PositionEffect = OPEN | INCREASE | REDUCE | CLOSE`

Orderriktningen härleds från positionens riktning och effekt:

| Position | OPEN / INCREASE | REDUCE / CLOSE |
| --- | --- | --- |
| LONG | BUY | SELL |
| SHORT | SELL | BUY |

`reduce_only` används för REDUCE och CLOSE enligt befintligt kontrakt.

Skyddsregler som gäller:

- Inga SHORT-positioner på Spot.
- Ingen implicit positionsvändning.
- Ingen motstående position öppnas utan att den förra först stängts.
- Ingen reducering större än aktuell position.
- Ingen sammanblandning av marknadstyper.
- Ingen automatisk vändning från LONG till SHORT.
- SHORT representeras aldrig med negativa kontraktskvantiteter.

Symbolmodell:

| Symbol | Betyder |
| --- | --- |
| `BTC/USD` | Kraken Spot |
| `BTC/USDC` | OKX Spot, enligt instrumentmappningen |
| `BTC/USD:XPERP` | intern futures-identitet |
| `ETH/USD:XPERP` | intern futures-identitet |

Verkliga OKX-instrument-ID och kontraktsvillkor hämtas från OKX, aldrig
hårdkodade antaganden.

## 6. Gemensam marknadsdatamodell

Kraken och OKX använder ett gemensamt, tydligt gränssnitt för marknadsdata.
Varje observation identifieras med:

- venue
- market type
- instrument
- datakälla
- observationstid
- mottagningstid
- bid
- ask
- last/mark/index när de finns
- tillgänglig orderboksinformation
- datakvalitet och giltighetsstatus

Befintliga tabeller och observationer behålls där det går. Inventera först:

- Kraken WebSocket-pipeline
- OKX Spot WebSocket-pipeline
- OKX Venue Observer
- OKX Futures marknadsdata
- lagring av realtidsobservationer
- agenternas market snapshots
- exekveringsmotorns prisuppslagning

Inga nya tabeller skapas innan det är kontrollerat att motsvarande funktion
inte redan finns.

### Fail-closed

| Läge | Utfall |
| --- | --- |
| En agent ska handla på OKX och giltig OKX-data saknas | `NO_EXECUTION`, ingen Kraken-fallback |
| Futures mark/index-pris saknas och behövs för risk eller likvidation | `NO_NEW_FUTURES_ENTRY` |

Skyddande stängning av befintliga positioner följer en separat
fail-safe-policy. En position räknas aldrig som stängd bara för att
datakällan är otillgänglig.

## 7. Futures LONG/SHORT i PAPER

Fas C granskas innan något nytt implementeras.

### Positioner

PAPER ska stödja:

- OPEN LONG och OPEN SHORT
- INCREASE, REDUCE och CLOSE
- stängning vid stop-loss och take-profit
- margin och likvidation
- funding där det är relevant och verifierat

### Kapital

Futures använder agentens befintliga PAPER-kapital. Margin reserveras från
samma kapitalbas och räknas aldrig som nytt kapital: har agenten 1 000 USD får
samma 1 000 USD inte både användas för Spot och räknas som fri futures-margin.

```text
available_cash = cash_balance - reserved_margin
```

Övriga reservationer och öppna positioner räknas in enligt systemets faktiska
kontomodell.

### Risk Guard

Futures har egna kontroller för:

- leverage
- margin utilization
- position notional
- liquidation risk
- funding
- spread
- slippage
- tillgänglig likviditet
- gemensam kapitalexponering
- befintliga dagliga och totala förlustgränser

**Befintliga riskgränser höjs inte utan ägarens godkännande.** Den hårda
hävstångsgränsen för futures är 3x enligt Fas B-kontraktet. Det är ett
tekniskt tak, inte en rekommendation att handla med 3x.

Futureshandel startar aldrig automatiskt bara för att stödet finns i koden.

## 8. Agenternas handelsbehörigheter

Behörigheter ligger i det befintliga `agent_trading_permissions`, utanför
agenternas strategigenom.

- AI, learning och strategy evolution ändrar aldrig handelsbehörigheter.
- En agent får aldrig automatiskt futures- eller SHORT-behörighet för att den
  hittat en lovande strategi.
- Befintliga agenter behåller sina nuvarande Spot-behörigheter.
- Futures är avstängt tills det godkänts separat.
- LONG och SHORT på futures kräver var sitt uttryckligt tillstånd.
- Varje tillstånd är versionsstyrt och granskningsbart.
- En behörighet kan återkallas utan att säker stängning av befintliga
  positioner hindras.

## 9. Research, backtesting och lärande

Strategier ska kunna jämföras mellan marknader, men resultaten hålls
separata.

| Marknad | Evidens |
| --- | --- |
| Kraken Spot | befintliga historiska data och exekveringsmodeller |
| OKX Spot | historisk evidens för rätt OKX-instrument och handelsvillkor |
| OKX Futures | riktiga OKX-kontraktsspecifikationer och relevant historisk data |

LONG/SHORT-research tar med:

- riktiga spreads eller konservativa, dokumenterade antaganden
- handelsavgifter
- slippage
- funding när det är tillämpligt
- margin och likvidation
- positionsstorlek
- regimer
- likviditetsbegränsningar
- walk-forward och holdout
- realistisk exekveringssimulering

En strategi som fungerar på Kraken Spot godkänns inte automatiskt på OKX
Futures, och en LONG-strategi antas inte fungera för SHORT.

### Promotionordning

**Replay → Purged Walk-Forward → Regime Safety → PAPER Shadow → Champion**

Futures-strategier blir aldrig automatiskt Champion.

## 10. Agent #1 och autonomt lärande

Agent #1 är `conservative-day`, `autonomous_trader_v1`. Läget när planen
skrevs:

| | |
| --- | --- |
| Aktiv generation | G0 `0264a9f7-5ff3-414c-a81a-2e03e22c237f` |
| Ovaliderad generation | G1 `170cc0a9-d14f-4907-9423-7061aeaff4e3` (`take_profit_rr: 2.4 → 2.2`) |

G1:s validering misslyckades på ett tekniskt fel i bastidsramen, som är
rättat. PR #423 inför begränsade återförsök för vissa tekniska fel före
historisk exekvering. Den gamla G1-körningen startas inte om automatiskt.

Detta behålls:

- G0 aktiv och G1 ovaliderad
- befintliga learning-data
- tidigare erfarenheter och handelshistorik
- daglig budget
- Evidence Policy

Agent #1 raderas inte och hennes lärandehistorik återställs inte. Arbetet med
Agent #1 ändrar inga OKX- eller futures-behörigheter.

## 11. Ansvarsområden för kodagenterna

Arbetet fördelas efter tydliga ägarskapsgränser. **Ingen kodagent ändrar
filer som en annan kodagent äger utan samordnarens uttryckliga godkännande.**

### Agent A: Arkitektur och inventering (skrivskyddad)

Ansvar:

- inventera aktuella versioner på GitHub och VPS
- jämföra befintliga OKX-grenar
- kontrollera status för migrering 107 och 108
- granska befintliga tjänster och beroenden
- kartlägga kedjan från WebSocket till order/fill
- hitta gamla kodvägar och integrationsrisker

Levererar systeminventering, gap-analys, beroendekarta och föreslagen
PR-ordning. **Ingen implementation.**

### Agent B: Marknadsdata och venue-integritet

Ansvar:

- Kraken WebSocket, OKX Spot WebSocket och OKX Futures marknadsdata
- börsspecifik prisidentitet
- kontroller av för gamla priser
- bid/ask-integritet
- instrumentmappning
- normaliserad marknadsdatakontext

Ändrar inte orderbokföring, kapitalberäkning eller Risk Guard utan ett
överenskommet gränssnitt. Levererar ett tydligt venue-kontrakt, nödvändiga
ändringar i dataadaptrarna och tester som visar att ett Kraken-pris inte kan
bli exekveringspris på OKX.

### Agent C: Futures PAPER-exekvering

Ansvar:

- granska och färdigställa befintlig Fas C
- LONG/SHORT-orderlogik
- margin, PnL, funding och likvidation
- futures order/fill och positionsstängning
- idempotens och återstart
- reconciliation

Fortsätter från den befintliga Fas C-grenen efter verifiering, bygger ingen
konkurrerande implementation och aktiverar inte futureshandel.

### Agent D: Risk Guard och kapitalintegritet

Ansvar:

- gemensam kapitalbas för Spot och Futures
- marginreservation
- Risk Guard för futures
- venue-specifika riskkontroller
- exponering över marknader
- skydd mot dubbel kapitalanvändning
- skydd för befintliga Spot-flöden

Samarbetar med Agent C genom dokumenterade kontrakt. Varje delad kapital- eller
riskfunktion har exakt en ägare.

### Agent E: Research och lärande

Ansvar:

- replay för futures LONG/SHORT
- integritet i OKX historiska data
- walk-forward och holdout
- regimvalidering
- PAPER Shadow
- strategijämförelser per venue och instrument
- lärande från LONG/SHORT-positioner
- promotion gate

Ändrar inte handelsbehörigheter och aktiverar inga strategier automatiskt.

### Agent F: UI, observability och driftsättning

Ansvar:

- visa venue, instrument, marknadstyp och LONG/SHORT på handelsbeslut
- visa hur färsk datakällan är
- visa order- och fill-proveniens
- visa margin, leverage och likvidation där det är relevant
- visa status för agenter och research
- förbättra GitHub Actions
- en säker, tjänstespecifik driftsättningsrutin med health checks och
  rollback

Ändrar aldrig handelslogik för att anpassa UI.

## 12. Samarbete och mergeregler

Först tas en **gemensam integrationsspecifikation** fram. Den fastställer:

- datakontrakt och gemensamma gränssnitt
- versionshantering
- ägarskap per fil och modul
- ordning för databasmigreringar
- risk- och säkerhetsinvarianter
- testansvar
- beroenden mellan PR:er
- mergeordning
- ordning för driftsättning på VPS:en

### Parallellt arbete

- Agent A gör inventeringen först.
- Agent B och C implementerar mot samma instrumentkontrakt.
- Agent C och D kommer överens om gränssnittet för kapital och Risk Guard
  innan de arbetar parallellt.
- Agent E börjar beroende implementation först när datakontrakt och
  exekveringssemantik är fastställda.
- Agent F kan förbereda UI och CI mot godkända gränssnitt men hittar aldrig på
  databasfält eller statusvärden.
- Varje agent arbetar i en egen branch och PR.
- Ingen agent mergar sina egna ändringar.
- Samordnaren kontrollerar integrationskonflikter.
- PR:erna är små och begripliga med tydliga beroenden.
- Befintlig kod återanvänds före ny implementation.

### Före merge

Varje PR uppfyller:

1. Relevant CI är grön.
2. Ingen otillåten ändring av PAPER eller LIVE.
3. Ingen automatisk aktivering av futures.
4. Inga höjda riskgränser.
5. Inget pris från fel venue används.
6. Inga regressioner i befintlig Kraken Spot.
7. Migreringar är additiva och har en rollback- eller recovery-plan.
8. Alla beroende PR:er är identifierade.
9. Ägaren har godkänt mergen.

## 13. VPS-regler

VPS:en kör flera projekt. Arbete sker **bara** inom TradingCenters
uttryckligen godkända resurser. Andra projekt läses, ändras, raderas, stoppas
eller driftsätts aldrig.

TradingCenter använder bland annat:

- `/opt/tradingcenter/app`
- `/opt/tradingcenter/releases/`
- `/etc/tradingcenter/.env`
- PostgreSQL-databasen `tradingcenter`
- systemd-tjänsterna `tradingcenter-*`

Listan är ingen generell fullmakt att ändra allt där. Börja alltid med läsning
och verifiering. Inga breda kommandon som påverkar andra projekt, inga
globala `pip install`, inga generella systemuppgraderingar och inga ändringar
i andra systemd-tjänster.

### Driftsättning

- Uppdatera bara tjänster som påverkas av ändringen.
- Kontrollera aktiv release före driftsättning.
- Använd separat release/worktree.
- Säkerhetskopiera berörda systemd-drop-ins.
- Verifiera Python-beroenden.
- Kontrollera migreringar innan de tillämpas.
- Kontrollera om databasen har aktiva positioner eller order.
- Kör relevanta health checks efteråt.
- Ha en tydlig rollback-väg.
- Starta inte flera tjänster samtidigt utan tekniskt skäl.

## 14. Det här får inte göras

- Radera befintliga agenter.
- Radera eller återställa learning-historik.
- Ersätta Kraken med OKX.
- Använda Kraken-priser för OKX-order.
- Låta OKX Spot-priser bli exekveringspriser för futures.
- Aktivera LIVE.
- Aktivera futures eller SHORT för någon agent.
- Höja leverage eller riskgränser.
- Slå ihop Spot- och futures-positioner i samma odifferentierade beräkning.
- Köra om stora historiska backtester utan konkret behov och godkännande.
- Merga kod utan ägarens godkännande.
- Installera migrering 108 utan verifierad plan och godkännande.
- Bygga om Fas C utan att först granska den befintliga implementationen.
- Ändra något i andra VPS-projekt.
- Låta flera agenter skriva i samma filer parallellt.
- Starta om befintlig PAPER-exekvering bara för att uppdatera research eller
  UI.

## 15. Etapper

| Etapp | Innehåll | Villkor |
| --- | --- | --- |
| 0. Inventering och arkitekturfrysning | Aktuell kod, brancher, tjänster, migreringar och funktioner. Leverans: systemkarta och skillnaden mellan det som fungerar och det som återstår. | Ingen implementation. |
| 1. Venue-integritet | Rätt börs, instrument, marknadstyp och pris följer varje handelsbeslut; skydd mot prisblandning först. | Verifierad innan OKX-exekvering aktiveras. |
| 2. Futures PAPER (Fas C) | Granska Fas C-grenen och integrera bara saknade eller felaktiga delar. Verifiera Spot-isolering, margin, PnL, funding, likvidation, Risk Guard och reconciliation. | Efter ägarens godkännande. |
| 3. Futures research (Fas D) | Replay och walk-forward för LONG/SHORT med korrekt OKX-evidens. | Ingen full historisk körning innan infrastruktur och datakvalitet är verifierade. |
| 4. UI och drift (Fas E) | Instrumentidentitet, positioner, risk och lärandestatus; automatiserade installations- och health checks. | |
| 5. PAPER Shadow | Nya OKX-strategier jämförs i isolerad PAPER Shadow med korrekt exekveringsmodell. | Ingen automatisk Champion-promotion. |
| 6. Beslut om agentbehörigheter | Först när tekniska kontroller, riskregler, research och PAPER Shadow är godkända diskuteras om någon agent ska få specifika futures-, LONG- eller SHORT-behörigheter. | Nytt ägarbeslut, ingår aldrig i automatisk driftsättning. |

## 16. Första leverans: inventeringsrapport

Levererad som P0 i `docs/multi-venue-inventory.md` (verifierat nuläge,
ägarens beslut 2026-10-22, växlingsutredning, ägarmatris och
integrationsordning). Den rapporten gäller före statusuppgifterna i det här
dokumentet.

Innan någon kod skrivs tar samordnaren fram en samlad rapport med:

1. **Current State:** vad som faktiskt är byggt, mergat och driftsatt.
2. **Gap Analysis:** vad som saknas för säker Kraken + OKX Spot + Futures
   LONG/SHORT.
3. **Critical Risks:** kodvägar där en Kraken-prisström kan påverka en
   OKX-order.
4. **Agent Ownership Matrix:** vilka kodagenter som äger vilka filer, tabeller
   och gränssnitt.
5. **Dependency Graph:** i vilken ordning arbetet måste göras.
6. **PR Plan:** planerade PR:er, deras syfte och beroenden.
7. **Database Plan:** vilka migreringar som finns, vad som återstår och när de
   tillämpas.
8. **Deployment Plan:** vilka tjänster som uppdateras och hur befintlig
   PAPER-handel inte störs.
9. **Acceptance Criteria:** hur vi bevisar att rätt marknadspris används och
   att LONG/SHORT fungerar säkert.
10. **Do Not Touch:** vilka filer, tjänster och konfigurationer som lämnas
    orörda i respektive etapp.

Varje funktion markeras:

| Märkning | Betyder |
| --- | --- |
| **VERIFIED RUNNING** | verifierad i aktiv VPS-drift |
| **IMPLEMENTED** | finns i kod men är inte driftverifierad |
| **PLANNED** | bara planerad |
| **BLOCKED** | kräver en förutsättning eller ett beslut |
| **UNKNOWN** | kräver ytterligare kontroll |

En gissning blir aldrig ett verifierat faktum. Rapporten avslutas med en
konkret arbetsordning för kodagenterna, och implementationen börjar först
efter ägarens godkännande.

---

**Slutmål:** ett stabilt, självlärande multi-venue TradingCenter som handlar
och forskar på Kraken och OKX utan prisförväxlingar, dubbelräknat kapital,
oavsiktlig futures-aktivering eller konflikter mellan kodagenterna.
