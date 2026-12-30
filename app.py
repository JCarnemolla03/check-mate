from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
import sqlite3

import chess
import streamlit as st

from src.analyzer import analyze_game, game_identity
from src.board_renderer import render_board
from src.database import get_analysis, compatible_run_id, get_game, initialize_database, list_games, list_players, save_analysis
from src.coaching_ui import show_coaching
from src.engine import StockfishEngine, board_for_position, load_engine_config
from src.game_parser import load_pgn, parse_pgn
from src.player_analytics import get_player_analytics
from src.visual_style import CLASSIFICATION_STYLES, MARKDOWN_COLORS, history_color_css
from src.visualization import board_with_evaluation, evaluation_figure, selected_graph_ply, statistics_figure


SAMPLE_DIR = Path(__file__).resolve().parent / "data" / "sample_games"


def set_ply(ply):
	game = st.session_state.game
	st.session_state.ply = max(0, min(ply, game.total_plies))


def remember_upload():
	st.session_state.last_upload = st.session_state.uploaded_pgn


def select_slider_position():
	set_ply(st.session_state.position_slider)


def select_history_position():
	set_ply(st.session_state.move_history)


def select_graph_position(widget_key):
	selected = selected_graph_ply(st.session_state.get(widget_key), len(st.session_state.game.positions))
	if selected is not None:
		set_ply(selected)


def move_label(position):
	if position.ply == 0:
		return "Starting position"
	dots = "." if position.color == "white" else "..."
	return f"{position.move_number}{dots} {position.san}"


def history_label(game, full_analysis, index):
	label = move_label(game.positions[index])
	if full_analysis is not None and index > 0:
		classification = full_analysis.moves[index - 1].classification
		style = CLASSIFICATION_STYLES[classification]
		label += f" :{MARKDOWN_COLORS[classification]}[**{style.symbol} {style.label}**]"
	return label


def evaluation_label(analysis):
	if analysis.terminal:
		return analysis.terminal
	if analysis.mate is not None:
		return f"Mate {analysis.mate:+d}"
	if analysis.centipawns is not None:
		return f"{analysis.centipawns / 100:+.2f}"
	return "Not available"


def evaluation_balance(analysis):
	if analysis.outcome == "1-0":
		return 100
	if analysis.outcome == "0-1":
		return 0
	if analysis.outcome == "1/2-1/2":
		return 50
	if analysis.terminal:
		return None
	if analysis.mate is not None:
		return 100 if analysis.mate > 0 else 0 if analysis.mate < 0 else None
	if analysis.centipawns is not None:
		return round(max(0, min(100, 50 + analysis.centipawns / 20)))
	return None


st.set_page_config(page_title="CheckMate", layout="wide")

for key, value in {
	"game": None,
	"ply": 0,
	"orientation": "White",
	"game_source": None,
	"source_kind": "sample",
	"attempted_source": None,
	"load_error": None,
	"game_source_label": None,
	"analysis_cache": {},
	"game_analysis_cache": {},
	"analysis_origins": {},
	"analysis_runs": {},
}.items():
	st.session_state.setdefault(key, value)

st.sidebar.title("Check:primary[Mate]")
try:
	initialize_database()
	saved_games = list_games()
	database_available = True
except (sqlite3.Error, OSError, ValueError) as error:
	saved_games = []
	database_available = False
	st.sidebar.warning(f"Saved games unavailable: {error}")

st.sidebar.radio(
	"Game source",
	["sample", "upload", "saved"],
	format_func=lambda source: {"sample": "Sample", "upload": "Upload PGN", "saved": "Saved"}[source],
	horizontal=True,
	key="source_kind",
)
source_kind = st.session_state.source_kind
# Retain selections while Streamlit removes inactive source widgets.
for key in ("sample_choice", "saved_game_choice", "coach_report", "history_player"):
	if key in st.session_state:
		st.session_state[key] = st.session_state[key]

if source_kind == "sample":
	try:
		if not SAMPLE_DIR.is_dir():
			raise FileNotFoundError("The bundled sample game directory is missing.")
		samples = sorted(SAMPLE_DIR.glob("*.pgn"))
	except OSError as error:
		samples = []
		st.sidebar.warning(f"Samples unavailable: {error}")

	sample_names = [path.name for path in samples]
	if st.session_state.get("sample_choice") not in [None, *sample_names]:
		st.session_state.sample_choice = None

	st.sidebar.selectbox(
		"Sample game",
		[None, *sample_names],
		format_func=lambda name: "Select a sample" if name is None else Path(name).stem.replace("_", " ").title(),
		key="sample_choice",
		label_visibility="collapsed",
	)
