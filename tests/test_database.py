from dataclasses import replace
from pathlib import Path
import sqlite3

import pytest

from src.analyzer import analyze_game, game_identity, player_statistics
from src.database import connect, get_analysis, get_compatible_analysis, get_game, get_or_create_player, initialize_database, list_analysis_runs, list_games, list_players, save_analysis, save_game
from src.game_parser import parse_pgn
from src.engine import load_engine_config
from src.models import EngineConfig, GameAnalysis, MoveAnalysis, MoveClassification, PositionAnalysis


def make_analysis(game, config, scores=None, classifications=None):
    scores = scores or [0] * len(game.positions)
    classifications = classifications or [MoveClassification.GOOD] * game.total_plies
    positions = tuple(PositionAnalysis(
        item.fen, score, None, "e4" if index == 0 else None, "e2e4" if index == 0 else None,
        ("e4", "e5") if index == 0 else (), ("e2e4", "e7e5") if index == 0 else (), config.depth,
    ) for index, (item, score) in enumerate(zip(game.positions, scores)))
    moves = [MoveAnalysis(
        item.ply, item.move_number, item.color, item.san, item.uci,
        positions[index - 1].best_move_san, positions[index - 1].best_move_uci,
        positions[index - 1], positions[index], index * 10, classifications[index - 1], None,
    ) for index, item in enumerate(game.positions[1:], start=1)]
    return GameAnalysis(game_identity(game), config, positions, tuple(moves),
                        player_statistics(moves, "white"), player_statistics(moves, "black"), "Stockfish test")


def test_schema_initialization_and_foreign_keys(tmp_path):
    path = tmp_path / "nested" / "checkmate.db"
    initialize_database(path)
    initialize_database(path)
    with connect(path) as connection:
        assert connection.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        assert {"players", "games", "analysis_runs", "position_evaluations", "move_analyses", "coaching_reports"} <= tables
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "INSERT INTO analysis_runs (game_id, engine_path, engine_fingerprint, depth, threads, hash_mb, analysis_version) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (999, "engine", "fingerprint", 2, 1, 16, 1),
            )


def test_connection_rolls_back_and_closes(tmp_path):
    path = tmp_path / "checkmate.db"
    initialize_database(path)
    with pytest.raises(RuntimeError):
        with connect(path) as connection:
            connection.execute("INSERT INTO players (name) VALUES (?)", ("A player",))
            raise RuntimeError("write failed")
    with pytest.raises(sqlite3.ProgrammingError):
        connection.execute("SELECT 1")
    with connect(path) as check:
        assert check.execute("SELECT count(*) FROM players").fetchone()[0] == 0


def test_game_round_trip_deduplication_and_player_names(tmp_path):
    path = tmp_path / "checkmate.db"
    game = parse_pgn('[White "Alice"]\n[Black "Bob"]\n[Event "Match"]\n\n1. e4 e5 *')
    first = save_game(game, path)
    assert save_game(game, path) == first
    assert get_game(first, path) == game
    assert get_game(999, path) is None
    assert len(list_games(path)) == 1
    assert [player["name"] for player in list_players(path)] == ["Alice", "Bob"]
    assert get_or_create_player(" ALICE ", path) == list_players(path)[0]["id"]
    assert get_or_create_player("?", path) is None


def test_custom_start_and_unknown_players(tmp_path):
    path = tmp_path / "checkmate.db"
    game = parse_pgn('[White "?"]\n[Black "Unknown"]\n[SetUp "1"]\n[FEN "7k/8/8/8/8/8/8/K7 b - - 0 37"]\n\n37... Kg7 38. Kb2 *')
    game_id = save_game(game, path)
    assert get_game(game_id, path) == game
    assert list_players(path) == []
    with connect(path) as connection:
        row = connection.execute("SELECT white_player_id, black_player_id FROM games WHERE id = ?", (game_id,)).fetchone()
        assert row[0] is None and row[1] is None


def test_identical_moves_with_different_metadata_are_distinct(tmp_path):
    path = tmp_path / "checkmate.db"
    first = parse_pgn('[White "Alice"]\n[Black "Bob"]\n[Event "First"]\n\n1. e4 e5 *')
    second = parse_pgn('[White "Alice"]\n[Black "Bob"]\n[Event "Second"]\n\n1. e4 e5 *')
    assert save_game(first, path) != save_game(second, path)


