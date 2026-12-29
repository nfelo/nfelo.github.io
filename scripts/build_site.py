#!/usr/bin/env python3
"""Replay the published model and write compact static JSON for GitHub Pages."""

from __future__ import annotations

import argparse
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from html import unescape
import hashlib
import json
from pathlib import Path
import shutil
import re
import unicodedata
from typing import Any

from model import (
    CONFIDENCE_Z,
    calibration_scale,
    home_advantage,
    logistic10,
    model_day,
    projected_variance,
    run_replay,
    three_way_probabilities,
)
from forecast_layer import forecast_from_snapshot
from club_match_pages import publish_match_pages
from club_world.profile_data import publish_club_profiles
from tournament_odds import (
    infer_universal_manifest,
    load_configuration as load_tournament_configuration,
    validate_manifest,
    write_json_if_changed as write_tournament_json_if_changed,
)
from tournament_simulation import compute_title_chances
from tournament_classification import (
    load_registry,
    read_evidence,
    runtime_is_friendly,
    validate_registry,
)


def ensure_club_history_revisions(data: Path) -> None:
    import subprocess
    import sys

    generation = data.parent / "world/generation.json"
    if not generation.is_file():
        return
    published = json.loads(generation.read_bytes())
    from club_world.history_revisions import release_key
    release = release_key(published)
    directory = data / "matches/reviewed"
    index = directory / "index.json"
    if index.is_file():
        cached = json.loads(index.read_bytes())
        if cached.get("format") == 2 and cached.get("release") == release:
            parts = {p["file"] for years in cached["clubs"].values() for p in years.values()}
            if all((directory / p.split("?")[0]).is_file() for p in parts):
                return
    # Deployments can also start from a previous-format club export.
    repo = Path(__file__).resolve().parents[1]
    subprocess.run([sys.executable, str(repo / "scripts/club_world/update.py"),
                    "--repo", str(repo), "--republish-profiles", str(data.parent)], check=True)


def validate_prebuilt_club_site(output: Path) -> dict[str, Any]:
    """Validate the separately generated club archive without replaying it.

    National source refreshes run several times per day.  The much larger club
    replay is intentionally an independent installation/update operation, so a
    routine national refresh can neither time it out nor partially replace it.
    """
    root = output / "clubs"
    required = [
        root / "index.html",
        root / "clubs.css",
        root / "clubs.js",
        root / "data" / "meta.json",
        root / "data" / "bootstrap.json",
        root / "data" / "clubs.json",
    ]
    missing = [str(path) for path in required if not path.is_file()]
    if missing:
        raise FileNotFoundError("Prebuilt club installation is incomplete: " + ", ".join(missing))
    meta = json.loads((root / "data" / "meta.json").read_text(encoding="utf-8"))
    if not meta.get("matches") or not meta.get("rated_clubs"):
        raise ValueError("Prebuilt club metadata is empty or invalid")
    shell = (root / "index.html").read_text(encoding="utf-8")
    script = (root / "clubs.js").read_text(encoding="utf-8")
    club_css = (root / "clubs.css").read_text(encoding="utf-8")
    if "../assets/styles.css" not in shell or "useGrouping: false" not in script:
        raise ValueError("Prebuilt club UI does not satisfy the NFELO visual contract")
    if re.search(r"clubs\.js\?v=[^\"']+\?fallback", shell):
        raise ValueError("Prebuilt club fallback URL is malformed")

    def anchor_labels(document: str, pattern: str) -> list[str]:
        match = re.search(pattern, document, flags=re.DOTALL)
        if not match:
            return []
        return [
            unescape(re.sub(r"<[^>]+>", "", label)).strip()
            for label in re.findall(r"<a\b[^>]*>(.*?)</a>", match.group(0), flags=re.DOTALL)
        ]

    club_nav = anchor_labels(shell, r'<nav\s+id="site-nav"[^>]*>.*?</nav>')
    club_footer = anchor_labels(shell, r'<nav\s+class="footer-links"[^>]*>.*?</nav>')
    expected_nav = [
        "Rankings", "Nations", "History", "Tournaments", "Matches", "Records",
        "Compare", "Upcoming matches", "Match calculator", "Methodology", "FAQ", "About",
    ]
    expected_footer = [
        "Rankings", "Nations", "Upcoming matches", "Predict", "History", "Tournaments",
        "Matches", "Compare", "Records", "Methodology", "FAQ", "About", "GitHub",
    ]
    if club_nav != expected_nav or club_footer != expected_footer:
        raise ValueError("Prebuilt club navigation no longer mirrors the national site")
    required_components = {
        "ranking-desktop", "ranking-cards", "team-hero", "forecast",
        "faq-page", "methodology-page", "about-page", "club-context",
    }
    if any(component not in script for component in required_components):
        raise ValueError("Prebuilt club pages no longer use the national NFELO components")
    forbidden_overrides = (".site-header", ".site-footer", ".site-nav", ".page-heading", ".toolbar")
    if any(selector in club_css for selector in forbidden_overrides):
        raise ValueError("Club-only CSS must not override the shared NFELO page shell")

    national_shell_path = output / "index.html"
    if national_shell_path.is_file():
        national_shell = national_shell_path.read_text(encoding="utf-8")
        national_nav = anchor_labels(national_shell, r'<nav\s+id="site-nav"[^>]*>.*?</nav>')
        national_footer = anchor_labels(national_shell, r'<nav\s+class="footer-links"[^>]*>.*?</nav>')
        if len(national_nav) < 2 or national_nav[1] != "Clubs":
            raise ValueError("National navigation must expose Clubs in the reciprocal slot")
        if len(national_footer) < 2 or national_footer[1] != "Clubs":
            raise ValueError("National footer must expose Clubs in the reciprocal slot")
        if national_nav[:1] + national_nav[2:] != club_nav[:1] + club_nav[2:]:
            raise ValueError("National and club navigation structures have drifted apart")
        if national_footer[:1] + national_footer[2:] != club_footer[:1] + club_footer[2:]:
            raise ValueError("National and club footer structures have drifted apart")
    return meta


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, default=Path("source"))
    parser.add_argument("--config", type=Path, default=Path("config"))
    parser.add_argument("--output", type=Path, default=Path("public"))
    return parser.parse_args()