elif source_kind == "upload":
	uploaded = st.sidebar.file_uploader("Upload a PGN", type="pgn", key="uploaded_pgn", on_change=remember_upload)
	if uploaded is not None:
		st.session_state.last_upload = uploaded
	elif st.session_state.get("last_upload") is not None:
		uploaded = st.session_state.last_upload
		st.sidebar.caption(f"Last upload: {uploaded.name}")
else:
	saved_labels = {}
	for saved in saved_games:
		try:
			headers = json.loads(saved["headers_json"])
			if not isinstance(headers, dict):
				raise ValueError("Invalid saved game metadata.")
		except (TypeError, ValueError):
			st.sidebar.warning("A saved game's metadata could not be read.")
			continue
		saved_labels[saved["id"]] = f"{headers.get('White', '?')} vs {headers.get('Black', '?')} - {headers.get('Event', '?')} - {headers.get('Date', '?')}"
	if st.session_state.get("saved_game_choice") not in [None, *saved_labels]:
		st.session_state.saved_game_choice = None
	st.sidebar.selectbox(
		"Saved game", [None, *saved_labels],
		format_func=lambda game_id: "Select a saved game" if game_id is None else saved_labels[game_id],
		key="saved_game_choice", disabled=not saved_labels, label_visibility="collapsed",
	)

try:
	if source_kind == "upload" and uploaded is not None:
		content = uploaded.getvalue()
		source_id = ("upload", uploaded.name, sha256(content).hexdigest())
		source_label = uploaded.name
	elif source_kind == "sample" and st.session_state.sample_choice:
		sample_path = SAMPLE_DIR / st.session_state.sample_choice
		content = sample_path.read_bytes()
		source_id = ("sample", str(sample_path), sha256(content).hexdigest())
		source_label = sample_path.stem.replace("_", " ").title()
	elif source_kind == "saved" and st.session_state.saved_game_choice in saved_labels:
		source_id = ("saved", st.session_state.saved_game_choice)
		source_label = saved_labels[st.session_state.saved_game_choice]
	else:
		source_id = None

	if source_id is None:
		st.session_state.attempted_source = None
		st.session_state.load_error = None
	elif source_id == st.session_state.game_source:
		st.session_state.attempted_source = source_id
		st.session_state.load_error = None
	elif source_id != st.session_state.attempted_source:
		st.session_state.attempted_source = source_id
		try:
			if source_kind == "sample":
				game = load_pgn(sample_path)
			elif source_kind == "saved":
				game = get_game(st.session_state.saved_game_choice)
				if game is None:
					raise ValueError("The saved game no longer exists.")
			else:
				game = parse_pgn(content.decode("utf-8-sig"))
		except UnicodeError:
			st.session_state.load_error = "This file isn't UTF-8 encoded. Save it as UTF-8 and try again."
		except ValueError as error:
			if "empty" in str(error).lower() or "no moves" in str(error).lower():
				st.session_state.load_error = "This PGN has no moves. Choose a game with at least one move."
			elif "variant" in str(error).lower() or "only standard chess" in str(error).lower():
				st.session_state.load_error = "This game uses an unsupported variant. Choose a standard chess game."
			else:
				st.session_state.load_error = "Invalid PGN. Please check the game and try another file."
		except (OSError, sqlite3.Error):
			st.session_state.load_error = "This game couldn't be opened. Please try again."
		else:
			st.session_state.game = game
			st.session_state.game_source = source_id
			st.session_state.game_source_label = source_label
			st.session_state.ply = 0
			st.session_state.load_error = None
except OSError:
	st.session_state.load_error = "This game couldn't be opened. Please try again."

if st.session_state.load_error:
	st.sidebar.error(st.session_state.load_error)
	if st.session_state.game is not None:
		st.sidebar.caption("The previously loaded game remains open.")

game = st.session_state.game

if game is None:
	st.title("Check:primary[Mate]")
	st.info("Choose a sample, upload a PGN or open a saved game to begin.")
	st.stop()

st.sidebar.radio("Board orientation", ["White", "Black"], horizontal=True, key="orientation")
st.sidebar.subheader("Game details")
st.sidebar.caption(f"Viewing: {st.session_state.game_source_label}")
for label, value in [
	("White", game.headers.get("White", "?")),
	("Black", game.headers.get("Black", "?")),
	("Event", game.headers.get("Event", "?")),
	("Date", game.headers.get("Date", "?")),
	("Result", game.headers.get("Result", "*")),
	("Total plies", game.total_plies),
]:
	st.sidebar.write(f":primary[**{label}:**]  {value}")

