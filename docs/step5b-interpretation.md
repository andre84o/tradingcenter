# Tolkning av steg 5b – beslutsregler

Det här dokumentet låser tolkningen av steg 5b:s resultat **innan** resultatet
finns, så att beslutet inte formas av besvikelse eller eufori när
`report.json` kommer. Samma princip som de immutabla precommits i
arkitekturen: bestäm först, titta sedan.

Reglerna nedan är förslag som användaren kan justera. Justeringar ska då göras
och committas **innan** `report.json` läses, annars är de inte längre
förhandsbeslut.

## Testkörning v3 (bara A, BTC/USD, fönster 10–14)

Efter diagnosen av v2 (A på BTC/USD, de 9 första fönstren) ändrades riskparametrarna
i spec `breakout-trend-candidates-v3`. Inget annat ändrades:

| | v2 | v3 |
|---|---|---|
| `stop_loss_pct` | 1,8 % | 2,5 % |
| `take_profit_rr` | 2,0 (mål +3,6 %) | 1,5 (mål +3,75 %, eftersom målet = stopp × RR) |
| Entry-regler, 5-minutersbeslut, 240 candles, `swing` | oförändrat | oförändrat |

- **Regimfiltret mot `transition` infördes inte.** Kandidaten har bara 5m-snapshots,
  och utan högre tidsram klassar `market_regime.py` varje entry med positiv 5m-trend
  som `transition`. Ett filter skulle ge 0 trades per definition. Att alla entries var
  `transition` är alltså en artefakt av klassificeringen, inte en egenskap hos marknaden.
- **Parametrarna valdes efter att v2-resultatet setts.** v3 är därför inte ett
  förhandsregistrerat test. För att inte testa på samma data som ändringarna valdes
  utifrån körs v3 på fönster 10–14 (testperioder 2022-06-02 → 2023-09-27), som inte
  ingick i diagnosen. Det görs med `RESEARCH_VALIDATION_START_DATE=2021-06-01` och
  `RESEARCH_VALIDATION_END_DATE=2023-10-04` för skriptprocessen.
- **Jämförelsen mot v2 är svag.** v2 har fönster 1–9 och v3 fönster 10–14, alltså
  olika marknadsperioder. Ett utfall på fem fönster är som bäst ett utforskande
  underlag (`EXPLORATORY_SIGNAL`) för om en full körning är värd att göra.

## Testkörning v2 (A och B, bara BTC/USD)

Före en full omkörning testas om de åtgärdade bristerna ändrar resultatet.
Spec `breakout-trend-candidates-v2` ger nya kandidat-id:n och ändrar bara:

| | v1 (arkiverad) | v2 |
|---|---|---|
| Kostnad | 40 + 5 bps | 10 + 5 bps (`/etc/tradingcenter/.env`) |
| Maxhålltid | 1 080 min (`trading_style=day`) | 4 320 min (`trading_style=swing`) |
| Beslutsintervall för 5m-kandidater | 15 min | 5 min (`research_evaluation_interval_minutes`) |
| Kandidater och symboler | A–D, BTC/USD + ETH/USD | A och B, BTC/USD |

Allt annat är oförändrat: entry-reglerna, `stop_loss_pct` 1,8 %,
`take_profit_rr` 2,0, EMA200 på samma tidsram och inget ATR-stopp. Baslinjen
(`momentum-day` FAITHFUL) körs på samma kostnadsmodell (10 + 5 bps) men med
runtime-intervallet 15 min och 120 candles, eftersom den är agenten som den
handlar i dag.

**Hur reglerna gäller för v2:** med en symbol går regeln om skillnad mellan
BTC och ETH inte att pröva, och "gå vidare" kräver båda symbolerna. v2 kan
därför som bäst ge underlag för att köra om alla fyra kandidaterna på båda
symbolerna, aldrig ett "gå vidare" i sig. Det som redan setts från v1 (loggen
för A–C, negativa i alla regimer) är känt när v2 tolkas.

## Status 2026-10-20: körningen avbruten och arkiverad

