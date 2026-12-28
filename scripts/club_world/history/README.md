# Reviewed club results and prospective forecasts

## Archive

The reference build uses the 27/12/2026 export at c77d8fba8b75a4073c07967beb796e5c0f167931. Rebuild through the usual club updater. A changed input file invalidates the historical fit. The deployment parameters, date eligibility, covariance solver and regional adjustment are unchanged.

The added data include 33,690 second-tier results in Spain, France and Italy, 1,053 South American continental results, 20 Afro-Asian Club Championship results, 21 OFC Champions League results, two CAF Super Cups and 24 domestic super cups. Separate amendments correct 33 already recorded fixtures. Every source ID resolves through sources.csv or an evidence URL on the amendment.

ES, IT and FR use season start year. Club keys refer to clubs.csv. Scores are playing scores, including extra time where marked E. The regulation result is stored separately for E and P. A shoot-out never adds goals. On a two-leg tie the before and after columns express the aggregate goal difference for the home club in the listed leg. A missing first leg can leave its verified starting margin on the return match. The two 1999 Cruzeiro and River Plate matches also counted towards the Recopa and remain under that label. They enter the fit once.

Home designations use the listed home team, with explicit exceptions for neutral grounds. Host-country overrides in Samoa and Fiji give the correct sign even when the host is listed second. Same-country CAF Super Cups on neutral grounds receive zero home advantage. The two 1994 São Paulo dates with simultaneous domestic matches are retained on the strength of the club almanac. Other unverified conflicts were excluded. The 1987 Oceania semi-final remains, following the federation's account. Lae City FC and the later Lae City Dwellers are separate entities. The 14 reviewed domestic matches in 2026 move to the latter.

The sources cover selected seasons, with remaining gaps and uneven venue detail. Dates, identities and outcomes must match before amendments apply. Exact provider copies replace reviewed additions. A changed or conflicting upstream result requires review. Regenerate the ratings and the site in the same run. Never mix old ratings with new match partitions.

## Head-to-head forecast comparison

The original 97 matches are in prospective-seed.json. The two rating sources were frozen on 27/12/2026, before any of the fixtures. Both are evaluated with the NFElo probability conversion, which uses the same home term and joint contrast variance. ClubElo supplies the published rating difference. Its own forecast engine is outside this comparison. The first snapshot uses the previously published NFElo generation, before the archive changes above. New updates append the earliest available paired forecast for each eligible match to world/prospective-forecasts.json. Request the table for the NFElo cutoff. The dated ClubElo page must identify that same day in its heading. Undated redirects are rejected. No earlier lock is refreshed even when a model or a data source changes.

Include only recognised international competitions, clubs from different associations, a known venue treatment and a unique matched pair on a later calendar day than both cutoffs. The reviewed one-to-one slug list may limit coverage. A failed ClubElo download skips new locks while keeping the archive and scoring existing ones. The archive is independent of model selection. Use the paired means of log loss and three-outcome Brier score from world/prospective-results.json. Smaller is better. A rescheduled match, changed opponent or changed venue cannot automatically inherit a forecast. A match with a shoot-out or extra time requires a verified regulation result.

## Data credits

Football-Data.co.uk provides the second-tier results. The table below credits the RSSSF contributors by source reference. The other sources include the OFC, CAF, CBF, São Paulo FC, Colombia.com and the cited 2013 and 2014 Saudi final reports. ClubElo.com supplies the dated comparison ratings. Refer to sources.csv for the individual URLs.

| Source | RSSSF contributors |
| --- | --- |
| 86 | Juan Pablo Andrés, Pablo Ciullini |
| 87 | Juan Pablo Andrés, Pablo Ciullini, Julio Bovi Diogo |
| 88 | Juan Pablo Andrés, Pablo Ciullini, Julio Bovi Diogo |
| 89 | Juan Pablo Andrés, Pablo Ciullini, Julio Bovi Diogo |
| 90 | Juan Pablo Andrés, Pablo Ciullini, Julio Bovi Diogo |
| 91 | Miguel Alvim Gonzalez, Juan Pablo Andrés, Pablo Ciullini, Mikael Jönsson |
| 92 | Miguel Alvim Gonzalez, Juan Pablo Andrés, Pablo Ciullini |
| 93 | Miguel Alvim Gonzalez, Juan Pablo Andrés |
| 94 | Juan Pablo Andrés, Frank Ballesteros, Francisco Fernández |
| 95 | Frank Ballesteros, Juan Pablo Andrés |
| 96 | Juan Pablo Andrés, Frank Ballesteros |
| 97 | Juan Pablo Andrés, Frank Ballesteros |
| 98 | Juan Pablo Andrés, Anthony Zea, Miguel Alvim Gonzalez |
| 99 | Miguel Alvim Gonzalez, Juan Pablo Andrés |
| 100 | Juan Pablo Andrés, Anthony Zea, Miguel Alvim Gonzalez |
| 101 | Juan Pablo Andrés |
| 102 | Miguel Alvim Gonzalez, Francisco Fernández, Martín Tabeira, Juan Pablo Andrés |
| 103 | Pablo Ciullini |
| 104 | Pablo Ciullini |
| 105 | Julio Bovi Diogo, Pablo Ciullini |
| 106 | Julio Bovi Diogo, Pablo Ciullini |
| 107 | Pablo Ciullini |
| 108 | Juan Pablo Andrés, Pablo Ciullini |
| 109 | Pablo Ciullini |
| 110 | Josef Bobrowsky |
| 111 | Josef Bobrowsky |
| 112 | Pablo Ciullini |
| 113 | Pablo Ciullini |
| 114 | Patrick Reimnitz, Miguel Alvim Gonzalez, Santiago Cruz |
| 115 | Karel Stokkermans |
| 116 | Karel Stokkermans |
| 117 | Karel Stokkermans |
| 118 | Karel Stokkermans |
| 119 | Karel Stokkermans |
| 120 | Karel Stokkermans |
| 121 | Karel Stokkermans |
| 122 | Karel Stokkermans |
| 123 | Karel Stokkermans |
| 125 | Atsushi Fujioka and Ian King |
| 128 | Stephen Halchuk and Karel Stokkermans |
| 130 | Andrew Howe, Andre Zlotkowski |
| 131 | Hans Schöggl, Karel Stokkermans, Eli Victorio |
| 133 | Karel Stokkermans |
