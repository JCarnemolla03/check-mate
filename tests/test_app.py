from dataclasses import replace
from pathlib import Path
import sqlite3

import pytest
import streamlit as st
from streamlit.runtime.uploaded_file_manager import UploadedFile, UploadedFileRec
from streamlit.testing.v1 import AppTest

import src.game_parser
import src.analyzer
import src.board_renderer
import src.engine
import src.database
import src.visualization
from src.models import EngineConfig, MoveClassification, PositionAnalysis


APP_PATH = Path(__file__).resolve().parents[1] / "app.py"


@pytest.fixture(autouse=True)
def isolated_database(monkeypatch, tmp_path):
    monkeypatch.setenv("CHECKMATE_DB_PATH", str(tmp_path / "viewer.db"))


def analyzed(app):
    return any(item.value.startswith(("Analysis complete", "Saved analysis")) for item in app.caption)


def open_sample():
    app = AppTest.from_file(str(APP_PATH)).run()
    app.selectbox(key="sample_choice").select("immortal_game.pgn").run()
    assert not app.exception
    return app


def upload(app, content, name="game.pgn"):
    record = UploadedFileRec("test-file", name, "application/octet-stream", content)
    app.session_state["uploaded_pgn"] = UploadedFile(record, None)
    if app.session_state["source_kind"] != "upload":
        app.radio(key="source_kind").set_value("upload")
    return app.run()


def test_no_game_selected():
    app = AppTest.from_file(str(APP_PATH)).run()

    assert not app.exception
    assert app.title[0].value == "Check:primary[Mate]"
    assert app.session_state["game"] is None
    assert app.info


def test_game_details_and_move_labels_use_primary_color():
    app = open_sample()
    labels = [element.value for element in app.markdown]

    for label in ["White", "Black", "Event", "Date", "Result", "Total plies", "Current move"]:
        assert any(f":primary[**{label}:**]" in value for value in labels)
    assert any(":primary[**White to move**]" in value for value in labels)


def test_source_controls_and_switching_without_a_file():
    app = open_sample()
    app.slider[0].set_value(8).run()
    assert not app.selectbox(key="sample_choice").disabled

    app.radio(key="source_kind").set_value("upload").run()
    assert not app.sidebar.selectbox and len(app.file_uploader) == 1
    assert app.session_state["game"].total_plies == 45
    assert app.session_state["ply"] == 8

    app.radio(key="source_kind").set_value("sample").run()
    assert not app.selectbox(key="sample_choice").disabled
    assert app.session_state["ply"] == 8
    assert not app.exception


def test_invalid_upload_error_returns_after_switching_sources():
    app = AppTest.from_file(str(APP_PATH)).run()
    upload(app, b"1. e4 e9 e5 *")
    assert app.error
    error_message = app.error[0].value

    app.radio(key="source_kind").set_value("sample").run()
    assert not app.error

    app.radio(key="source_kind").set_value("upload").run()
    assert app.error[0].value == error_message
    assert not app.exception


def test_navigation_and_orientation_stay_synchronized():
    app = open_sample()
    assert app.session_state["ply"] == 0
    assert app.button[0].disabled and app.button[1].disabled

    app.button[2].click().run()
    assert app.session_state["ply"] == app.slider[0].value == app.radio(key="move_history").value == 1

    app.slider[0].set_value(10).run()
    assert app.session_state["ply"] == app.radio(key="move_history").value == 10

    app.radio(key="move_history").set_value(7).run()
    assert app.session_state["ply"] == app.slider[0].value == 7

    app.radio(key="orientation").set_value("Black").run()
    assert app.session_state["ply"] == 7
    assert app.session_state["orientation"] == "Black"
    assert app.radio(key="orientation").label == "Board orientation"

    app.button[3].click().run()
    assert app.session_state["ply"] == 45
    assert app.button[2].disabled and app.button[3].disabled
    app.button[1].click().run()
    assert app.session_state["ply"] == 44
    app.button[0].click().run()
    assert app.session_state["ply"] == 0
    assert not app.exception