Den första körningen (40 bps, upplägg enligt `run_breakout_trend_candidates.py`
i commit `cd60e4c`) avbröts av operatören under kandidat D, eftersom upplägget
ska rättas före en ny körning. `persist`, `baseline` och `report` kördes aldrig,
så inget hamnade i `research_experiments` eller Knowledge Bank. De fyra
kandidaterna (A `d6b56820…`, B `8098d47d…`, C `766c2174…`, D `067d60ed…`)
sattes till `status = archived` med `validation_summary.invalidated.reason =
step5b_run_misconfigured`. Verifierat på VPS:en 2026-10-20 med release
`adf716d` (fyra rader `rejected`/`backtesting` → `archived`). Checkpoints och
preflight-rader i `backtest_runs` finns kvar och är inte evidens.

**Inför en rättad körning:** operatören har sett valideringsloggen för A–C
(negativa i alla regimer). Beslutsreglerna nedan skrevs före det, men en ny
körning är inte längre blind mot de resultaten. Ändras reglerna ska det ske och
committas innan den nya körningen startar, och det som redan setts ska
redovisas här.

## Förhandsstatus

| | |
|---|---|
| Skrivet | 2026-10-20, medan `validate` pågick på VPS:en |
| `report.json` | Fanns inte när reglerna skrevs |
| Redan sett | Delar av valideringsloggen för kandidat A på BTC/USD: fönster 19, 20 och 21 gav −6,24 %, −8,70 % och −6,94 % (buy-and-hold +38,80 %, −0,69 %, +14,97 %). Det är 3 av 192 kandidatfönster. Reglerna och trösklarna nedan är inte valda utifrån de siffrorna, men det redovisas här eftersom ett förhandsdokument ska vara ärligt om vad som redan var känt. |

## Kontext

- **Körning:** 4 kandidater × 2 symboler (BTC/USD, ETH/USD) × 24 walk-forward-fönster.
  Train 365 dagar, test 90 dagar, purge 1 dag, embargo 7 dagar. Testfönstren
  täcker 2020-01-02 → 2026-06-03.
- **Kandidater:** en `research_rule_spec_v1` per gren av `_momentum_gate`
  (`breakout_trend`-profilen för `momentum-day`), alla med
  `research_history_candles=240` och riskinställningarna från
  `momentum-day`-seeden (`stop_loss_pct` 1,8 %, `take_profit_rr` 2,0):
  - **A:** 5m + Bollinger-breakout
  - **B:** 5m + breakout-retest
  - **C:** 15m + Bollinger-breakout
  - **D:** 15m + breakout-retest
- **Kostnadsmodell:** 40 bps avgift + 5 bps slippage per sida för alla fyra
  kandidaterna. Det var fallbackvärdet i `config.py` när valideringen
  startade. VPS:en ändrades till 10 bps den 2026-10-20, medan körningen
  pågick, men den körande processen behöll 40 bps till slutet. En baslinje
  som körs efter ändringen räknas med 10 bps och är då inte jämförbar med
  kandidaterna; se "PAPER-kostnadsantagande" i `docs/architecture.md`.
  (Faktatillägg 2026-10-20 om kostnadsmodellen. Inga beslutsregler är ändrade.)
- **Baslinje:** `momentum-day` FAITHFUL walk-forward över samma fönster och med
  samma kostnader. Baslinjen är det nuvarande agentbeslutet (viktad Quant-score,
  120 candles), inte samma entry med andra parametrar. Den svarar på frågan: är
  den nya strategin bättre än det agenten redan gör?
- **Evidensnivå:** högst `EXPLORATORY_SIGNAL`. Körningen har ingen oberoende
  replikering, och samma period har setts för båda symbolerna.
- **Kända förenklingar:** fast `stop_loss_pct` i stället för ATR-stopp
  (`MISSING_ATR_STOP_IN_GENOME`), orderboksterm 0 i replay, enbart long,
  fyra separata kandidater i stället för en sammansatt gate
  (`RESEARCH_RULE_LANGUAGE_CANNOT_EXPRESS_OR`). Resultatet gäller en förenklad
  variant av profilen, inte profilen själv.

