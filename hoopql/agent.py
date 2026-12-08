"""HoopQL agent: answers NBA questions in plain English using validated stat tools.

Uses the Claude Messages API tool runner. Each question runs a short loop:
Claude picks a tool (team_ratings, game_log, or read-only SQL), reads the
result, and writes the answer. Token usage is tracked so callers can cap it.
"""

from __future__ import annotations

import datetime as dt
import json
import os
from dataclasses import dataclass, field

import anthropic
import pandas as pd
from anthropic import beta_tool

from hoopql import stats
from hoopql.sql_tool import SQLError, run_select

DEFAULT_MODEL = os.environ.get("HOOPQL_MODEL", "claude-opus-5-5")
MAX_TOOL_ROUNDS = 6  # model turns per question
MAX_OUTPUT_TOKENS = 4000  # per model turn
DEFAULT_TOKEN_BUDGET = 60_000  # total tokens (input + output) per question

# Models that support the server-side refusal fallback parameter
_FALLBACK_MODELS = {"claude-opus-5-5", "claude-sonnet-5-5", "claude-fable-5-2"}

# $ per million tokens (input, output, cache read), for cost estimates only
PRICES = {
    "claude-opus-5-5": (4.00, 20.00, 0.20),
    "claude-sonnet-5-5": (2.00, 10.00, 0.10),
    "claude-haiku-5-5": (0.10, 0.50, 0.01),
}

SYSTEM_PROMPT = """\
You are HoopQL, an NBA analytics assistant. You answer questions about NBA games using \
possession-level play-by-play data and the tools provided. Never answer from memory: every \
number in your answer must come from a tool result.

## Data available
- Season: 2024-25 only (Regular Season: 1,230 games, Oct 22 2024 - Apr 13 2025; \
Playoffs: 84 games, Apr 19 - Jun 22 2025). Play-in games and the NBA Cup final are not included.
- Team level only. There is NO player or lineup data yet, so on/off, WOWY, and individual \
player stats cannot be answered. If asked, say that player and lineup stats are coming soon, \
and offer the closest team-level answer if one makes sense.
- Teams are identified by tricode (OKC, GSW, LAL, ...). The tools accept names like "Warriors".

## Definitions
- Offensive rating (off_rtg): points scored per 100 possessions. Defensive rating (def_rtg): \
points allowed per 100 possessions. Net rating = off_rtg - def_rtg.
- Clutch: last 5 minutes of the 4th quarter or overtime, with the score within 5 points.
- Pace here: possessions per game (average of offensive and defensive possessions).

## How to work
- Prefer team_ratings and game_log; they are validated. Use run_sql only for questions they \
cannot express (e.g. custom splits, streaks, quarter-by-quarter breakdowns).
- Interpret dates in the 2024-25 season (e.g. "after the All-Star break" = from 2025-02-19; \
"in January" = 2025-01-01 to 2025-01-31). State the date range you used.
- Default to the regular season unless the question mentions the playoffs.
- Always report possession counts alongside ratings. If a split has fewer than 200 possessions, \
warn that the sample is small.
- Be concise: lead with the direct answer, then a short table or a few bullets. Use markdown.
"""

SQL_SCHEMA_HELP = """\
DuckDB SQL. Tables/views:
- team_possessions (view; every possession appears twice, once per team): game_id, season \
('2024-25'), season_type ('Regular Season'|'Playoffs'), game_date (DATE), poss_num (order in \
game), period (1-4, 5+ = OT), start_clock / end_clock (seconds remaining in period), team, \
opponent, on_offense (BOOL), pts_for, pts_against (points scored/allowed on this possession), \
team_margin (team score minus opponent at possession start), start_type (e.g. 'Off Steal', \
'Off Dead Ball', 'Off Arc 3 Miss'), fg2a, fg2m, fg3a, fg3m, fta, ftm, turnovers, off_rebounds \
(offense's stats on the possession), events (play-by-play text).
- team_games (view, one row per team per game): game_id, season, season_type, game_date, team, \
opponent, pts_for, pts_against, result ('W'|'L'), overtime, off_poss, def_poss.
- teams: team, city, nickname, conference ('East'|'West'), division.
Ratings: 100.0 * sum(pts_for) / count(*) FILTER (WHERE on_offense) for offense; \
100.0 * sum(pts_against) / count(*) FILTER (WHERE NOT on_offense) for defense.
Only a single read-only SELECT is allowed; results are capped at 200 rows."""


