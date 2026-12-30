from unittest.mock import MagicMock

import chess
import chess.engine
import pytest

from src.engine import StockfishEngine, board_for_position, load_engine_config
from src.game_parser import parse_pgn


@pytest.fixture
def engine_environment(monkeypatch, tmp_path):
    monkeypatch.setattr("src.engine.load_dotenv", lambda *args, **kwargs: None)
    monkeypatch.setattr("src.engine.PROJECT_ROOT", tmp_path)
    for name in ("STOCKFISH_PATH", "STOCKFISH_DEPTH", "STOCKFISH_THREADS", "STOCKFISH_HASH_MB"):
        monkeypatch.delenv(name, raising=False)
    executable = tmp_path / "stockfish"
    executable.touch()
    executable.chmod(0o755)
    monkeypatch.setenv("STOCKFISH_PATH", executable.name)
    return executable


def test_config_resolves_relative_path_and_overrides_depth(engine_environment, monkeypatch):
    monkeypatch.setenv("STOCKFISH_THREADS", "3")
    config = load_engine_config(depth=7)

    assert config.path == engine_environment
    assert (config.depth, config.threads, config.hash_mb) == (7, 3, 128)


@pytest.mark.parametrize("name,value", [
    ("STOCKFISH_DEPTH", "0"),
    ("STOCKFISH_DEPTH", "abc"),
    ("STOCKFISH_THREADS", "0"),
    ("STOCKFISH_HASH_MB", "-1"),
])
def test_invalid_config_is_rejected(engine_environment, monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    with pytest.raises(ValueError, match=name):
        load_engine_config()


def test_missing_executable(engine_environment, monkeypatch):
    monkeypatch.setenv("STOCKFISH_PATH", "missing-stockfish")
    with pytest.raises(ValueError, match="not found"):
        load_engine_config()


@pytest.fixture
def mock_engine(engine_environment, monkeypatch):
    engine = MagicMock()
    monkeypatch.setattr(chess.engine.SimpleEngine, "popen_uci", lambda path: engine)
    return engine


@pytest.mark.parametrize("score,expected_cp,expected_mate", [
    (chess.engine.PovScore(chess.engine.Cp(42), chess.WHITE), 42, None),
    (chess.engine.PovScore(chess.engine.Cp(42), chess.BLACK), -42, None),
    (chess.engine.PovScore(chess.engine.Mate(3), chess.WHITE), None, 3),
    (chess.engine.PovScore(chess.engine.Mate(3), chess.BLACK), None, -3),
    (chess.engine.PovScore(chess.engine.Mate(-2), chess.WHITE), None, -2),
])
def test_white_perspective_scores_and_pv(mock_engine, score, expected_cp, expected_mate):
    mock_engine.analyse.return_value = {
        "score": score,
        "pv": [chess.Move.from_uci(move) for move in ["e2e4", "e7e5", "g1f3"]],
        "depth": 9,
    }
    board = chess.Board()
    fen_before = board.fen()
    with StockfishEngine(load_engine_config(depth=10)) as engine:
        analysis = engine.analyze(board)

    assert (analysis.centipawns, analysis.mate) == (expected_cp, expected_mate)
    assert (analysis.best_move_san, analysis.best_move_uci) == ("e4", "e2e4")
    assert analysis.pv_san == ("e4", "e5", "Nf3")
    assert analysis.pv_uci == ("e2e4", "e7e5", "g1f3")
    assert analysis.depth == 9
    assert analysis.fen == board.fen() == fen_before
    assert not board.move_stack
    assert mock_engine.analyse.call_args.args[1].depth == 10
    mock_engine.configure.assert_called_once_with({"Threads": 2, "Hash": 128})
    mock_engine.quit.assert_called_once()


@pytest.mark.parametrize("pv_info", [{}, {"pv": None}, {"pv": []}])
def test_missing_pv_and_score(mock_engine, pv_info):
    mock_engine.analyse.return_value = {"depth": 4, **pv_info}
    with StockfishEngine(load_engine_config()) as engine:
        analysis = engine.analyze(chess.Board())
    assert analysis.best_move_san is analysis.best_move_uci is None
    assert analysis.pv_san == analysis.pv_uci == ()
    assert analysis.centipawns is analysis.mate is None
    assert analysis.depth == 4


@pytest.mark.parametrize("fen,description", [
    ("7k/6Q1/6K1/8/8/8/8/8 b - - 0 1", "Checkmate. White wins."),
    ("7k/5Q2/6K1/8/8/8/8/8 b - - 0 1", "Stalemate. Draw."),
])
def test_terminal_positions_do_not_search(mock_engine, fen, description):
    with StockfishEngine(load_engine_config()) as engine:
        analysis = engine.analyze(chess.Board(fen))
    assert analysis.terminal == description
    assert analysis.outcome == ("1-0" if "wins" in description else "1/2-1/2")
    assert analysis.best_move_uci is None
    assert analysis.centipawns is analysis.mate is analysis.depth is None
    mock_engine.analyse.assert_not_called()


def test_board_reconstruction_retains_repetition_history():
    game = parse_pgn("1. Nf3 Nf6 2. Ng1 Ng8 3. Nf3 Nf6 4. Ng1 Ng8 *")
    board = board_for_position(game, game.total_plies)
    assert board.fen() == game.positions[-1].fen
    assert board.is_repetition(3)
    assert len(board.move_stack) == 8


def test_board_reconstruction_supports_black_to_move():
    game = parse_pgn('[SetUp "1"]\n[FEN "7k/8/8/8/8/8/8/K7 b - - 0 37"]\n\n37... Kg7 38. Kb2 *')
    board = board_for_position(game, 2)
    assert board.fen() == game.positions[2].fen
    assert len(board.move_stack) == 2


def test_engine_cleanup_after_analysis_error(mock_engine):
    mock_engine.analyse.side_effect = RuntimeError("search failed")
    with pytest.raises(RuntimeError, match="search failed"):
        with StockfishEngine(load_engine_config()) as engine:
            engine.analyze(chess.Board())
    mock_engine.quit.assert_called_once()


def test_engine_cleanup_after_configuration_error(mock_engine):
    mock_engine.configure.side_effect = chess.engine.EngineError("unsupported option")
    with pytest.raises(RuntimeError, match="Could not start or configure Stockfish"):
        with StockfishEngine(load_engine_config()):
            pass
    mock_engine.quit.assert_called_once()


def test_engine_startup_failure(engine_environment, monkeypatch):
    def fail_start(path):
        raise OSError("cannot launch")

    monkeypatch.setattr(chess.engine.SimpleEngine, "popen_uci", fail_start)
    with pytest.raises(RuntimeError, match="cannot launch"):
        with StockfishEngine(load_engine_config()):
            pass


def test_real_stockfish_if_available():
    try:
        config = load_engine_config(depth=2)
    except ValueError as error:
        if "not found" in str(error) or "not executable" in str(error):
            pytest.skip(str(error))
        raise
    with StockfishEngine(config) as engine:
        board = chess.Board()
        result = engine.analyze(board)
    assert result.fen == board.fen()
    assert result.depth is not None
    assert result.best_move_uci in {move.uci() for move in board.legal_moves}