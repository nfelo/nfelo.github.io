# League strength comparison, 17 December 2026

This is a retrospective, paired test. Freeze the reviewed club archive for the
comparison. Use ten non-overlapping forecast windows of up to 120 days
starting 5 January 2000, 11 December 2005, 9 December 2009, 6 December 2012,
10 December 2015, 11 December 2019, 3 February 2022, 22 September 2024,
14 June 2025 and 26 August 2026. Origins were chosen to include global
tournaments across three decades. The last window ends with the archive.
Withhold every result from the opening date onwards, even on the first day.
Use actual participants and grounds. Only score matches with a usable outcome
and two clubs in the largest training component. Count the omissions.

Compare the deployed club random walk plus six earlier regional adjustments
with the same specification plus one independent, mean-reverting strength
path per domestic league system. Use the existing research settings of
105 points and a two-year half-life. Assign clubs to their most frequently
played league system in the last three years at each origin, using a clear
majority of association appearances in the competition as the system label.
Use the club association where that evidence is absent. Promotions stay
within a system. Fix membership within each fit. Keep the existing entry,
match weights, home advantage, 60-point annual club drift and regional
forecast archive for both. Fit both paths jointly and retain the full
covariance. Use 128 joint draws, sharing the club and match random streams
across arms. Evaluate the league process on the fixture date.

Report natural-log loss and three-class Brier score. Group matches by the
competition and competing regions. Also report cross-system, English, South
American, African and Asian comparisons, and the 2025 global tournament.
Resample whole forecast windows with replacement. A release must improve
both pooled scores for cross-system continental fixtures and both scores
between regions, improve cross-system continental log loss in at least two of the three
decades, and worsen neither domestic score by more than 0.001. Check current
rankings and historical peaks before deployment. No threshold depends on the
position of a particular club or country. Keep the existing model if any test
fails. Report small samples and uncertainty even when the thresholds pass.


## Reproduction

The comparison uses the pre-expansion archive through 16 December 2026.
The baseline is a fresh fit with the deployed parameters at each origin.
Both arms use regional estimates based on earlier results. Historical
corrections were available when the archive was frozen. This measures
forecasts given today's reconstruction of the earlier record.
The new coverage changes in this release are separate.

Run the commands below from the repository root with Python 3.12, a C
compiler and SuiteSparse development headers. A full checkout of the archived
input is needed. A detached checkout keeps the inputs reproducible after
subsequent result refreshes. The ten fits can also run independently on
different machines.

```bash
set -eu
work="$(mktemp -d)"
git worktree add --detach "$work/archive" 9b5911ca68025d37f74cea9e6f5f7545f4f3a9e4
cp -R scripts/club_world/studies "$work/archive/scripts/club_world/"
cd "$work/archive"
python -m venv "$work/venv"
. "$work/venv/bin/activate"
python -m pip install -r scripts/club_world/requirements.txt
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
cd scripts/club_world/studies
for day in 2000-01-05 2005-12-11 2009-12-09 2012-12-06 2015-12-10 2019-12-11 2022-02-03 2024-09-22 2025-06-14 2026-08-26
do
  python league_comparison.py "$day" "$day.json"
done
python - <<'PY'
import json
from pathlib import Path
from league_comparison import ORIGINS
windows = [json.loads(Path(d+'.json').read_text()) for d in ORIGINS]
Path('../evidence/league-windows.json').write_text(json.dumps(windows, indent=2)+'\n')
PY
python summarise_leagues.py
python league_positions.py
```

To analyse just the archived scores, run
`python scripts/club_world/studies/summarise_leagues.py` from the current
checkout with the same Python packages. Each score array starts with log loss
followed by Brier score. Each pair of rows puts the deployed model first.
The two half-sample changes repeat the comparison with the first and last
64 draws. The window bootstrap uses 10,000 resamples with seed 20261217.
For a group it only resamples windows with at least one match in that group.

`league_positions.py` preserves the active club list, peak dates and sets of
ten benchmark clubs from the snapshot. Its second column shows the
counterfactual league model. It skips any peak whose benchmark names cannot
be resolved uniquely. It does not search for alternative peak dates or
recompute eligibility under the experimental model.