def test_game_replacement_and_source_switching():
    app = open_sample()
    app.slider[0].set_value(12).run()

    upload(app, b"\xef\xbb\xbf1. d4 d5 *")
    assert not app.exception
    assert app.session_state["game"].total_plies == 2
    assert app.session_state["ply"] == 0
    assert app.slider[0].value == app.radio(key="move_history").value == 0

    app.radio(key="source_kind").set_value("sample").run()
    assert app.session_state["game"].total_plies == 45
    assert app.session_state["ply"] == 0
    app.radio(key="source_kind").set_value("upload").run()
    assert app.session_state["game"].total_plies == 2
    assert not app.exception


@pytest.mark.parametrize("content, message", [
    (b"", "This PGN has no moves."),
    (b"1. e4 e9 e5 *", "Invalid PGN."),
    (b"\xff", "This file isn't UTF-8 encoded."),
    (b'[Variant "Atomic"]\n\n1. e4 *', "This game uses an unsupported variant."),
])
def test_failed_upload_preserves_previous_game(content, message):
    app = open_sample()
    app.slider[0].set_value(8).run()
    source = app.session_state["game_source"]

    upload(app, content)
    assert not app.exception
    assert message in app.error[0].value
    assert "ValueError" not in app.error[0].value
    assert app.session_state["game"].total_plies == 45
    assert app.session_state["game_source"] == source
    assert app.session_state["ply"] == app.slider[0].value == 8


def test_black_to_move_custom_start():
    app = AppTest.from_file(str(APP_PATH)).run()
    upload(app, b'[SetUp "1"]\n[FEN "7k/8/8/8/8/8/8/K7 b - - 0 37"]\n\n37... Kg7 38. Kb2 *')

    assert not app.exception
    assert app.radio(key="move_history").options == ["Starting position", "37... Kg7", "38. Kb2"]
    assert any("Black to move" in element.value for element in app.markdown)
    app.button[2].click().run()
    assert any("White to move" in element.value for element in app.markdown)


def test_sample_is_not_reparsed_on_reruns(monkeypatch):
    calls = []
    original = src.game_parser.load_pgn

    def track_load(path):
        calls.append(path)
        return original(path)

    monkeypatch.setattr(src.game_parser, "load_pgn", track_load)
    app = open_sample()
    app.button[2].click().run()
    app.radio(key="orientation").set_value("Black").run()
    app.run()

    assert len(calls) == 1
    assert not app.exception


def test_missing_sample_directory_still_allows_upload(monkeypatch):
    original = Path.is_dir

    def is_dir(path):
        return False if path.name == "sample_games" else original(path)

    monkeypatch.setattr(Path, "is_dir", is_dir)
    app = AppTest.from_file(str(APP_PATH)).run()
    assert app.warning
    upload(app, b"1. e4 e5 *")
    assert app.session_state["game"].total_plies == 2
    assert not app.exception


def test_analysis_cache_isolated_by_game_position_and_settings(monkeypatch, tmp_path):
    settings = {"config": EngineConfig(tmp_path / "stockfish", 4, 1, 16)}
    searches = []
    arrows = []
    original_render = src.board_renderer.render_board

    class FakeEngine:
        def __init__(self, config):
            self.config = config

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def analyze(self, board):
            searches.append((board.fen(), self.config))
            move = next(iter(board.legal_moves))
            return PositionAnalysis(
                board.fen(), 42, None, board.san(move), move.uci(),
                (board.san(move),), (move.uci(),), self.config.depth - 1,
            )

    def track_render(*args, **kwargs):
        arrows.append(kwargs.get("recommended_move"))
        return original_render(*args, **kwargs)

    monkeypatch.setattr(src.engine, "load_engine_config", lambda: settings["config"])
    monkeypatch.setattr(src.engine, "StockfishEngine", FakeEngine)
    monkeypatch.setattr(src.board_renderer, "render_board", track_render)

    app = open_sample()
    assert not searches
    app.button(key="analyze_position").click().run()
    assert len(searches) == 1
    assert arrows[-1] is not None
    assert any("+0.42" in element.value for element in app.markdown)
    assert any("Search depth:" in element.value and "3" in element.value for element in app.markdown)

    app.radio(key="orientation").set_value("Black").run()
    assert len(searches) == 1 and arrows[-1] is not None
    app.checkbox(key="show_recommendation").uncheck().run()
    assert len(searches) == 1 and arrows[-1] is None
    app.checkbox(key="show_recommendation").check().run()

    app.button[2].click().run()
    assert arrows[-1] is None
    assert not any("Evaluation (White):" in element.value for element in app.markdown)
    app.button(key="analyze_position").click().run()
    assert len(searches) == 2
    app.button[1].click().run()
    assert len(searches) == 2 and arrows[-1] is not None

    app.number_input(key="analysis_depth").set_value(5).run()
    assert arrows[-1] is None
    app.button(key="analyze_position").click().run()
    assert len(searches) == 3 and searches[-1][1].depth == 5

    settings["config"] = replace(settings["config"], threads=2, hash_mb=32)
    app.run()
    assert arrows[-1] is None
    app.button(key="analyze_position").click().run()
    assert len(searches) == 4 and searches[-1][1].threads == 2

    upload(app, b"1. d4 d5 *")
    assert arrows[-1] is None
    app.button(key="analyze_position").click().run()
    assert len(searches) == 5
    assert len(app.session_state["analysis_cache"]) == 5
    assert not app.exception


