from io import StringIO
from pathlib import Path
import re

import chess
import chess.pgn

from src.models import GamePosition, ParsedGame


_MOVE_NUMBER = re.compile(r"\d+\.(?:\.\.)?")
_RESULTS = {"1-0", "0-1", "1/2-1/2", "*"}


class _GameBuilder(chess.pgn.GameBuilder):
    def parse_san(self, board: chess.Board, san: str) -> chess.Move:
        try:
            return super().parse_san(board, san)
        except ValueError as error:
            raise ValueError(
                f"Illegal move at ply {len(board.move_stack) + 1}: {san}"
            ) from error


def _first_game_text(pgn_text: str) -> str:
    """Validate movetext tokens and isolate the first game for python-chess.

    Token recognition follows python-chess; PGN extensions outside its lexer,
    nested brace comments, and malformed variation delimiters are unsupported.
    This is not a full PGN conformance check for headers or annotation placement.
    """
    stream = StringIO(pgn_text)
    line = stream.readline().lstrip("\ufeff")
    while line.isspace() or line.startswith(("%", ";")):
        line = stream.readline()

    empty_lines = 0
    while line:
        if line.startswith(("%", ";")):
            line = stream.readline()
            continue
        if empty_lines < 1 and line.isspace():
            empty_lines += 1
            line = stream.readline()
            continue
        if not line.startswith("["):
            break
        empty_lines = 0
        line = stream.readline()

    index = stream.tell() - len(line)
    variation_depth = 0
    while index < len(pgn_text):
        if index == 0 or pgn_text[index - 1] == "\n":
            line_end = pgn_text.find("\n", index)
            line_end = len(pgn_text) if line_end == -1 else line_end + 1
            line = pgn_text[index:line_end]
            if line.isspace():
                break
            if line.startswith(("%", ";")):
                index = line_end
                continue

        character = pgn_text[index]
        if character.isspace() or character in "+#":
            index += 1
            continue
        if character == "{":
            end = pgn_text.find("}", index + 1)
            if end == -1 or "{" in pgn_text[index + 1:end]:
                raise ValueError("Invalid or unclosed PGN brace comment.")
            index = end + 1
            continue
        if character == ";":
            end = pgn_text.find("\n", index)
            index = len(pgn_text) if end == -1 else end + 1
            continue

        move_number = _MOVE_NUMBER.match(pgn_text, index)
        if move_number:
            index = move_number.end()
            continue

        token = chess.pgn.MOVETEXT_REGEX.match(pgn_text, index)
        if token is None:
            invalid = pgn_text[index:].split(maxsplit=1)[0]
            raise ValueError(f"Unrecognized PGN movetext near {invalid!r}.")

        text = token.group(0)
        if text == "(":
            variation_depth += 1
        elif text == ")":
            variation_depth -= 1
            if variation_depth < 0:
                raise ValueError("Unmatched PGN variation delimiter ')'.")
        elif text in _RESULTS and variation_depth == 0:
            return pgn_text[:token.end()]
        index = token.end()

    if variation_depth:
        raise ValueError("Unclosed PGN variation.")
    return pgn_text[:index]


def parse_pgn(pgn_text: str) -> ParsedGame:
    """Parse a single standard chess game."""

    if not pgn_text.strip():
        raise ValueError("PGN content is empty.")

    stream = StringIO(_first_game_text(pgn_text))
    game = chess.pgn.read_game(stream, Visitor=_GameBuilder)

    if game is None:
        raise ValueError("No chess game found.")

    if game.errors:
        raise ValueError(f"Invalid PGN: {game.errors}")

    board = game.board()

    if type(board) is not chess.Board or board.chess960:
        raise ValueError("Only standard chess is supported.")

    if not board.is_valid():
        raise ValueError("Invalid starting position.")

    positions = [
        GamePosition(
            ply=0,
            move_number=board.fullmove_number,
            fen=board.fen(),
            san=None,
            uci=None,
            color=None,
        )
    ]

    for ply, move in enumerate(game.mainline_moves(), start=1):
        if not board.is_legal(move):
            raise ValueError(f"Illegal move at ply {ply}: {move.uci()}")

        san = board.san(move)
        uci = move.uci()
        move_number = board.fullmove_number
        color = "white" if board.turn == chess.WHITE else "black"

        board.push(move)

        positions.append(
            GamePosition(
                ply=ply,
                move_number=move_number,
                fen=board.fen(),
                san=san,
                uci=uci,
                color=color,
            )
        )

    if len(positions) == 1:
        raise ValueError("The game contains no moves.")

    return ParsedGame(
        headers=dict(game.headers),
        positions=positions,
    )


def load_pgn(path: str | Path) -> ParsedGame:
    """Load a PGN game from a local file."""

    text = Path(path).read_text(encoding="utf-8-sig")
    return parse_pgn(text)