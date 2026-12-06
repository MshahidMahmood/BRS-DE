# BRS-DE
Bostonredsox Data Engineering Take home 
A small pipeline build that pulls MLB data for a date range from the MLB Stats API and Baseball Savant (statcast), cleans it and loads into SQLite.


## Setup
Test with Python 3.11
```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

## How to Run
```bash
python pipeline.py --start 2026-07-01 --end 2026-07-03 --db baseball.db
```
`--db` is optional (default `baseball.db`)
Three days (in the sample range) takes about 2 minutes, mostly due Statcast downloads (limited to one request per game with a 1-second delay, to be polite to Baseball Savant).

Then run the example queries:
```bash
sqlite3 baseball.db < queries.sql
```
The pipeline is safe to rerun: a second run over the same dates produces the same row counts (see "Idempotency" below). The included `baseball.db` was produced with the command above.

## How it works

`pipeline.py` runs in this order:
 
1. **TEAM** – the 30 MLB clubs.
2. **SCHEDULE** – all games in the date range; returns the completed (`Final`) games.
3. **Fetch** box scores, Statcast pitches and transactions into memory, collecting every player ID they reference.
4. **PLAYER** – fetch all referenced players in batches of 50 (`/people?personIds=...`).
5. **Insert** BOX_SCORE and PITCH, then fill Statcast metrics onto pitcher rows in BOX_SCORE.
6. **TRANSACTIONS** – replace the rows for the date range.
 
Players are loaded before the tables that reference them because foreign keys are enforced (`PRAGMA foreign_keys = ON`).

## Table design
 
| Table | One row per | Primary key | Notes |
|---|---|---|---|
| TEAM | MLB team | `team_id` | Name, abbreviation, league, division |
| PLAYER | Player referenced anywhere in the data | `player_id` | Includes minor leaguers from transactions. No team column (see below) |
| SCHEDULE | Game | `game_pk` | Local game date, UTC start time, teams, status, scores, venue |
| BOX_SCORE | Player in a game | `(game_pk, player_id)` | Core batting and pitching totals, plus Statcast pitch count, average and max velocity for pitchers |
| PITCH | Pitch | `(game_pk, at_bat_number, pitch_number)` | Count, pitcher, batter, pitch type, velocity, spin, movement, location, result |
| TRANSACTIONS | Player's part in a transaction | `row_id` (surrogate) | MLB `transaction_id` is kept but is not unique (see below) |
 
Column choices: I kept columns that identify a record, are used by the example queries, or support a data-quality check. Anything derivable from another table (e.g. pitch name from pitch type, game date in PITCH) or that changes over time (a player's current team or active status) was left out.

## Assumptions and data issues
 
**Dates.** SCHEDULE uses the API's `officialDate` (local game date) rather than `gameDate`, which is UTC. Evening games in the Central, Mountain and Pacific time zones have a UTC timestamp on the next day; about 15 of the 36 sample games would land on the wrong date otherwise. The UTC time is kept in a separate column.
 
**Only completed games** get box scores and Statcast data. Postponed or future games are stored in SCHEDULE with NULL scores. The sample range happened to contain no postponements or doubleheaders, so that path is handled but was not exercised by this data.
 
**Box scores.**
- Every rostered player appears in the API response, including those who did not play. Players with no batting and no pitching stats are excluded.
- Batting columns are NULL for players who did not bat and pitching columns are NULL for players who did not pitch, rather than 0, because "did not bat" is not the same as "0 at-bats".
- Pitching uses the API's `outs` field instead of `inningsPitched`, because `"4.2"` means 4⅔ innings, not 4.2.
- `batting_order` is stored as provided: `301` means the 3rd lineup spot, first substitute.
- The response also contains season-to-date stats (`seasonStats`); only the single-game stats are used.
 
**Statcast.**
- Blank values (e.g. `events` is only set on the last pitch of a plate appearance, launch data only on balls in play) are stored as NULL, so pitch metrics are nullable.
- `player_name` in the CSV is ambiguous (it can be the batter or the pitcher depending on the search), so names come from PLAYER via IDs instead.
- Dates were verified in the raw CSV (`2026-07-01`); spreadsheet tools can silently reformat them.
 
**Transactions.**
- `transaction_id` is not unique: both players in a trade share one id (e.g. 924348, Nicolas and Diaz). The table uses a surrogate `row_id` and keeps the MLB id as a column.
- Some rows have no player, e.g. the cash side of the Cosgrove trade (924915). These are kept with NULL `player_id`.
- Most teams in transactions are minor-league or independent clubs that are not in TEAM, so the team columns have no foreign key and the team names are stored directly.
- `fromTeam` is missing for signings and status changes; for those, `toTeam` is simply the team involved.
- Retroactive injured-list moves have an `effective_date` earlier than `transaction_date`; the range filter uses `transaction_date`.
- The source contains apparent duplicates (same player, date, type and description, different ids). They are kept rather than deleted; query 7 surfaces them.
- If the API does not return a referenced player, the transaction is kept with its player name and a NULL `player_id`, rather than dropped.
 
**PLAYER** has no team column, because a player's team changes over time (a player traded in the sample range would otherwise show one team for all games). Team membership comes from BOX_SCORE (per game) and TRANSACTIONS (moves). Height is stored as provided (`6' 3"`).
 
