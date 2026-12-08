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

## Status

Early development. Roadmap:

1. Load 2024-25 possession data (from pbpstats files in [shufinskiy/nba_data](https://github.com/shufinskiy/nba_data)) into DuckDB
2. Hand-written, validated stat functions (team ratings, on/off, WOWY)
3. LLM agent that answers questions using those functions (with a read-only SQL fallback)
4. Simple web UI
5. Own lineup/possession builder for 2025-26 and later seasons

## Data

Raw data is not committed to this repo. NBA data is used for non-commercial, educational purposes.
