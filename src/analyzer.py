from collections.abc import Callable
from hashlib import sha256
import json

import chess

from src.engine import StockfishEngine
from src.models import (
	EngineConfig, GameAnalysis, MoveAnalysis, MoveClassification,
	ParsedGame, PlayerStatistics, PositionAnalysis,
)


CLASSIFICATION_THRESHOLDS = (
	(10, MoveClassification.EXCELLENT),
	(25, MoveClassification.GOOD),
	(75, MoveClassification.INACCURACY),
	(150, MoveClassification.MISTAKE),
)


def centipawn_loss(before: PositionAnalysis, after: PositionAnalysis, color: str) -> int | None:
	if color not in ("white", "black"):
		raise ValueError(f"Unknown moving color: {color}")
	if (before.centipawns is None or after.centipawns is None or before.mate is not None or after.mate is not None
			or before.outcome is not None or after.outcome is not None or before.terminal is not None or after.terminal is not None):
		return None
	difference = before.centipawns - after.centipawns
	return max(0, difference if color == "white" else -difference)


def _mate_state(position: PositionAnalysis, color: str) -> str:
	if position.outcome is not None:
		if position.outcome == "1/2-1/2":
			return "normal"
		if position.outcome in ("1-0", "0-1"):
			winner = "white" if position.outcome == "1-0" else "black"
			return "win" if winner == color else "loss"
		return "unknown"
	if position.terminal is not None:
		return "unknown"
	if position.mate is not None:
		if position.mate == 0:
			return "unknown"
		white_winning = position.mate > 0
		return "win" if white_winning == (color == "white") else "loss"
	return "normal" if position.centipawns is not None else "unknown"


def classify_move(
	played_uci: str,
	color: str,
	before: PositionAnalysis,
	after: PositionAnalysis,
) -> tuple[MoveClassification, str | None]:
	loss = centipawn_loss(before, after, color)
	before_state = _mate_state(before, color)
	after_state = _mate_state(after, color)
	annotation = None
	mate_classification = MoveClassification.UNCLASSIFIED

	if before_state == "win" and after_state in ("normal", "loss"):
		annotation = "Lost a forced win."
		mate_classification = MoveClassification.BLUNDER
	elif before_state in ("normal", "win") and after_state == "loss":
		annotation = "Allowed a forced loss."
		mate_classification = MoveClassification.BLUNDER
	elif before_state == "loss" and after_state in ("normal", "win"):
		annotation = "Escaped a predicted forced loss."
	elif before_state == "win" and after_state == "win":
		annotation = "Retained a forced win."
	elif after.outcome in ("1-0", "0-1") and after_state == "win":
		annotation = f"Checkmate. {color.capitalize()} wins."

	if before.best_move_uci is not None and played_uci == before.best_move_uci:
		return MoveClassification.BEST, annotation
	if annotation is not None:
		return mate_classification, annotation
	if loss is None:
		return MoveClassification.UNCLASSIFIED, None
	for upper_bound, classification in CLASSIFICATION_THRESHOLDS:
		if loss < upper_bound:
			return classification, None
	return MoveClassification.BLUNDER, None


def game_identity(game: ParsedGame) -> str:
	content = [game.positions[0].fen, [position.uci for position in game.positions[1:]]]
	return sha256(json.dumps(content, separators=(",", ":")).encode("utf-8")).hexdigest()


def player_statistics(moves: list[MoveAnalysis], color: str) -> PlayerStatistics:
	player_moves = [move for move in moves if move.color == color]
	losses = [move.centipawn_loss for move in player_moves if move.centipawn_loss is not None]
	counts = {classification: 0 for classification in MoveClassification}
	for move in player_moves:
		counts[move.classification] += 1
	return PlayerStatistics(
		total_moves=len(player_moves),
		average_centipawn_loss=sum(losses) / len(losses) if losses else None,
		scored_moves=len(losses),
		classification_counts=counts,
	)


def analyze_game(
	game: ParsedGame,
	config: EngineConfig,
	progress: Callable[[int, int], None] | None = None,
) -> GameAnalysis:
	if not game.positions:
		raise ValueError("The game has no starting position.")
	board = chess.Board(game.positions[0].fen)
	evaluations = []
	total = len(game.positions)

	with StockfishEngine(config) as engine:
		engine_identity = getattr(engine, "identity", None)
		for index, position in enumerate(game.positions):
			if index:
				if position.uci is None:
					raise ValueError(f"Missing move at ply {position.ply}.")
				board.push_uci(position.uci)
			evaluations.append(engine.analyze(board))
			if progress is not None:
				progress(index + 1, total)

	moves = []
	for index, position in enumerate(game.positions[1:], start=1):
		if position.san is None or position.uci is None or position.color is None:
			raise ValueError(f"Missing move information at ply {position.ply}.")
		before, after = evaluations[index - 1], evaluations[index]
		classification, annotation = classify_move(position.uci, position.color, before, after)
		moves.append(MoveAnalysis(
			ply=position.ply,
			move_number=position.move_number,
			color=position.color,
			played_san=position.san,
			played_uci=position.uci,
			best_san=before.best_move_san,
			best_uci=before.best_move_uci,
			before=before,
			after=after,
			centipawn_loss=centipawn_loss(before, after, position.color),
			classification=classification,
			mate_annotation=annotation,
		))

	return GameAnalysis(
		game_id=game_identity(game),
		config=config,
		positions=tuple(evaluations),
		moves=tuple(moves),
		white=player_statistics(moves, "white"),
		black=player_statistics(moves, "black"),
		engine_identity=engine_identity,
	)
