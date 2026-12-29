"""Resolve cup divisions from league fixtures after the identity review."""

# Historical providers disagree on whether season denotes the starting year,
# closing year, or calendar year. Use playing dates, never the cup's season ID.
# Require a league appearance within four weeks and another in the last quarter.
RECENT_DAYS = 28
SUPPORT_DAYS = 90


def reconcile(connection):
    """Keep a per-side audit trail. No score, identity or league row is rewritten."""
    connection.execute("""
        CREATE TEMP VIEW appearances AS
        SELECT match_id, day, kind, home AS club, 'home' AS side, home_tier AS tier,
               home_tier = away_tier AS consistent FROM matches
        UNION ALL
        SELECT match_id, day, kind, away, 'away', away_tier, home_tier = away_tier FROM matches
    """)
    # An ambiguous day must interrupt the sequence, even if an older pair agrees.
    connection.execute("""
        CREATE TEMP TABLE league_days AS
        SELECT club, day, min(match_id) AS fixture,
               CASE WHEN bool_and(coalesce(consistent AND tier > 0, false))
                          AND min(tier) = max(tier) THEN min(tier) END AS division
        FROM appearances WHERE kind = 'league' GROUP BY club, day
    """)
    connection.execute(f"""
        CREATE TABLE division_corrections AS
        WITH evidence AS (
            SELECT club, day AS played, fixture, division,
                   lag(day) OVER w AS earlier, lag(fixture) OVER w AS earlier_fixture,
                   lag(division) OVER w AS earlier_division
            FROM league_days WINDOW w AS (PARTITION BY club ORDER BY day)
        ), cups AS (
            SELECT a.* FROM appearances a JOIN clubs c USING(club)
            WHERE a.kind IN ('domestic_cup','super_cup','playoff','continental',
                             'intercontinental','global')
              AND a.tier IS NOT NULL
              AND NOT (year(a.day) = 2026 AND c.code IN (SELECT code FROM br_registration))
        )
        SELECT a.match_id, a.day, a.club, a.side, a.tier AS old_tier, e.division AS new_tier,
               e.fixture, e.played, e.earlier_fixture, e.earlier
        FROM cups a ASOF JOIN evidence e ON a.club = e.club AND a.day > e.played
        WHERE e.division = e.earlier_division AND a.tier <> e.division
          AND a.day - e.played <= {RECENT_DAYS} AND a.day - e.earlier <= {SUPPORT_DAYS}
        ORDER BY a.day, a.match_id, a.side
    """)
    for side in ('home', 'away'):
        connection.execute(f"""UPDATE matches AS m SET {side}_tier = d.new_tier
            FROM division_corrections d WHERE m.match_id = d.match_id AND d.side = '{side}'""")
    # A later cup entry must not become evidence for the next cup or the profile.
    connection.execute(f"""
        CREATE TABLE profile_divisions AS
        WITH latest AS (SELECT club, max(day) AS last_played FROM appearances GROUP BY club)
        SELECT c.code, l.division AS tier, l.day
        FROM latest a JOIN clubs c USING(club)
        JOIN (SELECT * FROM league_days QUALIFY row_number() OVER
              (PARTITION BY club ORDER BY day DESC) = 1) l USING(club)
        WHERE l.division IS NOT NULL AND a.last_played - l.day <= {SUPPORT_DAYS}
    """)
    connection.execute("DROP TABLE league_days")
    connection.execute("DROP VIEW appearances")
    sides, matches = connection.execute(
        "SELECT count(*), count(DISTINCT match_id) FROM division_corrections").fetchone()
    return {"matches": matches, "sides": sides}