ply = st.session_state.ply
position = game.positions[ply]
st.session_state.position_slider = ply
st.session_state.move_history = ply

board_column, tools_column = st.columns([55, 45], gap="medium")
with tools_column:
	analysis_tab, coach_tab, moves_tab, stats_tab = st.tabs(
		["Analysis", "AI Coach", "Moves", "Statistics"], key="workspace", on_change="rerun",
	)

with analysis_tab, st.container(gap="xsmall"):
	try:
		base_config = load_engine_config()
		config_error = None
	except ValueError as error:
		base_config = None
		config_error = str(error)

	controls = st.columns([2, 3], vertical_alignment="bottom", gap="xsmall", wrap=False)
	depth = controls[0].number_input(
		"Search depth", min_value=1, max_value=30,
		value=base_config.depth if base_config else 15, key="analysis_depth",
	)
	config = replace(base_config, depth=depth) if base_config else None
	analysis_key = (st.session_state.game_source, ply, config) if config else None
	full_key = (st.session_state.game_source, game_identity(game), config) if config else None
	analysis = st.session_state.analysis_cache.get(analysis_key)
	full_analysis = st.session_state.game_analysis_cache.get(full_key)
	if full_analysis is None and config is not None and database_available:
		try:
			run_id = compatible_run_id(game, config)
			saved_analysis = get_analysis(run_id) if run_id else None
			if saved_analysis is not None:
				st.session_state.analysis_runs[full_key] = run_id
				st.session_state.game_analysis_cache[full_key] = saved_analysis
				st.session_state.analysis_cache.update({
					(st.session_state.game_source, index, config): item
					for index, item in enumerate(saved_analysis.positions)
				})
				st.session_state.analysis_origins[full_key] = "saved"
				full_analysis = saved_analysis
				analysis = saved_analysis.positions[ply]
		except (sqlite3.Error, OSError, ValueError) as error:
			st.warning(f"Saved analysis unavailable: {error}")

	if controls[1].button("Reanalyze game" if full_analysis is not None else "Analyze full game", key="analyze_full_game", width="stretch"):
		if config_error:
			st.error(config_error)
		else:
			progress = st.progress(0, text=f"Analyzing position 0 of {len(game.positions)}")
			try:
				def update_progress(completed, total):
					progress.progress(completed / total, text=f"Analyzing position {completed} of {total}")

				completed_analysis = analyze_game(game, config, update_progress)
				st.session_state.game_analysis_cache[full_key] = completed_analysis
				st.session_state.analysis_cache.update({
					(st.session_state.game_source, index, config): item
					for index, item in enumerate(completed_analysis.positions)
				})
				full_analysis = completed_analysis
				analysis = completed_analysis.positions[ply]
				st.session_state.analysis_origins[full_key] = "new"
				try:
					st.session_state.analysis_runs.pop(full_key, None)
					st.session_state.analysis_runs[full_key] = save_analysis(game, completed_analysis)
				except (sqlite3.Error, OSError, ValueError) as error:
					st.warning(f"Analysis completed but could not be saved: {error}")
			except (ValueError, RuntimeError, OSError, chess.engine.EngineError) as error:
				st.error(f"Full-game analysis failed: {error}")
			finally:
				progress.empty()

	if full_analysis is not None and ply > 0:
		review = full_analysis.moves[ply - 1]
		style = CLASSIFICATION_STYLES[review.classification]
		st.markdown("#### Move review")
		st.write(f":primary[**Played move:**] {move_label(position)}   "
		         f":{MARKDOWN_COLORS[review.classification]}[**{style.symbol} {style.label}**]")
		st.write(f":primary[**Best alternative:**] {review.best_san or 'Not available'}")
		loss = review.centipawn_loss if review.centipawn_loss is not None else "N/A"
		st.write(f"Before (White) **{evaluation_label(review.before)}** → "
		         f"After **{evaluation_label(review.after)}** · Loss **{loss} cp**")
		if review.mate_annotation:
			st.write(f":primary[**Mate:**] {review.mate_annotation}")

	st.markdown("#### Current position")
	if st.button("Analyze position", key="analyze_position", icon=":material/search:"):
		if config_error:
			st.error(config_error)
		elif analysis is None:
			try:
				with st.spinner("Analyzing position..."):
					board = board_for_position(game, ply)
					with StockfishEngine(config) as engine:
						analysis = engine.analyze(board)
				st.session_state.analysis_cache[analysis_key] = analysis
			except (ValueError, RuntimeError, OSError, chess.engine.EngineError) as error:
				st.error(f"Analysis failed: {error}")

	with st.container(horizontal=True, gap="small"):
		show_arrow = st.checkbox("Best next move", value=True, key="show_recommendation")
		show_alternative = st.checkbox("Best alternative", value=False, key="show_alternative", disabled=ply == 0)
		show_classification = st.checkbox("Highlight mistakes", value=True, key="show_classification")
	previous_key = (st.session_state.game_source, ply - 1, config) if config and ply > 0 else None
	previous_analysis = st.session_state.analysis_cache.get(previous_key)
	if show_alternative and ply > 0 and previous_analysis is None:
		if st.button("Analyze previous position", key="analyze_previous"):
			if config_error:
				st.error(config_error)
			else:
				try:
					with st.spinner("Analyzing previous position..."):
						previous_board = board_for_position(game, ply - 1)
						with StockfishEngine(config) as engine:
							previous_analysis = engine.analyze(previous_board)
					st.session_state.analysis_cache[previous_key] = previous_analysis
				except (ValueError, RuntimeError, OSError, chess.engine.EngineError) as error:
					st.error(f"Analysis failed: {error}")
	if show_alternative and ply > 0 and previous_analysis is not None and not previous_analysis.best_move_uci:
		st.info("No best alternative is available for the previous position.")
	if show_alternative and ply > 0 and previous_analysis and previous_analysis.best_move_uci:
		st.write(f":orange[**Before {move_label(position)}:**] {previous_analysis.best_move_san or previous_analysis.best_move_uci}")
	if analysis is not None:
		balance = evaluation_balance(analysis)
		if balance is not None:
			st.progress(balance, text=f"White  |  {evaluation_label(analysis)}  |  Black")
		if analysis.terminal:
			st.write(f":primary[**Position:**] {analysis.terminal}")
		else:
			st.write(f":primary[**Evaluation (White):**] {evaluation_label(analysis)}")
			st.write(f":primary[**Recommended move:**] {analysis.best_move_san or 'Not available'}")
			st.write(f":primary[**Principal variation:**] {' '.join(analysis.pv_san) or 'Not available'}")
		st.write(f":primary[**Search depth:**] {analysis.depth if analysis.depth is not None else 'Not reported'}")

