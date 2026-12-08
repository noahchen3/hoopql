"""Load pbpstats possession CSVs (from shufinskiy/nba_data) into DuckDB.

The pbpstats files have one row per event, grouped by possession, with no lineup
information. This builds the final `possessions` table with the lineup columns
(off_players / def_players) left NULL; a later lineup builder fills them in.

Usage:
    uv run python etl/load_pbpstats.py            # 2024-25 regular season + playoffs
"""

from __future__ import annotations

import sys
from pathlib import Path

import duckdb
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from hoopql.db import DB_PATH  # noqa: E402
from hoopql.teams import TEAMS  # noqa: E402

RAW = ROOT / "data" / "raw"

SOURCES = [
    # (file, season, season_type)
    ("pbpstats_2024.csv", "2024-25", "Regular Season"),
    ("pbpstats_po_2024.csv", "2024-25", "Playoffs"),
]

POSSESSION_KEY = ["GAMEID", "PERIOD", "STARTTIME", "ENDTIME", "OPPONENT", "STARTSCOREDIFFERENTIAL", "EVENTS"]


def clock_to_seconds(clock: pd.Series) -> pd.Series:
    """'MM:SS' remaining in period -> seconds remaining."""
    mm = clock.str.slice(0, 2).astype(int)
    ss = clock.str.slice(3, 5).astype(int)
    return mm * 60 + ss


def parse_free_throws(events: str) -> list[tuple[str, bool, bool]]:
    """Free throws in a possession's event text as (shooter, made, technical).

    e.g. 'MISS Okongwu Free Throw 1 of 2' -> ('Okongwu', False, False)
    """
    fts = []
    for line in events.split("\n"):
        if "Free Throw" not in line:
            continue
        made = not line.startswith("MISS")
        shooter = line.removeprefix("MISS ").split(" Free Throw")[0].strip()
        fts.append((shooter, made, "Free Throw Technical" in line))
    return fts


def attribute_free_throws(p: pd.DataFrame) -> pd.DataFrame:
    """Split each possession's made/attempted FTs between offense and defense.

    Technical free throws can be shot by the defending team. A shooter's team is
    looked up from the non-technical free throws they shot in the same game
    (those always belong to the possession's offense). If the shooter has none,
    the score margin at the start of the next possession decides.

    `p` must already be sorted in game order.
    """
    parsed = p["EVENTS"].map(parse_free_throws).tolist()
    games, offs = p["GAMEID"].tolist(), p["off_team"].tolist()
    margins = p["STARTSCOREDIFFERENTIAL"].tolist()
    fg_pts = (2 * p["FG2M"] + 3 * p["FG3M"]).tolist()

    votes: dict[tuple[int, str], dict[str, int]] = {}
    for game, off, fts in zip(games, offs, parsed):
        for shooter, _made, technical in fts:
            if not technical:
                team_votes = votes.setdefault((game, shooter), {})
                team_votes[off] = team_votes.get(off, 0) + 1
    shooter_team = {k: max(v, key=v.get) for k, v in votes.items()}

    off_ftm, off_fta, def_ftm, def_fta = [], [], [], []
    for i, (game, off, fts) in enumerate(zip(games, offs, parsed)):
        om = oa = dm = da = 0
        unknown_made = unknown_att = 0
        for shooter, made, technical in fts:
            team = shooter_team.get((game, shooter)) if technical else off
            if team is None:
                unknown_att += 1
                unknown_made += made
            elif team == off:
                oa += 1
                om += made
            else:
                da += 1
                dm += made
        if unknown_att:
            # Actual change in offense's margin, from the next possession's start
            to_defense = False
            if i + 1 < len(games) and games[i + 1] == game:
                nxt = margins[i + 1] if offs[i + 1] == off else -margins[i + 1]
                delta = nxt - margins[i]
                to_defense = delta == fg_pts[i] + om - dm - unknown_made and unknown_made > 0
            if to_defense:
                da += unknown_att
                dm += unknown_made
            else:
                oa += unknown_att
                om += unknown_made
        off_ftm.append(om)
        off_fta.append(oa)
        def_ftm.append(dm)
        def_fta.append(da)
    p["ftm"], p["fta"], p["def_ftm"], p["def_fta"] = off_ftm, off_fta, def_ftm, def_fta
    return p