## Definitioner

Alla mått finns i `report.json` (`backend/scripts/run_breakout_trend_candidates.py report`).
Om inget annat sägs gäller de **per symbol**, aldrig poolat.

| Begrepp | Definition | Fält i `report.json` |
|---|---|---|
| Avkastning | Sammansatt avkastning över de 24 fönstren, netto efter avgifter och slippage | `per_symbol.<symbol>.compound_return_pct` |
| "Över baslinjen" | Kandidatens avkastning minus baslinjens, i **procentenheter** | `comparison.<symbol>`, raden "Sammansatt avkastning %", kolumnen `difference` |
| Förlorar pengar | Avkastning ≤ 0 | `compound_return_pct` |
| Genomsnittlig R | Netto-PnL per trade delat med initial risk (kvantitet × avstånd till stopp) | `average_r` |
| Drawdown | Värsta drawdown inom ett enskilt 90-dagarsfönster. Inte drawdown över hela perioden. | `max_window_drawdown_pct` |
| Positiva fönster | Antal av 24 fönster med avkastning > 0 | `positive_windows` |
| Trades | Antal stängda trades | `trade_count` |

## Frågor att besvara

Svaren hämtas ur `report.json` och skrivs in i PR #319 innan något beslut fattas.

1. **Vilken kandidat fick flest trades?** `trade_count` per kandidat och symbol.
   Rapportera båda symbolerna.
2. **Vilken hade bäst win rate?** `win_rate_pct`. Rapporteras, men avgör ingenting
   ensamt (se "Varför inte win rate" nedan).
3. **Vilken hade minst drawdown?** `max_window_drawdown_pct`. En kandidat med
   få trades har naturligt låg drawdown, så svaret anges tillsammans med
   `trade_count`.
4. **Slår någon kandidat momentum-day FAITHFUL?** `comparison.<symbol>`. Svaret
   anges per symbol och tillsammans med om kandidaten själv tjänar pengar.
5. **Skiljer sig BTC och ETH?** Ja, om en kandidat har avkastning > 0 på den ena
   och ≤ 0 på den andra, eller om skillnaden mot baslinjen har olika tecken på
   de två symbolerna.
6. **Fick någon kandidat 0 trades, och varför?** `trade_count = 0` på en symbol.
   Orsaken fastställs med `diagnose` (se regeln nedan).
7. **Är `challenger_eligibility` poolad eller per symbol?** **Poolad.** Redan
   besvarad ur koden innan körningen: `challenger_eligibility` i
   `research_validation.py` summerar fönster och trades över båda symbolerna
   (min 4 fönster, min 10 trades, max drawdown 20 %). En kandidat kan därför
   klara gaten tack vare en enda symbol. `report.json` redovisar både den
   poolade bedömningen och per symbol, och `per_symbol_vs_pooled_flag` är `true`
   när de skiljer sig. **Per symbol avgör.** Den poolade bedömningen används
   inte som argument för att gå vidare.

## Beslutsregler

### Prioritetsordning

Reglerna prövas **i den här ordningen** per kandidat. Den första regel som
träffar gäller, så att varje utfall leder till exakt ett beslut.

1. 0 trades
2. Alla fyra förlorar på båda symbolerna (gäller hela körningen)
3. BTC och ETH skiljer sig
4. Starkt positiv
5. Svagt eller måttligt positiv
6. Allt annat: avvisas (se "Vad tillräckligt betyder")

En kandidat som slår baslinjen men själv förlorar pengar räknas **aldrig** som
positiv. Att förlora mindre än en förlorande baslinje är inte en fungerande
strategi.

### Om en kandidat får 0 trades

→ **Beslut (föreslaget):** Gaten slår aldrig till. Konfigurationsfel, inte
resultat.

→ **Nästa steg (föreslaget):** Kör `diagnose` för att se varför.

