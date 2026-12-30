# CheckMate

CheckMate is an AI-assisted chess analysis and coaching application in active development. The project aims to combine Stockfish's analytical capabilities with large language models to provide personalized, accessible feedback that helps players improve.

## Current Features

- PGN file uploads and bundled sample games.
- Interactive chessboard with move navigation and board flipping.
- Game metadata and selectable move history.
- Last-move and check highlighting.
- On-demand Stockfish position analysis with evaluation, principal variation, and a recommended-move arrow.
- Full-game move review with classifications and separate White and Black statistics.
- Interactive evaluation graph, orientation-aware evaluation bar, and colored move classifications.
- Optional orange mistake and red blunder highlights on the board.
- PGN validation, error handling, and automated regression tests.

## Roadmap

### v0.1 — Visual Chess Analyzer
- [x] PGN parsing and board visualization
- [x] Interactive Streamlit game viewer
- [x] Stockfish integration and individual position evaluation
- [x] Full-game analysis and move classification
- [x] Evaluation graph and analysis dashboard

### v0.2 — AI Chess Coach
- [ ] LLM integration
- [ ] Engine-grounded move explanations
- [ ] Personalized feedback and post-game summaries

### v0.3 — Player Analytics
- [ ] SQLite integration and persistent game history
- [ ] Persistent performance statistics and recurring mistake identification

Future development may include Chess.com and Lichess imports, personalized tactical exercises, and playable chess against Stockfish.

## Technology Stack

**Current:** Python, Streamlit, python-chess, Stockfish, pytest.

**Planned:** Plotly, Pandas, SQLite, LLM API.

## Getting Started

Install dependencies and launch the application:

```sh
python -m pip install -r requirements.txt
python -m streamlit run app.py
```

Run automated tests:

```sh
python -m pytest -v
```

Select a sample game or upload a PGN, navigate to a position, and select
**Analyze position**. Adjust the depth or hide the recommendation arrow in the
analysis panel. Select **Analyze full game** to review each played move and
view player statistics. Evaluations are shown from White's perspective.
The current board shows the best next move in blue. The best alternative to a
played move is reported in Move Review or can be obtained by analyzing the
previous position; it is not drawn on the current board. Select a graph point to
navigate to its position. Classification-aware board highlighting can be toggled.

The evaluation gauge centers at equality and saturates at a ten-pawn advantage;
decisive mate and terminal outcomes use the endpoints, while draws are centered.
The graph uses the same bounded range, with actual mate or terminal information in
its hover text; missing evaluations are gaps. These scales are not win probabilities.

Stockfish is optional for viewing games and is not included in the repository.
Download a compatible executable from [Stockfish](https://stockfishchess.org/download/)
and set `STOCKFISH_PATH` in a `.env` file or environment variable. Relative
paths are resolved from the project root. `.env.example` shows the Windows
default (`bin/stockfish.exe`); on macOS or Linux, use the appropriate executable
path (for example `bin/stockfish`) and ensure it is executable. Optional
`STOCKFISH_DEPTH` (1-30), `STOCKFISH_THREADS`, and `STOCKFISH_HASH_MB` settings
control analysis. Stockfish is GPL-licensed; its source and license are available
from the [Stockfish project](https://github.com/official-stockfish/Stockfish).

## PGN Support

The parser supports standard chess, custom FEN starting positions, comments, annotations, and recursive variations. Only the first game's mainline is displayed.

Move legality and recognized movetext tokens are validated, but full PGN standards conformance is not guaranteed.
Analysis reconstructs moves from the recorded starting FEN, preserving repetition
history within the PGN. Positions before a custom FEN are unavailable, and
claimable threefold-repetition or fifty-move draws are not treated as automatic.

## Move Classification

An exact match with the engine's best move is **Best**. Otherwise, centipawn
loss (CPL) thresholds are **Excellent** 0-9, **Good** 10-24, **Inaccuracy**
25-74, **Mistake** 75-149, and **Blunder** 150 or more. CPL compares separate
searches of consecutive positions, is clamped at zero, and is only an estimate.
Player averages exclude moves without numerical CPL.

Mate scores are not converted to centipawns. From the moving player's perspective,
losing a predicted forced win or newly allowing a predicted forced loss is a
Blunder unless the move matches the engine's best move. Retained wins and escapes
from predicted losses receive annotations but are otherwise Unclassified unless
the move is Best. Changes in mate distance alone are not penalized. Terminal
outcomes are handled explicitly; without a best-move match or reliable numerical
or mate-transition evidence, a move is Unclassified. Engine search depth and
independent searches can change these estimates and mate predictions.

## Development Status

The viewer, evaluation dashboard, individual-position analysis, and full-game
review are functional. AI coaching is not yet implemented. The application is
intended for local development and is not currently production-ready.