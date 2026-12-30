WITH ranked_runs AS (
    SELECT id, game_id,
           ROW_NUMBER() OVER (PARTITION BY game_id ORDER BY analyzed_at DESC, id DESC) AS rank
    FROM analysis_runs
    WHERE analysis_version = 1
)
SELECT m.color, COUNT(*) AS moves, COUNT(m.centipawn_loss) AS scored_moves,
       AVG(m.centipawn_loss) AS average_cpl,
       SUM(CASE WHEN m.classification = 'Mistake' THEN 1 ELSE 0 END) AS mistakes,
       SUM(CASE WHEN m.classification = 'Blunder' THEN 1 ELSE 0 END) AS blunders
FROM ranked_runs AS r
JOIN games AS g ON g.id = r.game_id
JOIN move_analyses AS m ON m.analysis_run_id = r.id
WHERE r.rank = 1 AND ((g.white_player_id = :player_id AND m.color = 'white')
                  OR (g.black_player_id = :player_id AND m.color = 'black'))
GROUP BY m.color;

WITH ranked_runs AS (
    SELECT id, game_id,
           ROW_NUMBER() OVER (PARTITION BY game_id ORDER BY analyzed_at DESC, id DESC) AS rank
    FROM analysis_runs
    WHERE analysis_version = 1
)
SELECT g.id AS game_id, m.ply, m.color, m.played_san, m.best_san,
       m.centipawn_loss, m.classification
FROM ranked_runs AS r
JOIN games AS g ON g.id = r.game_id
JOIN move_analyses AS m ON m.analysis_run_id = r.id
WHERE r.rank = 1 AND m.centipawn_loss IS NOT NULL
  AND ((g.white_player_id = :player_id AND m.color = 'white')
    OR (g.black_player_id = :player_id AND m.color = 'black'))
ORDER BY m.centipawn_loss DESC, g.id DESC, m.ply
LIMIT 10;

WITH ranked_runs AS (
    SELECT id, game_id,
           ROW_NUMBER() OVER (PARTITION BY game_id ORDER BY analyzed_at DESC, id DESC) AS rank
    FROM analysis_runs
    WHERE analysis_version = 1
)
SELECT m.classification, COUNT(*) AS moves
FROM ranked_runs AS r
JOIN games AS g ON g.id = r.game_id
JOIN move_analyses AS m ON m.analysis_run_id = r.id
WHERE r.rank = 1 AND ((g.white_player_id = :player_id AND m.color = 'white')
                  OR (g.black_player_id = :player_id AND m.color = 'black'))
GROUP BY m.classification
ORDER BY moves DESC, m.classification;