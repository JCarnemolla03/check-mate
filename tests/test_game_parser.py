from pathlib import Path
from xml.etree import ElementTree

import chess
import pytest

from src.game_parser import load_pgn, parse_pgn
from src.board_renderer import render_board


SAMPLE_PGN = """
[White "Player A"]
[Black "Player B"]
[Result "*"]

1. e4 e5 2. Nf3 Nc6 *
"""


def test_parse_game_metadata():
    game = parse_pgn(SAMPLE_PGN)

    assert game.headers["White"] == "Player A"
    assert game.headers["Black"] == "Player B"


def test_position_count():
    game = parse_pgn(SAMPLE_PGN)

    assert game.total_plies == 4
    assert len(game.positions) == 5


def test_each_mainline_position_and_move_fields():
    game = parse_pgn(SAMPLE_PGN)
    board = chess.Board()
    for ply, (position, san) in enumerate(zip(game.positions[1:], ["e4", "e5", "Nf3", "Nc6"]), start=1):
        move = board.parse_san(san)
        assert (position.ply, position.move_number, position.color) == (
            ply, board.fullmove_number, "white" if board.turn == chess.WHITE else "black"
        )
        assert (position.san, position.uci) == (san, move.uci())
        board.push(move)
        assert position.fen == board.fen()


def test_starting_position():
    game = parse_pgn(SAMPLE_PGN)

    assert game.positions[0].fen == chess.Board().fen()
    assert game.positions[0].san is None


def test_move_notation():
    game = parse_pgn(SAMPLE_PGN)

    assert game.positions[1].san == "e4"
    assert game.positions[1].uci == "e2e4"
    assert game.positions[1].color == "white"


def test_final_position():
    game = parse_pgn(SAMPLE_PGN)

    board = chess.Board()

    for move in ["e4", "e5", "Nf3", "Nc6"]:
        board.push_san(move)

    assert game.positions[-1].fen == board.fen()


def test_empty_pgn():
    with pytest.raises(ValueError):
        parse_pgn("")


def test_illegal_move():
    with pytest.raises(ValueError):
        parse_pgn("1. e5 *")


def test_null_move_is_illegal():
    with pytest.raises(ValueError, match=r"ply 2: 0000"):
        parse_pgn("1. e4 -- *")


def test_board_renderer():
    game = parse_pgn(SAMPLE_PGN)

    svg = render_board(game.positions[1])

    assert "<svg" in svg
    assert "</svg>" in svg


@pytest.mark.parametrize(
    ("moves", "white_king", "white_rook", "black_king", "black_rook"),
    [
        ("1. O-O O-O-O *", chess.G1, chess.F1, chess.C8, chess.D8),
        ("1. O-O-O O-O *", chess.C1, chess.D1, chess.G8, chess.F8),
    ],
)
def test_castling(moves, white_king, white_rook, black_king, black_rook):
    pgn = '[SetUp "1"]\n[FEN "r3k2r/8/8/8/8/8/8/R3K2R w KQkq - 0 1"]\n\n' + moves
    game = parse_pgn(pgn)
    board = chess.Board(game.positions[-1].fen)

    assert board.piece_at(white_king) == chess.Piece(chess.KING, chess.WHITE)
    assert board.piece_at(white_rook) == chess.Piece(chess.ROOK, chess.WHITE)
    assert board.piece_at(black_king) == chess.Piece(chess.KING, chess.BLACK)
    assert board.piece_at(black_rook) == chess.Piece(chess.ROOK, chess.BLACK)
    assert not board.has_castling_rights(chess.WHITE)
    assert not board.has_castling_rights(chess.BLACK)


@pytest.mark.parametrize(("promotion", "piece"), [("Q", chess.QUEEN), ("N", chess.KNIGHT)])
def test_promotion_and_underpromotion(promotion, piece):
    pgn = '[SetUp "1"]\n[FEN "7k/P7/8/8/8/8/8/7K w - - 0 1"]\n\n'
    game = parse_pgn(pgn + f"1. a8={promotion} *")
    board = chess.Board(game.positions[-1].fen)

    assert board.piece_at(chess.A8) == chess.Piece(piece, chess.WHITE)
    assert board.piece_at(chess.A7) is None
    assert game.positions[-1].uci == f"a7a8{promotion.lower()}"


def test_en_passant():
    game = parse_pgn("1. e4 a6 2. e5 d5 3. exd6 *")
    board = chess.Board(game.positions[-1].fen)

    assert game.positions[-1].uci == "e5d6"
    assert board.piece_at(chess.D6) == chess.Piece(chess.PAWN, chess.WHITE)
    assert board.piece_at(chess.D5) is None
    assert board.piece_at(chess.E5) is None


