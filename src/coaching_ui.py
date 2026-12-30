from datetime import datetime
import json
import sqlite3

import streamlit as st

from src.coaching import PROMPT_VERSION, build_messages, game_highlights
from src.database import coaching_context, connect, game_hash, game_reports, get_analysis, save_coaching_report
from src.llm import CoachingError, request_coaching
from src.player_analytics import get_player_analytics
from src.visual_style import MARKDOWN_COLORS


def display_loss(value):
    return max(0, value) if value is not None else None


def show_evidence(analysis, color, target, history):
    if history:
        rows = {"Overall": history["summary"], **history["by_color"]}
        st.caption("Player statistics at the time this report was generated.")
        st.table([
            {"Side": side.title(), "Games": row["analyzed_games"], "Moves": row["total_moves"],
             "Scored": row["scored_moves"], "Average loss (cp)": display_loss(row["average_centipawn_loss"]),
             "Mistakes": row["mistakes"], "Blunders": row["blunders"]}
            for side, row in rows.items() if row
        ])
        return

    st.caption("Stockfish analysis and move classifications")
    if target:
        moves = [analysis.moves[target - 1]]
    else:
        stats = analysis.white if color == "white" else analysis.black
        average = display_loss(stats.average_centipawn_loss)
        loss = f"{average:.1f}" if average is not None else "N/A"
        st.markdown(f"**{color.title()}** | Moves {stats.total_moves} | Scored {stats.scored_moves} "
                    f"| Average loss (cp) {loss}")
        moves = game_highlights(analysis, color)

    lines = ["| Move | Played | Stockfish | Classification | Loss (cp) |",
             "|---|---|---|---|---:|"]
    for move in moves:
        number = f"{move.move_number}." if move.color == "white" else f"{move.move_number}..."
        label = f":{MARKDOWN_COLORS[move.classification]}[{move.classification.value}]"
        loss = display_loss(move.centipawn_loss) if move.centipawn_loss is not None else "N/A"
        lines.append(f"| {number} | {move.played_san} | {move.best_san or 'N/A'} | {label} | {loss} |")
    st.markdown("\n".join(lines), unsafe_allow_html=False)


def show_saved_report(report, run_id, color, target, historical):
    version = report["prompt_version"]
    label = "Earlier prompt" if version != PROMPT_VERSION else "Prompt"
    if run_id != report["analysis_run_id"]:
        st.warning(f"This report uses a different analysis (depth {report['depth']}). "
                   "The statistics below belong to the saved report.")
    try:
        if historical:
            if report["history_json"]:
                show_evidence(None, color, None, json.loads(report["history_json"]))
            else:
                st.caption("This earlier report has no saved historical statistics.")
        else:
            origin = get_analysis(report["analysis_run_id"])
            show_evidence(origin, color, target, None)
    except (ValueError, sqlite3.Error, OSError):
        st.warning("The original statistics are unavailable.")
    stamp = report["created_at"]
    try:
        stamp = datetime.fromisoformat(stamp).strftime("%b %d, %Y at %H:%M UTC")
    except ValueError:
        pass
    st.caption(f"Saved AI interpretation | Depth {report['depth']} | {report['model_identifier']} | "
               f"{label} v{version} | {stamp}")
    st.markdown(report["response"], unsafe_allow_html=False)


def show_coaching(game, analysis, run_id, ply):
    try:
        players, reports = game_reports(game_hash(game))
    except (sqlite3.Error, OSError):
        st.warning("Coaching history unavailable.")
        return
    if not reports and not run_id:
        st.info("Open Analysis and analyze the full game to unlock coaching.")
        return
    options = {}
    if ply:
        position = game.positions[ply]
        dots = "." if position.color == "white" else "..."
        options["Selected move"] = ("move", position.color, ply, f"Explain {position.move_number}{dots} {position.san}")
    for side in ("White", "Black"):
        options[f"{side} summary"] = (f"summary_{side.lower()}", side.lower(), None, f"Game summary for {side}")
    for side in ("White", "Black"):
        options[f"{side} history"] = (f"history_{side.lower()}", side.lower(), None, f"History for the {side} player")
    def report_label(key):
        kind, _, target, label = options[key]
        return f"{label} (saved)" if (kind, target) in reports else label

    if st.session_state.get("coach_report") not in options:
        st.session_state.coach_report = next(iter(options))
    task = st.selectbox("Coaching report", list(options), format_func=report_label, key="coach_report")
    kind, color, target, _ = options[task]
    historical = kind.startswith("history_")
    report = reports.get((kind, target))
    if report:
        with st.container(height=495, border=False, gap="xsmall"):
            show_saved_report(report, run_id, color, target, historical)
        return
    if not run_id:
        st.caption("Analyze the full game to generate this report.")
        return
    if historical and not players.get(color):
        st.caption("Player history requires a known player for this side.")
        return
    if not any(move.color == color for move in analysis.moves):
        st.caption("No moves for this side.")
        return
    evidence = "aggregate player statistics across both colors" if historical else (
        "only the selected move and its engine analysis" if target else "game statistics and selected positions"
    )
    st.caption(f"Generate sends {evidence} to Groq. Names and PGN headers are excluded. "
               "Verify AI explanations against Stockfish.")
    if not st.button("Generate coaching", key="generate_coaching"):
        return
    try:
        # Recheck after obtaining the write lock so concurrent clicks cannot call Groq twice.
        with connect() as transaction:
            transaction.execute("BEGIN IMMEDIATE")
            player_id, existing = coaching_context(run_id, color, target, historical=historical)
            if not existing:
                origin = get_analysis(run_id)
                history = get_player_analytics(player_id) if historical else None
                with st.spinner("Preparing feedback..."):
                    model, response = request_coaching(build_messages(origin, color, target, history))
                save_coaching_report(run_id, player_id, color, target, model, PROMPT_VERSION, response,
                                     historical=historical, history=history, transaction=transaction)
        st.rerun()
    except CoachingError as error:
        st.warning(str(error))
    except (sqlite3.Error, OSError, ValueError):
        st.warning("Could not load or save this report. Please try again.")
