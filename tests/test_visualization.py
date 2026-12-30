from pathlib import Path
from xml.etree import ElementTree

import pytest

from src.game_parser import parse_pgn
from src.board_renderer import render_board
from src.models import EngineConfig, GameAnalysis, MoveAnalysis, MoveClassification, PlayerStatistics, PositionAnalysis
from src.visual_style import CLASSIFICATION_STYLES, history_color_css
from src.visualization import board_with_evaluation, evaluation_bar, evaluation_figure, evaluation_label, graph_evaluation, selected_graph_ply, statistics_figure


def test_classification_styles_cover_all_values():
    assert set(CLASSIFICATION_STYLES) == set(MoveClassification)
    assert CLASSIFICATION_STYLES[MoveClassification.BEST] == ("Best", "#3295BD", "★")
    assert CLASSIFICATION_STYLES[MoveClassification.EXCELLENT] == ("Excellent", "#25965B", "✓")
    assert CLASSIFICATION_STYLES[MoveClassification.GOOD] == ("Good", "#79A94B", "—")
    assert CLASSIFICATION_STYLES[MoveClassification.INACCURACY] == ("Inaccuracy", "#C49C27", "?!")
    assert CLASSIFICATION_STYLES[MoveClassification.MISTAKE] == ("Mistake", "#DF842C", "?")
    assert CLASSIFICATION_STYLES[MoveClassification.BLUNDER] == ("Blunder", "#DC4545", "??")
    assert CLASSIFICATION_STYLES[MoveClassification.UNCLASSIFIED] == ("Unclassified", "#888888", "—")


def test_history_colors_follow_classification_mapping():
    css = history_color_css([MoveClassification.EXCELLENT, MoveClassification.GOOD, MoveClassification.MISTAKE])
    assert 'input[value="1"]' in css and "#25965B" in css
    assert 'input[value="2"]' in css and "#79A94B" in css
    assert 'input[value="3"]' in css and "#DF842C" in css


@pytest.mark.parametrize("cp,mate,outcome,expected", [
    (0, None, None, 0), (500, None, None, 5), (-500, None, None, -5),
    (5000, None, None, 10), (-5000, None, None, -10),
    (None, 3, None, 10), (None, -3, None, -10), (None, 0, None, None),
    (None, None, "1-0", 10), (None, None, "0-1", -10),
    (None, None, "1/2-1/2", 0), (None, None, None, None),
])
def test_graph_scores_and_bar_orientation(cp, mate, outcome, expected):
    position = PositionAnalysis("", cp, mate, None, None, (), (), None, outcome=outcome)
    assert graph_evaluation(position) == expected
    white = evaluation_bar(position)
    black = evaluation_bar(position, flipped=True)
    assert white["bottom_color"] == "white" and black["bottom_color"] == "black"
    if expected is None:
        assert white["bottom_fraction"] is None and black["bottom_fraction"] is None
    else:
        assert 0 <= white["bottom_fraction"] <= 1
        assert white["bottom_fraction"] + black["bottom_fraction"] == pytest.approx(1)


def test_unavailable_and_mate_labels():
    assert evaluation_label(None) == "Not available"
    assert evaluation_label(PositionAnalysis("", None, -3, None, None, (), (), None)) == "Mate -3"


def test_board_evaluation_svg_distinguishes_unavailable_and_orientation():
    board = render_board(parse_pgn("1. e4 *").positions[0], size=480)
    unavailable = ElementTree.fromstring(board_with_evaluation(board, None))
    assert any(element.get("aria-label") == "Evaluation: Not available" for element in unavailable.iter())
    position = PositionAnalysis("", 500, None, None, None, (), (), None)
    white = ElementTree.fromstring(board_with_evaluation(board, position))
    black = ElementTree.fromstring(board_with_evaluation(board, position, flipped=True))
    assert white.get("width") == "480"
    white_meter = next(element for element in white.iter() if element.get("role") == "meter")
    black_meter = next(element for element in black.iter() if element.get("role") == "meter")
    assert white_meter.get("aria-valuenow") == black_meter.get("aria-valuenow") == "75"
    assert float(white_meter[-1].get("height")) == pytest.approx(390 * 0.75)
    assert float(black_meter[-1].get("height")) == pytest.approx(390 * 0.25)
    assert any(element.tag.endswith("svg") and element.get("x") for element in white.iter())


