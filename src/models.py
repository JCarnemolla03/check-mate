from dataclasses import dataclass
from enum import Enum
from pathlib import Path


@dataclass(frozen=True)
class EngineConfig:
    path: Path
    depth: int
    threads: int
    hash_mb: int


@dataclass(frozen=True)
class PositionAnalysis:
    fen: str
    centipawns: int | None
    mate: int | None
    best_move_san: str | None
    best_move_uci: str | None
    pv_san: tuple[str, ...]
    pv_uci: tuple[str, ...]
    depth: int | None
    terminal: str | None = None
    outcome: str | None = None


class MoveClassification(str, Enum):
    BEST = "Best"
    EXCELLENT = "Excellent"
    GOOD = "Good"
    INACCURACY = "Inaccuracy"
    MISTAKE = "Mistake"
    BLUNDER = "Blunder"
    UNCLASSIFIED = "Unclassified"


@dataclass(frozen=True)
class MoveAnalysis:
    ply: int
    move_number: int
    color: str
    played_san: str
    played_uci: str
    best_san: str | None
    best_uci: str | None
    before: PositionAnalysis
    after: PositionAnalysis
    centipawn_loss: int | None
    classification: MoveClassification
    mate_annotation: str | None = None


@dataclass(frozen=True)
class PlayerStatistics:
    total_moves: int
    average_centipawn_loss: float | None
    scored_moves: int
    classification_counts: dict[MoveClassification, int]


@dataclass(frozen=True)
class GameAnalysis:
    game_id: str
    config: EngineConfig
    positions: tuple[PositionAnalysis, ...]
    moves: tuple[MoveAnalysis, ...]
    white: PlayerStatistics
    black: PlayerStatistics
    engine_identity: str | None = None


@dataclass(frozen=True)
class GamePosition:
    ply: int
    move_number: int
    fen: str
    san: str | None
    uci: str | None
    color: str | None


@dataclass
class ParsedGame:
    headers: dict[str, str]
    positions: list[GamePosition]

    @property
    def total_plies(self) -> int:
        return len(self.positions) - 1