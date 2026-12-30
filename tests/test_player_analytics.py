from dataclasses import replace
import json
from pathlib import Path
import sqlite3

from src.analyzer import player_statistics
from src.database import connect, get_or_create_player, list_games, list_players, save_analysis, save_game
from src.game_parser import parse_pgn
from src.models import EngineConfig, MoveClassification
from src.player_analytics import get_player_analytics
from tests.test_database import make_analysis


def with_moves(analysis, updates):
    moves = tuple(replace(move, **updates.get(move.ply, {})) for move in analysis.moves)
    return replace(analysis, moves=moves, white=player_statistics(list(moves), "white"),
                   black=player_statistics(list(moves), "black"))


def test_empty_database_and_player_without_analyzed_games(tmp_path):
    path = tmp_path / "history.db"
    assert list_players(path) == []
    assert get_player_analytics(999, path) is None
    player = get_or_create_player("Alice", path)
    result = get_player_analytics(player, path)
    assert result["summary"]["analyzed_games"] == 0
    assert result["summary"]["total_moves"] == 0
    assert result["summary"]["average_centipawn_loss"] is None
    assert result["summary"]["mistakes_and_blunders_per_game"] is None
    assert result["games"] == []
    json.dumps(result)


def test_color_filtering_latest_runs_and_historical_aggregates(tmp_path):
    path = tmp_path / "history.db"
    executable = tmp_path / "stockfish"
    executable.write_bytes(b"engine")
    config = EngineConfig(executable, 4, 1, 16)
    first = parse_pgn('[White "Alice"]\n[Black "Bob"]\n[Event "First"]\n\n1. e4 e5 2. Nf3 Nc6 *')
    second = parse_pgn('[White "Bob"]\n[Black "Alice"]\n[Event "Second"]\n\n1. d4 d5 *')
    unanalyzed = parse_pgn('[White "Alice"]\n[Black "Bob"]\n[Event "Unanalyzed"]\n\n1. c4 *')
    save_game(unanalyzed, path)
    save_analysis(first, make_analysis(first, config), path)
    latest = with_moves(replace(make_analysis(first, config), config=replace(config, depth=5)), {
        1: {"centipawn_loss": 40, "classification": MoveClassification.MISTAKE},
        2: {"centipawn_loss": 900, "classification": MoveClassification.BLUNDER},
        3: {"centipawn_loss": None, "classification": MoveClassification.BEST},
        4: {"centipawn_loss": 900, "classification": MoveClassification.BLUNDER},
    })
    save_analysis(first, latest, path)
    other = with_moves(make_analysis(second, config), {
        1: {"centipawn_loss": 999, "classification": MoveClassification.BLUNDER, "mate_annotation": "Lost a forced win."},
        2: {"centipawn_loss": 60, "classification": MoveClassification.BLUNDER, "mate_annotation": "Allowed a forced loss."},
    })
    save_analysis(second, other, path)
    with connect(path) as connection:
        game_id = next(item["id"] for item in list_games(path) if "First" in item["headers_json"])
        connection.execute(
            """INSERT INTO analysis_runs (game_id, engine_path, engine_fingerprint, depth, threads, hash_mb, analysis_version)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (game_id, "incompatible", "different", 1, 1, 1, 999),
        )

    alice = next(player["id"] for player in list_players(path) if player["name"] == "Alice")
    result = get_player_analytics(alice, path)
    assert result["summary"] == {
        "analyzed_games": 2, "total_moves": 3, "scored_moves": 2,
        "average_centipawn_loss": 50.0, "mistakes": 1, "blunders": 1,
        "mistakes_per_game": 0.5, "blunders_per_game": 0.5,
        "mistakes_and_blunders_per_game": 1.0,
    }
    assert result["classification_counts"]["Mistake"] == 1
    assert result["classification_counts"]["Blunder"] == 1
    assert result["classification_counts"]["Best"] == 1
    assert sum(result["classification_counts"].values()) == 3
    assert result["by_color"]["white"]["total_moves"] == 2
    assert result["by_color"]["white"]["average_centipawn_loss"] == 40
    assert result["by_color"]["black"]["total_moves"] == 1
    assert result["by_color"]["black"]["average_centipawn_loss"] == 60
    assert {item["headers"]["Event"] for item in result["games"]} == {"First", "Second"}
    assert next(item for item in result["games"] if item["headers"]["Event"] == "First")["depth"] == 5
    assert [item["centipawn_loss"] for item in result["highest_centipawn_loss_moves"]] == [60, 40]
    assert len(result["significant_mate_errors"]) == 1
    assert result["significant_mate_errors"][0]["color"] == "black"
    assert len(list_games(path)) == 3
    json.dumps(result)

    sql = (Path(__file__).resolve().parents[1] / "database" / "examples.sql").read_text(encoding="utf-8")
    statements, pending = [], ""
    for line in sql.splitlines(keepends=True):
        pending += line
        if sqlite3.complete_statement(pending):
            statements.append(pending)
            pending = ""
    with connect(path) as connection:
        results = [connection.execute(statement, {"player_id": alice}).fetchall() for statement in statements]
    assert len(results) == 3
    assert {row["color"]: row["moves"] for row in results[0]} == {"white": 2, "black": 1}
    assert [row["centipawn_loss"] for row in results[1]] == [60, 40]
    assert {row["classification"]: row["moves"] for row in results[2]} == {"Best": 1, "Blunder": 1, "Mistake": 1}


def test_same_name_on_both_sides_counts_one_game_and_both_colors(tmp_path):
    path = tmp_path / "history.db"
    game = parse_pgn('[White "Alice"]\n[Black "Alice"]\n\n1. e4 e5 *')
    config = EngineConfig(tmp_path / "stockfish", 4, 1, 16)
    save_analysis(game, make_analysis(game, config), path)
    result = get_player_analytics(list_players(path)[0]["id"], path)
    assert result["summary"]["analyzed_games"] == 1
    assert result["summary"]["total_moves"] == 2
    assert result["games"][0]["player_color"] == "both"


def test_analyzed_custom_start_counts_player_without_recorded_moves(tmp_path):
    path = tmp_path / "history.db"
    game = parse_pgn('[White "Alice"]\n[Black "Bob"]\n[SetUp "1"]\n[FEN "7k/8/8/8/8/8/8/K7 b - - 0 37"]\n\n37... Kg7 *')
    config = EngineConfig(tmp_path / "stockfish", 4, 1, 16)
    save_analysis(game, make_analysis(game, config), path)
    alice = next(player["id"] for player in list_players(path) if player["name"] == "Alice")
    result = get_player_analytics(alice, path)

    assert result["summary"]["analyzed_games"] == 1
    assert result["summary"]["total_moves"] == 0
    assert result["summary"]["average_centipawn_loss"] is None
    assert result["by_color"]["white"]["analyzed_games"] == 1
    assert result["by_color"]["white"]["total_moves"] == 0
    assert result["games"][0]["total_moves"] == 0
    assert result["games"][0]["player_color"] == "white"