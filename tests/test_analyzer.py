from copy import deepcopy
from pathlib import Path

import chess
import pytest

import src.analyzer
from src.analyzer import analyze_game, centipawn_loss, classify_move, game_identity
from src.engine import load_engine_config
from src.game_parser import parse_pgn
from src.models import EngineConfig, MoveClassification, PositionAnalysis


def position(cp=None, mate=None, best=None, outcome=None):
	return PositionAnalysis("", cp, mate, None, best, (), (), None, outcome=outcome)


@pytest.mark.parametrize("color,before,after,expected", [
	("white", 100, 70, 30),
	("black", 70, 100, 30),
	("white", 70, 100, 0),
	("black", 100, 70, 0),
])
def test_centipawn_loss(color, before, after, expected):
	assert centipawn_loss(position(cp=before), position(cp=after), color) == expected


@pytest.mark.parametrize("loss,expected", [
	(0, MoveClassification.EXCELLENT), (9, MoveClassification.EXCELLENT),
	(10, MoveClassification.GOOD), (24, MoveClassification.GOOD),
	(25, MoveClassification.INACCURACY), (74, MoveClassification.INACCURACY),
	(75, MoveClassification.MISTAKE), (149, MoveClassification.MISTAKE),
	(150, MoveClassification.BLUNDER),
])
def test_classification_boundaries(loss, expected):
	assert classify_move("e2e4", "white", position(cp=100), position(cp=100-loss))[0] == expected


def test_best_move_takes_precedence():
	assert classify_move("e2e4", "white", position(cp=100, best="e2e4"), position(cp=-200))[0] == MoveClassification.BEST
	assert classify_move("e2e4", "white", position(best="e2e4"), position())[0] == MoveClassification.BEST


@pytest.mark.parametrize("color,before,after,expected,annotation", [
	("white", position(mate=3), position(cp=100), MoveClassification.BLUNDER, "Lost a forced win."),
	("black", position(mate=-3), position(cp=0), MoveClassification.BLUNDER, "Lost a forced win."),
	("white", position(cp=0), position(mate=-2), MoveClassification.BLUNDER, "Allowed a forced loss."),
	("black", position(cp=0), position(mate=2), MoveClassification.BLUNDER, "Allowed a forced loss."),
	("white", position(mate=-3), position(cp=-200), MoveClassification.UNCLASSIFIED, "Escaped a predicted forced loss."),
	("black", position(mate=3), position(cp=200), MoveClassification.UNCLASSIFIED, "Escaped a predicted forced loss."),
	("white", position(mate=2), position(mate=4), MoveClassification.UNCLASSIFIED, "Retained a forced win."),
	("black", position(mate=-2), position(mate=-4), MoveClassification.UNCLASSIFIED, "Retained a forced win."),
	("white", position(mate=3), position(outcome="1/2-1/2"), MoveClassification.BLUNDER, "Lost a forced win."),
	("black", position(mate=3), position(outcome="1/2-1/2"), MoveClassification.UNCLASSIFIED, "Escaped a predicted forced loss."),
	("white", position(mate=1), position(outcome="1-0"), MoveClassification.UNCLASSIFIED, "Retained a forced win."),
	("white", position(cp=20), position(outcome="1-0"), MoveClassification.UNCLASSIFIED, "Checkmate. White wins."),
	("black", position(cp=-20), position(outcome="0-1"), MoveClassification.UNCLASSIFIED, "Checkmate. Black wins."),
])
def test_mate_transitions(color, before, after, expected, annotation):
	assert classify_move("e2e4", color, before, after) == (expected, annotation)
	assert centipawn_loss(before, after, color) is None


def test_missing_scores_and_ambiguous_mate_zero_are_unclassified():
	assert classify_move("e2e4", "white", position(), position(mate=-2))[0] == MoveClassification.UNCLASSIFIED
	assert classify_move("e2e4", "white", position(cp=0), position(mate=0))[0] == MoveClassification.UNCLASSIFIED
	assert centipawn_loss(position(cp=20), position(cp=0, outcome="1/2-1/2"), "white") is None