def test_engine_unavailable_does_not_prevent_viewing(monkeypatch):
    def missing_engine():
        raise ValueError("Stockfish executable not found.")

    monkeypatch.setattr(src.engine, "load_engine_config", missing_engine)
    app = open_sample()
    assert not app.error
    app.button(key="analyze_position").click().run()
    assert "Stockfish executable not found" in app.error[0].value
    assert app.session_state["game"].total_plies == 45
    assert not app.exception


def test_engine_analysis_failure_is_shown(monkeypatch, tmp_path):
    config = EngineConfig(tmp_path / "stockfish", 4, 1, 16)

    class FailingEngine:
        def __init__(self, config):
            pass

        def __enter__(self):
            raise RuntimeError("could not start")

        def __exit__(self, *args):
            pass

    monkeypatch.setattr(src.engine, "load_engine_config", lambda: config)
    monkeypatch.setattr(src.engine, "StockfishEngine", FailingEngine)
    app = open_sample()
    app.button(key="analyze_position").click().run()
    assert "could not start" in app.error[0].value
    assert not app.session_state["analysis_cache"]
    assert not app.exception


@pytest.mark.parametrize("cp,mate,outcome,expected", [
    (0, None, None, 50),
    (500, None, None, 75),
    (-500, None, None, 25),
    (2000, None, None, 100),
    (None, 3, None, 100),
    (None, -3, None, 0),
    (None, 0, None, None),
    (None, None, "1-0", 100),
    (None, None, "1/2-1/2", 50),
    (None, None, "0-1", 0),
    (None, None, None, None),
])
def test_evaluation_gauge(monkeypatch, tmp_path, cp, mate, outcome, expected):
    config = EngineConfig(tmp_path / "stockfish", 4, 1, 16)
    monkeypatch.setattr(src.engine, "load_engine_config", lambda: config)
    values = []
    original_progress = st.progress

    def track_progress(value, *args, **kwargs):
        values.append(value)
        return original_progress(value, *args, **kwargs)

    monkeypatch.setattr(st, "progress", track_progress)
    app = open_sample()
    game = app.session_state["game"]
    result = PositionAnalysis(game.positions[0].fen, cp, mate, None, None, (), (), 4, outcome=outcome)
    app.session_state["analysis_cache"][(app.session_state["game_source"], 0, config)] = result
    app.run()

    assert values == ([] if expected is None else [expected])
    assert not app.exception


