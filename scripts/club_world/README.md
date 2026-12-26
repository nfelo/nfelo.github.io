# NFElo club ratings

This release connects the reviewed club model to the site's existing results and fixtures updater. The normal rankings page, club profiles, records page, fixtures and match calculator all use the revised outputs. The national-team build continues to use its own model.

## Install

Save `install-nfelo-clubs.sh` in Downloads. In Termux, run this command from any folder.

```sh
bash "$HOME/storage/shared/Download/install-nfelo-clubs.sh" --activate
```

Activation uses the current NFElo checkout or finds one at `~/nfelo.github.io`. If needed, it creates a shallow checkout there and downloads the directories needed for installation. If another directory or file has that name, it uses `~/.local/share/nfelo-clubs/nfelo.github.io`. To select a checkout elsewhere, pass `--repo /path/to/checkout`. The earlier `--repo . --activate` command also works from Termux home.

On a computer, use the path where you saved the script. On Windows, Python 3 can execute the file directly. Installation uses the Python standard library. Activation requires Git, an authenticated GitHub CLI and permission to update the repository and its Actions variable. It commits the release files on main, pushes to origin, enables the existing club schedule and starts its first run.

For a local installation, omit `--activate`. To inspect the release with no checkout or numerical dependencies, use `bash ./install-nfelo-clubs.sh --preview ./club-preview` and open `club-preview/Club_Rankings.html`.

## Operation

The existing Update club ratings workflow refreshes its match sources first. The revised step verifies source partitions, reapplies documented historical corrections and refits when the match or club input changes. A fixture-only update refreshes forecasts from the last successful fit. A failed stage leaves the last published site available. The release includes a verified snapshot for its initial source generation. Later fits run in GitHub Actions on Ubuntu with Python 3.12, SuiteSparse and the versions in `requirements.txt`.

The historical reconstruction uses the largest connected match network. All incoming scores and their stable club identifiers pass through the reviewed ledger. The ledger reports exclusions, unresolved fixtures and the number of reconstructed matches. A corrected or withdrawn source match is reevaluated on the next run. Changes that conflict with an established identity or regulation-time correction are held. Previously separated mixed-identity histories keep their own labels.

The public status and complete output are under `public/clubs/world/`. `Club_Rankings.html` works offline and contains both searchable tables, the current match calculator and the score comparison. `current-rankings.csv` and `historical-peaks.csv` hold the underlying lists. `ledger-report.json` lists held matches. `calibration-matches.csv` records the out-of-sample tournament probabilities. `generation.json` identifies the match snapshot and fitted model. The six previously issued December probabilities and their regional counterparts cover three possible tournament stages. The updater scores the pairing that actually occurs once it receives a verified regulation result.

From a Linux development checkout with the dependencies installed, run the existing source refresh and then the model. The optional staging path builds a separate copy of the club section.

```sh
python scripts/v10/run_update.py --repo .
python scripts/club_world/update.py --repo . --stage ./club-preview-site
```

## Interpretation

Current ratings use six data-estimated confederation adjustments. Within-confederation differences use the underlying club model. A positive estimate for a region can reflect international results that exceeded its old forecast. No named club receives an assigned rank. Current strength is centered on the ten leading active clubs. Forecast uncertainty uses joint club draws and the full covariance of the confederation adjustment.

Historical peaks compare clubs and their top-ten benchmark within the same dated match network. The preceding 730 days must link them even after removing any one opponent pairing, and the group must include two interregional tournament pairings involving four different clubs. Select the largest group that stays connected after removing any one opponent pairing. Skip the date if that group lacks the two required interregional pairings. The peak CSV includes each club’s direct international match and opponent counts in that window. The complete historical table, records, current ranks and match probabilities have distinct date labels. Archived match forecasts, nation indices and year-opening charts retain the dated model in which they were issued. International evidence varies by confederation. The validation report gives observed and expected points for each one and includes event-level uncertainty.

## Removing the installation

For a local uncommitted install, restore the club workflow from Git and remove the installed scripts directory after reviewing its contents. For an activated installation, revert the installation commit and the corresponding generated club-site commit through the repository's normal Git workflow.
