# HoopQL

Ask questions about NBA play-by-play data in plain English.

HoopQL turns natural-language questions into queries over possession-level NBA data, with a focus on
lineup-aware advanced stats: on/off splits and WOWY (with or without you) combinations.

> "How do the Warriors do with Curry on the floor and Draymond off?"

## Metrics

- **Offensive rating (ORtg):** points scored per 100 possessions
- **Defensive rating (DRtg):** points allowed per 100 possessions
- **Net rating:** ORtg − DRtg

Each can be filtered to the possessions where any chosen set of players is on or off the court.

## Quick start

Requires [uv](https://docs.astral.sh/uv/) and Python 3.12+.

```bash
uv sync

# 1. Get the 2024-25 possession data (~14 MB) from shufinskiy/nba_data
mkdir -p data/raw && cd data/raw
curl -LO https://github.com/shufinskiy/nba_data/raw/main/datasets/pbpstats_2024.tar.xz
curl -LO https://github.com/shufinskiy/nba_data/raw/main/datasets/pbpstats_po_2024.tar.xz
tar -xJf pbpstats_2024.tar.xz && tar -xJf pbpstats_po_2024.tar.xz && cd ../..

# 2. Build the DuckDB database (data/hoopql.duckdb)
uv run python etl/load_pbpstats.py

# 3. Check the numbers against known results
uv run pytest -q

# 4. Ask a question (needs Claude API access: `ant auth login`, or ANTHROPIC_API_KEY in .env)
uv run python ask.py "Which team had the best net rating in clutch time?"
uv run python ask.py -v "How did the Celtics do against the Knicks?"   # -v shows tool calls
```

The model defaults to `claude-opus-5-5`; set `HOOPQL_MODEL` (e.g. `claude-haiku-5-5`) to try another.

## How it works

- **Data:** `possessions` has one row per possession (offense, defense, points, shots, turnovers,
  score margin, play-by-play text). `team_possessions` shows each possession from both teams' side.
  Lineup columns exist but are empty until the lineup builder is done.
- **Stats (`hoopql/stats.py`):** hand-written, tested functions for team ratings and game logs
  with filters for opponent, dates, quarters and clutch time.
- **Agent (`hoopql/agent.py`):** Claude answers questions by calling those functions, with a
  read-only, sandboxed SQL tool as a fallback. Each question is capped at 6 model turns and a
  token budget.

## Status

Early development: team-level questions work for 2024-25. Roadmap:

1. ✅ Load 2024-25 possession data (from pbpstats files in [shufinskiy/nba_data](https://github.com/shufinskiy/nba_data)) into DuckDB
2. Hand-written, validated stat functions: ✅ team ratings and game logs; next: on/off, WOWY
3. 🚧 LLM agent that answers questions using those functions (with a read-only SQL fallback); built, first live test pending
4. Simple web UI
5. Own lineup/possession builder for 2025-26 and later seasons

## Data

Raw data is not committed to this repo. NBA data is used for non-commercial, educational purposes.
