"""Validated stat functions over the possessions data.

Team-level for now; player on/off and WOWY arrive once lineups are filled in.
All ratings are points per 100 possessions.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass

import duckdb
import pandas as pd

from hoopql.db import connect
from hoopql.teams import ALIASES, TEAMS

SEASONS = ("2024-25",)
SEASON_TYPES = ("Regular Season", "Playoffs")


def resolve_team(name: str) -> str:
    """'Warriors', 'golden state', 'GSW' -> 'GSW'. Raises ValueError if unknown."""
    key = name.strip().lower()
    if key in ALIASES:
        return ALIASES[key]
    matches = {code for alias, code in ALIASES.items() if key in alias}
    if len(matches) == 1:
        return matches.pop()
    raise ValueError(f"Unknown or ambiguous team: {name!r}")


@dataclass
class Filters:
    season: str = "2024-25"
    season_type: str | None = "Regular Season"  # None = regular season + playoffs
    opponent: str | None = None
    date_from: dt.date | None = None
    date_to: dt.date | None = None
    periods: list[int] | None = None  # e.g. [4], or [5, 6] for overtime
    clutch: bool = False  # last 5 min of Q4/OT with margin within 5 at possession start

    def where(self) -> tuple[str, list]:
        """SQL conditions on the team_possessions view, plus parameters."""
        if self.season not in SEASONS:
            raise ValueError(f"season must be one of {SEASONS}")
        clauses, params = ["season = ?"], [self.season]
        if self.season_type:
            if self.season_type not in SEASON_TYPES:
                raise ValueError(f"season_type must be one of {SEASON_TYPES}")
            clauses.append("season_type = ?")
            params.append(self.season_type)
        if self.opponent:
            clauses.append("opponent = ?")
            params.append(resolve_team(self.opponent))
        if self.date_from:
            clauses.append("game_date >= ?")
            params.append(self.date_from)
        if self.date_to:
            clauses.append("game_date <= ?")
            params.append(self.date_to)
        if self.periods:
            clauses.append(f"period IN ({', '.join('?' * len(self.periods))})")
            params.extend(self.periods)
        if self.clutch:
            clauses.append("period >= 4 AND start_clock <= 300 AND abs(team_margin) <= 5")
        return " AND ".join(clauses), params


RATINGS_COLUMNS = {
    "team": "Team tricode",
    "games": "Games with at least one matching possession",
    "off_poss": "Offensive possessions",
    "def_poss": "Defensive possessions",
    "pts_for": "Points scored",
    "pts_against": "Points allowed",
    "off_rtg": "Offensive rating: points scored per 100 offensive possessions",
    "def_rtg": "Defensive rating: points allowed per 100 defensive possessions",
    "net_rtg": "Net rating: off_rtg - def_rtg",
    "pace": "Possessions per 48 minutes (average of offense and defense, regulation games approx.)",
    "efg_pct": "Effective FG%: (FGM + 0.5 * 3PM) / FGA",
    "fg3_pct": "3-point FG%",
    "fg3a_rate": "Share of field-goal attempts that are threes",
    "fta_rate": "Free-throw attempts per field-goal attempt",
    "tov_pct": "Turnovers per 100 offensive possessions",
    "opp_efg_pct": "Opponent effective FG%",
    "opp_tov_pct": "Opponent turnovers per 100 defensive possessions",
}


def team_ratings(
    teams: list[str] | None = None,
    filters: Filters | None = None,
    sort_by: str = "net_rtg",
    con: duckdb.DuckDBPyConnection | None = None,
) -> pd.DataFrame:
    """Offensive/defensive/net rating plus shooting and turnover splits per team."""
    f = filters or Filters()
    con = con or connect()
    where, params = f.where()
    if teams:
        codes = [resolve_team(t) for t in teams]
        where += f" AND team IN ({', '.join('?' * len(codes))})"
        params += codes

    sql = f"""
    SELECT
        team,
        count(DISTINCT game_id)                             AS games,
        count(*) FILTER (WHERE on_offense)                  AS off_poss,
        count(*) FILTER (WHERE NOT on_offense)              AS def_poss,
        sum(pts_for)::BIGINT                                AS pts_for,
        sum(pts_against)::BIGINT                            AS pts_against,
        round(100.0 * sum(pts_for) / nullif(off_poss, 0), 1)     AS off_rtg,
        round(100.0 * sum(pts_against) / nullif(def_poss, 0), 1) AS def_rtg,
        round(off_rtg - def_rtg, 1)                         AS net_rtg,
        round((off_poss + def_poss) / 2.0 / count(DISTINCT game_id), 1) AS pace,
        round(100.0 * sum(fg2m + 1.5 * fg3m) FILTER (WHERE on_offense)
              / nullif(sum(fg2a + fg3a) FILTER (WHERE on_offense), 0), 1)     AS efg_pct,
        round(100.0 * sum(fg3m) FILTER (WHERE on_offense)
              / nullif(sum(fg3a) FILTER (WHERE on_offense), 0), 1)            AS fg3_pct,
        round(100.0 * sum(fg3a) FILTER (WHERE on_offense)
              / nullif(sum(fg2a + fg3a) FILTER (WHERE on_offense), 0), 1)     AS fg3a_rate,
        round(100.0 * sum(fta) FILTER (WHERE on_offense)
              / nullif(sum(fg2a + fg3a) FILTER (WHERE on_offense), 0), 1)     AS fta_rate,
        round(100.0 * sum(turnovers) FILTER (WHERE on_offense) / nullif(off_poss, 0), 1) AS tov_pct,
        round(100.0 * sum(fg2m + 1.5 * fg3m) FILTER (WHERE NOT on_offense)
              / nullif(sum(fg2a + fg3a) FILTER (WHERE NOT on_offense), 0), 1) AS opp_efg_pct,
        round(100.0 * sum(turnovers) FILTER (WHERE NOT on_offense) / nullif(def_poss, 0), 1) AS opp_tov_pct
    FROM team_possessions
    WHERE {where}
    GROUP BY team
    """
    df = con.execute(sql, params).df()
    if sort_by not in df.columns:
        raise ValueError(f"sort_by must be one of {list(df.columns)}")
    ascending = sort_by in ("team", "def_rtg", "opp_efg_pct", "tov_pct")
    return df.sort_values(sort_by, ascending=ascending).reset_index(drop=True)


def game_log(
    team: str,
    filters: Filters | None = None,
    con: duckdb.DuckDBPyConnection | None = None,
) -> pd.DataFrame:
    """One row per game for a team: opponent, score, result and that game's ratings.

    With clutch/period filters, points and ratings cover only those possessions.
    """
    f = filters or Filters()
    con = con or connect()
    where, params = f.where()
    sql = f"""
    SELECT
        game_id, game_date, season_type, opponent,
        sum(pts_for)::BIGINT AS pts_for, sum(pts_against)::BIGINT AS pts_against,
        CASE WHEN sum(pts_for) > sum(pts_against) THEN 'W'
             WHEN sum(pts_for) < sum(pts_against) THEN 'L' ELSE '-' END AS result,
        max(period) > 4 AS overtime,
        round(100.0 * sum(pts_for) / nullif(count(*) FILTER (WHERE on_offense), 0), 1) AS off_rtg,
        round(100.0 * sum(pts_against) / nullif(count(*) FILTER (WHERE NOT on_offense), 0), 1) AS def_rtg
    FROM team_possessions
    WHERE {where} AND team = ?
    GROUP BY game_id, game_date, season_type, opponent
    ORDER BY game_date
    """
    return con.execute(sql, params + [resolve_team(team)]).df()


def team_names() -> dict[str, str]:
    return {code: f"{city} {nick}" for code, (city, nick, *_r) in TEAMS.items()}
