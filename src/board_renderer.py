import chess
import chess.svg

from src.models import GamePosition


def render_board(
    position: GamePosition,
    flipped: bool = False,
    size: int = 480,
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

    return chess.svg.board(
        board=board,
        orientation=orientation,
        lastmove=last_move,
        check=board.king(board.turn) if board.is_check() else None,
        size=size,
        coordinates=True,
        colors={
            "square light": "#dce7e6",
            "square dark": "#688894",
            "square light lastmove": "#92e6f4",
            "square dark lastmove": "#4cc9f0",
        },
    )