import argparse
import logging
import sqlite3
import time
from datetime import date
from pathlib import Path
import requests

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

def get_json(url, tries=3):
    for i in range(tries):
        try:
            response = session.get(url, timeout=10)
            response.raise_for_status()
            return response.json()
        except requests.RequestException as e:
            log.warning("Request failed (%s), attempt %d/%d: %s", e, i + 1, tries, url)
            if i == tries - 1:
                raise
            time.sleep(2 ** i)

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

#main 
def main():
    args = parse_args()
    conn = connect_db(args.db)
    try:
        load_teams(conn)
        game_pks = load_schedule(conn, args.start, args.end)
        conn.commit()
    finally:
        conn.close()


if __name__ == "__main__":
    main()