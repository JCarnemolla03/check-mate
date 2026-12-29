from pathlib import Path

from src.game_parser import load_pgn
from src.board_renderer import render_board


game = load_pgn("data/sample_games/immortal_game.pgn")

print("Game:", game.headers["Event"])
print("White:", game.headers["White"])
print("Black:", game.headers["Black"])
print("Result:", game.headers["Result"])
print("Total plies:", game.total_plies)
print("Total positions:", len(game.positions))

for position in game.positions[:7]:
    print(
        position.ply,
        position.move_number,
        position.san,
        position.uci,
    )

svg = render_board(game.positions[-1])

Path("board.svg").write_text(svg, encoding="utf-8")

print("Board saved to board.svg")