> **Kommentar, avvikande förslag:** Jag föreslår att `diagnose` avgör om det
> är ett fel eller ett resultat, i stället för att alltid kalla det ett
> konfigurationsfel. Uppvärmningen med 240 candles är verifierad i steg 5a, så
> 0 trades kan vara ett verkligt utfall.
>
> - **Konfigurations- eller datafel:** någon enskild regel har pass-rate 0
>   (till exempel `ema_200_warmup_complete` eller en saknad volymkolumn), eller
>   `candle_count` är för lågt. Då rättas felet, och kandidaten körs om med
>   **samma** villkor. Detta är inte curve-fitting, eftersom villkoren inte
>   ändras.
> - **Verkligt resultat:** varje regel har pass-rate > 0 men alla sju gäller
>   aldrig samtidigt. Då är gaten för restriktiv för datan. Kandidaten
>   avvisas med `REJECTED` och orsaken `gate_never_jointly_satisfied`, och
>   sparas i Knowledge Bank. Den körs inte om med lösare villkor inom steg 5b.

### Om alla fyra kandidater förlorar pengar på båda symbolerna

→ **Beslut:** Acceptera att `breakout_trend` inte fungerar med nuvarande data
och primitiver. Alla fyra blir `REJECTED`.

→ **Nästa steg:** Registrera i Knowledge Bank (`persist`, även för negativa
resultat). Gå vidare till `mean_reversion` (`balanced-day`-profilen).

> **Kommentar:** Jag håller med. Ett tillägg: anteckna i Knowledge Bank om
> förlusterna främst kommer från kostnader (`fees_and_slippage_usd` jämfört med
> `gross_pnl_usd`) eller från dålig entry (negativ `gross_pnl_usd`). Det avgör om
> nästa familj ska testas med färre och längre trades, och det är information,
> inte en parameterjustering av `breakout_trend`.

### Om BTC är negativ men ETH positiv (eller tvärtom)

→ **Beslut:** Symbolberoende. Inte en generell strategi. Evidensnivå högst
`EXPLORATORY_SIGNAL`; behandlas som osäkert, inte som positivt.

→ **Nästa steg:** Undersök varför (likviditet, volatilitet, regim) med
befintliga data i `report.json` (`regimes`, `exit_reasons`, `buy_hold_mean_return_pct`).
Ingen ny körning och ingen symbolspecifik justering av kandidaten.

> **Kommentar:** Med 4 kandidater × 2 symboler finns 8 jämförelser. Att en av
> dem blir positiv är förväntat även om ingen strategi fungerar. Ett resultat
> på en enda symbol ska därför inte ensamt motivera en uppföljningskörning.

### Om en kandidat är starkt positiv (>20 procentenheter över baslinjen)

→ **Beslut:** Värd att utreda, men 24 fönster räcker inte. Evidensnivå
`EXPLORATORY_SIGNAL`. Ingen PAPER.

→ **Nästa steg:** Kör på oberoende data innan PAPER. Var skeptisk.

Kravet gäller **båda** symbolerna, och kandidaten måste själv ha avkastning > 0
och genomsnittlig R > 0 på båda. Annars gäller regeln om symbolberoende.

> **Kommentar:** Ett så stort försprång från en förenklad variant är i sig en
> varningssignal. Kontrollera innan något annat: antalet trades (ett fåtal
> stora vinster?), att vinsten inte kommer från ett eller två fönster
> (`positive_windows`), och att den inte enbart kommer från bull-regimer
> (`regimes`). Se också nästa regels kommentar om vad "oberoende data" betyder.

### Om en kandidat är svagt positiv (<5 procentenheter över baslinjen)

→ **Beslut:** Inte tillräckligt för PAPER. `EXPLORATORY_SIGNAL`.

→ **Nästa steg (föreslaget):** Kör på oberoende fönster (2023–2026) innan
vidare beslut.

Gäller också det tillagda mellanintervallet **5–20 procentenheter**, som
promptens regler inte täckte. Det behandlas som svagt positivt: samma beslut,
samma nästa steg.