**All-Star Game.** Its teams are not among the 30 clubs in TEAM, so a date range including it would fail the SCHEDULE foreign key. Not handled.

## Idempotency
 
- TEAM, PLAYER, SCHEDULE, BOX_SCORE and PITCH use `INSERT ... ON CONFLICT DO UPDATE` on their primary keys, so reruns update rows instead of duplicating them. (`INSERT OR REPLACE` was avoided because it deletes the old row first, which can trip foreign keys from child tables.)
- TRANSACTIONS has no natural key, so the pipeline deletes the rows in the date range and reinserts them.
- HTTP requests use a timeout and three retries with backoff.

## Data-quality results (sample run, 2026-07-01 to 2026-07-03)
 
| Table | Rows |
|---|---|
| TEAM | 30 |
| PLAYER | 712 |
| SCHEDULE | 36 (all final; matches the API's `totalGames`) |
| BOX_SCORE | 1,060 |
| PITCH | 10,729 |
| TRANSACTIONS | 144 |
 
- **Scores:** for all 36 games, the final score in SCHEDULE equals the runs summed from player rows in BOX_SCORE (query 2 returns no rows).
- **Pitch counts:** the box score pitch count matches the Statcast pitch count for every pitcher appearance except 11. In every mismatch Statcast is higher, by 1 to 4 pitches, 24 in total. All 24 extra rows are `automatic_ball` (22) or `automatic_strike` (2), i.e. pitch-timer violations, which Statcast records in the pitch sequence but the box score does not count as pitches. They have no release speed because no pitch was thrown.
- **Duplicates:** 5 apparent duplicate transactions (Scherzer, Barlow, Montgomery, Núñez, Sogard).
- **Players:** every player referenced in box scores and Statcast was returned by the people endpoint.

## Example queries (`queries.sql`)
 
1. Row counts per table.
2. SCHEDULE scores vs. runs summed from BOX_SCORE (consistency check).
3. Pitchers whose box score and Statcast pitch counts differ (reconciliation).
4. Full box score for one game (Nationals at Red Sox, July 1) with Statcast metrics. Returns nothing if the run's range excludes that date.
5. Ten fastest pitches in the range.
6. Trades, showing both sides sharing one `transaction_id`.
7. Likely duplicate transactions.

## What I'd do with more time
 
- Cache raw API responses to disk, so reruns and debugging don't re-download everything.
- Add tests for the parsing logic (box score rows, Statcast cleanup, transaction edge cases).
- Convert height to inches and add pitch-type counts to BOX_SCORE.
- Handle All-Star Game teams and verify the postponement and doubleheader paths with a date range that contains them.
- Look into outliers such as a 103 mph pitch classified as a cutter.
- Incremental scheduled loads, and Postgres instead of SQLite for a shared environment.
- The optional MLB Trade Rumors and Retrosheet extensions were not attempted, to stay within the time limit.

