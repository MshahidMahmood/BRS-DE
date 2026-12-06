import argparse
import logging
import sqlite3
import time
from datetime import date
from pathlib import Path
import requests
import io 
import pandas as pd

STATS_API = "https://statsapi.mlb.com/api/v1"
SCHEMA_PATH = Path(__file__).parent / "schema.sql"

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("pipeline")

session = requests.Session()

#setup the argument parser and database connection
def parse_args():
    parser = argparse.ArgumentParser(description="Loading MLB Data from a date range into a SQLite database")
    parser.add_argument("--start", required=True, type = date.fromisoformat ,help="Start date in YYYY-MM-DD format")
    parser.add_argument("--end", required=True, type = date.fromisoformat ,help="End date in YYYY-MM-DD format")
    parser.add_argument("--db", default = "baseball.db" , help="Path to the SQLite database file")
    args = parser.parse_args()
    if args.start > args.end:
        parser.error("Start date must be before or equal to end date")
    return args

def connect_db(db_path):
    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.executescript(SCHEMA_PATH.read_text())
    return conn

#HTTP

def fetch(url, tries=3):
    for i in range(tries):
        try:
            response = session.get(url, timeout=30)
            response.raise_for_status()
            return response
        except requests.RequestException as e:
            log.warning("Request failed (%s), attempt %d/%d: %s", e, i + 1, tries, url)
            if i == tries - 1:
                raise
            time.sleep(2 ** i)

def get_json(url):
    return fetch(url).json()

def upsert(conn, table, columns, key_columns, rows):
    if not rows:
        return
    placeholders = ", ".join("?" * len(columns))
    updates = ", ".join(f"{col}=excluded.{col}" for col in columns if col not in key_columns)
    sql = f"""
    INSERT INTO {table} ({', '.join(columns)})
    VALUES ({placeholders})
    ON CONFLICT ({', '.join(key_columns)}) DO UPDATE SET {updates};
    """
    conn.executemany(sql, rows)

#loaders

def load_teams(conn):
    """Load all teams from the MLB API into the TEAM table."""
    data = get_json(f"{STATS_API}/teams?sportId=1")
    rows = [
        (
            t["id"],
            t["name"],
            t.get("abbreviation"),
            t.get("league", {}).get("id"),
            t.get("league", {}).get("name"),
            t.get("division", {}).get("id"),
            t.get("division", {}).get("name"),
        )
        for t in data["teams"]
    ]
    upsert(conn, "TEAM", ["team_id", "name", "abbreviation", "league_id", "league_name", "division_id", "division_name"],
           ["team_id"], rows)   
    log.info("TEAM: %d rows", len(rows))

def load_players(conn, player_ids, batch_size=50):
    """Fetch every referenced player, in batches, and upsert into PLAYER."""
    ids = sorted(player_ids)
    rows = []
    for i in range(0, len(ids), batch_size):
        batch = ",".join(str(pid) for pid in ids[i:i + batch_size])
        data = get_json(f"{STATS_API}/people?personIds={batch}")
        for p in data.get("people", []):
            rows.append((
                p["id"],
                p["fullName"],
                p.get("birthDate"),
                p.get("height"),
                p.get("weight"),
                p.get("primaryPosition", {}).get("abbreviation"),
                p.get("batSide", {}).get("code"),
                p.get("pitchHand", {}).get("code"),
                p.get("mlbDebutDate"),
            ))
    upsert(conn, "PLAYER", ["player_id", "full_name", "birth_date", "height", "weight", "primary_position", "bat_side", "pitch_hand", "mlb_debut_date"],
           ["player_id"], rows)
    missing = set(ids) - {r[0] for r in rows}
    if missing:
        log.warning("PLAYER: %d IDs not returned by the API: %s", len(missing), sorted(missing))
    log.info("PLAYER: %d rows", len(rows))
    return {r[0] for r in rows}

