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
between regions, improve continental log loss in at least two of the three
decades, and worsen neither domestic score by more than 0.001. Check current
rankings and historical peaks before deployment. No threshold depends on the
position of a particular club or country. Keep the existing model if any test
fails. Report small samples and uncertainty even when the thresholds pass.