def test_checkmate():
    game = parse_pgn("1. f3 e5 2. g4 Qh4# 0-1")

    assert game.positions[-1].san == "Qh4#"
    assert chess.Board(game.positions[-1].fen).is_checkmate()


def test_black_to_move_custom_start_and_move_numbers():
    fen = "7k/8/8/8/8/8/8/K7 b - - 0 37"
    game = parse_pgn(f'[SetUp "1"]\n[FEN "{fen}"]\n\n37... Kg7 38. Kb2 *')

    assert game.positions[0].fen == fen
    assert game.positions[0].move_number == 37
    assert [(position.ply, position.move_number, position.color) for position in game.positions[1:]] == [
        (1, 37, "black"),
        (2, 38, "white"),
    ]
    board = chess.Board(game.positions[-1].fen)
    assert board.piece_at(chess.G7) == chess.Piece(chess.KING, chess.BLACK)
    assert board.piece_at(chess.B2) == chess.Piece(chess.KING, chess.WHITE)


@pytest.mark.parametrize("fen", ["invalid", "8/8/8/8/8/8/8/8 w - - 0 1"])
def test_invalid_starting_positions(fen):
    with pytest.raises(ValueError):
        parse_pgn(f'[SetUp "1"]\n[FEN "{fen}"]\n\n*')


@pytest.mark.parametrize("variant", ["Atomic", "Chess960", "UnknownVariant"])
def test_unsupported_variants(variant):
    with pytest.raises(ValueError):
        parse_pgn(f'[Variant "{variant}"]\n\n1. e4 *')


@pytest.mark.parametrize("move", ["--", "Z0", "0000", "@@@@"])
def test_null_move_spellings(move):
    with pytest.raises(ValueError, match=r"ply 2: 0000"):
        parse_pgn(f"1. e4 {move} *")


def test_illegal_move_reports_ply_and_san():
    with pytest.raises(ValueError, match=r"ply 3: Ke3"):
        parse_pgn("1. e4 e5 2. Ke3 *")


@pytest.mark.parametrize("text", ["1. e4 e9 e5 *", "1. e4 gibberish e5 *", "1. e4 $x e5 *"])
def test_malformed_movetext(text):
    with pytest.raises(ValueError, match="Unrecognized PGN movetext"):
        parse_pgn(text)


@pytest.mark.parametrize("text", ["1. e4 {unclosed", "1. e4 (1... e5 *", "1. e4 ) *"])
def test_malformed_comments_and_variations(text):
    with pytest.raises(ValueError):
        parse_pgn(text)


def test_comments_annotations_and_nested_variations():
    pgn = '''[Event "Annotated game"]

1. e4! { A comment with e9 and a blank line.

Still a comment. } e5 $1 (1... c5!? (1... e6?!))
2. Nf3 ; A comment with -- and e9.
2... Nc6!! 3. Bb5? a6?? *
'''
    game = parse_pgn(pgn)
    board = chess.Board()
    for san in ["e4", "e5", "Nf3", "Nc6", "Bb5", "a6"]:
        board.push_san(san)

    assert game.headers["Event"] == "Annotated game"
    assert [position.san for position in game.positions[1:]] == [
        "e4", "e5", "Nf3", "Nc6", "Bb5", "a6"
    ]
    assert game.positions[-1].fen == board.fen()


def test_bom_and_escape_lines():
    game = parse_pgn('\ufeff% ignored e9\n[Event "Example"]\n\n1. e4\n% ignored --\ne5 *')

    assert game.headers["Event"] == "Example"
    assert [position.san for position in game.positions[1:]] == ["e4", "e5"]


@pytest.mark.parametrize("separator", ["\n\n", " "])
def test_ignores_subsequent_games(separator):
    game = parse_pgn("1. e4 e5 *" + separator + "1. e4 e9 *")

    assert [position.san for position in game.positions[1:]] == ["e4", "e5"]


def test_first_game_without_result_before_next_game():
    game = parse_pgn("1. e4 e5\n\n[Event \"Next game\"]\n\n1. e4 e9 *")

    assert [position.san for position in game.positions[1:]] == ["e4", "e5"]


def _svg_elements(svg, class_name):
    root = ElementTree.fromstring(svg)
    return [element for element in root.iter() if class_name in element.get("class", "").split()]


def _svg_square(svg, square):
    return next(element for element in _svg_elements(svg, "square") if square in element.get("class", "").split())


