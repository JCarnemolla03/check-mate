# CheckMate

CheckMate is an AI-assisted chess analysis and coaching application in active development. The project aims to combine Stockfish's analytical capabilities with large language models to provide personalized, accessible feedback that helps players improve.

## Current Features

- PGN file uploads and bundled sample games.
- Interactive chessboard with move navigation and board flipping.
- Game metadata and selectable move history.
- Last-move and check highlighting.
- PGN validation, error handling, and automated regression tests.

## Roadmap

### v0.1 — Visual Chess Analyzer
- [x] PGN parsing and board visualization
- [x] Interactive Streamlit game viewer
- [ ] Stockfish integration
- [ ] Position evaluation and move classification
- [ ] Evaluation graph and analysis dashboard

### v0.2 — AI Chess Coach
- [ ] LLM integration
- [ ] Engine-grounded move explanations
- [ ] Personalized feedback and post-game summaries

### v0.3 — Player Analytics
- [ ] SQLite integration and persistent game history
- [ ] Performance statistics and recurring mistake identification

Future development may include Chess.com and Lichess imports, personalized tactical exercises, and playable chess against Stockfish.

## Technology Stack

**Current:** Python, Streamlit, python-chess, pytest.

**Planned:** Stockfish, Plotly, Pandas, SQLite, LLM API.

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

Stockfish is not required to run the current viewer.

## PGN Support

The parser supports standard chess, custom FEN starting positions, comments, annotations, and recursive variations. Only the first game's mainline is displayed.

Move legality and recognized movetext tokens are validated, but full PGN standards conformance is not guaranteed.

## Development Status

The interactive game viewer is functional. Stockfish analysis and AI coaching are not yet implemented. The application is intended for local development and is not currently production-ready.