def test_analyze_previous_position_without_full_game(monkeypatch, tmp_path):
    config = EngineConfig(tmp_path / "stockfish", 4, 1, 16)
    searches = []
    boards = []
    original_render = src.board_renderer.render_board

    class FakeEngine:
        def __init__(self, config):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def analyze(self, board):
            searches.append(board.copy())
            move = next(iter(board.legal_moves))
            return PositionAnalysis(board.fen(), 0, None, board.san(move), move.uci(), (), (), 4)

    def track_render(position, *args, **kwargs):
        boards.append((position.fen, kwargs.get("recommended_move"), kwargs.get("alternative_move"), kwargs.get("flipped")))
        return original_render(position, *args, **kwargs)

    monkeypatch.setattr(src.engine, "load_engine_config", lambda: config)
    monkeypatch.setattr(src.engine, "StockfishEngine", FakeEngine)
    monkeypatch.setattr(src.board_renderer, "render_board", track_render)

    app = open_sample()
    assert app.checkbox(key="show_alternative").disabled
    app.button[2].click().run()
    app.checkbox(key="show_alternative").check().run()
    assert not searches
    previous_render_count = len(boards)
    app.button(key="analyze_previous").click().run()
    assert len(boards) == previous_render_count + 1
    assert len(searches) == 1 and not searches[0].move_stack
    game = app.session_state["game"]
    previous = app.session_state["analysis_cache"][(app.session_state["game_source"], 0, config)]
    assert boards[-1] == (game.positions[1].fen, None, None, False)
    assert any("Before 1. e4:" in element.value for element in app.markdown)
    app.radio(key="orientation").set_value("Black").run()
    assert boards[-1] == (game.positions[1].fen, None, None, True)
    assert len(searches) == 1
    app.button[0].click().run()
    assert app.checkbox(key="show_alternative").disabled
    assert not any(element.value == "Best alternative" for element in app.subheader)
    assert not app.exception


def test_full_game_cache_review_and_arrow(monkeypatch, tmp_path):
    settings = {"config": EngineConfig(tmp_path / "stockfish", 4, 1, 16), "fail": False}
    searches = []
    arrows = []
    alternative_arrows = []
    board_classifications = []
    lifecycle = []
    original_render = src.board_renderer.render_board

    class FakeEngine:
        def __init__(self, config):
            self.config = config
            lifecycle.append("created")

        def __enter__(self):
            return self

        def __exit__(self, *args):
            lifecycle.append("closed")

        def analyze(self, board):
            if settings["fail"] and len(searches) >= 5:
                raise RuntimeError("full search failed")
            searches.append((board.fen(), self.config))
            move = next(iter(board.legal_moves))
            return PositionAnalysis(
                board.fen(), -500 if settings["fail"] else 100 - 10 * len(board.move_stack), None,
                board.san(move), move.uci(), (board.san(move),), (move.uci(),), self.config.depth,
            )

    def track_render(*args, **kwargs):
        arrows.append(kwargs.get("recommended_move"))
        alternative_arrows.append(kwargs.get("alternative_move"))
        board_classifications.append(kwargs.get("classification"))
        return original_render(*args, **kwargs)

    monkeypatch.setattr(src.engine, "load_engine_config", lambda: settings["config"])
    monkeypatch.setattr(src.engine, "StockfishEngine", FakeEngine)
    monkeypatch.setattr(src.analyzer, "StockfishEngine", FakeEngine)
    monkeypatch.setattr(src.board_renderer, "render_board", track_render)

    app = AppTest.from_file(str(APP_PATH), default_timeout=20).run()
    upload(app, b"1. e4 e5 2. Nf3 *")
    assert not searches
    assert not app.session_state["game_analysis_cache"]
    app.button(key="analyze_full_game").click().run()
    assert len(searches) == 4
    assert lifecycle == ["created", "closed"]
    assert len(app.session_state["analysis_cache"]) == 4
    assert len(app.session_state["game_analysis_cache"]) == 1
    assert analyzed(app)
    assert not any(element.value == "#### Move review" for element in app.markdown)

    app.slider[0].set_value(1).run()
    result = next(iter(app.session_state["game_analysis_cache"].values()))
    assert any(element.value == "#### Move review" for element in app.markdown)
    assert any("Played move:" in element.value and "1. e4" in element.value for element in app.markdown)
    assert any("Best alternative:" in element.value and result.positions[0].best_move_san in element.value for element in app.markdown)
    assert arrows[-1] == result.positions[1].best_move_uci
    assert arrows[-1] != result.positions[0].best_move_uci
    assert board_classifications[-1] == result.moves[0].classification
    assert len(searches) == 4

    previous_render_count = len(arrows)
    app.checkbox(key="show_alternative").check().run()
    assert len(arrows) == previous_render_count + 1
    assert arrows[-1] == result.positions[1].best_move_uci
    assert alternative_arrows[-1] is None
    app.checkbox(key="show_recommendation").uncheck().run()
    assert arrows[-1] is None
    assert alternative_arrows[-1] is None
    app.checkbox(key="show_alternative").uncheck().run()
    assert arrows[-1] is None and alternative_arrows[-1] is None
    app.checkbox(key="show_recommendation").check().run()
    assert arrows[-1] == result.positions[1].best_move_uci
    assert alternative_arrows[-1] is None
    assert len(searches) == 4

    app.radio(key="orientation").set_value("Black").run()
    assert len(searches) == 4 and arrows[-1] == result.positions[1].best_move_uci
    app.button(key="analyze_position").click().run()
    assert len(searches) == 4

    app.number_input(key="analysis_depth").set_value(5).run()
    assert not analyzed(app) and arrows[-1] is None
    assert board_classifications[-1] is None
    assert not any(element.value == "#### Move review" for element in app.markdown)
    app.number_input(key="analysis_depth").set_value(4).run()
    assert analyzed(app) and arrows[-1] == result.positions[1].best_move_uci

    settings["config"] = replace(settings["config"], threads=2)
    app.run()
    assert not analyzed(app) and arrows[-1] is None
    settings["config"] = replace(settings["config"], threads=1)
    app.run()
    assert analyzed(app)

    settings["fail"] = True
    app.button(key="analyze_full_game").click().run()
    assert "full search failed" in app.error[0].value
    assert analyzed(app)
    assert next(iter(app.session_state["game_analysis_cache"].values())) == result
    assert app.session_state["analysis_cache"][(app.session_state["game_source"], 0, settings["config"])] == result.positions[0]
    assert lifecycle[-2:] == ["created", "closed"]

    settings["fail"] = False
    upload(app, b"1. d4 d5 *", name="other.pgn")
    assert not analyzed(app) and arrows[-1] is None
    app.button(key="analyze_full_game").click().run()
    assert len(searches) == 8
    assert len(app.session_state["game_analysis_cache"]) == 2
    assert not app.exception


