# TradingCenter – Masterplan för Multi-Venue, Spot, Futures, LONG/SHORT och autonom AI

**Status:** Styrande masterplan, ursprungligen antagen av ägaren 2026-10-22.
Kompletterad 2026-10-25 med integrationskrav, säkerhetskontroller och
acceptanskriterier (avsnitt 17–24) och med verifierat nuläge per avsnitt.

**Repository:** `andre84o/tradingcenter`
**Huvudbranch:** `main`
**Main-commit när ursprungsplanen skrevs:** `533777a562d23d96dd3e4913ebbed48e0097f20c` (historisk)
**Main-commit när kompletteringen skrevs:** `445395f7` (2026-10-24)

## Så läses dokumentet: historiskt och aktuellt läge

Dokumentet har två slags uppgifter, och de hålls isär:

- **Plan, principer och regler** gäller tills ägaren beslutar något annat.
- **Statusuppgifter** (commits, migrationsnummer, releaser, faser) är
  ögonblicksbilder. De är märkta antingen **Historiskt (datum)**, när de
  återger läget när en text skrevs, eller **Aktuellt läge (verifierat
  datum)**, när de återger senast verifierade läge.

Det detaljerade, löpande verifierade läget per PR, migration och tjänst står i
`docs/multi-venue-inventory.md`. Vid motstridiga statusuppgifter gäller
inventeringen, och den gäller bara så långt dess belägg räcker.

### Dokumenthierarki

1. `AGENTS.md`: obligatoriska arbets- och säkerhetsregler.
2. `docs/multi-venue-masterplan.md` (det här dokumentet): styrande
   utvecklingsplan.
3. `docs/multi-venue-inventory.md`: verifierad inventering, faktisk
   PR-ordning (P0–P11) och status.
4. `docs/architecture.md`: systemarkitektur.
5. Områdesdokumenten i `docs/`: tekniska kontrakt och driftinstruktioner.
6. `README.md`: översikt och ingång till rätt dokumentation.

Vid motsägelser gäller aktuell verifierad kod och driftstatus för
faktapåståenden, och det inaktuella dokumentet rättas i samma ändring.
Tidigare ägarbeslut ändras aldrig utan ägarens godkännande. P-numren P1–P11
och deras betydelse kommer från inventeringens integrationsordning, och den här
planen följer dem (avsnitt 23).

### Ägarens beslut 2026-10-27 (ännu inte inarbetade i texten nedan)

1. Bara OKX-avgifter i hela systemet; Kraken är enbart candle-källa.
2. WebSocket och API i PAPER och LIVE byter från Kraken till OKX. OKX blir
   den enda exekveringsbörsen. Det ersätter "Befintlig Kraken Spot PAPER
   ska fortsätta fungera" (avsnitt 1), "Ersätta Kraken med OKX" (avsnitt 14)
   och den parallella OKX Spot-kedjan (avsnitt 18). Avsnitt 2
   (venue-integritet) gäller oförändrat, LIVE förblir avstängt.
3. Kontovalutan är USDC i hela systemet; ingen FX i order eller bokföring
   (stänger avsnitt 17:s öppna fråga).
