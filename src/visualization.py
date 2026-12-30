from html import escape
from xml.etree import ElementTree

import plotly.graph_objects as go

from src.models import GameAnalysis, MoveClassification, ParsedGame, PositionAnalysis
from src.visual_style import CLASSIFICATION_STYLES


GRAPH_LIMIT = 10.0


def evaluation_label(position: PositionAnalysis | None) -> str:
    if position is None:
        return "Not available"
    if position.terminal:
        return position.terminal
    if position.outcome == "1-0":
        return "White wins"
    if position.outcome == "0-1":
        return "Black wins"
    if position.outcome == "1/2-1/2":
        return "Draw"
    if position.mate is not None:
        return f"Mate {position.mate:+d}" if position.mate else "Mate score unavailable"
    if position.centipawns is not None:
        return f"{position.centipawns / 100:+.2f}"
    return "Not available"


def graph_evaluation(position: PositionAnalysis | None) -> float | None:
    if position is None:
        return None
    if position.outcome == "1-0":
        return GRAPH_LIMIT
    if position.outcome == "0-1":
        return -GRAPH_LIMIT
    if position.outcome == "1/2-1/2":
        return 0.0
    if position.terminal:
        return None
    if position.mate is not None:
        return GRAPH_LIMIT if position.mate > 0 else -GRAPH_LIMIT if position.mate < 0 else None
    if position.centipawns is None:
        return None
    return max(-GRAPH_LIMIT, min(GRAPH_LIMIT, position.centipawns / 100))


def evaluation_bar(position: PositionAnalysis | None, flipped: bool = False) -> dict:
    value = graph_evaluation(position)
    white_fraction = None if value is None else (value / GRAPH_LIMIT + 1) / 2
    return {
        "label": evaluation_label(position),
        "white_fraction": white_fraction,
        "bottom_fraction": None if white_fraction is None else 1 - white_fraction if flipped else white_fraction,
        "bottom_color": "black" if flipped else "white",
    }


def board_with_evaluation(board_svg: str, position: PositionAnalysis | None, flipped: bool = False) -> str:
    bar = evaluation_bar(position, flipped)
    namespace = "http://www.w3.org/2000/svg"
    ElementTree.register_namespace("", namespace)
    ElementTree.register_namespace("xlink", "http://www.w3.org/1999/xlink")
    board = ElementTree.fromstring(board_svg)
    image_width = board.get("width", "560")
    viewbox = [float(value) for value in board.attrib["viewBox"].split()]
    width, height = viewbox[2], viewbox[3]
    gauge_width = width * 0.06
    gap = width * 0.025
    board.set("x", str(gauge_width + gap))
    board.set("y", "0")
    board.set("width", str(width))
    board.set("height", str(height))
    root = ElementTree.Element(f"{{{namespace}}}svg", {
        "viewBox": f"0 0 {width + gauge_width + gap} {height}",
        "width": image_width,
        "role": "img",
        "aria-label": f"Chessboard. White evaluation: {bar['label']}",
    })
    fraction = bar["bottom_fraction"]
    if fraction is None:
        background, fill, fill_height = "#7b8588", "#7b8588", 0.0
        aria = {"role": "img", "aria-label": f"Evaluation: {bar['label']}"}
    else:
        background = "#20272b" if bar["bottom_color"] == "white" else "#f1f3f0"
        fill = "#f1f3f0" if bar["bottom_color"] == "white" else "#20272b"
        fill_height = fraction * height
        aria = {"role": "meter", "aria-label": "Evaluation from White perspective", "aria-valuemin": "0",
                "aria-valuemax": "100", "aria-valuenow": str(round(bar["white_fraction"] * 100)),
                "aria-valuetext": bar["label"]}
    group = ElementTree.SubElement(root, f"{{{namespace}}}g", aria)
    ElementTree.SubElement(group, f"{{{namespace}}}title").text = f"White: {bar['label']}"
    ElementTree.SubElement(group, f"{{{namespace}}}rect", {"x": "0", "y": "0", "width": str(gauge_width), "height": str(height), "fill": background, "stroke": "#879295"})
    if fill_height:
        ElementTree.SubElement(group, f"{{{namespace}}}rect", {"x": "0", "y": str(height - fill_height), "width": str(gauge_width), "height": str(fill_height), "fill": fill})
    root.append(board)
    return ElementTree.tostring(root, encoding="unicode")