def _df_to_text(df: pd.DataFrame, truncated: bool = False) -> str:
    if df.empty:
        return "No rows matched."
    text = df.to_csv(index=False)
    if truncated:
        text += f"\n(Only the first {len(df)} rows are shown.)"
    return text


def _filters(
    season_type: str | None,
    opponent: str | None,
    date_from: str | None,
    date_to: str | None,
    periods: list[int] | None,
    clutch: bool,
) -> stats.Filters:
    if season_type in (None, "", "Both", "both", "All", "all"):
        st = None if season_type else "Regular Season"
    else:
        st = season_type
    return stats.Filters(
        season_type=st,
        opponent=opponent or None,
        date_from=dt.date.fromisoformat(date_from) if date_from else None,
        date_to=dt.date.fromisoformat(date_to) if date_to else None,
        periods=periods or None,
        clutch=clutch,
    )


@dataclass
class ToolCall:
    name: str
    input: dict
    result: pd.DataFrame | None = None
    error: str | None = None


@dataclass
class AgentResult:
    question: str
    answer: str
    tool_calls: list[ToolCall] = field(default_factory=list)
    model: str = DEFAULT_MODEL
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    stopped_reason: str | None = None  # set when the budget or round cap cut it short

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens + self.cache_read_tokens + self.cache_write_tokens

    @property
    def est_cost_usd(self) -> float | None:
        p = PRICES.get(self.model)
        if not p:
            return None
        inp, out, cached = p
        return (
            (self.input_tokens + 1.25 * self.cache_write_tokens) * inp
            + self.output_tokens * out
            + self.cache_read_tokens * cached
        ) / 1e6


def _make_tools(calls: list[ToolCall]):
    """Tool functions bound to a per-question log of calls (for display/debugging)."""

    def record(name: str, inputs: dict, fn):
        call = ToolCall(name=name, input={k: v for k, v in inputs.items() if v not in (None, [], False, "")})
        calls.append(call)
        try:
            df, truncated = fn()
            call.result = df
            return _df_to_text(df, truncated)
        except (ValueError, SQLError) as e:
            call.error = str(e)
            return f"Error: {e}"

    @beta_tool
    def team_ratings(
        teams: list[str] | None = None,
        season_type: str = "Regular Season",
        opponent: str | None = None,
        date_from: str | None = None,
        date_to: str | None = None,
        periods: list[int] | None = None,
        clutch: bool = False,
        sort_by: str = "net_rtg",
        limit: int = 30,
    ) -> str:
        """Team offensive, defensive and net ratings with shooting and turnover splits, 2024-25.

        Returns one row per team with: games, off_poss, def_poss, pts_for, pts_against, off_rtg,
        def_rtg, net_rtg, pace, efg_pct, fg3_pct, fg3a_rate, fta_rate, tov_pct, opp_efg_pct,
        opp_tov_pct. Omit `teams` to rank the whole league.

        Args:
            teams: Team names or tricodes to include, e.g. ["Warriors", "LAL"]. Omit for all teams.
            season_type: "Regular Season", "Playoffs", or "Both".
            opponent: Only games against this team.
            date_from: First game date to include, YYYY-MM-DD.
            date_to: Last game date to include, YYYY-MM-DD.
            periods: Only these periods, e.g. [4] for 4th quarters, [5, 6] for overtime.
            clutch: Only clutch possessions (last 5 min of Q4/OT, margin within 5).
            sort_by: Column to rank by, e.g. "net_rtg", "off_rtg", "def_rtg" (lower is better), "pace".
            limit: Maximum number of teams to return.
        """
        inputs = {k: v for k, v in locals().items() if not callable(v)}

        def run():
            f = _filters(season_type, opponent, date_from, date_to, periods, clutch)
            df = stats.team_ratings(teams, f, sort_by=sort_by)
            return df.head(limit), False

        return record("team_ratings", inputs, run)

    @beta_tool
    def game_log(
        team: str,
        season_type: str = "Regular Season",
        opponent: str | None = None,
        date_from: str | None = None,
        date_to: str | None = None,
        periods: list[int] | None = None,
        clutch: bool = False,
    ) -> str:
        """Game-by-game results for one team in 2024-25: date, opponent, score, W/L, overtime,
        and that game's offensive/defensive rating.

        With `periods` or `clutch`, points and ratings cover only those possessions.

        Args:
            team: Team name or tricode, e.g. "Celtics" or "BOS".
            season_type: "Regular Season", "Playoffs", or "Both".
            opponent: Only games against this team.
            date_from: First game date to include, YYYY-MM-DD.
            date_to: Last game date to include, YYYY-MM-DD.
            periods: Only these periods, e.g. [4].
            clutch: Only clutch possessions.
        """
        inputs = {k: v for k, v in locals().items() if not callable(v)}

        def run():
            f = _filters(season_type, opponent, date_from, date_to, periods, clutch)
            return stats.game_log(team, f), False

        return record("game_log", inputs, run)

    @beta_tool
    def run_sql(query: str) -> str:
        """Run one read-only DuckDB SELECT query for questions the other tools cannot answer.

        Args:
            query: A single SELECT statement over team_possessions, team_games, or teams.
        """
        return record("run_sql", {"query": query}, lambda: run_select(query))

    run_sql.description = (run_sql.description or "") + "\n\n" + SQL_SCHEMA_HELP
    return [team_ratings, game_log, run_sql]


