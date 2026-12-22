# Club forecast checks on 22/12/2026

Retain the published club parameters. Promotion, relegation and form adjustments
increased the combined prediction error. Faster regional recalibration improved
some subsets but hurt the full cross-region sample and South American clubs.

## League and cup forecasts

The domestic test covers England, France, Germany, Italy and Spain. It uses
two sets of six forecasts for 2021–2026. Each model uses all available results
through the day before the forecast window. The first comparison covers 02/08
to 20/12. A follow-up covers 01/01 to 31/05. A match appears once per test.
The tests overlap with each other, so their counts cannot be added together.
Clubs use their league system, including Welsh clubs in the English pyramid.

Changes in natural-log loss and three-class Brier score are candidate minus
baseline, weighted by fixture count. Negative values favour the candidate.

| Change applied at forecast time | Matches | Log loss change | Brier change |
| --- | ---: | ---: | ---: |
| Promoted side −25 | 1,677 | +0.002212 | +0.001785 |
| Relegated side +25 | 1,528 | +0.005345 | +0.003932 |
| Relegated side −25 | 1,528 | +0.000656 | +0.000432 |
| Extend recent rating changes by 50% | 18,109 | +0.000356 | +0.000252 |
| Same test for a change differential of at least 20 points | 243 | +0.004778 | +0.003021 |
| Second tier −25 against first tier in domestic cups | 255 | −0.004574 | −0.004481 |
| English cup subset | 134 | −0.009451 | −0.007555 |
| Cup subset outside England | 121 | +0.000827 | −0.001078 |

Promotion and relegation require at least eight league appearances in a single
tier between 01/01 and 30/06 before the season, for both teams. Compare a team
changing between the top two tiers with a team staying in its tier. The second
relegation test was added after inspecting the first results. Form uses the
change from the latest state 90–180 days before each club's last game, or zero
if unavailable. Both clubs must have played within 100 days of the cutoff.
This tests a forecast adjustment, not a change to the fitted drift parameter.

The English cup result is concentrated in 35 ties in the first comparison.
Championship clubs earned 4.0 points against an expectation of 9.55, counting
a win as one and a draw as half. In the follow-up 99 ties they earned 22.5
against 23.27. The log loss improvement fell from 0.03027 to 0.00209, with a
paired standard error of 0.00524 in the follow-up. Six seasons give imprecise
error estimates. The evidence does not justify lowering league ratings.

## Regional calibration

The second model halves the regional half-life from eight years to four.
At each event origin, both fits use only earlier matches, with the same prior,
club contrast, full regional covariance and venue. Score from 01/01/2014.

| Sample | Games | Log loss change | Brier change |
| --- | ---: | ---: | ---: |
| All cross-region tests | 205 | +0.00134 | +0.00052 |
| FIFA club tournaments | 139 | −0.00017 | −0.00076 |
| FIFA games involving South America | 49 | +0.00589 | +0.00346 |
| FIFA games involving Asia | 62 | −0.00167 | −0.00134 |
| South America against Asia in FIFA games | 9 | +0.00940 | +0.00736 |

South American sides earned 26.5 points against 21.48 expected in the FIFA
sample. Excluding the two 2025 events leaves 11 against 11.02 in 23 games.
The nine direct South America–Asia meetings span just six events.

## Reproduction

Use the solver and packages from the club updater. Point `--snapshot` to a
checkout of `1bc37f26bc6966d028f943e5564833331fd6319a` containing the original
club-state inputs and public calibration history. The two commands share a
dedicated work directory. They leave the public data untouched.

```sh
python scripts/club_world/studies/season_checks.py /tmp/nfelo-checks --snapshot /path/to/snapshot
python scripts/club_world/studies/season_checks.py /tmp/nfelo-checks --snapshot /path/to/snapshot --winter
```

The reports contain group sizes, annual changes, paired errors and omissions.
The domestic screen uses 16 joint draws from each fitted precision matrix,
shared across alternatives. Repeating with the first eight draws preserves
the directions in the table. Production uses 128 draws, available here with
`--draws 128`. This is a retrospective screening test. Cup coverage varies
across seasons, the archive predates the cup fixes and participant and venue
information is taken from actual fixtures. Unverifiable extra-time or shoot-out
outcomes are excluded.
