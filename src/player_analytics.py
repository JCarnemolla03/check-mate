import json
from pathlib import Path

from src.database import ANALYSIS_VERSION, connect, initialize_database
from src.models import MoveClassification


LATEST_RUNS = """
WITH ranked_runs AS (
    SELECT id, game_id, depth, analyzed_at,
           ROW_NUMBER() OVER (PARTITION BY game_id ORDER BY analyzed_at DESC, id DESC) AS rank
    FROM analysis_runs
    WHERE analysis_version = :analysis_version
), player_games AS (
    SELECT g.id AS game_id, g.headers_json, g.result, g.imported_at,
           g.white_player_id, g.black_player_id, r.id AS analysis_run_id, r.depth, r.analyzed_at
    FROM ranked_runs AS r JOIN games AS g ON g.id = r.game_id
    WHERE r.rank = 1 AND (g.white_player_id = :player_id OR g.black_player_id = :player_id)
), player_moves AS (
    SELECT g.game_id, g.headers_json, g.result, g.imported_at,
           g.analysis_run_id, g.depth, g.analyzed_at,
           m.ply, m.move_number, m.color, m.played_san, m.played_uci,
           m.best_san, m.best_uci, m.centipawn_loss, m.classification, m.mate_annotation
    FROM player_games AS g JOIN move_analyses AS m ON m.analysis_run_id = g.analysis_run_id
    WHERE (g.white_player_id = :player_id AND m.color = 'white')
       OR (g.black_player_id = :player_id AND m.color = 'black')
), player_sides AS (
    SELECT game_id, 'white' AS color FROM player_games WHERE white_player_id = :player_id
    UNION ALL
    SELECT game_id, 'black' AS color FROM player_games WHERE black_player_id = :player_id
)
"""


def get_player_analytics(player_id: int, path: str | Path | None = None, limit: int = 10) -> dict | None:
    if limit < 1:
        raise ValueError("The move limit must be positive.")
    initialize_database(path)
    params = {"player_id": player_id, "limit": limit, "analysis_version": ANALYSIS_VERSION}
    with connect(path) as connection:
        player = connection.execute("SELECT id, name FROM players WHERE id = ?", (player_id,)).fetchone()
        if player is None:
            return None
        summary = dict(connection.execute(LATEST_RUNS + """
            SELECT (SELECT COUNT(*) FROM player_games) AS analyzed_games, COUNT(*) AS total_moves,
                   COUNT(centipawn_loss) AS scored_moves, AVG(centipawn_loss) AS average_centipawn_loss,
                   SUM(CASE WHEN classification = 'Mistake' THEN 1 ELSE 0 END) AS mistakes,
                   SUM(CASE WHEN classification = 'Blunder' THEN 1 ELSE 0 END) AS blunders
            FROM player_moves
        """, params).fetchone())
        summary["mistakes"] = summary["mistakes"] or 0
        summary["blunders"] = summary["blunders"] or 0
        games = summary["analyzed_games"]
        summary["mistakes_per_game"] = summary["mistakes"] / games if games else None
        summary["blunders_per_game"] = summary["blunders"] / games if games else None
        summary["mistakes_and_blunders_per_game"] = (summary["mistakes"] + summary["blunders"]) / games if games else None
        counts = {classification.value: 0 for classification in MoveClassification}
        for row in connection.execute(LATEST_RUNS + """
            SELECT classification, COUNT(*) AS count FROM player_moves GROUP BY classification
        """, params):
            counts[row["classification"]] = row["count"]
        sides = {"white": None, "black": None}
        for row in connection.execute(LATEST_RUNS + """
                 SELECT s.color, COUNT(DISTINCT s.game_id) AS analyzed_games, COUNT(m.ply) AS total_moves,
                     COUNT(m.centipawn_loss) AS scored_moves, AVG(m.centipawn_loss) AS average_centipawn_loss,
                     SUM(CASE WHEN m.classification = 'Mistake' THEN 1 ELSE 0 END) AS mistakes,
                     SUM(CASE WHEN m.classification = 'Blunder' THEN 1 ELSE 0 END) AS blunders
                 FROM player_sides AS s LEFT JOIN player_moves AS m ON m.game_id = s.game_id AND m.color = s.color
                 GROUP BY s.color
        """, params):
            sides[row["color"]] = dict(row)
        per_game = [dict(row) for row in connection.execute(LATEST_RUNS + """
                 SELECT g.game_id, g.analysis_run_id, g.headers_json, g.result, g.imported_at, g.depth, g.analyzed_at,
                     CASE WHEN g.white_player_id = :player_id AND g.black_player_id = :player_id THEN 'both'
                       WHEN g.white_player_id = :player_id THEN 'white' ELSE 'black' END AS player_color,
                     COUNT(m.ply) AS total_moves, COUNT(m.centipawn_loss) AS scored_moves,
                     AVG(m.centipawn_loss) AS average_centipawn_loss,
                     SUM(CASE WHEN m.classification = 'Mistake' THEN 1 ELSE 0 END) AS mistakes,
                     SUM(CASE WHEN m.classification = 'Blunder' THEN 1 ELSE 0 END) AS blunders
                 FROM player_games AS g LEFT JOIN player_moves AS m ON m.game_id = g.game_id
                 GROUP BY g.game_id, g.analysis_run_id, g.headers_json, g.result, g.imported_at, g.depth,
                    g.analyzed_at, g.white_player_id, g.black_player_id
                 ORDER BY g.imported_at DESC, g.game_id DESC
        """, params)]
        for item in per_game:
            item["headers"] = json.loads(item.pop("headers_json"))
        highest_loss = [dict(row) for row in connection.execute(LATEST_RUNS + """
            SELECT game_id, analysis_run_id, ply, move_number, color, played_san, played_uci,
                   best_san, best_uci, centipawn_loss, classification, mate_annotation
            FROM player_moves WHERE centipawn_loss IS NOT NULL
            ORDER BY centipawn_loss DESC, game_id DESC, ply ASC LIMIT :limit
        """, params)]
        mate_errors = [dict(row) for row in connection.execute(LATEST_RUNS + """
            SELECT game_id, analysis_run_id, ply, move_number, color, played_san, played_uci,
                   best_san, best_uci, classification, mate_annotation
            FROM player_moves WHERE classification IN ('Mistake', 'Blunder')
              AND mate_annotation IN ('Lost a forced win.', 'Allowed a forced loss.')
            ORDER BY game_id DESC, ply ASC LIMIT :limit
        """, params)]
    return {"player": dict(player), "summary": summary, "classification_counts": counts,
            "by_color": sides, "games": per_game, "highest_centipawn_loss_moves": highest_loss,
            "significant_mate_errors": mate_errors}