def test_analysis_round_trip_compatibility_and_duplicates(tmp_path):
    path = tmp_path / "checkmate.db"
    executable = tmp_path / "stockfish"
    executable.write_bytes(b"engine version one")
    config = EngineConfig(executable, 4, 1, 16)
    game = parse_pgn('[White "Alice"]\n[Black "Bob"]\n\n1. e4 e5 2. Nf3 *')
    analysis = make_analysis(game, config, [0, 20, -40, 30])
    run_id = save_analysis(game, analysis, path)

    assert get_analysis(run_id, path) == analysis
    assert get_compatible_analysis(game, config, path) == analysis
    assert save_analysis(game, analysis, path) == run_id
    updated = make_analysis(game, config, [30, 40, -10, 50])
    assert save_analysis(game, updated, path) == run_id
    assert get_analysis(run_id, path) == updated
    assert get_compatible_analysis(game, config, path) == updated
    game_id = list_games(path)[0]["id"]
    assert len(list_analysis_runs(game_id, path)) == 1
    other_config = replace(config, depth=5)
    assert get_compatible_analysis(game, other_config, path) is None
    assert save_analysis(game, replace(analysis, config=other_config), path) != run_id
    assert len(list_analysis_runs(game_id, path)) == 2
    executable.write_bytes(b"engine version two, changed")
    assert get_compatible_analysis(game, config, path) is None


def test_mate_and_terminal_scores_round_trip(tmp_path):
    path = tmp_path / "checkmate.db"
    executable = tmp_path / "stockfish"
    executable.write_bytes(b"engine")
    config = EngineConfig(executable, 4, 1, 16)
    game = parse_pgn('[White "Alice"]\n[Black "Bob"]\n\n1. f3 e5 2. g4 Qh4# 0-1')
    analysis = make_analysis(game, config)
    positions = list(analysis.positions)
    positions[2] = replace(positions[2], centipawns=None, mate=-3)
    positions[-1] = replace(positions[-1], centipawns=None, terminal="Checkmate. Black wins.", outcome="0-1", depth=None)
    moves = tuple(replace(move, before=positions[index - 1], after=positions[index],
                          centipawn_loss=None if index >= 2 else move.centipawn_loss,
                          mate_annotation="Allowed a forced loss." if index == 2 else None)
                  for index, move in enumerate(analysis.moves, start=1))
    analysis = replace(analysis, positions=tuple(positions), moves=moves,
                       white=player_statistics(list(moves), "white"), black=player_statistics(list(moves), "black"))

    loaded = get_analysis(save_analysis(game, analysis, path), path)
    assert loaded == analysis
    assert loaded.positions[2].mate == -3 and loaded.positions[2].centipawns is None
    assert loaded.positions[-1].outcome == "0-1" and loaded.positions[-1].terminal == "Checkmate. Black wins."


def test_analysis_failure_rolls_back_all_related_writes(tmp_path):
    path = tmp_path / "checkmate.db"
    initialize_database(path)
    with connect(path) as connection:
        connection.execute("CREATE TRIGGER reject_move BEFORE INSERT ON move_analyses BEGIN SELECT RAISE(ABORT, 'rejected'); END")
    game = parse_pgn('[White "Alice"]\n[Black "Bob"]\n\n1. e4 e5 *')
    analysis = make_analysis(game, EngineConfig(tmp_path / "stockfish", 4, 1, 16))

    with pytest.raises(sqlite3.IntegrityError, match="rejected"):
        save_analysis(game, analysis, path)
    with connect(path) as connection:
        for table in ("players", "games", "analysis_runs", "position_evaluations", "move_analyses"):
            assert connection.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 0


def test_failed_reanalysis_preserves_existing_run(tmp_path):
    path = tmp_path / "checkmate.db"
    executable = tmp_path / "stockfish"
    executable.write_bytes(b"engine")
    config = EngineConfig(executable, 4, 1, 16)
    game = parse_pgn('[White "Alice"]\n[Black "Bob"]\n\n1. e4 e5 *')
    original = make_analysis(game, config, [0, 10, 20])
    run_id = save_analysis(game, original, path)
    with connect(path) as connection:
        connection.execute("CREATE TRIGGER reject_update BEFORE UPDATE ON move_analyses BEGIN SELECT RAISE(ABORT, 'rejected'); END")
    with pytest.raises(sqlite3.IntegrityError, match="rejected"):
        save_analysis(game, make_analysis(game, config, [40, 50, 60]), path)
    assert get_analysis(run_id, path) == original


