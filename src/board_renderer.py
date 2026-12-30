import chess
import chess.svg

from src.models import GamePosition, MoveClassification
from src.visual_style import CLASSIFICATION_STYLES


def render_board(
    position: GamePosition,
    flipped: bool = False,
    size: int = 480,
    recommended_move: str | None = None,
    alternative_move: str | None = None,
    classification: MoveClassification | None = None,
) -> str:
    """Render a game position as an SVG chessboard."""

    board = chess.Board(position.fen)

    last_move = (
        chess.Move.from_uci(position.uci)
        if position.uci
        else None
    )

    orientation = (
        chess.BLACK if flipped else chess.WHITE
    )

    arrows = []
    if recommended_move:
        move = chess.Move.from_uci(recommended_move)
        arrows.append(chess.svg.Arrow(move.from_square, move.to_square, color="#4cc9f0cc"))
    if alternative_move:
        move = chess.Move.from_uci(alternative_move)
        arrows.append(chess.svg.Arrow(move.from_square, move.to_square, color="#ffb547cc"))

    colors = {
        "square light": "#dce7e6",
        "square dark": "#688894",
        "square light lastmove": "#92e6f4",
        "square dark lastmove": "#4cc9f0",
    }
    if position.ply > 0 and last_move and classification in (MoveClassification.MISTAKE, MoveClassification.BLUNDER):
        color = CLASSIFICATION_STYLES[classification].color
        colors["square light lastmove"] = color
        colors["square dark lastmove"] = color

    return chess.svg.board(
        board=board,
        orientation=orientation,
        lastmove=last_move,
        check=board.king(board.turn) if board.is_check() else None,
        arrows=arrows,
        size=size,
        coordinates=True,
        colors=colors,
    )