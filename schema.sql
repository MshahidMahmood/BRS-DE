PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS TEAM (
    team_id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    abbreviation TEXT,
    league_id INTEGER,
    league_name TEXT,
    division_id INTEGER,
    division_name TEXT
);

CREATE TABLE IF NOT EXISTS PLAYER (
    player_id INTEGER PRIMARY KEY,
    full_name TEXT NOT NULL,
    birth_date TEXT,
    height_inches INTEGER,
    weight INTEGER,
    primary_position TEXT,
    bat_side TEXT,
    pitch_hand TEXT,
    mlb_debut_date TEXT
);

CREATE TABLE IF NOT EXISTS SCHEDULE (
    game_pk INTEGER PRIMARY KEY,
    game_date TEXT NOT NULL, -- official date, not utc
    game_date_time_utc TEXT NOT NULL,
    season INTEGER NOT NULL,
    game_type TEXT NOT NULL, -- R = regular season
    status TEXT NOT NULL,
    home_team_id INTEGER NOT NULL REFERENCES TEAM(team_id),
    away_team_id INTEGER NOT NULL REFERENCES TEAM(team_id),
    home_team_score INTEGER,
    away_team_score INTEGER,
    venue_name TEXT,
    double_header TEXT,
    game_number INTEGER
);

CREATE TABLE IF NOT EXISTS BOX_SCORE (
    game_pk INTEGER NOT NULL REFERENCES SCHEDULE(game_pk),
    player_id INTEGER NOT NULL REFERENCES PLAYER(player_id),
    team_id INTEGER NOT NULL REFERENCES TEAM(team_id),
    position TEXT NOT NULL,
    batting_order INTEGER, 
    at_bats INTEGER,
    runs INTEGER,
    hits INTEGER,
    home_runs INTEGER,
    rbi INTEGER,
    walks INTEGER,
    strikeouts INTEGER,
    outs_pitched INTEGER,
    hits_allowed INTEGER,
    runs_allowed INTEGER,
    earned_runs INTEGER,
    walks_allowed INTEGER,
    strikeouts_pitched INTEGER,
    pitches_thrown INTEGER,
    sc_pitch_count INTEGER,
    sc_avg_velo REAL,
    sc_max_velo REAL,
    PRIMARY KEY (game_pk, player_id)   
);   

CREATE TABLE IF NOT EXISTS PITCH (
    game_pk INTEGER NOT NULL REFERENCES SCHEDULE(game_pk),
    at_bat_number INTEGER NOT NULL,
    pitch_number INTEGER NOT NULL,
    inning INTEGER,
    inning_topbot TEXT,     -- 'Top' or 'Bot'
    outs_when_up INTEGER,
    balls INTEGER,  -- count before the pitch
    strikes INTEGER,
    pitcher_id INTEGER NOT NULL REFERENCES PLAYER(player_id),
    batter_id INTEGER NOT NULL REFERENCES PLAYER(player_id),
    p_throws TEXT,
    stand TEXT,
    pitch_type TEXT,
    release_speed REAL,
    release_spin_rate REAL,
    release_extension REAL,
    pfx_x REAL,
    pfx_z REAL,
    plate_x REAL,
    plate_z REAL,
    type TEXT,     -- B = ball, S = strike, X = in play
    description TEXT,
    events TEXT,     -- only on the last pitch of a plate appearance
    PRIMARY KEY (game_pk, at_bat_number, pitch_number)
);

CREATE TABLE IF NOT EXISTS TRANSACTIONS (
    row_id INTEGER PRIMARY KEY,
    transaction_id INTEGER NOT NULL,
    player_id INTEGER REFERENCES PLAYER(player_id), --Null for non-player transactions
    player_name TEXT,
    from_team_id INTEGER,
    from_team_name TEXT,
    to_team_id INTEGER,
    to_team_name TEXT,
    transaction_date TEXT NOT NULL,
    effective_date TEXT,
    type_code TEXT,
    type_desc TEXT,
    description TEXT
);