with board_column, st.container(width=560, gap="xxsmall"):
	st.subheader(f"{game.headers.get('White', '?')} vs {game.headers.get('Black', '?')}", anchor=False)
	status = "Position analyzed" if analysis else "Ready"
	if full_analysis is not None:
		status = "Saved analysis" if st.session_state.analysis_origins.get(full_key) == "saved" else "Analysis complete"
	score = evaluation_label(analysis) if analysis else "Not analyzed"
	st.caption(f"{status} · Depth {depth} · Evaluation (White): {score}")
	board_svg = render_board(
		position, flipped=st.session_state.orientation == "Black", size=560,
		recommended_move=analysis.best_move_uci if analysis and show_arrow else None,
		classification=full_analysis.moves[ply - 1].classification if full_analysis and ply > 0 and show_classification else None,
	)
	st.image(
		board_with_evaluation(board_svg, analysis, flipped=st.session_state.orientation == "Black"),
		width="stretch",
		alt=f"Chessboard at {move_label(position)}. Evaluation from White's perspective: {evaluation_label(analysis) if analysis else 'Not analyzed'}",
	)

	with st.container(key="move_navigation", horizontal=True, gap="xsmall", horizontal_alignment="center"):
		for icon, label, destination in (
			("first_page", "First", 0), ("chevron_left", "Previous", ply - 1),
			("chevron_right", "Next", ply + 1), ("last_page", "Final", game.total_plies),
		):
			st.button(f":material/{icon}:", help=f"{label} position", key=f"nav_{icon}",
			          on_click=set_ply, args=(destination,), width=58,
			          disabled=destination == ply or not 0 <= destination <= game.total_plies)

	side_to_move = "White" if chess.Board(position.fen).turn == chess.WHITE else "Black"
	st.markdown(f":primary[**Current move:**] {move_label(position)} · :primary[**{side_to_move} to move**]")
	st.slider("Position", 0, game.total_plies, key="position_slider",
	          on_change=select_slider_position, label_visibility="collapsed")

	if full_analysis is not None:
		graph_id = sha256(repr(full_key).encode("utf-8")).hexdigest()[:16]
		graph_key = f"evaluation_graph_{graph_id}_{ply}"
		st.plotly_chart(
			evaluation_figure(game, full_analysis, ply).update_layout(height=175), key=graph_key,
			on_select=lambda key=graph_key: select_graph_position(key), selection_mode="points",
			config={"displayModeBar": False},
		)