> **Kommentar, avvikande förslag (viktigt):** 2023–2026 är **inte** oberoende.
> Testfönstren 12–24 täcker redan 2022-12-15 → 2026-06-03, så den perioden
> ingår i resultatet som tolkas här. README säger uttryckligen att den globala
> 2019–2026-perioden aldrig får återanvändas som ny evidens, och att inga
> fönster som setts när hypotesen skapades får användas som holdout.
>
> **Förslag:** Oberoende data betyder data **strikt efter** att kandidaterna
> frystes (2026-10-20, när kandidaterna skapades i databasen). I praktiken:
> - prospektiv validering på candles efter 2026-10-20, enligt den befintliga
>   precommit- och prospective-validation-modellen (BTC/USD och ETH/USD med
>   identiska framtida perioder), och
> - som svagare komplement: samma frysta kandidat på en annan likvid symbol
>   som inte ingått i någon tidigare analys.
>
> Det tar tid innan tillräckligt med ny data finns (ett 90-dagarsfönster
> kräver minst 90 dagar). Det är priset för att evidensen ska vara oberoende.

## Vad "tillräckligt" betyder

Ifyllt innan resultatet. Varje villkor gäller **per symbol**.

**För att gå vidare till nästa steg** (prospektiv validering, inte PAPER),
alla villkor på **båda** symbolerna:

- avkastning > 0 netto efter kostnader
- minst +5 procentenheter över baslinjen
- genomsnittlig R > 0
- minst 13 av 24 positiva fönster
- värsta fönster-drawdown < 15 %
- minst 30 trades

**För att avvisa** (`REJECTED`), något av följande:

- avkastning ≤ 0 på båda symbolerna
- 0 trades där `diagnose` visar att gaten aldrig gäller i sin helhet
- värsta fönster-drawdown > 25 % på någon symbol
- genomsnittlig R ≤ 0 på båda symbolerna

**För att flagga som osäkert** (`EXPLORATORY_SIGNAL` utan uppföljningskörning,
sparas i Knowledge Bank):

- allt som varken når "gå vidare" eller "avvisa", till exempel ett blandat
  resultat, skillnad mellan BTC och ETH, färre än 30 trades på en symbol, eller
  positiv avkastning som vilar på färre än 13 positiva fönster.

> **Varför inte win rate:** Promptens exempel föreslog win rate > 50 %. Med
> `take_profit_rr` 2,0 är break-even ungefär 33 % win rate före kostnader. En
> strategi med 40 % win rate kan alltså vara lönsam, och en med 55 % kan
> förlora om förlusterna är större än vinsterna. Genomsnittlig R > 0 mäter det
> som faktiskt spelar roll. Win rate rapporteras men avgör ingenting.
>
> **Varför minst 30 trades:** Challenger-gaten kräver bara 10 trades poolat.
> Med färre än cirka 30 trades per symbol kan några få utfall avgöra hela
> resultatet. Gränsen är en förhandskonvention, inte ett statistiskt test.

## Vad jag INTE ska göra

- Inte promotion till PAPER utan challenger-kedjan. (Steg 5b-kandidaterna når
  inte challenger-kedjan automatiskt alls, se `ORIGIN_TYPE_SCHEMA_MISMATCH`.)
- Inte höja evidensnivån över `EXPLORATORY_SIGNAL` utan oberoende replikering.
- Inte curve-fitting på parametrar efter att resultatet setts.
- Inte ignorera negativa resultat. `persist` körs för alla fyra kandidater
  oavsett utfall.
- Inte ändra kandidaterna efter att resultatet setts. De är frysta med
  deterministiska id:n och fingerprints i `run_breakout_trend_candidates.py`.
- Inte välja "bästa kandidat" och behandla den som om den vore den enda som
  testades. Alla fyra redovisas, och urvalet nämns i varje slutsats.
- Inte använda den poolade `challenger_eligibility` som argument för att gå
  vidare.
- Inte ändra reglerna i det här dokumentet efter att `report.json` lästs.
  Ändringar efter det redovisas som efterhandsändringar.