5. Stående: en kodagent mergar sin egen gröna PR och driftsätter den på
   VPS:en när det behövs, och dokumenterar det (`AGENTS.md`, "Owner's
   standing decision 2026-10-27").
4. OKX-candlar arkiveras löpande till P7-tabellerna för att bygga egen
   OKX-historik.

Texten nedan beskriver planen före dessa beslut tills en dokument-PR, godkänd
av ägaren, arbetar in dem. Belägg och konsekvenser:
`docs/multi-venue-inventory.md`, "Ägarens beslut 2026-10-27", och
`docs/self-improving-system-plan.md`, avsnitt 6b–6c.

### Gammal global OKX-cutover och ny multi-venue-arkitektur

- **Gammal global cutover** (`MARKET_DATA_PROVIDER=okx` /
  `OKX_PAPER_CUTOVER_ENABLED`, `docs/okx-cutover-and-ai-trading-pnl.md`): byter
  hela kolonins prisflöde från Kraken till OKX BTC/USDC och ETH/USDC och räknar
  in Krakens USDC/USD-kurs i orderpriset. Den är implementerad, inte aktiv,
  fallerar säkert i USD-PAPER-boken och får inte aktiveras, eftersom den
  strider mot avsnitt 2 och 17.
- **Ny multi-venue-arkitektur** (den här planen): varje beslut bär sin egen
  börs, marknadstyp och instrument (P1, P2). En order prissätts bara med sin
  egen börs data, och växling används bara vid aggregering (avsnitt 17). OKX
  Spot PAPER blir en egen kedja per agent (avsnitt 18), och futures går genom
  Fas C-motorn, som ännu inte har någon anropare.

## Viktig instruktion till samtliga kodagenter

Alla som arbetar i TradingCenter, människor som AI-kodagenter, ska läsa hela
dokumentet innan de börjar implementera eller ändra något.

Det gäller särskilt:

- Marknadsdata och börsintegrationer.
- Orderexekvering.
- Risk Guard och kapital.
- Spot och Futures.
- Agenternas handelsbehörigheter.
- Research, Strategy Lab och Learning.
- Databasmigreringar.
- CI/CD och VPS-driftsättning.

Masterplanen beskriver slutmålet, arkitekturprinciperna, säkerhetskraven och
arbetsordningen. Den ersätter inte behovet av att kontrollera aktuell kod och
verifierad driftstatus.

**Commits, migrationsnummer, tjänsteversioner och tidigare statusuppgifter är
historiska ögonblicksbilder, inte automatiskt verifierat nuläge.**

Kontrollera alltid:

- Aktuell `main`.
- `docs/okx-futures-long-short.md`.
- `docs/multi-venue-inventory.md`.
- Relevanta öppna PR:er.
- VPS:ens faktiskt aktiva tjänster och versioner.
- Installerade databasmigreringar.

Ingen kodagent får tolka ett tidigare dokumenterat statusvärde som bevis för
att en funktion är aktiv i produktion.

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
16. Inventeringsrapport och verifierad status
17. Valutahantering och USDC/USD
18. OKX Spot PAPER-exekvering
19. Gemensamma integrationskontrakt
20. Acceptanskriterier och säkerhetstester
21. Driftsättning, rollback och aktivering
22. Strategy Lab, Advisor, Learning och långsiktig autonomi
23. Samlad PR- och integrationsordning
24. Slutliga principer och målbild

Planen har en samordnare (Lead Architect, Technical Coordinator och
Integration Owner) som fördelar arbetet, äger integrationsspecifikationen och
kontrollerar konflikter mellan kodagenternas PR:er.

---

## 1. Mål

TradingCenter utvecklas till ett autonomt multi-venue-system för handel och
forskning.

### Handelsmarknader

Systemet ska stödja:

- Kraken Spot, LONG.
- OKX Spot, LONG.
- OKX Futures/X-Perps, LONG.
- OKX Futures/X-Perps, SHORT.

### Teknisk infrastruktur

Systemet ska ha:

- Oberoende WebSocket-prisflöden från respektive börs.
- Börsspecifika handelsbeslut.
- Börsspecifik orderexekvering.
- Gemensamma men tydligt separerade marknadsdatakontrakt.
- Gemensam kapitalbas med korrekt exponering.
- Separat riskhantering för Spot och Futures.
- Gemensam AI-, research- och lärandeinfrastruktur.
- Automatisk strategiutveckling.
- Evidensbaserad strategivalidering.
- PAPER Shadow innan utökade handelsbehörigheter.
- Kontrollerad och verifierbar driftsättning.
- Spårbarhet från marknadsobservation till beslut, order, fill och resultat.

### AI och autonomi

TradingCenters AI-agenter ska på sikt kunna:

1. Analysera marknader.
2. Identifiera handelsmöjligheter.
3. Föreslå nya strategier.
4. Bygga testbara strategier.
5. Genomföra historiska tester.
6. Utvärdera risk och lönsamhet.
7. Lära sig av resultat.
8. Föreslå strategiförbättringar.
9. Jämföra strategier mellan marknader.
10. Genomföra PAPER-handel enligt operatörens behörigheter.

**AI får utveckla strategier autonomt, men får aldrig själv utöka sina
handelsbehörigheter eller ändra globala säkerhetsgränser.**

### Grundprinciper

- Ingen LIVE-handel aktiveras.
- Befintlig Kraken Spot PAPER ska fortsätta fungera.
- Ingen fungerande arkitektur ersätts utan dokumenterad anledning.
- Ingen parallell handelsplattform byggs; vi vidareutvecklar den befintliga.
- Befintliga agenter och deras historik bevaras.
- Futureshandel aktiveras endast efter ett separat ägarbeslut.
- PAPER Shadow och produktionslik PAPER-exekvering är skilda lägen och får
  inte blandas ihop.

**Slutmålet är ett självlärande handelssystem som kan arbeta över flera börser
utan att förlora säkerhet, spårbarhet eller kontroll över kapitalet.**

---

## 2. Venue-integritet: Kraken-priser används aldrig för OKX-order

Den största integrationsrisken är att TradingCenter analyserar en marknad via
Kraken och därefter använder fel pris eller marknadsvillkor när en order ska
exekveras på OKX. Det får aldrig ske.

### Krav

Varje exekverbart handelsbeslut ska kunna kopplas till:

- `venue`
- `market_type`
- `instrument_id`
- `position_side`
- `position_effect`
- datakällans identitet
- observationstid
- mottagningstid
- relevant bid/ask eller marknadspris
- execution protocol-version
- riskbedömning
- orderproveniens
- fill-proveniens

En order på OKX använder OKX:s egna exekverbara marknadsdata. En Kraken-signal
får användas som kompletterande analys eller marknadsevidens, men aldrig
direkt som OKX-orderpris. Saknas ett korrekt OKX-pris nekas ordern; systemet
faller aldrig tillbaka till Kraken.

### Kontroller före exekvering

1. Datakällans venue matchar orderns venue.
2. Market type matchar.
3. Instrument-ID matchar.
4. Marknadspriset är tillräckligt färskt.
5. Bid och ask är giltiga.
6. Spread kontrolleras.
7. Likviditet kontrolleras.
8. Risk Guard får samma exekveringskontext.
9. Ingen automatisk fallback mellan börser.
10. Spot-priser ersätter aldrig futures-priser.
11. Inkonsekvent eller saknad proveniens leder till avvisning.
12. Ordern valideras på nytt om relevant marknadsdata förändrats sedan
    beslutet.
13. Ingen order får exekveras efter att dess tillåtna giltighetstid har
    passerat.

Kontrollerna gäller också AI-genererade beslut, automatiska strategier och
återstartade orderflöden.

### Särskild regel för valutavärdering

Extern valutadata, exempelvis en verifierad USDC/USD-kurs, får användas för
omräkning av kapitalvärde. Det är inte samma sak som att använda Kraken som
exekveringspriskälla. De två användningsområdena ska vara tekniskt separerade
(avsnitt 17).

**Exempel:**

- OKX BTC-futures får sitt exekveringspris från OKX.
- Positionens marginal och PnL bokförs i verifierad settlement currency.
- Kontovärdet kan räknas om till USD med en separat godkänd FX-kurs.
- FX-kursen får aldrig ersätta orderpriset.

### Aktuellt läge (verifierat 2026-10-25)

- P1 (`ExecutionContext` och spärren mellan beslut och exekvering för SPOT,
  PR #429) och P2 (börs, marknadstyp, instrument och protokollversion på
  beslut, riskbedömning och order; mottagningstid och källa på observationer;
  `fx_observations`; migration 109, PR #438) är mergade och driftsatta.
- **Känd avvikelse från avsnittets regel:** den globala OKX-omställningen för
  Spot (`OKX_PAPER_CUTOVER_ENABLED`, inte aktiv) normaliserar fortfarande OKX:s
  USDC-priser med Krakens USDC/USD-kurs i orderpriset. Det strider mot regeln
  ovan och mot ägarens beslut 2 (2026-10-22). Vägen får inte aktiveras; den
  ersätts av valutamodellen i avsnitt 17 innan OKX Spot PAPER byggs
  (avsnitt 18).

---

## 3. Befintlig arkitektur som bevaras

### Kraken

Kraken WebSocket används för befintliga Spot-marknadsdata och
PAPER-exekvering. Det behålls. Befintliga Kraken-flöden ändras inte i onödan;
gemensamma gränssnitt införs bakåtkompatibelt.

### OKX

Befintliga moduler som inventeras och återanvänds:

- `backend/app/services/market_data/okx.py`
- `backend/app/services/market_data/okx_futures.py`
- `backend/app/services/market_data/okx_ticker_websocket.py`
- `backend/app/services/market_data/okx_websocket.py`
- `backend/app/services/okx_adapter.py`
- `backend/app/workers/okx_venue_observer.py`

Sedan kompletteringen finns också `market_data/okx_history.py` (OKX-historik,
P7), `futures_paper_*` (Fas C), `paper_capital.py` (gemensamt kapital, P3),
`backtest_fees.py` (P8b) och `futures_backtest.py` (P8c1).

### Historiskt (2026-10-22): VPS-inställningar och releaser

Dokumenterade när ursprungsplanen skrevs:

- `OKX_VENUE_OBSERVER_ENABLED=true`
- `OKX_VENUE_OBSERVER_INSTRUMENTS=BTC-USDT,ETH-USDT`
- `OKX_VENUE_OBSERVER_PERSIST_SECONDS=10`

Avgifts-, slippage- och Shadow-inställningar var också konfigurerade.

| Tjänst | Dokumenterad release 2026-10-22 |
| --- | --- |
| OKX Observer | `7def6fcdb1c1e8f9bd9eec3f58be73390919561f` |
| Realtime Execution | `b1bca989c04a40d380396437804fd5c6af38072d` |
| Research Runner | `533777a562d23d96dd3e4913ebbed48e0097f20c` |

### Aktuellt läge (verifierat 2026-10-25, rapporterat av VPS-sessionen och bekräftat med `inventory` run 40142603807 (#90, 2026-10-24 23:24Z, `INVENTORY_OK`))

- Sedan 2026-10-25 ca 13:01–13:13Z (PR #469, rapporterat av VPS-sessionen,
  inte inventeringsbekräftat än) kör API:t (`deploy-api` körning #97,
  rollback `5a8598bc`), alla aktiva workers (colony, intelligence, learning,
  market-data, market-intel, okx-venue-observer, paper-shadow, quant,
  realtime-execution, research, research-review, research-runner),
  Test-Robot-enheterna och knowledge-daily/-weekly `f75a2cc7` med fästa
  drop-ins; worker-watchdogen följde 13:20Z.
- Futures-workerns enhet är installerad och fäst på `f75a2cc7` men inte
  aktiverad eller startad.
- Vid inventory #90 körde workers och watchdog `c5e6802f`, API:t och
  Test-Robot `445395f7` med `api-verified` = `445395f7`.
- `tradingcenter-knowledge-daily` och `-weekly` är sedan 2026-10-25 fästa
  på `f75a2cc7`; daily-felet samma natt är rättat och en manuell körning
  gick igenom (`docs/multi-venue-inventory.md`, avvikelse 4).
- Flaggor enligt inventeringen: `OKX_VENUE_OBSERVER_ENABLED=true`
  (BTC-USDT, ETH-USDT), `PAPER_FEE_BPS=10`, `PAPER_SLIPPAGE_BPS=5`,
  `PAPER_VENUE_SHADOW_ENABLED=true`, `LIVE_TRADING_ENABLED=false`.
- Varje release är förberedd och låst före aktivering
  (`docs/staged-backend-release.md`). Releaserna `0ca951df` och `e7333766`
  stagades och låstes 2026-10-25 för manuella futures-valideringar men
  aktiverades inte.

Tjänsterna kan avsiktligt köra olika releaser. **Ingen kodagent får anta att
samtliga tjänster måste uppdateras till samma commit.** Kontrollera
tjänsternas faktiska beroenden och vilka komponenter som påverkas av
respektive ändring.

---

## 4. OKX Futures-planen är styrande

`docs/okx-futures-long-short.md` innehåller den godkända futures-arkitekturen
och ska läsas i sin helhet.

### Historiskt (2026-10-22): fasstatus när planen skrevs

| Fas | Innehåll | Status då |
| --- | --- | --- |
| A | Arkitektur och beslut | Klar |
| B | Domänmodell, migrationer, behörigheter, read-only adapter | Mergad och driftsatt |
| C | Futures PAPER, margin, PnL, funding, liquidation, Risk Guard | Implementerad på branch `claude/brave-ritchie-gheoyr`, under granskning |
| D | LONG/SHORT research, backtesting och learning | Inte påbörjad |
| E | UI, regressionstester och deployment | Inte påbörjad |

Då var migration 106 och 107 installerade och migration 108 inte installerad.

### Aktuellt läge (verifierat 2026-10-25)

| Fas | Aktuellt läge |
| --- | --- |
| A | Klar |
| B | Mergad och driftsatt |
| C | Mergad (PR #424, `0f0ec8b7`, 2026-10-22); migration 108 körd 2026-10-24 efter ägarens godkännande. Kompletterad av P3 (gemensamt kapital), P4 (marknadsrisk på ökningar) och P5 (stop-loss/take-profit, migration 110). Driftsatt **utan anropare**: inga futures-order skapas, futures-workern är installerad men inte startad (P10) och futures-exekveringsflaggorna är av (`PAPER_FUTURES_EXECUTION_ENABLED`, `OKX_FUTURES_*` osatta; bekräftat med inventory #90). Futures-avgifterna är satta (maker 0.0002, taker 0.0005, ägarens godkännande). |
| D | Pågår: P6 (marknadstypsfilter), P7 (OKX-historik, migration 111), P8a (börs och marknadstyp på strategier, migration 112), P8b (avgift per börs) och P8c1 (futures-backtestmotor) är mergade och driftsatta. P8c2 (futures-validering, PR #451, `24c9a47c`, med #453 och #454) är mergad; ett manuellt skript, ingen driftsatt tjänst, kört manuellt två gånger 2026-10-25 på en LONG-kandidat (grinden inte godkänd). OKX-historiken (BTC och ETH X-Perps) importerades 2026-10-25 efter ägarens godkännande. Historiskt (2026-10-24): ingen historik importerad, P8c2 inte körd. |
| E | P10 (systemd-enhet, setup-skript, egen flagga `PAPER_FUTURES_WORKER_ENABLED` och watchdog för futures-workern) mergad och driftsatt 2026-10-25; enheten installerad, inte startad. P9 (UI-fält) inte påbörjad. |

Branchen `claude/brave-ritchie-gheoyr` behöver inte längre granskas: Fas C
kom in i `main` med PR #424.

### Migrationer

Installation av en migration kräver:

1. Kodgranskning.
2. Schemakontroll.
3. Bekräftat migrationsberoende.
4. Säkerhetskopiering.
5. Recovery-plan.
6. Ägarens godkännande.

På VPS:en körs en migration bara med `--apply-explicit <fil>
--acknowledge-legacy-ledger`, aldrig `--apply`
(`docs/migration-ledger-legacy.md`). Ingen migration får köras enbart för att
dess fil finns i repositoryt.

### Viktigt

Fas C granskas och färdigställs, den byggs inte om utan anledning. Befintlig
kod och tidigare arkitekturbeslut återanvänds.

Vid konflikt mellan masterplanen och en teknisk detalj i futures-dokumentet
ska samordnaren identifiera konflikten och begära ett uttryckligt beslut innan
motstridig implementation påbörjas.

---

## 5. Datamodell och handelslogik

Den befintliga domänmodellen behålls:

- `MarketType = SPOT | FUTURES`
- `PositionSide = LONG | SHORT`
- `OrderSide = BUY | SELL`
- `PositionEffect = OPEN | INCREASE | REDUCE | CLOSE`

### Orderriktning

| Position | OPEN / INCREASE | REDUCE / CLOSE |
| --- | --- | --- |
| LONG | BUY | SELL |
| SHORT | SELL | BUY |

`reduce_only` används för REDUCE och CLOSE enligt befintligt kontrakt.

### Säkerhetsregler

- Inga SHORT-positioner på Spot.
- Ingen implicit positionsvändning.
- Ingen motstående position öppnas utan att den tidigare först stängts, enligt
  systemets stödda positionsmodell.
- Ingen reducering större än aktuell position.
- Ingen sammanblandning av marknadstyper.
- Ingen automatisk LONG-till-SHORT-vändning.
- SHORT representeras aldrig med negativa kontraktskvantiteter.
- En order får inte ändra positionens sida genom ett bokföringsfel.
- Partial fills måste bokföras korrekt.
- Samtidiga order måste vara transaktionssäkra.
- Ett upprepat exekveringsförsök får inte skapa en dubbel position.

### Symbolmodell

| Symbol | Betydelse |
| --- | --- |
| `BTC/USD` | Kraken Spot inom befintlig mappning |
| `BTC/USDC` | OKX Spot enligt verifierad instrumentmappning |
| `BTC/USD:XPERP` | Intern futures-identitet |
| `ETH/USD:XPERP` | Intern futures-identitet |

Interna symboler är inte bevis för att instrumentet finns tillgängligt för
handel. Faktiska OKX-instrument-ID, kontraktsstorlekar, quote currencies,
settlement currencies och handelsvillkor verifieras genom OKX:s egna data.
Ingen kod får härleda kontraktsvillkor genom att enbart tolka symboltext.

Aktuellt (verifierat 2026-10-22, se `docs/okx-futures-long-short.md`): för det
här kontot säger OKX:s publika instrumentlista att X-Perps avräknas i `USD`,
men kontovyn säger `USDC`. Kontovyn gäller.

---

## 6. Gemensam marknadsdatamodell

Kraken och OKX ska använda ett gemensamt, tydligt definierat
marknadsdatakontrakt (avsnitt 19.1).

Varje observation ska kunna identifieras med:

- Venue.
- Market type.
- Instrument.
- Datakälla.
- Observationstid.
- Mottagningstid.
- Bid.
- Ask.
- Last/mark/index när de finns.
- Orderboksinformation när den behövs.
- Datakvalitet.
- Giltighetsstatus.
- Relevant instrumentmetadata.
- Versionsidentifierare för kontraktet.

### Befintliga flöden att utgå från

- Kraken WebSocket.
- OKX Spot WebSocket.
- OKX Venue Observer.
- OKX Futures market data.
- Lagring av realtidsobservationer.
- Agenternas market snapshots.
- Exekveringsmotorns prisuppslagning.
- Risk Guards pris- och likviditetsunderlag.

Befintliga tabeller återanvänds där det är lämpligt. Inga nya tabeller skapas
innan motsvarande befintlig funktion har kontrollerats.

### Fail-closed

| Situation | Obligatoriskt beteende |
| --- | --- |
| OKX-order saknar giltigt OKX-pris | `NO_EXECUTION` |
| Futures saknar nödvändig aktuell riskdata | `NO_NEW_FUTURES_ENTRY` |
| Datakällans venue matchar inte orderns venue | Avvisa |
| Instrument-ID matchar inte | Avvisa |
| Spot-data försöker användas som futures-exekveringspris | Avvisa |
| Exekveringspris är för gammalt | Avvisa riskökande order |
| Nödvändig valutavärdering saknas | Blockera riskökande operation enligt FX-policyn |

Skyddande avslut av befintliga positioner följer en separat, dokumenterad
fail-safe-policy. En position får aldrig markeras som stängd bara för att
marknadsdata saknas. Ingen exekvering får bokföras med ett påhittat fill-pris.

---

## 7. Futures LONG/SHORT i PAPER

Fas C är granskad och mergad (avsnitt 4). Ny implementation bygger på den.

### Positionsoperationer

PAPER ska stödja:

- OPEN LONG.
- OPEN SHORT.
- INCREASE LONG.
- INCREASE SHORT.
- REDUCE LONG.
- REDUCE SHORT.
- CLOSE LONG.
- CLOSE SHORT.
- Stop-loss.
- Take-profit.
- Margin.
- Funding, där det är relevant och verifierat.
- Likvidation.
- Realiserad och orealiserad PnL.

### Kapital

Futures använder agentens befintliga PAPER-kapital enligt systemets
kontomodell. Margin reserveras från samma kapitalbas och räknas aldrig som nytt
kapital.

**Samma kapital får inte kunna användas samtidigt som fri Spot-köpkraft och
fri futures-marginal.**

En förenklad relation är:

```text
available_cash = cash_balance - reserved_margin
```

Den slutliga beräkningen hanterar dessutom andra kapitalreservationer, öppna
order och positioner enligt den faktiska kontomodellen. Ingen kodagent får
anta att den förenklade formeln ensam beskriver tillgängligt kapital.

Aktuellt (P3, PR #442): en enda funktion för fritt kapital,
`paper_capital.free_cash_usd`, ger kassa − reserverad margin −
insolvensunderskott + min(0, orealiserad futures-PnL). Den används av både
SPOT och FUTURES (`docs/multi-venue-inventory.md`, "Gemensamt kapital och
skydd (P3)").

### Risk Guard

Futures ska ha kontroller för:

- Hävstång.
- Margin utilization.
- Position notional.
- Liquidation risk.
- Funding.
- Spread.
- Slippage.
- Tillgänglig likviditet.
- Gemensam kapitalexponering.
- Dagliga förlustgränser.
- Totala förlustgränser.

**Befintliga riskgränser höjs inte utan ägarens godkännande.** Maximal
futures-hävstång är 3x enligt Fas B-kontraktet. Det är ett tekniskt tak, inte
en rekommendation att använda 3x.

Aktuellt (P4, PR #444, ägarens beslut 2026-10-24): en futures-ökning kräver
spread ≤ 10 bps, planerad slippage ≤ 20 bps, betalande funding ≤ 0,1 % per
period, likvidationspris minst 15 % från mark och en färsk orderbok.
Inställningarna kan bara skärpas.

### Bokföring och samtidighet

Futuresmotorn ska hantera:

- Transaktionssäkra orderuppdateringar.
- Marginalreservering.
- Frisläppning av marginal.
- Partial fills.
- Partial closes.
- Avgifter.
- Fundinghändelser.
- Likvidationshändelser.
- Worker restart.
- Idempotency keys.
- Reconciliation.

Ingen ekonomisk händelse får dubbelbokföras efter retry eller återstart.

### Säkerhetsmodell

Nya riskökande operationer blockeras när obligatoriska säkerhetsvillkor inte
är uppfyllda. Riskreducerande operationer utvärderas separat, så att en säker
stängning inte blockeras i onödan. Det betyder inte att en stängning får
simuleras till ett obekräftat pris.

### Aktivering

Futureshandel startar aldrig automatiskt bara för att stödet finns i koden.
`PAPER_FUTURES_EXECUTION_ENABLED` styr bara ökningar; minskningar,
stängningar, funding och likvidation hänger aldrig på flaggan eller på en
behörighet.

---

## 8. Agenternas handelsbehörigheter

Behörigheterna ligger i befintliga `agent_trading_permissions`, utanför
agenternas strategigenome.

### Regler

- AI får inte ändra handelsbehörigheter.
- Learning får inte ändra handelsbehörigheter.
- Strategy Evolution får inte ändra handelsbehörigheter.
- Strategy Lab får inte ge futures- eller SHORT-behörighet.
- Befintliga agenter behåller sina nuvarande Spot-behörigheter.
- Futures är avstängt som standard.
- Futures LONG kräver uttryckligt tillstånd.
- Futures SHORT kräver uttryckligt tillstånd.
- Varje behörighet ska vara versionsstyrd och granskningsbar.
- Behörigheter ska kunna återkallas.
- Återkallad entry-behörighet får inte förhindra en säker stängning av en
  befintlig position.
- En agent får aldrig automatiskt futures- eller SHORT-behörighet för att den
  hittat en lovande strategi.

Behörigheter skrivs bara med
`backend/scripts/agent_trading_permissions.py --operator-approved`.

### Behörighetsmodell

Varje handelsbehörighet ska kunna begränsas efter relevanta dimensioner:

- Agent.
- Venue.
- Market type.
- Position side.
- Instrument eller godkänd instrumentgrupp.
- PAPER/LIVE.
- Tillämpliga riskbegränsningar.

Befintligt schema används där det redan stöder kraven. Nya fält införs bara om
en verifierad lucka finns. Börs per agent är planerad som en utökning av
`agent_trading_permissions` i P11 (ingen ny tabell).

### Separata beslut

Tre beslut får inte sammanblandas:

1. En strategi har klarat forskning och validering.
2. Strategin får köras i PAPER Shadow.
3. En agent får verklig PAPER-exekveringsbehörighet på en specifik marknad.

Champion-status ger inte automatiskt futuresbehörighet.

Aktuellt (verifierat 2026-10-25): ingen agent har en futures- eller
SHORT-behörighet (`inventory` run 40142603807 (#90, 2026-10-24 23:24Z, `INVENTORY_OK`): 0 rader i `agent_trading_permissions`, reserverad
margin 0).

---

## 9. Research, backtesting och lärande

Strategier får jämföras över flera marknader, men resultaten behåller sin
marknadsidentitet.

| Marknad | Evidens |
| --- | --- |
| Kraken Spot | Befintliga historiska data och exekveringsmodeller |
| OKX Spot | OKX-specifik historik och handelsvillkor |
| OKX Futures | Verifierade kontraktsvillkor och relevant futures-historik |

### LONG/SHORT-research ska hantera

- Spread.
- Avgifter.
- Slippage.
- Funding.
- Margin.
- Likvidationsrisk.
- Positionsstorlek.
- Handelsregimer.
- Likviditetsbegränsningar.
- Walk-forward.
- Holdout.
- Realistisk exekveringssimulering.
- Valutavärdering vid gemensam USD-redovisning.

När historiska orderboksdata saknas ska konservativa antaganden vara
uttryckliga och dokumenterade. Resultat som bygger på approximativa
kostnadsmodeller får inte presenteras som faktisk historisk exekverbarhet.

### Regler

- En Kraken-strategi är inte automatiskt godkänd på OKX.
- En Spot-strategi är inte automatiskt godkänd för Futures.
- En LONG-strategi är inte automatiskt godkänd för SHORT.
- Strategiers resultat och riskmått separeras per venue, instrument,
  timeframe och market type.
- Ingen strategi får promoveras baserat på felaktigt sammanslagen evidens.

### Promotionordning

**Replay → Purged Walk-Forward → Regime Safety → PAPER Shadow → Champion**

Promotion innebär validerad strategikvalitet, inte utökad handelsbehörighet.
Futures-strategier promoveras aldrig automatiskt till aktiv futures-Champion.

### Aktuellt läge (verifierat 2026-10-25)

- P6 (PR #446): SPOT-läsarna av `trades`, `position_episodes` och
  `execution_fills` läser bara `market_type = 'SPOT'`.
- P7 (PR #447, migration 111): egna tabeller för OKX-historik och ett
  importskript. Torrkörning är standard, och mer än 31 dagar kräver ägarens
  beslut per körning. Historiskt (2026-10-24): ingen data importerad.
  Aktuellt (2026-10-25): BTC och ETH X-Perps trade-candles 60m och 240m och
  mark-candles 60m från 2026-04-01 och funding från 2026-07-20 08:00Z (290
  poster vardera) importerade efter ägarens godkännande; inga luckor.
- P8a (PR #448, migration 112): strategiversioner bär börs och marknadstyp
  (NULL = Kraken SPOT). Promotion Gate och en trigger på `champion_history`
  vägrar en futures-Champion och byte av Champion över börs- eller
  marknadsgränser.
- P8b (PR #449): backtestavgiften kommer från en enda ägare per börs och
  marknadstyp. OKX kräver ett verifierat värde, annars vägras backtesten.
  Ägarens beslut 2026-10-25: research på Kraken-historik ska räkna med OKX
  FUTURES-avgiften (LONG och SHORT), via `RESEARCH_BACKTEST_FEE_MARKET=okx:FUTURES`
  (satt på VPS:en 2026-10-25 15:44:48Z); PAPER på Kraken behåller `PAPER_FEE_BPS`. Aktuellt (2026-10-25): OKX
  FUTURES-avgiften är verifierad från kontot och satt (taker 0.0005, maker
  0.0002); `RESEARCH_OKX_SPOT_TAKER_FEE_RATE` är inte satt.
- P8c1 (PR #450): en ren futures-backtestmotor för LONG/SHORT. Den
  återanvänder futures PAPER-modellens kontraktsmatematik och räknar i
  priskurrencyn utan avvecklingsväxling.
- P8c2 (PR #451, `24c9a47c`, med #453 kortare testfönster och #454
  fönsterrader v2, `e7333766`): kopplar motorn till walk-forward, checkpoints
  och den oförändrade challenger-grinden via ett skript med torrkörning som
  standard. Ett manuellt skript, ingen driftsatt tjänst. Körd manuellt två
  gånger 2026-10-25 (ägarens godkännande) på `37cb374d`, LONG
  BTC/USD:XPERP: v2 gav medel −3,48 % per fönster och profit factor 0,33
  mot håll +5,08 %; **grinden inte godkänd**, inget skrevs till kandidat,
  Challenger eller Champion (`docs/multi-venue-inventory.md`,
  "Futures-validering (P8c2)").
- Kraken-valideringen är oförändrad; där parkeras SHORT-strategier fortfarande.

---

## 10. Agent #1 och autonomt lärande

Agent #1 är `conservative-day`, modell `autonomous_trader_v1`
(`docs/agent1-autonomous-trader.md`).

### Historiskt (2026-10-22): läget när ursprungsplanen skrevs

| Område | Status då |
| --- | --- |
| Aktiv generation | G0 `0264a9f7-5ff3-414c-a81a-2e03e22c237f` |
| Ovaliderad generation | G1 `170cc0a9-d14f-4907-9423-7061aeaff4e3` |
| G1-förändring | `take_profit_rr: 2.4 → 2.2` |

G1:s validering misslyckades på ett tekniskt fel i bastidsramen, som
rapporterats rättat. PR #423 (mergad, `533777a5`) inför begränsade återförsök
för vissa tekniska valideringsfel. Den gamla G1-körningen startas inte om
automatiskt.

Historiskt: läget var inte omverifierat mellan 2026-10-22 och 2026-10-24.

**Aktuellt läge (verifierat med `inventory` run 40142603807 (#90, 2026-10-24 23:24Z, `INVENTORY_OK`)):** agenten `5ce75ba8-…` är `active`
med aktiv generation 0 (G0), senaste aktivering `ACTIVATED` 2026-10-22, 2
genomversioner och valideringskörningar `failed:1` (G1:s enda validering
fallerade och är inte omkörd). `AGENT1_AUTONOMOUS_TRADER_ENABLED`,
`AGENT1_AUTONOMOUS_LEARNING_ENABLED` och `AGENT1_AUTONOMOUS_VALIDATION_ENABLED`
är `true`. Kontrollera med `backend/scripts/autonomous_trader_generation.py`
i läsläge innan något beslut som rör hennes generationer.

### Följande bevaras

- Aktiv G0 tills annat är godkänt.
- G1:s befintliga status.
- Learning-data.
- Erfarenhet och handelshistorik.
- Daglig AI-budget.
- Evidence Policy.
- Befintlig strategiidentitet.
- Befintlig riskprofil.

Ingen kodagent får nollställa Agent #1:s historik för att förenkla
implementationen. Arbetet med Agent #1 ändrar inte automatiskt OKX- eller
futuresbehörigheter. Samma princip gäller andra TradingCenter-agenter.

Sedan P3 nekas hennes futures-ökningar enligt hennes fasta riskpolicy
(`autonomous_trader_risk_policy.py`).

---

## 11. Ansvarsområden för kodagenterna

Arbetet fördelas efter tydliga ägarskapsgränser. **Ingen kodagent ändrar filer
som en annan kodagent äger utan samordnarens uttryckliga godkännande.** Den
gällande ägarmatrisen per fil och tabell står i
`docs/multi-venue-inventory.md`, avsnitt 5.

### Samordnare: Lead Architect / Technical Coordinator / Integration Owner

Ansvarar för:

- Gemensam integrationsspecifikation.
- Prioritering och arbetsordning.
- Ägarmatris.
- Konflikter mellan PR:er.
- Beroenden mellan moduler.
- Gemensamma säkerhetsinvarianter.
- Databasmigreringsordning.
- Teststrategi.
- Integrationsgranskning.
- Teknisk rekommendation inför merge och deployment.

Samordnaren får inte själv godkänna sina egna ändringar för merge på ägarens
vägnar.

### Agent A: Arkitektur och inventering (skrivskyddad)

Ansvar:

- Inventera aktuella versioner på GitHub och VPS.
- Jämföra befintliga OKX-grenar.
- Kontrollera migrationer.
- Granska tjänster och beroenden.
- Kartlägga kedjan från WebSocket till order/fill.
- Identifiera gamla kodvägar.
- Upptäcka integrationsrisker.

Levererar systeminventering, gap-analys, beroendekarta, ägarmatris och
föreslagen PR-ordning. **Inventeringsuppdraget är skrivskyddat mot
produktionssystemet. Ingen implementation.**

### Agent B: Marknadsdata och venue-integritet

Ansvar:

- Kraken WebSocket.
- OKX Spot WebSocket.
- OKX Futures marknadsdata.
- Prisproveniens.
- Venue-identifiering.
- Instrumentmappning.
- Prisfärskhet.
- Datakvalitet.
- Normaliserad marknadskontext.

Får inte ändra orderbokföring, kapitalberäkning eller Risk Guard utan godkänt
integrationskontrakt. Levererar tester som visar att ett Kraken-pris inte kan
bli exekveringspris på OKX.

### Agent C: Futures PAPER-exekvering

Ansvar:

- Granska och färdigställa befintlig Fas C.
- LONG/SHORT-orderlogik.
- Order/fill.
- Positionsstängning.
- Futures-specifik PnL.
- Funding och likvidation.
- Idempotens.
- Återstart.
- Reconciliation.

Bygger ingen konkurrerande implementation och aktiverar inte futureshandel.
Gemensam kapitalbokföring ägs enligt överenskommelse med Agent D.

### Agent D: Risk Guard och kapitalintegritet

Ansvar:

- Gemensam kapitalbas.
- Marginreservation.
- Risk Guard.
- Gemensam exponering.
- FX-värdering i risk- och kapitalberäkning.
- Skydd mot dubbel kapitalanvändning.
- Spot-regressionstester.

Agent C och D fastställer kontraktet innan parallell implementation. Varje
delad kapital- eller riskfunktion har exakt en ägare.

### Agent E: Research och Learning

Ansvar:

- Futures replay.
- OKX-historik.
- Walk-forward.
- Holdout.
- Regimvalidering.
- PAPER Shadow.
- Strategijämförelser.
- LONG/SHORT-learning.
- Promotion gates.

Ingen autonom ändring av handelsbehörigheter, och inga strategier aktiveras
automatiskt.

### Agent F: UI, Observability och Deployment

Ansvar:

- Venue i UI.
- Instrument och market type.
- LONG/SHORT.
- Marknadsdatans färskhet.
- Orderproveniens.
- Margin och leverage.
- PnL och likvidation.
- Agentstatus.
- Researchstatus.
- CI/CD.
- Säkra driftsättningar.
- Health checks.
- Rollback.

Agent F får inte ändra handelslogik för att förenkla UI och hittar aldrig på
databasfält eller statusvärden.

### Kompletterande ansvar

För OKX Spot-exekvering och valutavärdering utser samordnaren exakt en
kodägare per berörd modul innan arbete påbörjas. Arbetsfördelningen får utökas
med fler kodagenter, men aldrig så att två agenter samtidigt äger samma
ändringsområde utan samordning.

---

## 12. Samarbete och mergeregler

En gemensam integrationsspecifikation finns innan beroende implementationer
påbörjas. Den fastställer:

- Datakontrakt.
- Versionshantering.
- Ägarskap per fil och modul.
- Databasmigreringsordning.
- Riskinvarianter.
- Testansvar.
- PR-beroenden.
- Mergeordning.
- Driftsättningsordning.

Aktuellt: integrationsspecifikationen består av kontraktsavsnitten i
`docs/multi-venue-inventory.md` (ExecutionContext P1 till och med
Futures-validering P8c2), ägarmatrisen (avsnitt 5) och integrationsordningen
(avsnitt 6). Avsnitt 19 nedan anger vad den ska täcka.

### Parallellt arbete

- Agent A genomför inventering först.
- Agent B och C implementerar mot samma godkända instrumentkontrakt.
- Agent C och D fastställer kapital- och riskkontrakt innan parallellt
  arbete.
- Agent E implementerar mot verifierade marknadsdata- och
  exekveringskontrakt.
- Agent F arbetar mot godkända API- och datakontrakt.
- Varje agent använder separat branch.
- Ingen agent mergar sina egna ändringar. **Ändrat genom ägarens stående
  beslut 2026-10-27** (`AGENTS.md`, "Owner's standing decision 2026-10-27"):
  en kodagent mergar sin egen PR när de krävda kontrollerna är gröna, och
  driftsätter den på VPS:en enligt de dokumenterade procedurerna när det
  behövs. Undantagen (LIVE, handelsflaggor, behörigheter, riskgränser,
  `.env`, `--long-range-approved`, ägarens egna steg) kräver fortfarande
  ägarens beslut varje gång.
- Samordnaren kontrollerar integrationskonflikter.
- PR:er hålls avgränsade och begripliga, med tydliga beroenden.
- Befintlig kod återanvänds före ny implementation.
- En PR i taget i integrationsordningen, var och en godkänd av ägaren före
  nästa (ägarens beslut 4 och 5, 2026-10-22).

### Före merge

Varje PR ska uppfylla:

1. Relevant CI är grön.
2. Ingen oavsiktlig PAPER/LIVE-förändring.
3. Ingen automatisk futuresaktivering.
4. Inga höjda riskgränser.
5. Ingen felaktig venue-prissättning.
6. Inga kända regressioner i Kraken Spot.
7. Migrationer är additiva och har en recovery-plan.
8. PR-beroenden är identifierade.
9. Ägaren har godkänt mergen (för kodagentens egna gröna PR:er givet som
   stående beslut 2026-10-27, se `AGENTS.md`).

Dokumentationen uppdateras i samma commit som ändringen (`AGENTS.md`).

### Merge är inte deployment

En mergad funktion är inte automatiskt driftsatt, driftverifierad, aktiverad
eller godkänd för agenthandel. Dessa tillstånd följs separat (avsnitt 21.7).

---

## 13. VPS-regler

VPS:en innehåller flera projekt. Arbete får endast ske inom TradingCenters
uttryckligen godkända resurser. Andra projekt får inte läsas, ändras, stoppas,
raderas eller driftsättas.

TradingCenter använder bland annat:

- `/opt/tradingcenter/app`
- `/opt/tradingcenter/releases/`
- `/etc/tradingcenter/.env`
- PostgreSQL-databasen `tradingcenter`
- systemd-tjänsterna `tradingcenter-*`

Listan innebär inte en generell fullmakt att ändra allt på dessa platser.

`/opt/tradingcenter/app` är deploy-checkouten och ska alltid stå på `main` med
rent träd. Ingen feature-branch checkas ut där; deploy-skriptet och "Deploy
VPS"-workflowen vägrar annars köra.

### Säkerhetsregler

- Läs och verifiera före ändring.
- Inga breda kommandon som påverkar andra projekt.
- Inga globala `pip install`.
- Inga generella systemuppgraderingar.
- Inga förändringar av andra systemd-tjänster.
- Inga ändringar i andra databaser.
- Inga oplanerade omstarter.
- Inga automatiska produktionsändringar från kodagenter.

### VPS-kommandon i samarbete med ägaren

När manuella VPS-kommandon behövs:

- Ge ett kommandoblock åt gången.
- Förklara vad kommandot gör.
- Invänta resultatet innan nästa steg.
- Undvik onödiga upprepade kontroller.
- Kör inga långa historiska jobb utan uttryckligt beslut.

### Driftsättning

- Uppdatera endast berörda tjänster.
- Kontrollera aktiv release först.
- Använd separat release/worktree.
- Verifiera beroenden.
- Kontrollera migrationer.
- Kontrollera öppna positioner och ofärdiga order.
- Säkerhetskopiera berörda systemd-konfigurationer.
- Kör health checks.
- Säkerställ rollback.
- Undvik dubbla workers.

Varje tjänst kör från en låst release-katalog; `git pull` följt av
`systemctl restart` driftsätter ingenting. Se
`docs/staged-backend-release.md`, `docs/worker-release-operations.md` och
`docs/api-release-operations.md`.

---

## 14. Det här får inte göras

- Radera befintliga agenter.
- Radera eller återställa learning-historik.
- Återställa agenternas erfarenheter.
- Ersätta Kraken med OKX.
- Använda Kraken-priser för OKX-order.
- Använda OKX Spot-priser som futures-orderpriser.
- Använda FX-värderingskurser som handelspriser.
- Aktivera LIVE.
- Aktivera futures utan godkännande.
- Aktivera SHORT utan godkännande.
- Höja leverage eller riskgränser.
- Dubbelräkna kapital.
- Blanda samman Spot- och Futures-positioner.
- Köra stora historiska backtester utan konkret behov och godkännande.
- Merga utan godkännande.
- Köra en migration utan granskning, recovery-plan och ägarens godkännande
  (gällde ursprungligen migration 108; den kördes 2026-10-24 efter
  godkännande).
- Bygga om Fas C utan att granska befintlig implementation.
- Ändra andra VPS-projekt.
- Låta flera agenter skriva i samma filer utan samordning.
- Starta om befintlig PAPER-exekvering enbart på grund av UI- eller
  researchändringar.
- Promovera en strategi till ny marknad utan separat evidens.
- Ge en AI-agent rätt att ändra sina egna handelsbehörigheter.
- Bokföra simulerade fills utan verifierbar exekveringsmodell.
- Behandla USD, USDC och USDT som automatiskt likvärdiga.
- Markera en deployment som godkänd enbart för att tjänsten startar.
- Ändra produktions-ENV utan ägarens uttryckliga godkännande.
- Importera OKX-historik med `--apply` eller köra en lång futures-validering
  utan ägarens beslut per körning.

---

## 15. Etapper

Detta är den övergripande, logiska arbetsordningen. P-stegen i avsnitt 23 och
i `docs/multi-venue-inventory.md` är dess konkreta PR-ordning.

| Etapp | Innehåll | Villkor | Aktuellt läge (2026-10-25) |
| --- | --- | --- | --- |
| 0. Inventering | Kartlägg kod, tjänster, migrationer och risker | Ingen produktionsimplementation | Klar (P0, PR #427; inventory-körningar 2026-10-22 och #90 2026-10-24 23:24Z) |
| 1. Venue-integritet | Rätt börs och marknadspris genom hela orderkedjan | Måste verifieras innan OKX-exekvering | P1 och P2 driftsatta för SPOT; OKX-exekvering finns inte |
| 2. Kapital och FX | Gemensam kapitalmodell och korrekt valutavärdering | Godkänt datakontrakt | Kapital: P3 driftsatt. FX: `fx_observations` finns (P2); valet av källa för aggregeringen väntar på ägarens beslut (avsnitt 17) |
| 3. Futures PAPER, Fas C | Färdigställ befintlig LONG/SHORT-motor | Granskad Fas C och migrationsplan | Fas C, P3, P4 och P5 mergade och driftsatta utan anropare; futures-workern installerad men inte startad (P10) |
| 4. OKX Spot PAPER | Komplett OKX Spot-orderkedja | Venue-, kapital- och riskkontroller verifierade | Inte påbörjad som egen kedja (avsnitt 18) |
| 5. Futures Research, Fas D | Replay, walk-forward och LONG/SHORT-learning | Validerad historik och testmodell | P6–P8c1 driftsatta; P8c2 mergad och körd manuellt två gånger 2026-10-25 (grinden inte godkänd); OKX-historik importerad 2026-10-25; learning från futures inte påbörjad |
| 6. UI och drift, Fas E | UI, status, health checks och driftsättning | Godkända API-kontrakt | Release-verktyg för API och workers finns; P10 driftsatt (enheten installerad, inte startad); P9 inte påbörjad |
| 7. PAPER Shadow | Isolerad jämförelse av nya OKX-strategier | Godkänd forskning och riskmodell | Inte påbörjad för OKX/futures |
| 8. Behörighetsbeslut | Eventuell futures-/SHORT-behörighet för enskilda agenter | Nytt uttryckligt ägarbeslut | Inget beslut; inga behörigheter |

### Beroenden

Etapperna är en logisk beroendeordning, inte ett krav att varje arbetsuppgift
utförs strikt sekventiellt. Oberoende arbeten kan ske parallellt när
integrationskontrakten är godkända. Exempel:

- UI kan förberedas innan exekveringen är aktiv.
- Futures Research kan utvecklas mot verifierade historiska kontrakt (så har
  skett: etapp 5 har påbörjats före etapp 4).
- Deploymentautomation kan byggas separat.
- Befintlig Kraken-handel kan fortsätta under utvecklingen.

### Viktig avgränsning

Att Fas C är implementerad i kod betyder inte att den ska deployas eller
aktiveras automatiskt. Varje större etapp har separata beslut om:

1. Implementation.
2. Merge.
3. Deployment.
4. Aktivering.

---

## 16. Inventeringsrapport och verifierad status

Den första leveransen, P0, är genomförd: `docs/multi-venue-inventory.md`
(dokumentations-PR #427), verifierad med det skrivskyddade läget `inventory` i
"Deploy VPS", körning #80 (run 39838169618, `INVENTORY_OK`, 2026-10-22).
Inventeringen är sedan dess det levande underlaget för verifierad status.

### Historiskt (2026-10-22): inventeringens resultat

| Område | Rapporterat resultat då |
| --- | --- |
| Migration 106 | Installerad |
| Migration 107 | Installerad |
| Migration 108 | Inte installerad |
| Handelstjänster | Flera tjänster körde `b1bca989` |
| Futures-worker | Saknades |
| Futures-flaggor | Osatta och avstängda |
| Aktiv Spot-börs | Kraken |
| Öppna PAPER-positioner | 0 |
| Ofärdiga order | 0 |
| Futuresbehörigheter | 0 |
| Reserverad futuresmargin | 0 |
| Agent #1 | G0 aktiv, G1 ovaliderad |

Rapporten visade också en avvikelse mellan aktiv API-release (`b1bca989`) och
`api-verified` (`dd6b6f13`).

### Aktuellt läge (verifierat 2026-10-25)

| Område | Aktuellt läge | Källa |
| --- | --- | --- |
| Migrationer | 106–113 körda (113 2026-10-25 12:47Z via `migrate`, ledgern 35 rader; inte inventeringsbekräftad än); vid inventory #90 ledgern 34 rader, alla `applied`, checksumma = filen, senaste 112 (108–112 körda 2026-10-24, i UTC 14:17:10Z–20:51:10Z, alla med `--apply-explicit … --acknowledge-legacy-ledger`); 69 historiska manifestfiler oregistrerade (avsiktligt) | Inventory #90 |
| Releaser | API på `12f1f7fb` sedan 2026-10-26 10:49Z (`api_release_switch`, rollback `7d7e459a`, vars kö gav 503) och Test-Robot sedan 10:49Z; alla workers, knowledge-daily/-weekly och futures-workerns enhet (inte startad) på `2f0aa406` sedan 2026-10-26 08:53Z, worker-watchdog sedan ca 09:27Z (aktuellt och historik: `docs/multi-venue-inventory.md`, avsnitt 1; 2026-10-25 13:13Z: API `7b9b9924`, övriga `f75a2cc7`) (vid inventory #90 workers och watchdog `c5e6802f`, API och Test-Robot `445395f7`) | VPS-sessionerna (`WORKER_RELEASE_VERIFIED`, `API_RELEASE_VERIFIED`), inventory #90 |
| `api-verified` | Vid inventory #90 `445395f7`, `api_verified_matches_running=yes`, rollback `c73a93a3`; avvikelsen från 2026-10-22 är bekräftat löst. Senare `deploy-api`-körningar satte pekaren till `abcd9806`, `d4113848`, `4ed60348` och senare releaser, senast `aed331d4` (2026-10-26 16:23Z; inte inventeringsbekräftat än) | Inventory #90, `API_RELEASE_VERIFIED` |
| Futures-worker | Enheten installerad 2026-10-25, fäst på `2f0aa406` (2026-10-26; `disabled`, `inactive`); inte startad, `PAPER_FUTURES_WORKER_ENABLED` osatt | VPS-sessionen, `docs/multi-venue-inventory.md` "Futures-workerns tjänst (P10)" |
| Futures-flaggor och behörigheter | `PAPER_FUTURES_EXECUTION_ENABLED` och `OKX_FUTURES_*` osatta; avgifterna satta (maker 0.0002, taker 0.0005); 0 behörighetsrader | Inventory #90 |
| OKX-historik | Importerad 2026-10-25 efter ägarens godkännande (BTC och ETH X-Perps; inga luckor) | VPS-rapport, `docs/multi-venue-inventory.md` |
| Futures-validering (P8c2) | Körd manuellt två gånger 2026-10-25 på `37cb374d`; grinden inte godkänd | VPS-rapport |
| Aktiv Spot-börs | Kraken | Inventory #90 (`MARKET_DATA_PROVIDER` och `OKX_PAPER_CUTOVER_ENABLED` osatta) |
| Öppna PAPER-positioner / ofärdiga order / reserverad margin | 0 / 0 / 0 | Inventory #90 |
| Agent #1 | G0 aktiv, G1:s validering `failed:1`; lärande- och valideringsflaggorna `true` | Inventory #90 |
| Senaste fullständiga `inventory`-körning | run 40142603807 (#90), 2026-10-24 23:24Z, på `e7333766`, `INVENTORY_OK` | GitHub Actions |

Historiskt (2026-10-25, före inventory #90): öppna positioner, ofärdiga order
och Agent #1 stod som UNKNOWN. De kontrolleras på nytt innan en driftsättning
eller ett beslut som berör dem.

### Obligatoriska rapportdelar

Inventerings- och integrationsunderlaget innehåller:

1. Current State.
2. Gap Analysis.
3. Critical Risks.
4. Agent Ownership Matrix.
5. Dependency Graph.
6. PR Plan.
7. Database Plan.
8. Deployment Plan.
9. Acceptance Criteria.
10. Do Not Touch.

### Statusklassificering

| Status | Betydelse |
| --- | --- |
| VERIFIED RUNNING | Verifierad i aktiv VPS-drift |
| IMPLEMENTED | Finns i kod men är inte driftverifierad |
| IMPLEMENTED-NOT-WIRED | Koden finns men inget anropar den i drift |
| PLANNED | Planerad |
| BLOCKED | Kräver förutsättning eller beslut |
| UNKNOWN | Kräver ytterligare kontroll |

### Kompletterande statusar

För integrations- och releasearbetet får ytterligare separata statusar
användas:

- TESTED.
- MERGED.
- DEPLOYED.
- VERIFIED IN PAPER.
- ENABLED FOR AGENT.

De får inte ersätta eller sammanblandas med verifieringsnivåerna ovan. Ingen
gissning får presenteras som verifierad driftstatus.

---

## 17. Valutahantering och USDC/USD

Avsnittet kompletterar planen med en uttrycklig valutamodell. Det bygger på
ägarens beslut 2 (2026-10-22) och utredningen i
`docs/multi-venue-inventory.md`, avsnitt 4, och ersätter dem inte.

### Grundproblem

TradingCenter använder USD som gemensam redovisnings- och jämförelsevaluta i
delar av systemet. OKX-instrument kan använda andra quote- och settlement
currencies. Därför skiljer vi mellan:

1. Marknadspris.
2. Orderns quote currency.
3. Positionens settlement currency.
4. Kontots bokföringsvaluta.
5. Gemensam redovisningsvaluta.

### Verifierat OKX-läge (2026-10-22)

OKX EEA saknar ett direkt USDC/USD-par men har USDC/EUR och USDC/USDT. Det
verifieras på nytt när valutaintegrationen implementeras.

### Valutamodell (utredningens alternativ A + C, rekommenderad)

- En order prissätts med det aktuella instrumentets faktiska OKX-marknadspris.
- Futurespositioner bokförs i den verifierade settlement currency som gäller
  för instrumentet och kontot. För de aktuella X-Perps är det USDC, enligt
  kontovyn.
- Omräkning till USD används för gemensam kapitalvärdering, risk och
  rapportering, med en sparad, tidsstämplad kurs.
- Valutakursen får aldrig ersätta det faktiska orderpriset.

### Valutakälla

Kraken är föreslagen primär källa för USDC/USD, eftersom TradingCenter redan
använder Kraken. Ett direkt och tillförlitligt USDC/USD-par får inte
förutsättas existera. Innan implementation ska kodagenten:

1. Verifiera vilka valutapar som faktiskt finns.
2. Bedöma likviditet och prisfärskhet.
3. Kontrollera om direkt växelkurs är tillräckligt tillförlitlig.
4. Identifiera en alternativ korsväxling om direkt kurs saknas.
5. Dokumentera exakta källor och deras felmoder.
6. Presentera resultatet för ägarens godkännande.

En korsväxling får härledas genom verifierade valutapar, men aldrig genom att
anta att USDC, USDT och USD alltid har samma värde.

**Slutlig valutakälla och fallback-prioritet godkänns av ägaren innan
produktionsaktivering.** Beslutet är öppet (2026-10-25).

### Aktuellt läge (verifierat 2026-10-25)

- `fx_observations` (migration 109) sparar varje växelkurs med källa, tider,
  bid/ask och kvalitet.
- Futures-värderingen i USD-PAPER-boken använder en fail-closed USDC/USD-väg
  (`paper_usdc_fx.py`; band 0,985–1,015, spread ≤ 30 bps, ålder ≤ 15 s). Dessa
  gränser är implementerade men inte godkända som slutlig produktionspolicy.
- Den globala OKX Spot-omställningen bakar in kursen i orderpriset
  (alternativ D, avvisad). Den är inte aktiv och får inte aktiveras (avsnitt
  2).
- Kassa per valuta (alternativ A) är planerad i P11.
- Research-backtester på futures räknar i priskurrencyn utan
  avvecklingsväxling och märker det i resultatet (P8c1).
- Inventory #90 (2026-10-24 23:24Z) bekräftade på nytt att OKX inte listar
  USDC-USD (USDC-EUR och USDC-USDT finns) och att Kraken USDCUSD
  (0,9998/0,9999, spread 1 bp) klarar spärrarna. Valet av källa är
  fortfarande ägarens öppna beslut.

### Obligatoriska FX-kontroller

Varje FX-observation ska ha:

- Källa.
- Valutapar.
- Bid/ask där tillämpligt.
- Observationstid.
- Mottagningstid.
- Omräkningsmetod.
- Datakvalitetsstatus.
- Eventuellt använda mellanvalutor.
- Proveniens.

### Färskhet

FX-kurser ska ha definierade maximala åldersgränser. Gränserna fastställs
utifrån risk och marknadsdatakällans egenskaper och ska vara dokumenterade och
testade. Ingen kodagent får godtyckligt välja en åldersgräns och behandla den
som godkänd produktionspolicy.

### Fail-closed

Om en nödvändig valutaomräkning saknas eller är för gammal:

- Nya riskökande futuresorder blockeras.
- Kapital får inte övervärderas genom en antagen 1:1-kurs.
- Risk Guard får inte ignorera exponering som inte kan värderas.
- Befintliga positioner behåller sitt faktiska settlement-currency-baserade
  bokföringsunderlag.
- Riskreducerande operationer följer en separat verifierad fallback-policy.
- Incidenten registreras och visas i relevant övervakning.

### Redovisning

Följande hålls åtskilda:

- Trading-PnL i settlement currency.
- Valutavärdering till USD.
- Avgifter.
- Funding.
- AI-kostnader.

FX-omvärdering får inte felaktigt presenteras som vinst från en
handelsstrategi.

### Tester

Minst följande testfall krävs:

- Direkt USDC/USD-värdering.
- Korsväxling.
- Avsaknad av direkt valutapar.
- För gammal FX-kurs.
- Saknad mellanvaluta.
- Avvikelse från 1:1.
- Samtidig Spot- och Futures-exponering.
- Korrekt realiserad och orealiserad PnL.
- Ingen felaktig förändring av orderpris.
- Ingen dubbel kapitalräkning.

---

## 18. OKX Spot PAPER-exekvering

OKX Spot är ett eget integrationsområde. Det räcker inte att OKX-marknadsdata
finns eller att Venue Observer fungerar. **Komplett Spot PAPER-exekvering ska
verifieras från handelsbeslut till bokförd fill.**

### Aktuellt läge (verifierat 2026-10-25)

Det finns ingen egen OKX Spot-orderkedja per agent. Det som finns är den
globala omställningen `OKX_PAPER_CUTOVER_ENABLED`. Den byter hela kolonins
prisflöde till OKX, normaliserar priset med Krakens USDC/USD-kurs, är inte
aktiv och uppfyller inte avsnitt 2 och 17. Arbetet är inte numrerat bland
P1–P11 (avsnitt 23).

### Målfunktioner

OKX Spot ska stödja:

- LONG genom köp av spotinstrument.
- Minskning av LONG.
- Fullständig stängning av LONG.
- Kapitalreservation.
- Avgifter.
- Spread.
- Slippage.
- Orderhistorik.
- Fill-historik.
- Realiserad och orealiserad PnL.
- Risk Guard.
- Agentbehörigheter.
- Återstart och idempotens.

### Förbjudet

- Ingen Spot SHORT genom att simulera negativa innehav.
- Ingen implicit hävstång.
- Ingen margin-funktion som inte hör till godkänd Spot-modell.
- Ingen automatisk routing från Kraken till OKX.
- Ingen fallback till Kraken-priser.

### Beslut till order

En fullständig exekveringskedja är:

1. Agenten skapar beslut.
2. Beslutet identifierar venue och instrument.
3. Systemet hämtar giltig OKX Spot-marknadsdata.
4. Handelsbehörighet verifieras.
5. Risk Guard kontrollerar kapital och exponering.
6. Ordern skapas med korrekt venue-identitet.
7. PAPER-fill simuleras enligt OKX:s marknadsförutsättningar.
8. Kapital och position uppdateras transaktionssäkert.
9. Avgifter bokförs.
10. Resultat och proveniens sparas.

### Instrumentmappning

Instrument verifieras mot OKX EEA:s faktiska tillgänglighet. `BTC/USDC` får
inte antas vara aktivt eller exekverbart enbart för att intern symbolmappning
finns. Quote currency och precision kommer från verifierad instrumentmetadata.

### Gemensam kapitalmodell

OKX Spot och Kraken Spot får inte använda samma fria kapital två gånger. Om
konton är logiskt separerade dokumenteras deras kapitalallokering. Om en
gemensam PAPER-kapitalbas används är reservationer atomiska. Ingen Spot-order
får kringgå futures-marginalreservationer (`paper_capital.free_cash_usd`, P3).

### Tester

- Köp och fullständig försäljning.
- Delvis försäljning.
- Otillräckligt kapital.
- Felaktig venue.
- Felaktigt instrument.
- Saknad OKX-data.
- Stale price.
- Partial fill.
- Retry.
- Dubbel order.
- Gemensam kapitalreservation.
- Regressionskontroll för Kraken Spot.

### Klart när

OKX Spot PAPER är tekniskt färdigt först när:

- Hela kedjan fungerar end-to-end i ett kontrollerat test.
- Venue-integritet är verifierad.
- Kapital och PnL stämmer.
- Risk Guard fungerar.
- Regressionstester för Kraken är godkända.
- Inga automatiska handelsbehörigheter har aktiverats.

---

## 19. Gemensamma integrationskontrakt

Avsnittet är obligatoriskt innan parallell implementation mellan
kodagenterna. Syftet är att förebygga konflikter mellan marknadsdata,
exekvering, Risk Guard, kapitalbokföring och research.

Befintliga kontrakt återanvänds och utökas versionerat. De står i
`docs/multi-venue-inventory.md` (ExecutionContext P1, Börsidentitet och
proveniens P2, Gemensamt kapital och skydd P3, Marknadsrisk P4 med flera) och
i `docs/okx-futures-long-short.md`. Inga parallella kontrakt skrivs.

### 19.1 Market Data Contract

Kontraktet ska definiera:

- Venue-identitet.
- Market type.
- Instrument-ID.
- Quote och settlement currency där relevant.
- Observationstid.
- Mottagningstid.
- Bid/ask.
- Mark/index när relevant.
- Orderboksunderlag.
- Datakvalitet.
- Giltighet.
- Kontraktsversion.

### 19.2 Execution Context Contract

Ett exekverbart beslut innehåller eller refererar till:

- Agent-ID.
- Besluts-ID.
- Venue.
- Market type.
- Instrument.
- Position side.
- Position effect.
- Order side.
- Orderstorlek.
- Prisunderlag.
- Market data-proveniens.
- Riskbeslut.
- Tillämplig permission-version.
- Execution protocol-version.
- Idempotency key.

Marknadsdata och riskvalidering har en spårbar koppling till den order som
faktiskt utförs. För SPOT finns kontraktet som `ExecutionContext` (P1).

### 19.3 Risk Contract

Risk Guard får en verifierbar uppsättning värden:

- Agent och konto.
- Venue och instrument.
- Market type.
- Aktuell exponering.
- Förväntad ny exponering.
- Tillgängligt kapital.
- Reserverat kapital.
- Marginalbehov.
- Hävstång.
- Pris- och FX-proveniens.
- Marknadsdatans giltighet.
- Tillämpliga riskgränser.

Risk Guard ska kunna avvisa en order med en tydlig, maskinläsbar anledning.

### 19.4 Capital Contract

En gemensam kapitalmodell definierar uttryckligen:

- Cash balance.
- Reserverat kapital.
- Kapital bundet i Spot.
- Futures initial margin.
- Futures maintenance margin.
- Orealiserad PnL.
- Realiserad PnL.
- Avgifter.
- Funding.
- FX-värdering.
- Total equity.
- Available equity.
- Total exposure.

Modellen bestämmer hur posterna aggregeras utan dubbelräkning.

### 19.5 Ledger och reconciliation

Ekonomiska händelser är spårbara genom:

- Unik händelseidentitet.
- Order/fill-referens.
- Konto.
- Instrument.
- Valuta.
- Belopp.
- Händelsetyp.
- Tidpunkt.
- Idempotency key.
- Bokföringsstatus.

Order, fills, positioner och kontobalanser ska kunna stämmas av, och
skillnader upptäcks och rapporteras
(`backend/scripts/futures_paper_reconcile.py` för futures). Ingen dold
korrigering av balans får användas för att få tester att passera.

### 19.6 Versionshantering

Gemensamma datakontrakt versionshanteras. Om ett kontrakt ändras:

1. Identifiera konsumenterna.
2. Dokumentera bakåtkompatibilitet.
3. Uppdatera relevanta tester.
4. Bestäm PR-beroenden.
5. Bestäm deploymentordning.

Ingen konsument får anta att ett nytt fält finns i produktion innan dess
producent är driftsatt. En migration som en release läser körs före releasen
(som migration 112 före `a97b58cb`).

### 19.7 Ägarskap

Samordnaren anger exakt en ansvarig kodagent för varje delad modul. Vid
ändringar i ett delat gränssnitt godkänner berörda agenter
integrationskontraktet före implementation.

---

## 20. Acceptanskriterier och säkerhetstester

Ingen handelsfunktion godkänns enbart för att enskilda unit tests passerar.
Systemet testas både som komponenter och som sammanhängande handelsflöde.

### 20.1 Venue-integritet

Bevisa att:

- Kraken-data inte kan bli OKX-orderpris.
- OKX Spot-data inte kan bli futures-orderpris.
- Fel instrument avvisas.
- Saknad proveniens avvisas.
- Stale prices avvisas.
- Ingen automatisk fallback mellan venues förekommer.

### 20.2 Kapitalintegritet

Bevisa att:

- Samma kapital inte kan reserveras två gånger.
- Spot och Futures delar kapital enligt godkänd modell.
- Margin reserveras korrekt.
- Margin frigörs korrekt.
- Avgifter påverkar rätt saldo.
- Funding påverkar rätt saldo.
- Förluster minskar equity korrekt.
- FX-värdering inte skapar fiktivt kapital.
- Samtidiga order inte kan kringgå kapitalgränser.

### 20.3 LONG/SHORT

Bevisa att:

- OPEN LONG fungerar.
- OPEN SHORT fungerar.
- INCREASE fungerar.
- REDUCE fungerar.
- CLOSE fungerar.
- Partial fills fungerar.
- Partial closes fungerar.
- Ingen implicit positionsvändning sker.
- Ingen SHORT kan öppnas i Spot.
- Orderriktning är korrekt.

### 20.4 Futures-risk

Bevisa att:

- Maximal hävstång respekteras.
- Maintenance margin beräknas enligt dokumenterad modell.
- Likvidationsvillkor fungerar.
- Funding inte dubbelbokförs.
- Otillräcklig marginal blockerar riskökning.
- Risk Guard räknar in befintlig Spot-exponering.
- Skyddande stängning inte felaktigt ökar exponeringen.
- Stale marknadsdata hanteras säkert.

### 20.5 Återstart och idempotens

Bevisa att:

- En omstart inte duplicerar en order.
- En retry inte duplicerar en fill.
- Funding inte debiteras två gånger.
- Likvidation inte sker två gånger.
- Ofullständiga händelser kan återhämtas.
- Ledger och positioner kan stämmas av.
- Dubbla workers inte orsakar dubbel exekvering.

### 20.6 Agentbehörigheter

Bevisa att:

- Futures är avstängt som standard.
- SHORT kräver uttryckligt tillstånd.
- AI inte kan utöka egna behörigheter.
- Strategy Evolution inte kan aktivera futures.
- Champion-promotion inte ger handelsbehörighet.
- Återkallad entry-behörighet respekteras.
- Riskreducerande operationer kan hanteras säkert.

### 20.7 Regressionstester

Befintliga funktioner verifieras:

- Kraken Spot PAPER.
- Agentcykler.
- Realtime Execution.
- Learning.
- Research.
- Strategy Lab.
- Paper Shadow.
- API-kontrakt.

Testomfattningen är proportionerlig mot ändringen, men kritiska handels- och
kapitalinvarianter hoppas aldrig över. Ett test skippas, karantänsätts eller
försvagas aldrig för att få CI grönt (`docs/backend-tests.md`).

### 20.8 Realistisk verifiering

Använd:

- Deterministiska fixtures.
- Integrationstester.
- Databastester.
- Felinjektion.
- Återstartstester.
- PAPER end-to-end-tester.

Stora historiska backtester startas inte för att bevisa att exekveringsmotorn
fungerar.

### 20.9 Acceptansmatris

Varje etapp har en testmatris. Resultat fylls bara i med faktiskt
testunderlag. **Inget testresultat antas vara godkänt på förhand.** Ett
testresultat i CI bevisar beteendet i kod, inte i drift.

| Krav | Test | Resultat (2026-10-25) | Evidens |
| --- | --- | --- | --- |
| Venue-integritet, SPOT | Fel börs, marknadstyp eller instrument avvisas före exekvering | Godkänt i CI | P1/P2-testerna (`docs/multi-venue-inventory.md`, "ExecutionContext (P1)" och "Börsidentitet och proveniens (P2)") |
| Venue-integritet, OKX-order | Kraken-pris kan inte bli OKX-orderpris | Ej verifierad: ingen OKX-orderkedja finns | — |
| Kapital | Ingen dubbelreservation, SPOT ser futures-margin och -förlust | Godkänt i CI | P3-testerna |
| Risk Guard | Gemensam exponering och futures-marknadsrisk | Godkänt i CI | P3/P4-testerna |
| Futures | LONG/SHORT-operationer, stop-loss/take-profit utan flagga och behörighet | Godkänt i CI (PostgreSQL) | Fas C- och P5-testerna |
| Läsare | SPOT-läsare ser aldrig FUTURES-rader | Godkänt i CI | `test_market_type_readers.py` (P6) |
| Idempotens | Retry utan dubletter | Godkänt i CI för futures-motorn | Fas C-testerna |
| Kraken Spot | Ingen regression | Godkänt i CI vid varje P-steg; driftsatt utan rapporterade fel | VPS-rapporter per release |
| Drift | Futures-flödet end-to-end i PAPER | Ej verifierad: futures-workern är installerad men inte startad (P10) | — |

---

## 21. Driftsättning, rollback och aktivering

TradingCenter använder versionsbaserade releases och individuella
systemd-tjänster. Målet är ett kontrollerat releaseflöde som bara uppdaterar
berörda komponenter. Den gällande proceduren står i
`docs/staged-backend-release.md`, `docs/worker-release-operations.md`
(`deploy/worker_release_switch.py`), `docs/api-release-operations.md`
(`deploy/api_release_switch.py`) och `docs/manual-vps-deploy.md`.

### 21.1 Före deployment

Kontrollera:

1. Aktuell `main`.
2. Godkänd PR.
3. CI-resultat.
4. Aktiva tjänsteversioner.
5. Påverkade tjänster.
6. Python-beroenden.
7. Databasmigreringar.
8. Befintliga öppna positioner.
9. Ofärdiga order.
10. Pågående workers.
11. Behörigheter.
12. Feature flags.
13. Backupstatus.
14. Rollback-plan.

### 21.2 Releaseförberedelse

Releaseprocessen ska kunna:

- Skapa versionsbaserad release.
- Installera beroenden isolerat.
- Validera konfiguration.
- Kontrollera migrationer.
- Köra relevanta tester.
- Identifiera berörda tjänster.
- Förhindra dubbla workers.
- Säkerhetskopiera systemd-drop-ins.

### 21.3 Aktiv deployment

Endast uttryckligen godkända tjänster uppdateras. Om en release kräver att
PAPER pausas:

- Kontrollera öppna positioner och order först.
- Säkerställ en plan för skyddande exits.
- Pausa enbart vad som behövs (`docs/paper-entry-pause.md`).
- Uppdatera tjänster i korrekt ordning.
- Starta inte dubbla instanser.
- Kontrollera tjänsternas hälsa.
- Återuppta PAPER först efter godkända kontroller.

En lyckad systemd-start räcker inte som verifiering.

### 21.4 Efter deployment

Verifiera:

- Aktiv release.
- Tjänstehälsa.
- Databasanslutning.
- Marknadsdatakvalitet.
- Risk Guard.
- Agentcykler.
- Orderköer.
- PAPER-status.
- Feature flags.
- Fel- och varningsloggar.

Om relevant genomförs en kontrollerad end-to-end-verifiering utan att nya
handelsbehörigheter aktiveras.

### 21.5 Rollback

Rollback-planen anger:

- Föregående verifierad release.
- Vilka tjänster som återställs.
- Hur migrationer påverkar kompatibilitet.
- Hur aktiva positioner skyddas.
- Hur orderköer hanteras.
- Hur workers återstartas utan dubbel exekvering.
- Hur systemet verifieras efter återställning.

En kodrollback förutsätter aldrig att en genomförd databasändring är
reversibel. Migrationerna 108–112 är additiva; en release före en migration
kan köras mot den nya schemat, men inte tvärtom.

### 21.6 API-verified

Historiskt (2026-10-22): inventeringen visade att API:et körde `b1bca989`
medan `api-verified` sade `dd6b6f13`.

Aktuellt: PR #428 lade till ett adopt-steg för att rätta pekaren till den
release som faktiskt körs, och `api_release_switch.py` sätter `api-verified`
vid varje `API_RELEASE_VERIFIED`. Avvikelsen är därmed hanterad i verktyget.
Aktuellt (2026-10-25): bekräftat med inventory run 40142603807 (#90,
2026-10-24 23:24Z): `api-verified=445395f7` = den körande releasen,
`api_verified_matches_running=yes`, rollback `c73a93a3`.

### 21.7 Fyra separata godkännanden

Fyra skilda tillstånd:

**A. Implementation färdig.** Kod och tester finns.

**B. Merge godkänd.** Ägaren har granskat och godkänt sammanslagning till
`main`.

**C. Deployment godkänd.** Ägaren har godkänt driftsättning på VPS. En
migration godkänns separat.

**D. Handelsaktivering godkänd.** Ägaren har separat beslutat att specifika
agenter får använda specifika venues, instrument och positionsriktningar.

Inget tidigare godkännande ger automatiskt rätt till nästa steg.

### 21.8 Feature flags

Alla OKX Futures-flaggor förblir avstängda tills ett separat beslut har
fattats. Driftsättning får inte aktivera Futures bara för att kod, migrationer
eller tjänster har installerats.

---

## 22. Strategy Lab, Advisor, Learning och långsiktig autonomi

Multi-venue-utvecklingen integreras med TradingCenters befintliga AI- och
forskningsfunktioner. Den skapar ingen parallell research- eller
learningplattform.

### 22.1 Strategy Lab

**Mål:** Strategy Lab ska kunna arbeta med Kraken Spot, OKX Spot, OKX Futures
LONG och OKX Futures SHORT.

**Aktuellt läge:** Strategy Lab:s förslag valideras som long-only Kraken Spot
(`strategy_lab_spec.py`, `docs/strategy-lab-ai-discovery.md`) och testas på
BTC/USD och ETH/USD. Att utöka det till OKX och SHORT är ett eget, ej numrerat
arbete. Det kräver ägarens beslut och ändras inte av den här planen.

Strategiförslag ska identifiera:

- Venue.
- Market type.
- Instrument.
- Timeframe.
- Position side.
- Strategiregler.
- Riskparametrar.
- Datakälla.
- Relevanta kostnadsantaganden.

### Autonom strategiutveckling

Målflödet är:

1. AI identifierar en möjlighet eller ett problem.
2. AI formulerar en hypotes.
3. Strategin specificeras i ett validerbart format.
4. Ägarens godkännande hämtas där arbetsflödet kräver det.
5. Strategin byggs eller konfigureras.
6. Research Hub testar.
7. Resultat analyseras.
8. Learning får återkoppling.
9. Ny kandidat kan föreslås.
10. Promotion sker endast enligt Evidence Policy.

Befintliga implementationssteg och godkännandekrav återanvänds.

### 22.2 Strategy Advisor

Strategy Advisor ska kunna analysera:

- Inaktiva agenter.
- Förlustdominerade strategier.
- Felaktiga marknadsantaganden.
- Bristande likviditet.
- Spread och slippage.
- Regimproblem.
- LONG/SHORT-skillnader.
- Venue-specifika resultat.
- Valideringsproblem.

Advisor skiljer mellan problem i strategin, i datakvaliteten, i
orderexekveringen, i Risk Guard och i infrastrukturen. En strategi får inte
ändras för att kompensera för ett tekniskt fel som först borde åtgärdas.
Advisor-vägar som ändrar PAPER/LIVE, Risk Guard, genomer eller Champions får
inte läggas till (`AGENTS.md`).

### 22.3 Learning Worker

Learning fortsätter använda tidigare erfarenheter. Vid utökning till OKX
separerar lärandet evidens efter:

- Venue.
- Market type.
- Instrument.
- Position side.
- Timeframe.
- Strategigeneration.
- Marknadsregim.
- Exekveringsmodell.

Resultat från Kraken Spot får användas som kompletterande forskningsunderlag,
men räknas inte automatiskt som verifierad OKX-evidens.

Learning får inte ändra:

- Globala Risk Guard-gränser.
- Handelsbehörigheter.
- LIVE/PAPER-läge.
- Futuresaktivering.

Aktuellt: sedan P6 läser learning bara SPOT-rader. Learning från futures är
inte påbörjad.

### 22.4 Research Hub

Research Hub är fortsatt den centrala valideringsmotorn. Inga dubblerade
backtesting-system byggs utan verifierat behov. Futures-validering (P8c2)
återanvänder walk-forward, checkpoints och challenger-grinden. Den
valideringsordning som gäller:

**Replay → Purged Walk-Forward → Regime Safety → PAPER Shadow → Champion**

### 22.5 PAPER Shadow

PAPER Shadow ska kunna utvärdera nya strategier utan att påverka den aktiva
handelsmotorn. För varje Shadow-resultat ska det framgå:

- Venue.
- Instrument.
- Market type.
- Position side.
- Strategigeneration.
- Kostnadsmodell.
- Kapitalantaganden.
- Riskmodell.
- Testperiod.
- Evidensstatus.

Shadow får inte skapa verkliga eller operativa futures-order.

### 22.6 Capability Center

Capability Center får identifiera tekniska brister som hindrar forskning och
exekvering. AI-baserade reparationer får inte kringgå:

- Kodägargränser.
- Säkerhetsregler.
- Risk Guard.
- Mergegodkännande.
- Behörighetskontroller.
- VPS-avgränsning.

Större reparationer går genom separata PR:er med tester
(`docs/capability-center.md`).

### 22.7 AI-kostnader

AI-kostnader hålls separata från handelsresultat. Agenternas trading-PnL
avspeglar handelsvinster, handelsförluster, handelsavgifter, slippage och, där
det är relevant, funding. AI-kostnader är driftskostnader och blandas inte in
i trading-PnL (`docs/okx-cutover-and-ai-trading-pnl.md`).

### 22.8 Strategiers självutveckling

Autonom strategiutveckling får:

- Föreslå parameterändringar.
- Föreslå nya indikatorer.
- Identifiera nya regimer.
- Föreslå nya instrument.
- Testa LONG- och SHORT-hypoteser.
- Analysera historiska resultat.
- Förbättra strategier inom godkända ramar.

Den får inte:

- Aktivera en ny börs.
- Ändra globala riskgränser.
- Tilldela sig själv SHORT-behörighet.
- Aktivera Futures.
- Ändra LIVE/PAPER.
- Promovera en strategi utan godkänd evidens.
- Ändra säkerhetskod utanför godkänt arbetsflöde.

### 22.9 Framtida forskning

När multi-venue-infrastrukturen fungerar ska TradingCenter kunna undersöka:

- Hur en strategi presterar på flera venues.
- Skillnader mellan Spot och Futures.
- LONG kontra SHORT i olika marknadsregimer.
- Kapitalutnyttjande.
- Likviditetsförändringar.
- Fundingeffekter.
- Exekveringskostnader.
- Strategiers robusthet över tid.

Förbättringarna sker inom befintlig Research-, Advisor- och
Learning-arkitektur. Ingen storskalig historisk körning startas utan tydligt
syfte, resursbedömning och godkännande.

---

## 23. Samlad PR- och integrationsordning

**P-numren nedan är de som faktiskt används** i commits, PR:er och
`docs/multi-venue-inventory.md`, avsnitt 6, sedan 2026-10-22. Den
kompletterade planens förslag till P-numrering (P1 venue, P2 kapital/FX, P3
Fas C, P4 OKX Spot, P5 migrationer, P6 end-to-end, P7 research, P8 UI, P9
deploymentautomation, P10 PAPER Shadow, P11 behörigheter) krockade med de
redan använda numren. Den har därför inte införts. Dess arbeten är
inplacerade nedan, och arbeten utan motsvarighet står som ej numrerade.
P-nummer tilldelar inte GitHub-PR-nummer eller migrationsnummer.

### Genomförda och pågående steg (verifierat 2026-10-25)

| Steg | Innehåll | PR | Migration | Läge |
| --- | --- | --- | --- | --- |
| P0 | Inventering och ägarmatris | #427 | — | Klar; inventory-körningar 2026-10-22 och #90 (2026-10-24 23:24Z) |
| P1 | `ExecutionContext`, spärr mellan beslut och order (SPOT) | #429 | — | Mergad och driftsatt |
| P2 | Börsidentitet och proveniens på beslut, risk och order; `fx_observations` | #438 | 109 | Mergad, migration körd, driftsatt |
| P3 | Gemensamt fritt kapital och alla befintliga skydd på futures-ökningar | #442 | — | Mergad och driftsatt |
| P4 | Futures-marknadsrisk (spread, slippage, funding, likvidationsavstånd) | #444 | — | Mergad och driftsatt |
| P5 | Futures stop-loss/take-profit och fill-koppling till marknadssnapshot | #445 | 110 | Mergad, migration körd, driftsatt |
| P6 | Marknadstypsfilter i alla läsare av trades, episoder och fills | #446 | — | Mergad och driftsatt |
| P7 | OKX-historik (tabeller och import) | #447 | 111 | Mergad, migration körd, driftsatt; BTC och ETH X-Perps importerade 2026-10-25 (ägarens godkännande) |
| P8a | Börs och marknadstyp på strategier; ingen futures-Champion | #448 | 112 | Mergad, migration körd, driftsatt |
| P8b | Backtestavgift per börs | #449 | — | Mergad och driftsatt |
| P8c1 | Futures-backtestmotor LONG/SHORT | #450 | — | Mergad och driftsatt |
| P8c2 | Futures-validering (walk-forward, checkpoints, grind) | #451, #453, #454 | — | Mergad (`24c9a47c`; v2 `e7333766`); manuellt skript, ingen driftsatt tjänst; körd manuellt två gånger 2026-10-25, grinden inte godkänd för `37cb374d` |

Fas C mergades före P-ordningen (PR #424). Migration 108 kördes 2026-10-24.

### Återstående numrerade steg

| Steg | Innehåll | Beror på | Motsvarar i kompletteringen |
| --- | --- | --- | --- |
| P9 | API- och gränssnittsfält: börs, instrument, LONG/SHORT, margin, likvidation, prisernas ålder (sv/en) | P2, P5 | "UI och observability" |
| P10 | Systemd-enhet för futures-workern (installerad, inte startad) med watchdog; apt-fixen i `capability-repair-agent.yml`. Verktyget för worker-releaser finns redan (`worker_release_switch.py`). Mergad (PR #466, `4ed60348`) och driftsatt 2026-10-25, enheten installerad men inte startad (flaggan `PAPER_FUTURES_WORKER_ENABLED`, som `PAPER_FUTURES_EXECUTION_ENABLED` kräver); start är ägarens separata beslut. | P5 | "Deploymentautomation och rollback" (delvis) |
| P11 | Börs per agent via utökning av `agent_trading_permissions`, per-agent-börs i colony, kassa per valuta (FX-alternativ A). Aktiveras inte förrän verifierad. | P1–P3, ägarbeslut | Del av "Kapital- och valutavärderingskontrakt" och förutsättning för "Eventuellt agentbehörighetsbeslut" |

### Arbeten från kompletteringen som ännu inte är numrerade

Numreras först efter ägarens beslut, en i taget, och placeras i ordningen
efter sina beroenden:

| Arbete | Innehåll | Beror på |
| --- | --- | --- |
| FX-källa | Beslut och implementation av USDC/USD-källa och fallback för aggregeringen (avsnitt 17) | Ägarbeslut |
| OKX Spot PAPER | Egen OKX Spot-orderkedja per agent (avsnitt 18); ersätter den globala omställningens normalisering | P1, P2, P3, P11, FX-källa |
| End-to-end-verifiering | Futures och OKX Spot från beslut till fill i PAPER, under watchdog, med ren avstämning | P10, OKX Spot PAPER |
| Futures-learning och PAPER Shadow | LONG/SHORT-learning och Shadow-jämförelse för futures-strategier; promotion-verifiering | P8c2, P10 |
| Futures-resultat och SHORT-strategier (ägarens beslut 2026-10-25) | A: futures-resultat i egen tabell (PR #468, migration 113 körd och API driftsatt 2026-10-25, Barbros v2-resultat inläst); sedan knowledge-rättningen; B1: härledda kandidater med stop-loss ur parkerade SHORT-idéer med regler (i repot, `derive_futures_short_candidates.py`); B2: handskrivna SHORT-strategier (ägarens två strategier som `v1-approx`, i repot, `create_futures_short_strategies.py`; motorn v2 med swing-stopp, delutgång, låst stopp, trailing, två-i-rad och risk-% i repot, ägarens strategier som `v2-full`; 1d- och 15m-historik importeras efter ägarens beslut); B3: Strategy Lab-förslag med SHORT för en futures-profil. Godkänt som arbete, utan P-nummer | P8c2 |
| Strategy Lab för OKX/SHORT | Förslag och specar med börs, marknadstyp och sida (avsnitt 22.1); delvis B3 ovan | P8c2, ägarbeslut |
| Behörighetsbeslut | Eventuell futures- eller SHORT-behörighet för en enskild agent | Allt ovan, nytt ägarbeslut |

### Arbetsprinciper

- Samordnaren identifierar befintlig implementation innan en ny PR skapas.
- Ingen dubbelimplementation av Fas C.
- Delade kontrakt fastställs innan parallella ändringar.
- Varje PR har tydlig ägare.
- Varje PR innehåller relevanta tester.
- Ägaren godkänner merge.
- Ägaren godkänner deployment separat.
- Ägaren godkänner handelsaktivering separat.

### Dokumentation efter varje avslutad etapp

Uppdatera i samma commit som ändringen (`AGENTS.md`):

- Masterplanen, när en plan- eller statusuppgift här slutar stämma.
- Inventeringsrapporten.
- Futures-arkitekturdokumentet.
- Integrationsspecifikationen (kontraktsavsnitten i inventeringen).
- Relevanta driftinstruktioner.

Rapportera:

1. Vad som ändrades.
2. Vilka PR:er som skapades.
3. Vilka tester som kördes.
4. Vilka migrationer som krävs.
5. Vad som är mergat.
6. Vad som är driftsatt.
7. Vad som är verifierat i aktiv drift.
8. Vad som fortfarande är avstängt.
9. Kvarstående risker.
10. Nästa rekommenderade arbetssteg.

---

## 24. Slutliga principer och målbild

TradingCenter utvecklas stegvis till ett autonomt multi-venue-system utan att
den befintliga handels- och lärandeplattformen bryts sönder.

### Grundläggande säkerhetsprinciper

1. Rätt venue för varje exekverbar order.
2. Rätt instrument och marknadstyp.
3. Rätt marknadspris.
4. Korrekt kapital- och valutavärdering.
5. Inget dubbelräknat kapital.
6. Ingen otillåten hävstång.
7. Ingen implicit positionsvändning.
8. Ingen oavsiktlig Futures- eller SHORT-aktivering.
9. Ingen LIVE-aktivering.
10. Inga dubbla order eller fundinghändelser.
11. Ingen manipulation av agenternas historiska evidens.
12. Ingen autonom ändring av globala riskgränser.
13. Ingen okontrollerad deployment.
14. Inga förändringar av andra VPS-projekt.
15. Ingen merge utan ägarens godkännande.

### Teknisk målbild

När utvecklingsplanen är färdig ska TradingCenter kunna:

- Analysera Kraken och OKX oberoende.
- Handla Kraken Spot i PAPER.
- Handla OKX Spot i PAPER.
- Hantera OKX Futures LONG i PAPER.
- Hantera OKX Futures SHORT i PAPER.
- Simulera realistiska handelskostnader.
- Bokföra margin, funding och likvidation korrekt.
- Kontrollera gemensam kapitalexponering.
- Lära av marknadsspecifika resultat.
- Utveckla nya strategier genom Strategy Lab.
- Utvärdera dem med Research Hub.
- Förbättra dem genom Advisor och Learning.
- Validera dem i PAPER Shadow.
- Hantera Champion-status enligt Evidence Policy.
- Visa handelns och forskningens status i UI.
- Driftsätta förändringar med verifierade säkerhetskontroller och rollback.

### Framgångskriterium

Projektet är inte färdigt bara för att kod finns, PR:er är mergade eller
tjänster startar. Det är färdigt för en viss funktion när:

- Funktionen är implementerad.
- Relevanta tester passerar.
- Integrationskontrakten uppfylls.
- Befintliga funktioner inte har fått kända regressioner.
- Migrationer är korrekt hanterade.
- Funktionen är verifierad i avsedd miljö.
- Riskkontroller fungerar.
- Drift och rollback är kontrollerade.
- Ägaren har fattat de godkännandebeslut som krävs.

**Slutmål:** Ett stabilt, säkert och självlärande TradingCenter som forskar och
handlar över Kraken och OKX med korrekt prisproveniens, verklighetstrogen
PAPER-bokföring, kontrollerad risk och tydligt avgränsade AI-behörigheter.

**LIVE förblir avstängt.**

**Ingen ny börs, futuresfunktion eller SHORT-behörighet aktiveras
automatiskt.**

**Ägaren behåller alltid kontrollen över merge, deployment, riskgränser och
handelsbehörigheter.**