def test_full_game_replays_once_and_aggregates(monkeypatch):
	game = parse_pgn("1. e4 e5 2. Nf3 Nc6 *")
	original = deepcopy(game)
	config = EngineConfig(Path("stockfish"), 4, 1, 16)
	progress = []
	calls = []
	lifecycle = []
	scores = [100, 80, 110, None, 70]

	class FakeEngine:
		def __init__(self, received):
			assert received == config
			lifecycle.append("created")

		def __enter__(self):
			lifecycle.append("entered")
			return self

		def __exit__(self, *args):
			lifecycle.append("closed")

		def analyze(self, board):
			calls.append(board.copy())
			score = scores[len(calls) - 1]
			best = chess.Move.from_uci("a2a3" if board.turn == chess.WHITE else "a7a6")
			return PositionAnalysis(board.fen(), score, None, board.san(best), best.uci(), (), (), 4)

	monkeypatch.setattr(src.analyzer, "StockfishEngine", FakeEngine)
	result = analyze_game(game, config, lambda completed, total: progress.append((completed, total)))

	assert lifecycle == ["created", "entered", "closed"]
	assert len(calls) == len(game.positions) == 5
	assert [len(board.move_stack) for board in calls] == [0, 1, 2, 3, 4]
	assert [board.fen() for board in calls] == [position.fen for position in game.positions]
	assert progress == [(index, 5) for index in range(1, 6)]
	assert game == original
	assert result.config == config and result.game_id == game_identity(game)
	assert len(result.positions) == 5 and len(result.moves) == 4
	for index, move in enumerate(result.moves, start=1):
		assert move.ply == index
		assert move.before is result.positions[index - 1]
		assert move.after is result.positions[index]
		assert move.best_uci == result.positions[index - 1].best_move_uci
		assert move.played_uci == game.positions[index].uci
	assert (result.white.total_moves, result.white.scored_moves, result.white.average_centipawn_loss) == (2, 1, 20)
	assert (result.black.total_moves, result.black.scored_moves, result.black.average_centipawn_loss) == (2, 1, 30)
	for stats in (result.white, result.black):
		assert sum(stats.classification_counts.values()) == stats.total_moves
		assert stats.classification_counts[MoveClassification.UNCLASSIFIED] == 1
	assert result.white.classification_counts[MoveClassification.GOOD] == 1
	assert result.black.classification_counts[MoveClassification.INACCURACY] == 1


def test_custom_start_and_repetition_history_in_pipeline(monkeypatch):
	boards = []

	class FakeEngine:
		def __init__(self, config):
			pass

		def __enter__(self):
			return self

		def __exit__(self, *args):
			pass

		def analyze(self, board):
			boards.append(board.copy())
			return PositionAnalysis(board.fen(), None, None, None, None, (), (), None)

	monkeypatch.setattr(src.analyzer, "StockfishEngine", FakeEngine)
	config = EngineConfig(Path("stockfish"), 2, 1, 16)
	custom = parse_pgn('[SetUp "1"]\n[FEN "7k/8/8/8/8/8/8/K7 b - - 0 37"]\n\n37... Kg7 38. Kb2 *')
	result = analyze_game(custom, config)
	assert (result.moves[0].move_number, result.moves[0].color) == (37, "black")
	assert (result.moves[1].move_number, result.moves[1].color) == (38, "white")
	assert result.white.average_centipawn_loss is None and result.white.scored_moves == 0
	assert result.black.average_centipawn_loss is None and result.black.scored_moves == 0
	assert boards[0].fen() == custom.positions[0].fen

	boards.clear()
	repeated = parse_pgn("1. Nf3 Nf6 2. Ng1 Ng8 3. Nf3 Nf6 4. Ng1 Ng8 *")
	analyze_game(repeated, config)
	assert len(boards) == repeated.total_plies + 1
	assert boards[-1].is_repetition(3)


def test_full_game_cleanup_when_search_fails(monkeypatch):
	lifecycle = []

	class FailingEngine:
		def __init__(self, config):
			pass

		def __enter__(self):
			return self

		def __exit__(self, *args):
			lifecycle.append("closed")

		def analyze(self, board):
			raise RuntimeError("search failed")

	monkeypatch.setattr(src.analyzer, "StockfishEngine", FailingEngine)
	config = EngineConfig(Path("stockfish"), 2, 1, 16)
	with pytest.raises(RuntimeError, match="search failed"):
		analyze_game(parse_pgn("1. e4 *"), config)
	assert lifecycle == ["closed"]


def test_full_game_cleanup_when_progress_callback_fails(monkeypatch):
	lifecycle = []

	class FakeEngine:
		def __init__(self, config):
			pass

		def __enter__(self):
			return self

		def __exit__(self, *args):
			lifecycle.append("closed")

		def analyze(self, board):
			return PositionAnalysis(board.fen(), 0, None, None, None, (), (), 2)

	def fail_progress(completed, total):
		raise RuntimeError("progress failed")

	monkeypatch.setattr(src.analyzer, "StockfishEngine", FakeEngine)
	config = EngineConfig(Path("stockfish"), 2, 1, 16)
	with pytest.raises(RuntimeError, match="progress failed"):
		analyze_game(parse_pgn("1. e4 *"), config, fail_progress)
	assert lifecycle == ["closed"]


def test_short_real_stockfish_game_if_available():
	try:
		config = load_engine_config(depth=2)
	except ValueError as error:
		if "not found" in str(error) or "not executable" in str(error):
			pytest.skip(str(error))
		raise
	game = parse_pgn("1. e4 e5 *")
	result = analyze_game(game, config)
	assert len(result.positions) == 3 and len(result.moves) == 2
	assert [position.fen for position in result.positions] == [position.fen for position in game.positions]
