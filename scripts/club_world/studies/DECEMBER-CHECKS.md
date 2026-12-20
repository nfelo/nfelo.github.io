# Reading the club forecast tests

The frozen sample uses the club archive from 19 December 2026 at commit
`1127ab25775daf985d9e8ea6dce1894e7f0e0fbc`. The selection criteria in
[FORECAST-CHECKS.md](FORECAST-CHECKS.md) were committed before scoring at
`6cd03b8538dbe227e48ba4bc27bc039701bf236d`. These are retrospective tests.
The 2026/27 season is incomplete.

## Reproduction

Run `python scripts/club_world/studies/compare_offsets.py --verify` to check
both tests against the saved rows. The European inputs are in
`../evidence/europe-2010-26.csv`. The global inputs in
`regional-input-20261219.json` are an unmodified snapshot of the published
calibration history before the December 20 corrections. Earlier tests, these
two comparisons and the live calibration each retain separate inputs.

To recreate the European inputs, use the study commit above. Run
`python scripts/club_world/studies/european_seasons.py YEAR` for every
start year 2010–26 with the same solver and dependencies as the club updater.
Use the PRED rows and compare the META counts with `europe-inclusion.json`.
Each forecast uses the club network as it stood immediately before
1 September, including correlated club uncertainty and elapsed time.
European club systems use the majority association of each domestic league in
the previous three years. Ties in club participation use the most recent
league, then the association name. A club without a qualifying league uses
its own association. English ranks use all clubs in that system that played
within one year. Names beside English participants are for readability only.

## Columns and decisions

The CSV names the two systems in `home_region` and `away_region`.
The mean is the expected home advantage in rating points including venue.
Variance is measured in squared rating points. The outcome codes 0, 1 and 2
stand for a home win, draw and away win at 90 minutes. Rank zero indicates
a match without an English participant. A forecast never uses later results.
The first four seasons initialise the European correction.

The first score is mean negative log probability of the observed outcome.
The second is mean sum of squared errors across all three outcomes.
A lower value is better in both cases. In `forecast-tests.json`, expected
points equal win probability plus half the draw probability, summed on
the indicated side. The paired standard errors group results by forecast
season in Europe and tournament edition in global play. They measure
sampling variability, conditional on the fitted forecasts. Estimates for
small numbers of editions are especially uncertain.

For the repeated-club variant, divide each training game's time weight
by the square root of the larger of the two clubs' appearances in that
edition up to the training date. The global-only variant fits to FIFA events
and the classic Intercontinental Cup. The model comparison preserves all
within-region covariances. No count of flags enters a rating or forecast.

## Results added to the current calibration

The file `../evidence/americas-returns.json` records five second legs that
had been left out of the calibration for lack of a verified regulation score.
Each record stores the archived score, identity, match ID, reverse leg,
sourced 90-minute score and a reconstructed pre-event forecast. The stored
date convention is preserved for matching. Penalty kicks are excluded.
The 2016 Pumas return fixture had been attached to Tigres. The correction
applies only to this fixture.

Reproduce the contrasts at commit
`0fe5aeb9bd662d36bd9a7f3f929d6cda8c13f5af` with
`python scripts/club_world/studies/prior_checks.py YEAR` for 2004, 2005,
2006, 2013 and 2016. The model was fitted to results strictly earlier than
the original forecast date. The outcome is assigned independently from the
match report. These are retrospective forecasts. They were never recorded
as contemporary predictions. The remaining 14 fixtures span the 1998 and
2001 Libertadores and the 2000 Club World Cup. In each case at least one
club was outside the connected network at the original cutoff. Those results
still inform the ratings from their match dates onwards.

## Registration and evidence checks

The replay from 19 December had 133 held records. We matched 26 to exact
retained fixtures, restored 10 Argentine league games and recovered 97
regulation outcomes, including five second legs. Combining duplicate Piauí
IDs removed one additional repeated game. The two versions of Primavera
and the two versions of Capital represent different Brazilian clubs.
The registration list separates 156 national participants from the 58
other clubs observed in that season's state and cup games. The frozen
legacy engine still needs an integer in its replay file. The adapter supplies
that value only for the archive. The current model consumes outcomes,
venues, competition types and dates without tier effects. The current
ledger uses null for state-only sides and records no national membership.

The displayed 80% rank range uses the 10th and 90th percentiles over
4,096 joint simulations. The Gaussian approximation combines the full
128-draw empirical covariance of the current strengths, the variance of
time since each club last played, and the full covariance of the regional
offsets. Eligibility remains fixed. This measures uncertainty under the
model and cannot account for systematic missing data.
