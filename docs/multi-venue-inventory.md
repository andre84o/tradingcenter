# Multi-venue: verifierad nulägesrapport och integrationsordning (P0)

Status: **levande statusrapport. Aktuellt (2026-10-25): P1–P7, P8a, P8b och
P8c1 är mergade till `main` och driftsatta; P8c2 är mergad (PR #451,
`24c9a47c`, med #453 och #454, `e7333766`), är ett manuellt skript (ingen
driftsatt tjänst) och har körts manuellt två gånger 2026-10-25 (grinden inte
godkänd). LIVE är av, futures-exekveringsflaggorna är av, ingen agent har
futures- eller SHORT-behörighet och futures-workern är inte startad.
OKX-historiken är importerad (2026-10-25) och futures-avgifterna är satta.
Driften är bekräftad med `inventory` run 40142603807 (#90, 2026-10-24
23:24Z).** Se "1. Nuläge" och "6. Integrationsordning". Själva dokumentet
är dokumentation; det ändrar ingen handelslogik, inget schema och ingen
PAPER/LIVE-, Risk Guard- eller VPS-inställning.

Historiskt (2026-10-22): rapporten började som P0, etapp 0 i
`docs/multi-venue-masterplan.md`. Underlaget var en genomgång av koden på
`main` (`09741623`, efter Fas C-mergen `0f0ec8b7`) av åtta skrivskyddade
analysagenter, GitHub Actions-loggar och ägarens beslut 2026-10-22. Siffror
som `fil:rad` avser den committen och kan ha flyttat sig.

Märkningar (masterplanen avsnitt 16): **VERIFIED RUNNING** (bevisad i aktiv
VPS-drift av en loggad körning), **IMPLEMENTED** (finns i kod på `main`),
**IMPLEMENTED-NOT-WIRED** (koden finns men inget anropar den i drift),
**PLANNED**, **BLOCKED**, **UNKNOWN**. En gissning blir aldrig ett verifierat
faktum; det som inte är kontrollerat står som UNKNOWN eller "inte verifierat".