def load_schedule(conn, start_date, end_date):
    """Load games for the date range; return game_pks of completed games."""
    url = f"{STATS_API}/schedule?sportId=1&startDate={start_date}&endDate={end_date}"
    data = get_json(url)
    rows = []
    final_game_pks = []
    for date_info in data.get("dates", []):
        for game in date_info.get("games", []):
            away, home = game["teams"]["away"], game["teams"]["home"]
            status = game["status"]["detailedState"]
            rows.append((
                game["gamePk"],
                game["officialDate"],
                game["gameDate"],
                int(game["season"]),
                game.get("gameType"),
                status,
                home["team"]["id"],
                away["team"]["id"],
                home.get("score"),
                away.get("score"),
                game.get("venue", {}).get("name"),
                game.get("doubleHeader"),
                game.get("gameNumber"),
            ))
            if status == "Final":
                final_game_pks.append(game["gamePk"])
    upsert(conn, "SCHEDULE",
           ["game_pk", "game_date", "game_date_time_utc", "season", "game_type", "status",
            "home_team_id", "away_team_id", "home_team_score", "away_team_score",
            "venue_name", "double_header", "game_number"],
           ["game_pk"], rows)
    log.info("SCHEDULE: %d games (API reported %s), %d final",
             len(rows), data.get("totalGames"), len(final_game_pks))
    return final_game_pks

def stat(group, key):
    """ return a stat from a batting/pitching dictionary, or None if not present """
    return group.get(key) if group else None

def fetch_boxscore(game_pks):
    """Fetch box scores for the given games; return BOX_SCORE rows and the set of player IDs seen."""
    rows, player_ids = [], set()
    for game_pk in game_pks:
        box = get_json(f"{STATS_API}/game/{game_pk}/boxscore")
        for side in ["home", "away"]:
            team = box["teams"][side]
            for p in team["players"].values():
                bat, pit = p["stats"]["batting"], p["stats"]["pitching"]
                if not bat and not pit:
                    continue  # rostered but didn't play
                player_id = p["person"]["id"]
                player_ids.add(player_id)
                order = p.get("battingOrder")
                rows.append((
                    game_pk, player_id, team["team"]["id"],
                    p["position"]["abbreviation"],
                    int(order) if order else None,
                    stat(bat, "atBats"), stat(bat, "runs"), stat(bat, "hits"),
                    stat(bat, "homeRuns"), stat(bat, "rbi"),
                    stat(bat, "baseOnBalls"), stat(bat, "strikeOuts"),
                    stat(pit, "outs"), stat(pit, "hits"), stat(pit, "runs"),
                    stat(pit, "earnedRuns"), stat(pit, "baseOnBalls"),
                    stat(pit, "strikeOuts"), stat(pit, "numberOfPitches"),
                ))
    log.info("BOX_SCORE: fetched %d player-game rows from %d games", len(rows), len(game_pks))
    return rows, player_ids

BOX_SCORE_COLUMNS = [
    "game_pk", "player_id", "team_id", "position", "batting_order",
    "at_bats", "runs", "hits", "home_runs", "rbi",
    "walks", "strikeouts",
    "outs_pitched", "hits_allowed", "runs_allowed", "earned_runs",
    "walks_allowed", "strikeouts_pitched", "pitches_thrown"
]

STATCAST_URL = "https://baseballsavant.mlb.com/statcast_search/csv?all=true&type=details&game_pk={}"
PITCH_COLUMNS = [
    "game_pk", "at_bat_number", "pitch_number", "inning", "inning_topbot",
    "outs_when_up", "balls", "strikes", "pitcher_id", "batter_id",
    "p_throws", "stand", "pitch_type", "release_speed", "release_spin_rate",
    "release_extension", "pfx_x", "pfx_z", "plate_x", "plate_z",
    "type", "description", "events",
]

def fetch_pitches (game_pks):
    """Fetch pitch-level data for the given games; return PITCH rows."""
    frames = []
    for game_pk in game_pks:
        text = fetch(STATCAST_URL.format(game_pk)).text
        df = pd.read_csv(io.StringIO(text)) if text.strip() else pd.DataFrame()
        if df.empty:
            log.warning("STATCAST: no data returned for game %d", game_pk)
            continue
        frames.append(df)
        time.sleep(1)  # avoid rate limiting
    if not frames:
        return [], set()

    df = pd.concat(frames, ignore_index=True)
    df = df.rename(columns={
        "pitcher": "pitcher_id",
        "batter": "batter_id",})
    df = df.reindex(columns=PITCH_COLUMNS)
    df = df.drop_duplicates(subset=["game_pk", "at_bat_number", "pitch_number"])

    player_ids = set(df["pitcher_id"].dropna().astype(int)) | set(df["batter_id"].dropna().astype(int))
    rows = df.astype(object).where(df.notna(), None).values.tolist()
    log.info("STATCAST: fetched %d pitch rows from %d games", len(rows), len(game_pks))
    return rows, player_ids

