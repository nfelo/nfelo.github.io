# Club model release evidence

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
