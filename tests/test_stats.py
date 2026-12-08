"""Regression tests against known 2024-25 results. Requires data/hoopql.duckdb."""

import pytest

from hoopql import stats
from hoopql.db import connect
from hoopql.sql_tool import SQLError, run_select

# 2025 NBA Finals, OKC vs IND (OKC score, IND score)
FINALS = [(110, 111), (123, 107), (107, 116), (111, 104), (120, 109), (91, 108), (103, 91)]


@pytest.fixture(scope="module")
def con():
    return connect()


def test_game_counts(con):
    rows = dict(con.execute("SELECT season_type, count(DISTINCT game_id) FROM possessions GROUP BY 1").fetchall())
    assert rows == {"Regular Season": 1230, "Playoffs": 84}


def test_no_tied_games(con):
    assert con.execute("SELECT count(*) FROM team_games WHERE pts_for = pts_against").fetchone()[0] == 0


def test_every_team_played_82(con):
    g = stats.team_ratings(con=con)
    assert len(g) == 30 and (g.games == 82).all()


def test_finals_scores(con):
    log = stats.game_log("OKC", stats.Filters(season_type="Playoffs", opponent="IND"), con=con)
    assert list(zip(log.pts_for, log.pts_against)) == FINALS


def test_top_net_ratings(con):
    top = stats.team_ratings(con=con).head(3)
    assert list(top.team) == ["OKC", "CLE", "BOS"]
    assert top.net_rtg.iloc[0] == pytest.approx(12.4, abs=0.5)


def test_team_resolution():
    assert stats.resolve_team("Warriors") == "GSW"
    assert stats.resolve_team("golden state") == "GSW"
    assert stats.resolve_team("sixers") == "PHI"
    with pytest.raises(ValueError):
        stats.resolve_team("Sonics")


@pytest.mark.parametrize(
    "query",
    [
        "select * from read_csv('/etc/passwd')",
        "select * from 'data/raw/pbpstats_2024.csv'",
        "select 1; drop table teams",
        "delete from teams",
    ],
)
def test_sql_sandbox_blocks(query):
    with pytest.raises(SQLError):
        run_select(query)


def test_sql_row_cap():
    df, truncated = run_select("select * from team_games")
    assert len(df) == 200 and truncated