def test_reports_protect_analysis_from_replacement(tmp_path):
    path = tmp_path / "checkmate.db"
    executable = tmp_path / "stockfish"
    executable.write_bytes(b"engine")
    config = EngineConfig(executable, 4, 1, 16)
    game = parse_pgn('[White "Alice"]\n[Black "Bob"]\n\n1. e4 e5 *')
    original = make_analysis(game, config)
    run_id = save_analysis(game, original, path)
    with connect(path) as connection:
        connection.execute(
            """INSERT INTO coaching_reports (analysis_run_id, report_type, move_ply, model_identifier, prompt_version, response)
               VALUES (?, ?, ?, ?, ?, ?)""", (run_id, "move", 1, "model", "1", "report"),
        )
    updated = make_analysis(game, config, [10, 20, 30])
    new_run = save_analysis(game, updated, path)
    assert new_run != run_id
    assert get_compatible_analysis(game, config, path) == updated
    assert save_analysis(game, updated, path) == new_run
    assert get_analysis(run_id, path) == original


def test_incomplete_analysis_is_not_saved(tmp_path):
    path = tmp_path / "checkmate.db"
    game = parse_pgn("1. e4 e5 *")
    analysis = make_analysis(game, EngineConfig(tmp_path / "stockfish", 4, 1, 16))
    with pytest.raises(ValueError, match="incomplete"):
        save_analysis(game, replace(analysis, positions=analysis.positions[:-1]), path)
    assert not list_games(path)


def test_real_engine_analysis_persists_if_available(tmp_path):
    try:
        config = load_engine_config(depth=2)
    except ValueError as error:
        if "not found" in str(error) or "not executable" in str(error):
            pytest.skip(str(error))
        raise
    path = tmp_path / "real-engine.db"
    game = parse_pgn('[White "Alice"]\n[Black "Bob"]\n\n1. e4 e5 *')
    result = analyze_game(game, config)
    run_id = save_analysis(game, result, path)
    assert get_analysis(run_id, path) == result
    assert get_compatible_analysis(game, config, path) == result

def test_legacy_run_migration_preserves_children_and_reports(tmp_path):
    from src.database import SCHEMA_PATH, coaching_context

    path = tmp_path / "legacy.db"
    schema = SCHEMA_PATH.read_text(encoding="utf8").split("CREATE TRIGGER")[0]
    schema = schema.replace("    history_json TEXT,\n", "")
    start = schema.index("CREATE TABLE IF NOT EXISTS analysis_runs")
    end = schema.index("\n);", start)
    schema = schema[:end] + ",\n    UNIQUE (game_id, engine_path, engine_fingerprint, depth, threads, hash_mb, analysis_version)" + schema[end:]
    with connect(path) as db:
        db.executescript(schema)
        db.execute("""INSERT INTO games (game_hash, headers_json, moves_uci_json, starting_fen, result)
                      VALUES ('legacy', '{}', '[]', 'fen', '*')""")
        db.execute("""INSERT INTO analysis_runs (id, game_id, engine_path, engine_fingerprint, depth,
                      threads, hash_mb, analysis_version) VALUES (42,1,'engine','hash',5,1,16,1)""")
        db.execute("""INSERT INTO position_evaluations (analysis_run_id, ply, fen, pv_san_json, pv_uci_json)
                      VALUES (42,1,'fen','[]','[]')""")
        db.execute("""INSERT INTO move_analyses (analysis_run_id, ply, move_number, color, played_san,
                      played_uci, classification) VALUES (42,1,1,'white','e4','e2e4','Good')""")
        for response in ("first", "second"):
            db.execute("""INSERT INTO coaching_reports (analysis_run_id, report_type, move_ply, model_identifier,
                          prompt_version, response) VALUES (42,'move',1,'model','1',?)""", (response,))
    initialize_database(path)
    initialize_database(path)
    assert coaching_context(42, "white", 1, path)[1]["response"] == "second"
    with connect(path) as db:
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
        assert [row[0] for row in db.execute("SELECT response FROM coaching_reports ORDER BY id")] == ["first", "second"]
        assert db.execute("SELECT played_san FROM move_analyses WHERE analysis_run_id=42").fetchone()[0] == "e4"
        assert db.execute("SELECT depth FROM analysis_runs WHERE id=42").fetchone()[0] == 5