def test_classification_dashboard_and_board_toggle(monkeypatch, tmp_path):
    config = EngineConfig(tmp_path / "stockfish", 4, 1, 16)
    searches = []
    highlights = []
    graph_positions = []
    original_render = src.board_renderer.render_board
    original_figure = src.visualization.evaluation_figure

    class FakeEngine:
        def __init__(self, config):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def analyze(self, board):
            searches.append(board.fen())
            move = board.parse_uci("a2a3" if board.turn else "a7a6")
            return PositionAnalysis(board.fen(), 200 - 100 * len(board.move_stack), None,
                                    board.san(move), move.uci(), (), (), 4)

    def track_render(*args, **kwargs):
        highlights.append(kwargs.get("classification"))
        return original_render(*args, **kwargs)

    def track_figure(game, analysis, ply):
        graph_positions.append(ply)
        return original_figure(game, analysis, ply)

    monkeypatch.setattr(src.engine, "load_engine_config", lambda: config)
    monkeypatch.setattr(src.analyzer, "StockfishEngine", FakeEngine)
    monkeypatch.setattr(src.board_renderer, "render_board", track_render)
    monkeypatch.setattr(src.visualization, "evaluation_figure", track_figure)
    app = AppTest.from_file(str(APP_PATH), default_timeout=20).run()
    upload(app, b"1. e4 e5 *")
    app.button(key="analyze_full_game").click().run()
    assert len(searches) == 3
    assert any("Mistake" in label and "?" in label for label in app.radio(key="move_history").options)
    assert len(app.get("plotly_chart")) == 1
    assert [tab.label for tab in app.tabs] == ["Analysis", "AI Coach", "Moves", "Statistics"]
    app.session_state["workspace"] = "Statistics"
    app.run()
    assert len(app.metric) == 2

    app.slider[0].set_value(1).run()
    assert highlights[-1] == MoveClassification.MISTAKE
    assert graph_positions[-1] == 1
    assert any("#DF842C" in element.value and "Mistake" in element.value for element in app.get("html"))
    app.checkbox(key="show_classification").uncheck().run()
    assert highlights[-1] is None
    app.radio(key="orientation").set_value("Black").run()
    app.checkbox(key="show_classification").check().run()
    assert highlights[-1] == MoveClassification.MISTAKE
    assert graph_positions[-1] == 1
    assert len(searches) == 3
    assert not app.exception