Källor för driften: **historiskt** verifierades driften med det skrivskyddade
läget `inventory` i "Deploy VPS", run 39838169618 (#80), 2026-10-22 19:13Z, på
`main` `e3743ebc` (`INVENTORY_OK`; inget hämtades, byttes, startades om,
migrerades eller skrevs); avsnittet "Historiskt: verifierad driftbild
2026-10-22" återger det. **Aktuella** driftuppgifter (2026-10-24/25) är
rapporterade av VPS-sessionen (brave-phoenix) efter varje byte, med lokala
VPS-tider (CEST), och **bekräftade** av det skrivskyddade `inventory`-läget,
run 40142603807 (#90), 2026-10-24 23:24Z, på `main` `e7333766`
(`INVENTORY_OK`); se "Verifierad driftbild 2026-10-24 23:24Z". Senaste
bekräftelse: run 40215130154 (#109), 2026-10-25 17:10Z, på `main` `c9ebc10c`
(`INVENTORY_OK`); se "Verifierad driftbild 2026-10-25 17:10Z".

## Ägarens beslut 2026-10-22

1. **Kraken och OKX ska kunna arbeta samtidigt** (Kraken Spot, OKX Spot,
   senare OKX Futures LONG/SHORT). Ingen agent använder ett pris från en annan
   börs, marknadstyp eller ett annat instrument än orderns. Samtidig handel
   aktiveras först när det är tekniskt verifierat.
2. **Valutaväxling separeras från orderpriser.** OKX-exekvering ska vara
   oberoende av Krakens prisström. Växling får aldrig ersätta OKX:s egna
   bid/ask, mark- eller kontraktspriser. Se "Valutaväxling (USDC/USD)".
3. **Futures omfattas av samtliga befintliga riskskydd** (daglig förlust,
   drawdown, cooldown, PROBATION, gemensam exponering) plus de
   futures-specifika. Ingen gräns höjs; inget futures-, SHORT- eller LIVE-läge
   aktiveras.
4. **P0 är godkänd**; P1–P11 skapas inte samtidigt, och nästa steg godkänns
   först när P0 är klar.
5. **Beroendestyrt arbete** med en ägare per PR, enligt ägarmatrisen nedan.
6. **Bevara det som fungerar**: Fas B och C byggs inte om; Kraken Spot,
   historiska forskningsresultat, Agent #1:s lärande och riskgränserna
   bevaras; ingen omkörning av flerårig historik utan separat beslut.
7. **Före futures-aktivering** verifieras: skyddande stängning fungerar även
   när behörigheter återkallats, migreringsordning, kapitalreservation,
   likvidation, funding, stop-loss och take-profit. Migration 108 kräver
   separat godkännande innan den körs på VPS:en.

## Ägarens beslut 2026-10-27

Givna i chatt till kodagenten 2026-10-27. Punkt 1–4 är inte implementerade; punkt 5 (OKX-arkivet), 6 (stående beslut), 7 (#364 i Shadow) och 8 (entrypointen) är genomförda. Punkt 1–2 ändrar
masterplanens riktning på två punkter och ska föras in där i en egen
dokument-PR efter ägarens ok. Konsekvenser och ordning:
`docs/self-improving-system-plan.md`, avsnitt 6b och 6c.

1. **Bara OKX-avgifter i hela systemet.** Kraken är enbart candle-källa
   (OKX saknar historiken 2019–2020). Se "Avgifter per börs i backtest
   (P8b)".
2. **WebSocket och API i PAPER och LIVE byter från Kraken till OKX.** OKX
   blir den enda exekveringsbörsen (Spot och Futures); Kraken Spot PAPER
   avvecklas kontrollerat när OKX Spot PAPER är verifierad. Detta ersätter
   masterplanens "Befintlig Kraken Spot PAPER ska fortsätta fungera"
   (avsnitt 1), "Ersätta Kraken med OKX" i avsnitt 14 och den parallella
   OKX Spot-kedjan i avsnitt 18. Venue-integriteten (avsnitt 2) gäller
   oförändrat. LIVE förblir avstängt och oimplementerat. Öppet att besluta:
   om den gamla globala omställningens adapter återanvänds (ja, adaptern;
   nej, USD-värderingen via Kraken-FX).
3. **Kontovalutan är USDC i hela systemet.** USD finns bara som historik
   före bytet och som visning; ingen FX i order eller bokföring. Stänger
   avsnitt 17:s öppna FX-fråga.
4. **Första Shadow-kandidatens klocka räknar Kraken-dagarna**, märkta per
   venue; ingen omstart vid bytet till OKX.
5. **OKX-candlar arkiveras löpande från nu** (OKX erbjuder ~3 månader
   bakåt): stängda candlar append-only till `venue_historical_candles` och
   funding till `venue_funding_history`, samma kontrakt som P7-importen.
   `docs/self-improving-system-plan.md`, S0b.
6. **Stående: kodagenten mergar sina egna gröna PR:er och driftsätter dem
   på VPS:en när det behövs**, enligt de dokumenterade procedurerna, och
   dokumenterar det i en uppföljande docs-PR som den också mergar. Undantag
   som fortfarande kräver ägarens beslut varje gång: LIVE, handelsflaggor
   och vilande workers, behörigheter, riskgränser, `.env`,
   `--long-range-approved` och ägarens egna steg. `AGENTS.md`, "Owner's
   standing decision 2026-10-27".

7. **"Kör på 364": strategi #364 Anna Lindqvist blir den första
   Shadow-kandidaten i `docs/self-improving-system-plan.md`.** Utfört av
   VPS-sessionen med operatörsvägen `operator-manual-challenger-v1`
   2026-10-27 14:28:53Z: Challenger `20517f53-3c4f-4d31-8b09-82ed0870cee1`
   (strategiversion `255c1fbf-4057-406f-9627-e9523790c403`, `source_kind =
   manual`, evidensfingeravtryck `8f4efb10…`); PAPER Shadow-körning
   `d56421dd-c926-4a61-a8e6-10b4d70a9ade` startad 14:29:40Z
   (`paper-shadow-v1`, horisont 240 min, golv 192 observationer). Ingen
   PAPER-, Risk Guard- eller LIVE-behörighet.
8. **Ominstallation av deploy-entrypointen delegerad till VPS-sessionen**
   (2026-10-27, den här gången). VPS-sessionen saknar sudo för `install`
   till `/usr/local/sbin`, så **ägaren installerade om den själv** som root
   samma dag; `verify` gav `VERIFY_OK bdc1cdc4…`, filen är byte-identisk
   med `deploy/tradingcenter-deploy` på `3be6ad00`/`bdc1cdc4`. Bekräftad av
   inventory #117.

## 1. Nuläge

Aktuellt per 2026-10-25. Driftraderna är rapporterade av VPS-sessionen
(brave-phoenix) och bekräftade med `inventory` run 40142603807 (#90,
2026-10-24 23:24Z) där inget annat sägs; tider är VPS-lokala (CEST) om de
inte är märkta Z.

| Funktion | Märkning | Belägg |
| --- | --- | --- |
| Fas C mergad till `main` | **VERIFIED** (GitHub) | PR #424, merge `0f0ec8b7` 2026-10-22 16:03Z; Backend tests run 39810627813 grön på merge-committen |
| P0–P8c1 mergade till `main` | **VERIFIED** (GitHub) | #427 P0-dokumentation (`92cc75a9`); #428 `api_release_switch.py adopt` + inventory-kontroller (`c0b19204`); #429 P1 ExecutionContext (`2f581d58`); #438 P2 börsidentitet, migration 109 (`5996a6f1`); #442 P3 gemensamt kapital (`982d847c`); #444 P4 futures marknadsrisk (`3ef6cc71`); #445 P5 futures SL/TP, migration 110 (`fdb8f7b5`); #446 P6 marknadstypsfilter (`e8a239f8`); #447 P7 OKX-historiktabeller + importskript, migration 111 (`a7810056`); #448 P8a strategiers börsidentitet + futures-Champion-spärr, migration 112 (`a97b58cb`); #449 P8b backtestavgift per börs (`3b3c80cd`); #450 P8c1 futures-backtestmotor (`c5e6802f`) |
| P8c2 (futures-validering via skript: walk-forward, checkpoints, grind) | IMPLEMENTED; **mergad (PR #451, `24c9a47c`; #453 kortare testfönster; #454 fönsterrader v2, `e7333766`)**; manuellt skript, ingen driftsatt tjänst | Bara `backend/scripts/validate_futures_candidate.py` läser OKX-historiken och futures-motorn. Körd manuellt två gånger 2026-10-25 (v1 från `0ca951df`, v2 från `e7333766`, båda låsta men inte aktiverade) på `37cb374d`; grinden inte godkänd, se "Futures-validering (P8c2)" |
| API | **Aktuellt: `a36d8ce8`** (PR #528, PAPER Shadow-ledgern), aktiverat 2026-10-28 14:51:57Z (`tc-api-activate`; sviten på en kopia 19 919 passerade, 260 överhoppade; låst; `/health` 200) efter migration 120. Före det `3a153ef5` (PR #527, första Championens aktivering) 14:38:45Z (sviten 19 910 passerade; låst). Före det `257d4d42` (PR #525), aktiverat 2026-10-28 13:31:18Z (`tc-api-activate`; sviten 19 910 passerade; låst). Före det `82f43512` (PR #523, cachefix), aktiverat 2026-10-28 11:55:51Z (`tc-api-activate`; sviten 19 908 passerade; låst; `/health` 200). Före det `911ddd73` (PR #521, SMC), aktiverat 2026-10-27 21:19:38Z av VPS-sessionen (`tc-api-activate`; sviten på en kopia 19 903 passerade; låst; `/health` 200). Kvällens steg före det, alla med `tc-api-activate`: `a8a641a3` (PR #520) 21:03:42Z, `227cbfad` (PR #519) 19:23:24Z, `d153b87d` (PR #518) 19:14:40Z, `6b5a8474` (PR #517, SMA200) 18:41:01Z. Före det: **Aktuellt: `dbfcb5ec`** (PR #515, diagrammets indikatorer), aktiverat 2026-10-27 18:05:54Z av VPS-sessionen (`tc-api-activate`; sviten på en kopia 19 873 passerade, 0 fel; låst; `/health` 200, `NRestarts=0`, `FEE_MODEL=okx-fees-v1` i miljön). Före det: `005123a5` (PR #512/#513) 17:08:56Z, omstartad 17:12:06Z med `FEE_MODEL`. Före det: **Aktuellt: `aed331d4`** (PR #497: PAPER-delvinst bakom `PAPER_RESEARCH_PARTIAL_EXIT_ENABLED`, av), aktiverat 2026-10-26 av VPS-sessionen med `tc-api-activate` (`API_RELEASE_VERIFIED` 16:23:53Z) efter migration 115; sviten på en kopia 19787 passerade, 249 överhoppade, 0 fel; releasen låst; `/health` 200; `research_queue_jobs()` gav 383 jobb utan fel; flaggan inte satt i någon tjänsts miljö. Inte bekräftat med `inventory`. Före det: `04fd76ed` (PR #495: Bear Rally Short 1d med `bear-rally-features-v1`), aktiverat 2026-10-26 14:42:31Z av VPS-sessionen med `tc-api-activate` (`API_RELEASE_VERIFIED` 14:42:35Z); ingen migration, konfiguration eller beroende ändrad, inga `PROFILES`-nycklar borttagna; före aktiveringen laddade den riktiga kön (375 poster, de 8 v3-regim-posterna inräknade) med releasens kod i läsläge och `describe_profiles` visade `futures-short-bear-rally-1d` men ingen v3-regim-profil; sviten på en kopia 19780 passerade, 247 överhoppade, 0 fel; releasen låst strax före 14:42Z; `NRestarts=0`, `/health` 200, `api-verified` = `04fd76ed`, `research_queue_jobs()` gav 375 jobb och 85 batcher utan fel, 0 svar 503 efter bytet. Inte bekräftat med `inventory`. Före det: `12f1f7fb` (PR #492: pensionerade profiler, rättar köns 503), aktiverat 2026-10-26 10:49:02Z av VPS-sessionen med `api_release_switch` (`API_RELEASE_VERIFIED` 10:49:06Z, rollback `7d7e459a`); före aktiveringen laddade den riktiga kön (327 poster, de 8 v3-regim-posterna inräknade) med releasens kod i läsläge; sviten på en kopia 19759 passerade, 0 fel; releasen låst ca 10:48Z; `NRestarts=0`, `/health` 200, 0 svar 503 efter bytet. Inte bekräftat med `inventory`. Före det: `7d7e459a` (PR #490, Bearish Pullback Short; **gav 503 på varje `/v1/research/queue`-anrop från 10:19Z**, se "Bearish Pullback Short"), bytt 2026-10-26 10:14:17Z via Deploy VPS `deploy-api` (körning #113: `API_RELEASE_VERIFIED 7d7e459a…`, `DEPLOY_API_OK`, rollback `2f0aa406`); enligt VPS-sessionen `NRestarts=0`, `/health` 200, `api-verified` = `7d7e459a`, releasen låst ca 10:16Z; `load_candidates` ger `v8-4h` = `f3e9a574` och `v9-4h` = `5da53928`, inga v3-regim-profiler kvar. Inte bekräftat med `inventory`. Före det: `2f0aa406` (PR #488, Bearish Trend Short v3 + 1d-regim med RSI 30–70 / 20–80), bytt 2026-10-26 02:02:55Z via Deploy VPS `deploy-api` (körning #112: `API_RELEASE_VERIFIED 2f0aa406…`, `DEPLOY_API_OK`, rollback `4774b5d9`); enligt VPS-sessionen `NRestarts=0`, `/health` 200, `api-verified` = `2f0aa406`, releasen låst med `tc-release-lock` (ca 08:00Z); `load_candidates` i releasen ger `v6-4h` = `21409fb6` och `v7-4h` = `38e43691`, #376 och v3 oförändrade. Inte bekräftat med `inventory`. Före det: `4774b5d9` (PR #486, MFT A 4h Health SHORT v2, plus `beb5cbb2`: profillistan utan 15m-SHORT, undanlagda labbstrategier dolda), bytt 2026-10-26 00:57:39Z via Deploy VPS `deploy-api` (körning #111: `API_RELEASE_VERIFIED 4774b5d9…`, `DEPLOY_API_OK`, rollback `beb5cbb2`); enligt VPS-sessionen `/health` 200, `NRestarts=0`, `api-verified` = `4774b5d9`, releasen låst med `tc-release-lock`, `PROFILES` har `futures-mft-health-short-4h-v2`. Inte bekräftat med `inventory`. Före det: `beb5cbb2` (`api-verified` före bytet enligt VPS-sessionen; när API:t flyttades dit är inte angivet). Före det: `ad00b232` (per-sida-resultat och delade Quant-snapshots/snabbare RSI; `87cd9e39` hoppades över), bytt 2026-10-25 22:49:24Z av VPS-sessionen (`API_RELEASE_VERIFIED`, `/health` 200; sviten 19730 passerade, 0 fel; låst). Före det: `5be69766` (AI-kostnadstext från verklig avgift, ingen 15m-prioritering), bytt 2026-10-25 22:03:41Z av VPS-sessionen (`API_RELEASE_VERIFIED`, `/health` 200; hela sviten på en kopia 19728 passerade, 0 fel; releasen låst); via `d0b4466d` (tvåsidig MFT A 4h Health, SPOT PAPER vägrar `futures_risk`), 21:55:17Z (`API_RELEASE_VERIFIED`; sviten 19727 passerade, 0 fel). `describe_profiles` visar `futures-mft-health-long-4h` (long), `-short-4h` (short) och `-long-short-4h` (both). Inte bekräftat med `inventory` efter bytet. Före det: `6546012a` (PR #483, Overbought Fade v3 och tvåsidiga Trend LONG + SHORT), bytt 2026-10-25 16:59:07Z via Deploy VPS `deploy-api` (körning #108), releasen låst; `/health` 200, 0 fel (rapporterat av VPS-sessionen; **VERIFIED** av inventory #109: `api_verified = 6546012a` = körande, rollback `1b9ffbfa`). Före det samma dag: `1b9ffbfa` (PR #482, 16:42:21Z, #107), `2fcea6d4` (PR #481, 16:33:25Z, #106), `44f8ae16` (PR #480, 16:10:10Z, #105), `019f618c` (PR #479, 15:46:30Z, #104), `a2d38d9e` (PR #478, research-avgift, 15:22:17Z, körning #103), `f5c35156` (PR #476, 14:55:04Z, körning #101), `3178cedf` (körning #100). Tidigare: `7b9b9924` (PR #471, Research Hub-vyn för validerade strategier), bytt 2026-10-25 13:13:41Z via Deploy VPS `deploy-api` (körning #98, `API_RELEASE_VERIFIED`, `DEPLOY_API_OK`), rollback `f75a2cc7` (PR #469, bläddrad knowledge-skanning, API:t på den 13:01:15Z via `deploy-api` körning #97). Före det: `5a8598bc` (PR #468, futures-valideringsresultat), bytt 2026-10-25 12:48:15Z via Deploy VPS `deploy-api` (körning #96), rollback `4ed60348`; releasen låst med `tc-release-lock` efteråt; `/health` 200, 0 Traceback/`ValueError`. Workers står avsiktligt kvar på `4ed60348` (ingen worker-kod ändrad). Föregående: `4ed60348` (PR #466, P10, 11:13:13Z, körning #93),  `d4113848` (PR #462, 10:13 UTC, körning #92), `abcd9806` (PR #459, 01:46 UTC), dessförinnan `445395f7` (= `c5e6802f` + Strategy Lab BTC+ETH-committen). | `4ed60348`: rapporterat av deploy-körningen och VPS-sessionen (`/health` 200, 0 Traceback/`ValueError`); varje aktivering med `API_RELEASE_VERIFIED` sätter `api-verified` till den nya releasen, men inte bekräftat med `inventory` efter bytet. Före bytet **VERIFIED** (inventory #90, 2026-10-24 23:24Z): `api_verified=445395f7`, `api_verified_matches_running=yes`, `api_rollback_sha=c73a93a3`. Historik nedan. |
| Workers och watchdog | **Aktuellt 2026-10-28: alla workers på `a36d8ce8`** (PR #528): de tio vanliga 14:52:07–14:53:34Z, colony och realtime-execution 14:53:58–14:54:08Z efter cykeln 14:53:38Z, futures (inaktiverad) och knowledge med; alla aktiva tjänster cwd = `a36d8ce8`, `NRestarts=0`, 0 Traceback; colony-cykeln 14:55:00Z ren, paper-shadow-cykeln ren med `ledger_steps=0` (flaggan av). Via `3a153ef5` (PR #527): de tio vanliga 14:38:55–14:40:23Z, colony och realtime-execution 14:41:34–14:41:44Z efter cykeln 14:41:15Z; colony-cykeln 14:42:36Z och paper-shadow-cykeln 14:41:38Z rena. Watchdog enligt VPS-sessionen på `82f43512`. Före det: alla workers på `257d4d42` (PR #525): de vanliga 13:31–13:32Z, colony 13:34:03Z och realtime-execution 13:34:13Z, 0 Traceback, cykeln ren. Före det `82f43512` (PR #523, cachefix): de tio vanliga 11:56:01–11:57:28Z, colony 11:58:35Z och realtime-execution 11:58:44Z efter cykeln 11:58:15Z, futures (inaktiverad) och knowledge med; cykeln 11:59:36Z ren, 0 Traceback; watchdog kvar på `aed331d4`. Före det `911ddd73` (PR #521, SMC): de tio vanliga 21:19:48–21:21:16Z, colony 21:21:38Z och realtime-execution 21:21:48Z efter cykeln 21:21:18Z, futures (inaktiverad) och knowledge med; cykeln 21:22:48Z ren. Före det `a8a641a3` (PR #520): market-data, market-intel, quant, intelligence, learning, paper-shadow, research-review, okx-venue-observer, research och research-runner 21:03:52–21:05:21Z, colony 21:05:45Z och realtime-execution 21:05:54Z direkt efter en cykel, futures-enhetens drop-in (inaktiverad) och knowledge-daily/-weekly med; inga `plan`-blockerare, `NRestarts=0`, 0 Traceback, colony-cyklerna rena. Kvällens steg före det, i samma ordning: `227cbfad` (PR #519) 19:23:34–19:26:08Z, `d153b87d` (PR #518) 19:14:50–19:17:31Z, `6b5a8474` (PR #517, SMA200) 18:41:11–18:44:01Z. **Watchdog kvar på `aed331d4`** (ägarens sudo: **öppet**). Rapporterat av VPS-sessionen, inte bekräftat med `inventory`. Före det: **2026-10-27:** colony och realtime-execution på `bd2131cd` (PR #514, riskklasser med flaggan av) sedan 17:20:10Z / 17:20:20Z; market-data, market-intel, quant, intelligence, learning, paper-shadow, research-review, okx-venue-observer, research och research-runner på `005123a5` (PR #512/#513) sedan 17:08:56–17:10:24Z, knowledge-daily/-weekly och futures-enhetens drop-in (inaktiverad) också på `005123a5`; alla omstartade med `FEE_MODEL=okx-fees-v1` 17:12Z; **watchdog kvar på `aed331d4`** (byte kräver ägarens sudo: **öppet**). Rapporterat av VPS-sessionen, inte bekräftat med `inventory`. Före det: **Colony på `c74501e3` sedan 2026-10-27 15:49:45Z** (PR #510, versionskontrollen med flaggan av; `WORKER_RELEASE_VERIFIED` från `eb291ef0`; rapporterat av VPS-sessionen). Före det: **colony på `eb291ef0` sedan 2026-10-27 15:26:09Z** (S2a/S2b, `WORKER_RELEASE_VERIFIED` från `aed331d4`; flaggan `LIFECYCLE_GATED_REPRODUCTION_ENABLED` på 15:30:29Z; rapporterat av VPS-sessionen; flaggan bekräftad av `inventory` från den ominstallerade entrypointen); övriga enheter enligt nedan. Före det: **VERIFIED 2026-10-27 11:45Z (inventory run 40498462599, #114, på `main` `047dbf43`, `INVENTORY_OK`): alla 26 enheter i manifestet, inklusive `tradingcenter-worker-watchdog.service` (timer aktiv), har drop-in på `aed331d4`; alla aktiva workers `cwd_match=yes`, `NRestarts=0`; futures-enheten `disabled`/`inactive`; `api-verified` = `aed331d4` = körande API. Avvikelsen att watchdogen stod kvar på `2f0aa406` är därmed stängd. Appcheckouten `/opt/tradingcenter/app` står ren på `main` men på `7d7e459a` (inte framhämtad till `047dbf43`; tjänsterna kör från låsta releaser, så inget körs därifrån).** Före det: alla tolv workers, knowledge-daily/-weekly och futures-enhetens drop-in (inaktiverad) på `aed331d4` (2026-10-26, `WORKER_RELEASE_VERIFIED` från `2f0aa406`; colony 16:26:25Z och realtime-execution 16:26:35Z direkt efter en cykel, knowledge och futures ca 16:26:40Z; alla 13 aktiva enheter cwd = `aed331d4`, `NRestarts=0`, 0 Traceback, `PAPER_RESEARCH_PARTIAL_EXIT_ENABLED` inte satt; colony-cyklerna 16:26:30Z och 16:27:30Z rena med operator-agenterna oförändrade); **`worker-watchdog` kvar på `2f0aa406`** (drop-in ägd av root, byte kräver ägarens sudo: **öppet**). Rapporterat av VPS-sessionen. Före det: workers och knowledge på `2f0aa406` (workers sedan 2026-10-26 08:53Z, watchdog sedan ca 09:27Z; rapporterat av VPS-sessionen). Före det: på `beb5cbb2` (workers sedan 2026-10-25 23:16Z, watchdog sedan 2026-10-26 00:56Z; rapporterat av VPS-sessionen 2026-10-26; Test-Robot: egen rad). Före det: alla tolv aktiva workers, Test-Robot, knowledge-daily/-weekly och futures-enhetens drop-in på `ad00b232` (2026-10-25, `WORKER_RELEASE_VERIFIED`; colony 22:51:47Z, realtime-execution 22:51:56Z; alla 13 enheter cwd = `ad00b232`, `NRestarts=0`, 0 Traceback; första colony-cykeln på ny Quant-kod 22:52:51Z ren, alla tre operator-agenter på sina tilldelningar). Före det: på `5be69766` (2026-10-25, `WORKER_RELEASE_VERIFIED`; colony 22:06:25Z och realtime-execution 22:06:34Z efter en cykel; alla 13 aktiva enheter cwd = `5be69766`, `NRestarts=0`, `okx:FUTURES` i miljön; 0 Traceback; colony-cykeln 22:07:29Z ren med Ellen #4, Selma #1 och Rut #3 på sina tilldelade strategier och `paper_runtime_compatibility` = (True, []) för alla tre; futures-paper fortfarande inaktiverad och inte startad). Via `d0b4466d` (colony 21:57:08Z, realtime-execution 21:57:18Z). Före det: alla på `6546012a` (2026-10-25 ca 17:02Z, `WORKER_RELEASE_VERIFIED` från `1b9ffbfa`, colony och realtime-execution direkt efter en cykel; alla 13 aktiva enheter cwd = `6546012a`, `NRestarts=0`, `RESEARCH_BACKTEST_FEE_MARKET=okx:FUTURES` i miljön); `worker-watchdog` på `019f618c` (ägaren; byte till `6546012a` kräver ägarens sudo: **öppet**). Mellansteg samma dag: `f5c35156` (ca 14:57Z), `a2d38d9e` (ca 15:27Z), `019f618c` (ca 15:48Z), `44f8ae16` (ca 16:13Z), `2fcea6d4` (ca 16:37Z), `1b9ffbfa` (ca 16:45Z). Tidigare: alla tolv aktiva workers på `f75a2cc7` (2026-10-25 ca 13:04Z, colony och realtime-execution direkt efter en cykel, research/research-runner utan aktiva leases; `WORKER_RELEASE_VERIFIED … from=4ed60348…`, alla `plan` READY, `NRestarts=0`); `worker-watchdog` på `f75a2cc7` sedan 13:20:20Z (ägaren, 2b; `Result=success`, timer aktiv). Tidigare samma dag: alla på `4ed60348` (P10, ca 11:14–11:22Z) | | Rapporterat av VPS-sessionen: cwd = drop-in, inga Traceback/`ValueError`, colony-cykeln ren. Inte bekräftat med `inventory` efter bytet. knowledge-daily/-weekly fästa på `f75a2cc7` sedan 2026-10-25 (avvikelse 4 löst). |
| Futures-workern (`tradingcenter-futures-paper`) | **Installerad 2026-10-25, inte aktiverad, inte startad**: `setup-futures-paper-worker.sh 4ed60348…` (från den låsta releasen) gav `FUTURES_WORKER_INSTALLED … (not enabled, not started)`; `LoadState=loaded`, `UnitFileState=disabled`, `ActiveState=inactive`, drop-in fäst på `4ed60348`, sedan ca 13:05Z på `f75a2cc7` (samma skript; fortfarande `disabled`/`inactive`). Root-kopian `/usr/local/sbin/tradingcenter-worker-switch` ominstallerad (identisk med `deploy/worker_release_switch.py`); dess `plan` för enheten är BLOCKED ("no running MainPID"), väntat för en enhet som inte körs | Rapporterat av VPS-sessionen; flaggorna `PAPER_FUTURES_WORKER_ENABLED` och `PAPER_FUTURES_EXECUTION_ENABLED` osatta |
| Test-Robot-enheterna (research-orchestrator, -now, strategy-lab-discovery) | **Aktuellt: `a36d8ce8`** (2026-10-28 14:54:10Z, roboten ledig; via `3a153ef5` 14:41:47Z). Före det `257d4d42` (2026-10-28 13:34:14Z, profilen `trend-following-sma200-r2`). Före det `82f43512` (2026-10-28 11:58:46Z, roboten ledig; cachen nycklad på snapshotens fältuppsättning). Före det `911ddd73` (2026-10-27 21:21:50Z, SMC i katalogen). Före det `a8a641a3` (21:10:25Z, flyttad när roboten blev ledig efter ett pågående test; autopilot v2 med steg 0 och 5). Kvällens steg före det: `227cbfad` 19:26:13Z, `d153b87d` 19:17:33Z, `6b5a8474` 18:44:04Z (SMA200-profilen `trend-following-sma200` tillgänglig). Före det: **Aktuellt: `005123a5`** (2026-10-27 ca 17:10Z, rapporterat av VPS-sessionen; läser `FEE_MODEL` vid nästa start). Före det: **Aktuellt: `aed331d4`** (2026-10-26 16:26:46Z, roboten inaktiv; `tc-research-setup` exit 0, alla tre på `aed331d4`, `now.path` aktiv; inget test köat). Före det: `04fd76ed` (2026-10-26 14:42:37Z, roboten inaktiv: kön 366 klara, 9 avvisade, inget pågående; `tc-research-setup` exit 0, alla tre `WorkingDirectory` på `04fd76ed`, `now.path` aktiv; inget test köat). Före det: `12f1f7fb` (2026-10-26 10:49:07Z, roboten inaktiv; `tc-research-setup` exit 0, alla tre `WorkingDirectory` på `12f1f7fb`, `now.path` aktiv; inget test köat). Före det: `7d7e459a` (2026-10-26 10:16:01Z, roboten inaktiv: kön 318 klara, 9 avvisade, inget väntande; `tc-research-setup` exit 0, alla tre `WorkingDirectory` på `7d7e459a`, `now.path` aktiv; inget test köat). Före det: `2f0aa406` (2026-10-26 08:42:31Z, direkt när nattkörningen 08:00Z släppt körlåset (den körde autopilotens Strategy Lab-30m-test, BTC och ETH b1–b4, alla klara och underkända); `tc-research-setup` exit 0, alla tre enheternas `WorkingDirectory` på `2f0aa406`, `now.path` aktiv; kön 310 klara, 9 avvisade, inget väntande; inget test köat). Före det: `4774b5d9` (2026-10-26 00:57:52Z, när roboten var inaktiv: kön 294 klara, 8 avvisade, inget väntande eller pågående; `tc-research-setup` exit 0, alla tre enheternas `WorkingDirectory` på `4774b5d9`, `now.path` aktiv; `load_candidates("health-short-v2-4h")` ger kandidaten `878c8508`; inget test köat). Före det: `beb5cbb2` (tid inte angiven). Före det: `ad00b232` (2026-10-25 22:53:35Z, när kön var tom; `tc-research-setup` exit 0). Före det: `5be69766` (2026-10-25 22:03:42Z, via `d0b4466d` 21:55:18Z; `tc-research-setup` exit 0, enheterna inaktiva, research-runner processed=0, `now.path` aktiv; kön orörd: 216 klara, 7 avvisade, 8 väntande). Tidigare: `4ed60348` (2026-10-25, när alla tre var inaktiva; `setup-research-orchestrator.sh` exit 0, path och timers aktiva). Föregående: `445395f7` (00:12:51) | Rapporterat av VPS-sessionen |
| `PAPER_RESEARCH_PARTIAL_EXIT_ENABLED` | **På** sedan 2026-10-26 17:26:56Z (ägarens beslut; rapporterat av VPS-sessionen) | `tc-env-set` i `/etc/tradingcenter/.env` (backup `.env.bak-20261026-182656`, bara den nya raden); API 17:26:56Z, colony och realtime-execution 17:27:43Z omstartade utan releasebyte (`aed331d4`, `NRestarts=0`, 0 Traceback); flaggan i deras miljö; #364 (`7151277c`) ger `paper_runtime_compatibility` = (True, []) och inga `genome_blockers`; colony-cykeln 17:28:47Z ren; Ellens öppna positioner har ingen sparad trigger. #364 är `draft` (inte validerad) och körs av ingen agent. Test-Robot läser flaggan vid nästa start. |
| `LIFECYCLE_GATED_REPRODUCTION_ENABLED` | **På** sedan 2026-10-27 15:30:09Z (ägarens beslut; rapporterat av VPS-sessionen) | `tc-env-set` i `/etc/tradingcenter/.env` (backup `.env.bak-20261027-163009`, bara den nya raden); colony på `eb291ef0` omstartad 15:30:29Z, flaggan i dess miljö, cykeln 15:31:34Z ren, inga nya barnagenter; **VERIFIED** av inventory (`flag.LIFECYCLE_GATED_REPRODUCTION_ENABLED=true`, `INVENTORY_OK eb291ef0`). Se "Stängda sidodörrar: S2a och S2b". |
| `PAPER_STRATEGY_VERSION_REQUIRED` | **På** sedan 2026-10-27 16:33:18Z (ägarens beslut; rapporterat av VPS-sessionen) | `tc-env-set` (backup `.env.bak-20261027-173318`, bara den nya raden); colony på `c74501e3` omstartad 16:34:03Z, flaggan i miljön, cykeln 16:35:08Z ren; de 4 köpbesluten efter omstarten (Ellen #4) bär `bound true`, `enforced true`; 0 beslut hållna (`strategy_version_gate=`); agent #1, #3 och #4 bundna. Se "Strategiversion för alla: kontrollen". |
| `FEE_MODEL` | **`okx-fees-v1`** sedan 2026-10-27 17:11:54Z (ägarens beslut; rapporterat av VPS-sessionen) | `tc-env-set` (backup `.env.bak-20261027-181154`, bara den nya raden); kontroll före: 10 bps OKX SPOT taker för PAPER och Kraken-historik, 5 bps OKX FUTURES; API och tio workers omstartade 17:12:06–07Z, colony och realtime-execution 17:12:43Z efter en cykel; alla 13 aktiva tjänster med flaggan i miljön, 0 Traceback/`ValueError`, colony-cykeln 17:12:49Z ren. Fill-fältet `fee_source` ännu inte observerat (ingen PAPER-fill sedan omstarten). Se "Avgifter per börs i backtest (P8b)". |
| Migration 121 (`121_strategy_contracts.sql`) | Applicerad 2026-10-28, ledgerraden 16:41:14Z (rapporterat av VPS-sessionen) | `--apply-explicit … --acknowledge-legacy-ledger` från den låsta releasen `361f2bcf` nio sekunder efter en colony-cykel; `strategy_contracts` 0 rader med `_no_update_delete` och `_no_truncate`. Första raderna 17:18:45Z när provtiden slogs på. |
| Migration 120 (`120_paper_shadow_ledger.sql`) | Applicerad 2026-10-28, ledgerraden 14:51:46Z (rapporterat av VPS-sessionen) | `--apply-explicit … --acknowledge-legacy-ledger` från den låsta releasen `a36d8ce8` nio sekunder efter en colony-cykel. `paper_shadow_ledger_steps` och `paper_shadow_ledger_events` finns med 0 rader och sina fyra triggrar (`_no_update_delete`, `_no_truncate`). `PAPER_SHADOW_LEDGER_ENABLED` är inte satt (`.env`-ändring, väntar på ägarens ja). Se `docs/architecture.md`, "PAPER Shadow ledger". |
| Migration 119 (`119_autonomous_replacement.sql`) | Applicerad 2026-10-27, ledgerraden 21:03:15Z (rapporterat av VPS-sessionen) | `--apply-explicit … --acknowledge-legacy-ledger` från den låsta releasen `a8a641a3` nio sekunder efter en colony-cykel. `operator_strategy_assignments.status` tillåter `active`, `reverted`, `replaced` och `operator_strategy_assignments_closed_check` gäller; de tre tilldelningarna fortfarande `active` (kontrollerade mot de nya villkoren före körningen); `agent_strategy_replacements` 0 rader. Se "Autonom ersättning" i avsnittet för kvällen. |
| Migration 118 (`118_strategy_paper_verdicts.sql`) | Applicerad 2026-10-27, ledgerraden 19:14:05Z (rapporterat av VPS-sessionen) | `--apply-explicit … --acknowledge-legacy-ledger` från `d153b87d` nio sekunder efter en colony-cykel; `strategy_paper_verdicts` 0 rader, triggrarna `_no_update_delete` och `_no_truncate` finns. |
| `PAPER_AUTONOMOUS_REPLACEMENT_ENABLED` | **På** sedan 2026-10-27 21:07:59Z (ägarens beslut "Slå på"; rapporterat av VPS-sessionen) | `tc-env-set` samma sekund som raden nedan, så backupen `.env.bak-20261027-220759` innehåller redan den första flaggan (läget före = dagens `.env` utan de två raderna); colony på `a8a641a3` omstartad 21:08:57Z efter en cykel, flaggan i miljön; förhandsvisning: ingen agent pausad av sin riskklass, så steget skriver ingenting än (inga `autonomous replacement`-rader, `agent_strategy_replacements` 0 rader). |
| `AUTONOMOUS_CHALLENGER_PROMOTION_ENABLED` | **På** sedan 2026-10-27 21:07:59Z (ägarens beslut "Slå på"; rapporterat av VPS-sessionen) | `tc-env-set` (backup, se raden ovan); paper-shadow på `a8a641a3` omstartad 21:07:59Z, flaggan i miljön. Förhandsvisningen (`list_promotable_candidates`) gav en kandidat: #371 "Multi-factor A 4h: 1.9 x 4h ATR trail" (`multi-factor-trend-a-4h-trail`, kandidat `a5e7adcf`), som ingen aktiv agent handlar. 21:08:00Z befordrades den: Challenger `363994c1-…`, `system_decision` med aktören `system:autonomous-chain`; PAPER Shadow startade körningen `2f7f2cc0` 21:08:01Z. Första Challengern som systemet befordrat själv. |
| `PAPER_RISK_CLASSES_ENABLED` | **På** sedan 2026-10-27 18:10:23Z (ägarens beslut; rapporterat av VPS-sessionen) | `tc-env-set` (backup `.env.bak-20261027-191023`, bara den nya raden); colony på `bd2131cd` omstartad 18:11:19Z; första cykeln 18:11:21Z skrev tre `initial`-händelser i LOW: Rut #3 (bas 97,40, version `9d8f38a9`), Selma #1 (100,00, `1bcc05be`), Ellen #4 (97,27, `c8f55eb3`); härledda tak `max_daily_loss_pct=0.0250`, `max_exposure_pct=0.25` med v1-gränserna, `0.0375` med v2-gränserna sedan `d153b87d`. Inga pensioneringar eller pauser. Se "Risk classes" i `docs/architecture.md`. |
| Migration 117 (`117_agent_risk_classes.sql`) | Applicerad 2026-10-27 17:18:58–17:19:05Z (rapporterat av VPS-sessionen) | `--apply-explicit … --acknowledge-legacy-ledger` från `bd2131cd` direkt efter en colony-cykel; ledgerraden `applied`, båda tabellerna med 0 rader, alla fyra triggrar finns. `PAPER_RISK_CLASSES_ENABLED` inte satt (ägaren har inte beslutat); `agent_risk_class_events` 0 rader efter bytet. `PAPER_RISK_CLASSES_ENABLED` sattes senare samma kväll (raden nedan). |
| Migration 115 (`115_paper_research_partial_exit.sql`) | Applicerad 2026-10-26 16:23:22–16:23:29Z (rapporterat av VPS-sessionen) | `--apply-explicit … --acknowledge-legacy-ledger` från releasen `aed331d4` efter en backup av `paper_positions` (2 öppna rader); `explicit complete applied_rows=37`; båda kolumnerna nullable; ledgern 37 rader, senast 115; `paper_positions` oförändrad. Inte bekräftat med `inventory`. |
| Migrationer 079–105 | **VERIFIED** (inventory 2026-10-22) | Ledgern då: 29 rader, alla `applied`, checksumma = filen på `main`, inga olösta rader |
| Migration 106 och 107 | **VERIFIED** applicerade (inventory 2026-10-22) | Ledger `applied` 2026-10-22 12:33Z resp. 13:52Z, och schemabevis (`agent_cycles.intelligence_run_id` nullable; `paper_positions.market_type` + `agent_trading_permissions` finns) |
| Migration 108 | **Körd 2026-10-24 16:17:10 CEST = 14:17:10Z** (ägarens godkännande; ledgerraden kontrollerad i läsläge efter `inventory` mot `b305c845`) | `--apply-explicit … --acknowledge-legacy-ledger`; `futures_paper_ledger_entries`, `…_funding_events`, `…_liquidations` och de nya `paper_accounts`-kolumnerna finns |
| Migration 109 | **Körd 2026-10-24 16:18:11 CEST = 14:18:11Z** (samma sätt, direkt efter 108) | `fx_observations`, börskolumnerna på `agent_decisions` och `risk_evaluations`, `execution_orders.risk_evaluation_id`, `market_snapshots.source/received_at`, `realtime_market_observations.received_at` finns. Beslut sedan 16:24 har `venue=kraken`, `market_type=SPOT` |
| Migration 110 | **Körd 2026-10-24 19:21:10 CEST = 17:21:10Z** (ägarens godkännande, samma sätt; rapporterat av VPS-sessionen, bekräftat av inventory #90) | Checksumma = filen; `paper_positions.stop_loss_price_native`/`take_profit_price_native`, `execution_fills.futures_market_snapshot_id` med FK, origin `protective_exit` i CHECK:arna på order och fills. Före körningen bröt 0 befintliga order/fills de nya CHECK:arna |
| Migration 111 | **Körd 2026-10-24 21:48:10 CEST = 19:48:10Z** (ägarens godkännande, samma sätt; rapporterat av VPS-sessionen, bekräftat av inventory #90) | Checksumma = filen; `venue_historical_candles` och `venue_funding_history` med index finns. Historiskt (2026-10-24): 0 rader. Aktuellt (2026-10-25): importerad efter ägarens godkännande (BTC och ETH X-Perps trade 60m/240m och mark 60m från 2026-04-01, funding från 2026-07-20 08:00Z, 290 poster vardera; inga luckor) |
| Migration 113 | **Körd 2026-10-25 12:47:18Z** (ägarens godkännande) via Deploy VPS `migrate` (körning #95, `MIGRATE_OK 5a8598bc… 113_futures_research_validations.sql`; `--apply-explicit … --acknowledge-legacy-ledger`) | Tabellen `futures_research_validations` med index finns; ledgern 35 rader. Rapporterat av deploy-körningen och VPS-sessionen, inte bekräftat med `inventory` än |
| Migration 112 | **Körd 2026-10-24 22:51:10 CEST = 20:51:10Z** (ägarens godkännande, samma sätt; rapporterat av VPS-sessionen, bekräftat av inventory #90) | Checksumma = filen; `strategy_versions.venue` / `market_type` finns, båda befintliga rader NULL (ingen backfill), standard `kraken` / `SPOT`, CHECK, `strategy_version_market`, `enforce_champion_market_identity` och triggern `champion_history_market_identity` finns. Före: `champion_history` 1 rad (`seeded`) |
| Ledgerns senaste rad | **113** sedan 2026-10-25 12:47Z (35 rader; **VERIFIED**, inventory #109, 2026-10-25 17:10Z). Vid inventory #90: **112** | Vid inventory #90: 34 rader, alla `applied`, checksumma = filen, inga olösta; 69 historiska manifestfiler oregistrerade (avsiktligt). Alla från 106 med `--apply-explicit <fil> --acknowledge-legacy-ledger`; inventory #109: 35 rader, alla `applied`, checksumma = filen, inga olösta |
| Flaggor i `/etc/tradingcenter/.env` | **VERIFIED** 2026-10-25 17:10Z (inventory #109; oförändrade mot #90 för de 34 listade); `RESEARCH_BACKTEST_FEE_MARKET=okx:FUTURES` sedan 15:44:48Z (VPS-sessionen; inte på den installerade inventory-listan) | LIVE av; `MARKET_DATA_PROVIDER` och `OKX_PAPER_CUTOVER_ENABLED` osatta (Kraken, ingen OKX-omställning); alla `OKX_FUTURES_*` osatta och `PAPER_FUTURES_EXECUTION_ENABLED` inte satt; `PAPER_FUTURES_MAKER_FEE_RATE=0.0002` och `PAPER_FUTURES_TAKER_FEE_RATE=0.0005` satta (ägarens godkännande; historiskt osatta 2026-10-22); `PAPER_FUTURES_SLIPPAGE_BPS` osatt (standard 5); `RESEARCH_OKX_SPOT_TAKER_FEE_RATE` osatt. Fullständig lista i "Verifierad driftbild 2026-10-24 23:24Z" |
| Futures/SHORT-behörigheter | Inga (**VERIFIED**, inventory #109) | 0 rader i `agent_trading_permissions`; summa `reserved_margin_usd` 0 |
| Öppna positioner och ofärdiga ordrar | **VERIFIED** 2 / 0 (inventory #109, 2026-10-25 17:10Z; vid #90: 0 / 0) | `open_positions.SPOT=2`, `unsettled_orders.total=0`; inga futures-positioner |
| Kraken Spot PAPER: REST/WebSocket → beslut → Risk Guard → fill | IMPLEMENTED; **den aktiva börsen** | `workers/colony.py:1384`, `postgres_repositories.py:2684` (prisuppslag), `services/execution.py:110`; sedan P1 med `ExecutionContext`-spärren, sedan P2 med börskolumner på beslut och riskbedömningar |
| OKX Spot via global omställning (bara BTC/USDC, ETH/USDC; USDC→USD via Kraken) | IMPLEMENTED; **inte aktiv** (flaggorna osatta) | `config.py:904-946`, `market_data/paper_usdc_fx.py` |
| OKX venue observer (BTC-USDT/ETH-USDT, bara beskrivande) | **VERIFIED RUNNING** 2026-10-22 på `7def6fcd`; aktiv på `c5e6802f` vid inventory #90 (**VERIFIED**, 2026-10-24 23:24Z), sedan 2026-10-25 på `4ed60348`; ingen körtidskod läser tabellen | `venue_market_observations` (067), läses bara av rapportskript |
| Futures domänmodell, behörigheter, read-only adapter (Fas B) | IMPLEMENTED | `domain/trading.py`, `services/trading_permissions.py`, `market_data/okx_futures.py` |
| Futures PAPER-motor: margin, PnL, funding, likvidation, futures Risk Guard, idempotens, avstämning (Fas C), gemensamma skydd (P3), marknadsrisk (P4), stop-loss/take-profit (P5) | IMPLEMENTED; order-ingången IMPLEMENTED-NOT-WIRED (ingen anropare, colonyn skapar inga futures-order) | `futures_paper_engine.py`; skyddas av `tests/test_futures_paper_activation_guards.py` |
| Futures-worker (snapshots, funding, likvidation, SL/TP-monitorn) | IMPLEMENTED-NOT-WIRED; enhet, setup-skript, egen flagga och watchdog sedan P10; **installerad på VPS:en 2026-10-25, inte aktiverad, inte startad** | `workers/futures_paper.py`, "Futures-workerns tjänst (P10)" |
| Forskning, backtest, walk-forward, promotion | IMPLEMENTED; candidate validation och walk-forward läser fortfarande bara Kraken Spot (`historical_candles`) | P8a: börs/marknadstyp på `strategy_versions` och grinden; P8b: avgift per börs; P8c1: futures/SHORT-backtestmotor, som bara P8c2:s manuella skript använder (PR #451). OKX-historiktabellerna (P7) är fyllda sedan importen 2026-10-25 |
| SHORT-kandidater | Parkerade; körtiden svarar HOLD | migration 099; `strategy_registry.py:1410-1440`; P8c1 kan backtesta en uttrycklig `direction = short` men är inte kopplad till validation |
| Agent #1: G0 aktiv, G1 ovaliderad, ingen automatisk aktivering | IMPLEMENTED; **VERIFIED** (inventory #114, 2026-10-27 11:45Z): `active`, aktiv generation 0, senaste `ACTIVATED` 2026-10-22, 2 genomversioner, valideringskörningar `failed:1`; **`AGENT1_AUTONOMOUS_TRADER_ENABLED`, `AGENT1_AUTONOMOUS_LEARNING_ENABLED` och `AGENT1_AUTONOMOUS_VALIDATION_ENABLED` = `false`** (ägarens beslut 2026-10-25 genomfört, `docs/agent1-autonomous-trader.md`). Vid inventory #90 (2026-10-24) var alla tre `true` | `autonomous_trader_repository.py:553-645` (aktivering bara via `scripts/autonomous_trader_generation.py`) |

**Historik, API-releaser** (äldst först; från 2026-10-24 alla via
`api_release_switch.py` med `API_RELEASE_VERIFIED` och `/health` 200, enligt
VPS-sessionen; hur bytena 2026-10-22 gjordes, se avvikelse 1): 2026-10-22 `b1bca989` (inventory; `api-verified` sade
`dd6b6f13`, se avvikelse 1), 22:06Z `2f581d58` (P1, med Fas C); 2026-10-24
`a154e01d`, `03a503d8`, `3af4c1a2`, `104a5454` och `852e0945` (P3), `fb9dd5d8`
och `3ef6cc71` (P4), `88f6577f`, `dd2880e3` och `fdb8f7b5` (P5), `1af94e3e` och
`0163ccca` (P6), 21:49 `a7810056` (P7), 22:52 `a97b58cb` (P8a); därefter
`445395f7` (om API:t gick via `c5e6802f` är inte angivet); 2026-10-25 01:46 UTC
`abcd9806` (Deploy VPS `deploy-api`); 10:13 UTC `d4113848` (PR #462,
Deploy VPS `deploy-api` körning #92); 11:13:13Z `4ed60348` (PR #466,
P10, körning #93); 12:48:15Z `5a8598bc` (PR #468, körning #96); 13:01:15Z
`f75a2cc7` (PR #469, körning #97); 13:13:41Z `7b9b9924` (PR #471,
körning #98); `3178cedf` (körning #100); 14:55:04Z `f5c35156` (PR #476,
körning #101); 15:22:17Z `a2d38d9e` (PR #478, körning #103); 15:46:30Z
`019f618c` (PR #479, körning #104); 16:10:10Z `44f8ae16` (PR #480, #105);
16:33:25Z `2fcea6d4` (PR #481, #106); 16:42:21Z `1b9ffbfa` (PR #482, #107);
16:59:07Z `6546012a` (PR #483, #108); 21:55:17Z `d0b4466d`; 22:03:41Z
`5be69766`; 22:49:24Z `ad00b232`; `beb5cbb2` (tid inte angiven); 2026-10-26
00:57:39Z `4774b5d9` (PR #486, körning #111); 02:02:55Z `2f0aa406` (PR #488,
körning #112); 10:14:17Z `7d7e459a` (PR #490, körning #113; kön gav 503); 10:49:02Z `12f1f7fb`
(PR #492, `api_release_switch`); 14:42:31Z `04fd76ed` (PR #495,
`tc-api-activate`); 16:23:53Z `aed331d4` (aktuell, PR #497, `tc-api-activate`).

**Historik, worker-releaser** (äldst först; via `worker_release_switch.py`,
Test-Robot-enheterna via setup-skriptet, watchdog (root) för hand vid de
tidigare bytena och till `c5e6802f` med `worker_release_switch.py`): 2026-10-22 blandade releaser (se den historiska driftbilden),
22:06Z colony och realtime-execution på `2f581d58`; 2026-10-24 `a154e01d`
(kontrollerat i läsläge efter `inventory` mot `b305c845`), 17:19 `852e0945`
(P3; Test-Robot på `3af4c1a2`, watchdog flyttad 17:38), 18:02 `3ef6cc71` (P4;
Test-Robot på `104a5454`, watchdog 18:10), `fb9dd5d8`, 19:22 `fdb8f7b5` (P5;
watchdog kvar på `fb9dd5d8`), 20:35 `0163ccca` (P6; watchdog 20:41), `1af94e3e`,
21:49 `a7810056` (P7; watchdog kvar på `1af94e3e`), 22:52 `a97b58cb` (P8a;
Test-Robot kvar på `a7810056` under en Kör nu-körning), 23:43 `c5e6802f`
(P8b + P8c1, workers och watchdog); 2026-10-25 00:12:51 Test-Robot på
`445395f7`; ca 11:14–11:22Z `4ed60348` (P10: alla tolv workers, Test-Robot,
watchdog; futures-workerns enhet installerad men inte startad); ca
13:04–13:13Z `f75a2cc7` (PR #469: alla tolv workers, Test-Robot,
futures-workerns enhet och för första gången knowledge-daily/-weekly via
`setup-knowledge-maintenance.sh`); 13:20:20Z watchdog på `f75a2cc7` (ägaren);
ca 14:57Z `f5c35156` (PR #476), ca 15:27Z `a2d38d9e` (PR #478) och ca 15:48Z
`019f618c` (PR #479), sedan `44f8ae16`, `2fcea6d4`, `1b9ffbfa` och ca 17:02Z
`6546012a` (PR #480–#483), varje gång alla tolv workers, Test-Robot,
knowledge-tjänsterna och futures-enhetens drop-in; watchdog på `019f618c`
(ägaren), byte till `6546012a` öppet; senare samma kväll `d0b4466d`,
`5be69766` och ca 22:52Z `ad00b232` (se tabellen ovan); workers på
`beb5cbb2` från 2026-10-25 23:16Z och watchdog från 2026-10-26 00:56Z;
Test-Robot på `4774b5d9` 2026-10-26 00:57:52Z och på `2f0aa406` 08:42:31Z;
workers på `2f0aa406` från 08:53Z och watchdog från ca 09:27Z; Test-Robot
på `7d7e459a` 10:16:01Z, på `12f1f7fb` 10:49:07Z och på `04fd76ed` 14:42:37Z;
alla tolv workers, knowledge-tjänsterna, futures-enheten och Test-Robot på
`aed331d4` ca 16:26Z (PR #497; watchdog kvar på `2f0aa406`). Vid bytena P3–P8a rapporterades för alla 13 aktiva enheter cwd =
drop-in, `NRestarts=0` och inga Traceback/`ValueError`/`CandidateValidationFrozen`.
Releaserna `a154e01d`, `03a503d8`, `c76a2325`, `7def6fcd`, `b1bca989`,
`2f581d58`, `4e43993b`, `615290a6`, `1ef528d4`, `3af4c1a2`, `852e0945`,
`104a5454`, `3ef6cc71`, `fb9dd5d8`, `fdb8f7b5`, `dd2880e3`, `88f6577f`,
`0163ccca`, `1af94e3e`, `a7810056` och `a97b58cb` ägs av `root:root` utan
skrivrätt för grupp/andra och låstes med `tc-release-lock` före aktivering
(kontrollerat 2026-10-24); för `c5e6802f` och `445395f7` rapporterat "stagad
och låst"; `4ed60348` stagades av `deploy-api` och låstes därefter med
`tc-release-lock` (2026-10-25).
Observationer under bytena: P3:s köpväg prövades inte live (inga köpbeslut
under kontrollen); efter P6 hade ingen aktiv agent eller strategiversion
`activation_r` och det fanns inga öppna PAPER-positioner (2026-10-24 20:35);
efter P8a var colony-cykeln ren (`agents=3`) och paper-shadow
`champion_ready=1`.

## Verifierad driftbild 2026-10-27 14:45Z (inventory run 40524177903, #117)

Skrivskyddad `inventory` på `main` `bdc1cdc4` (`INVENTORY_OK`), första
körningen med entrypointen från `3be6ad00` (sektionen `equity_snapshots`).

- Ledgern 38 rader, alla applicerade (116 inräknad).
- **Tidsstyrda enheter:** `tradingcenter-okx-candle-archive.timer` och
  `tradingcenter-equity-snapshot.timer` aktiva; tjänsterna fästa vid
  `75337b2b` respektive `f2e0e2cd`. Övriga tjänster oförändrade på
  `aed331d4`.
- **Promotion:** fyra Challengers, alla `manual` och i Shadow; den nyaste är
  #364 (`20517f53…`, Shadow sedan 14:29:40Z). `paper_shadow_runs` 6;
  Promotion Gate oförändrad (två `DEFERRED`), inga aktiveringar; Champion
  fortfarande seedad från `news-reactive-day`.
- **Equity-snapshots:** 7 kedjor (5 agenter, 2 baslinjepriser), 0 brutna,
  första raden 14:00Z. GitHub maskerar varje delsträng som är lika med ett
  hemligt värde i workflowen (`***`); där en hash innehåller den delsträngen
  syns den maskerad i loggen. Förankringen gäller resten av hashen, och
  ägaren kan jämföra hela värdet mot `--verify` på VPS:en.
- **OKX-arkivet:** 56 grupper, `missing=0` i alla. Backfillen pågår och gav
  redan **BTC/USDC 1m och 5m från september 2025** (576 072 respektive
  115 214 candlar) och 15m från 2025-11-01: OKX behåller mer än tre
  månader för SPOT. Futures 1m–5m och 30m, index och de övriga
  SPOT-målen har bara arkivets två dagar vid körningen (backfillen tar dem
  i tur och ordning). Funding 298 rader per kontrakt, senast 2026-10-27
  08:00Z.

## Verifierad driftbild 2026-10-27 13:03Z (inventory run 40508700638, #115)

Skrivskyddad `inventory` i "Deploy VPS" på `main` `75337b2b` (`INVENTORY_OK`,
inget skrivet). Första körningen med den utökade rapporten (PR #501): ägaren
installerade om `/usr/local/sbin/tradingcenter-deploy` från appcheckouten på
`75337b2b` 2026-10-27 strax före körningen. Före det, run 40498462599 (#114,
11:45Z på `047dbf43`), med den gamla rapporten.

- **Checkout och API:** `/opt/tradingcenter/app` ren på `main` `75337b2b`;
  API kör `aed331d4` = `api-verified` (rollback `04fd76ed`). Ledgern 37
  rader, alla applicerade, inga olösta, inga utanför manifestet. 2 öppna
  SPOT-positioner.
- **Lärande- och autonomiflaggor (första gången verifierade):** `true`:
  `LEARNING_ENABLED`, `LEARNING_AUTO_PAPER_ANALYSIS_ENABLED`,
  `LEARNING_AUTO_STRATEGY_EVOLUTION_ENABLED`,
  `LEARNING_AUTO_LOSS_RESEARCH_ENABLED`,
  `LEARNING_AUTO_HISTORICAL_RESEARCH_ENABLED`, `RESEARCH_LEARNING_ENABLED`,
  `RESEARCH_AUTO_PARAMETER_EVOLUTION_ENABLED`,
  `RESEARCH_AUTO_CHALLENGER_ENABLED`, `RESEARCH_ROBUSTNESS_REPORTS_ENABLED`,
  `ADVISOR_AUTO_HYPOTHESIS_ENABLED`, `ADVISOR_FOLLOWUP_ENABLED`,
  `ADVISOR_VALIDATION_QUEUE_ENABLED`, `ADVISOR_AI_AUTO_SYNTHESIS_ENABLED`,
  `ADVISOR_ISSUE_SYNC_ENABLED`, `STRATEGY_LAB_DISCOVERY_ENABLED`,
  `STRATEGY_LAB_AUTOPILOT_ENABLED`, `PAPER_OPERATOR_STRATEGY_EXECUTION_ENABLED`,
  `PAPER_RESEARCH_PARTIAL_EXIT_ENABLED`, `PAPER_AUTOMATIC_ROLLBACK_ENABLED`,
  `PAPER_CHAMPION_HEALTH_HALT_ENABLED`, `PAPER_EXPERIMENT_RUNTIME_ENABLED`,
  `CAPABILITY_REPAIR_AGENT_ENABLED`, `PAPER_SHADOW_ENABLED`,
  `PAPER_PROMOTION_GATE_ENABLED`, `PAPER_CHAMPION_ACTIVATION_ENABLED`.
  `false`: `PAPER_CHAMPION_EXECUTION_ENABLED` och alla tre `AGENT1_*`.
  `RESEARCH_AI_PROPOSAL_ENABLED` osatt (standard `true`).
  `COLONY_MAX_DAILY_LOSS_PCT=0` och `COLONY_MAX_TOTAL_EXPOSURE_PCT=0`
  (kolonins tak avstängda).
- **Champion/Challenger/Shadow/Promotion Gate (första gången verifierade):**
  `champion_history` har en rad: `seeded`, `paper_incumbent_seed`, från
  agenten i lineage `news-reactive-day` (som i dag är pausad), 2026-10-04
  17:16Z. Tre Challengers, alla `source=manual` och i Shadow:
  `trend-following-1d` (Shadow sedan 2026-10-20 15:28Z),
  `multi-factor-trend-a-4h` (2026-10-26 11:53Z) och
  `multi-factor-trend-a-4h-stop` (2026-10-26 11:54Z). `paper_shadow_runs` 5,
  `paper_shadow_results` 2. Promotion Gate: två beslut, inget `PROMOTED`
  eller `REJECTED`; senaste `DEFERRED insufficient_actionable_signals`
  (`paper-promotion-gate-v2`, 2026-10-26 11:53Z). Inga
  `paper_strategy_activations`.
- **OKX-historiken (P7) är större än vad som stod här:** utöver trade 60m
  och 240m och mark 60m från 2026-04-01 finns trade och mark 15m från
  2026-07-20, mark 240m från 2026-04-01 och trade 1440m från 2026-04-01,
  för både BTC och ETH X-Perps; senaste candle 2026-10-24/25; `missing=0` i
  alla 14 grupper. Funding 290 rader per kontrakt, 2026-07-20 08:00Z till
  2026-10-24 16:00Z. Inga SPOT-candlar. Inga arkivrader än vid körningen
  (arkivet driftsattes efter den, se "Löpande OKX-candlearkiv").

## Verifierad driftbild 2026-10-25 17:10Z (inventory run 40215130154, #109)

Aktuellt. Skrivskyddat läge `inventory` i "Deploy VPS", run 40215130154
(#109, startad av ägaren), 2026-10-25 17:10:05Z, på `main` `c9ebc10c`
(`INVENTORY_OK`; inget hämtades, stagades, byttes, startades om, migrerades
eller skrevs). Den bekräftar:

- **Checkout:** `app.head = 6546012a`, `main`, ren; `origin/main = c9ebc10c`
  (PR "Strategy Lab: AI research proposal cards …", bara dashboard, inte
  driftsatt). `api_verified = 6546012a` = körande, rollback `1b9ffbfa`.
- **Enheter (26 i manifestet, inga installerade utanför):** API och alla
  aktiva workers (colony, realtime-execution, market-data, quant,
  intelligence, market-intel, learning, research, research-runner,
  research-review, paper-shadow, okx-venue-observer) på `6546012a`, cwd =
  drop-in, `NRestarts=0`. Test-Robot (orchestrator, -now, discovery) och
  knowledge-daily/-weekly fästa på `6546012a`;
  `tradingcenter-research-orchestrator-now` var igång (ägarens test).
  `tradingcenter-futures-paper` på `6546012a`, `disabled`/`inactive`.
  `tradingcenter-worker-watchdog` på `019f618c` (timer aktiv; byte kräver
  ägarens sudo). 121 releasekataloger på disk.
- **Flaggor (34 på listan):** LIVE av, `EXECUTION_MODE=paper`,
  `MARKET_DATA_PROVIDER` och `OKX_PAPER_CUTOVER_ENABLED` osatta,
  `PAPER_FEE_BPS=10`, `PAPER_SLIPPAGE_BPS=5`, `PAPER_FUTURES_MAKER/TAKER_FEE_RATE
  = 0.0002/0.0005`, `PAPER_FUTURES_EXECUTION_ENABLED` och
  `PAPER_FUTURES_WORKER_ENABLED` osatta, alla `OKX_FUTURES_*` osatta,
  `AGENT1_AUTONOMOUS_*=true`, `RESEARCH_ISOLATED_RUNNER_ENABLED=true`,
  `PAPER_CHAMPION_EXECUTION_ENABLED=false`. `RESEARCH_BACKTEST_FEE_MARKET`
  syns inte: den installerade `/usr/local/sbin/tradingcenter-deploy` är den
  gamla (34 flaggor); värdet `okx:FUTURES` är bekräftat av VPS-sessionen i
  alla 13 processer.
- **Migrationer:** ledgern 35 rader, alla `applied`, checksumma = filen,
  inga olösta, senaste **113** (2026-10-25 12:47:18Z, nu **VERIFIED**); 69
  historiska manifestfiler oregistrerade (avsiktligt).
- **PAPER:** 2 öppna SPOT-positioner, 0 ofärdiga ordrar, 0 rader i
  `agent_trading_permissions`, `reserved_margin_usd` 0.
- **Agent #1:** `active`, generation 0, 2 genomversioner, valideringar
  `failed:1` (oförändrat).
- **FX:** Kraken USDC/USD noterad och klarar vakterna (bid 0,9997, ask
  0,9998, spread 1 bps); OKX har ingen USDC-USD (`NOT_LISTED`).

## Verifierad driftbild 2026-10-24 23:24Z (inventory run 40142603807, #90)

Historiskt (ersatt av #109 ovan). Skrivskyddat läge `inventory` i GitHub-arbetsflödet
"Deploy VPS", run 40142603807 (#90), 2026-10-24 23:24Z, på `main`
`e733376604c3b45e1c4e4ab9725e2b5574d8419d` (`INVENTORY_OK`; inget hämtades,
stagades, byttes, startades om, migrerades eller skrevs). Den bekräftar
VPS-sessionens rapporter 2026-10-24/25 i "1. Nuläge".

**Kodutcheckningen** `/opt/tradingcenter/app`: `main`, ren, `e7333766`.
API: `tradingcenter-api.service` kör `445395f7`; `state.api_verified=445395f7`,
`api_verified_matches_running=yes`, `api_rollback_sha=c73a93a3`. Avvikelse 1
från 2026-10-22 är därmed bekräftat löst.
Efter körningen bytte API:t till `abcd9806` (2026-10-25 01:46 UTC, `deploy-api`,
rollback `445395f7`) och sedan till `d4113848` (10:13 UTC, `deploy-api`,
rollback `abcd9806`); bytena är inte bekräftade med en ny `inventory`.

**Tjänster** (fäst drop-in om inget annat sägs):

| Release | Tjänster |
| --- | --- |
| `445395f7` | api; Test-Robot-enheterna research-orchestrator, research-orchestrator-now, strategy-lab-discovery |
| `c5e6802f` | colony, intelligence, learning, market-data, market-intel, okx-venue-observer, paper-shadow, quant, realtime-execution, research, research-review, research-runner; worker-watchdog (tjänst och timer) |
| ofäst, kör från `/opt/tradingcenter/app/backend` | knowledge-daily, knowledge-weekly (timers aktiva); känd avvikelse, fortfarande öppen |

`units.manifest_count=25`, `installed_not_in_checkout=none`. Ingen enhet för
futures-workern.

**Ledger**: 34 rader, alla `applied`, checksumma = filen på app-huvudet,
inga olösta, inga utanför manifestet; senaste 112. Ledgertiderna är UTC:
108 2026-10-24T14:17:10Z, 109 14:18:11Z, 110 17:21:10Z, 111 19:48:10Z,
112 20:51:10Z. De tider som står på andra ställen i dokumentet (16:17:10,
16:18:11, 19:21:10, 21:48:10, 22:51:10) är samma rader i VPS:ens lokala tid
(CEST, UTC+2). 69 manifestfiler är oregistrerade: de historiska migrationerna
från före ledgern (`docs/migration-ledger-legacy.md`), avsiktligt; ledgern
fylls aldrig genom slutledning.

**Flaggor** (tillåtelselistan, inga hemligheter): `LIVE_TRADING_ENABLED=false`,
`EXECUTION_MODE=paper`, `EXCHANGE_PROVIDER=paper`, `MARKET_DATA_PROVIDER`
osatt, `OKX_PAPER_CUTOVER_ENABLED` osatt, `OKX_VENUE_OBSERVER_ENABLED=true`
(BTC-USDT, ETH-USDT), `REALTIME_EXECUTION_ENABLED=true`, `PAPER_FEE_BPS=10`,
`PAPER_SLIPPAGE_BPS=5`; alla `OKX_FUTURES_*` osatta,
`PAPER_FUTURES_EXECUTION_ENABLED` osatt, `PAPER_FUTURES_MAKER_FEE_RATE=0.0002`,
`PAPER_FUTURES_TAKER_FEE_RATE=0.0005`, `PAPER_FUTURES_SLIPPAGE_BPS` osatt
(standard 5); `RESEARCH_OKX_SPOT_TAKER_FEE_RATE` osatt;
`AGENT1_AUTONOMOUS_TRADER_ENABLED=true` (agentnummer 1),
`AGENT1_AUTONOMOUS_LEARNING_ENABLED=true`,
`AGENT1_AUTONOMOUS_VALIDATION_ENABLED=true`;
`RESEARCH_ISOLATED_RUNNER_ENABLED=true`; `PAPER_SHADOW_ENABLED`,
`PAPER_PROMOTION_GATE_ENABLED`, `PAPER_CHAMPION_ACTIVATION_ENABLED`,
`PAPER_VENUE_SHADOW_ENABLED=true`; `PAPER_CHAMPION_EXECUTION_ENABLED=false`.

**PAPER-läge**: `open_positions.total=0`, `unsettled_orders.total=0`, 0 rader
i `agent_trading_permissions` (0 med futures), summa `reserved_margin_usd` 0.

**Agent #1**: agent `5ce75ba8-…`, `active`, aktiv generation 0 (G0), senaste
aktivering `ACTIVATED` 2026-10-22, 2 genomversioner, valideringskörningar
`failed:1` (G1:s enda validering fallerade och är inte omkörd).

**Växling**: OKX listar ingen USDC-USD (USDC-EUR och USDC-USDT finns);
Kraken USDCUSD 0,9998/0,9999, spread 1 bp, klarar spärrarna (band
0,985–1,015, spread ≤ 30 bps).

Efter körningen (2026-10-25, ägarens godkännande, utan att någon tjänst
byttes): OKX-historiken importerades och två futures-valideringar kördes (se
"Futures-validering (P8c2)"); releaserna `0ca951df` och `e7333766` stagades
och låstes men aktiverades inte.

## Historiskt: verifierad driftbild 2026-10-22 (inventory run 39838169618)

Ögonblicksbild från 2026-10-22; releaser, ledger och migrationer har ändrats
sedan dess (aktuellt läge i "1. Nuläge"). Avsnittet behålls som belägg.

**Kodutcheckningen** `/opt/tradingcenter/app`: `main`, ren, `e3743ebc`
(= `origin/main` vid körningen). `api-verified=dd6b6f13`,
`api-rollback-sha=e7c6c6e7`.

**Tjänster** (alla med fäst drop-in `90-tradingcenter-release.conf`,
MainPID-cwd = WorkingDirectory, `nrestarts=0`, om inget annat sägs):

| Release | Tjänster |
| --- | --- |
| `b1bca989` (före Fas C) | api, colony, intelligence, learning, market-data, market-intel, paper-shadow, quant, realtime-execution, research, research-review (alla `active/running`) |
| `533777a5` | research-runner (`active/running`) |
| `7def6fcd` | okx-venue-observer (`active/running`), worker-watchdog (timer aktiv) |
| `e7c6c6e7` | research-orchestrator, research-orchestrator-now, strategy-lab-discovery (timer/path aktiva) |
| ofäst, kör från `/opt/tradingcenter/app` | knowledge-daily, knowledge-weekly (timers aktiva) |

25 enheter enligt manifestet; inga installerade `tradingcenter-*`-enheter
utanför checkouten; 73 releasekataloger. **Ingen enhet för futures-workern.**

**Flaggor** (tillåtelselistan, inga hemligheter): `DATABASE_BACKEND=postgres`,
`EXECUTION_MODE=paper`, `LIVE_TRADING_ENABLED=false`,
`EXCHANGE_PROVIDER=paper`, `MARKET_DATA_PROVIDER` osatt (Kraken),
`MARKET_DATA_SYMBOLS` osatt (BTC/USD, ETH/USD), `OKX_PAPER_CUTOVER_ENABLED`
osatt, `OKX_VENUE_OBSERVER_ENABLED=true` (BTC-USDT, ETH-USDT),
`REALTIME_EXECUTION_ENABLED=true`, `PAPER_FEE_BPS=10`,
`PAPER_SLIPPAGE_BPS=5`; **alla `OKX_FUTURES_*` och `PAPER_FUTURES_*`
osatta**; `AGENT1_AUTONOMOUS_TRADER/LEARNING/VALIDATION_ENABLED=true`,
`AGENT1_AUTONOMOUS_TRADER_AGENT_NUMBER=1`;
`RESEARCH_ISOLATED_RUNNER_ENABLED=true`; `PAPER_SHADOW_ENABLED`,
`PAPER_PROMOTION_GATE_ENABLED`, `PAPER_CHAMPION_ACTIVATION_ENABLED`,
`PAPER_VENUE_SHADOW_ENABLED=true`; `PAPER_CHAMPION_EXECUTION_ENABLED=false`.

**Databas** (läsläge bekräftat, PostgreSQL 17.11): ledger 29 rader, alla
`applied`, inga olösta eller okända; 70 manifestposter oregistrerade (de 69
historiska enligt `docs/migration-ledger-legacy.md` plus 108). 105, 106, 107
`applied`; 108 inte körd (2026-10-22; körd 2026-10-24, se "Nuläge").

**PAPER-läge**: 0 öppna positioner, 0 ofärdiga ordrar, 0 rader i
`agent_trading_permissions` (ingen futures-behörighet), reserverad marginal 0.

**Agent #1**: agent_number 1, `active`, aktiv generation **0** (senaste
`ACTIVATED`), 2 genomversioner (G0, G1), valideringskörningar `failed:1`
(G1 ovaliderad, inte omstartad).

**OKX EEA spot** (publikt): 1184 instrument, 306 med USDC. **Ingen USDC-USD
och ingen USDT-USDC**; däremot USDC-EUR, USDC-USDT, EURC-USDC (och
USDC-AUD/BRL/PLN/SGD/TRY). BTC-USDC och ETH-USDC är `live`.

### Avvikelser och slutsatser

Status 2026-10-25 står efter varje punkt (bekräftad med inventory #90, 2026-10-24 23:24Z).

1. **Historiskt (2026-10-22): API:et kör `b1bca989` men `api-verified` säger
   `dd6b6f13`.** Aktuellt: avvikelsen är historisk. Adopt-verktyget kom i
   PR #428, och varje senare aktivering med `api_release_switch.py`
   (`API_RELEASE_VERIFIED`, från 2026-10-24) sätter `api-verified` till den nya
   releasen. Bekräftat löst av inventory run 40142603807 (#90, 2026-10-24
   23:24Z): `state.api_verified=445395f7`, `api_verified_matches_running=yes`,
   `api_rollback_sha=c73a93a3`. Ursprunglig beskrivning: bytet till
   `b1bca989` gjordes utanför `deploy-api`/`api_release_switch.py`, så
   rollback-pekaren (`e7c6c6e7`) och `api-verified` stämmer inte med
   verkligheten. Nästa `deploy-api` stoppar därför i `_switch`
   ("Existing drop-in does not match pinned verified API"), och `rollback`
   skulle gå till `e7c6c6e7`, inte till den senast verifierade `dd6b6f13`.
   Rättas utan omstart med `api_release_switch.py adopt` (separat PR,
   `docs/api-release-operations.md`): plan först, sedan `--apply`;
   bekräftas med inventory-raden `state.api_verified_matches_running=yes`.
2. **Historiskt: Fas C:s SPOT-ändringar i drift sedan 2026-10-22 22:06Z**
   (rapporterat av VPS-sessionen): api, colony och realtime-execution körde
   då `2f581d58` (efter PR #429), som innehåller Fas C. Aktuellt: hela flottan
   kör senare releaser som innehåller Fas C och P1–P8c1 (avsnitt 1);
   futures-motorns order-ingång har fortfarande ingen anropare.
3. **Bara Kraken Spot är aktiv** (`MARKET_DATA_PROVIDER` osatt, ingen
   OKX-omställning). Gäller fortfarande. Risken att byta börs med öppna
   positioner (avsnitt 3, punkt 1) var teoretisk 2026-10-22 (0 öppna
   positioner) och spärras sedan P1 åt båda hållen; inventory #90
   (2026-10-24 23:24Z) visade åter 0 öppna positioner och 0 ofärdiga ordrar.
4. **knowledge-daily/weekly kör ofäst** från `/opt/tradingcenter/app`, alltså
   koden på senaste `main` vid varje körning. Aktuellt: fortfarande så enligt
   inventory #94 (2026-10-25 11:40Z). Daily-körningen 2026-10-25 02:30 CEST
   föll (`failed`): kandidatskanningen i relationssökningen kapades vid 500
   träffar när banken växte (`docs/research-knowledge-strategy-evolution-plan.md`,
   "Kandidatskanningen"). **Löst 2026-10-25:** rättningen (PR #469) är
   driftsatt och båda tjänsterna är fästa på `f75a2cc7` med
   `deploy/setup-knowledge-maintenance.sh`; en manuell daglig körning
   13:08:51–13:13:14Z gick igenom (`Result=success`, 686 poster, 1 628
   relationer varav 207 nya, 1 359 triggers varav 358 nya, inga fel).
5. **Växlingsfrågan**: OKX EEA har ingen USDC-USD-marknad, så alternativ B
   (OKX:s egen USDC/USD) är inte möjligt direkt (bekräftat igen av inventory
   #90; Kraken USDCUSD 0,9998/0,9999 klarar spärrarna). Se avsnitt 4; ägarens
   beslut om källa är fortfarande öppet.

## 2. Vad som saknas

Aktuellt 2026-10-25. Överstruket är åtgärdat och mergat; kvarvarande punkter
är öppna. Radhänvisningarna (`fil:rad`) är från 2026-10-22.

**Börsidentitet och proveniens**

- ~~`agent_decisions` och `risk_evaluations` saknar börs, marknadstyp och
  instrument.~~ Åtgärdat i P2 (migration 109). `agent_cycles` har
  fortfarande ingen börskolumn (`001_initial.sql:78`, `073`).
- SPOT-order, fills och trades sparas med `exchange='paper'`
  (`postgres_repositories.py:3581, 3639, 3719`). ~~Migration 107:s SPOT-CHECK
  kräver `venue IS NULL`.~~ Sedan P2 tillåter CHECK:arna `venue in
  ('kraken','okx')`, men ingen kod skriver `venue` på SPOT-raderna än (P11).
- ~~Ingen kontroll att beslutets prisbörs är orderns börs.~~ Åtgärdat för
  SPOT PAPER i P1 (`ExecutionContext`, PR #429).
- ~~Ingen exekveringsprotokollversion och ingen koppling från order till
  riskutvärdering.~~ Åtgärdat i P2 (`execution_protocol_version`,
  `execution_orders.risk_evaluation_id`).
- ~~Futures-fills saknar koppling till den `futures_market_snapshots`-rad de
  prissattes mot.~~ Åtgärdat i P5 (`execution_fills.futures_market_snapshot_id`).
- ~~Spärren vid byte av börs finns bara in till OKX och räknar felaktigt med
  futures-positioner.~~ Åtgärdat i P1 (spärr åt båda hållen, bara SPOT-rader).

**Marknadsdata**

- Kraken REST och Kraken WebSocket utan tidsstämpel märkte 2026-10-22 lokal
  tid som observationstid (`kraken.py:225,263`, `kraken_websocket.py:81-83`).
  P2 lade till en separat mottagningstid; om källorna utan tidsstämpel
  fortfarande sätter lokal tid som `observed_at` är inte verifierat.
- ~~Ingen separat mottagningstid; `market_snapshots` saknar `source`.~~
  Åtgärdat i P2.
- När REST-raden vinner över WebSocket-raden blir `market_observation_id`
  tom (`postgres_repositories.py:2712`); sedan P1 bär kontexten i stället
  REST-källan (`kraken`/`okx`), men observations-id saknas fortfarande för
  den vägen.
- ~~Ingen åldersspärr i SPOT-värderingen som används i exponeringstaken.~~
  Sedan P2 finns `colony_exposure_price_stale`, aktiv bara när
  `COLONY_MAX_TOTAL_EXPOSURE_PCT > 0` (0 i produktion). Prisuppslaget för
  ordern har `REALTIME_PRICE_STALE_SECONDS`.

**Futures (beslut 3 och 7)**

- ~~Ingen stop-loss eller take-profit för futures; likvidation är den enda
  automatiska stängningen.~~ Åtgärdat i P5, se "Stop-loss och take-profit
  för futures (P5)" (SPOT-skyddet hoppar fortfarande över futures; futures
  har en egen monitor).
- ~~Risk Guard saknar tak för spread, slippage/djup och funding-ränta, och
  minsta avstånd till likvidationspriset.~~ Åtgärdat i P4, se
  "Marknadsrisk på futures-ökningar (P4)".
- ~~Kolonins dagliga förlust, drawdown, cooldown, PROBATION och Agent #1-policyn
  gäller inte futures-ökningar.~~ Åtgärdat i P3, se "Gemensamt kapital och
  skydd (P3)".
- ~~Den godkända riskbedömningen sparas inte, bara avslag.~~ Åtgärdat i P4
  (ordens `submitted`-händelse bär hela bedömningen).
- Futures-order har ingen anropare: colonyn producerar inga futures-beslut,
  futures-workern är inte startad, `PAPER_FUTURES_EXECUTION_ENABLED` är inte
  satt och ingen agent har behörighet (avsiktligt; aktivering kräver
  ägarbeslut).

**Kapital**

- ~~Regeln för fritt kapital finns i tre kopior.~~ ~~Ett SPOT-köp ser inte
  orealiserad futures-förlust eller agentens gemensamma SPOT+FUTURES-tak;
  `max_position_pct` gäller per instrument.~~ Åtgärdat i P3.
- `paper_accounts` är ett USD-konto per agent; det finns ingen kassa per börs
  eller i USDC (öppet, P11 och växlingsbeslutet i avsnitt 4).

**Research och lärande**

- ~~Ingen OKX-historik (spot, futures-candles, mark/index, funding).~~
  Tabellerna och importen finns sedan P7, se "OKX-historik (P7)".
  Historiskt (2026-10-24): ingen data importerad, tabellerna tomma.
  Aktuellt (2026-10-25): BTC och ETH X-Perps importerade efter ägarens
  godkännande (se "Futures-validering (P8c2)"); research läser dem bara via
  P8c2:s manuella skript. Andra importen samma dag (ägarens godkännande, för
  de handskrivna SHORT-strategierna, från låsta releasen `f75a2cc7`, torr
  körning först, inga luckor): trade 1d från 2026-04-01 (207 ljus per
  symbol, t.o.m. 2026-10-24), mark 4h från 2026-04-01 (BTC 1 245, ETH 1 244),
  trade och mark 15m från 2026-07-20 (9 366 per serie, t.o.m. 2026-10-25
  13:15Z); funding oförändrad (290 per symbol). 207 dagsljus räcker till 1d
  EMA200 först från ca 2026-10-18, så regimfiltret "1d close < 1d EMA200"
  blockerar nästan hela valideringsperioden; kör Bearish Trend Short med
  `--no-regime` tills mer 1d-historik finns.
- ~~Backtesten kan inte hantera SHORT och saknar funding, margin och
  likvidation.~~ Motorn finns sedan P8c1 (PR #450), se "Futures- och
  SHORT-backtest (P8c1)"; candidate validation och walk-forward använder den
  i P8c2:s skript (mergad, PR #451 med #453 och #454; manuellt skript, körd
  två gånger 2026-10-25); Kraken-valideringen läser fortfarande bara Kraken.
- ~~Avgiften är 40 bps för alla börser.~~ Sedan P8b har avgiften en ägare per
  börs och marknadstyp, se "Avgifter per börs i backtest (P8b)". Aktuellt
  (2026-10-25): `PAPER_FUTURES_TAKER_FEE_RATE=0.0005` (och maker 0.0002) är
  satta efter verifiering mot kontot, så en OKX FUTURES-backtest kan köras;
  `RESEARCH_OKX_SPOT_TAKER_FEE_RATE` är inte satt, så en OKX SPOT-backtest
  vägrar fortfarande.
- ~~`strategy_versions`, challengers och Champion saknar börs och marknadstyp;
  promotion-grinden kontrollerar inte börs.~~ Åtgärdat i P8a, se "Börs och
  marknadstyp på strategier (P8a)".
- ~~**Blockerar Fas D:** `learning_repository.get_all_paper_trades` och
  övriga konsumenter av `trades` filtrerar inte på marknadstyp.~~ Åtgärdat i
  P6, se "Marknadstypsfilter för läsare (P6)".

**Agentval av börs**: en global börs och symbollista för alla agenter
(`colony.py:1384, 1693`); `agent_trading_permissions` har ingen börsdimension
(öppet, P11).

**Gränssnitt och API**: inget futures-endpoint; gränssnittet visar varken börs,
marknadstyp, LONG/SHORT, margin eller prisernas ålder; "Kraken" är hårdkodat i
texter (öppet, P9).

**Drift**: futures-workern har sedan P10 enhet, setup-skript, egen flagga
och watchdog; enheten är installerad på VPS:en (2026-10-25) men inte aktiverad
eller startad; ~~inget verktyg byter eller rullar tillbaka worker-releaser~~
`deploy/worker_release_switch.py` finns sedan `a154e01d` och används för
varje worker-byte; ~~`okx-vps-readonly-inventory` kan inte läsa git eller
`.env`~~ ersatt av `inventory`-läget (P0), senast kört 2026-10-24 23:24Z
(run 40142603807, #90); knowledge-daily/-weekly är fortfarande ofästa (öppet); ~~`capability-repair-agent.yml` har kvar samma `sudo apt-get update`-steg
som fallerade i CI 2026-10-22~~ åtgärdat i P10 (samma fix som
`backend-tests.yml`).

## 3. Kritiska risker: kan ett Kraken-pris påverka en OKX-order?

**I dagens kod: nej.** Historiskt (2026-10-22) var skyddet bara implicit.
Aktuellt: sedan P1 (PR #429) finns dessutom den uttryckliga spärren
`assert_execution_matches_context` före varje SPOT PAPER-fill, och sedan P8a
vägrar Champion-triggern byte av börs eller marknadstyp. Det implicita
skyddet består: en global börs per process (`MARKET_DATA_PROVIDER`), samma börsfilter i båda
grenarna av prisuppslaget, och börsspecifika symbolsträngar (`BTC/USD` Kraken,
`BTC/USDC` OKX Spot, `BTC/USD:XPERP` OKX Futures). Futures-motorn prissätter
bara från OKX futures-data (`futures_paper_model.py:642-740`).

Det som måste byggas innan Kraken och OKX körs samtidigt (beslut 1):

1. **Byte av börs med öppna positioner**: SPOT-positioner saknar börs.
   ~~Ett byte tillbaka till Kraken har ingen spärr.~~ Sedan P1 (mergad, PR
   #429) startar colony och realtime-execution inte när en öppen
   SPOT-position inte kan prissättas av den aktiva börsen, åt båda hållen.
   Börs på själva positionsraden är kvar (P11).
2. **Samma symbolsträng på två börser** krockar på `paper_positions`
   primärnyckel `(agent_id, symbol)` (`001:140`) och på en öppen episod per
   `(agent_id, symbol)` (`068:14`).
3. **USDC/USD från Kraken ingår i varje OKX-pris** (`paper_usdc_fx.py:139-186`
   multiplicerar OKX bid/ask med Krakens kurs). Det strider mot beslut 2.
   Öppet: kräver ägarens beslut om växlingskälla (avsnitt 4); OKX Spot är
   inte aktiv.
4. **SPOT-pris utan ålderskontroll** i futures-motorns gemensamma
   exponeringstak. Gäller fortfarande på `main` `445395f7`: futures-motorn
   (`futures_paper_engine.py:278`) läser `get_agent_spot_exposure`, som tar
   senaste SPOT-pris utan ålderskontroll (`postgres_repositories.py:2727`).
   Utan futures-anropare har det ingen effekt i drift i dag.
5. **Venue-shadow** räknar OKX-avgifter på Kraken-priser
   (`learning.py:603-664`). Märkt och aldrig ordergrund, men får aldrig räknas
   som OKX-evidens.

Övriga risker:

- **Kontrollpunkter i research**: en villkorslös ändring av
  fingeravtrycket i `research_validation_checkpoint.py:56-159`, eller byte av
  leverantör på research-tjänsterna, gör att
  `prune_validation_checkpoints` raderar alla befintliga walk-forward-fönster.
  Nya nycklar läggs bara till villkorat, som ankarnyckeln (`:113-117`).
- ~~**Champion-raden skrivs automatiskt** och ingen grind kontrollerar
  marknadstyp.~~ Sedan P8a vägrar en trigger på `champion_history` och
  promotion-grinden en futures-Champion och byte av börs eller marknadstyp.
- **Agent #1**: skyddet mot global Champion-uppgradering gäller bara när
  `AGENT1_AUTONOMOUS_TRADER_ENABLED` är på (`paper_activation.py:69-79`).
- **Behörighetsskrivaren** ligger på det delade colony-repositoryt; testet
  förbjuder bara anrop från `main.py`.
- ~~**Driften är okänd**: worker-releaser, flaggor, 106/107.~~ Besvarat av
  inventory 2026-10-22, VPS-sessionens rapporter 2026-10-24/25 och inventory
  run 40142603807 (#90, 2026-10-24 23:24Z) (avsnitt 1).

## 4. Valutaväxling (USDC/USD) — utredning för beslut 2

Nuläge: `PaperUSDQuoteConverter.normalize_market_reference` multiplicerar
OKX:s egna USDC-priser med Krakens USDC/USD-kurs innan beslut, Risk Guard och
fill ser dem; samma Kraken-orakel används för futures-värdering
(`usdc_fx_resolver`). Det fallerar säkert (band 0.985–1.015, spread ≤ 30 bps,
ålder ≤ 15 s) men gör OKX-exekveringen beroende av Kraken och blandar in
växlingen i orderpriset.

Alternativ:

| | Beskrivning | Bedömning |
| --- | --- | --- |
| A | **Exekvera i instrumentets egen valuta.** OKX Spot- och futures-order, fills, margin och PnL bokförs i USDC (OKX:s egna bid/ask/mark orörda). Växling sker bara vid aggregering till den gemensamma kapitalbasen (eget kapital, gemensamma tak, kolonins risk), med en sparad, tidsstämplad kurs. | **Rekommenderas.** Uppfyller beslut 2 fullt ut: orderpriset påverkas aldrig av växling. Kräver kassa per valuta eller per börs (schemabeslut, se P2/P11) och att alla tak räknar i den gemensamma basen via växlingen. |
| B | **OKX:s egen USDC/USD-kurs** som källa. | **Inte möjligt** (verifierat 2026-10-22): OKX EEA listar ingen USDC-USD- eller USD-USDC-marknad. En härledning via USDC-EUR kräver en EUR/USD-kurs från annan källa och ersätter alltså inte ett externt beroende. |
| C | Behåll Kraken-oraklet (eller en annan verifierad USDC/USD-källa) men **bara vid aggregeringen**. | **Rekommenderas tillsammans med A**, eftersom B saknas: OKX-order prissätts enbart med OKX:s egna priser i USDC; kursen används bara för att räkna om USDC-saldon och resultat till den gemensamma USD-basen. Saknad eller gammal kurs blockerar riskökningar som kräver aggregering men ändrar aldrig ett orderpris. Kräver ägarens beslut om källan. |
| D | Behåll dagens normalisering i orderpriset. | Avvisas: strider mot beslut 2. |

Krav oavsett källa: kursen sparas som en egen observation med källa,
observations- och mottagningstid, bid/ask och kvalitet; koppling från varje
beslut/fill som använt den; åldersspärr; fail-closed (saknad kurs blockerar
riskökning, aldrig ett påhittat 1:1); USD och USDC är olika valutor.

Aktuellt (2026-10-25): kravet på sparad kursobservation är byggt i P2
(`fx_observations`, `fx_observation_id` i beslutets `execution_context`).
Valet mellan alternativen och källan för aggregeringen är **inte beslutat**;
dagens normalisering i orderpriset finns kvar i koden men används inte i
drift, eftersom OKX Spot inte är aktiv.

**Avräkningsvaluta för X-Perps (verifierat 2026-10-22, PR #433 och
uppföljaren):** OKX:s publika instrumentlista säger `USD`, kontovyn säger
`USDC` för det här kontot. Futures-motorns marknadsdata prissätter därför med
kontovyn (`OKX_FUTURES_ACCOUNT_READ_ENABLED`, krav för
`PAPER_FUTURES_EXECUTION_ENABLED`); saknas den, eller är den oense med den
publika listan eller med de inställda avgifterna, spärras alla futures-ökningar
(aldrig minskningar). Futures-PnL bokförs alltså i USDC och växlas med
oraklet ovan; valet av källa för aggregeringen (A + C) står kvar.

## 5. Ägarmatris

Varje fil eller funktion har exakt en skrivande ägare; övriga läser. Ingen
agent ändrar en annan agents filer utan samordnarens godkännande.

| Agent | Äger (skriver) | Får inte röra |
| --- | --- | --- |
| **A** Arkitektur/inventering (skrivskyddad i kod) | den här rapporten, integrationsspecifikationen och kontrakten i `docs/` | all kod |
| **B** Marknadsdata/börsintegritet | `services/market_data/*` utom `okx_futures.py`; prisuppslagen i `postgres_repositories.py` (`get_latest_market_reference`, `get_latest_market_price`, `normalize_paper_market_reference`, `upsert_realtime_price`); ny modul för `ExecutionContext`; spärren mellan beslut och exekvering; migration för börsidentitet och växlingsobservationer | kapital, Risk Guard, futures-motorn |
| **C** Futures-exekvering | `futures_paper_engine/model/repository/types/market_data.py`, `workers/futures_paper.py`, `market_data/okx_futures.py`; migration för stop-loss/take-profit-origin och snapshot-koppling | `risk.py`, `futures_risk_guard.py`, SPOT-kod |
| **D** Risk/kapital | `services/risk.py`, `futures_risk_guard.py`, en gemensam funktion för fritt kapital, `refresh_agent_equity`, exponeringsfrågorna i `postgres_repositories.py`, colonys `_risk_context` och `_free_cash_usd` | tröskelvärden (utan ägarens beslut), `autonomous_trader_risk_policy.py` |
| **E** Research/lärande | backtest, walk-forward, `research_validation*` (bara villkorade nycklar), OKX-historikimport, `learning*.py` (marknadstypsfilter), börs i challenger/promotion | behörigheter, aktivering, `paper_activation.py` (utan beslut) |
| **F** Gränssnitt/drift/CI | `app/` (frontend), läsande API-fält i `main.py`, `deploy/`, `.github/workflows/`, systemd-enhet för futures-workern | handelslogik; inga fält som inte finns i backend |

Delade gränssnitt som fastställs (A) innan B–F implementerar:

- **`ExecutionContext`** (ägare B): ett objekt som följer ett exekverbart
  beslut från prisuppslag till fill: `venue`, `market_type`, `instrument_id`,
  intern symbol, `position_side`, `position_effect`, prisobservationens
  identitet (tabell + id), källa, observations- och mottagningstid, bid/ask,
  ev. mark/index, växlingsobservation (om någon), protokollversion. Spärren:
  börs, marknadstyp och instrument måste vara samma i beslut, Risk Guard och
  order; annars `NO_EXECUTION` (futures-ökning: `NO_NEW_FUTURES_ENTRY`); ingen
  reserv mellan börser.
- **Fritt kapital och gemensam exponering** (ägare D): en funktion, använd av
  SPOT och futures.
- **Migreringsnummer** (ägare A): planen 2026-10-22 var 109
  börsidentitet/proveniens (B), 110 futures stop-loss/take-profit och
  snapshot-koppling (C), 111 research-börs (E); en fil per PR, i
  manifestordning. Utfall: 109 (P2) och 110 (P5) som planerat; 111 blev
  OKX-historiken (P7) och 112 strategiernas börs och marknadstyp (P8a).

## ExecutionContext (P1)

Status: **IMPLEMENTED, mergad (PR #429, `2f581d58`) och driftsatt** (api,
colony och realtime-execution på `2f581d58` sedan 2026-10-22 22:06Z enligt
VPS-sessionen; i dag ingår P1 i alla aktiva releaser, avsnitt 1). Historiskt
låg P1 först på branch `claude/p1-venue-identity`. Ingen migration, inga nya tabeller, ingen ändring av
`apply_fill`-raderna (SPOT bokförs fortfarande med `exchange='paper'`), av
riskgränser, LIVE, futures, behörigheter, Agent #1, research eller frontend.
Samtidig Kraken + OKX-handel aktiveras inte; processen har fortfarande en
global börs (`MARKET_DATA_PROVIDER`).

Modul: `backend/app/services/execution_context.py`
(`EXECUTION_CONTEXT_VERSION = "venue-execution-context-v1"`).

**Objektet** (`ExecutionContext`, fryst dataklass, `to_snapshot()` /
`from_snapshot()` JSON-säkert):

| Fält | Innehåll |
| --- | --- |
| `venue` | `kraken` eller `okx` (gemener) |
| `market_type` | `MarketType.SPOT` (P1 bygger bara SPOT-kontexter) |
| `symbol` | intern symbol (`BTC/USD`, `BTC/USDC`) |
| `price_source` | observationens exakta `source`, aldrig ersatt med ett standardvärde |
| `market_observation_id` | `realtime_market_observations.id` eller `null` (REST-reserven) |
| `observed_at` | observationstid |
| `bid`, `ask`, `last` | referenspriserna som beslut, Risk Guard och fill använder (för OKX de USD-normaliserade) |
| `quote_currency`, `account_currency` | `USD`/`USD` för Kraken, `USDC`/`USD` för OKX |
| `fx` | bara OKX: `native_*_usdc`, `fx_usdcusd_bid/ask`, `fx_source`, `fx_observed_at`, `quote_conversion_version`; tom för Kraken |
| `protocol_version` | `venue-execution-context-v1` |

**Källor** (`PRICE_SOURCE_IDENTITY`, explicit tabell; okänd källa har ingen
börs och nekas):

| `source` | Börs, marknadstyp | Var den uppstår |
| --- | --- | --- |
| `kraken_ws_v2` | kraken, SPOT | Kraken WebSocket v2 (`kraken_websocket.py`) |
| `kraken` | kraken, SPOT | REST-reserven: `market_snapshots` saknar `source`, börsnyckeln används |
| `okx_ws_v5_tickers` | okx, SPOT | OKX spot-ticker (`okx_ticker_websocket.py`) |
| `okx_ws_v5_bbo_books5` | okx, SPOT | OKX bbo/books5 (`okx_websocket.py`) |
| `okx` | okx, SPOT | REST-reserven för OKX |
| `okx_rest_public` | okx, FUTURES | OKX futures REST (`okx_futures.py`); kan aldrig prissätta SPOT |

**SPOT-symboler per börs** (`spot_symbol_venue_compatible`): symboler med `:`
är aldrig SPOT; OKX SPOT är exakt `market_data/okx.py` `INSTRUMENTS`
(`BTC/USDC`, `ETH/USDC`); Kraken SPOT är `BAS/KVOT` utom USDC-noterade. Skäl:
med en global leverantör betyder en USDC-symbol OKX (cutovern är definierad
som exakt `BTC/USDC,ETH/USDC`), och `paper_positions` saknar börskolumn före
P2, så en Kraken-USDC-bok med samma symbolsträng kunde inte skiljas från OKX:s.

**Spärren** (`assert_execution_matches_context`), obligatorisk i
`PaperExecutionVenue.execute_approved` (nytt obligatoriskt nyckelargument
`execution_context`) före varje SPOT PAPER-fill. Venue-objektets börs är
`settings.market_data_provider` (`create_execution_venue`). Felkoder
(`VenueIntegrityError.code`, stabila):

| Kod | När |
| --- | --- |
| `execution_context_missing` | ingen kontext (eller inget `ExecutionContext`-objekt) |
| `execution_context_version_unknown` | annan `protocol_version` |
| `venue_mismatch` | kontextens börs är inte den exekverande börsen (Kraken-pris på OKX och tvärtom) |
| `market_type_mismatch` | kontextens eller källans marknadstyp är inte orderns |
| `symbol_mismatch` | kontexten prissatte en annan symbol |
| `price_source_venue_mismatch` | källan är okänd eller tillhör en annan börs |
| `symbol_not_tradable_on_venue` | symbolen är inte SPOT på börsen (futures-symbol, USDC på Kraken) |
| `fx_reference_missing` | USDC-pris utan sparad USDC/USD-kurs i USD-bokföringen |
| `execution_price_mismatch` | orderpriset är inte kontextens ask (BUY) eller bid (SELL/CLOSE); `last` bara när den sidan saknas i samma observation |

Avslag: `execute_approved` returnerar `False` (anroparens vanliga "inte
exekverad"-väg, kolonins loop och realtime-strömmen fortsätter) och loggar
`[execution] NO_EXECUTION venue_integrity code=<kod> ...`. Ingen fill, ingen
reserv till en annan börs.

**Anropare** (alla bygger kontexten ur samma referens som beslutet, ingen
omläsning):

- colony `_latest_market_reference` bygger kontexten och lägger den i
  marknadsreferensen under `execution_context`; `_execute_approved` och
  skyddsreserven `_process_protective_exits` läser den därifrån (saknas den:
  `execution_context_missing`). Livscykelns stängning går via
  `_execute_approved`.
- `realtime_execution.handle_ticker` bygger den ur tickern (`venue =
  ticker.exchange`, `source = ticker.source`, den normaliserade referensen och
  observations-id:t) och skickar den via `execute_paper_protective_exit`
  (nytt obligatoriskt nyckelargument `execution_context`). Den skyddande
  stängningen gör samma kontroll redan innan stängningsbeslutet sparas, så en
  felaktig börs inte skriver ett beslut per ticker; venue-objektet kontrollerar
  igen före fill.
- `POST /v1/paper/execute` är en tillståndslös kalkylator (`execute_paper_order`
  utan repository, konto eller persistens) och går inte via venue-objektet; den
  är oförändrad. Backtesten anropar också bara `execute_paper_order`.

**Proveniens utan migration:** kontextens snapshot sparas i beslutets
befintliga `agent_decisions.market_snapshot` under nyckeln `execution_context`
(colonybeslut, livscykelstängning, skyddande stängningar). Den ingår inte i
`decision_context_fingerprint` (byggs bara av Intelligence-körning och
Quant-snapshot-referenser), och ingen unik index eller trigger läser
`market_snapshot`; befintliga nycklar (`source`, `price_usd`, `bid_price_usd`,
`ask_price_usd`, `market_observation_id` …) är oförändrade.

**Byte av leverantör, båda hållen** (`assert_spot_venue_preflight`, vid start
av colony och realtime-execution): `kraken` kräver att ingen öppen
SPOT-position har en symbol som Kraken inte kan prissätta (USDC);
`okx` kör den befintliga `assert_okx_paper_cutover_ready` (FX-konverterare,
äldre positioner, ofärdiga ordrar) och samma symbolkontroll.
`assert_okx_paper_cutover_ready` och `assert_spot_positions_venue_compatible`
räknar bara `market_type = 'SPOT'` (positioner och ordrar); FUTURES-rader
blockerar inte spot-bytet. PostgreSQL krävs i drift; Supabase-repositoryt har
en dokumenterad no-op (bara utveckling, OKX kräver PostgreSQL).

Tester: `backend/tests/test_execution_context.py` (kontrakt, varje felkod,
Kraken WS- och REST-källa ger exakt samma `PaperFill` som före P1 genom
colonyns väg, realtime-stängning, preflight åt båda hållen, PostgreSQL-test att
OKX-spärren ignorerar FUTURES-rader).

### Börsidentitet och proveniens (P2)

Migration 109 (`109_venue_identity_and_provenance.sql`, additiv, ingen
backfill; äldre rader behåller NULL = "sparad före börsidentitet", aldrig en
gissad börs):

- `agent_decisions` och `risk_evaluations` får `venue`, `market_type`,
  `instrument_id` och `execution_protocol_version`. Antingen är alla NULL
  eller så är `venue` `kraken`/`okx`, marknadstypen satt och protokollet
  satt (CHECK). Beslutet läser dem ur sin egen `ExecutionContext`
  (`decision_venue_columns`); saknas eller är kontexten oläsbar blir alla
  NULL (beslutet nekas då vid exekvering enligt P1). `instrument_id` är
  börsens egen spot-id (`XBTUSD`, `BTC-USDC`; `venue_instrument_id`).
  Riskbedömningen kopierar beslutets kolumner i samma insert.
- `execution_orders.risk_evaluation_id` (FK) pekar på den riskbedömning som
  godkände ordern (senaste för beslutet).
- SPOT-CHECK:arna på positioner, episoder, order, fills och trades tillåter
  `venue in ('kraken','okx')` (NULL som tidigare); P2 skriver inte `venue` på
  dem än (P11). FUTURES-formen är oförändrad.
- `market_snapshots.source` och `received_at`, samt
  `realtime_market_observations.received_at`: när processen tog emot
  observationen, skilt från börsens `observed_at`.
- `fx_observations`: varje växelkurs som används för att värdera ett
  icke-USD-pris (i dag USDC→USD för OKX) sparas en gång per källa, par och
  tid (bid, ask, `observed_at`, `received_at`, källa, kvalitet).
  `normalize_paper_market_reference` lägger `fx_observation_id` i
  referensen, och därmed i beslutets `execution_context`. Kan kursen inte
  sparas misslyckas uppslaget (fail closed).

Åldersspärr på kolonins exponering: när kolonins exponeringstak är på
(`COLONY_MAX_TOTAL_EXPOSURE_PCT > 0`) läser `_colony_risk_snapshot`
`get_stale_spot_exposure_symbols`, alltså öppna SPOT-symboler utan pris eller
med ett pris äldre än `SPOT_VALUATION_MAX_PRICE_AGE_SECONDS` (standard 120,
10–3600). Finns någon nekar Risk Guard nya köp med
`colony_exposure_price_stale` (symbolerna i audit-snapshoten). Stängningar
påverkas aldrig. Futures värderas redan konservativt (fas C). I produktion är
taket 0 (architecture.md, "Per-agent risk"), så spärren är inaktiv där tills
taket slås på. Prisuppslaget för själva ordern hade redan åldersspärren
`REALTIME_PRICE_STALE_SECONDS` (P1-kontexten), den är oförändrad.

Ingen ändring av PAPER-fyllnader, Risk Guard-gränser, futures, behörigheter
eller LIVE. Migration 109 körs på VPS:en först efter ägarens godkännande
(`--apply-explicit 109_venue_identity_and_provenance.sql
--acknowledge-legacy-ledger`, efter 108). Koden fungerar inte mot en databas
utan 109 (nya kolumner i inserts), så 109 måste köras före releasen som
innehåller P2. Gjort 2026-10-24: 108 och 109 kördes före releasen
`a154e01d` (P2 mergad i PR #438).

Tester: `backend/tests/test_venue_identity_provenance.py` (migrationens
kontrakt, kolumner ur kontexten, ingen gissad börs, åldersspärren och att den
aldrig blockerar stängning, colony-snapshoten, PostgreSQL: beslut och
riskbedömning får samma börskolumner, FX-kurs sparas idempotent, okänd börs
avvisas av CHECK).

### Gemensamt kapital och skydd (P3)

Ingen migration, inga höjda gränser, inget aktiveras. Utan futures-positioner
ser en SPOT-agent exakt samma siffror som före P3.

**En regel för fritt kapital** (`backend/app/services/paper_capital.py`,
`free_cash_usd`): `kassa − reserverad margin − insolvensunderskott +
min(0, orealiserad futures-PnL)`, aldrig under 0; utan reserverat, underskott
eller futures-förlust exakt `cash_balance_usd`. Används av
`FuturesAccountState.free_cash_usd`, colonyns `_free_cash_usd` och
`_risk_context` och av `PaperExecutionVenue` (spärren vid SPOT-köp). Den
gamla kopian i varje fil är borta.

**Ett SPOT-köp ser agentens futures** (colonyns `_agent_futures_capital`,
bara på inträdesvägen; stängningar läser inget av detta):

- en orealiserad futures-förlust minskar den kassa Risk Guard storleksätter
  mot, en vinst räknas aldrig;
- en futures-position vars förlust inte kan värderas (gammalt mark eller FX)
  nekar köpet med `futures_valuation_unavailable`; säljer och stänger aldrig;
- `max_position_pct` gäller per **underliggande tillgång**
  (`underlying_asset`: `BTC/USD`, `BTC/USDC`, `XBT/USD` och `BTC/USD:XPERP`
  är BTC): futures-notional på samma tillgång räknas som befintlig position;
- agentens eget tak för SPOT + FUTURES
  (`PAPER_FUTURES_MAX_COMBINED_EXPOSURE_PCT`, standard 1,0) gäller köpet med
  `agent_combined_exposure_cap`, bara när agenten har futures-positioner.

**Alla befintliga skydd på en futures-ökning** (OPEN/INCREASE):
`evaluate_futures_plan` kräver agentens SPOT Risk Guard-kontext, byggd exakt
som colonyn bygger den (`_risk_context` med kolonins risksnapshot, inne i
agentlåset), och kör `risk.evaluate_entry_protections`, samma hjälpfunktioner
som `evaluate_risk` använder för ett SPOT-köp: agentstatus, recovery-policyns
livscykel (`execution_halted`, `lifecycle_no_new_entry`), kolonins dagliga
förlust (`colony_daily_loss_guard`), drawdown (`max_drawdown_guard`), cooldown
(`trade_cooldown`), kolonins exponeringstak med P2-åldersspärren
(`colony_total_exposure_guard`, `colony_exposure_price_stale`). Under
recovery-policyn krymper PROBATION (0,25), drawdown- och
återaktiveringstaken agentens positionstak precis som för SPOT. Taket gäller
per underliggande tillgång: `resulterande futures-notional + SPOT-notional på
samma tillgång <= nettokapital x max_position_pct x storlekstak`
(`position_notional_cap`). Saknas kontexten nekas ökningen
(`entry_protections_missing`). Agent #1:s fasta policy har ingen
storleksättning för futures, så hennes ökningar nekas
(`autonomous_policy_futures_unsupported`); hon har ingen futures-behörighet.
Critic, News-händelserisk och signalens konfidens hör till ett besluts
indata och upprepas inte här. Minskning, stängning och likvidation läser
inga av skydden.

**Cooldown per agent**: `get_last_trade_at` tar det senaste av `trades` och
FUTURES-fyllnader i `execution_fills`, så både en SPOT- och en
futures-ökning väntar efter en futures-fyllnad.

Tester: `backend/tests/test_common_capital_protections.py` (regeln för fritt
kapital, tillgångsnyckeln, SPOT-köp med futures, varje skydd, PROBATION,
futures-ökningar, Agent #1, att inget fångar en position, colonyns
futures-vy) och `test_futures_add_waits_for_the_agents_cooldown` i
`backend/tests/test_futures_paper_engine_postgres.py` (PostgreSQL).

### Marknadsrisk på futures-ökningar (P4)

Ägarens beslut 2026-10-24. Ingen migration. Gäller bara OPEN/INCREASE;
minskning, stängning och likvidation läser inga av gränserna.

| Gräns | Värde | Inställning (kan bara skärpas) | Avslag |
| --- | --- | --- | --- |
| Spread `(ask − bid) / mitt` | ≤ 10 bps | `PAPER_FUTURES_MAX_SPREAD_BPS` (0–10] | `spread_above_cap` |
| Slippage: planerat snittpris mot mitt, mot handlaren | ≤ 20 bps | `PAPER_FUTURES_MAX_SLIPPAGE_BPS` (0–20] | `slippage_above_cap` |
| Funding-ränta som positionens sida **betalar**, per period | ≤ 0,1 % | `PAPER_FUTURES_MAX_PAYING_FUNDING_RATE` [0–0,001] | `funding_rate_above_cap` |
| Likvidationspris från mark efter ökningen | ≥ 15 % | `PAPER_FUTURES_MIN_LIQUIDATION_DISTANCE_PCT` [0,15–1) | `position_below_maintenance_margin` |

- LONG betalar när räntan är positiv, SHORT när den är negativ; den
  mottagande sidan stoppas aldrig. Med `periodic_verified` och ingen
  publicerad ränta nekas ökningen (`funding_rate_unknown`): ingen publicerad
  ränta är inte "ingen funding". `none_verified` behöver ingen ränta.
- Ett okänt likvidationspris nekas, utom för en LONG med hävstång ≤ 1 som
  inte kan likvideras (modellen sparar då inget pris).
- **Top-of-book-reserven**: en ökning kräver en färsk orderbok med djup
  (`no_liquidity` annars). `PAPER_FUTURES_ALLOW_TOP_OF_BOOK_FILL` gäller nu
  bara minskning, stängning och likvidation, så en position aldrig fastnar.
- Saknas gränserna nekas ökningen (`market_limits_missing`). Alla värden kommer
  ur samma marknadsdata och fyllnader som planen räknades fram ur.
- **Den godkända riskbedömningen sparas**: ordens `submitted`-händelse
  (`execution_order_events.details.risk.risk_guard`) har nu hela beslutet,
  pre-trade, planens tak, inträdesskydden (P3) och marknadsrisken, inte bara
  avslagen.

Kod: `futures_risk_guard.FuturesMarketLimits` och `evaluate_market_risk`
(anropas från `evaluate_futures_plan`), `futures_paper_model` (ökning utan
orderbok), `futures_paper_engine` (gränser och sparad bedömning). Tester:
`backend/tests/test_futures_market_risk.py`, `test_top_of_book_fill_only_for_reducing`
i `test_futures_paper_model.py` och
`test_approved_risk_evaluation_is_stored_with_the_order` (PostgreSQL).

### Stop-loss och take-profit för futures (P5)

Migration 110 (`110_futures_protective_exits.sql`, additiv, ingen backfill):
`paper_positions.stop_loss_price_native` och `take_profit_price_native`
(bara FUTURES, > 0, i positionens priskurrency), en ny `origin`
`protective_exit` på `execution_orders` och `execution_fills` (FUTURES,
reduce-only, utan agentbeslut, som `liquidation`) och
`execution_fills.futures_market_snapshot_id` (FK till
`futures_market_snapshots`, bara FUTURES).

- **En OPEN måste ha en stop-loss** (`stop_loss_required`). Nivåerna ligger på
  ordern (`FuturesOrderRequest.stop_loss_price_native`,
  `take_profit_price_native`) och sparas på positionen. LONG:
  likvidationspris < stop-loss < mark < take-profit; SHORT spegelvänt
  (`protective_levels_invalid`). Take-profit är valfri. En INCREASE utan
  nivåer behåller positionens; med nivåer ersätter den dem (då krävs
  stop-loss igen). En minskning bär aldrig nivåer (`invalid_intent`) och
  behåller positionens.
- **Monitorn** (`FuturesPaperExecutionEngine.run_protective_exits`, i
  futures-workern före likvidationskontrollen, isolerad från den) stänger
  hela positionen när **mark** når stop-loss (LONG `mark <= SL`, SHORT
  `mark >= SL`) eller take-profit. Den kräver ingen flagga, ingen behörighet
  och inget agentbeslut, så en position fastnar aldrig. Ett saknat eller
  gammalt mark (äldre än `PAPER_FUTURES_REDUCE_FALLBACK_MAX_AGE_SECONDS`)
  rapporteras som `unknown` och utlöser aldrig något. Triggern kontrolleras
  igen inne i agentlåset; idempotensnyckeln är
  `protective_exit:<episod>:<kontrakt>`, så en omstart aldrig stänger två
  gånger och en delvis fyllnad avslutas i nästa cykel. Utlösningen
  (orsak, mark, nivåer) sparas på ordern (`risk.protective_exit`).
- Bara monitorn skapar en `protective_exit`; `execute` vägrar den från
  anropare (precis som likvidationer).
- **Fyllnad → marknadsobservation**: `OKXFuturesMarketDataProvider` ger id:t
  för den sparade `futures_market_snapshots`-raden
  (`FuturesMarketInputs.market_snapshot_id`), och varje futures-fyllnad
  sparar det i `futures_market_snapshot_id` (NULL när inget sparades, t.ex.
  i tester).
- Fingeravtrycket för idempotens tar med nivåerna bara när de är satta, så
  inga tidigare sparade fingeravtryck ändras.

Driftsättning: migration 110 körs med `--apply-explicit
110_futures_protective_exits.sql --acknowledge-legacy-ledger` först efter
ägarens godkännande. Koden kan driftsättas före 110 utan effekt (futures-
motorn har ingen anropare och colony läser inga nya kolumner), men varje
futures-skrivning misslyckas tills 110 är körd; 110 måste alltså vara körd
innan futures-motorn får en anropare. Gjort 2026-10-24: 110 körd 19:21:10 och
P5 driftsatt på `fdb8f7b5` (19:22); futures-workern, som kör monitorn, har
ingen enhet och är inte startad (P10).

Tester: `backend/tests/test_futures_protective_exits.py` (migrationens
kontrakt, nivåkrav och -ordning för LONG och SHORT, minskningar, fingeravtryck,
trigger på mark, gammalt mark, workerns ordning) och i
`backend/tests/test_futures_paper_engine_postgres.py`:
`test_stop_loss_closes_without_flag_permission_or_decision` (flaggan av,
behörigheten återkallad, origin, observationens id, idempotens),
`test_take_profit_closes_a_short`,
`test_stale_mark_never_triggers_a_protective_exit`,
`test_open_needs_a_valid_stop_loss_and_increase_keeps_it` och
`test_callers_cannot_submit_a_protective_exit`.

### Marknadstypsfilter för läsare (P6)

Ingen migration och ingen beteendeändring i dag: futures skriver inga
`trades`-rader, och alla befintliga rader är SPOT. Varje fråga i `app/` och
`scripts/` som läser `trades`, `position_episodes` eller `execution_fills` är
genomgången.

**Filtrerar nu `market_type = 'SPOT'`** (de antar SPOT: ett köp öppnar, bara
long, spotpris):

| Läsare | Var |
| --- | --- |
| `get_all_paper_trades` (all SPOT-inlärning, `learning.py`), venue-shadow-läsningen av köp per id | `learning_repository.py` |
| `list_paper_trades_until` (återuppspelning av öppen kvantitet), dashboardens senaste 20 affärer och senaste sida per agent | `postgres_repositories.py` (och Supabase-motsvarigheterna i `colony_repository.py`, `dashboard_repository.py`, bara utveckling) |
| Episod- och fyllnadskvaliteten per lineage och symbol | `learning_analysis_repository.py` |
| Beslutens affärer i agent-replay (tre `left join`) och affärer per symbol | `agent_replay_repository.py` |
| Köp och fyllnader per beslut i rådgivarens exekveringsbild (episoderna filtrerades redan) | `agent_advisor_repository.py` |
| Agent #1:s antal köp | `autonomous_trader_repository.py` |
| Analysskripten för stegvisa inträden, vinstskydd och uteblivna påfyllnader, och kalibreringen mot spot-orderboken | `scripts/analyze_*.py`, `scripts/report_execution_impact_calibration.py` |

**Avsiktligt marknadsneutrala** (listade med skäl i testet):

- `get_decision_provenance`: ett besluts proveniens visar alla dess affärer
  och fyllnader;
- `futures_paper_repository.find_order`: fyllnaderna för en futures-order,
  per id;
- läsningar av `trades` per id ur `trade_learning_outcomes`
  (`knowledge_forward_repository.get_paper_trade_outcomes`,
  `learning_analysis_repository.get_paper_observations`,
  `learning_repository.get_pending_paper_venue_shadow_outcomes`): utfallen
  byggs bara av SPOT-affärer eftersom `get_all_paper_trades` filtrerar;
- `get_last_trade_at`: cooldown gäller per agent och räknar även
  FUTURES-fyllnader (P3);
- vyn `execution_order_aggregates` (migration 072) räknar per order.

`backend/tests/test_market_type_readers.py` går igenom all SQL i `app/` och
`scripts/` och kräver att varje läsning av tabellerna antingen nämner
`market_type` eller står i listan med ett skäl, så en ny läsare kan inte
glömma marknaden. Ett PostgreSQL-test visar att en FUTURES-affär (en SHORT
öppnad med sell) inte syns för SPOT-inlärningen eller återuppspelningen.
Futures-inlärning (fas D) läser sina egna rader med `market_type =
'FUTURES'`.

### OKX-historik (P7)

Migration 111 (`111_okx_history.sql`, additiv, bara nya tabeller):

- `venue_historical_candles`: stängda OKX-candles per instrument, för SPOT
  (handelspris) och FUTURES (handels-, mark- och indexpris), i instrumentets
  egen priskurrency (USDC för OKX EEA spot, kontraktets för futures). Primär
  nyckel `(venue, instrument_id, price_kind, interval_minutes, open_time)`.
  CHECK:ar: SPOT bara `trade` och symbol utan `:`, FUTURES symbol med `:`,
  mark- och indexcandles utan volym, konsekvent OHLC.
- `venue_funding_history`: publicerade fundingräntor per instrument och tid.
- `historical_candles` (Kraken) rörs inte: varken primärnyckel, rader eller
  läsare ändras.

Import: `backend/scripts/import_okx_history.py`
(`app/services/market_data/okx_history.py`, bara publika, allow-listade
OKX-sökvägar, inga nycklar):

```bash
$PY scripts/import_okx_history.py --symbol BTC/USDC --kind trade \
    --interval 60 --start 2026-09-01 --end 2026-10-01           # dry-run
$PY scripts/import_okx_history.py --symbol BTC/USD:XPERP --kind mark \
    --interval 60 --start 2026-09-01 --end 2026-10-01 --apply
$PY scripts/import_okx_history.py --symbol BTC/USD:XPERP --kind funding \
    --start 2026-09-01 --end 2026-10-01 --apply
```

- Dry-run som standard (läser och räknar, skriver inget); `--apply` skriver
  insert-only och idempotent (`on conflict do nothing`), så en omkörning
  eller överlappande period ändrar inget.
- En period över 31 dagar kräver `--long-range-approved`, ägarens beslut för
  just den körningen: ingen flerårig import utan beslut. Slutet får inte
  ligga i framtiden.
- Bara stängda candles (`confirm = 1`) sparas; ofärdiga eller inkonsekventa
  rader hoppas över och räknas (`skipped_unfinished_or_invalid`), lagas
  aldrig. Inget fylls i, interpoleras eller växlas.
- Futures-symboler löses till dagens OKX-instrument (pinnat via
  `OKX_FUTURES_INSTRUMENT_PINS` om satt); indexcandles läses för indexet
  kontraktet följer (`BTC-USD`). SPOT stöder `BTC/USDC` och `ETH/USDC`.
- Funding läses från `/api/v5/public/funding-rate-history`; svarar OKX inte
  för instrumentet stoppar körningen med OKX-koden, inget antas.

**Kontrollpunkter**: `validation_checkpoint_fingerprint` tar ett valfritt
`history_source` (`venue`, `market_type`, valfritt `price_kind`, `table`,
`version`). Kraken SPOT (standard, eller uttryckligen) lägger inte till något,
så varje Kraken-kontrollpunkt är byte-identisk (låst med fyra gyllene
fingeravtryck räknade med koden före P7); varje annan historik lägger till
`market.history_source` och kan aldrig matcha en Kraken-kontrollpunkt. Ingen
research-väg skickar ännu något annat än standard: att läsa OKX-historiken i
futures-validering gör bara P8c2:s skript (mergad, PR #451; manuellt skript, ingen driftsatt tjänst).

Faktisk täckning 2026-10-27 (inventory #115): se "Verifierad driftbild
2026-10-27 13:03Z"; mer än importen ovan beskriver (även 15m, mark 240m och
trade 1440m).

Data är bara research-evidens: inget här prissätter en PAPER-order, ger en
behörighet eller ändrar PAPER, Risk Guard eller LIVE. Migration 111 körs med
`--apply-explicit 111_okx_history.sql --acknowledge-legacy-ledger` efter
ägarens godkännande; koden kan driftsättas före 111 (bara skriptet skriver
till tabellerna). Gjort 2026-10-24: 111 körd 21:48 CEST (= 19:48:10Z enligt
inventory #90) och hela flottan på `a7810056` (rapporterat av VPS-sessionen
brave-phoenix). Historiskt (2026-10-24): tabellerna tomma, ingen import
beslutad. Aktuellt (2026-10-25): import gjord efter ägarens godkännande, BTC
och ETH X-Perps trade-candles 60m och 240m och mark-candles 60m från
2026-04-01, funding från 2026-07-20 08:00Z (290 poster vardera, var åttonde
timme), inga luckor (se "Futures-validering (P8c2)").

Tester: `backend/tests/test_okx_history.py` (migrationens kontrakt,
parsning av SPOT/futures/mark-candles och funding, identitetsregler,
paginering bakåt, att klienten bara läser allow-listade publika sökvägar,
dry-run, `--apply`, 31-dagarsgränsen, gyllene Kraken-fingeravtryck, att
OKX-historik aldrig matchar Kraken, PostgreSQL: idempotent och CHECK).

#### Löpande OKX-candlearkiv (S0b, ägarens beslut 2026-10-27)

Status: **mergad (PR #501, `75337b2b`) och driftsatt 2026-10-27; timern
kör.** Historiskt: implementerad på branchen `docs/self-improving-system-plan`.

**Driftsättning 2026-10-27 (VPS-sessionen brave-phoenix, enligt ägarens
stående beslut och ägarens godkännande i den sessionen):**
- Release `75337b2b` stagad enligt `docs/worker-release-operations.md`
  avsnitt 1 (appcheckouten `git pull --ff-only` till `75337b2b`, ren, på
  `main`); hela backend-sviten på en kopia 19 806 passerade, 251 överhoppade,
  0 fel; låst med `tc-release-lock`. Diffen mot `aed331d4` innehöll ingen
  migration, konfiguration eller beroendeändring.
- **Ingen tjänst bytt:** API, workers, Test-Robot och watchdog kvar på
  `aed331d4` (PR #501 ändrar ingen kod de kör). `.env` orörd.
- `setup-okx-candle-archive.sh 75337b2b…` ca 13:04Z:
  `OKX_CANDLE_ARCHIVE_INSTALLED 75337b2b… (timer enabled)`; tjänsten kör som
  `andre` med `WorkingDirectory` = releasens `backend`.
- **Första timerkörningen** 13:17:01–13:20:26Z: `Result=success`, exit 0,
  `ok` true, `blocked` tomt, 30 532 lästa och 30 532 nya rader, alla 56 mål
  `fetch`.
- **Ägarens engångs-backfill** (beslut 2026-10-27, "ja" i kodagentens chatt
  och godkänt i VPS-sessionen): `--archive --apply --backfill-days 400
  --long-range-approved`, startad ca 13:22Z som `andre` från releasen med
  nice 10; utdata i `/home/andre/okx-backfill-20261027.json`. Resultatet
  (hur långt bakåt OKX gav varje mål, luckor) förs in här när den är klar.
- `/usr/local/sbin/tradingcenter-deploy` installerades om av ägaren samma
  dag (se "Verifierad driftbild 2026-10-27 13:03Z"). OKX behåller bara några månader candlar (för 1m
ungefär tre; P7-importen fick 60m från april), så historik som inte sparas
medan den finns går förlorad. Arkivet håller P7-tabellerna växande.

- **Samma skrivare och kontrakt som importen:** `import_okx_history.py
  --archive` (logik i `backend/app/services/okx_candle_archive.py`). Publika
  sökvägar, bara stängda candlar, insert-only (`on conflict do nothing`),
  inget fylls eller växlas, en lucka förblir en lucka.
  `historical_candles` (Kraken), research-kontrollpunkter, PAPER, Risk
  Guard, behörigheter, Champion och LIVE berörs inte.
- **Omfång:** SPOT `BTC/USDC` och `ETH/USDC` trade-candlar; för varje
  kontrakt i `OKX_FUTURES_SYMBOLS` (standard `BTC/USD:XPERP`,
  `ETH/USD:XPERP`) trade-, mark- och index-candlar samt funding. Intervall
  1, 5, 15, 30, 60, 240 och 1440 minuter (30m för Strategy Lab:s 30m).
  56 candle-mål och två funding-mål.
- **Varje körning** fortsätter efter senaste lagrade rad per mål (funding
  efter senaste `funding_time`) fram till den senast stängda candlen. Ett
  mål utan rader börjar två dagar bakåt. En ikappkörning över 31 dagar
  vägras utan `--long-range-approved` (som importen). Ett OKX-fel på ett mål
  eller ett kontrakt stoppar inte de andra; utfallet står per mål i
  JSON-rapporten och exit-koden blir 3 (enheten syns som `failed`). Ett
  databasfel stoppar körningen.
- **Ägarens engångs-backfill:** `--archive --apply --backfill-days N
  --long-range-approved` läser de senaste N dagarna för alla mål (OKX
  returnerar mindre när det har mindre; lagrade candlar hoppas över), så det
  spelar ingen roll om timern redan har gått.
- **Drift:** `tradingcenter-okx-candle-archive.timer` (`:02`, `:17`, `:32`,
  `:47`) startar oneshot-tjänsten med `--archive --apply`. Installeras och
  fästs vid en release med `sudo bash
  /opt/tradingcenter/releases/<sha>/deploy/setup-okx-candle-archive.sh
  <sha>` (enhetsfilerna tas från releasen, inte från appcheckouten; timern
  aktiveras). Bootstrap installerar och driftkontrollerar enheterna men
  aktiverar dem aldrig. Stopp: `systemctl disable --now
  tradingcenter-okx-candle-archive.timer`. Ingen migration (111 finns), ingen
  `.env`-ändring.
- **Uppföljning:** `inventory` har sektionen `okx_archive`: per symbol, typ
  och intervall antal rader, första och sista candle och `missing` (saknade
  candlar mellan första och sista), plus funding per kontrakt. Kräver att
  ägaren installerat om entrypointen.
- **Verifierat 2026-10-27 (kodagenten, inte på VPS:en):** 73 tester gröna,
  bland dem ett end-to-end-test med den riktiga OKX-klienten mot ett
  simulerat OKX och den riktiga Postgres-repositoryn på en databas med alla
  106 migrationer (första körningen 48 stängda 60m-candlar, nästa en, en
  tredje noll; funding likadant), och `okx_archive`-sektionen mot samma
  databas (en borttagen candle syns som `missing=1`). Ett riktigt OKX-anrop
  gick inte att göra från kodagentens container (proxyn nekar `okx.com`).
- **Verifierat mot riktiga OKX 2026-10-27 12:34:45Z (VPS-sessionen
  brave-phoenix, torrkörning):** branchens `2fb1351` i en separat klon med
  releasens `aed331d4`-venv och produktionens `.env`, utan `--apply`, med
  databassessionen dessutom tvingad till skrivskydd
  (`default_transaction_read_only=on`). Exit 0, `ok` true, `blocked` tomt,
  30 516 rader lästa, 0 skrivna. Alla 56 mål `fetch` (trade 28, mark 14,
  index 14), inget fel och inget som krävde godkännande. De åtta 1m-målen
  (SPOT BTC/ETH trade; BTC och ETH X-Perps trade, mark och index) läste 2 880
  candlar var från 2026-10-25 12:34Z, alltså tvådagarsstarten: inga 1m-rader
  finns lagrade. X-Perps trade och mark 60m fortsätter från den senaste
  lagrade P7-timmen 2026-10-24 21:00Z (63 candlar var), SPOT 60m läste 48
  från tvådagarsstarten, funding 8 per kontrakt från 2026-10-24 16:00:01Z.
  `/opt/tradingcenter/app` orörd (ren, `main`); klonen raderad.

Tester: `backend/tests/test_okx_candle_archive.py`.

#### Equity-snapshots med hash-kedja (S1-lite, migration 116)

Status: **mergad (PR #503, `f2e0e2cd`) och driftsatt 2026-10-27; timern kör
varje timme.** `docs/self-improving-system-plan.md`, "S1. Oföränderlig mätning".

**Driftsättning 2026-10-27 (ägarens stående beslut; timern godkänd av ägaren
i VPS-sessionen):**
- Migration 116 via Deploy VPS `migrate` (körning #116, 14:17Z):
  `MIGRATE_OK f2e0e2cd… 116_equity_snapshots.sql`, ledgern 38 rader;
  läsande kontroll av VPS-sessionen: raden `applied`, tabellen och de tre
  triggrarna finns.
- Release `f2e0e2cd` stagad (sviten på en kopia 19 817 passerade, 252
  överhoppade, 0 fel) och låst. **Ingen tjänst bytt:** API, workers,
  Test-Robot och watchdog på `aed331d4`, OKX-arkivet på `75337b2b`. `.env`
  orörd.
- `setup-equity-snapshot.sh f2e0e2cd…`: `EQUITY_SNAPSHOT_INSTALLED`, timern
  aktiverad (`:05` varje timme).
- **Första körningen** (startad för hand 14:22:34Z): `Result=success`, exit 0,
  `ok` true, 5 agenter (alla, även de två som inte är aktiva) och 2
  baslinjepriser (`kraken:BTC/USD`, `kraken:ETH/USD`), 7 rader,
  `captured_at` 2026-10-27 14:00Z. `--verify`: 7 kedjor, 7 rader, 0 brutna.
- Den utökade inventory-rapporten (sektionen `equity_snapshots`) syns först
  när ägaren installerat om `/usr/local/sbin/tradingcenter-deploy` från
  `f2e0e2cd`.

- **Vad:** tabellen `equity_snapshots` (migration 116). En rad per agent
  (alla statusar, även pausade och pensionerade, så kurvan kan inte läsas
  ur överlevarna) och per baslinjepris (`BTC/USD`, `ETH/USD` på
  `MARKET_DATA_PROVIDER`) per hel UTC-timme. Agentraden kopierar det
  systemet självt lagrat (`agents`: equity, peak, status, roll,
  strategiversion, genomfingeravtryck; `paper_accounts`: kassa, margin,
  avgifter, AI-kostnad separat; antal öppna positioner; när agentraden
  senast uppdaterades). Inget prissätts om eller uppskattas.
- **Hash-kedja i databasen:** en BEFORE INSERT-trigger tar föregående rad
  för samma subjekt, vägrar en tidpunkt som inte är senare och sätter
  `row_hash = sha256(prev_hash | kanonisk rad)`
  (`equity_snapshot_canonical`). Skrivaren kan inte välja hash. UPDATE,
  DELETE och TRUNCATE vägras av triggers. Att skriva om historiken kräver
  att någon stänger av triggern och räknar om alla senare hashar; den
  senaste hashen per kedja skrivs därför i `inventory`-loggen på GitHub
  (sektionen `equity_snapshots`, rader `EQUITY_CHAIN`), så en omskrivning
  syns utanför databasen.
- **Skrivare:** `backend/scripts/snapshot_equity.py` (`app/services/equity_snapshots.py`,
  repository `PostgresEquitySnapshotRepository`): torrkörning som standard,
  `--apply` skriver (en omkörning samma timme skriver inget), `--verify`
  räknar om varje kedja (exit 4 vid bruten länk). Ett baslinjepris som
  saknas eller är äldre än 15 minuter vägras (exit 3), agentraderna
  skrivs ändå.
- **Drift:** `tradingcenter-equity-snapshot.timer` (`:05` varje timme),
  installeras och fästs vid en release med `sudo bash
  /opt/tradingcenter/releases/<sha>/deploy/setup-equity-snapshot.sh <sha>`
  efter att migration 116 körts (`--apply-explicit 116_equity_snapshots.sql
  --acknowledge-legacy-ledger`). Bootstrap installerar och
  driftkontrollerar enheterna men aktiverar dem aldrig.
- **Inte med i S1-lite (kvar i S1):** skrivskydd på `trades`,
  `agent_ledger`, `agent_decisions` och positionshistorik; en rad per fill;
  den kodade definitionen av förbättring (`improvement_score_v1`) och
  dashboardkurvan.
- Mätning bara: ingen PAPER-, Risk Guard-, genom-, Champion-, behörighets-
  eller LIVE-ändring.

Tester: `backend/tests/test_equity_snapshots.py` (bland annat mot
PostgreSQL: kedjan, omkörning samma timme, vägrad UPDATE/DELETE och att en
rad som skrivits om med avstängd trigger syns som bruten länk).

#### Stängda sidodörrar: S2a och S2b (2026-10-27)

`docs/self-improving-system-plan.md`, "S2. Stäng sidodörrarna".

- **S2a (PR #507):** `LIFECYCLE_GATED_REPRODUCTION_ENABLED`. Med flaggan på
  klonar ingen livscykelväg (legacy eller v1) ett muterat barn som handlar
  direkt; resultatet är `reproduction_gated_awaiting_validation`
  (`docs/architecture.md`, "Gated reproduction").
- **S2b (PR #508):** `evidence-floors-v1`. Forskningsgrindens trösklar är
  kodgolv i `backend/app/config.py`; en inställning får bara skärpa dem
  (`docs/architecture.md`, "Evidensgolv i kod").

**Driftsättning 2026-10-27 (ägarens stående beslut; flaggan på efter
ägarens ja, bekräftat även i VPS-sessionen). Rapporterat av VPS-sessionen:**
- `/opt/tradingcenter/app` framhämtad (`--ff-only`) till `eb291ef0` (ren
  `main`). Release `eb291ef0` stagad och låst; sviten på en kopia 19 835
  passerade, 252 överhoppade, 0 fel. Körkodsdiffen mot `aed331d4`:
  `config.py`, `workers/colony.py` och migration 116 (redan applicerad).
- **Kontroll före byte:** `get_settings()` med produktionens `.env` och
  releasens venv gav `4 10 20 0.5 0.10 False` (min fönster, min trades, max
  drawdown, min Sharpe, volymandel, flaggan), alltså inget golvfel.
- **Bara colony bytt:** `worker_release_switch.py plan` utan blockerare
  (från `aed331d4`), `activate --apply` gav `WORKER_RELEASE_VERIFIED`
  15:26:09Z direkt efter en cykel. `NRestarts=0`, cwd `eb291ef0`; cykeln
  15:27:18Z ren, 0 Traceback.
- **Flaggan:** `tc-env-set LIFECYCLE_GATED_REPRODUCTION_ENABLED true`
  15:30:09Z (backup `/etc/tradingcenter/.env.bak-20261027-163009`, bara den
  nya raden). Colony omstartad 15:30:29Z: flaggan i `/proc/<pid>/environ`,
  `NRestarts=0`, cykeln 15:31:34Z ren (agenter 3, births 0, deaths 0),
  0 Traceback. Inga nya barnagenter (`parent_id is not null`) efter
  omstarten; agenter totalt 5, aktiva 3.
- API, övriga workers, Test-Robot och watchdog kvar på `aed331d4`;
  OKX-arkivet på `75337b2b`. De andra tjänsterna får golven vid sitt nästa
  releasebyte (VPS-värdena ligger på golven).
- **Inventory:** ägaren installerade om `/usr/local/sbin/tradingcenter-deploy`
  från `/opt/tradingcenter/app` på `eb291ef0` (ren `main`) och körde verify
  och inventory: `VERIFY_OK eb291ef0…`, `api-verified` = `aed331d4`,
  `flag.LIFECYCLE_GATED_REPRODUCTION_ENABLED=true`, `INVENTORY_OK eb291ef0…`.
  Den installerade entrypointen har därmed också S1:s `equity_snapshots`-
  och S0b:s `okx_archive`-sektioner.

#### Strategiversion för alla: kontrollen (S2, PR #510)

`PAPER_STRATEGY_VERSION_REQUIRED` (av som standard; `docs/architecture.md`,
"Strategy version binding"): ett köp hålls om agentens genome inte är exakt
dess `strategy_versions.config_snapshot`. Utgångar hålls aldrig. Med flaggan
av sparas bara `strategy_version_binding` på varje köpbeslut.

**Driftsättning 2026-10-27 (ägarens stående beslut; flaggan inte satt).
Rapporterat av VPS-sessionen:**
- `/opt/tradingcenter/app` framhämtad till `c74501e3` (ren `main`). Release
  stagad och låst; sviten på en kopia 19 845 passerade, 253 överhoppade,
  0 fel. Körkodsdiffen mot `eb291ef0`: `config.py`,
  `postgres_repositories.py`, `workers/colony.py`.
- Kontroll före byte: `get_settings()` med produktionens `.env` laddar,
  `paper_strategy_version_required = False`. Läsande körning av releasens
  `get_active_agents()` mot produktionen: agent #1, #3 och #4 ger
  `strategy_version_binding_refusal` = `None` (bundna).
- **Bara colony bytt:** `WORKER_RELEASE_VERIFIED` 15:49:45Z från `eb291ef0`,
  direkt efter en cykel. `NRestarts=0`, cwd `c74501e3`, 0 Traceback; cykeln
  15:50:51Z ren. `LIFECYCLE_GATED_REPRODUCTION_ENABLED=true` kvar i miljön,
  `PAPER_STRATEGY_VERSION_REQUIRED` inte satt.
- Köpbesluten efter bytet (Ellen #4, BTC/USD och ETH/USD, sedan avvisade av
  Risk Guard med `position_open` som förut) bär `strategy_version_binding`
  = `bound true`, `enforced false`.
- API, övriga workers, Test-Robot och watchdog kvar på `aed331d4`.
  Inventory visar flaggan först när ägaren installerat om entrypointen från
  `c74501e3` eller senare.

#### S2 andra omgången: första Champion, OKX-avgifter, riskklasser, diagram (2026-10-27)

Ägarens stående beslut; flaggorna efter ägarens uttryckliga ja. Rapporterat
av VPS-sessionen (tider UTC).

- **`PAPER_STRATEGY_VERSION_REQUIRED` på** 16:33:18Z (se flaggraden ovan).
- **PR #512 (första Champion, alternativ A) och #513 (OKX-avgifter)** i
  release `005123a5` (sviten 19 858 passerade, 0 fel; låst). Alla aktiva
  tjänster utom watchdogen flyttade 17:08:56–17:11:33Z; `FEE_MODEL=okx-fees-v1`
  17:11:54Z och omstart 17:12Z (se flaggraden ovan). Promotion Gate mäter
  därmed inte längre Challengers mot den ovaliderade seeden `f82e7a66`.
- **PR #514 (riskklasser)** i release `bd2131cd` (sviten 19 869 passerade,
  0 fel; låst): migration 117 17:18:58–17:19:05Z, colony och
  realtime-execution flyttade 17:20Z, cykeln 17:21:06Z ren, inga klasser
  skrivna (flaggan av).
- **PR #515 (diagrammets indikatorer)** i release `dbfcb5ec` (sviten 19 873
  passerade, 0 fel; låst): bara API:t flyttat 18:05:54Z. Endpoint-funktionen
  kördes i releasen mot produktionen i läsläge (BTC/USD, 60 min, 3 dygn):
  `chart-indicators-v1`, sex serier med 71 punkter vardera, lika många
  candles med och utan `indicators=true`; senaste värden EMA 20 80 084,19,
  EMA 50 80 121,79, EMA 200 80 992,62, RSI 58,01, ADX 21,50, ATR 362,16.
  Ett riktigt HTTP-anrop med token är inte gjort (routen svarar 401 utan
  token). Dashboarden byggs av Vercel från `main`.
- **Agenternas läge före riskklasserna (läsfråga):** alla fem på
  `lifecycle-policy-v1` och `risk-guard-recovery-v1`. Aktiva: Selma #1
  (netto 100,00, 0 stängda trades på 30 dagar), Rut #3 (97,40, 18 stängda),
  Ellen #4 (97,31, 9 stängda); startkapital 100 och topp 100 för alla.
  Pausade: Josefin #2 (98,27), Henrik #5 (88,70, RETIRED).
- **Öppet då:** watchdogen på `aed331d4` (ägarens sudo); ominstallation av
  entrypointen för allow-listans nya flaggor (`FEE_MODEL`,
  `PAPER_RISK_CLASSES_ENABLED`); `PAPER_RISK_CLASSES_ENABLED` väntade på
  ägarens beslut (påslagen 18:10:23Z, se nästa avsnitt).

#### S2 tredje omgången och den självgående kedjan (2026-10-27 kväll)

Ägarens stående beslut för releaserna och migrationerna; flaggorna efter
ägarens uttryckliga ja ("Ja, slå på riskklasserna", "Slå på"). Rapporterat
av VPS-sessionen, inte bekräftat med `inventory` (tider UTC). Varje release
stagades i `/opt/tradingcenter/releases/<sha>`, testades på en kopia och
låstes före bytet; alla tjänster bytte utan `plan`-blockerare, `NRestarts=0`,
`/health` 200 och 0 Traceback; colony och realtime-execution alltid direkt
efter en cykel; Test-Robot bara när den var ledig.

| Release | PR | Sviten | Migration | API | Workers | Colony / realtime | Test-Robot |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `6b5a8474` | #517 SMA200 | 19 879 passed, 255 skipped | – | 18:41:01Z | 18:41:11–18:42:38Z | 18:43:52Z / 18:44:01Z | 18:44:04Z |
| `d153b87d` | #518 riskklasser v2 | 19 880 | 118, 19:14:05Z | 19:14:40Z | 19:14:50–19:16:20Z | 19:17:21Z / 19:17:31Z | 19:17:33Z |
| `227cbfad` | #519 autonom kedja | 19 886 | – | 19:23:24Z | 19:23:34–19:25:02Z | 19:25:58Z / 19:26:08Z | 19:26:13Z |
| `a8a641a3` | #520 autonom ersättning | 19 894 | 119, 21:03:15Z | 21:03:42Z | 21:03:52–21:05:21Z | 21:05:45Z / 21:05:54Z | 21:10:25Z |
| `911ddd73` | #521 SMC-funktioner | 19 903 passed, 257 skipped | – | 21:19:38Z | 21:19:48–21:21:16Z | 21:21:38Z / 21:21:48Z | 21:21:50Z |
| `82f43512` (2026-10-28) | #523 cachefix | 19 908 passed, 257 skipped | – | 11:55:51Z | 11:56:01–11:57:28Z | 11:58:35Z / 11:58:44Z | 11:58:46Z |
| `257d4d42` (2026-10-28) | #525 omkörningsprofil SMA200 | 19 910 passed, 257 skipped | – | 13:31:18Z | 13:31–13:32Z | 13:34:03Z / 13:34:13Z | 13:34:14Z |

- **SMA200 (`6b5a8474`):** resolvern ger för `trend-following-1d-sma200`
  v4 skriptet `run_trend_following_candidates.py` med spec
  `trend-following-candidates-v4`, kandidat `460cd7af-e91f-5c2e-961e-ec5d7d97878b`.
  Quant-snapshot BTC/USD 1d ur produktionen: `ema_200` 74 219,17, `sma_200`
  72 985,77, `sma_200_distance_pct` 9,61 %, `sma_200_warmup_complete` sant.
  Diagrammets endpoint (funktionen i releasen, läsläge): serierna adx_14,
  atr_14, ema_20, ema_50, rsi_14 och sma_200, ingen ema_200, 71 punkter
  vardera.
- **Riskklasserna på** 18:10:23Z (flaggraden i avsnitt 1): tre
  `initial`-händelser i LOW 18:11:21Z. Med v2-gränserna (`d153b87d`, LOW
  15 %, NORMAL 25 %, HIGH 35 %, paus och `failed_in_paper` i stället för
  pensionering) blev kolonins härledda dagsförlusttak 0,0375. Inga
  pauser eller domar hittills.
- **Den självgående kedjan (`227cbfad` + flaggan):** autopilot v2 i
  Test-Robot (steg 0 och 5); `AUTONOMOUS_CHALLENGER_PROMOTION_ENABLED` på
  21:07:59Z, och paper-shadow befordrade 21:08:00Z sin första kandidat
  själv: #371 "Multi-factor A 4h: 1.9 x 4h ATR trail" → Challenger
  `363994c1-…` (`system_decision`, `system:autonomous-chain`), Shadow-körning
  `2f7f2cc0` 21:08:01Z. PAPER Shadow och Promotion Gate avgör resten
  oförändrade; PENDING → ACTIVE är fortfarande ägarens.
- **Autonom ersättning (`a8a641a3` + flaggan):** migration 119 och
  `PAPER_AUTONOMOUS_REPLACEMENT_ENABLED` på 21:07:59Z. Ingen agent är
  pausad av sin riskklass, så steget har inte skrivit något. Agent #1
  (Selma) ersätts aldrig automatiskt: de oförändrade avvisningarna
  reserverar #1 för den autonoma tradern, så hon får vid ett fel en
  väntrad med `agent1_is_reserved_for_the_autonomous_trader`.
- **SMC (`911ddd73`):** Quant räknar de nya nycklarna (en snapshot för
  BTC/USD 60m ur produktionens candles i läsläge: `break_of_structure`
  `none`, `in_discount` falskt, `bullish_fvg_low` 80 276,7). De sparas inte
  i `quant_snapshots` (fasta kolumner, som alla price-action-fält); PAPER
  räknar en forskningsstrategis snapshot i minnet
  (`research_history_runtime`), så en SMC-regel läser dem där.
- **Research Hub sedan 18:00Z (läst ur kön):** `trend-following-sma200`
  (v4) kördes inte förrän 2026-10-28 10:56–10:58Z (punkten nedan). Strategy Lab `strategy-lab-468aef518bb2`
  v1-30m: 15 block på XRP, BTC och ETH avvisade (`not_positive`; fönster-
  Sharpe −3,84 till −0,19). `multi-factor-trend-v1-1-4h` v4 V11 på ETH:
  fyra block avvisade (bästa b1 Sharpe 0,89 med 3 trades,
  `positive_only_in_regime_on_every_symbol`). Autopiloten: 1 godkänd, 1
  byggd, 3 tester köade, ingen full validering köad; ingen
  `candidate_validation` väntar.
- **SMA200, v4 (`trend-following-sma200`, generation 0, startad i Research
  Hub; 2026-10-28 10:56–10:58Z):** alla 8 block avvisade. BTC b1 0 trades,
  b2 Sharpe −2,64 (−3,94 %, 14 trades), b3 0,93 (+4,38 %, 8 trades, 1 av 4
  fönster positivt), b4 0,70 (+3,31 %, 18 trades, 2 av 4 fönster positiva;
  köp och behåll +24,1 % per fönster); `not_positive`. ETH 0 trades i alla
  fyra block, trots att v3 (EMA200) handlade ETH i alla fem block. Orsak
  (VPS-sessionen, läsfrågor, 2026-10-28): ETH b1–b4 och BTC b1 återanvände
  förberäknade quant-cachefiler från 2026-10-20/-24 utan `sma_200`; SMA200
  räknas rätt för båda symbolerna (b4: 0 dagar utan värde, ETH över SMA200
  323 av 458 dagar). Resultaten för de fem blocken är ogiltiga; rättat i
  koden ("Prepared quant cache and the snapshot schema" i
  `docs/architecture.md`, PR #523, `82f43512` på hela flottan 2026-10-28
  11:55–11:58Z). Kontroll i läsläge: `quant_snapshot_schema()` =
  `588b9b89be7101b1`; v3 (EMA200) har samma checkpoint-fingeravtryck som i
  `911ddd73` (BTC `b4e87164…`, ETH `fe081a99…`), v4 (SMA200) nya (BTC
  `4135ccd8…` → `fc45b9c8…`, ETH `ef745914…` → `2d0aa775…`), så bara v4:s
  fönster räknas om. Inga cachefiler raderades för hand. Omkörningen av
  `trend-following-sma200` är ägarens beslut. Hela flottan flyttades även
  till `257d4d42` (#525), så att ingen tjänst läser kön med en okänd profil.
  **Omkörningen** (`trend-following-sma200-r2`, köad på ägarens begäran
  `added_by = owner-request:andre` med kökopia före, "Kör nu", 2026-10-28
  14:12:07–14:14:28Z; varje block `quant_cache=miss`/`saved`, ingen
  gammal fil): alla 8 block avvisade, ingen del godkänd. BTC b1 Sharpe
  1,03 (+8,5 %, 15 trades, `REGIME_CONDITIONAL`), b2 −2,64, b3 0,93, b4 0,70
  (b2–b4 identiska med första testet); ETH b1 2,70 (+12,5 %, 13 trades, 4 av
  4 fönster, `EXPLORATORY_SIGNAL`), b2 0,91, b3 1,16, b4 0,82, alla med
  6–15 trades. Max drawdown runt 2 % i alla block, men långt under köp och
  behåll (+14 % till +87 % per block); tydligt positiv bara i b1
  (2020–21), alltså inte stabil. Alla block
  `holdout_skipped=chain_already_saw_holdout`.
- **OKX-backfillen** (400 dagar 1m, ägarens beslut tidigare samma dag)
  klar 23:16:59Z efter 8 h 56 min, `ok=False`: 4 489 433 rader lästa,
  4 395 641 inlagda. Spot BTC/USDC och ETH/USDC samt båda perparnas index
  från 2025-09-22, perparnas trade från 2026-04-01, BTC-perp mark från
  2026-03-30. ETH-perp mark 1m stoppades av HTTP 502 och går bara till
  2026-07-16 (5m och längre från 2026-04-01). Luckkontrollen (läsfrågor,
  56 kombinationer): inga saknade candles, inga hopp i 1m och 60m. Att
  fylla ETH-perp mark 1m kräver en ny import (skrivning, ägarens beslut).
- **Avvikelse:** de två `tc-env-set`-anropen 21:07:59Z gick inom samma
  sekund och fick samma backupnamn; `.env.bak-20261027-220759` innehåller
  därför redan `AUTONOMOUS_CHALLENGER_PROMOTION_ENABLED`. VPS-sessionen
  lägger en sekund mellan sådana anrop framöver.
- **Öppet (ägarens sudo):** watchdogen på `aed331d4`; ominstallation av
  deploy-entrypointen, vars allow-lista ändrades i #519 och #520
  (`AUTONOMOUS_CHALLENGER_PROMOTION_ENABLED`,
  `PAPER_AUTONOMOUS_REPLACEMENT_ENABLED`; `inventory` visar dem inte
  förrän dess).

### Börs och marknadstyp på strategier (P8a)

P8 delas i tre PR:er efter ägarens beslut 2026-10-24: P8a (identitet och
grind), P8b (avgifter per börs i backtest), P8c (futures- och SHORT-backtest
på OKX-historiken). P8c delades sedan i P8c1 (motorn, PR #450) och P8c2
(kopplingen till validation, PR #451, `24c9a47c`; manuellt skript, ingen driftsatt tjänst, körd två gånger 2026-10-25).

Migration 112 (`112_strategy_venue_identity.sql`):

- `strategy_versions.venue` och `market_type`. Befintliga rader fylls inte
  i: NULL betyder "sparad före börsidentitet" och läses som Kraken SPOT, vilket
  är varje strategiversion som finns i dag. Kolumnerna läggs till utan
  standardvärde och får sedan `kraken` / `SPOT` som standard för nya rader;
  en OKX- eller futures-version måste ange det uttryckligen. CHECK: båda NULL
  eller ett giltigt par, och aldrig Kraken FUTURES.
- Challengers och Champions ärver identiteten från sin strategiversion
  (ingen egen kolumn).
- Triggern `champion_history_market_identity` (före insert, gäller alla som
  skriver Champions: Promotion Gate, PAPER Shadow-start, operatörsvägen och
  den automatiska återställningen) vägrar
  `FUTURES_CHAMPION_REQUIRES_OWNER_DECISION` för en futures-version som
  `seeded` eller `promoted`, och `CHAMPION_MARKET_MISMATCH` när en Champion
  ersätts av en version med annan börs eller marknadstyp (också vid
  återställning).

Promotion Gate v2 (`evaluate_promotion_policy`) avvisar samma fall innan
någon evidens vägs, med orsakskoderna
`futures_champion_requires_owner_decision` och `champion_market_mismatch`
(`checks.challenger_market`, `checks.champion_market`). För Kraken SPOT mot
Kraken SPOT är beslutet oförändrat. En futures-strategi kan nå PAPER Shadow
som research (beslut 5) men blir aldrig Champion automatiskt; en framtida
väg kräver ett eget ägarbeslut och en egen PR.

Ingen ändring av PAPER, Risk Guard, behörigheter eller LIVE. Migration 112
körs med `--apply-explicit 112_strategy_venue_identity.sql
--acknowledge-legacy-ledger` efter ägarens godkännande, före en release som
läser kolumnerna (promotion-grindens fråga väljer dem). Körd 2026-10-24
22:51 och driftsatt på `a97b58cb` (rapporterat av VPS-sessionen
brave-phoenix); båda befintliga strategiversioner har NULL.

Tester: `backend/tests/test_strategy_market_identity.py` (migrationen gör
ingen backfill, NULL = Kraken SPOT, varje avslag, oförändrat Kraken-beslut,
PostgreSQL: standardvärdet för nya rader, triggern vägrar futures-Champion
och byte av marknad, aldrig Kraken FUTURES).

### Avgifter per börs i backtest (P8b)

Status: **IMPLEMENTED, mergad (PR #449, `3b3c80cd`), driftsatt** med
worker-releasen `c5e6802f` (2026-10-24 23:43) och API/Test-Robot på
`445395f7`. Historiskt (2026-10-24): OKX-värdena inte satta. Aktuellt
(2026-10-25, bekräftat av inventory #90): `PAPER_FUTURES_MAKER_FEE_RATE=0.0002`
och `PAPER_FUTURES_TAKER_FEE_RATE=0.0005` satta (verifierade från kontot,
ägarens godkännande); `RESEARCH_OKX_SPOT_TAKER_FEE_RATE` inte satt.

**Ägarens beslut 2026-10-27: bara OKX-avgifter i hela systemet
(implementerat bakom `FEE_MODEL=okx-fees-v1`, se nedan).** Kraken används enbart som candle-källa, eftersom OKX inte
har hela historiken 2019–2020. Ingen Kraken-avgift ska finnas kvar som
kostnadskälla: PAPER på Kraken-priser, research på Kraken-historik, Shadow
och framtida OKX Spot/Futures PAPER räknar alla med OKX:s verifierade
kontovärden (SPOT → OKX Spot maker/taker, FUTURES → OKX Futures
maker/taker; researchens `okx:FUTURES`-val från 2026-10-25 står kvar för
strategier vars mål är futures). Ett saknat OKX-värde vägrar, aldrig en
återgång till `PAPER_FEE_BPS`. Konsekvenser och ordning:
`docs/self-improving-system-plan.md`, "Ägarbeslut 2026-10-27: avgifter".

**`FEE_MODEL=okx-fees-v1` (S2):** `backtest_fees.py` får en enda regel. En
SPOT-marknad kostar OKX SPOT taker-avgiften ur den verifierade
spot-profilen (`OKX_SHADOW_TAKER_FEE_BPS`, i produktionen 10 bps,
`okx-eea-spot-regular-2026-10-20-v1`, ägaren bekräftade 0,08 % / 0,10 %
2026-10-27), oavsett om candlarna kommer från Kraken eller OKX; OKX FUTURES
kostar `PAPER_FUTURES_TAKER_FEE_RATE` (5 bps). Kraken SPOT PAPER-fills tar
samma SPOT-avgift (`paper_spot_fee`: kolonin, Risk Guard, skyddsorder,
PAPER-utförandet, Agent #1:s lärande, advisorns ögonblicksbild,
episod-replay), så PAPER och research räknar identiskt; `PAPER_FEE_BPS` och
`RESEARCH_BACKTEST_FEE_MARKET` läses då inte. Ett annat
`RESEARCH_OKX_SPOT_TAKER_FEE_RATE` än spot-profilen vägrar att ladda. Varje
PAPER-fill sparar `fee_bps` och `fee_source` i `execution_order_events.details`
(händelsen `submitted`), och checkpoint-identiteten får `fee_model`, så en
lika stor OKX-avgift aldrig återanvänder en gammal Kraken-checkpoint.
Standard är `legacy`: allt nedan gäller oförändrat tills flaggan sätts.
Följder med flaggan på, i produktionen: PAPER 10 → 10 bps (oförändrat),
research för SPOT-strategier 5 → 10 bps per sida (0,20 → 0,30 % tur och
retur inklusive slippage; nya checkpoints, LONG-strategier behöver ny
validering), futures och SHORT 5 bps (oförändrat). Futures-PAPER och
OKX-shadow oförändrade.

En enda ägare för backtestavgiften per sida:
`backend/app/services/backtest_fees.py` (`backtest_fee`, `backtest_fee_bps`).
Ägarens beslut 2026-10-24: Kraken behåller `PAPER_FEE_BPS` byte-identiskt,
OKX använder verifierade kontovärden och ett saknat värde vägrar backtesten.
**Ägarens beslut 2026-10-25:** research på Kraken-historik (Test-Robot,
Research Hub, Strategy Lab, candidate validation, `POST /v1/backtest/run`)
ska räkna med OKX FUTURES taker-avgiften, för LONG och SHORT, eftersom PAPER
och LIVE ska handla på OKX. Det styrs av `RESEARCH_BACKTEST_FEE_MARKET`
(`kraken:SPOT` = `PAPER_FEE_BPS`, standard; `okx:FUTURES` =
`PAPER_FUTURES_TAKER_FEE_RATE`, vägrar utan den). Status: satt på VPS:en 2026-10-25 15:44:48Z (ägarens ja; `tc-env-set`, backup `/etc/tradingcenter/.env.bak-20261025-164448`); research, research-runner, research-review och API omstartade 15:44:48–15:45:12Z och verifierade (`/proc/<pid>/environ`, `backtest_fee` = 5 bps); Test-Robot-enheterna läser den vid nästa start. Avgiften ingår i checkpoint-fingeravtrycket, så
Kraken-checkpoints från före bytet (10 bps) återanvänds inte, och resultat
före och efter jämförs inte. PAPER på Kraken behåller `PAPER_FEE_BPS`.

| Marknad | Avgift | Inställning |
|---|---|---|
| Kraken SPOT-historik (och NULL) | `PAPER_FEE_BPS` (produktion 10), eller med `RESEARCH_BACKTEST_FEE_MARKET=okx:FUTURES` OKX FUTURES taker | `PAPER_FEE_BPS` resp. `PAPER_FUTURES_TAKER_FEE_RATE` (0.0005; ej satt = vägran) |
| OKX SPOT | verifierad taker-avgift | `RESEARCH_OKX_SPOT_TAKER_FEE_RATE` (andel, 0..0.01, ej satt) |
| OKX FUTURES | samma som futures PAPER-fyllningar | `PAPER_FUTURES_TAKER_FEE_RATE` (andel, ej satt) |

- En backtest fyller som taker (den försiktiga sidan); maker-avgifter används
  inte här.
- Ej satt OKX-värde ger `BacktestFeeUnavailable` med `backtest_fee_unverified`;
  Kraken FUTURES och okända börser ger `backtest_market_unsupported`. Ingen
  reserv till Kraken-avgiften eller till den andra OKX-avgiften.
- Research candidate validation, walk-forward-protokollet
  (`build_walk_forward_execution_protocol`) och checkpoint-fingeravtrycket
  läser avgiften bara härifrån; ett test vägrar att de läser
  `paper_fee_bps` direkt. Med standardvärdet är Kraken-resultat, protokoll
  och checkpoints oförändrade (de gyllene fingeravtrycken från P7 gäller);
  med `okx:FUTURES` bär de OKX-avgiften och får nya fingeravtryck.
- Checkpoint-fingeravtrycket för en OKX-historik (`history_source`) bär den
  upplösta avgiften: ett ändrat OKX-värde ogiltigförklarar OKX-checkpoints men
  rör aldrig en Kraken-checkpoint, och utan verifierat värde vägrar det.
- Research validation läser i dag bara Kraken SPOT-historik
  (`historical_candles`) och tar avgiften enligt
  `RESEARCH_BACKTEST_FEE_MARKET`; att läsa
  OKX-historiken och skicka dess `history_source` gör bara P8c2:s skript
  (mergad, PR #451; manuellt skript, ingen driftsatt tjänst).

Ingen ändring av PAPER, Risk Guard, behörigheter eller LIVE, ingen migration.
Tester: `backend/tests/test_backtest_fees.py`.

### Futures- och SHORT-backtest (P8c1)

Status: **IMPLEMENTED, mergad (PR #450, `c5e6802f`), driftsatt** med
worker-releasen `c5e6802f` (2026-10-24 23:43); ingen research-väg anropar
motorn utom P8c2:s manuella skript (mergad, PR #451; ingen driftsatt tjänst, körd manuellt två gånger 2026-10-25).

`backend/app/services/futures_backtest.py` (`run_futures_backtest`) spelar
upp färdiga öppna/stäng-signaler på stängda OKX FUTURES-candles. Motorn är
ren: den läser ingen databas och har ingen befogenhet över PAPER, Risk Guard,
behörigheter eller LIVE. Den återanvänder futures PAPER-modellens kontrakts-
matematik (`pnl_for`, `initial_margin`, `liquidation_price`,
`effective_leverage_cap`, `fee_amount`; kontraktsstorlek och
underhållsnivåer från `okx_futures`) och samma fundingtecken som
`funding_payment`. Avgiften kommer från P8b (`PAPER_FUTURES_TAKER_FEE_RATE`;
ej satt vägrar), slippage från `PAPER_FUTURES_SLIPPAGE_BPS` och
likvidationsavgiften från `PAPER_FUTURES_LIQUIDATION_FEE_RATE`
(`FuturesBacktestConfig.from_settings`).

Ägarens beslut 2026-10-24:

- SHORT bara för en strategi som uttryckligen säger `direction = short`; en
  LONG-strategi speglas aldrig. `FuturesBacktestConfig.direction` låser
  sidan för hela körningen, och ingen position vänds.
- Hävstång 1x som standard, högst 3 och aldrig över instrumentets eller
  nivåns tak (`leverage_out_of_range`).
- Fyllning på signalcandlens stängning, flyttad mot handlaren med
  slippage, som taker. Stop-loss, take-profit och likvidation avgörs på
  mark-candles; en gap genom stoppen fyller på trade-öppningen, och träffas
  stopp och take-profit i samma candle räknas stoppen. En likvidation (mark
  öppnar bortom likvidationspriset) förlorar positionens isolerade margin.
- Saknad mark-candle (`mark_history_missing`), lucka i trade-historiken
  (`trade_history_gap`), saknad publicerad funding (`funding_history_gap`),
  funding utanför candle-rutnätet, signal utanför historiken eller saknade
  nivåer (`tiers_missing`) vägrar backtesten. Ingen publicerad räntesats
  räknas aldrig som noll funding.
- Som i PAPER (P5) kräver en öppning en stop-loss mellan likvidationspriset
  och ingången; annars avvisas signalen (`protective_levels_invalid`,
  `stop_loss_required`) och ingen affär görs.

Belopp är i kontraktets prisvaluta (`BTC-USD` → USD). Ingen
avvecklingsväxling (USDC/USD) görs, så resultatet är research-evidens om
avkastning, aldrig en siffra i USD-PAPER-boken; resultatet säger det själv
(`assumptions.settlement_fx = not_applied`). Kontraktsvillkoren är de som
skickas in för körningen och sparas i resultatet.

Ingen migration och ingen import körs. Riktiga OKX-körningar kräver
importerad historik (P7, ägarens beslut per körning; importerad 2026-10-25)
och kopplingen i P8c2 (mergad, PR #451; manuellt skript, körd två gånger
2026-10-25).
Tester: `backend/tests/test_futures_backtest.py` (handräknade LONG- och
SHORT-affärer, funding med PAPER-tecknet, stopp och gap, take-profit,
likvidation vid 3x, avvisade nivåer, varje vägran, P8b-avgiften och att
motorn bara importerar ren kontraktsmatematik).

### Futures-validering (P8c2)

`backend/app/services/futures_research_validation.py` kopplar P8c1-motorn
till de befintliga research-delarna; `backend/scripts/validate_futures_candidate.py`
kör den. Sedan migration 113 lagras resultatet av `--apply` i
`futures_research_validations` (se "Futures-valideringsresultat"). Ägarens
beslut 2026-10-24:

- **Exits:** exit-regler (ANY), stop-loss och take-profit från genomets
  `research_entry_risk` och maximal hålltid (`research_max_hold_minutes`,
  annars samma stilgräns som SPOT-replay: swing 4320, day 1080 minuter). En
  strategi med `research_exit_policy` (trailing, ATR-trail, partial exit)
  vägras (`futures_exit_policy_not_supported`); utan `research_entry_risk`
  vägras den (`entry_risk_required`, varje futures-öppning kräver stopp), och
  struktur-stoppet (`structure-20-atr-research-v1`, byggt på tidigare lows)
  vägras för SHORT.
- **Kontraktsvillkor:** läses live från OKX:s publika API (instrument och
  positionsnivåer) när körningen startar och sparas i resultatet och i
  checkpoint-fingeravtrycket. Kan de inte läsas vägras körningen.
  Fundingintervallet tas från den lagrade fundinghistoriken och måste vara
  jämnt (`funding_interval_inconsistent`); ingenting gissas.
- **Grind:** fönstren byggs med `build_walk_forward_windows` och
  research-inställningarna, sammanfattningen med `summarize_walk_forward`
  och domen med den oförändrade `challenger_eligibility`. Jämförelserna går
  genom samma motor och kostnader: håll från första testcandlen (köp och
  håll för LONG, sälj och håll för SHORT) och SMA-trend på samma sida (20 ×
  4 h i bascandles, bara tidigare stängningar). Resultatet märks
  `okx:FUTURES` och LONG/SHORT och blandas aldrig med Kraken-resultat.
  Inget skrivs till kandidaten, Challenger Registry eller Champion, och P8a
  stoppar en futures-Champion (`promotion =
  futures_champion_requires_owner_decision`).
- **Start:** skriptet är torrkörning som standard: det kontrollerar
  kandidaten, avgiften (P8b), kontraktet och den lagrade historiken och
  skriver ut planen utan att köra något. `--apply` kör walk-forward,
  checkpointar varje färdigt fönster och skriver ut resultatet. Mer än 90
  dagar kräver `--long-range-approved`, ägarens beslut per körning.
  `--leverage` 1–3 (standard 1), `--capital` per testfönster (standard 100
  som Kraken-research; kontrakt är hela lotter, så för lite kapital syns som
  `size_below_minimum` och ger inga affärer). Test-Robot och Research Hub
  kopplas i en senare PR.
- **Kortare futures-fönster** (ägarens beslut 2026-10-25): OKX publicerar
  funding bara cirka 3 månader bakåt (tidigaste i dag cirka 2026-07-20), så
  produktionens fönster (365 dagars träning, 90 dagars test, 4 fönster) ger
  inget fönster på futures-historiken. `--test-days` (7 till
  research-inställningen, alltså bara kortare) och `--anchor test_start`
  gäller en körning (`futures_walk_forward_settings`). Träning, purge (1440
  minuter), embargo (7 dagar) och challenger-grinden (minst 4 fönster, 10
  affärer och så vidare) är oförändrade. Torrkörningen visar
  `windows_planned`, och resultatet och checkpoint-fingeravtrycket bär
  inställningarna (`walk_forward_settings`). Med embargot oförändrat ger 16
  testdagar 4 fönster mellan 2026-07-21 och 2026-10-24; 21 testdagar ger bara
  3.
- **Fönster utan publicerad funding** (ägarens beslut 2026-10-28, alternativ
  A för S7): perparnas egna trade- och mark-candles finns från 2026-04-01,
  men OKX lämnar ut funding bara från cirka 2026-07-27 (vi har lagrat från
  2026-07-20), och äldre funding går inte att hämta i efterhand.
  `--funding-gaps not-modelled` kör ett fönster som börjar före den första
  lagrade fundingraden utan funding (`funding_model = not_modelled` på just
  det fönstret, och strategi och jämförelser likadant) i stället för att
  vägra; ett fönster från den första raden och framåt använder de
  publicerade raderna som vanligt. Kandidat, mark-candles, avgift, kontrakt
  och grind är oförändrade, och en saknad mark-candle vägrar fortfarande.
  Körningen är utforskande: varje fönster bär sin `funding_model`,
  resultatet bär `funding_coverage` (första publicerade rad, antal fönster
  med och utan funding, `evidence = exploratory_never_okx_futures_evidence`),
  och skriptet checkpointar och lagrar ingenting
  (`futures_validation_record` vägrar ett sådant resultat,
  `record_funding_not_modelled`). Det är aldrig OKX futures-evidens; den
  kommer bara ur fönster med publicerad funding. Utan flaggan är beteendet
  som förut. Når resultatet inte upp till något bra, är nästa steg att
  vänta tills den löpande fundinginsamlingen räcker (ägarens alternativ C).
- **Två fel som första körningen av alternativ A hittade (2026-10-28):**
  `PostgresVenueHistoryRepository` läser nu `open_time` och `funding_time` i
  UTC (`_venue_utc`). Databassessionens tidszon kan vara lokal, och aware
  tider i samma zon subtraheras och stegas efter väggklockan, så funding med
  8 timmars mellanrum över sommartidsbytet 2026-10-25 lästes som 7 timmar
  (`funding_interval_inconsistent`). Den löpande insamlingen räknade redan i
  UTC och påverkades inte. Skriptet rapporterar en tvåsidig kandidat
  (`direction = both`) i stället för att krascha på `plan["side"] = None`.
- **Utfall av alternativ A (2026-10-28):** ingen SHORT- eller tvåsidig
  strategi ser lovande ut. De flesta gjorde 0–7 affärer på 5,5 månader
  (grinden kräver minst 10). Bara `bearish-trend v5-4h` (#381) på BTC
  klarade grinden (22 affärer, +1,29 % per fönster, profit factor 1,93), men
  i de två fönstren med publicerad funding gav den −1,45 % och +0,22 %, och
  på ETH förlorade den. De tvåsidiga #382 och #384 gjorde 2–7 affärer och
  klarade varken grinden eller sidkontrollen (LONG-sidan förlorade).
  Sälja och behålla gav i snitt −4,3 % (BTC) och −6,7 % per fönster (ETH).
  Enligt ägarens beslut gäller alternativ C: SHORT-spåret vilar tills den
  löpande fundinginsamlingen (`tradingcenter-okx-candle-archive.timer`)
  räcker till ett test med publicerad funding i varje fönster.

Motorn fick i P8c2 maximal hålltid (`max_hold_minutes`, stängning vid
första candle-stängningen på eller efter gränsen) och `require_stop_loss`,
som bara jämförelserna stänger av; en strategi öppnar aldrig utan stopp.
`window_metrics` ger varje fönsters rad i den form `summarize_walk_forward`
och challenger-grinden läser.

Signalerna kommer från den oförändrade regelutvärderingen
(`evaluate_registered_strategy` över `prepare_multitimeframe_backtest`,
exit före entry) på OKX FUTURES trade-candles; reglerna utvärderas som de är
skrivna och sidan kommer bara från `rule_spec.direction`. Historiken läses
bara ur `venue_historical_candles` och `venue_funding_history` med de nya
läsarna `PostgresVenueHistoryRepository.get_candles_between` och
`get_funding_between`; ingen tidsram syntetiseras, inget fylls i och en
saknad tidsram vägrar (`trade_history_missing`). Checkpoints sparas i
`research_validation_checkpoints` under ett fingeravtryck vars
`history_source` (P7) anger OKX FUTURES, sida, hävstång, kapital, period
och kontraktsvillkor, så det aldrig matchar en Kraken-checkpoint och ändrade
villkor aldrig återanvänder ett fönster. Kandidatvalideringen för Kraken är
oförändrad: en SHORT-strategi parkeras där som tidigare.

Ingen migration. Historiskt (2026-10-24): ingen OKX-historik importerad och
ingen körning gjord.

**Aktuellt (2026-10-25), rapporterat av VPS-sessionen brave-phoenix, alla
steg efter ägarens godkännande:**

- **Import:** BTC och ETH X-Perps har trade-candles 60m och 240m och
  mark-candles 60m från 2026-04-01, och funding från 2026-07-20 08:00Z (290
  poster var åttonde timme). Inga luckor.
- **Avgift i `.env`:** verifierad från kontot med
  `verify_okx_xperp_contracts.py` (Lv1, avgiftsgrupp 7: maker 0,02 %, taker
  0,05 %; kontot avräknar i USDC). `PAPER_FUTURES_MAKER_FEE_RATE=0.0002` och
  `PAPER_FUTURES_TAKER_FEE_RATE=0.0005` är satta. `PAPER_FUTURES_EXECUTION_ENABLED`
  är fortfarande osatt.
- **Första körning:** Barbro Lundgren (`37cb374d`), LONG, BTC/USD:XPERP,
  2026-07-21 till 2026-10-24, `--anchor test_start --test-days 16`, 1x,
  kapital 100, från den låsta releasen `0ca951df`; 122 s. Resultatet ligger i
  `/var/lib/tradingcenter/research-futures/37cb374d-btc-long-20261025.json`.
  - Strategin: medel −3,48 % per fönster, alla 4 fönster negativa, 73
    affärer (18 vinster), sämsta drawdown 5,14 %, inga likvidationer.
  - Jämförelser: håll +5,08 % och SMA-trend +2,96 % i medel.
  - Grinden: **inte godkänd** (`one_or_more_challenger_gates_failed`: positiv
    medelavkastning, slår håll och slår SMA-trend fallerade; drawdown, antal
    affärer och antal fönster godkända). Promotion spärrad (P8a).
  - 4 checkpoints sparades under `futures-validation-v1`.
- **Rättning efter körningen (`futures-validation-v2`):** v1:s fönsterrader
  saknade affärsresultat, avgifter och slippage, så sammanfattningens profit
  factor, brutto- och nettoresultat och exekveringskostnad blev noll eller
  `null`. Grindens dom påverkades inte: den läser bara medelavkastning,
  jämförelsedeltan, drawdown, antal affärer och fönster. v2 fyller fälten, och
  v1:s checkpoints återanvänds aldrig (rättningen mergad i PR #454,
  `e7333766`).
- **Omkörning v2:** samma kandidat och inställningar från den låsta releasen
  `e7333766`; 120 s. Resultatet ligger i
  `/var/lib/tradingcenter/research-futures/37cb374d-btc-long-20261025-v2.json`,
  checkpoint-fingeravtryck `075cd12d…`, 4 checkpoints.
  - Strategin: medel −3,48 % per fönster, sammansatt −13,23 %, sämsta
    drawdown 5,14 %, 73 affärer (18 vinster, 24,7 %), bruttovinst 6,74,
    bruttoförlust 20,66, netto −13,92, exekveringskostnad 13,87, profit
    factor 0,33. Inga likvidationer; exekveringskostnaden är i stort sett
    hela nettoförlusten.
  - Jämförelser: håll medel +5,08 % (profit factor 3,66), SMA-trend medel
    +2,96 % (profit factor 1,56).
  - Grinden: **inte godkänd** (samma tre villkor fallerade; drawdown, antal
    affärer och antal fönster godkända). Promotion spärrad (P8a). Inget
    skrevs till kandidat, Challenger eller Champion.
- **Drift:** ingen tjänst byttes för körningarna; releaserna `0ca951df` och
  `e7333766` stagades och låstes men aktiverades inte. P8c2 är fortfarande
  ett manuellt skript, ingen driftsatt tjänst.

Tester: `backend/tests/test_futures_research_validation.py` (vägrade
genomer, sidan från specen, LONG och SHORT genom den oförändrade grinden,
checkpoint och återanvändning, fingeravtryck, saknad mark-candle, ojämn
funding, för lite kapital, overifierad avgift, skriptets torrkörning och
gränser, PostgreSQL-läsarna).

### Futures-valideringsresultat (ägarens beslut 2026-10-25, delsteg A)

Status: mergad (PR #468, `5a8598bc`) och driftsatt 2026-10-25 (migration 113 körd, API på `5a8598bc`); en del av
arbetet "Futures-resultat och SHORT-strategier" som ägaren godkände
2026-10-25 (delsteg A; sedan knowledge-rättningen, B1, B2 och B3). Inget
P-nummer.

- **Varför en egen tabell.** `research_experiments` saknar börs och
  marknadstyp, och ett tjugotal läsare (Challenger-grinden, kalibrering,
  lärande, Knowledge Bank, Strategy Lab discovery) läser den som Kraken
  SPOT-bevis. Ett futures-resultat där skulle bli spot-bevis.
- **`futures_research_validations`** (migration
  `113_futures_research_validations.sql`, bara tillägg): en rad per lagrat
  resultat med kandidat, `okx`/`FUTURES`, symbol, sida (`long`/`short`),
  hävstång, kapital per fönster, period, testdagar och ankare, antal fönster
  och affärer, medelavkastning, profit factor, grindens utfall, versioner,
  checkpoint-fingeravtryck och hela resultatet (`result`, fönster,
  jämförelseindex, kostnader, kontraktsvillkor) oförändrat. Samma
  kandidat, fingeravtryck och version är en rad (en omkörning skriver
  inget nytt). Raden följer kandidaten vid en operatörsradering (`on delete
  cascade`, som checkpoints).
- **Skrivare:** bara `backend/scripts/validate_futures_candidate.py`.
  `--apply` lagrar resultatet efter körningen; `--import-json FILE` lagrar
  resultatet ur en tidigare utskriven rapport (torrkörning utan `--apply`,
  kandidaten måste finnas). Ett ofullständigt resultat (saknad identitet,
  period, version, fingeravtryck eller grindutfall, fel marknad) vägras i
  stället för att lagras halvt.
- **Läsare:** bara Strategy Lab. `GET /v1/research/strategies` ger varje
  strategi `futures_validations` (de tio senaste, utan hela resultatet,
  märkta `market = okx:FUTURES`, `research_only = true`); `null` när
  tabellen inte kan läsas, aldrig en tom lista. Fältet ändrar aldrig status,
  ursprung, återanvändbarhet eller vägen till Challenger (P8a spärrar
  futures-Champion). Gränssnittet kommer med P9.
- **Skydd:** `backend/tests/test_futures_research_records.py` håller listan
  över filer som nämner tabellen och repositoryt explicit och kontrollerar
  att futures-koden aldrig skriver `research_experiments`.

Driftsättning 2026-10-25 (ägarens godkännande): migration 113 via Deploy
VPS `migrate` (körning #95, 12:47:18Z), därefter API:t på `5a8598bc`
(`deploy-api`, körning #96). Barbro Lundgrens v2-resultat
(`/var/lib/tradingcenter/research-futures/37cb374d-btc-long-20261025-v2.json`)
lästes in från den låsta releasen med `--import-json … --apply` (ägarens
godkännande): `created: true`, en andra körning `created: false`. Tabellen
har en rad: `37cb374d…`, BTC/USD:XPERP, long, hävstång 1, 4 fönster, 73
affärer, medel −3,48 %, profit factor 0,33, grinden inte godkänd, `source =
json_import`. v1-filen (`37cb374d-btc-long-20261025.json`, med null-profit
factor-felet) lästes avsiktligt inte in.

### SHORT-kandidater ur parkerade idéer (B1)

Status: IMPLEMENTED i repot; ingen migration. Delsteg B1 i arbetet
"Futures-resultat och SHORT-strategier" (ägarens beslut 2026-10-25).

- **Utgångsläge (VPS, read-only 2026-10-25):** 132 kandidater är parkerade
  för `short_side_execution` (102 `short`, 12 `both`, 18 utan riktning).
  Bara 9 har både entry- och exit-regler, ingen har stop-loss
  (`research_entry_risk`), och nästan alla saknar features.
- **`backend/app/services/futures_short_derivation.py`:** en parkerad idé
  kan härledas när den är explicit `direction = short` (aldrig `both`,
  ospecificerad eller en speglad LONG), har entry- och exit-regler, inga
  saknade features (`required_features` tom), ingen exit-policy som
  futures-motorn inte kan köra och ingen stop-loss redan. Härledningen
  lägger bara till `research_entry_risk` = `atr-entry-risk-v1` (ATR-multipel
  0,5–6, standard 2; take-profit 0,5–10 R, standard 2, eller ingen;
  ATR-tidsram standard strategins minsta) och kopierar reglerna, sidan och
  allt annat i genomet oförändrat. `futures_strategy_plan` måste acceptera
  resultatet, annars lagras inget. Varje vägran har en orsakskod.
- **`backend/scripts/derive_futures_short_candidates.py`:** listar utan
  argument alla parkerade idéer med orsak (read-only); `--candidate-id` /
  `--all-eligible` visar härledningarna; `--apply --operator-approved`
  lagrar dem med `create_manual_research_candidate` som frysta
  `manual`-utkast utan research-källa (idempotent per design-fingeravtryck,
  härkomst i `evidence.provenance.futures_short_derivation`). Ingen
  research-worker validerar ett `manual`-utkast av sig själv; en
  futures-validering är ägarens beslut per körning
  (`validate_futures_candidate.py`). Den parkerade idén ändras aldrig.
- Inget rör PAPER, Risk Guard, behörigheter eller LIVE; en härledd
  kandidat kan aldrig bli Champion (P8a).

Tester: `backend/tests/test_futures_short_derivation.py` (behörighet och
orsakskoder, gränser, oförändrade regler, deterministiskt id, en härledd
kandidat genom futures-valideringen som SHORT, skriptets list-, torr- och
lagringsläge, PostgreSQL: listning och idempotent `manual`-utkast).

### Handskrivna SHORT-strategier (B2)

Status: IMPLEMENTED i repot; ingen migration. Delsteg B2, ägarens två
strategier 2026-10-25 ("Bearish Trend Short v1" 4h och "Overbought Fade
Short" 1h).

- **`backend/app/services/futures_short_strategies.py`** fryser den del av
  ägarens text som futures-researchvägen kan köra i dag som
  `research_rule_spec_v1`-genom med `direction = short` och ATR-stop,
  märkta `v1-approx`. Jämförelser av två värden (EMA20 < EMA50, close <
  EMA20, −DI > +DI, close över/under Bollinger) är booleska
  `derived_expression`-adaptrar, samma mekanism som Strategy Lab kompilerar
  `compare_to` till; ett saknat värde gör adaptern okänd och entry
  misslyckas (fail closed). Stödavståndet i ATR = (close −
  `nearest_support`)/`atr_14` är en numerisk adapter
  (`short_support_distance_atr`), och ägarens minimum (1,5 resp. 1,2) står i
  entry-regeln (`gte`). En adapter med en numerisk konstant är inte
  `auto_implementable` och blir okänd på varje ljus: så såg den första
  versionen ut, och alla sex valideringskörningar 2026-10-25 (Per, Isak och
  Dagny × BTC/ETH, kandidaterna `02cc56e1`, `a1ecf5cf`, `cd5e4c02`) fick
  därför 0 entries. De resultaten säger inget om strategierna. Rättelsen
  ändrar genomet och därmed kandidat-id:t; de tre gamla kandidaterna ligger
  kvar som utkast och ska inte valideras igen.
- **Förenklingar (lagras i `hypothesis.approximations` och
  härkomsten):** ATR-stop (2,0× resp. 1,5×) i stället för stopp ovanför
  swing-high; hela positionen vid 1,4R resp. 1,0R (eller close under
  BB-mitten) i stället för delutgång, breakeven och trailing; "close över
  EMA20" en bar i stället för två i rad; motorns fasta kassaandel i stället
  för risk-%; Fade på 1h (15m-historik saknas). 1d-regimen (close < 1d
  EMA200) kräver 1d OKX-historik och 200 dagsljus; `--no-regime` lämnar
  den ute. Motortilläggen för det som saknas är egna PR:er.
- **Historik:** 1d, 4h-mark och 15m importerades 2026-10-25 (se "OKX-historik
  (P7)"); 1d-regimen kan i praktiken inte användas förrän 200 dagsljus finns
  före testfönstret.
- **`v2-full` (standard sedan motorn v2):** samma regler med
  `futures_risk`: swing-stopp (20 barer, buffert 0,35 resp. 0,3 ATR, band
  1,1–2,3 resp. 0,8–1,8 ATR), 45 % ut vid 1,4R resp. 60 % vid 1,0R eller när
  close går under BB-mitten, stoppet låst på +0,2R resp. +0,1R, trailing
  2,0 resp. 1,5 ATR från 1,4R resp. 1,0R, "close över EMA20 två barer i
  rad", risk 0,9 % resp. 0,7 %, maxtid 30 barer (4h) resp. 12 (1h) / 24
  (15m). Fade kan köras på 15m. Kvar är tolkningarna i
  `FULL_INTERPRETATIONS` (intervall eller tvetydigt tecken i ägarens text),
  som lagras med kandidaten.
- **Testa före lagring (ägarens beslut 2026-10-25: "först testa och se om de
  ger vinst innan vi sparar dem"):** `validate_futures_candidate.py
  --strategy bearish-trend-short|overbought-fade-short` (med `--variant`,
  `--fade-timeframe`, `--no-regime`) kör strategin direkt ur koden genom
  samma futures-validering och skriver bara ut resultatet: ingen kandidat,
  ingen checkpoint och ingen rad i `futures_research_validations`
  (`"stored": false`). Sparas strategin senare får den samma id
  (deterministiskt design-fingeravtryck) och kan valideras igen med
  `--candidate-id`, då med checkpoints och lagrat resultat.
- **`backend/scripts/create_futures_short_strategies.py`** visar genomen och
  förenklingarna (torrkörning; `--variant full|approx`,
  `--fade-timeframe 15|60`); `--apply --operator-approved` lagrar dem som
  frysta `manual`-utkast (idempotent per design-fingeravtryck). Inget
  validerar dem automatiskt; en futures-validering är ägarens beslut per
  körning.

Tester: `backend/tests/test_futures_short_strategies.py` (SHORT med stop och
accepterad av futures-planen, ägarens siffror, adaptrar inkl. fail closed,
varje adapter `auto_implementable` och upplöst genom samma resolver som
regelutvärderingen,
körning genom futures-valideringen som SHORT, skriptets lägen, PostgreSQL).

### SHORT i Research Hub på Kraken-historik (ägarens beslut 2026-10-25)

Status: IMPLEMENTED i repot; ingen migration. Ägarens beslut: en SHORT-strategi
testas i Research Hub på Krakens långa SPOT-prishistorik (2020–2026, samma
block och holdout som andra profiler), med OKX:s futures-kostnader, och PAPER
och LIVE använder bara OKX-data.

- **Profiler** (`research_test_profiles.PROFILES`, `direction = "short"`,
  `is_short_profile`): `futures-short-bearish-trend-4h` (Bearish Trend Short v1,
  4h, utan det valfria 1d-regimfiltret), `futures-short-overbought-fade-1h` och
  `futures-short-overbought-fade-15m` (borttagen ur profillistan
  2026-10-26 tillsammans med `-15m-v3`, på ägarens begäran sedan testerna
  tagits bort; strategierna `v2-15m`/`v3-15m` finns kvar i
  `run_futures_short_candidates.STRATEGIES`), alla `v2-full`, och
  `futures-short-bearish-trend-4h-v3` (spec `v3-4h`, samma regler med
  stopptak, nedan), BTC/USD och ETH/USD. `GET /v1/research/profiles` visar dem
  med `direction`.
- **Första testet (ägaren, 2026-10-25, `futures-short-bearish-trend-4h` g0,
  kandidat `2f7a77e3`):** alla 10 block klara utan fel eller vägrade block,
  men nästan inga affärer: BTC 1 affär i block 1–4 (+0,8 USD på 100 USD per
  fönster) och 2 i holdout (−0,4 USD), ETH 0. Grinden underkänd
  (`minimum_trades`; ETH också `positive_mean_return`). Orsak: av ungefär 150
  SHORT-signaler på BTC avvisades nästan alla av stoppbandet, eftersom
  20-staplars swing-high i en nedtrend låg mer än 2,3 ATR bort.
- **Stopptak (ägarens val 2026-10-25, "1"):** ägarens "cap 2.3" läses som
  ett tak: `futures_risk.stop.over_max = "cap"` placerar ett swing-stopp som
  ligger längre bort än `max_atr` på `max_atr`, och bara ett stopp närmare än
  `min_atr` avvisas. Det är en ny fryst version (Bearish Trend Short v3,
  profil `futures-short-bearish-trend-4h-v3`); `v2-4h` och dess resultat är
  oförändrade. Overbought Fade har samma tvetydighet ("max 1.8"), men taket
  gäller bara Bearish Trend tills ägaren beslutar annat. **Uppdaterat
  2026-10-25 (ägarens beslut):** Overbought Fade får samma princip, 20-staplars
  swing-high, ett stopp längre bort än 1,8 ATR läggs på 1,8 ATR och bara ett
  stopp närmare än 0,8 ATR avvisas, som ny fryst version v3 (specarna
  `v3-1h`/`v3-15m`, profilerna `futures-short-overbought-fade-1h-v3` och
  `-15m-v3`); v2 är oförändrade.
- **Bearish Trend Short v1.1, lossade filter (ägarens beslut 2026-10-25):**
  v3 handlade fortfarande nästan inte alls (mål 8–15 affärer på BTC/USD
  block 1–4), så bara entryfiltren lossas: ADX(14) > 15 (v3: > 18), kravet
  −DI > +DI tas bort, RSI(14) 25–65 (v3: 30–60) och stödavstånd ≥ 1,2 ATR
  (v3: ≥ 1,5; saknad nivå ger ingen entry). Stopp (20-staplars swing-high +
  0,35 ATR, tak 2,3 ATR, under 1,1 ATR avvisas), exit (45 % vid +1,4R, 0,2R
  låst, 2,0 × entry-ATR trailing från lägsta low efter +1,4R, stängning över
  EMA20 två staplar i rad, 30 staplar), 0,9 % risk och inget 1d-regimfilter
  är v3:s. Ny fryst version: spec `v4-4h`, profil
  `futures-short-bearish-trend-4h-v1-1`
  (`futures_short_strategies.bearish_trend_short_loosened`). Nästa steg om
  den fortfarande handlar för lite, utan stödfiltret: spec `v5-4h`, profil
  `futures-short-bearish-trend-4h-v1-1-nostructure`. v3 är oförändrad.
- **Resultat block 1–4 (VPS-sessionen, 2026-10-26, läsläge):** v2 (#376,
  `2f7a77e3`) svälter av stoppregeln (0–4 entries per block, BTC 1 affär,
  ETH 0). v3 (`c1fd2425`) 0 avvisade entries men 24 resp. 27 affärer med
  ca 25 % vinstandel, netto BTC −4,0 och ETH −3,6 USD (bara block 1
  positivt på BTC). v1.1 (`5639fd09`) 36/42 affärer, netto −6,2/−4,4.
  Utan strukturfilter (`1722a49c`) ca 250 affärer per symbol, netto
  −25,5/−39,6 och upp till 8,5 % drawdown: stödavståndet håller strategin
  selektiv. Alla underkända (`minimum_trades` eller `positive_mean_return`).
  Ingen version har haft 1d-regimen, och block 1–4 domineras av upptrender.
- **v3 + 1d-regim med ägarens RSI-band (ägarens val 2026-10-26):** v3
  plus originaltextens "1d close < 1d EMA200" (senaste stängda dagsljuset,
  bara när EMA200 har 200 dagsljus, `ema_200_warmup_complete`) på Krakens
  egen 1d-historik, och RSI(14) enligt ägaren: normal 30–70 eller aggressiv
  20–80 (v3: 30–60). Stopp, exits, maxtid och risk är v3:s. Två nya frysta
  versioner: spec `v6-4h` (normal, nyckel
  `bearish-trend-short-v3-full-cap-regime-1d-rsi30-70`, profil
  `futures-short-bearish-trend-4h-v3-regime`) och `v7-4h` (aggressiv,
  `…-rsi20-80`, profil `futures-short-bearish-trend-4h-v3-regime-aggressive`),
  båda `development_only` (bara block 1–4; familjens holdoutår är redan
  sedda). Jämfört med v3 ändras alltså två saker, regimen och RSI-bandet;
  resultatet visar deras sammanlagda effekt. Ett ändrat RSI-band vägras
  utanför dessa versioner, och v2, v3, v2-full med regim (B2-skriptens
  standard) och övriga strategier har samma nyckel och kandidat-id som
  förut (testat). Grindens krav på minst 10 affärer per symbol gäller
  oförändrat. Tester: `backend/tests/test_futures_short_strategies.py`
  (v3:s regler med bara RSI-bandet ändrat plus regimen, oförändrade lagrade
  kandidater, Kraken-proxy där bredare RSI bara lägger till entries vid
  fallande dagstrend och regimen ger inga vid stigande, profilerna löser
  till runnern). Mergad (PR #488, `2f0aa406`) och driftsatt 2026-10-26
  (API 02:02:55Z, Test-Robot 08:42:31Z); kandidaterna `21409fb6` (v6, RSI
  30–70) och `38e43691` (v7, RSI 20–80). Inget test köat av driftsättningen.
  **Pensionerade samma dag** (ägarens rättelse: RSI är en
  överköpt/översåld-signal med mitten 50, inte ett band); ersatta av Bearish
  Pullback Short nedan. RSI 30–70-versionen hann testas (8 klara block,
  2026-10-26 08:34–09:42Z på `2f0aa406`). PR #490 tog bort profilerna ur
  `PROFILES`; eftersom kön validerar varje lagrad post mot sin profil blev
  hela kön oläsbar och varje `/v1/research/queue`-anrop gav 503 på
  `7d7e459a` (2026-10-26 10:19Z och framåt, inga poster skrivna eller
  förlorade). Rättelse: profilerna ligger kvar med `retired: True`
  (`is_retired_profile`); en pensionerad profil visas inte i
  `describe_profiles`, och `profile_entry`/`validation_batch_entries` vägrar
  nya tester, medan lagrade tester laddas som förut. Ta aldrig bort en
  profil som har lagrade tester; pensionera den. Test:
  `backend/tests/test_retired_research_profiles.py`. Rättelsen mergad (PR
  #492, `12f1f7fb`) och driftsatt 2026-10-26 10:49Z (API och Test-Robot);
  kön laddar igen med alla 327 poster.
- **Bearish Pullback Short (ägarens val 2026-10-26):** RSI som signal: SHORT
  när RSI(14) är överköpt, ≥ 70 (normal) eller ≥ 80 (aggressiv), i en
  nedtrend (4h EMA20 < EMA50 och senaste stängda 1d close < 1d EMA200, EMA200
  uppvärmd), med v3:s ADX(14) > 18 och stöd ≥ 1,5 ATR under priset. v3:s
  close < EMA20 och −DI > +DI tas bort: en studs som ger RSI 70 ligger
  praktiskt taget aldrig under EMA20 med säljtrycket kvar. Exit: EMA20 >
  EMA50 på två stängda 4h-ljus i rad (nedtrenden vänder; ägarens val). Den
  först valda "två stängningar över EMA50" togs bort före bygget: en studs
  med RSI 70 ligger redan över EMA50, så exit gällde på entryljuset och
  ingenting öppnades (0 entries på syntetiska data, 20/12 med EMA20 > EMA50).
  Stopp: 20-staplars swing-high + 0,35 ATR, längre bort än 2,3 ATR läggs på
  2,3 ATR och närmare än 1,1 ATR läggs på 1,1 ATR (`under_min = "floor"`,
  nytt, ägarens val), aldrig avvisat. Delutgång 45 % vid +1,4R, låst +0,2R,
  trailing 2,0 ATR, risk 0,9 %, maxtid 30 staplar som v3. Frysta versioner:
  spec `v8-4h` (`bearish-pullback-short-v1-rsi70`, profil
  `futures-short-bearish-pullback-4h-rsi70`) och `v9-4h` (`…-rsi80`, profil
  `futures-short-bearish-pullback-4h-rsi80`), familj och lineage
  `futures-short-bearish-trend`, båda `development_only` (block 1–4). Övriga
  strategier har samma kandidat-id som förut (testat mot `main`). Tester:
  `backend/tests/test_futures_short_strategies.py` (regler och siffror,
  exit aldrig sann på ett entryljus, normal och aggressiv skiljer bara i
  RSI-gränsen, `under_min` vägrar okända värden och saknas i tidigare
  planer, golvet på 1,1 ATR, Kraken-proxy där studsar ger entries bara vid
  fallande dagstrend och ≥ 80 ger en delmängd av ≥ 70, profilerna löser
  till runnern). Mergad (PR #490, `7d7e459a`) och driftsatt 2026-10-26
  (API 10:14:17Z, Test-Robot 10:16:01Z); kandidaterna `f3e9a574` (v8, RSI
  ≥ 70) och `5da53928` (v9, RSI ≥ 80). Inget test köat av driftsättningen.
- **Bearish Pullback Short v2 (ägarens diagnos 2026-10-26):** v8/v9 är
  oförändrade (samma nyckel, fingerprint och kandidat-id). v2 behåller deras
  nedtrend (4h EMA20 < EMA50, 1d close < 1d EMA200), stöd ≥ 1,5 ATR, exit
  (EMA20 > EMA50 på två stängda ljus), swing-stopp med golv 1,1 ATR, delutgång
  45 % vid +1,4R, låst +0,2R, trailing 2,0 ATR, risk 0,9 % och maxtid 30
  staplar, och ändrar bara entry: ADX(14) > 25 (v8/v9: > 18) och
  `volume_ratio_20` ≥ 1,2 (sista stängda ljuset / medel av de 20 föregående;
  samma feature som Overbought Fade, ingen ny volymadapter). Bekräftelsen är
  ett bearish stängt ljus (`candle_close` < `candle_open`, en
  `derived_expression` i samma stil som `short_ema20_below_ema50`). Close <
  EMA20 krävs inte: v8/v9 lämnade det eftersom RSI ≥ 70 praktiskt taget
  aldrig sammanfaller med det, så det skulle stoppa entryn i stället för att
  tajma den. Funding är fortfarande inte modellerad. Tre frysta versioner,
  alla `development_only` (block 1–4), familj och lineage
  `futures-short-bearish-trend`:

  - spec `v10-4h-rsi70-adx25-vol-bearish`, nyckel
    `bearish-pullback-short-v2-rsi70-adx25-vol-bearish`, profil
    `futures-short-bearish-pullback-4h-v10-rsi70-adx25-vol-bearish`
  - spec `v11-4h-rsi70-adx25-vol`, nyckel
    `bearish-pullback-short-v2-rsi70-adx25-vol`, profil
    `futures-short-bearish-pullback-4h-v11-rsi70-adx25-vol`
  - spec `v12-4h-rsi80-adx25-vol-bearish`, nyckel
    `bearish-pullback-short-v2-rsi80-adx25-vol-bearish`, profil
    `futures-short-bearish-pullback-4h-v12-rsi80-adx25-vol-bearish`

  v10 är v8:s filter plus ADX, volym och bearish ljus. v11 är v10 utan
  bearish-ljuset, så bekräftelsens effekt kan jämföras mot v10 och mot v8.
  v12 är v10 med RSI ≥ 80, så den kan jämföras mot v9. Kandidat-id (oförändrade
  v8 `f3e9a574-791a-51e1-99b4-9294c22c9138` och v9
  `5da53928-317c-5a9d-8f4a-1da83282fc52`): v10
  `b7829a99-3544-561c-be63-6c374b5e8e0a`, v11
  `032e4d78-5a18-5e9a-8de7-6128f6cc74e5`, v12
  `ce2ffadc-eb4a-5f1c-8083-d2437bb2c823`. Inte driftsatt och inget test köat
  av ändringen. Tester: `backend/tests/test_futures_short_strategies.py`.
- **Runner** `backend/scripts/run_futures_short_candidates.py` (i
  `RUNNER_SCRIPTS`, prefix `futures-short-candidates`) följer step 5b-kontraktet:
  `create --apply` lagrar strategin som fryst `manual`-utkast första gången den
  testas (idempotent; vägrar `RESEARCH_PARAMETER_OVERRIDES`); `validate` kör
  `validate_futures_candidate` på Kraken-proxyhistorik med checkpoints och
  skriver run summary och fönsterrader för batchgrinden; `report` räknar
  symbolmått ur futures-fönstren (PnL, kostnader, exit-orsaker); `diagnose` ger
  en tom, märkt diagnos; `persist` skriver ingenting, aldrig
  `research_experiments` (som SPOT-läsare använder).
- **Kraken-proxy** (`futures_research_validation.load_kraken_proxy_history`,
  `kraken_proxy_contract`): Kraken-ljus genom forskningens laddare (samma
  syntesregler), mark = trade, ett fast linjärt proxykontrakt (0,00001 bas per
  kontrakt så att fönsterkapitalet 100 USD kan storleksättas, taket 3x, en
  underhållsnivå 0,5 %), avgift och glidning som OKX futures
  (`PAPER_FUTURES_TAKER_FEE_RATE`, `PAPER_FUTURES_SLIPPAGE_BPS`). Resultatet är
  märkt `kraken-price:okx-futures-costs`, `price_source` Kraken SPOT och
  `funding_model = not_modelled`; checkpoint-identiteten har egen `price_kind`
  och version och möter aldrig en OKX-checkpoint, och
  `futures_validation_record` vägrar det (`record_market_invalid`), så det
  hamnar aldrig i `futures_research_validations`.
- **Motorn** (`futures_backtest.py`): `funding_model = "not_modelled"` (ingen
  funding, vägrar om räntor skickas in) och, bara med det,
  `history_gaps = "carry"`: Krakens luckor (driftstopp 2021-07-22, 2024-01-20,
  2024-04-14, 2025-11-01; 2–3 saknade 4h-staplar, 11 1h- och 68–77
  15m-luckor 2020–2026) spelas över som i SPOT-replayen, utan att något fylls,
  och räknas i `history_gap_count`. OKX-historik vägrar fortfarande varje lucka
  och saknad funding.
- **Ingen AI-analys** av SHORT-batcher än (`batch_analysis_for` hoppar över
  dem): prompten läser LONG-benchmarks och ett förslag kan inte köras om.
- **Tider i UTC** (rättat 2026-10-25): PostgreSQL ger `timestamptz` i
  sessionens tidszon (VPS: Europe/Stockholm), och två tider med samma
  tidszonsobjekt jämförs på väggklocka. Vid höstens sommartidsomställning
  (t.ex. 2020-10-25) såg 02:00 CEST och 02:00 CET lika ut, så motorn vägrade
  1h-serien med `trade_history_unordered`. Det fällde block 1 för
  `futures-short-overbought-fade-1h-v3` på BTC och ETH (ägarens test, release
  `6546012a`; rapportsteget föll sedan). `bars_from_rows` gör nu varje tid
  till UTC och vägrar en tid utan tidszon (`trade_history_naive_time`).
  4h-serien träffades inte (4h-gränserna hamnar inte i den dubbla timmen).
  Databasen har inga dubbletter (primärnyckel; kontrollerat i läsläge).
- **Inte OKX-bevis:** en strategi som klarar grinden här valideras på
  OKX-historik (`validate_futures_candidate.py`, med funding) innan något går
  vidare; ingen PAPER, Risk Guard, behörighet, Champion eller LIVE.

Tester: `backend/tests/test_futures_short_research_hub.py`.

Dashboarden märker SHORT-kort (`direction` på batcher och jobb i
`GET /v1/research/queue`): SHORT-märke på kortet och en förklaring i
detaljvyn (Kraken-pris, OKX-kostnad, funding ej modellerad, sell-and-hold som
jämförelse, aldrig OKX-bevis).

### Strategier med LONG och SHORT (alternativ 2, ägarens beslut 2026-10-25)

Status: motorn, planen och kraven per sida IMPLEMENTED (PR #482); profilen
`futures-trend-long-short-4h` IMPLEMENTED i repot; ingen migration. Ägarens
val: en agent med en strategi som har regler för båda riktningarna, går LONG
i upptrend och SHORT i nedtrend, stänger alltid sin position innan den öppnar
åt andra hållet, och ingen position vänds automatiskt.

- **Genomet:** `rule_spec.direction = "both"` och `two_sided`
  (`two-sided-v1`) med två kompletta genom, `long` och `short`, var och ett med
  egna regler, `futures_risk`/stopp, exits och maxtid
  (`futures_research_validation._two_sided_plan`). Sidorna måste besluta på
  samma basljus (`two_sided_invalid: timeframe mismatch`); fel version, saknad
  sida eller fel riktning i en sida vägras. `both` utan `two_sided` vägras
  som förut (`direction_not_explicit`), och SPOT-vägen parkerar det som all
  icke-LONG.
- **Signalerna:** varje sida utvärderas med sitt eget genom; signalerna märks
  med sida och maxtid och slås ihop per ljus (`_two_sided_signals`).
  Sidor med samma basintervall, utvärderingsintervall och historik delar en
  uppsättning Quant-snapshots (2026-10-26; samma indata ger samma
  snapshots, verifierat identiska signaler), så indikatorerna räknas en
  gång i stället för en gång per sida. Tillsammans med RSI i numpy
  (`quant._rsi_gains_losses` / `_rsi_from_gains_losses`: perioderna 7, 9,
  10, 12 och 14 delar vinster/förluster per snapshot, bitidentiska värden)
  går en tvåsidig 4h-signalkörning ca 2,8 gånger snabbare.
- **Motorn** (`futures_backtest.py`, `both_sides`): en öppningssignal från
  den andra sidan stänger den hållna positionen (`opposite_signal`, egen
  affär med egen avgift); den nya sidan öppnas tidigast på ett senare ljus om
  dess entry fortfarande gäller, aldrig på samma ljus. Öppningar från båda
  sidorna på samma ljus tar ut varandra (`both_sides_signalled`). En exit
  gäller bara den hållna sidans position. Varje signal måste ange sida
  (`signal_side_missing`). Envägskörningar påverkas inte.
- **Jämförelser:** buy-and-hold och den tvåsidiga SMA-trenden (LONG över,
  SHORT under, samma stäng-först-regel).
- **Krav per sida** (`side_check`, `two-sided-side-check-v1`): varje sida som
  handlat måste ha positiv netto-PnL över alla fönster tillsammans, så att en
  bra sida inte döljer en förlorande. Gäller i resultatet (`side_check`), i
  Research Hub-runnern och i batchgrinden (`combined_gate`: `eligible = false`,
  `reason = side_net_negative`, `failed_checks` + `side_net_positive`), utöver
  den oförändrade challenger-grinden. Fönsterraderna bär `by_side`.
- **Visas per sida i Research Hub (2026-10-26):** `side_check` summerar nu
  också `wins`; `batch_summary` lägger `sides` på varje blocks `metrics`
  (`block_sides`) och `development.sides` över de färdiga
  utvecklingsblocken (grindens `side_check` när alla är klara). Batchpopupen
  visar en rad per sida och block, tabellen "Per sida" (affärer,
  vinstandel, netto, ✓/✗) för block 1–4 tillsammans och holdout separat,
  och "SHORT gick minus …" när en sida underkänner strategin
  (`SideTable`, `sideRows`). Äldre resultat utan `wins` visar ingen
  vinstandel, aldrig en gissning.
- **Inte än:** en tvåsidig OKX-validering kan inte lagras i
  `futures_research_validations` (CHECK `direction in ('long','short')`;
  `record_direction_invalid`); ingen PAPER, Risk Guard, behörighet eller LIVE.
  I PAPER krävs senare att agenten har behörighet för både LONG och SHORT.

- **Första tvåsidiga strategin (ägarens val A, 2026-10-25):** "Trend LONG +
  SHORT (4h)" (`futures_short_strategies.trend_long_short`, spec `v1-4h`,
  familj `futures-trend-long-short`, profil `futures-trend-long-short-4h`,
  `direction = "both"`): SHORT-sidan är Bearish Trend Short v3 (stopptak 2,3
  ATR, utan 1d-regim), LONG-sidan Bullish Trend Long (`bullish_trend_long`),
  samma strategi spegelvänd: EMA20 > EMA50, close > EMA20, ADX > 18, +DI > −DI,
  RSI 40–70 (30–60 speglat kring 50), avstånd till närmaste motstånd minst
  1,5 ATR (`long_resistance_distance_atr`), exit close < EMA20 två staplar i
  rad, stopp under 20-staplars swing-low − 0,35 ATR med tak 2,3 ATR, 45 % ut
  vid +1,4R, stopp låst +0,2R, trailing 2,0 ATR, risk 0,9 %, maxtid 30
  staplar. Den körs i Research Hub som SHORT-profilerna (Kraken-pris,
  OKX-kostnad, funding ej modellerad); kortet märks "LONG + SHORT"
  (`direction = both` i `GET /v1/research/queue`, `isTwoSidedBatch`).
  `profile_direction` ger `long`/`short`/`both`; `is_short_profile` är sant
  för både `short` och `both` (ingen AI-batchanalys för dem än).

- **Tvåsidig MFT A 4h Health (ägarens specifikation 2026-10-25):**
  `multi-factor-trend-a-4h-health` (LONG, SPOT-motorn) flyttad till
  futures-motorn och spegelvänd (`futures_short_strategies._mft_health_side`,
  `mft_health_long`, `mft_health_short`, `mft_health_long_short`). LONG:
  EMA20 > EMA50, close > EMA20, RSI 20–80 (behållen från originalet),
  avstånd till närmaste motstånd minst 2,0 ATR; exit när close < EMA20 på två
  stängda 4h-ljus i rad (`exit_confirm_bars = 2`, samma villkor som
  originalets historikadapter). SHORT: exakt spegling (EMA20 < EMA50,
  close < EMA20, stöd minst 2,0 ATR under, exit två stängningar över EMA20).
  Gemensamt `futures_risk`: strukturstopp 20-staplars swing ± 0,35 ATR mellan
  1,1 och 2,5 ATR, längre bort placeras på 2,5 ATR (`over_max = "cap"`,
  originalets 2,5 × ATR-stopp), närmare än 1,1 ATR hoppar över entryn;
  trailing 3 × ATR från +1R; inget mål, ingen delvinst; maxtid 30 dagar;
  risk 0,9 % per affär. Tre profiler, körs i ordning: först varje sida
  ensam på block 1–4, sedan den tvåsidiga: `futures-mft-health-long-4h`
  (spec `health-long-4h`, familj `mft-a-4h-health-long`, `direction = long`
  men `engine = "futures"` så att `is_short_profile` är sant och den aldrig
  körs som SPOT), `futures-mft-health-short-4h` (`health-short-4h`) och
  `futures-mft-health-long-short-4h` (`health-ls-4h`, `direction = both`,
  stäng före vändning, varje sida netto-positiv). Originalets SPOT-kandidat
  ändras inte. SPOT PAPER vägrar ett genom med `futures_risk` eller
  `two_sided` (`futures_risk_not_paper_supported` i
  `paper_runtime_compatibility`), så en LONG futures-strategi aldrig handlas
  i SPOT PAPER utan sitt validerade stopp.

Tester: `backend/tests/test_futures_two_sided.py`.

### Bear Rally Short (1d) (ägarens val B, 2026-10-26)

Status: IMPLEMENTED i repot; ingen migration. Från VPS-sessionens
offline-studie 2026-10-26 (ca 2 200 konfigurationer i 11 idéfamiljer, Research
Hubs kostnader); ägaren valde alternativ B: BTC/USD och ETH/USD.

- **Regler** (stängda dagsljus, bara SHORT;
  `futures_short_strategies.bear_rally_short`, spec `bear-rally-v1-1d`,
  familj och lineage `futures-short-bear-rally-1d`, profil
  `futures-short-bear-rally-1d`, `development_only`, block 1–4): regim på
  coinet: close < EMA75 och EMA75 < EMA75 20 ljus tidigare, **och samma på
  BTC/USD** (marknadsfiltret; utan det var studien PF 0,92 i utveckling);
  entry: dagens high ≥ EMA50 och close < EMA50 (avvisad björnrally); exit:
  första close > EMA20 efter entryljuset; stopp 3 × ATR(14) (Wilder) över
  entry; ingen take-profit, ingen trailing; maxtid 90 dagar, den högsta
  tillåtna (studien hade ingen, längsta affären 66 dagar); hela
  fönsterkapitalet med 1x per symbol.
- **Feature provider** (`backend/app/services/research_feature_providers.py`,
  `bear-rally-features-v1`, i genomet som `research_feature_provider`):
  räknar ur samma stängda dagsljus EMA75 med sitt värde 20 ljus tidigare,
  EMA50, EMA20 och ljusets high (Quants formel, `ewm(span, adjust=False)`),
  och BTC/USD:s regim ur BTC/USD:s dagsljus med samma öppningstid;
  `futures_signals` lägger in booleska features
  (`bear_rally_coin_regime`, `bear_rally_market_regime`,
  `bear_rally_rejected_at_ema50`, `bear_rally_exit_above_ema20`) i
  bassnapshoten, där regelutvärderingen läser dem som Quant-features. Före
  uppvärmningen (EMA75 + 20 ljus) eller utan BTC-ljus med samma öppningstid
  är featuren okänd och ingen entry görs (fail closed). Exit-featuren gäller
  aldrig på ett entryljus: annars vinner exit över entry på samma ljus (en
  avvisad rally stänger ofta över EMA20) och ingen position öppnas; en ny
  entry-signal medan positionen är öppen behåller den i stället för att
  stänga och öppna igen till ungefär samma pris (studien). Providern är
  versionsstyrd och valideras (okänd version, nyckel, marknadssymbol eller
  tidsram vägras, och dess regler måste ligga på providerns tidsram).
- **Kraken-proxyn** laddar BTC/USD:s dagsljus bredvid coinets (samma laddare
  och uppvärmning; för BTC/USD dess egna) och vägrar utan dem
  (`market_history_missing`); OKX-historiken vägrar providern
  (`feature_provider_needs_kraken_history`), en tvåsidig strategi också.
  Proxyns funding-intervall (funding ej modellerad) är nu minsta gemensamma
  multipeln av 480 och ljusintervallet: 480 för 15m–4h som förut, 1440 för
  dagsljus, så att motorns rutnätskontroll accepterar 1d.
- **Studiens resultat** (VPS-sessionen, offline, Kraken-dagspriser, 5 bps
  avgift + 5 bps glidning per sida, funding ej modellerad; BTC + ETH, 50 %
  vardera): 2020–23 45 affärer, +21,4 %, PF 1,67; 2024 3 affärer, +0,4 %;
  2025–26 21 affärer, +45,1 %, PF 4,78; 2019 H2 (enda orörda perioden) 6
  affärer, +1,3 %, PF 1,22. 2025–26 sågs när idéfamiljen valdes och EMA75
  valdes på 2020–23, så inget av dem är ett blint test. Fyllning på
  signalljusets close i stället för nästa dags open ändrade resultatet
  försumbart (+38,3 % i stället för +40,4 % med fyra coins). Research Hubs
  egen validering (futures-motorn, Kraken-proxy, OKX-avgift) avgör.
- **Korskontroll på riktiga data (VPS-sessionen, 2026-10-26, läsläge, före
  merge):** providern från PR #495 (`95e953d`) körd på Krakens 1d BTC/USD och
  ETH/USD ur `historical_candles` 2019-04-01–2026-06-30 gav exakt studiens
  entry-signaldatum: BTC 70 av 70, ETH 41 av 41, inga datum bara i den ena
  (t.ex. BTC 2022: 26 signaldatum, ETH 2026: 11). Studien gav dessutom
  signaler i februari 2019, som providern inte ger: studien saknade
  uppvärmningsmasken (EMA75 + 20 ljus), vilket inte påverkar någon period i
  resultaten. Samma EMA-initiering (`ewm(span, adjust=False)` från första
  close). Signaldatum är inte affärer: en signal medan en position är öppen
  öppnar ingen ny.
- **Driftsatt:** mergad (PR #495, `04fd76ed`) och driftsatt 2026-10-26
  14:42Z (API och Test-Robot; workers kvar på `2f0aa406`). Profilen
  `futures-short-bear-rally-1d` syns i Research Hub; inget test köat vid
  driftsättningen.

Tester: `backend/tests/test_futures_bear_rally.py` (reglerna, providerns
validering och värden mot en oberoende EMA, okänd BTC-regim utan BTC-ljus,
exit aldrig sann på ett entryljus, Kraken-proxy där ETH bara handlar när
BTC är i nedtrend, BTC läser sina egna ljus, saknad BTC-historik vägras,
OKX vägrar, profilen löser till runnern).

### MFT A 4h Health SHORT v2 (nedsida, ägarens specifikation 2026-10-26)

Status: mergad (PR #486, `4774b5d9`) och driftsatt 2026-10-26 (API och
Test-Robot sedan 00:57Z, kandidat `878c8508`); ingen migration, ingen
motorändring. Inget test köat av driftsättningen. En
fristående SHORT-strategi (inte en sida av en tvåsidig) byggd på
`multi-factor-trend-a-4h-health` för nedsidan
(`futures_short_strategies.mft_health_short_trend`, spec
`health-short-v2-4h`, familj och lineage `mft-a-4h-health-short`, samma som
v1; profil `futures-mft-health-short-4h-v2`, `direction = "short"`). Ny fryst
version; `health-short-4h` (v1) är oförändrad.

- **Entry** (stängda 4h-ljus, alla måste gälla): EMA20 < EMA50, close <
  EMA20, (close − närmaste stöd)/ATR(14) ≥ 2,0 (`short_support_distance_atr`;
  inget stöd under priset ger ingen entry), ADX(14) > 20, −DI(14) > +DI(14),
  och 1d-regimen: senaste stängda dagsljusets close < 1d EMA200, bara när
  EMA200 har 200 stängda dagsljus (`ema_200_warmup_complete`). Inget
  RSI-filter (v1 hade RSI 20–80). Ingen LONG-regel.
- **Stopp:** 20-staplars högsta high + 0,35 ATR (v1:s och Bearish Trend v3:s
  buffert); längre bort än 2,3 ATR läggs på 2,3 ATR (`over_max = "cap"`),
  närmare än 1,1 ATR hoppar över entryn.
- **Exit:** två stängda 4h-ljus i rad över EMA20 (`exit_confirm_bars = 2`);
  trailing 3 × ATR(14) (originalets multipel) från lägsta mark sedan entry,
  aktiv från +1R som originalet, avståndet fast med entryljusets ATR; inget
  mål, ingen delutgång; maxtid 30 dagar (180 × 4h). Risk 0,9 % per affär.
- **1d-historik:** Kraken-proxyn laddar Krakens egna 1d-ljus ur
  `historical_candles` (inte OKX:s korta 1d-historik, som är skälet till att
  Bearish Trend körs utan regimen) med 262 dagars uppvärmning före varje
  block. Saknas dagsljus före blocket är regimen okänd och ingen entry görs
  (fail closed).
- **Bara block 1–4** (`development_only`): en variant av en strategi vars
  holdoutår redan setts; block 5 körs aldrig för profilen. Resultat på
  block 1–4 är explorativa, inte oberoende bevis; samma Kraken-proxy som
  övriga SHORT-profiler (Kraken-pris, OKX-kostnad, funding ej modellerad).
  En profil som klarar grinden valideras på OKX-historik innan något går
  vidare; ingen PAPER, Risk Guard, behörighet, Champion eller LIVE.

Tester: `backend/tests/test_futures_mft_health_short_v2.py` (reglerna och
siffrorna, inget RSI/LONG, varje adapter upplösbar, slumpade snapshots mot
ägarens villkor, Kraken-proxy med 4h och 1d där 1d-regimen stänger av
entries, en körning som handlar SHORT, profilen löser till runnern och har
bara block 1–4).

### Futures-motorn v2: stopp, delutgång, trailing och risk-% (ägarens beslut 2026-10-25)

Status: IMPLEMENTED i repot; ingen migration. Steg 3 i ägarens beslut
"Gör alla 3 punkter" för de handskrivna SHORT-strategierna.

- **`futures_backtest.py` (`futures-backtest-v2`)**: en `FuturesSignal`
  kan bära `risk_pct` (storlek så att stoppet kostar den andelen av
  kassan, aldrig över marginalbudgeten), `partial_at_r`/`partial_fraction`
  (del av positionen stängs när mark når nivån; hela kontrakt, en enda lot
  delas inte och registreras som `partial_below_lot`), `lock_r` (stoppet
  flyttas sedan till entry + lock_r R, aldrig bakåt) och
  `trail_activation_r`/`trail_distance_pct` (trailing från bästa mark sedan
  entry efter aktiveringen; uppdateras efter barens kontroller och gäller
  från nästa bar). Åtgärden `partial` är en exit-signal som bara tar den
  planerade delutgången. Stopp och take-profit kontrolleras som förut före
  delutgången på samma bar (konservativt). En signal utan de nya fälten
  beter sig exakt som v1. Avslutade affärer redovisar `partial_exits`,
  `contracts_at_close` och alla avgifter.
- **`futures_risk` (policy `futures-risk-v1`) i genomet**, validerad av
  `futures_risk_for_genome`: stopp `atr` eller `swing` (bortom högsta high
  för SHORT / lägsta low för LONG över de senaste `lookback_bars` stängda
  bas-ljusen plus `buffer_atr` × ATR(14); en entry vars stopp ligger närmare
  än `min_atr` avvisas, och längre bort än `max_atr` också, utom med
  `over_max = "cap"` som lägger stoppet på `max_atr`; `under_min = "floor"`,
  2026-10-26, lägger på samma sätt ett för nära stopp på `min_atr` och sätts
  bara i planen när det används), `take_profit_rr`, `partial_exit`,
  `lock_r`, `trail`, `risk_per_trade_pct` (högst 5 %), `exit_confirm_bars`
  (exit-reglerna måste gälla så många utvärderade ljus i rad) och
  `exit_signal_action` (`close` eller `partial`). Okända nycklar och värden
  utanför gränserna avvisas. Med `futures_risk` behövs ingen
  `research_entry_risk`; swing-stoppet fungerar för SHORT, vilket
  research-strukturstoppet inte gör. Spot-replay och PAPER läser inte
  `futures_risk`.
- Motorbytet till v2 ändrar checkpoint-fingeravtrycket för nya körningar;
  redan lagrade resultat (Barbros v2) ligger kvar med sin version.

Tester: `backend/tests/test_futures_exit_management.py` (handräknade
SHORT-exempel för delutgång + låst stopp och trailing, trailing som inte
lossnar eller aktiveras för tidigt, risk-%-storlek med tak, delutgång på
exit-signal, en lot, oförändrat v1-beteende, policyvalidering, swing-stopp
med ATR-band för SHORT och LONG, exit som måste gälla två ljus i rad).

### Futures-workerns tjänst (P10)

Status: IMPLEMENTED, mergad (PR #466, `4ed60348`) och driftsatt 2026-10-25 (alla tjänster på `4ed60348`); enheten **installerad, inte aktiverad och inte startad**.
Ingen migration. Kontraktet: `docs/okx-futures-long-short.md`, "Worker
service (P10)".

- **Flagga** `PAPER_FUTURES_WORKER_ENABLED` (av som standard). Workern vägrar
  starta utan den, innan den bygger klient, motor eller repository. Den
  kräver `OKX_FUTURES_MARKET_DATA_ENABLED=true` (som i sin tur kräver
  simulerad PAPER och LIVE av). `PAPER_FUTURES_EXECUTION_ENABLED` kräver nu
  flaggan: ingen futures-ökning utan workern som sköter funding,
  stop-loss/take-profit och likvidation. Den spärrar ingen minskning,
  stängning, funding eller likvidation.
- **Enhet** `deploy/systemd/tradingcenter-futures-paper.service`
  (`python -m app.workers.futures_paper`, `User=andre`, `Restart=always`).
- **Installation** `sudo bash deploy/setup-futures-paper-worker.sh
  <40-hex-sha>`: vägrar en ostagad release och en körande enhet, installerar
  enheten och release-drop-in:en, kör `daemon-reload` och skriver
  `FUTURES_WORKER_INSTALLED <sha> (not enabled, not started)`. Den varken
  aktiverar (`enable`) eller startar enheten och ändrar ingen migration,
  `.env`, flagga eller behörighet.
- **Watchdog**: bevakar och startar om enheten bara när flaggan är satt; då
  rapporterar den även färskheten för varje `OKX_FUTURES_SYMBOLS`-symbols
  senaste `futures_market_snapshots`-rad (inaktuell efter 180 s), utan
  omstart vid inaktuell data.
- **Release-byte**: `tradingcenter-futures-paper` finns i
  `worker_release_switch.py`:s tillåtelselista (byter en körande enhet) och i
  `backend_release_plan.py`. Root-kopian
  `/usr/local/sbin/tradingcenter-worker-switch` måste installeras om efter
  ändringen.
- **CI**: `capability-repair-agent.yml` tar bort runnerns
  packages.microsoft.com-källa före `apt-get update`, samma fix som
  `backend-tests.yml` (källan svarade 403 och fällde steget 2026-10-22).
- Fas C:s skyddstest ("ingen enhet i `deploy/`") är ersatt av snävare skydd:
  bara de fem P10-filerna (enheten, setup-skriptet, de två release-verktygen
  och `bootstrap-vps.sh`:s manifest, som installerar och driftkontrollerar
  enheten men aldrig aktiverar den) får nämna workern i `deploy/`, setup-skriptet får
  inte innehålla `enable`, `start`, `restart` eller `--now`, och inget annat
  deploy-steg startar den.

Installation på VPS:en gjordes 2026-10-25 (ägarens godkännande): releasen
`4ed60348` låst, root-kopian av switch-verktyget ominstallerad, enheten
installerad och fäst (`UnitFileState=disabled`, `ActiveState=inactive`).
Start av workern är ägarens separata beslut.

Tester: `backend/tests/test_futures_paper_activation_guards.py`,
`backend/tests/test_worker_watchdog.py` (flagga, enhetslista,
snapshot-färskhet mot PostgreSQL), `backend/tests/test_okx_futures_settings.py`
och `backend/tests/test_deploy_inventory_mode.py` (flaggan i
inventeringens tillåtelselista).

## 6. Integrationsordning

Strikt beroendestyrd; en PR i taget skapas efter ägarens godkännande av
föregående steg (beslut 4 och 5). Varje PR har en ägare och gröna automatiska
tester; inget mergas utan ägarens godkännande.

| Steg | PR | Ägare | Innehåll | Beror på |
| --- | --- | --- | --- | --- |
| 0 | **P0** | A + F | Den här rapporten; rättade statusrader; skrivskyddat `inventory`-läge i "Deploy VPS". **Mergad (PR #427, `92cc75a9`).** | — |
| 0b | (ägaren) | — | **Klart 2026-10-22**: `inventory` installerat och kört (run 39838169618); resultatet finns i "Historiskt: verifierad driftbild 2026-10-22". PR #428 (`c0b19204`) lade till `api_release_switch.py adopt` och fler inventory-kontroller. Senaste `inventory`: run 40215130154 (#109, 2026-10-25 17:10Z, `INVENTORY_OK`), se "Verifierad driftbild 2026-10-25 17:10Z". | P0 |
| 1 | **P1** | B | `ExecutionContext` och spärren mellan beslut och exekvering för SPOT (ingen beteendeändring för Kraken utom avslag vid inkonsekvens); spärr vid byte av börs åt båda hållen; cutover-spärren filtrerar bort futures. **IMPLEMENTED, mergad (PR #429, `2f581d58`), driftsatt (2026-10-22 22:06Z)**, se "ExecutionContext (P1)". | 0b |
| 2 | **P2** | B | Migration 109 (additiv): börs/marknadstyp/instrument/protokollversion på beslut, `risk_evaluation_id` på order, SPOT-CHECK:arna tillåter `venue`, mottagningstid och `source` på spot-observationer, växlingsobservationer (alternativ A/B). Åldersspärr i prisuppslag och SPOT-exponering. **IMPLEMENTED, mergad (PR #438, `5996a6f1`), migration 109 körd och driftsatt på `a154e01d` (2026-10-24)**, se "Börsidentitet och proveniens (P2)". | P1 |
| 3 | **P3** | D | En funktion för fritt kapital; SPOT-köp ser orealiserad futures-förlust och det gemensamma taket; exponering per underliggande tillgång; **alla befintliga skydd på futures-ökningar** (daglig förlust, drawdown, cooldown, PROBATION, gemensam exponering, Agent #1-policyn för henne). Inga höjda gränser. **IMPLEMENTED, mergad (PR #442, `982d847c`), driftsatt på `852e0945` (2026-10-24)**, se "Gemensamt kapital och skydd (P3)". | P1 |
| 4 | **P4** | D | Futures Risk Guard: spread, slippage/djup, funding-ränta, minsta likvidationsavstånd, beslut om top-of-book-reserven, spara godkänd riskbedömning. **IMPLEMENTED, mergad (PR #444), driftsatt på `3ef6cc71` (2026-10-24)**, se "Marknadsrisk på futures-ökningar (P4)". | P3 |
| 5 | **P5** | C | Futures stop-loss/take-profit (ny `OrderOrigin`, migration 110), koppling från fill till `futures_market_snapshots.id`; fungerar utan flagga och behörighet. **IMPLEMENTED, mergad (PR #445), migration 110 körd och driftsatt på `fdb8f7b5` (2026-10-24)**, se "Stop-loss och take-profit för futures (P5)". | P2, P4 |
| 6 | **P6** | E | Marknadstypsfilter i alla konsumenter av `trades`, `position_episodes` och fills. Måste mergas innan futures skriver `trades`. **IMPLEMENTED, mergad (PR #446, `e8a239f8`), driftsatt på `0163ccca` (2026-10-24)**, se "Marknadstypsfilter för läsare (P6)". | P1 |
| 7 | **P7** | E | OKX-historikimport till nya tabeller (`historical_candles` primärnyckel orörd); villkorade kontrollpunktsnycklar så att Kraken-kontrollpunkter förblir byte-identiska. Ingen flerårig körning utan beslut. **IMPLEMENTED, mergad (PR #447), migration 111 körd och driftsatt på `a7810056` (2026-10-24); OKX-historik (BTC och ETH X-Perps) importerad 2026-10-25 efter ägarens godkännande**, se "OKX-historik (P7)". | P2, P6 |
| 8 | **P8** | E | SHORT-/futures-backtest som återanvänder `futures_paper_model`; avgifter per börs; börs/marknadstyp på strategy_versions/challengers/Champion; grinden nekar promotion över börsgränser; ingen automatisk futures-Champion. Delad efter ägarens beslut 2026-10-24. **P8a mergad (PR #448, `a97b58cb`), migration 112 körd, driftsatt på `a97b58cb` (2026-10-24 22:52)**, se "Börs och marknadstyp på strategier (P8a)". **P8b mergad (PR #449, `3b3c80cd`; ingen migration), driftsatt med `c5e6802f`**, se "Avgifter per börs i backtest (P8b)". **P8c1 mergad (PR #450, `c5e6802f`; ingen migration), driftsatt på `c5e6802f` (workers 2026-10-24 23:43)**, se "Futures- och SHORT-backtest (P8c1)". **P8c2** (kopplingen till candidate validation, walk-forward och checkpoints): **mergad (PR #451, `24c9a47c`; #453 och #454, `e7333766`)**, manuellt skript (ingen driftsatt tjänst), körd manuellt två gånger 2026-10-25, grinden inte godkänd; se "Futures-validering (P8c2)". | P7 |
| 9 | **P9** | F | API- och gränssnittsfält (börs, instrument, LONG/SHORT, margin, likvidation, prisernas ålder; sv/en). | P2, P5 |
| 10 | **P10** | F | Systemd-enhet för futures-workern (installerad, inte startad) med watchdog; apt-fixen i `capability-repair-agent.yml` (granskning). **Mergad (PR #466) och driftsatt 2026-10-25; enheten installerad, inte startad**, se "Futures-workerns tjänst (P10)". ~~Verktyg för att byta och rulla tillbaka worker-releaser~~: klart, `deploy/worker_release_switch.py` (`a154e01d`), används sedan 2026-10-24. | P5 |
| 11 | **P11** | B (+D) | Börs per agent via utökning av `agent_trading_permissions` (ingen ny tabell), per-agent-börs i colony, kassa per valuta (alternativ A). Möjliggör samtidig Kraken + OKX; aktiveras inte förrän verifierad. | P1–P3, ägarbeslut |

P10 är driftsatt (enheten installerad, inte startad); P9 och P11 är PLANNED. Den kompletterade masterplanen
(`docs/multi-venue-masterplan.md`, avsnitt 23) använder samma numrering
P1–P11 och listar dessutom nya arbetspunkter som inte har ett nummer här:
OKX Spot PAPER-exekvering, beslut om växlingskälla (avsnitt 4),
verifiering från början till slut, och verifiering av PAPER Shadow och
promotion för futures. De är ej numrerade; numreras efter ägarens beslut.

**Kontrollista före futures-aktivering** (beslut 7; inget av detta är en
aktivering):

- skyddande stängning (stop-loss, take-profit, likvidation, manuell CLOSE)
  fungerar när flaggan är av och behörigheten återkallad (test i P5: gjort,
  `test_stop_loss_closes_without_flag_permission_or_decision` och
  `test_revoked_permission_still_allows_close`, PostgreSQL);
- migreringsordning 107 → 108 → 110 verifierad med `inventory` (gjort:
  inventory run 40142603807, #90, 2026-10-24 23:24Z, visar 34 ledgerrader,
  alla `applied`, i körordningen 108 14:17:10Z, 109 14:18:11Z, 110
  17:21:10Z, 111 19:48:10Z, 112 20:51:10Z);
- kapitalreservation, likvidation (inkl. tunn orderbok och insolvens) och
  funding (inkl. efter stängning) verifierade mot PostgreSQL (Fas C:s och
  P3–P5:s PostgreSQL-tester finns; en samlad verifiering inför aktivering är
  inte gjord, öppet);
- futures-workern körs under watchdog (P10) och avstämningen är ren (öppet:
  enheten installerad sedan 2026-10-25 men inte startad);
- migration 108 körs först efter ägarens separata godkännande (gjort
  2026-10-24).

## 7. Databasplan

Aktuellt 2026-10-25: alla planerade migrationer hittills är körda, var och en
med `--apply-explicit <fil> --acknowledge-legacy-ledger` efter ägarens
godkännande. Senaste ledgerrad är 113 (körd 2026-10-25 12:47:18Z, Deploy VPS
`migrate` #95; 35 rader).

1. ~~Verifiera 106 och 107 med `inventory`.~~ Gjort 2026-10-22 (run
   39838169618); båda körda 2026-10-22.
2. ~~108 körs med `--apply-explicit 108_futures_paper_execution.sql
   --acknowledge-legacy-ledger` först efter ägarens separata godkännande.~~
   Körd 2026-10-24 16:17:10 CEST (14:17:10Z).
3. ~~109, 110, 111 enligt integrationsordningen.~~ 109 körd 16:18:11 (P2),
   110 19:21:10 (P5), 111 21:48:10 (P7) och 112 22:51:10 (P8a), alla
   2026-10-24 i VPS-lokal tid (CEST; i UTC 14:18:11Z, 17:21:10Z, 19:48:10Z
   och 20:51:10Z enligt inventory #90, som bekräftar 34 rader, alla
   `applied`). 113 (PR A, futures-valideringsresultat) körd 2026-10-25
   12:47:18Z via Deploy VPS `migrate` #95 (35 rader). Regeln gäller vidare för nya migrationer: additiva, inga
   uppdateringar av befintliga rader, en fil per PR, recovery-plan i PR:en,
   kontroll av öppna positioner och ordrar före körning.

## 8. Driftsättning

Bara berörda tjänster uppdateras, från en egen release under
`/opt/tradingcenter/releases/<sha>`, med kopia av drop-in-filen före bytet och
health check efteråt. API via `deploy-api` eller `api_release_switch.py`
(verifierad rollback), workers via `deploy/worker_release_switch.py`
(`WORKER_RELEASE_VERIFIED`), Test-Robot-enheterna via setup-skriptet.
Futures-workern startas inte utan ägarbeslut. PAPER-exekveringen startas
aldrig om för research eller gränssnitt.

Planen 2026-10-22 var att P1–P3 bara berör colony och realtime-execution,
P7/P8 bara research-runner och P9 bara API och frontend. Utfall 2026-10-24/25:
varje steg P2–P8c1 flyttade alla aktiva workers och API:t till den nya
releasen (Test-Robot-enheterna ibland senare, när de var inaktiva; colony och
realtime-execution direkt efter en cykel, rapporterat för P7 och P8a);
watchdog flyttades för hand vid de tidigare bytena och till `c5e6802f` med
`worker_release_switch.py`. Aktuella releaser:
API, alla workers, knowledge-tjänsterna, futures-enheten (inaktiverad) och Test-Robot på `ddd21393` (2026-10-28 22:07–22:10Z, PR #541; före det `8b654929` 21:49–21:51Z, PR #540, migration 122; före det `14e4b0cc` 19:45–19:48Z, PR #538; före det `d10d942b` 19:09–19:11Z, PR #536 och #537, `ba66b78a` 18:20–18:22Z, PR #535, och `c952da23`, PR #534; se "2026-10-28 kväll" nedan). Watchdogen kvar på `5477d32e` (root-ägd drop-in, flyttas med ägarens sudo). Tidigare: `5477d32e` (2026-10-28 17:14–17:17Z, PR #531 och #532; via `361f2bcf`, PR #530, 16:41–16:43Z; watchdogen flyttad med ägarens sudo, första körningen 17:41:41Z `Result=success`). OKX-arkivet på `75337b2b`. `FEE_MODEL=okx-fees-v1`, `PAPER_STRATEGY_VERSION_REQUIRED=true`, `LIFECYCLE_GATED_REPRODUCTION_ENABLED=true`, `PAPER_RISK_CLASSES_ENABLED=true`, `AUTONOMOUS_CHALLENGER_PROMOTION_ENABLED=true`, `PAPER_AUTONOMOUS_REPLACEMENT_ENABLED=true`, `PAPER_SHADOW_LEDGER_ENABLED=true` (15:55:20Z), `PAPER_SHADOW_LEDGER_GATE_ENABLED=true` (17:18:44Z) och `PAPER_STRATEGY_PROBATION_ENABLED=true` (17:18:46Z), `STRATEGY_LAB_PANEL_ENABLED=true` och `STRATEGY_LAB_DAILY_COST_LIMIT_USD=3.00` (21:52Z) i produktionen. Migrationsledgern senast 122.

**2026-10-28 eftermiddag (rapporterat av VPS-sessionen):**

| Steg | Vad | Verifiering |
| --- | --- | --- |
| `361f2bcf` (PR #530, S4 steg B och C) | Migration 121 i ledgern 16:41:14Z (`strategy_contracts`, 0 rader, båda triggrarna); API 16:41:27Z, workers 16:41:36–16:43:04Z, colony och realtime-execution 16:43:34/44Z efter cykeln 16:43:15Z, Test-Robot 16:43:46Z | Sviten på kopia 19 945 passerade; 0 Traceback; colony och paper-shadow rena |
| `5477d32e` (PR #531 SMC som filter, #532 Shadow-uppföljning) | API 17:14:25Z, workers 17:14:35–17:16:02Z, colony och realtime-execution 17:17:03/12Z efter cykeln 17:16:43Z, Test-Robot 17:17:15Z | Sviten 19 959 passerade; 0 Traceback; colony 17:18:04Z ren |
| Avstämning #532 | `reconciled_missing_completions=2` 17:15:16Z (en gång): #280 och #368 fick `shadow_completed`, gatebeslut 3 och 4 (DEFERRED `insufficient_actionable_signals`, `incomplete_shadow_metrics`) och nya Shadow-körningar `bdb420ae` (#280) och `61bde3f4` (#368); ledgern bokför nu fyra körningar | Nästa cykel stämde av 0 |
| SMC-filtertester köade | `multi-factor-trend-a-4h-trail-smc-discount`, `-smc-orderblock`, `trend-following-smc-discount`: 8 block var (b1–b4 BTC och ETH), ingen holdout, inget hoppat; nattroboten kör dem | Kön säkerhetskopierad före |
| `PAPER_SHADOW_LEDGER_GATE_ENABLED=true` | 17:18:44Z (ägarens ja; backup `.env.bak-20261028-181844`, bara paper-shadow omstartad) | Inga nya gatebeslut eller körningar sedan; cyklerna rena |
| `PAPER_STRATEGY_PROBATION_ENABLED=true` | 17:18:46Z (ägarens ja; backup `.env.bak-20261028-181846`), colony omstartad 17:19:15Z efter cykeln 17:19:05Z | Ingen "contract breach"; `strategy_contracts` fick 5 rader 17:18:45Z: Ellen #4 (trend-following-1d, 0,121 affärer/dag, sämsta fönster −2,28 %), Rut #3 (4h A, 0,021, −2,20 %), Selma #1 (4h A stop, 0,022, −2,24 %), 4h A partial (0,021, −2,13 %), 4h A trail (0,021, −2,17 %) |
| Watchdog | Flyttad från `82f43512` till `5477d32e` med ägarens sudo (root-ägd drop-in) | Körningen 17:41:41Z `Result=success` |

**2026-10-28 kväll (rapporterat av VPS-sessionen):**

| Steg | Vad | Verifiering |
| --- | --- | --- |
| `c952da23` (PR #534, runnerns `--spec` ur `SPEC_VERSIONS`) | Hela flottan, före 18:03Z | v6 accepterades, men 4h-SMC-blocken föll nu på `NameError` (nästa rad) |
| `ba66b78a` (PR #535, grundprofilerna med OKX-avgifter) | API 18:20:00Z, workers 18:20:10–18:21:38Z, colony och realtime-execution 18:22:13–23Z efter cykeln 18:21:53Z, Test-Robot 18:22:25Z | Sviten 19 965 passerade; 0 Traceback. `multi-factor-trend-a-4h-trail-okx-fees` och `trend-following-okx-fees` köade och körda 18:24–18:33Z (16 block, ägarens ja; kön säkerhetskopierad före) |
| `d10d942b` (PR #536 SMC-byggaren före `__main__`, #537 `--funding-gaps`) | Flottan 19:09–19:11Z | 0 Traceback; de 16 4h-SMC-blocken körda om ("Kör igen" + "Kör nu", ägarens ja) |
| `14e4b0cc` (PR #538, OKX-historik i UTC, tvåsidiga kandidater i skriptet) | API 19:45:21Z, workers 19:45:30–19:46:58Z, colony och realtime-execution 19:48:04–14Z, Test-Robot 19:48:16Z | Sviten 19 971 passerade; 0 Traceback; #381 utan `PGTZ`-lösning gav samma resultat som med den |
| S7 alternativ A (ägarens val) | `validate_futures_candidate.py --funding-gaps not-modelled --long-range-approved`, 2026-05-15–2026-10-28, `--anchor test_start --test-days 30` (4 fönster, de 2 första utan funding), hävstång 1, 10 000 USD; 11 SHORT-kandidater och de tvåsidiga #382 och #384 på BTC- och ETH-perparna | Läsläge, inget sparat; utfall i "Futures-validering (P8c2)" |
| `8b654929` (PR #540, Strategy Lab AI-panel) | Migration 122 i ledgern 21:49:22Z (`strategy_lab_discovery_runs.panel`); API 21:49:34Z, workers 21:49:44–21:51:11Z, colony och realtime-execution 21:51:33–43Z efter cykeln 21:51:14Z, Test-Robot och discovery 21:51:45Z | Sviten 19 979 passerade; 0 Traceback. `STRATEGY_LAB_DAILY_COST_LIMIT_USD` 1.50 → 3.00 (21:52:42Z, backup `.env.bak-20261028-225242`) och `STRATEGY_LAB_PANEL_ENABLED=true` (21:52:44Z, backup `.env.bak-20261028-225244`), ägarens ja; API omstartad 21:52:50Z. Första panelkörningen `771914b6` (21:53–21:56Z, 0,198 USD) föll i `deepseek_review` (tre oläsliga svar), rättat i nästa PR |
| `ddd21393` (PR #541, granskarnas svarsutrymme) | Flottan 22:07–22:10Z, Test-Robot och discovery medan de var lediga | Sviten 19 979 passerade; 0 Traceback. Panelkörningen `138f2f8c` (22:11:25–22:18:06Z) `completed`: fem steg, ett anrop vardera, 0 oläsliga svar, 0,706 USD (Claude 0,193 + 0,221 + 0,198, DeepSeek 0,006, Kimi 0,088); ett förslag `647bbd29` (XRP/USD 1h, VWAP över en stängd 4h-upptrend över EMA200), `autopilot_eligible` |

## 9. Acceptanskriterier

1. Ett beslut prissatt på en börs, marknadstyp eller ett instrument och bokat
   på ett annat avvisas med `NO_EXECUTION`; tester för varje kombination av
   Kraken/OKX och spot/futures.
2. Saknat eller gammalt OKX-pris ger avslag utan Kraken-reserv; saknat futures
   mark ger `NO_NEW_FUTURES_ENTRY`; stängning följer reservpolicyn.
3. Varje fill har börs, marknadstyp, instrument, prisobservationens id,
   protokollversion och koppling till riskutvärderingen; ett skrivskyddat
   kontrollskript hittar inga rader utan.
4. Växling ändrar aldrig ett orderpris; varje växlad summa pekar på en sparad
   kursobservation.
5. Kraken Spot ger samma beslut, fills och kassa före och efter
   (regressionstester mot fixturer).
6. LONG och SHORT öppnas, stängs, stoppas (stop-loss/take-profit på mark) och
   likvideras korrekt; alla befintliga skydd gäller futures-ökningar.
7. Inga höjda gränser; inga futures-, SHORT- eller LIVE-aktiveringar
   (aktiveringsskyddstesterna utökas, tas aldrig bort).
8. Kraken-kontrollpunkterna i research är byte-identiska efter P7.

Status 2026-10-25 (bara vad koden och dess tester visar; inget är bevisat i
futures-drift, eftersom futures inte körs):

- 1: uppfyllt för SPOT PAPER (P1, `test_execution_context.py`); futures-sidan
  är inte samlat verifierad mot kriteriet (öppet).
- 2: SPOT utan Kraken-reserv sedan P1; futures-delen inte samlat verifierad
  (öppet).
- 3: **inte uppfyllt**: SPOT-fills saknar `venue` (P11); futures-fills har
  snapshot-id sedan P5; inget kontrollskript finns.
- 4: delvis: kursobservationer sparas sedan P2, men OKX Spot-orderpriset
  normaliseras fortfarande med kursen (växlingsbeslutet öppet; OKX Spot inte
  aktiv).
- 5: täckt av P1:s och P3:s regressionstester.
- 6: täckt i tester (Fas C, P3–P5, backtest i P8c1); inte i drift.
- 7: uppfyllt per 2026-10-25 (avsnitt 1).
- 8: uppfyllt i P7 (gyllene fingeravtryck), bibehållet i P8b.

## 10. Rör inte

- **Alltid**: befintliga migrationer, i dag 001–112 (bara nya migrationer);
  `trading_permissions.py`, `scripts/agent_trading_permissions.py` och hårda
  hävstångstaket 3; `autonomous_trader_risk_policy.py` och Agent #1:s
  aktivering/rollback/bootstrap; grindarna i `paper_activation.py`;
  `deploy/api_release_switch.py`, `apply-postgres-migrations.sh`,
  `deploy-vps.yml` (utom P0:s `inventory`-läge); `/etc/tradingcenter/.env`,
  drop-in-filerna, `/opt/tradingcenter/app`; `capability_repair_policy.py`;
  andra projekt på VPS:en.
- **Etapp 1–2**: research-filer, kontrollpunkter, frontend.
- **Etapp 3**: `realtime_execution.py`, colonys exekvering, `risk.py`-trösklar,
  kapitalfunktionerna.
- **Etapp 4**: all handelslogik.

## Öppet efter P0

Historiskt (2026-10-22): frågorna som stod här besvarades av inventory run
39838169618 (se "Historiskt: verifierad driftbild 2026-10-22"). Då kvarstod
för ägaren beslut om USDC/USD-källa, om `api-verified` skulle rättas, och
godkännande av P1.

Aktuellt (2026-10-25):

- ~~Om `api-verified` ska rättas till faktisk release.~~ Historiskt: adopt-
  verktyget kom i PR #428 och varje aktivering med `API_RELEASE_VERIFIED`
  sätter `api-verified`; bekräftat av inventory run 40142603807 (#90,
  2026-10-24 23:24Z, `api_verified_matches_running=yes`).
- ~~Godkännande av P1.~~ P1 mergad (PR #429).
- Beslut om USDC/USD-källa för aggregeringen (avsnitt 4, alternativ A + C):
  **öppet**.
- ~~Ny `inventory`-körning efter P3 för att bekräfta releaser, ledger och
  flaggor.~~ Gjord: run 40142603807 (#90, 2026-10-24 23:24Z, `INVENTORY_OK`).
- ~~knowledge-daily/-weekly kör ofästa och daily föll 2026-10-25
  (avvikelse 4)~~ löst 2026-10-25: fästa på `f75a2cc7`, daglig körning grön.
- ~~worker-watchdog till `f75a2cc7`~~ gjort 13:20:20Z (ägaren).
- ~~Installerade `/usr/local/sbin/tradingcenter-deploy` saknade
  `PAPER_FUTURES_WORKER_ENABLED`~~ ominstallerad 2026-10-25 13:19:11Z
  (ägaren), identisk med `deploy/tradingcenter-deploy`; nästa `inventory`
  bör visa 34 flaggor. Listan har sedan 2026-10-25 även
  `RESEARCH_BACKTEST_FEE_MARKET` (35); den installerade kopian visar den
  först när ägaren installerat om skriptet: **öppet**.
- ~~Ny skrivskyddad `inventory` efter bytet till `f75a2cc7`~~ gjort: #109
  (2026-10-25 17:10Z) bekräftar flottan på `6546012a`.
- ~~P8c2 (PR #451): driftsättning och en första körning (efter import).~~
  Mergad (med #453 och #454) och körd manuellt två gånger 2026-10-25 från
  låsta releaser; grinden inte godkänd för `37cb374d`. Den förblir ett
  manuellt skript; nya körningar är ägarens beslut per körning.
- ~~Beslut om OKX-historikimport och verifierade OKX FUTURES-avgifter.~~
  Gjort 2026-10-25 (ägarens godkännande): import av BTC och ETH X-Perps;
  `PAPER_FUTURES_MAKER_FEE_RATE=0.0002`, `PAPER_FUTURES_TAKER_FEE_RATE=0.0005`.
- Verifierad `RESEARCH_OKX_SPOT_TAKER_FEE_RATE` (OKX SPOT-research):
  **öppet**, inte satt.
- ~~Installation av P10 på VPS:en~~ gjord 2026-10-25. Start av
  futures-workern: **öppet**, ägarens separata beslut.
- P9, P11 och de ej numrerade punkterna i masterplanens avsnitt 23: PLANNED,
  efter ägarens beslut.