def compact(value: Any) -> Any:
    if isinstance(value, float):
        return round(value, 8)
    if isinstance(value, dict):
        return {key: compact(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [compact(item) for item in value]
    return value

PUBLIC_TEAM_NAME_REPLACEMENTS = {
    "USSR": "Soviet Union",
}

MANUAL_TEAM_ALIAS_GROUPS: tuple[tuple[str, ...], ...] = (
    (
        "Russia",
        "Soviet Union",
        "USSR",
        "Russian Empire",
    ),
    (
        "Germany",
        "West Germany",
        "East Germany",
        "German Empire",
    ),
    ("Eswatini", "Swaziland"),
    (
        "Czechia",
        "Czech Republic",
        "Czechoslovakia",
    ),
    (
        "Serbia",
        "Yugoslavia",
        "Serbia and Montenegro",
    ),
    (
        "North Macedonia",
        "Macedonia",
        "FYR Macedonia",
    ),
    ("Myanmar", "Burma"),
    ("Cabo Verde", "Cape Verde"),
    ("Timor-Leste", "East Timor"),
    ("Türkiye", "Turkey"),
    (
        "DR Congo",
        "Zaire",
        "Congo DR",
        "Democratic Republic of the Congo",
    ),
    (
        "Ivory Coast",
        "Côte d'Ivoire",
        "Cote d'Ivoire",
    ),
    (
        "United States",
        "USA",
        "United States of America",
    ),
    (
        "South Korea",
        "Korea Republic",
        "Republic of Korea",
    ),
    (
        "North Korea",
        "Korea DPR",
        "DPR Korea",
    ),
    ("Chinese Taipei", "Taiwan"),
    ("Hong Kong", "Hong Kong, China"),
    ("Macau", "Macao"),
    ("Palestine", "Palestinian Territories"),
)



MANDATORY_LINEAGE_COMPLETIONS: tuple[tuple[str, ...], ...] = (
    (
        "Serbia",
        "Serbia and Montenegro",
        "Yugoslavia",
    ),
)


def public_team_name(value: Any) -> Any:
    if isinstance(value, str):
        return PUBLIC_TEAM_NAME_REPLACEMENTS.get(value, value)
    return value


def normalise_public_team_names(value: Any) -> Any:
    if isinstance(value, dict):
        for key, item in list(value.items()):
            value[key] = normalise_public_team_names(item)
        return value
    if isinstance(value, list):
        for index, item in enumerate(value):
            value[index] = normalise_public_team_names(item)
        return value
    if isinstance(value, tuple):
        return tuple(
            normalise_public_team_names(item)
            for item in value
        )
    return public_team_name(value)


SOVIET_PUBLIC_START = "1922-12-30"
SOVIET_PUBLIC_END = "1991-12-26"

MODEL_VERIFICATION_MATCH_KEYS = (
    "id",
    "date",
    "year",
    "a",
    "b",
    "sa",
    "sb",
    "tc",
    "level",
    "friendly",
    "class",
    "home",
    "p",
    "expected",
    "pre_a",
    "pre_b",
    "post_a",
    "post_b",
    "impact_a",
    "impact_b",
    "combined",
)


def model_verification_fingerprint(output: Any) -> str:
    # Hash model/source facts that public-label edits may not alter.
    payload = {
        "source_sha256": output.summary["meta"]["source_sha256"],
        "state": output.state,
        "matches": [
            {
                key: row.get(key)
                for key in MODEL_VERIFICATION_MATCH_KEYS
            }
            for row in output.matches
        ],
    }
    serialised = json.dumps(
        compact(payload),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(
        serialised.encode("utf-8")
    ).hexdigest()


def historical_public_team_name(
    code: str | None,
    value: Any,
    day: str,
) -> Any:
    # Correct only public labels; never touch model/source identity.
    name = public_team_name(value)
    if (
        isinstance(name, str)
        and SOVIET_PUBLIC_START <= str(day) <= SOVIET_PUBLIC_END
        and name in {"Russia", "Soviet Union"}
        and code in {None, "RU"}
    ):
        return "Soviet Union"
    return name


def normalise_historical_public_names(output: Any) -> None:
    # Make Soviet-era public labels date-correct after replay.
    matches_by_id: dict[int, dict[str, Any]] = {}

    for match in output.matches:
        day = str(match["date"])
        match["an"] = historical_public_team_name(
            str(match["a"]),
            match.get("an"),
            day,
        )
        match["bn"] = historical_public_team_name(
            str(match["b"]),
            match.get("bn"),
            day,
        )
        matches_by_id[int(match["id"])] = match

    for code, page in output.team_pages.items():
        for point in page.get("history", []):
            day = str(point["date"])
            match = matches_by_id.get(int(point["id"]))
            if match is not None:
                if code == match["a"]:
                    point["historical_name"] = match["an"]
                    point["opponent"] = match["bn"]
                elif code == match["b"]:
                    point["historical_name"] = match["bn"]
                    point["opponent"] = match["an"]
            else:
                point["historical_name"] = (
                    historical_public_team_name(
                        code,
                        point.get("historical_name"),
                        day,
                    )
                )
                point["opponent"] = (
                    historical_public_team_name(
                        None,
                        point.get("opponent"),
                        day,
                    )
                )

        for row in page.get("matches", []):
            match = matches_by_id.get(int(row["id"]))
            if match is None:
                day = str(row["date"])
                row["team_name"] = historical_public_team_name(
                    code,
                    row.get("team_name"),
                    day,
                )
                row["opponent"] = historical_public_team_name(
                    row.get("opponent_code"),
                    row.get("opponent"),
                    day,
                )
                continue
            if code == match["a"]:
                row["team_name"] = match["an"]
                row["opponent"] = match["bn"]
            elif code == match["b"]:
                row["team_name"] = match["bn"]
                row["opponent"] = match["an"]

    for peak in output.summary.get("peaks", []):
        day = str(peak["date"])
        peak["historical_name"] = historical_public_team_name(
            str(peak["code"]),
            peak.get("historical_name"),
            day,
        )
        peak["opponent"] = historical_public_team_name(
            None,
            peak.get("opponent"),
            day,
        )

    for collection in ("top_matches", "upsets"):
        for row in output.summary.get(collection, []):
            day = str(row["date"])
            row["team1"] = historical_public_team_name(
                str(row["code1"]),
                row.get("team1"),
                day,
            )
            row["team2"] = historical_public_team_name(
                str(row["code2"]),
                row.get("team2"),
                day,
            )
            if "winner" in row:
                row["winner"] = historical_public_team_name(
                    None,
                    row.get("winner"),
                    day,
                )
            if "loser" in row:
                row["loser"] = historical_public_team_name(
                    None,
                    row.get("loser"),
                    day,
                )


def attach_lineage_names(output: Any) -> None:
    # Attach only names genuinely used by each canonical lineage.
    names: dict[str, set[str]] = {}
    for match in output.matches:
        for code_key, name_key in (
            ("a", "an"),
            ("b", "bn"),
        ):
            code = str(match.get(code_key, ""))
            name = str(match.get(name_key, "")).strip()
            if code and name:
                names.setdefault(code, set()).add(name)

    current_names = {
        team["code"]: str(team["nation"])
        for team in output.summary.get("teams", [])
    }
    for code, name in current_names.items():
        names.setdefault(code, set()).add(name)

    for group in MANDATORY_LINEAGE_COMPLETIONS:
        public_group = {
            str(public_team_name(value)).strip()
            for value in group
            if str(public_team_name(value)).strip()
        }
        folded_group = {
            value.casefold() for value in public_group
        }
        matching_codes = [
            code
            for code, values in names.items()
            if {
                value.casefold() for value in values
            } & folded_group
        ]
        for code in matching_codes:
            names[code].update(public_group)

    lineage_rows = {
        code: sorted(
            values,
            key=lambda value: value.casefold(),
        )
        for code, values in names.items()
    }
    for collection in ("teams", "current"):
        for team in output.summary.get(collection, []):
            team["lineage_names"] = lineage_rows.get(
                team["code"],
                [team["nation"]],
            )

def attach_team_aliases(
    output: Any,
    source: Path,
) -> None:
    aliases: dict[str, set[str]] = {}
    for match in output.matches:
        for code_key, name_key in (
            ("a", "an"),
            ("b", "bn"),
        ):
            code = str(match.get(code_key, ""))
            name = str(
                public_team_name(match.get(name_key, ""))
            ).strip()
            if code and name:
                aliases.setdefault(code, set()).add(name)

    source_names = source / "en.teams.tsv"
    if source_names.exists():
        for line in source_names.read_text(
            encoding="utf-8",
        ).splitlines():
            fields = [
                field.strip()
                for field in line.split("\t")
                if field.strip()
            ]
            if len(fields) < 2:
                continue
            code, *names = fields
            if code.endswith("_loc"):
                continue
            aliases.setdefault(code, set()).update(
                public_team_name(name)
                for name in names
            )

    current_names = {
        team["code"]: public_team_name(team["nation"])
        for team in output.summary["teams"]
    }
    for code, name in current_names.items():
        aliases.setdefault(code, set()).add(str(name))

    folded_by_code = {
        code: {
            str(value).casefold()
            for value in values
        }
        for code, values in aliases.items()
    }
    for group in MANUAL_TEAM_ALIAS_GROUPS:
        folded_group = {
            value.casefold() for value in group
        }
        matching_codes = [
            code
            for code, values in folded_by_code.items()
            if values & folded_group
        ]
        for code in matching_codes:
            aliases[code].update(group)

    alias_rows = {
        code: sorted(
            {
                str(alias).strip()
                for alias in values
                if str(alias).strip()
            },
            key=lambda alias: alias.casefold(),
        )
        for code, values in aliases.items()
    }

    for collection_name in ("teams", "current"):
        for team in output.summary.get(
            collection_name,
            [],
        ):
            code = team["code"]
            team["nation"] = public_team_name(
                team["nation"]
            )
            team["aliases"] = alias_rows.get(
                code,
                [team["nation"]],
            )



MAJOR_TOURNAMENT_FAMILIES = {
    "FIFA World Cup",
    "UEFA European Championship",
    "Copa América",
    "Africa Cup of Nations",
    "AFC Asian Cup",
    "CONCACAF Gold Cup",
    "OFC Nations Cup",
}


def annotate_ongoing_tournament_editions(
    catalog_path: Path,
    fixtures_payload: dict[str, Any],
) -> None:
    if not catalog_path.exists():
        raise RuntimeError(
            "Tournament catalog is missing before ongoing annotation."
        )

    catalog = json.loads(
        catalog_path.read_text(encoding="utf-8")
    )
    future_by_family: dict[str, list[date]] = {}

    for fixture in fixtures_payload.get("fixtures", []):
        identity = tournament_identity(
            str(fixture.get("tournament_code", "")),
            str(fixture.get("tournament_name", "")),
            1,
            bool(fixture.get("friendly", False)),
        )
        if identity is None:
            continue
        _, family_name = identity
        if family_name not in MAJOR_TOURNAMENT_FAMILIES:
            continue
        try:
            fixture_day = date.fromisoformat(
                str(fixture.get("date", ""))
            )
        except ValueError:
            continue
        future_by_family.setdefault(
            family_name,
            [],
        ).append(fixture_day)

    for family in catalog.get("families", []):
        editions = family.get("editions", [])
        for edition in editions:
            edition.pop("ongoing", None)
            edition.pop("scheduled_through", None)
        if (
            family.get("name") not in MAJOR_TOURNAMENT_FAMILIES
            or not editions
        ):
            continue

        latest = max(
            editions,
            key=lambda edition: (
                str(edition.get("after", "")),
                str(edition.get("start", "")),
            ),
        )
        try:
            latest_end = date.fromisoformat(
                str(latest["end"])
            )
        except (KeyError, ValueError):
            continue

        scheduled = sorted(
            fixture_day
            for fixture_day in future_by_family.get(
                str(family["name"]),
                [],
            )
            if (
                fixture_day >= latest_end
                and (fixture_day - latest_end).days <= 45
            )
        )
        if scheduled:
            latest["ongoing"] = True
            latest["scheduled_through"] = (
                scheduled[-1].isoformat()
            )

    write_json(catalog_path, catalog)


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(compact(value), ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def version_browser_assets(output: Path) -> None:
    index = output / "index.html"
    html = index.read_text(encoding="utf-8")
    for asset in (
        "assets/critical.css",
        "assets/styles.css",
        "assets/app.js",
    ):
        revision = sha256(output / asset)[:12]
        html = re.sub(
            rf'{re.escape(asset)}(?:\?v=[^"\']*)?',
            f"{asset}?v={revision}",
            html,
        )
    index.write_text(html, encoding="utf-8")


def write_route_entries(output: Path, summary: dict[str, Any]) -> None:
    template = (output / "index.html").read_text(encoding="utf-8")
    root = "https://nfelo.github.io/"
    routes = {
        "rankings": ("Rankings", "Current international football rankings from the Network Football Elo model."),
        "history": ("Historical rankings", "Reconstruct international football rankings on any historical matchday."),
        "tournaments": ("Tournament rankings", "Compare participant rankings immediately before and after international tournaments."),
        "matches": ("Matches", "Search international football results and pre-match forecasts from 1872 onward."),
        "fixtures": ("Upcoming matches", "Upcoming senior internationals with current ratings and match probabilities."),
        "records": ("Records", "Team peaks, number-one records, highest-rated matches, largest upsets and tournament rating gains."),
        "compare": ("Compare teams", "Compare up to ten current or historical national teams, then inspect any selected head-to-head pairing."),
        "predict": ("Predict a match", "Compare two national teams and calculate win, draw and loss probabilities."),
        "methodology": ("Methodology", "Detailed, reproducible methodology for the Network Football Elo model."),
        "faq": ("Frequently asked questions", "Clear answers about Network Football Elo ratings, forecasts, data and methodology."),
        "about": ("About", "Data sources, update schedule and limitations of Network Football Elo."),
    }
    entries: list[tuple[str, str, str]] = [
        (path, title, description) for path, (title, description) in routes.items()
    ]
    entries.extend(
        (f"team/{team['code']}", team["nation"], f"{team['nation']} ratings, results and historical record.")
        for team in summary["teams"]
    )
    # The club application owns its own client-side subroutes, but its root is
    # a first-class public entry point and must remain discoverable alongside
    # the generated national-team routes.
    urls = [root, f"{root}clubs/"]
    for path, title, description in entries:
        canonical = f"{root}{path}/"
        html = template
        html = re.sub(r"<title>.*?</title>", f"<title>{title} &middot; Network Football Elo</title>", html)
        html = re.sub(r'(<meta name="description" content=")[^"]*', rf"\g<1>{description}", html)
        html = re.sub(r'(<link rel="canonical" href=")[^"]*', rf"\g<1>{canonical}", html)
        html = re.sub(r'(<meta property="og:title" content=")[^"]*', rf"\g<1>{title} &middot; Network Football Elo", html)
        html = re.sub(r'(<meta property="og:description" content=")[^"]*', rf"\g<1>{description}", html)
        html = re.sub(r'(<meta property="og:url" content=")[^"]*', rf"\g<1>{canonical}", html)
        html = re.sub(r'(<meta name="twitter:title" content=")[^"]*', rf"\g<1>{title} &middot; Network Football Elo", html)
        html = re.sub(r'(<meta name="twitter:description" content=")[^"]*', rf"\g<1>{description}", html)
        target = output / path / "index.html"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(html, encoding="utf-8")
        urls.append(canonical)
    (output / "sitemap.xml").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        + "".join(f"  <url><loc>{url}</loc></url>\n" for url in urls)
        + "</urlset>\n",
        encoding="utf-8",
    )


def build_fixtures(
    source: Path,
    config: Path,
    output: Any,
) -> dict[str, Any]:
    path = source / "upcoming_fixtures.json"
    if not path.exists():
        return {"checked_at": None, "source": None, "fixtures": []}
    payload = json.loads(path.read_text(encoding="utf-8"))
    registry = load_registry(config / "tournament_classification.json")
    validate_registry(registry)
    evidence_path = config / "tournament_evidence.json"
    evidence = read_evidence(evidence_path if evidence_path.exists() else None)
    state = output.state
    index = {code: position for position, code in enumerate(state["codes"])}
    count = len(state["codes"])
    covariance = state["covariance"]
    venue_state = state["venue_effects"]

    def projected_venue_mean(position: int, forecast_day: int) -> float:
        previous = int(venue_state["last_day"][position])
        elapsed = (
            0.0
            if previous < 0
            else max(0.0, (forecast_day - previous) / 400.0)
        )
        retention = 0.5 ** (
            elapsed / float(venue_state["half_life_years"])
        )
        return float(venue_state["means"][position]) * retention
    current = {team["code"]: team for team in output.summary["teams"]}
    fixtures = []
    results_through = str(output.summary["meta"]["results_through"])
    for fixture in payload.get("fixtures", []):
        # A feed can continue advertising a fixture after the completed result
        # has entered another source. Results always take precedence.
        if str(fixture.get("date", "")) <= results_through:
            continue
        first = fixture.get("team1_code")
        second = fixture.get("team2_code")
        if first not in index or second not in index:
            continue
        i, j = index[first], index[second]
        year = int(str(fixture["date"])[:4])
        forecast_day = model_day(str(fixture["date"]))
        scale = calibration_scale(year)
        difference = scale * (float(state["means"][i]) - float(state["means"][j]))
        home_sign = int(fixture.get("home_sign", 0))
        global_home = home_advantage(year) * home_sign
        country_home = 0.0
        if home_sign:
            country_home = home_sign * (
                float(venue_state["home_share"])
                * projected_venue_mean(i, forecast_day)
                + float(venue_state["away_share"])
                * projected_venue_mean(j, forecast_day)
            )
        difference += global_home + country_home
        first_variance = projected_variance(
            covariance[i * count + i],
            int(state["last_day"][i]),
            forecast_day,
        )
        second_variance = projected_variance(
            covariance[j * count + j],
            int(state["last_day"][j]),
            forecast_day,
        )
        variance = max(
            0.0,
            float(
                first_variance
                + second_variance
                - 2.0 * covariance[i * count + j]
            ),
        )
        tournament_code = str(fixture.get("tournament_code", ""))
        friendly = runtime_is_friendly(
            tournament_code,
            str(fixture["date"]),
            registry,
            aliases=(str(fixture.get("tournament_name", "")),),
            level=1,
            evidence=evidence.get(tournament_code),
        )
        network_probabilities = three_way_probabilities(
            difference,
            variance,
            year,
            friendly=friendly,
        )
        probabilities = forecast_from_snapshot(
            snapshot=state["forecast_layer"],
            first=i,
            second=j,
            day=forecast_day,
            expected_score=float(logistic10(difference)),
            nfelo_probabilities=network_probabilities,
            friendly=friendly,
        )
        first_team = current[first]
        second_team = current[second]
        reference_indices = [
            position
            for position, code in enumerate(state["codes"])
            if (
                int(current[code]["matches"]) >= 30
                and year - int(current[code]["last_year"]) <= 8
            )
        ]
        elite_indices = sorted(
            reference_indices,
            key=lambda position: float(state["means"][position]),
            reverse=True,
        )[:10]
        if len(elite_indices) < 2:
            continue
        fixture_baseline = sum(
            float(state["means"][position])
            for position in elite_indices
        ) / len(elite_indices)
        first_mean = (
            2000.0
            + float(first_team["reliability"])
            * (
                float(state["means"][i])
                - fixture_baseline
            )
        )
        second_mean = (
            2000.0
            + float(second_team["reliability"])
            * (
                float(state["means"][j])
                - fixture_baseline
            )
        )
        first_rating = (
            first_mean
            - CONFIDENCE_Z * first_variance**0.5
        )
        second_rating = (
            second_mean
            - CONFIDENCE_Z * second_variance**0.5
        )
        pair_variance = max(
            0.0,
            first_variance
            + second_variance
            + 2.0 * float(covariance[i * count + j]),
        )
        combined_mean = (
            first_mean
            + second_mean
        )
        combined_se = pair_variance**0.5
        fixtures.append(
            {
                **fixture,
                "friendly": friendly,
                "class": "friendly" if friendly else "competitive",
                "team1_name": first_team["nation"],
                "team2_name": second_team["nation"],
                "rating1": first_rating,
                "rating2": second_rating,
                "combined_mean": combined_mean,
                "combined_se": combined_se,
                "combined_rating": (
                    combined_mean
                    - CONFIDENCE_Z * combined_se
                ),
                "global_home_adjustment": global_home,
                "country_home_adjustment": country_home,
                "total_home_adjustment": global_home + country_home,
                "probabilities": probabilities.tolist(),
            }
        )
    return {
        "checked_at": payload.get("checked_at"),
        "source": payload.get("source"),
        "fixtures": fixtures,
    }


def homepage_fixtures(
    fixtures: list[dict[str, Any]],
    limit: int = 5,
) -> list[dict[str, Any]]:
    """Select dated homepage fixtures, strongest first within each day."""

    known_dates = [
        fixture
        for fixture in fixtures
        if (
            fixture.get("date_precision", "day") == "day"
            and complete_public_date(str(fixture.get("date", "")))
            is not None
        )
    ]

    def order(fixture: dict[str, Any]) -> tuple[Any, ...]:
        try:
            combined = float(fixture.get("combined_rating", float("-inf")))
        except (TypeError, ValueError):
            combined = float("-inf")
        return (
            str(fixture["date"]),
            -combined,
            str(fixture.get("team1_name", "")),
            str(fixture.get("team2_name", "")),
            str(fixture.get("tournament_name", "")),
        )

    return sorted(known_dates, key=order)[:limit]


def update_prospective_ledger(
    source: Path,
    fixture_payload: dict[str, Any],
    summary: dict[str, Any],
    state: dict[str, Any],
    generated_at: str,
) -> None:
    """Append the first published forecast for each fixture and model version."""
    path = source / "prospective_forecasts.jsonl"
    existing: set[tuple[str, str]] = set()
    if path.exists():
        for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
                existing.add((str(row["fixture_key"]), str(row["model_version"])))
            except (KeyError, TypeError, ValueError, json.JSONDecodeError) as error:
                raise ValueError(
                    f"Invalid prospective forecast ledger row {line_number}"
                ) from error
    model_version = str(summary["meta"]["methodology_version"])
    state_sha256 = hashlib.sha256(
        json.dumps(
            compact(state),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()
    additions: list[str] = []
    for fixture in fixture_payload.get("fixtures", []):
        fixture_key = "|".join(str(fixture.get(key, "")) for key in (
            "date", "team1_code", "team2_code", "tournament_code", "home_sign",
        ))
        identity = (fixture_key, model_version)
        if identity in existing:
            continue
        existing.add(identity)
        additions.append(json.dumps({
            "fixture_key": fixture_key,
            "model_version": model_version,
            "published_at": generated_at,
            "results_through": summary["meta"]["results_through"],
            "source_sha256": summary["meta"]["source_sha256"],
            "state_sha256": state_sha256,
            "date": fixture.get("date"),
            "team1_code": fixture.get("team1_code"),
            "team2_code": fixture.get("team2_code"),
            "team1_name": fixture.get("team1_name"),
            "team2_name": fixture.get("team2_name"),
            "tournament_code": fixture.get("tournament_code"),
            "tournament_name": fixture.get("tournament_name"),
            "home_sign": fixture.get("home_sign"),
            "rating1": fixture.get("rating1"),
            "rating2": fixture.get("rating2"),
            "probabilities": fixture.get("probabilities"),
        }, ensure_ascii=False, separators=(",", ":")))
    if additions:
        path.parent.mkdir(parents=True, exist_ok=True)
        needs_separator = (
            path.exists()
            and path.stat().st_size > 0
            and not path.read_bytes().endswith(b"\n")
        )
        with path.open("a", encoding="utf-8") as handle:
            if needs_separator:
                handle.write("\n")
            handle.write("\n".join(additions))
            handle.write("\n")


def global_public_ranking(
    output: Any,
    as_of_date: str,
    *,
    before_date: bool = False,
) -> list[dict[str, Any]]:
    """Reconstruct the public table from one global network snapshot."""
    comparator = (
        (lambda value: value < as_of_date)
        if before_date
        else (lambda value: value <= as_of_date)
    )
    snapshot = None
    for candidate in output.ranking_snapshots:
        if comparator(candidate.date):
            snapshot = candidate
        elif candidate.date > as_of_date:
            break
    if snapshot is None:
        return []

    metadata: dict[str, dict[str, Any]] = {}
    for code, page in output.team_pages.items():
        for point in page["history"]:
            if comparator(point["date"]):
                metadata[code] = point
            elif point["date"] > as_of_date:
                break

    codes = output.state["codes"]
    selected_year = int(as_of_date[:4])
    selected_day = model_day(as_of_date)
    ranked: list[dict[str, Any]] = []
    for index_value, latent_mean, variance in zip(
        snapshot.indices,
        snapshot.means,
        snapshot.variances,
    ):
        code = codes[int(index_value)]
        point = metadata.get(code)
        if point is None:
            continue
        if selected_year - int(point["date"][:4]) > 4:
            continue
        reliability = float(point["reliability"])
        public_mean = (
            2000.0
            + reliability
            * (float(latent_mean) - float(snapshot.baseline))
        )
        projected = projected_variance(
            float(variance),
            model_day(str(point["date"])),
            selected_day,
        )
        standard_error = projected**0.5
        ranked.append({
            **point,
            "code": code,
            "nation": point["historical_name"],
            "rating": (
                public_mean
                - CONFIDENCE_Z * standard_error
            ),
            "mean": public_mean,
            "se": standard_error,
            "latent": 1500.0 + float(latent_mean),
            "rating_date": as_of_date,
            "snapshot_date": snapshot.date,
        })

    ranked.sort(
        key=lambda team: (
            -float(team["rating"]),
            team["nation"],
        )
    )
    for rank, team in enumerate(ranked, start=1):
        team["rank"] = rank
    return ranked


def build_ranking_movements(output: Any) -> None:
    """Attach calendar-year movement from globally consistent rankings."""
    rankings_day = date.fromisoformat(
        output.summary["meta"]["rankings_as_of"]
    )
    try:
        comparison_day = rankings_day.replace(year=rankings_day.year - 1)
    except ValueError:
        comparison_day = rankings_day.replace(
            year=rankings_day.year - 1, month=2, day=28
        )
    past = {
        team["code"]: team
        for team in global_public_ranking(
            output,
            comparison_day.isoformat(),
        )
    }

    past_ranks = {
        code: rank
        for rank, (code, _) in enumerate(
            sorted(
                past.items(),
                key=lambda item: (-item[1]["rating"], item[0]),
            ),
            start=1,
        )
    }
    current_ranks = {
        team["code"]: team["rank"] for team in output.summary["current"]
    }
    for team in output.summary["teams"]:
        point = past.get(team["code"])
        team["movement_date_12m"] = comparison_day.isoformat()
        team["rating_12m"] = None if point is None else point["rating"]
        team["rating_change_12m"] = (
            None if point is None else team["rating"] - point["rating"]
        )
        team["rank_12m"] = past_ranks.get(team["code"])
        team["rank_change_12m"] = (
            past_ranks[team["code"]] - current_ranks[team["code"]]
            if team["code"] in past_ranks and team["code"] in current_ranks
            else None
        )




TOURNAMENT_CATEGORY_ORDER = {
    "Global championships": 0,
    "Continental championships": 1,
    "Nations leagues": 2,
    "Regional championships": 3,
    "Other tournaments": 4,
}


# Use source tournament codes for every known merged family. Display
# names are not unique: several unrelated competitions contain names
# such as "Gold Cup", and many qualifying events also mention the
# tournament whose finals they lead to.
TOURNAMENT_CODE_FAMILIES: dict[str, tuple[str, str]] = {
    # Global championships and intercontinental events.
    "WC": ("Global championships", "FIFA World Cup"),
    "OG": ("Global championships", "Olympic Games"),
    "CC": ("Global championships", "FIFA Confederations Cup"),
    "IC": ("Global championships", "Intercontinental Championship"),
    "AAC": ("Global championships", "Afro-Asian Cup"),
    "AFT": ("Global championships", "Intercontinental champions match"),
    "WFC": ("Global championships", "World Football Cup"),
    "MWC": ("Global championships", "Mini World Cup"),
    "MND": ("Global championships", "Mundialito"),
    "CFC": ("Regional championships", "CONCACAF Cup"),

    # Continental championships.
    "EC": ("Continental championships", "UEFA European Championship"),
    "CA": ("Continental championships", "Copa América"),
    "SA": ("Continental championships", "Copa América"),
    "SA1": ("Continental championships", "Copa América"),
    "SA2": ("Continental championships", "Copa América"),
    "AC": ("Continental championships", "AFC Asian Cup"),
    "AR": ("Continental championships", "Africa Cup of Nations"),
    "CCH": ("Continental championships", "CONCACAF Gold Cup"),
    "CGC": ("Continental championships", "CONCACAF Gold Cup"),
    "WQC": ("Continental championships", "CONCACAF Gold Cup"),
    "FCQ": ("Continental championships", "CONCACAF Gold Cup"),
    "FBQ": ("Continental championships", "CONCACAF Gold Cup"),
    "NUQ": ("Continental championships", "CONCACAF Gold Cup"),
    "OC": ("Continental championships", "OFC Nations Cup"),
    "OCT": ("Continental championships", "OFC Nations Cup"),
    "WQO": ("Continental championships", "OFC Nations Cup"),
    "PAC": ("Continental championships", "Panamerican Championship"),
    "ACH": ("Continental championships", "AFC Challenge Cup"),
    "SQC": ("Continental championships", "AFC Challenge Cup"),
    "ASC": ("Continental championships", "AFC Solidarity Cup"),

    # Nations Leagues.
    "NL": ("Nations leagues", "UEFA Nations League"),
    "ENL": ("Nations leagues", "UEFA Nations League"),
    "ENA": ("Nations leagues", "UEFA Nations League"),
    "ENB": ("Nations leagues", "UEFA Nations League"),
    "ENC": ("Nations leagues", "UEFA Nations League"),
    "END": ("Nations leagues", "UEFA Nations League"),
    "EAB": ("Nations leagues", "UEFA Nations League"),
    "ABT": ("Nations leagues", "UEFA Nations League"),
    "EBC": ("Nations leagues", "UEFA Nations League"),
    "BCT": ("Nations leagues", "UEFA Nations League"),
    "ECD": ("Nations leagues", "UEFA Nations League"),
    "CDT": ("Nations leagues", "UEFA Nations League"),
    "CNL": ("Nations leagues", "CONCACAF Nations League"),
    "CLA": ("Nations leagues", "CONCACAF Nations League"),
    "CLB": ("Nations leagues", "CONCACAF Nations League"),
    "CLC": ("Nations leagues", "CONCACAF Nations League"),

    # Regional championships and games.
    "TGR": ("Regional championships", "ASEAN Championship"),
    "ASE": ("Regional championships", "ASEAN Championship"),
    "SEA": ("Regional championships", "ASEAN Championship"),
    "ARC": ("Regional championships", "Arab Cup"),
    "GLF": ("Regional championships", "Gulf Cup"),
    "BC": ("Regional championships", "British Championship"),
    "WQB": ("Regional championships", "British Championship"),
    "EQB": ("Regional championships", "British Championship"),
    "WQL": ("Regional championships", "Baltic Cup"),
    "WQD": ("Regional championships", "Nordic Championship"),
    "ON": ("Regional championships", "Nordic Championship"),
    "EQN": ("Regional championships", "Nordic Championship"),
    "CCC": ("Regional championships", "Central American Cup"),
    "NQC": ("Regional championships", "Central American Cup"),
    "UNC": ("Regional championships", "UNCAF Nations Cup"),
    "NQU": ("Regional championships", "UNCAF Nations Cup"),
    "CRC": ("Regional championships", "Caribbean Championship"),
    "CRP": ("Regional championships", "Caribbean Championship"),
    "CUC": ("Regional championships", "Caribbean Championship"),
    "FQB": ("Regional championships", "Caribbean Championship"),
    "FQP": ("Regional championships", "Caribbean Championship"),
    "CBC": ("Regional championships", "Caribbean Cup"),
    "CIB": ("Regional championships", "Caribbean Cup"),
    "FQC": ("Regional championships", "Caribbean Cup"),
    "EAH": ("Regional championships", "East Asian Championship"),
    "WAH": ("Regional championships", "West Asian Championship"),
    "SFF": ("Regional championships", "South Asian Championship"),
    "CEC": ("Regional championships", "CECAFA Cup"),
    "ECA": ("Regional championships", "CECAFA Cup"),
    "CSF": ("Regional championships", "COSAFA Cup"),
    "NGC": ("Regional championships", "Nehru Gold Cup"),
    "BGC": ("Regional championships", "Bangabandhu Gold Cup"),
    "PRG": ("Regional championships", "President's Gold Cup"),
    "PAR": ("Regional championships", "Pan-Arab Games"),
    "PGC": ("Regional championships", "Pan-Arab Games and Arab Cup"),
    "ASG": ("Regional championships", "Asian Games"),
    "AFG": ("Regional championships", "African Games"),
    "PAG": ("Regional championships", "Panamerican Games"),
    "PG": ("Regional championships", "Pacific Games"),
    "SPG": ("Regional championships", "South Pacific Games"),
    "WOS": ("Regional championships", "South Pacific Games"),
    "OQG": ("Regional championships", "South Pacific Games"),
    "PMG": ("Regional championships", "Pacific Mini-Games"),
    "SPM": ("Regional championships", "South Pacific Mini-Games"),
    "IG": ("Regional championships", "Island Games"),
    "MNG": ("Regional championships", "Micronesian Games"),
    "MNC": ("Regional championships", "Micronesian Cup"),
    "MLN": ("Regional championships", "Melanesian Cup"),
    "OCM": ("Regional championships", "Melanesian Cup"),
    "PLN": ("Regional championships", "Polynesian Cup"),
    "OCP": ("Regional championships", "Polynesian Cup"),
    "CNU": ("Regional championships", "Central Asian Cup"),
    "CAU": ("Regional championships", "Central Asian Cup"),
    "WFU": ("Regional championships", "West African Nations Cup"),
    "UEM": ("Regional championships", "UEMOA Tournament"),
    "CMC": ("Regional championships", "CEMAC Cup"),
    "UDC": ("Regional championships", "CEMAC Cup"),
    "ZVT": ("Regional championships", "Zone V Tournament"),
    "SAG": ("Regional championships", "South Asian Games"),
    "SEG": ("Regional championships", "Southeast Asian Games"),
    "SEP": ("Regional championships", "Southeast Asian Peninsula Games"),
    "ACC": ("Regional championships", "Amilcar Cabral Cup"),
    "AWA": (
        "Regional championships",
        "West African Cup and Amilcar Cabral Cup",
    ),
    "AQC": ("Regional championships", "Central African Cup"),
    "CAR": ("Regional championships", "Central African Cup"),
    "ACG": ("Regional championships", "Central African Games"),
    "CFG": ("Regional championships", "Central African Games"),
    "AQW": ("Regional championships", "West African Cup"),
    "WAN": ("Regional championships", "West African Cup"),
    "WAC": ("Regional championships", "West African Cup"),
    "ECW": ("Regional championships", "ECOWAS Tournament"),
    "COC": ("Regional championships", "CEDEAO Cup"),
    "UDE": ("Regional championships", "UDEAC Cup"),
    "UFC": ("Regional championships", "UNIFAC Cup"),
    "FEG": ("Regional championships", "Far Eastern Games"),
    "EAG": ("Regional championships", "East Asian Games"),
    "EAM": ("Regional championships", "East Asian Games"),
    "DGC": ("Regional championships", "European International Cup"),
    "BLK": ("Regional championships", "Balkan Cup"),
    "BCE": (
        "Regional championships",
        "Balkan and Central European Championship",
    ),
    "BKG": (
        "Regional championships",
        "Balkan and Central European Championship",
    ),
}


# These codes describe matches that were simultaneously part of a
# genuine standalone tournament and a qualifier for another event.
# They remain in the standalone tournament. Other qualifier-labelled
# codes are excluded before family assignment.
TOURNAMENT_HYBRID_EVENT_CODES = {
    "CFC",  # CONCACAF Cup and Confederations Cup qualifier
    "WQC",  # CONCACAF Championship and World Cup qualifier
    "WQO",  # OFC Nations Cup and World Cup qualifier
    "WQL",  # Baltic Cup and World Cup qualifier
    "WQB",  # British Championship and World Cup qualifier
    "WQD",  # Nordic Championship and World Cup qualifier
    "ON",   # Nordic Championship and Olympic qualifier
    "EQB",  # British Championship and Euro qualifier
    "EQN",  # Nordic Championship and Euro qualifier
    "SQC",  # AFC Challenge Cup and Asian Cup qualifier
    "NQC",  # Central American Cup and CONCACAF qualifier
    "NQU",  # UNCAF Nations Cup and CONCACAF qualifier
    "FQC",  # Caribbean Cup and CONCACAF qualifier
    "FQB",  # Caribbean Championship and CONCACAF qualifier
    "FQP",  # Caribbean Championship playoff and qualifier
    "WOS",  # South Pacific Games and WC/OFC qualifiers
    "OQG",  # South Pacific Games and OFC qualifier
    "OCM",  # Melanesian Cup and OFC qualifier
    "OCP",  # Polynesian Cup and OFC qualifier
    "AQC",  # Central African Cup and African Games qualifier
    "ACG",  # Central African Games and African Games qualifier
    "AQW",  # West African Cup and African Games qualifier
}

def folded_competition(value: str) -> str:
    normalised = unicodedata.normalize("NFKD", value)
    ascii_text = "".join(
        character for character in normalised
        if not unicodedata.combining(character)
    )
    return re.sub(r"\s+", " ", ascii_text.casefold()).strip()


def tournament_identity(
    tournament_code: str,
    competition: str,
    level: int,
    friendly: bool = False,
) -> tuple[str, str] | None:
    # Return a category and family without merging unrelated events.
    source_code = str(tournament_code or "").strip().upper()
    name = re.sub(r"\s+", " ", str(competition or "")).strip()
    folded = folded_competition(name)

    if not name or friendly or level <= 0:
        return None


    qualifier = any(token in folded for token in (
        "qualif",
        "prelim",
        "repechage",
    ))
    if (
        qualifier
        and source_code not in TOURNAMENT_HYBRID_EVENT_CODES
    ):
        return None

    # Assign an exact family only after qualifier-only rows have been
    # rejected. This prevents codes such as FCQ, FBQ and NUQ from
    # extending a CONCACAF Gold Cup edition into its qualifying cycle.
    exact = TOURNAMENT_CODE_FAMILIES.get(source_code)
    if exact is not None:
        return exact

    if "friendly" in folded or "warm-up" in folded:
        return None

    # Only the OG source code is the Olympic Games finals.
    if "olympic" in folded:
        return None

    # Conservative name fallbacks for supplemental or future codes.
    if folded in {"world cup", "fifa world cup"}:
        return "Global championships", "FIFA World Cup"
    if "confederations cup" in folded or "king fahd cup" in folded:
        return "Global championships", "FIFA Confederations Cup"
    if "mundialito" in folded or "world champions gold cup" in folded:
        return "Global championships", "Mundialito"
    if "mini world cup" in folded:
        return "Global championships", "Mini World Cup"
    if "world football cup" in folded:
        return "Global championships", "World Football Cup"
    if "intercontinental championship" in folded:
        return "Global championships", "Intercontinental Championship"
    if "afro-asian cup" in folded:
        return "Global championships", "Afro-Asian Cup"
    if (
        "finalissima" in folded
        or "artemio franchi" in folded
        or "intercontinental cup of nations" in folded
    ):
        return (
            "Global championships",
            "Intercontinental champions match",
        )

    if (
        "european championship" in folded
        or folded in {"euro", "uefa euro"}
    ):
        return (
            "Continental championships",
            "UEFA European Championship",
        )
    if (
        "copa america" in folded
        or "south american championship" in folded
    ):
        return "Continental championships", "Copa América"
    if (
        "africa cup of nations" in folded
        or "african cup of nations" in folded
        or folded == "african nations cup"
    ):
        return (
            "Continental championships",
            "Africa Cup of Nations",
        )
    if "asian challenge cup" in folded:
        return "Continental championships", "AFC Challenge Cup"
    if "asian solidarity cup" in folded:
        return "Continental championships", "AFC Solidarity Cup"
    if "asian cup" in folded:
        return "Continental championships", "AFC Asian Cup"
    if (
        "concacaf gold cup" in folded
        or folded == "concacaf championship"
    ):
        return (
            "Continental championships",
            "CONCACAF Gold Cup",
        )
    if (
        "ofc nations cup" in folded
        or "oceania nations cup" in folded
    ):
        return "Continental championships", "OFC Nations Cup"
    if "panamerican championship" in folded:
        return (
            "Continental championships",
            "Panamerican Championship",
        )

    if "nations league" in folded:
        if "uefa" in folded or "europe" in folded:
            family = "UEFA Nations League"
        elif "concacaf" in folded:
            family = "CONCACAF Nations League"
        elif "caf" in folded or "afric" in folded:
            family = "CAF Nations League"
        else:
            family = name
        return "Nations leagues", family

    regional_tokens = (
        "arab cup",
        "arab nations",
        "gulf cup",
        "asean",
        "tiger cup",
        "aff championship",
        "saff",
        "eaff",
        "waff",
        "cecafa",
        "cosafa",
        "unaf",
        "caribbean",
        "central american",
        "baltic cup",
        "british home",
        "british championship",
        "nordic championship",
        "balkan",
        "pan american games",
        "pan-arab games",
        "panarab games",
        "panamerican games",
        "asian games",
        "african games",
        "pacific games",
        "mediterranean games",
        "island games",
        "afro-asian",
        "merdeka",
        "king's cup",
        "kings cup",
        "pestabola",
        "south pacific",
        "indian ocean",
        "east asian",
        "west asian",
        "south asian",
        "central asian",
        "west african",
        "east and central african",
        "cemac",
        "uemoa",
        "ecowas",
        "cedeao",
        "central african",
        "unifac",
        "cccf championship",
        "north american championship",
        "uncaf",
        "gold cup",
    )
    if any(token in folded for token in regional_tokens):
        # Keep the canonical source name. Never turn a generic
        # "Gold Cup" into the CONCACAF Gold Cup.
        return "Regional championships", name

    return "Other tournaments", name

def tournament_family_id(name: str) -> str:
    folded = folded_competition(name)
    slug = re.sub(r"[^a-z0-9]+", "-", folded).strip("-")[:48] or "tournament"
    digest = hashlib.sha1(name.encode("utf-8")).hexdigest()[:8]
    return f"{slug}-{digest}"


def tolerant_tournament_date(value: str) -> date:
    """Return a sortable date for imperfect historical source dates.

    Some early source rows contain zero months/days or impossible dates
    such as 31 February. Preserve their year/month ordering while
    clamping the day to the nearest valid calendar date.
    """
    match = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", str(value))
    if match is None:
        raise ValueError(f"Unsupported tournament date: {value!r}")

    year, month, day = (int(part) for part in match.groups())
    month = min(12, max(1, month))
    day = max(1, day)

    try:
        return date(year, month, day)
    except ValueError:
        next_month = (
            date(year + 1, 1, 1)
            if month == 12
            else date(year, month + 1, 1)
        )
        return next_month - timedelta(days=1)


def split_tournament_editions(
    family: str,
    matches: list[dict[str, Any]],
) -> list[list[dict[str, Any]]]:
    ordered = sorted(matches, key=lambda row: (tolerant_tournament_date(row["date"]), row["id"]))
    if not ordered:
        return []

    nations_league = "nations league" in folded_competition(family)
    editions: list[list[dict[str, Any]]] = [[ordered[0]]]

    for match in ordered[1:]:
        previous = editions[-1][-1]
        previous_day = tolerant_tournament_date(previous["date"])
        current_day = tolerant_tournament_date(match["date"])
        gap = (current_day - previous_day).days

        if nations_league:
            edition_first = tolerant_tournament_date(editions[-1][0]["date"])
            edition_span = (previous_day - edition_first).days
            new_season = (
                (
                    previous_day.month <= 7
                    and current_day.month >= 8
                    and gap > 45
                )
                or (
                    edition_span > 300
                    and current_day.year > previous_day.year
                    and gap > 120
                )
                or gap > 600
            )
        else:
            new_season = gap > 120

        if new_season:
            editions.append([match])
        else:
            editions[-1].append(match)

    return editions


def tournament_edition_label(
    first: date,
    last: date,
    same_year_editions: int,
) -> str:
    if first.year != last.year:
        if last.year == first.year + 1:
            return f"{first.year}–{str(last.year)[-2:]}"
        return f"{first.year}–{last.year}"
    if same_year_editions > 1:
        return f"{first.month:02d}/{first.year}"
    return str(first.year)


def tournament_evidence_editions(
    matches: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Return the exact site-edition clusters used by format inference."""
    grouped: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for match in matches:
        identity = tournament_identity(
            str(match.get("tc", "")),
            str(match.get("t", "")),
            int(match.get("level", 0)),
            bool(match.get("friendly", False)),
        )
        if identity is not None:
            grouped.setdefault(identity, []).append(match)

    editions: list[dict[str, Any]] = []
    for (category, family), family_matches in grouped.items():
        family_id = tournament_family_id(family)
        for cluster in split_tournament_editions(family, family_matches):
            ordered = sorted(
                cluster,
                key=lambda row: (tolerant_tournament_date(row["date"]), row["id"]),
            )
            first = min(tolerant_tournament_date(row["date"]) for row in ordered)
            last = max(tolerant_tournament_date(row["date"]) for row in ordered)
            participants = sorted({
                str(code)
                for row in ordered
                for code in (row["a"], row["b"])
            })
            if len(participants) < 3 and category == "Other tournaments":
                continue
            edition_id = f"{family_id}-{first.isoformat()}-{last.isoformat()}"
            editions.append({
                "id": edition_id,
                "family": family,
                "category": category,
                "start": first.isoformat(),
                "state_date": str(ordered[0]["date"]),
                "end": last.isoformat(),
                "participants": participants,
                "source_codes": sorted({
                    str(row.get("tc", "")).strip().upper()
                    for row in ordered
                    if str(row.get("tc", "")).strip()
                }),
                "rows": ordered,
            })
    return sorted(
        editions,
        key=lambda row: (row["start"], row["family"], row["id"]),
    )



def build_tournament_catalog(matches: list[dict[str, Any]]) -> dict[str, Any]:
    grouped: dict[tuple[str, str], list[dict[str, Any]]] = {}

    for match in matches:
        identity = tournament_identity(
            str(match.get("tc", "")),
            str(match.get("t", "")),
            int(match.get("level", 0)),
            bool(match.get("friendly", False)),
        )
        if identity is None:
            continue
        grouped.setdefault(identity, []).append(match)

    families: list[dict[str, Any]] = []
    for (category, family), family_matches in grouped.items():
        clusters = split_tournament_editions(family, family_matches)
        same_year_counts: Counter[int] = Counter()
        bounds: list[
            tuple[date, date, list[dict[str, Any]]]
        ] = []

        for cluster in clusters:
            first = min(
                tolerant_tournament_date(row["date"])
                for row in cluster
            )
            last = max(
                tolerant_tournament_date(row["date"])
                for row in cluster
            )
            bounds.append((first, last, cluster))
            if first.year == last.year:
                same_year_counts[first.year] += 1

        editions = []
        family_id = tournament_family_id(family)
        for first, last, cluster in bounds:
            ordered_cluster = sorted(
                cluster,
                key=lambda row: (
                    tolerant_tournament_date(row["date"]),
                    row["id"],
                ),
            )
            participant_names: dict[str, str] = {}
            for row in ordered_cluster:
                for code, historical_name, canonical_name in (
                    (
                        row["a"],
                        row.get("an"),
                        row.get("ac"),
                    ),
                    (
                        row["b"],
                        row.get("bn"),
                        row.get("bc"),
                    ),
                ):
                    if code not in participant_names:
                        participant_names[code] = str(
                            historical_name
                            or canonical_name
                            or code
                        )

            participants = sorted(
                (
                    {
                        "code": code,
                        "nation": nation,
                    }
                    for code, nation in participant_names.items()
                ),
                key=lambda row: (
                    row["nation"].casefold(),
                    row["code"],
                ),
            )
            participant_codes = sorted(participant_names)


            # Sum published post-minus-pre movement from this edition's
            # own matchdays. Historical source dates can be imprecise
            # (for example YYYY-MM-00), so distinct transitions may share
            # the same displayed date. Deduplicate only identical
            # team/date/pre/post transitions, which represent one joint
            # matchday update repeated across multiple match rows.
            published_rating_transitions: dict[
                tuple[str, str, float, float],
                int,
            ] = {}
            attributed_matches: Counter[str] = Counter()

            for row in ordered_cluster:
                for code, pre_field, post_field in (
                    (row["a"], "pre_a", "post_a"),
                    (row["b"], "pre_b", "post_b"),
                ):
                    attributed_matches[code] += 1
                    pre = row.get(pre_field)
                    post = row.get(post_field)
                    if pre is None or post is None:
                        continue

                    transition = (
                        code,
                        str(row["date"]),
                        float(pre),
                        float(post),
                    )
                    match_id = int(row["id"])
                    previous_id = published_rating_transitions.get(
                        transition
                    )
                    if (
                        previous_id is None
                        or match_id < previous_id
                    ):
                        published_rating_transitions[
                            transition
                        ] = match_id

            attributed_rating_changes = []
            for code in participant_codes:
                transitions = sorted(
                    (
                        tolerant_tournament_date(day),
                        match_id,
                        pre,
                        post,
                    )
                    for (
                        team_code,
                        day,
                        pre,
                        post,
                    ), match_id
                    in published_rating_transitions.items()
                    if team_code == code
                )

                if transitions:
                    start_rating = transitions[0][2]
                    change = sum(
                        post - pre
                        for _, _, pre, post in transitions
                    )
                    end_rating = start_rating + change
                else:
                    start_rating = None
                    end_rating = None
                    change = None

                attributed_rating_changes.append({
                    "code": code,
                    "change": change,
                    "start_rating": start_rating,
                    "end_rating": end_rating,
                    "matches": attributed_matches[code],
                })

            label = tournament_edition_label(
                first,
                last,
                same_year_counts[first.year],
            )
            if (
                len(participant_codes) < 3
                and category == "Other tournaments"
            ):
                continue

            editions.append({
                "id": (
                    f"{family_id}-"
                    f"{first.isoformat()}-"
                    f"{last.isoformat()}"
                ),
                "label": label,
                "start": first.isoformat(),
                "end": last.isoformat(),
                "before": (
                    first - timedelta(days=1)
                ).isoformat(),
                "after": last.isoformat(),
                "teams": participant_codes,
                "participants": participants,
                "rating_changes": attributed_rating_changes,
                "matches": len(cluster),
                "source_codes": sorted({
                    str(row.get("tc", "")).strip().upper()
                    for row in cluster
                    if str(row.get("tc", "")).strip()
                }),
                "source_competitions": sorted({
                    str(row.get("t", "")).strip()
                    for row in cluster
                    if str(row.get("t", "")).strip()
                }),
            })

        editions.sort(
            key=lambda row: (
                row["after"],
                row["start"],
            ),
            reverse=True,
        )
        if not editions:
            continue

        families.append({
            "id": family_id,
            "name": family,
            "category": category,
            "source_codes": sorted({
                str(row.get("tc", "")).strip().upper()
                for row in family_matches
                if str(row.get("tc", "")).strip()
            }),
            "editions": editions,
        })

    families.sort(key=lambda row: (
        TOURNAMENT_CATEGORY_ORDER.get(
            row["category"],
            99,
        ),
        row["name"].casefold(),
    ))
    categories = [
        category
        for category, _ in sorted(
            TOURNAMENT_CATEGORY_ORDER.items(),
            key=lambda item: item[1],
        )
        if any(
            family["category"] == category
            for family in families
        )
    ]
    return {
        "categories": categories,
        "families": families,
    }


def tournament_rating_at_snapshot(
    history: list[dict[str, Any]],
    snapshot: str,
) -> dict[str, Any] | None:
    # Return the published rating used by tournament snapshot pages.
    point = None
    for candidate in history:
        if candidate["date"] > snapshot:
            break
        point = candidate

    if point is None or point["matches"] < 30:
        return None

    snapshot_year = int(snapshot[:4])
    last_match_year = int(point["date"][:4])
    if snapshot_year - last_match_year > 4:
        return None

    return point




def build_best_tournament_records(
    tournament_catalog: dict[str, Any],
    _team_pages: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    # Rank positive rating changes from tournament matchdays only.
    # Each stored pair is internally consistent:
    # end_rating - start_rating == rating_gain.
    records: list[dict[str, Any]] = []

    for family in tournament_catalog["families"]:
        for edition in family["editions"]:
            participant_names = {
                participant["code"]: participant["nation"]
                for participant in edition.get("participants", [])
            }

            for change_row in edition.get(
                "rating_changes",
                [],
            ):
                code = change_row["code"]
                start_rating = change_row.get("start_rating")
                end_rating = change_row.get("end_rating")
                if start_rating is None or end_rating is None:
                    continue

                before_rating = float(start_rating)
                after_rating = float(end_rating)
                gain = after_rating - before_rating
                if gain <= 0:
                    continue

                records.append({
                    "code": code,
                    "nation": (
                        participant_names.get(code)
                        or code
                    ),
                    "tournament": family["name"],
                    "tournament_id": family["id"],
                    "category": family["category"],
                    "edition": edition["label"],
                    "edition_id": edition["id"],
                    "start": edition["start"],
                    "end": edition["end"],
                    "before": edition["before"],
                    "after": edition["after"],
                    "before_rating": before_rating,
                    "after_rating": after_rating,
                    "rating_gain": gain,
                    "tournament_matches": int(
                        change_row.get("matches", 0)
                    ),
                })

    records.sort(key=lambda row: (
        -row["rating_gain"],
        row["after"],
        row["tournament"],
        row["nation"],
    ))
    return records[:500]

def serialise_global_snapshot(snapshot: Any) -> list[Any]:
    return [
        snapshot.date,
        snapshot.baseline,
        [
            [int(index), float(mean), float(variance)]
            for index, mean, variance in zip(
                snapshot.indices,
                snapshot.means,
                snapshot.variances,
            )
        ],
    ]


def complete_public_date(value: str) -> date | None:
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def build_number_one_chronology(
    output: Any,
    events: list[dict[str, Any]],
    names: dict[str, str],
) -> None:
    """Derive every leader spell from the same global daily ranking view."""
    codes = output.state["codes"]
    valid_snapshots = {
        snapshot.date: snapshot
        for snapshot in output.ranking_snapshots
        if complete_public_date(snapshot.date) is not None
        and len(snapshot.indices)
    }
    if not valid_snapshots:
        output.summary["number_ones"] = []
        output.summary["number_one_summary"] = []
        return

    matches_by_day: dict[str, list[dict[str, Any]]] = {}
    matches_by_day_team: dict[
        tuple[str, str],
        list[dict[str, Any]],
    ] = {}
    for match in output.matches:
        if complete_public_date(match["date"]) is None:
            continue
        matches_by_day.setdefault(match["date"], []).append(match)
        matches_by_day_team.setdefault(
            (match["date"], match["a"]),
            [],
        ).append(match)
        matches_by_day_team.setdefault(
            (match["date"], match["b"]),
            [],
        ).append(match)

    ordered_events = sorted(
        events,
        key=lambda row: (
            row["date"],
            row["id"],
            row["code"],
        ),
    )
    metadata: dict[str, dict[str, Any]] = {}
    event_position = 0
    first_day = date.fromisoformat(min(valid_snapshots))
    last_day = date.fromisoformat(
        output.summary["meta"]["rankings_as_of"]
    )
    current_snapshot = None
    previous_ratings: dict[str, float] = {}
    number_ones: list[dict[str, Any]] = []
    cursor = first_day
    while cursor <= last_day:
        day = cursor.isoformat()
        while (
            event_position < len(ordered_events)
            and ordered_events[event_position]["date"] <= day
        ):
            event = ordered_events[event_position]
            metadata[event["code"]] = event
            event_position += 1
        if day in valid_snapshots:
            current_snapshot = valid_snapshots[day]
        if current_snapshot is None:
            cursor += timedelta(days=1)
            continue

        selected_year = cursor.year
        selected_day = model_day(day)
        ratings: dict[str, float] = {}
        labels: dict[str, str] = {}
        for index_value, latent_mean, variance in zip(
            current_snapshot.indices,
            current_snapshot.means,
            current_snapshot.variances,
        ):
            code = codes[int(index_value)]
            point = metadata.get(code)
            if (
                point is None
                or selected_year - int(point["date"][:4]) > 4
            ):
                continue
            public_mean = (
                2000.0
                + float(point["reliability"])
                * (
                    float(latent_mean)
                    - float(current_snapshot.baseline)
                )
            )
            variance_at_day = projected_variance(
                float(variance),
                model_day(str(point["date"])),
                selected_day,
            )
            ratings[code] = (
                public_mean
                - CONFIDENCE_Z * variance_at_day**0.5
            )
            labels[code] = str(point["nation"])

        if ratings:
            leader_code = max(
                ratings,
                key=lambda code: (
                    ratings[code],
                    code,
                ),
            )
            leader_name = labels[leader_code]
            previous = number_ones[-1] if number_ones else None
            changed_team = (
                previous is None
                or previous["code"] != leader_code
            )
            changed_name = (
                previous is not None
                and previous["nation"] != leader_name
            )
            if changed_team or changed_name:
                if previous is not None:
                    previous["to"] = (
                        cursor - timedelta(days=1)
                    ).isoformat()
                incoming_matches = matches_by_day_team.get(
                    (day, leader_code),
                    [],
                )
                outgoing_matches = (
                    matches_by_day_team.get(
                        (day, previous["code"]),
                        [],
                    )
                    if previous is not None and changed_team
                    else []
                )
                trigger_matches: list[dict[str, Any]] = []
                if previous is None:
                    cause = "initial"
                    reason = (
                        "Initial published No. 1; no team was displaced."
                    )
                elif changed_name and not changed_team:
                    cause = "name"
                    reason = (
                        "Historical name transition within the same "
                        "rating lineage."
                    )
                else:
                    incoming_before = previous_ratings.get(leader_code)
                    incoming_gain = (
                        float("inf")
                        if incoming_before is None
                        else ratings[leader_code] - incoming_before
                    )
                    outgoing_drop = float("-inf")
                    if (
                        previous["code"] in previous_ratings
                        and previous["code"] in ratings
                    ):
                        outgoing_drop = (
                            previous_ratings[previous["code"]]
                            - ratings[previous["code"]]
                        )
                    if (
                        outgoing_matches
                        and outgoing_drop > incoming_gain
                    ):
                        cause = "direct-outgoing"
                        reason = (
                            "Result involving the displaced No. 1."
                        )
                        trigger_matches = outgoing_matches
                    elif incoming_matches:
                        cause = "direct-incoming"
                        reason = (
                            "Result involving the incoming No. 1."
                        )
                        trigger_matches = incoming_matches
                    elif outgoing_matches:
                        cause = "direct-outgoing"
                        reason = (
                            "Result involving the displaced No. 1."
                        )
                        trigger_matches = outgoing_matches
                    elif matches_by_day.get(day):
                        # Full covariance lets connected third-team results
                        # change both leaders. Listing the entire matchday
                        # would falsely imply that those fixtures were
                        # individually selected as the cause.
                        cause = "network"
                        reason = (
                            "No direct match: network effects or inactivity "
                            "decay changed the order."
                        )
                    else:
                        cause = "drift"
                        reason = (
                            "No direct match: inactivity decay or "
                            "eligibility changed the order."
                        )
                trigger_matches = sorted(
                    trigger_matches,
                    key=lambda row: row["id"],
                )
                trigger_rows = [{
                    "id": trigger["id"],
                    "team1_code": trigger["a"],
                    "team2_code": trigger["b"],
                    "team1": trigger["an"],
                    "team2": trigger["bn"],
                    "score1": trigger["sa"],
                    "score2": trigger["sb"],
                    "competition": trigger["t"],
                } for trigger in trigger_matches]
                number_ones.append({
                    "code": leader_code,
                    "nation": leader_name,
                    "from": day,
                    "to": None,
                    "rating": ratings[leader_code],
                    "displaced_code": (
                        previous["code"]
                        if changed_team and previous
                        else None
                    ),
                    "displaced": (
                        previous["nation"]
                        if changed_team and previous
                        else None
                    ),
                    "cause": cause,
                    "reason": reason,
                    "matches": trigger_rows,
                    "match": (
                        trigger_rows[0]
                        if len(trigger_rows) == 1
                        else None
                    ),
                })
            previous_ratings = ratings
        cursor += timedelta(days=1)

    number_one_as_of = last_day.isoformat()
    for spell in number_ones:
        effective_end = spell["to"] or number_one_as_of
        spell["days"] = (
            date.fromisoformat(effective_end)
            - date.fromisoformat(spell["from"])
        ).days + 1
    output.summary["number_ones"] = list(reversed(number_ones))

    number_one_summary: dict[str, dict[str, Any]] = {}
    names_at_number_one: dict[str, list[str]] = {}
    for spell in number_ones:
        row = number_one_summary.setdefault(spell["code"], {
            "code": spell["code"],
            "nation": names[spell["code"]],
            "first": spell["from"],
            "latest": spell["to"] or number_one_as_of,
            "current": False,
            "spells": 0,
            "days": 0,
        })
        row["first"] = min(row["first"], spell["from"])
        row["latest"] = max(
            row["latest"],
            spell["to"] or number_one_as_of,
        )
        row["current"] = row["current"] or spell["to"] is None
        row["spells"] += 1
        row["days"] += spell["days"]
        if spell["nation"] not in names_at_number_one.setdefault(
            spell["code"],
            [],
        ):
            names_at_number_one[spell["code"]].append(spell["nation"])

    for row in number_one_summary.values():
        spell_names = names_at_number_one.get(
            row["code"],
            [row["nation"]],
        )
        current_name = names[row["code"]]
        row["nation"] = (
            current_name
            if current_name in spell_names
            else spell_names[-1]
        )
        row["included_names"] = [
            name
            for name in spell_names
            if name != row["nation"]
        ]
    output.summary["number_one_summary"] = sorted(
        number_one_summary.values(),
        key=lambda row: (
            -row["days"],
            row["first"],
            row["nation"],
        ),
    )


def attach_tournament_title_chances(
    catalog: dict[str, Any],
    manifest: dict[str, Any],
    chances: dict[str, dict[str, float]],
) -> None:
    """Expose only the final percentage beside each tournament participant."""
    lookup = {
        (str(entry.get("family")), str(entry.get("start"))): chances[key]
        for key, entry in manifest.get("editions", {}).items()
        if key in chances and entry.get("status") == "ready"
    }
    for family in catalog.get("families", []):
        for edition in family.get("editions", []):
            edition_chances = lookup.get((str(family["name"]), str(edition["start"])))
            if edition_chances is None:
                continue
            for participant in edition.get("participants", []):
                value = edition_chances.get(str(participant["code"]))
                if value is not None:
                    participant["title_chance"] = float(value)


def build_historical_rankings(
    data: Path,
    output: Any,
    tournament_manifest: dict[str, Any] | None = None,
    tournament_chances: dict[str, dict[str, float]] | None = None,
) -> None:
    """Write global as-of snapshots plus team metadata events by year."""
    names = {
        team["code"]: team["nation"]
        for team in output.summary["teams"]
    }
    preferred_historical_names = {"USSR": "Soviet Union"}
    events_by_year: dict[int, list[dict[str, Any]]] = {}
    all_events: list[dict[str, Any]] = []
    for code, page in output.team_pages.items():
        for point in page["history"]:
            event = {
                "id": point["id"],
                "date": point["date"],
                "code": code,
                "nation": preferred_historical_names.get(
                    point.get("historical_name", names[code]),
                    point.get("historical_name", names[code]),
                ),
                # The per-team values remain for backwards compatibility and
                # team-page charts. History rankings use global_snapshots.
                "rating": point["rating"],
                "mean": point["mean"],
                "se": point["se"],
                "latent": point["latent"],
                "reliability": point["reliability"],
                "score_state": point["score_state"],
                "venue_effect": point["venue_effect"],
                "matches": point["matches"],
                "form": point["form"],
            }
            events_by_year.setdefault(
                int(point["date"][:4]),
                [],
            ).append(event)
            all_events.append(event)

    matchdays_by_year: dict[int, set[str]] = {}
    for match in output.matches:
        matchdays_by_year.setdefault(
            int(match["year"]),
            set(),
        ).add(match["date"])
    contexts_by_year: dict[int, list[dict[str, Any]]] = {}
    for item in output.prediction_contexts:
        contexts_by_year.setdefault(
            int(item["date"][:4]),
            [],
        ).append(item)
    snapshots_by_year: dict[int, list[Any]] = {}
    for snapshot in output.ranking_snapshots:
        snapshots_by_year.setdefault(
            int(snapshot.date[:4]),
            [],
        ).append(snapshot)

    first_date = output.matches[0]["date"]
    last_match_date = output.matches[-1]["date"]
    rankings_as_of = output.summary["meta"]["rankings_as_of"]
    opening_context: dict[str, Any] | None = None
    opening: dict[str, dict[str, Any]] = {}
    opening_global: list[Any] | None = None
    years = []
    for year in range(
        int(first_date[:4]),
        int(rankings_as_of[:4]) + 1,
    ):
        rows = sorted(
            events_by_year.get(year, []),
            key=lambda row: (
                row["date"],
                row["id"],
                row["code"],
            ),
        )
        year_snapshots = sorted(
            snapshots_by_year.get(year, []),
            key=lambda snapshot: snapshot.date,
        )
        serialised_snapshots = [
            serialise_global_snapshot(snapshot)
            for snapshot in year_snapshots
        ]
        filename = f"{year}.json"
        year_contexts = contexts_by_year.get(year, [])
        write_json(data / "rankings-history" / filename, {
            "year": year,
            "opening": list(opening.values()),
            "events": rows,
            "global_opening": opening_global,
            "global_snapshots": serialised_snapshots,
            "matchdays": sorted(
                matchdays_by_year.get(year, set())
            ),
            "opening_prediction_context": opening_context,
            "prediction_contexts": year_contexts,
        })
        if year_contexts:
            opening_context = year_contexts[-1]
        for row in rows:
            opening[row["code"]] = {
                key: value
                for key, value in row.items()
                if key != "id"
            }
        if serialised_snapshots:
            opening_global = serialised_snapshots[-1]
        years.append({
            "year": year,
            "file": filename,
            "events": len(rows),
            "snapshots": len(serialised_snapshots),
        })

    build_number_one_chronology(
        output,
        all_events,
        names,
    )
    tournament_catalog = build_tournament_catalog(output.matches)
    if tournament_manifest is not None and tournament_chances is not None:
        attach_tournament_title_chances(
            tournament_catalog,
            tournament_manifest,
            tournament_chances,
        )
    output.summary["best_tournaments"] = build_best_tournament_records(
        tournament_catalog,
        output.team_pages,
    )

    write_json(data / "rankings-history" / "index.json", {
        "first": first_date,
        "last": rankings_as_of,
        "last_matchday": last_match_date,
        "codes": output.state["codes"],
        "drift_sd": output.summary["parameters"]["network"]["drift_sd"],
        "snapshot_schema": [
            "date",
            "elite_baseline",
            ["team_index", "latent_mean", "marginal_variance"],
        ],
        "years": years,
    })
    write_json(
        data / "tournaments" / "index.json",
        tournament_catalog,
    )


def main() -> None:
    args = parse_args()
    tournament_manifest_path = args.source / "tournament_odds" / "manifest.json"
    previous_tournament_manifest = (
        validate_manifest(tournament_manifest_path)
        if tournament_manifest_path.exists()
        else None
    )
    output = run_replay(
        args.source,
        args.config,
        tournament_manifest_path if previous_tournament_manifest is not None else None,
    )
    tournament_configuration = load_tournament_configuration(
        args.config / "tournament_odds.json"
    )
    tournament_manifest = infer_universal_manifest(
        tournament_evidence_editions(output.matches),
        tournament_configuration,
        previous_tournament_manifest,
    )
    previous_digest = (
        previous_tournament_manifest.get("manifest_sha256")
        if previous_tournament_manifest is not None
        else None
    )
    manifest_changed = previous_digest != tournament_manifest["manifest_sha256"]
    write_tournament_json_if_changed(tournament_manifest_path, tournament_manifest)
    validate_manifest(tournament_manifest_path)
    if manifest_changed:
        # New editions need their full-covariance state frozen before their
        # opening result.  Replaying only when the evidence manifest changes
        # keeps ordinary scheduled builds fast and makes future discovery
        # automatic without weakening the state representation.
        output = run_replay(
            args.source,
            args.config,
            tournament_manifest_path,
        )
    verification_before = model_verification_fingerprint(output)
    normalise_historical_public_names(output)
    normalise_public_team_names(output.summary)
    normalise_public_team_names(output.team_pages)
    normalise_public_team_names(output.matches)
    attach_team_aliases(output, args.source)
    attach_lineage_names(output)
    verification_after = model_verification_fingerprint(output)
    if verification_after != verification_before:
        raise RuntimeError(
            "Public label normalisation changed model verification data."
        )
    data = args.output / "data"
    if data.exists():
        shutil.rmtree(data)
    data.mkdir(parents=True)

    status_path = args.source / "status.json"
    status = (
        json.loads(status_path.read_text(encoding="utf-8"))
        if status_path.exists()
        else {"mode": "bundled snapshot", "source_checked_at": None}
    )
    generated_at = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    output.summary["meta"]["generated_at"] = generated_at
    output.summary["meta"]["source_update"] = status

    tournament_chances: dict[str, dict[str, float]] | None = None
    if tournament_manifest is not None:
        tournament_chances = compute_title_chances(
            tournament_manifest,
            output.tournament_states,
            args.source / "tournament_odds" / "probabilities.json",
        )

    build_historical_rankings(
        data,
        output,
        tournament_manifest,
        tournament_chances,
    )
    build_ranking_movements(output)
    write_json(data / "summary.json", output.summary)
    write_json(
        data / "bootstrap.json",
        {
            "meta": output.summary["meta"],
            "current": output.summary["current"][:10],
            "top_matches": output.summary["top_matches"][:5],
            "parameters": output.summary["parameters"],
            "validation": output.summary["validation"],
        },
    )
    write_json(
        data / "team-index.json",
        {
            "current": output.summary["current"],
            "teams": output.summary["teams"],
        },
    )
    write_json(
        data / "records.json",
        {
            "peaks": output.summary["peaks"],
            "top_matches": output.summary["top_matches"],
            "upsets": output.summary["upsets"],
            "number_ones": output.summary["number_ones"],
            "number_one_summary": output.summary["number_one_summary"],
            "best_tournaments": output.summary["best_tournaments"],
        },
    )
    write_json(data / "state.json", output.state)
    fixtures = build_fixtures(args.source, args.config, output)
    annotate_ongoing_tournament_editions(
        data / "tournaments" / "index.json",
        fixtures,
    )
    write_json(data / "fixtures.json", fixtures)
    write_json(
        data / "home.json",
        {"fixtures": homepage_fixtures(fixtures.get("fixtures", []))},
    )
    update_prospective_ledger(
        args.source,
        fixtures,
        output.summary,
        output.state,
        generated_at,
    )

    decades: dict[int, list[dict[str, Any]]] = {}
    for match in output.matches:
        decade = int(match["year"]) // 10 * 10
        decades.setdefault(decade, []).append(match)
    match_index = []
    for decade in sorted(decades):
        rows = decades[decade]
        filename = f"{decade}.json"
        write_json(data / "matches" / filename, {"matches": rows})
        match_index.append(
            {
                "decade": decade,
                "file": filename,
                "count": len(rows),
                "first": rows[0]["date"],
                "last": rows[-1]["date"],
            }
        )
    write_json(data / "matches" / "index.json", {"decades": match_index})
    write_json(data / "matches" / "search.json", {
        "matches": [
            {
                "id": match["id"], "date": match["date"], "year": match["year"],
                "a": match["a"], "b": match["b"], "an": match["an"], "bn": match["bn"],
                "ac": match["ac"], "bc": match["bc"], "t": match["t"],
                "level": match["level"],
                "friendly": match["friendly"],
                "class": match["class"],
                "decade": int(match["year"]) // 10 * 10,
            }
            for match in output.matches
        ]
    })

    for code, page in output.team_pages.items():
        write_json(data / "teams" / f"{code}.json", page)
        write_json(
            data / "comparison" / f"{code}.json",
            {
                "code": code,
                "history": [
                    {
                        "date": point["date"],
                        "rating": point["rating"],
                        "historical_name": point["historical_name"],
                    }
                    for point in page["history"]
                ],
            },
        )

    tournament_counts = Counter(match["tc"] for match in output.matches)
    write_json(
        data / "catalog.json",
        {
            "teams": [
                {"code": team["code"], "name": team["nation"]}
                for team in output.summary["teams"]
            ],
            "tournaments": [
                {
                    "code": code,
                    "name": next(
                        (match["t"] for match in output.matches if match["tc"] == code),
                        code,
                    ),
                    "matches": count,
                }
                for code, count in sorted(
                    tournament_counts.items(), key=lambda item: (-item[1], item[0])
                )
            ],
        },
    )

    # The club replay is much larger than the national build.  It is installed
    # independently; frequent national data refreshes only validate and carry
    # forward that complete, atomic snapshot.
    club_meta = validate_prebuilt_club_site(args.output)
    club_data = args.output / "clubs" / "data"
    ensure_club_history_revisions(club_data)
    publish_club_profiles(club_data)
    publish_match_pages(club_data / "matches")
    print(
        json.dumps(
            {
                "club_status": "ok",
                "club_matches": club_meta["matches"],
                "club_results_through": club_meta["results_through"],
            }
        )
    )

    version_browser_assets(args.output)
    write_route_entries(args.output, output.summary)
    (args.output / ".nojekyll").write_text("", encoding="utf-8")
    shutil.copyfile(args.config / "404.html", args.output / "404.html")
    manifest_files = [
        path
        for path in sorted(args.output.rglob("*"))
        if path.is_file() and path.name != "build-manifest.json"
    ]
    manifest = {
        "generated_at": generated_at,
        "results_through": output.summary["meta"]["results_through"],
        "matches": output.summary["meta"]["matches"],
        "files": {
            str(path.relative_to(args.output)): {
                "bytes": path.stat().st_size,
                "sha256": sha256(path),
            }
            for path in manifest_files
        },
    }
    write_json(args.output / "build-manifest.json", manifest)
    print(
        json.dumps(
            {
                "status": "ok",
                "results_through": manifest["results_through"],
                "matches": manifest["matches"],
                "files": len(manifest_files),
            }
        )
    )


if __name__ == "__main__":
    main()
