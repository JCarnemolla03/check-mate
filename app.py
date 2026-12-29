from hashlib import sha256
from pathlib import Path

import chess
import streamlit as st

from src.board_renderer import render_board
from src.game_parser import load_pgn, parse_pgn


SAMPLE_DIR = Path(__file__).resolve().parent / "data" / "sample_games"


def set_ply(ply):
	game = st.session_state.game
	st.session_state.ply = max(0, min(ply, game.total_plies))


def select_slider_position():
	set_ply(st.session_state.position_slider)


def select_history_position():
	set_ply(st.session_state.move_history)


def move_label(position):
	if position.ply == 0:
		return "Starting position"
	dots = "." if position.color == "white" else "..."
	return f"{position.move_number}{dots} {position.san}"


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
}.items():
	st.session_state.setdefault(key, value)

st.sidebar.title("Check:primary[Mate]")
st.sidebar.subheader("Game source")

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

st.sidebar.radio(
	"Choose a source",
	["sample", "upload"],
	format_func=lambda source: "Sample game" if source == "sample" else "Upload PGN",
	horizontal=True,
	key="source_kind",
)
st.sidebar.selectbox(
	"Sample game",
	[None, *sample_names],
	format_func=lambda name: "Select a sample" if name is None else Path(name).stem.replace("_", " ").title(),
	key="sample_choice",
	disabled=st.session_state.source_kind != "sample",
)
st.sidebar.file_uploader(
	"Upload a PGN", type="pgn", key="uploaded_pgn",
	disabled=st.session_state.source_kind != "upload",
)

source_kind = st.session_state.source_kind
try:
	if source_kind == "upload" and st.session_state.uploaded_pgn is not None:
		uploaded = st.session_state.uploaded_pgn
		content = uploaded.getvalue()
		source_id = ("upload", uploaded.name, sha256(content).hexdigest())
		source_label = uploaded.name
	elif source_kind == "sample" and st.session_state.sample_choice:
		sample_path = SAMPLE_DIR / st.session_state.sample_choice
		content = sample_path.read_bytes()
		source_id = ("sample", str(sample_path), sha256(content).hexdigest())
		source_label = sample_path.stem.replace("_", " ").title()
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
		except OSError:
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

st.title("Check:primary[Mate]")

if game is None:
	st.info("Select a sample game or upload a PGN to begin.")
	st.stop()

st.sidebar.divider()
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

board_column, history_column = st.columns([1.2, 0.8], gap="large")
with board_column:
	st.subheader(f"{game.headers.get('White', '?')} vs {game.headers.get('Black', '?')}")
	st.image(
		render_board(position, flipped=st.session_state.orientation == "Black", size=560),
		width=560,
		alt=f"Chessboard at {move_label(position)}",
	)

	first, previous, following, final = st.columns(4)
	first.button(":material/first_page:", help="First position", on_click=set_ply, args=(0,), disabled=ply == 0, width="stretch")
	previous.button(":material/chevron_left:", help="Previous position", on_click=set_ply, args=(ply - 1,), disabled=ply == 0, width="stretch")
	following.button(":material/chevron_right:", help="Next position", on_click=set_ply, args=(ply + 1,), disabled=ply == game.total_plies, width="stretch")
	final.button(":material/last_page:", help="Final position", on_click=set_ply, args=(game.total_plies,), disabled=ply == game.total_plies, width="stretch")

	st.radio("Board orientation", ["White", "Black"], horizontal=True, key="orientation")
	st.slider("Position", 0, game.total_plies, key="position_slider", on_change=select_slider_position)
	side_to_move = "White" if chess.Board(position.fen).turn == chess.WHITE else "Black"
	st.write(f":primary[**Current move:**]  {move_label(position)}")
	st.write(f":primary[**{side_to_move} to move**]")

with history_column:
	st.subheader("Move history")
	with st.container(height=560, border=False):
		st.radio(
			"Move history",
			range(len(game.positions)),
			format_func=lambda index: move_label(game.positions[index]),
			key="move_history",
			on_change=select_history_position,
			label_visibility="collapsed",
		)