@pytest.mark.parametrize("event,expected", [
    ({"selection": {"points": [{"customdata": [2]}]}}, 2),
    ({"selection": {"points": [{"customdata": [0]}]}}, 0),
    ({"selection": {"points": [{"customdata": [5]}]}}, None),
    ({"selection": {"points": [{"customdata": [True]}]}}, None),
    ({"selection": {"points": [{"point_index": 1}]}}, None),
    ({"selection": {"points": []}}, None),
    ({"selection": "invalid"}, None),
    ({"selection": {"points": "invalid"}}, None),
    ({}, None),
])
def test_graph_selection_uses_stable_customdata(event, expected):
    assert selected_graph_ply(event, 4) == expected


def sample_analysis():
    game = parse_pgn("1. e4 e5 2. Nf3 *")
    positions = (
        PositionAnalysis(game.positions[0].fen, 0, None, None, None, (), (), 4),
        PositionAnalysis(game.positions[1].fen, 20, None, None, None, (), (), 4),
        PositionAnalysis(game.positions[2].fen, None, -3, None, None, (), (), 4),
        PositionAnalysis(game.positions[3].fen, None, None, None, None, (), (), 4),
    )
    classifications = (MoveClassification.GOOD, MoveClassification.MISTAKE, MoveClassification.BLUNDER)
    moves = tuple(MoveAnalysis(
        item.ply, item.move_number, item.color, item.san, item.uci, None, None,
        positions[index], positions[index + 1], 20 if index == 0 else None, classifications[index],
    ) for index, item in enumerate(game.positions[1:]))
    counts = {classification: 0 for classification in MoveClassification}
    white = PlayerStatistics(2, 20.0, 1, {**counts, MoveClassification.GOOD: 1, MoveClassification.BLUNDER: 1})
    black = PlayerStatistics(1, None, 0, {**counts, MoveClassification.MISTAKE: 1})
    analysis = GameAnalysis("game", EngineConfig(Path("stockfish"), 4, 1, 16), positions, moves, white, black)
    return game, analysis


def test_evaluation_graph_indexes_colors_and_selected_position():
    game, analysis = sample_analysis()
    figure = evaluation_figure(game, analysis, 2)
    trace = figure.data[0]
    assert list(trace.x) == [0, 1, 2, 3]
    assert list(trace.y) == [0, 0.2, -10, None]
    assert [item[0] for item in trace.customdata] == [0, 1, 2, 3]
    assert trace.marker.color[2] == CLASSIFICATION_STYLES[MoveClassification.MISTAKE].color
    assert trace.marker.color[3] == CLASSIFICATION_STYLES[MoveClassification.BLUNDER].color
    assert "Mate -3" in trace.text[2] and "1... e5" in trace.text[2]
    assert list(figure.data[1].x) == [2]
    assert any(shape.y0 == 0 and shape.y1 == 0 for shape in figure.layout.shapes)
    assert any(shape.x0 == 2 and shape.x1 == 2 for shape in figure.layout.shapes)


def test_missing_selected_graph_position_still_has_cursor():
    game, analysis = sample_analysis()
    figure = evaluation_figure(game, analysis, 3)
    assert len(figure.data) == 1
    assert any(shape.x0 == 3 and shape.x1 == 3 for shape in figure.layout.shapes)


def test_graph_hover_uses_custom_black_start_move_number():
    game = parse_pgn('[SetUp "1"]\n[FEN "7k/8/8/8/8/8/8/K7 b - - 0 37"]\n\n37... Kg7 *')
    before = PositionAnalysis(game.positions[0].fen, 0, None, None, None, (), (), 4)
    after = PositionAnalysis(game.positions[1].fen, None, None, None, None, (), (), None, "Insufficient material. Draw.", "1/2-1/2")
    move = MoveAnalysis(1, 37, "black", "Kg7", "h8g7", None, None, before, after, None, MoveClassification.UNCLASSIFIED)
    counts = {classification: 0 for classification in MoveClassification}
    stats = PlayerStatistics(0, None, 0, counts)
    analysis = GameAnalysis("custom", EngineConfig(Path("stockfish"), 4, 1, 16), (before, after), (move,), stats, stats)

    figure = evaluation_figure(game, analysis, 1)
    assert "37... Kg7 (Black)" in figure.data[0].text[1]
    assert "Insufficient material. Draw." in figure.data[0].text[1]
    assert figure.data[0].y[1] == 0


def test_statistics_chart_uses_counts_and_classification_colors():
    _, analysis = sample_analysis()
    figure = statistics_figure(analysis)
    assert len(figure.data) == len(MoveClassification)
    for trace, classification in zip(figure.data, MoveClassification):
        assert trace.marker.color == CLASSIFICATION_STYLES[classification].color
        assert list(trace.y) == [analysis.white.classification_counts[classification], analysis.black.classification_counts[classification]]