from typing import NamedTuple

from src.models import MoveClassification


class ClassificationStyle(NamedTuple):
    label: str
    color: str
    symbol: str


CLASSIFICATION_STYLES = {
    MoveClassification.BEST: ClassificationStyle("Best", "#3295BD", "★"),
    MoveClassification.EXCELLENT: ClassificationStyle("Excellent", "#25965B", "✓"),
    MoveClassification.GOOD: ClassificationStyle("Good", "#79A94B", "—"),
    MoveClassification.INACCURACY: ClassificationStyle("Inaccuracy", "#C49C27", "?!"),
    MoveClassification.MISTAKE: ClassificationStyle("Mistake", "#DF842C", "?"),
    MoveClassification.BLUNDER: ClassificationStyle("Blunder", "#DC4545", "??"),
    MoveClassification.UNCLASSIFIED: ClassificationStyle("Unclassified", "#888888", "—"),
}

MARKDOWN_COLORS = {
    MoveClassification.BEST: "blue",
    MoveClassification.EXCELLENT: "green",
    MoveClassification.GOOD: "green",
    MoveClassification.INACCURACY: "yellow",
    MoveClassification.MISTAKE: "orange",
    MoveClassification.BLUNDER: "red",
    MoveClassification.UNCLASSIFIED: "gray",
}


def history_color_css(classifications) -> str:
    rules = []
    for classification, style in CLASSIFICATION_STYLES.items():
        selectors = [
            f'.st-key-move_history label:has(input[value="{index}"]) .stMarkdownColoredText'
            for index, item in enumerate(classifications, start=1) if item == classification
        ]
        if selectors:
            rules.append(f'{", ".join(selectors)} {{ color: color-mix(in srgb, {style.color} 65%, currentColor) !important; }}')
    return "<style>" + "\n".join(rules) + "</style>"