def test_board_orientation():
    position = parse_pgn(SAMPLE_PGN).positions[0]
    white = render_board(position)
    black = render_board(position, flipped=True)

    white_a1, white_h8 = _svg_square(white, "a1"), _svg_square(white, "h8")
    black_a1, black_h8 = _svg_square(black, "a1"), _svg_square(black, "h8")
    assert float(white_a1.get("x")) < float(white_h8.get("x"))
    assert float(white_a1.get("y")) > float(white_h8.get("y"))
    assert float(black_a1.get("x")) > float(black_h8.get("x"))
    assert float(black_a1.get("y")) < float(black_h8.get("y"))


def test_last_move_highlighting():
    game = parse_pgn(SAMPLE_PGN)
    assert not _svg_elements(render_board(game.positions[0]), "lastmove")

    highlighted = _svg_elements(render_board(game.positions[1]), "lastmove")
    assert {square for square in ("e2", "e4") if any(
        square in element.get("class", "").split() for element in highlighted
    )} == {"e2", "e4"}
    assert len(highlighted) == 2


@pytest.mark.parametrize("classification,color", [
    ("Mistake", "#DF842C"),
    ("Blunder", "#DC4545"),
    ("Best", None),
    ("Excellent", None),
    ("Good", None),
    ("Inaccuracy", None),
    ("Unclassified", None),
    (None, None),
])
@pytest.mark.parametrize("flipped", [False, True])
def test_classification_highlighting(classification, color, flipped):
    from src.models import MoveClassification

    game = parse_pgn("1. e4 f6 2. Qh5+ *")
    kind = MoveClassification(classification) if classification else None
    svg = render_board(game.positions[-1], flipped=flipped, recommended_move="g7g6", classification=kind)
    last_squares = _svg_elements(svg, "lastmove")

    assert len(last_squares) == 2
    assert {square for square in ("d1", "h5") if any(square in item.get("class", "").split() for item in last_squares)} == {"d1", "h5"}
    if color:
        assert {item.get("fill") for item in last_squares} == {color}
    else:
        assert {item.get("fill") for item in last_squares}.issubset({"#92e6f4", "#4cc9f0"})
    assert _svg_elements(svg, "check") and _svg_elements(svg, "arrow")
    assert not _svg_elements(render_board(game.positions[0], classification=kind), "lastmove")


@pytest.mark.parametrize("flipped", [False, True])
def test_recommended_move_arrow_preserves_highlights(flipped):
    game = parse_pgn("1. e4 f6 2. Qh5+ *")
    position = game.positions[-1]
    svg = render_board(position, flipped=flipped, recommended_move="g7g6")
    assert _svg_elements(svg, "arrow")
    assert len(_svg_elements(svg, "lastmove")) == 2
    assert len(_svg_elements(svg, "check")) == 1
    assert not _svg_elements(render_board(position, flipped=flipped), "arrow")


@pytest.mark.parametrize("flipped", [False, True])
@pytest.mark.parametrize("next_move,alternative,expected", [
    (None, None, set()),
    ("g7g6", None, {"#4cc9f0cc"}),
    (None, "d1h5", {"#ffb547cc"}),
    ("g7g6", "d1h5", {"#4cc9f0cc", "#ffb547cc"}),
])
def test_independent_move_arrows(flipped, next_move, alternative, expected):
    position = parse_pgn("1. e4 f6 2. Qh5+ *").positions[-1]
    svg = render_board(position, flipped=flipped, recommended_move=next_move, alternative_move=alternative)
    arrow_lines = [element for element in _svg_elements(svg, "arrow") if element.tag.endswith("line")]

    assert {element.get("stroke") for element in arrow_lines} == expected
    assert len(arrow_lines) == len(expected)
    assert len(_svg_elements(svg, "lastmove")) == 2
    assert len(_svg_elements(svg, "check")) == 1


@pytest.mark.parametrize("flipped", [False, True])
def test_check_highlighting(flipped):
    game = parse_pgn("1. f3 e5 2. g4 Qh4# 0-1")
    assert not _svg_elements(render_board(game.positions[-2], flipped=flipped), "check")

    svg = render_board(game.positions[-1], flipped=flipped)
    checked = _svg_elements(svg, "check")
    king_square = _svg_square(svg, "e1")
    assert len(checked) == 1
    assert (checked[0].get("x"), checked[0].get("y")) == (
        king_square.get("x"), king_square.get("y")
    )


def test_immortal_game_sample():
    path = Path(__file__).resolve().parents[1] / "data" / "sample_games" / "immortal_game.pgn"
    game = load_pgn(path)

    assert game.total_plies == 45
    assert len(game.positions) == 46
    assert chess.Board(game.positions[-1].fen).is_checkmate()