def ask(
    question: str,
    model: str = DEFAULT_MODEL,
    token_budget: int = DEFAULT_TOKEN_BUDGET,
    client: anthropic.Anthropic | None = None,
) -> AgentResult:
    """Answer one question. Stops early if the question uses more than `token_budget` tokens."""
    client = client or anthropic.Anthropic()
    calls: list[ToolCall] = []
    result = AgentResult(question=question, answer="", tool_calls=calls, model=model)

    extra = {}
    if model in _FALLBACK_MODELS:
        extra = {"betas": ["server-side-fallback-2026-07-01"], "fallbacks": "default"}

    runner = client.beta.messages.tool_runner(
        model=model,
        max_tokens=MAX_OUTPUT_TOKENS,
        max_iterations=MAX_TOOL_ROUNDS,
        system=SYSTEM_PROMPT,
        tools=_make_tools(calls),
        cache_control={"type": "ephemeral"},
        output_config={"effort": "medium"},
        messages=[{"role": "user", "content": question}],
        **extra,
    )

    last = None
    for message in runner:
        last = message
        u = message.usage
        result.input_tokens += u.input_tokens or 0
        result.output_tokens += u.output_tokens or 0
        result.cache_read_tokens += getattr(u, "cache_read_input_tokens", 0) or 0
        result.cache_write_tokens += getattr(u, "cache_creation_input_tokens", 0) or 0
        if result.total_tokens > token_budget and message.stop_reason == "tool_use":
            result.stopped_reason = "token_budget"
            break

    if last is None:
        result.answer = "No response from the model."
        return result
    if last.stop_reason == "refusal":
        result.stopped_reason = "refusal"
        result.answer = "Sorry, I can't help with that question."
        return result

    text = "\n".join(b.text for b in last.content if b.type == "text").strip()
    if result.stopped_reason == "token_budget":
        text = (text + "\n\n" if text else "") + "_Stopped: this question hit its token limit._"
    elif last.stop_reason == "tool_use":
        result.stopped_reason = "max_rounds"
        text = (text + "\n\n" if text else "") + "_Stopped: this question needed too many steps._"
    elif last.stop_reason == "max_tokens":
        result.stopped_reason = "max_tokens"
    result.answer = text or "(No answer text returned.)"
    return result


def tool_calls_json(result: AgentResult) -> str:
    return json.dumps([{"tool": c.name, "input": c.input, "error": c.error} for c in result.tool_calls], indent=2)
