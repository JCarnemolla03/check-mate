import os
from pathlib import Path

import chess
import chess.engine
from dotenv import load_dotenv

from src.models import EngineConfig, ParsedGame, PositionAnalysis


PROJECT_ROOT = Path(__file__).resolve().parents[1]


def load_engine_config(depth: int | None = None) -> EngineConfig:
	"""Load settings without starting an engine or changing the working directory."""
	load_dotenv(PROJECT_ROOT / ".env")
	default_path = "bin/stockfish.exe" if os.name == "nt" else "bin/stockfish"
	path_text = os.environ.get("STOCKFISH_PATH", default_path).strip()
	if not path_text:
		raise ValueError("STOCKFISH_PATH must name a Stockfish executable.")
	path = Path(path_text).expanduser()
	if not path.is_absolute():
		path = PROJECT_ROOT / path
	path = path.resolve()

	values = {}
	for name, default, minimum, maximum in [
		("STOCKFISH_DEPTH", "15", 1, 30),
		("STOCKFISH_THREADS", "2", 1, 512),
		("STOCKFISH_HASH_MB", "128", 1, 131072),
	]:
		raw = depth if name == "STOCKFISH_DEPTH" and depth is not None else os.environ.get(name, default)
		try:
			value = int(raw)
		except (TypeError, ValueError) as error:
			raise ValueError(f"{name} must be an integer between {minimum} and {maximum}.") from error
		if not minimum <= value <= maximum:
			raise ValueError(f"{name} must be an integer between {minimum} and {maximum}.")
		values[name] = value

	if not path.is_file():
		raise ValueError(f"Stockfish executable not found: {path}. Set STOCKFISH_PATH to its location.")
	if not os.access(path, os.X_OK):
		raise ValueError(f"Stockfish executable is not executable: {path}.")

	return EngineConfig(path, values["STOCKFISH_DEPTH"], values["STOCKFISH_THREADS"], values["STOCKFISH_HASH_MB"])


def board_for_position(game: ParsedGame, ply: int) -> chess.Board:
	"""Rebuild a position with all recorded moves for repetition detection."""
	if not 0 <= ply < len(game.positions):
		raise ValueError(f"Position {ply} is outside the game.")
	board = chess.Board(game.positions[0].fen)
	for position in game.positions[1:ply + 1]:
		if position.uci is None:
			raise ValueError(f"Missing move at ply {position.ply}.")
		board.push_uci(position.uci)
	return board


class StockfishEngine:
	def __init__(self, config: EngineConfig):
		self.config = config
		self._engine: chess.engine.SimpleEngine | None = None

	@property
	def identity(self) -> str | None:
		return self._engine.id.get("name") if self._engine is not None else None

	def __enter__(self):
		try:
			self._engine = chess.engine.SimpleEngine.popen_uci(str(self.config.path))
			self._engine.configure({"Threads": self.config.threads, "Hash": self.config.hash_mb})
		except Exception as error:
			self.close()
			raise RuntimeError(f"Could not start or configure Stockfish: {error}") from error
		return self

	def close(self):
		if self._engine is not None:
			engine, self._engine = self._engine, None
			try:
				engine.quit()
			except Exception:
				engine.close()

	def __exit__(self, exc_type, exc_value, traceback):
		self.close()

	def analyze(self, board: chess.Board) -> PositionAnalysis:
		if self._engine is None:
			raise RuntimeError("Stockfish is not running. Use the engine as a context manager.")

		outcome = board.outcome()
		if outcome is not None:
			reason = outcome.termination.name.replace("_", " ").capitalize()
			result = "Draw" if outcome.winner is None else f"{'White' if outcome.winner else 'Black'} wins"
			return PositionAnalysis(board.fen(), None, None, None, None, (), (), None, f"{reason}. {result}.", outcome.result())

		info = self._engine.analyse(board, chess.engine.Limit(depth=self.config.depth))
		score = info.get("score")
		white_score = score.white() if score is not None else None
		pv_board = board.copy()
		pv_san = []
		pv_uci = []
		for move in info.get("pv") or []:
			if not pv_board.is_legal(move):
				raise RuntimeError(f"Stockfish returned an illegal principal variation move: {move.uci()}.")
			pv_san.append(pv_board.san(move))
			pv_uci.append(move.uci())
			pv_board.push(move)

		return PositionAnalysis(
			fen=board.fen(),
			centipawns=white_score.score() if white_score is not None else None,
			mate=white_score.mate() if white_score is not None else None,
			best_move_san=pv_san[0] if pv_san else None,
			best_move_uci=pv_uci[0] if pv_uci else None,
			pv_san=tuple(pv_san),
			pv_uci=tuple(pv_uci),
			depth=info.get("depth"),
		)
