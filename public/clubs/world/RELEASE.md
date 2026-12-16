# Club model release evidence

## Current ranking review, 15 December 2026

The ranking covers first teams with at least 50 retained results overall, 10 distinct matchdays in the trailing 365 days and a result within 180 days. Clubs outside the ranking keep their match histories and estimates when available. Separate reserve teams contribute results to their opponents. The public top ten define the 2,000-point reference and its joint uncertainty.

The recency rule is a coverage screen. At the 14 December cutoffs in 2023, 2024 and 2025, 6,816 of the 8,004 club observations passing both activity checks had at least five more recorded matchdays in the next 180 days. Among the 1,979 observations that passed the earlier 550-day rule and failed one or both new checks, 399 did. This retrospective comparison uses the pre-correction archive and measures coverage. A gap can reflect missing results or a long offseason.

The review links six Brazilian aliases across their available histories. For other confirmed overlapping feeds, the changes start in 2022 to preserve earlier lineages. Distinct team IDs separate reserve sides, Kolding Boldklub and Chula Chula from unrelated results. Local stadium time zones only apply to non-neutral games in the home association. Independent feeds sometimes put an identical result on adjacent calendar dates. The matching rule preserves directed opponents and checks scores. A separate review covers the [KA qualifying tie](https://www.uefa.com/uefaconferenceleague/news/029b-1e43ed1cf056-ea20f3f23ef3-1000--conference-league-qualifying-fixtures-dates-how-it-works/), [Rotherham](https://www.skysports.com/football/rotherham-united-vs-blackpool/report/533991), [Crewe](https://www.skysports.com/football/crewe-alexandra-vs-newport-county-afc/533436), [Northampton](https://www.afcwimbledon.co.uk/news/2025/december/19/match-report-highlights-northampton-town-afc-wimbledon-efl-league-one/), the [19 December results](https://www.soccerbase.com/matches/results.sd?date=2025-12-19) and subsequent administrative score changes in [Guatemala](https://www.prensalibre.com/deportes/futbol-nacional/xinabajul-huehue-cronologia-del-caso-que-lo-devuelve-a-la-liga-nacional-tras-fallo-del-tas/) and [Colombia](https://dimayor.com.co/wp-content/uploads/2025/09/Resolucion-No.-093-de-2025-COMITE-DISCIPLINARIO-DEL-CAMPEONATO.pdf).

The regional and English comparisons reuse the earlier frozen forecasts. They are retrospective sensitivity checks. Lower scores are better. The FIFA-only variant refits the offsets before each edition, excluding the bilateral cups. The English variant multiplies win and loss probabilities by reciprocal factors of 10 raised to ±25/400, then normalizes all three probabilities.

| Evaluation | Games | Existing log loss | Alternative log loss | Existing Brier | Alternative Brier |
|---|---:|---:|---:|---:|---:|
| FIFA since 2014 | 136 | 0.8857 | 0.8881 | 0.5205 | 0.5225 |
| 2025 groups | 44 | 0.8730 | 0.8656 | 0.5096 | 0.5050 |
| English clubs in UEFA competitions, three autumns | 121 | 0.8633 | 0.8775 | 0.4994 | 0.5108 |
| English clubs, autumn 2026 | 43 | 0.8285 | 0.8414 | 0.4844 | 0.4921 |

Both alternatives failed the pooled comparison. The current model keeps the full regional training pool and has no English penalty. Run `python scripts/club_world/review_current.py` to reproduce these scores. For ongoing regional training the December FIFA matches use the state through 30 November, fixed before the December games. The previously published forecasts and their original scores are preserved.

## Historical peaks, 2 December 2026

The 1 December match archive placed seven clubs in the top ten before their first recorded international tournament match against a foreign opponent. Racing Club’s 1918 peak used a benchmark of eight Argentine and two Scottish clubs. Racing’s own archive documents a draw and a victory against Nacional of Uruguay before the published peak date. The result archive omits both fixtures. [Racing Club’s Copa Aldao record](https://www.racingclub.com.ar/palmares/campeonato-rioplatense-copa-dr-ricardo-c-aldao-1917/)

The revised comparison traces opponent pairings over each trailing 730-day window. Removing every game in any one pairing must still leave the ranked club connected to its benchmark. The largest eligible group must contain two interregional tournament pairings involving four different clubs. A club can qualify through its domestic opponents. This rule applies equally to each club and to the ten clubs setting its reference score.

On the archive through 1 December, 6,395 clubs have a qualifying peak. The first supported comparison date is 9 September 1964. Barcelona, Real Madrid, Manchester City and Bayern München lead in the same order and on the same dates with 365-, 730- and 1,095-day windows. The shorter window changes the peak date for Milan. The CSV and searchable table give the direct international appearance and opponent counts at each selected peak.

## Current ratings and forecasts, 1 December 2026

The release uses NFElo club source commit `06ea9f19c528dd3f25be6222fa9f462a374a7b20`. Its 1,695,598 source matches run through 30 November. The reviewed ledger contains 1,689,554 matches and the largest connected network contributes 1,685,976 to the fit. There are 3,359 eligible current clubs. A separate historical reconstruction yields 6,921 club peaks.

The upgrade was tested with two real feed generations. The later one added 27 retained matches, including 19 played on 30 November and eight earlier entries. In the 19 games played that day, a fit frozen through 29 November scored 0.9452 log loss and 0.5643 Brier. A fit frozen through 25 October scored 4,628 of the 4,647 retained later matches. Its log loss was 0.9920 and Brier was 0.5917. That sample contained no games between confederations.

The regional comparison used 691 scorable official cross-confederation games. Each evaluated edition used a club model frozen before the event, and each set of regional offsets used only earlier results. Among 136 FIFA matches across 14 editions, both scores improved. The 44 games in the 2025 intercontinental group comparison are a subset of those 136. Whole-edition resampling gives a 95% interval of −0.0485 to +0.0019 for the change in log loss, and −0.0330 to +0.0028 for Brier. On the 59 intercontinental 2014–16 Libertadores games, log loss rose from 0.9426 to 0.9449. South American clubs earned 25.0 FIFA match points, compared with 20.3 expected under the selected model.

The England check froze the model on 31 August in each of 2024, 2025 and 2026. It includes all 121 scorable matches from September through November in the main UEFA Champions League, Europa League and Conference League with one English participant. English clubs earned 26.0, 30.0 and 30.5 points, compared with 23.8, 29.8 and 29.5 expected. A win is one point and a draw is half. The results describe qualifiers in these competitions.

Run `python scripts/club_world/validate_calibration.py` in the installed environment to reproduce the primary tournament scores from the archived pre-event forecasts. The individual probabilities and group assignments are in `calibration-matches.csv`. The English-club predictions are in `england-uefa-matches.csv`. All December fixtures were still prospective when the regional forecast file was issued on 1 December. The 29 November file contains the original probabilities as previously recorded.

[Club source repository](https://github.com/nfelo/nfelo.github.io) · [FIFA tournament schedule](https://legal.fifa.com/tournament-organisation/news/match-schedule-announced-ntercontinental-cup-qatar-2026)