def update_statcast_metrics(conn):
    """"Fill statcast metrics for all pitches in the PITCH table that are missing them."""
    conn.execute("""
        UPDATE BOX_SCORE
        SET sc_pitch_count =  agg.n,
            sc_avg_velo = agg.avg_velo,
            sc_max_velo = agg.max_velo
    FROM (
        SELECT game_pk, pitcher_id,
               COUNT(*) AS n,
               ROUND(AVG(release_speed), 1) AS avg_velo,
               MAX(release_speed) AS max_velo
        FROM PITCH
        GROUP BY game_pk, pitcher_id
    ) AS agg
    WHERE BOX_SCORE.game_pk = agg.game_pk AND BOX_SCORE.player_id = agg.pitcher_id
    """)
    mismatches = conn.execute("""
        SELECT COUNT(*)
        FROM BOX_SCORE
        WHERE pitches_thrown IS NOT NULL AND (sc_pitch_count IS NULL OR sc_pitch_count != pitches_thrown) 
        """).fetchone()[0]
    if mismatches:
        log.warning("STATCAST: %d BOX_SCORE rows have mismatched pitch counts", mismatches)


TRANSACTION_COLUMNS = [
    "transaction_id", "player_id", "player_name",
    "from_team_id", "from_team_name", "to_team_id", "to_team_name",
    "transaction_date", "effective_date", "type_code", "type_desc", "description",
]

def fetch_transactions(start_date, end_date):
    """Fetch transactions for the date range; return rows and the player IDs referenced."""
    url = f"{STATS_API}/transactions?startDate={start_date}&endDate={end_date}&sportId=1"
    rows, player_ids = [], set()
    for t in get_json(url).get("transactions", []):
        person = t.get("person") or {}
        from_team = t.get("fromTeam") or {}
        to_team = t.get("toTeam") or {}
        if person.get("id"):
            player_ids.add(person["id"])
        rows.append((
            t["id"], person.get("id"), person.get("fullName"),
            from_team.get("id"), from_team.get("name"),
            to_team.get("id"), to_team.get("name"),
            t.get("date"), t.get("effectiveDate"),
            t.get("typeCode"), t.get("typeDesc"), t.get("description"),
        ))
    log.info("TRANSACTIONS: fetched %d rows", len(rows))
    return rows, player_ids

def load_transactions(conn, rows, loaded_player_ids, start_date, end_date):
    """Replace transactions in the date range (idempotent: delete, then insert)."""
    unknown = 0
    clean = []
    for r in rows:
        if r[1] is not None and r[1] not in loaded_player_ids:
            r = (r[0], None) + r[2:]  # keep the record and name, drop the unmatched player ID
            unknown += 1
        clean.append(r)
    conn.execute("DELETE FROM TRANSACTIONS WHERE transaction_date BETWEEN ? AND ?",
                 (start_date.isoformat(), end_date.isoformat()))
    conn.executemany(
        f"INSERT INTO TRANSACTIONS ({', '.join(TRANSACTION_COLUMNS)}) "
        f"VALUES ({', '.join('?' for _ in TRANSACTION_COLUMNS)})",
        clean,
    )
    log.info("TRANSACTIONS: %d rows (%d with player not found in PLAYER)", len(clean), unknown)



#main 
def main():
    args = parse_args()
    conn = connect_db(args.db)
    try:
        load_teams(conn)
        game_pks = load_schedule(conn, args.start, args.end)
        box_rows, player_ids = fetch_boxscore(game_pks)
        pitch_rows, pitch_player_ids = fetch_pitches(game_pks)
        txn_rows, txn_player_ids = fetch_transactions(args.start, args.end)
        loaded_ids = load_players(conn, player_ids | pitch_player_ids | txn_player_ids)
        upsert(conn, "BOX_SCORE", BOX_SCORE_COLUMNS, ["game_pk", "player_id"], box_rows)
        upsert(conn, "PITCH", PITCH_COLUMNS, ["game_pk", "at_bat_number", "pitch_number"], pitch_rows)
        update_statcast_metrics(conn)
        load_transactions(conn, txn_rows, loaded_ids, args.start, args.end)
        log.info("BOX_SCORE: %d rows, PITCH: %d rows", len(box_rows), len(pitch_rows))
        conn.commit()
    finally:
        conn.close()


if __name__ == "__main__":
    main()