def build_possessions(path: Path, season: str, season_type: str) -> pd.DataFrame:
    rows = pd.read_csv(path, low_memory=False)
    rows["EVENTS"] = rows["EVENTS"].fillna("")
    p = rows.drop_duplicates(POSSESSION_KEY).copy()

    teams_by_game = rows.groupby("GAMEID")["OPPONENT"].unique()
    bad = teams_by_game[teams_by_game.map(len) != 2]
    if len(bad):
        raise ValueError(f"Games without exactly two teams: {list(bad.index)[:5]}")
    p["off_team"] = [
        next(t for t in teams_by_game[g] if t != opp) for g, opp in zip(p["GAMEID"], p["OPPONENT"])
    ]

    p["start_clock"] = clock_to_seconds(p["STARTTIME"])
    p["end_clock"] = clock_to_seconds(p["ENDTIME"])
    p = p.sort_values(
        ["GAMEID", "PERIOD", "start_clock", "end_clock"], ascending=[True, True, False, False]
    ).reset_index(drop=True)
    p["poss_num"] = p.groupby("GAMEID").cumcount() + 1

    p = attribute_free_throws(p)
    p["points"] = 2 * p["FG2M"] + 3 * p["FG3M"] + p["ftm"]
    p["def_points"] = p["def_ftm"]

    out = pd.DataFrame(
        {
            "game_id": p["GAMEID"].map(lambda g: f"{int(g):010d}"),
            "season": season,
            "season_type": season_type,
            "game_date": pd.to_datetime(p["GAMEDATE"]).dt.date,
            "poss_num": p["poss_num"],
            "period": p["PERIOD"],
            "start_clock": p["start_clock"],
            "end_clock": p["end_clock"],
            "off_team": p["off_team"],
            "def_team": p["OPPONENT"],
            "points": p["points"],
            "def_points": p["def_points"],
            "start_margin": p["STARTSCOREDIFFERENTIAL"],
            "start_type": p["STARTTYPE"],
            "fg2a": p["FG2A"],
            "fg2m": p["FG2M"],
            "fg3a": p["FG3A"],
            "fg3m": p["FG3M"],
            "fta": p["fta"],
            "ftm": p["ftm"],
            "turnovers": p["TURNOVERS"],
            "off_rebounds": p["OFFENSIVEREBOUNDS"],
            "shooting_fouls_drawn": p["SHOOTINGFOULSDRAWN"],
            "events": p["EVENTS"].str.rstrip("\n"),
        }
    )
    return out


SCHEMA = """
CREATE OR REPLACE TABLE teams (
    team         VARCHAR PRIMARY KEY,  -- tricode, e.g. 'GSW'
    city         VARCHAR,
    nickname     VARCHAR,
    conference   VARCHAR,
    division     VARCHAR
);

CREATE OR REPLACE TABLE possessions (
    game_id       VARCHAR,     -- NBA game id, e.g. '0022400001'
    season        VARCHAR,     -- '2024-25'
    season_type   VARCHAR,     -- 'Regular Season' | 'Playoffs'
    game_date     DATE,
    poss_num      INTEGER,     -- order within game (1 = first possession)
    period        INTEGER,     -- 1-4, 5+ = overtime
    start_clock   INTEGER,     -- seconds remaining in period at possession start
    end_clock     INTEGER,
    off_team      VARCHAR,
    def_team      VARCHAR,
    points        INTEGER,     -- points scored by off_team on this possession
    def_points    INTEGER,     -- points scored by def_team during it (technical FTs)
    start_margin  INTEGER,     -- off_team score minus def_team score at start
    start_type    VARCHAR,     -- how the possession began, e.g. 'Off Steal'
    fg2a INTEGER, fg2m INTEGER, fg3a INTEGER, fg3m INTEGER,
    fta INTEGER, ftm INTEGER,
    turnovers INTEGER, off_rebounds INTEGER, shooting_fouls_drawn INTEGER,
    events        VARCHAR,     -- play-by-play text, one event per line
    off_players   INTEGER[5],  -- player ids on court for off_team (NULL until lineup builder)
    def_players   INTEGER[5]   -- player ids on court for def_team (NULL until lineup builder)
);

-- Every possession twice: once from each team's point of view.
CREATE OR REPLACE VIEW team_possessions AS
SELECT
    p.*,
    t.team,
    CASE WHEN p.off_team = t.team THEN p.def_team ELSE p.off_team END AS opponent,
    p.off_team = t.team AS on_offense,
    CASE WHEN p.off_team = t.team THEN p.points ELSE p.def_points END AS pts_for,
    CASE WHEN p.off_team = t.team THEN p.def_points ELSE p.points END AS pts_against,
    CASE WHEN p.off_team = t.team THEN p.start_margin ELSE -p.start_margin END AS team_margin
FROM possessions p
JOIN teams t ON t.team IN (p.off_team, p.def_team);

CREATE OR REPLACE VIEW team_games AS
SELECT
    game_id, season, season_type, game_date, team, any_value(opponent) AS opponent,
    sum(pts_for)::BIGINT AS pts_for, sum(pts_against)::BIGINT AS pts_against,
    CASE WHEN sum(pts_for) > sum(pts_against) THEN 'W' ELSE 'L' END AS result,
    max(period) > 4 AS overtime,
    count(*) FILTER (WHERE on_offense) AS off_poss,
    count(*) FILTER (WHERE NOT on_offense) AS def_poss
FROM team_possessions
GROUP BY game_id, season, season_type, game_date, team;
"""


def main() -> None:
    frames = []
    for file, season, season_type in SOURCES:
        path = RAW / file
        if not path.exists():
            sys.exit(f"Missing {path}. Download and unpack it from shufinskiy/nba_data first.")
        df = build_possessions(path, season, season_type)
        print(f"{file}: {df.game_id.nunique()} games, {len(df):,} possessions")
        frames.append(df)
    poss = pd.concat(frames, ignore_index=True)

    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect(str(DB_PATH))
    con.execute(SCHEMA)
    teams_df = pd.DataFrame(
        [(code, *vals) for code, vals in TEAMS.items()],
        columns=["team", "city", "nickname", "conference", "division"],
    )
    con.execute("INSERT INTO teams SELECT * FROM teams_df")
    con.execute("INSERT INTO possessions BY NAME SELECT * FROM poss")
    n = con.execute("SELECT count(*) FROM possessions").fetchone()[0]
    con.close()
    print(f"Wrote {n:,} possessions to {DB_PATH.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