def selected_graph_ply(event, total_positions: int) -> int | None:
    if not isinstance(event, dict):
        return None
    selection = event.get("selection") or {}
    if not isinstance(selection, dict):
        return None
    points = selection.get("points") or []
    if not isinstance(points, (list, tuple)) or not points or not isinstance(points[0], dict):
        return None
    customdata = points[0].get("customdata")
    if not isinstance(customdata, (list, tuple)) or not customdata:
        return None
    ply = customdata[0]
    return ply if isinstance(ply, int) and not isinstance(ply, bool) and 0 <= ply < total_positions else None


def evaluation_figure(game: ParsedGame, analysis: GameAnalysis, selected_ply: int) -> go.Figure:
    if len(analysis.positions) != len(game.positions) or len(analysis.moves) != game.total_plies:
        raise ValueError("Game analysis does not match the game positions.")
    if not 0 <= selected_ply < len(game.positions):
        raise ValueError("Selected position is outside the game.")

    plies = list(range(len(game.positions)))
    values = [graph_evaluation(position) for position in analysis.positions]
    colors = ["#888888"]
    sizes = [8]
    hover = [f"Ply 0<br>Starting position<br>Evaluation: {escape(evaluation_label(analysis.positions[0]))}"]
    for index, move in enumerate(analysis.moves, start=1):
        style = CLASSIFICATION_STYLES[move.classification]
        colors.append(style.color)
        sizes.append(13 if move.classification in (MoveClassification.MISTAKE, MoveClassification.BLUNDER) else 8)
        dots = "." if move.color == "white" else "..."
        loss = f"{move.centipawn_loss} cp" if move.centipawn_loss is not None else "Not available"
        hover.append(
            f"Ply {index}<br>{move.move_number}{dots} {escape(move.played_san)} ({move.color.capitalize()})"
            f"<br>Evaluation: {escape(evaluation_label(analysis.positions[index]))}"
            f"<br>{escape(style.symbol)} {escape(style.label)}<br>Centipawn loss: {loss}"
        )

    figure = go.Figure()
    figure.add_trace(go.Scatter(
        x=plies, y=values, mode="lines+markers", name="Evaluation",
        line={"color": "#4cc9f0", "width": 2},
        marker={"color": colors, "size": sizes},
        customdata=[[ply] for ply in plies], ids=[f"ply-{ply}" for ply in plies],
        text=hover, hovertemplate="%{text}<extra></extra>", connectgaps=False,
    ))
    if values[selected_ply] is not None:
        figure.add_trace(go.Scatter(
            x=[selected_ply], y=[values[selected_ply]], mode="markers", name="Current position",
            marker={"symbol": "circle-open", "size": 20, "color": "#4cc9f0", "line": {"width": 3}},
            customdata=[[selected_ply]], ids=[f"current-{selected_ply}"],
            text=[hover[selected_ply]], hovertemplate="%{text}<extra></extra>",
        ))
    figure.add_hline(y=0, line_color="#9ba5a9", line_width=1)
    figure.add_vline(x=selected_ply, line_color="#4cc9f0", line_width=1, line_dash="dot")
    figure.update_layout(
        xaxis_title="Ply", yaxis_title="Evaluation (White)",
        yaxis={"range": [-GRAPH_LIMIT - 0.5, GRAPH_LIMIT + 0.5], "gridcolor": "rgba(150,150,150,0.2)"},
        xaxis={"dtick": max(1, len(plies) // 10), "gridcolor": "rgba(150,150,150,0.1)"},
        height=300, margin={"l": 5, "r": 5, "t": 15, "b": 5}, showlegend=False,
        plot_bgcolor="rgba(0,0,0,0)", paper_bgcolor="rgba(0,0,0,0)",
    )
    return figure


def statistics_figure(analysis: GameAnalysis) -> go.Figure:
    figure = go.Figure()
    for classification, style in CLASSIFICATION_STYLES.items():
        figure.add_trace(go.Bar(
            name=f"{style.symbol} {style.label}", x=["White", "Black"],
            y=[analysis.white.classification_counts.get(classification, 0), analysis.black.classification_counts.get(classification, 0)],
            marker_color=style.color,
            hovertemplate="%{x}: %{y}<extra>%{fullData.name}</extra>",
        ))
    figure.update_layout(
        barmode="stack", yaxis_title="Moves", height=300,
        margin={"l": 5, "r": 5, "t": 15, "b": 5},
        plot_bgcolor="rgba(0,0,0,0)", paper_bgcolor="rgba(0,0,0,0)",
        legend={"orientation": "h", "y": -0.3},
    )
    return figure