def test_saved_game_and_analysis_load_in_new_session_without_engine(monkeypatch, tmp_path):
    executable = tmp_path / "stockfish"
    executable.write_bytes(b"mock executable")
    config = EngineConfig(executable, 4, 1, 16)
    searches = []

    class FakeEngine:
        identity = "Test Stockfish"

        def __init__(self, config):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def analyze(self, board):
            searches.append(board.fen())
            move = next(iter(board.legal_moves))
            return PositionAnalysis(board.fen(), 20, None, board.san(move), move.uci(), (), (), 4)

    monkeypatch.setattr(src.engine, "load_engine_config", lambda: config)
    monkeypatch.setattr(src.analyzer, "StockfishEngine", FakeEngine)
    first = AppTest.from_file(str(APP_PATH), default_timeout=20).run()
    upload(first, b'[White "Alice"]\n[Black "Bob"]\n[Event "Match"]\n\n1. e4 e5 *')
    first.button(key="analyze_full_game").click().run()
    assert len(searches) == 3
    assert analyzed(first)
    saved_games = src.database.list_games()
    assert len(saved_games) == 1
    run = src.database.list_analysis_runs(saved_games[0]["id"])[0]
    assert run["engine_identity"] == "Test Stockfish"

    class NeverStart:
        def __init__(self, config):
            raise AssertionError("A saved analysis must not start Stockfish")

    monkeypatch.setattr(src.analyzer, "StockfishEngine", NeverStart)
    second = AppTest.from_file(str(APP_PATH), default_timeout=20).run()
    second.radio(key="source_kind").set_value("saved").run()
    second.selectbox(key="saved_game_choice").select(saved_games[0]["id"]).run()
    assert any("Saved analysis" in item.value for item in second.caption)
    assert second.session_state["game"].total_plies == 2
    assert len(second.session_state["analysis_cache"]) == 3
    second.button[2].click().run()
    assert any("1. e4" in element.value for element in second.markdown)
    assert len(searches) == 3 and not second.exception

    alice = next(player["id"] for player in src.database.list_players() if player["name"] == "Alice")
    second.session_state["workspace"] = "Statistics"
    second.run()
    second.selectbox(key="history_player").select(alice).run()
    assert any("Analyzed games:" in element.value and "1" in element.value for element in second.markdown)
    assert not second.exception


def test_database_failure_does_not_break_game_viewing(monkeypatch):
    def fail_database():
        raise sqlite3.OperationalError("database is unavailable")

    monkeypatch.setattr(src.database, "initialize_database", fail_database)
    app = open_sample()
    assert app.warning
    assert app.session_state["game"].total_plies == 45
    assert not app.exception


def test_save_failure_keeps_completed_analysis_in_session(monkeypatch, tmp_path):
    config = EngineConfig(tmp_path / "stockfish", 4, 1, 16)

    class FakeEngine:
        def __init__(self, config):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def analyze(self, board):
            return PositionAnalysis(board.fen(), 0, None, None, None, (), (), 4)

    def fail_save(*args):
        raise sqlite3.OperationalError("disk unavailable")

    monkeypatch.setattr(src.engine, "load_engine_config", lambda: config)
    monkeypatch.setattr(src.analyzer, "StockfishEngine", FakeEngine)
    monkeypatch.setattr(src.database, "save_analysis", fail_save)
    app = AppTest.from_file(str(APP_PATH), default_timeout=20).run()
    upload(app, b"1. e4 e5 *")
    app.button(key="analyze_full_game").click().run()
    assert analyzed(app)
    assert any("could not be saved" in element.value for element in app.warning)
    assert len(app.session_state["game_analysis_cache"]) == 1
    assert not app.exception