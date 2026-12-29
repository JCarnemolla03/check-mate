from dataclasses import dataclass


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