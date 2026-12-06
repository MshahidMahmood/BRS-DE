 -- example queries for the baseball database
.headers on
.mode column

-- 1. Row counts per table
SELECT 'TEAM' AS table_name, COUNT(*) AS row_count FROM TEAM
UNION ALL SELECT 'PLAYER', COUNT(*) FROM PLAYER
UNION ALL SELECT 'SCHEDULE', COUNT(*) FROM SCHEDULE
UNION ALL SELECT 'BOX_SCORE', COUNT(*) FROM BOX_SCORE
UNION ALL SELECT 'PITCH', COUNT(*) FROM PITCH
UNION ALL SELECT 'TRANSACTIONS', COUNT(*) FROM TRANSACTIONS;

-- 2. Consistency check between SCHEDULE scores vs. runs summed from BOX_SCORE.
--    Expected: no rows (every final score matches the player totals).
SELECT s.game_pk,
       s.away_team_score,
       SUM(CASE WHEN b.team_id = s.away_team_id THEN b.runs END) AS away_box_runs,
       s.home_team_score,
       SUM(CASE WHEN b.team_id = s.home_team_id THEN b.runs END) AS home_box_runs
FROM SCHEDULE s
JOIN BOX_SCORE b USING (game_pk)
GROUP BY s.game_pk
HAVING away_box_runs != s.away_team_score
    OR home_box_runs != s.home_team_score;

-- 3. Reconciliation btw pitchers whose box score pitch count differs from Statcast.
SELECT s.game_date, p.full_name, b.pitches_thrown, b.sc_pitch_count
FROM BOX_SCORE b
JOIN PLAYER p USING (player_id)
JOIN SCHEDULE s USING (game_pk)
WHERE b.pitches_thrown IS NOT NULL
  AND (b.sc_pitch_count IS NULL OR b.sc_pitch_count != b.pitches_thrown);

-- 4. Box score line for one game (Nationals at Red Sox, July 1), with Statcast metrics.
SELECT t.abbreviation AS team, p.full_name, b.position,
       b.hits, b.home_runs, b.rbi,
       b.outs_pitched, b.pitches_thrown, b.sc_avg_velo, b.sc_max_velo
FROM BOX_SCORE b
JOIN PLAYER p USING (player_id)
JOIN TEAM t USING (team_id)
WHERE b.game_pk = 824740 -- hard-coded for the July 1 game, returns nothing if the game is not between database date range
ORDER BY t.abbreviation, b.batting_order IS NULL, b.batting_order;

-- 5. Ten fastest pitches in the date range.
SELECT s.game_date, p.full_name AS pitcher, pi.pitch_type, pi.release_speed
FROM PITCH pi
JOIN PLAYER p ON p.player_id = pi.pitcher_id
JOIN SCHEDULE s USING (game_pk)
WHERE pi.release_speed IS NOT NULL
ORDER BY pi.release_speed DESC
LIMIT 10;

-- 6. Trades: both sides of a trade share one transaction_id.
SELECT transaction_id, transaction_date, player_name, from_team_name, to_team_name
FROM TRANSACTIONS
WHERE type_code = 'TR'
ORDER BY transaction_id, player_name;

-- 7. Likely source-side duplicates: same player, date, type and description, different transaction_ids.
--    Kept in the table rather than deleted
SELECT player_name, transaction_date, type_desc,
       COUNT(*) AS copies, GROUP_CONCAT(transaction_id) AS transaction_ids
FROM TRANSACTIONS
WHERE player_id IS NOT NULL
GROUP BY player_id, transaction_date, type_code, description
HAVING COUNT(*) > 1;