if coach_tab.open:
	with coach_tab, st.container(gap="xsmall"):
		if database_available:
			show_coaching(game, full_analysis, st.session_state.analysis_runs.get(full_key), ply)
		else:
			st.warning("Coaching is unavailable while the database is offline.")

with moves_tab:
	st.caption(f"Selected · {move_label(position)}")
	if full_analysis is not None:
		st.html(history_color_css([move.classification for move in full_analysis.moves]))
	with st.container(height=495, border=False):
		st.radio(
			"Move history",
			range(len(game.positions)),
			format_func=lambda index: history_label(game, full_analysis, index),
			key="move_history",
			on_change=select_history_position,
			label_visibility="collapsed",
		)

if stats_tab.open:
	with stats_tab, st.container(height=555, border=False, gap="xsmall"):
		if full_analysis is None:
			st.caption("Analyze the full game to compare both sides.")
		else:
			white_column, black_column = st.columns(2, gap="small")
			for column, name, stats in ((white_column, "White", full_analysis.white), (black_column, "Black", full_analysis.black)):
				with column, st.container(gap="xxsmall"):
					average = f"{stats.average_centipawn_loss:.1f}" if stats.average_centipawn_loss is not None else "N/A"
					st.metric(f"{name} · Average CPL", average)
					st.caption(f"{stats.total_moves} moves · {stats.scored_moves} scored")
					for classification, style in CLASSIFICATION_STYLES.items():
						st.html(f'<div><span style="display:inline-block;background:{style.color};color:#101518;font-weight:700;padding:1px 5px;border-radius:3px">{style.symbol} {style.label}</span> {stats.classification_counts[classification]}</div>')
			with st.expander("Classification chart"):
				st.plotly_chart(statistics_figure(full_analysis), key=f"statistics_{graph_id}", config={"displayModeBar": False})

		st.markdown("#### Player history")
		try:
			players = list_players() if database_available else []
		except (sqlite3.Error, OSError) as error:
			st.warning(f"Player history unavailable: {error}")
			players = []
		player_labels = {player["id"]: player["name"] for player in players}
		if st.session_state.get("history_player") not in [None, *player_labels]:
			st.session_state.history_player = None
		player_id = st.selectbox(
			"Player", [None, *player_labels],
			format_func=lambda value: "Select a player" if value is None else player_labels[value],
			key="history_player", disabled=not player_labels,
		)
		if not player_labels:
			st.caption("No saved players yet.")
		elif player_id is not None:
			try:
				history = get_player_analytics(player_id)
				if history is not None:
					summary = history["summary"]
					average = f'{summary["average_centipawn_loss"]:.1f}' if summary["average_centipawn_loss"] is not None else "Not available"
					st.write(f"**Analyzed games:** {summary['analyzed_games']}")
					st.write(f"**Moves:** {summary['total_moves']} | **Scored:** {summary['scored_moves']}")
					st.write(f"**Average CPL:** {average}")
					st.write(f"**Mistakes:** {summary['mistakes']} | **Blunders:** {summary['blunders']}")
					if summary["analyzed_games"]:
						st.write(f"**Per game:** {summary['mistakes_per_game']:.1f} mistakes, {summary['blunders_per_game']:.1f} blunders")
					for color in ("white", "black"):
						side = history["by_color"][color]
						if side:
							side_average = f'{side["average_centipawn_loss"]:.1f}' if side["average_centipawn_loss"] is not None else "Not available"
							st.write(f"**As {color}:** {side['analyzed_games']} games, {side['total_moves']} moves, average CPL {side_average}")
					st.caption("Classification counts")
					st.write(", ".join(f"{classification}: {count}" for classification, count in history["classification_counts"].items()))
					st.caption("Recent games and critical moves")
					for item in history["games"]:
						st.write(f"{item['headers'].get('Event', '?')} - {item['player_color']} - {item['total_moves']} moves")
					for item in history["highest_centipawn_loss_moves"][:5]:
						st.write(f"Game {item['game_id']}, ply {item['ply']}: {item['played_san']} ({item['centipawn_loss']} cp)")
					for item in history["significant_mate_errors"][:5]:
						st.write(f"Game {item['game_id']}, ply {item['ply']}: {item['played_san']} - {item['mate_annotation']}")
			except (sqlite3.Error, OSError, ValueError) as error:
				st.warning(f"Player history unavailable: {error}")
