from contextlib import contextmanager, nullcontext
from functools import lru_cache
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3

import chess

from src.analyzer import game_identity, player_statistics
from src.models import EngineConfig, GameAnalysis, GamePosition, MoveAnalysis, MoveClassification, ParsedGame, PositionAnalysis


PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DB_PATH = PROJECT_ROOT / "database" / "checkmate.db"
SCHEMA_PATH = PROJECT_ROOT / "database" / "schema.sql"
ANALYSIS_VERSION = 1


def database_path(path: str | Path | None = None) -> Path:
    selected = Path(path or os.environ.get("CHECKMATE_DB_PATH") or DEFAULT_DB_PATH).expanduser()
    return selected if selected.is_absolute() else PROJECT_ROOT / selected


@contextmanager
def connect(path: str | Path | None = None):
    target = database_path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(target)
    try:
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def initialize_database(path: str | Path | None = None) -> None:
    with connect(path) as connection:
        schema = SCHEMA_PATH.read_text(encoding="utf-8")
        # SQLite cannot drop a table-level UNIQUE constraint in place. Keep all
        # child references pointing at analysis_runs while copying the original IDs.
        legacy = any(row["origin"] == "u" for row in connection.execute("PRAGMA index_list(analysis_runs)"))
        if legacy:
            connection.executescript("""
                PRAGMA foreign_keys = OFF;
                PRAGMA legacy_alter_table = ON;
                BEGIN IMMEDIATE;
                DROP INDEX IF EXISTS idx_analysis_runs_game;
                ALTER TABLE analysis_runs RENAME TO legacy_runs;
            """ + schema + """
                INSERT INTO analysis_runs SELECT * FROM legacy_runs;
                DROP TABLE legacy_runs;
            """)
        else:
            connection.executescript(schema)
        if not any(row["name"] == "history_json" for row in connection.execute("PRAGMA table_info(coaching_reports)")):
            connection.execute("ALTER TABLE coaching_reports ADD COLUMN history_json TEXT")
        if legacy and connection.execute("PRAGMA foreign_key_check").fetchone():
            raise sqlite3.IntegrityError("Analysis migration failed foreign key verification.")


def game_hash(game: ParsedGame) -> str:
    headers = {name: game.headers.get(name, "") for name in ("White", "Black", "Event", "Site", "Date", "Round", "Result")}
    content = json.dumps([game_identity(game), headers], sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return sha256(content.encode("utf-8")).hexdigest()


def _known_player_name(name: str | None) -> str | None:
    cleaned = (name or "").strip()
    if not cleaned or cleaned.casefold() in {"?", "-", "unknown", "anonymous"} or set(cleaned) == {"?"}:
        return None
    return cleaned


def _player_id(connection: sqlite3.Connection, name: str | None) -> int | None:
    name = _known_player_name(name)
    if name is None:
        return None
    connection.execute("INSERT INTO players (name) VALUES (?) ON CONFLICT(name) DO NOTHING", (name,))
    return connection.execute("SELECT id FROM players WHERE name = ? COLLATE NOCASE", (name,)).fetchone()[0]


def get_or_create_player(name: str, path: str | Path | None = None) -> int | None:
    initialize_database(path)
    with connect(path) as connection:
        return _player_id(connection, name)


def list_players(path: str | Path | None = None) -> list[dict]:
    initialize_database(path)
    with connect(path) as connection:
        return [dict(row) for row in connection.execute("SELECT id, name FROM players ORDER BY name COLLATE NOCASE, id")]


def _save_game(connection: sqlite3.Connection, game: ParsedGame) -> int:
    identity = game_hash(game)
    existing = connection.execute("SELECT id FROM games WHERE game_hash = ?", (identity,)).fetchone()
    if existing is not None:
        return existing[0]
    white = _player_id(connection, game.headers.get("White"))
    black = _player_id(connection, game.headers.get("Black"))
    cursor = connection.execute(
        """INSERT INTO games (game_hash, white_player_id, black_player_id, headers_json,
           moves_uci_json, starting_fen, result) VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (identity, white, black, json.dumps(game.headers, ensure_ascii=False),
         json.dumps([position.uci for position in game.positions[1:]]), game.positions[0].fen,
         game.headers.get("Result", "*")),
    )
    return cursor.lastrowid


def save_game(game: ParsedGame, path: str | Path | None = None) -> int:
    initialize_database(path)
    with connect(path) as connection:
        return _save_game(connection, game)


def list_games(path: str | Path | None = None) -> list[dict]:
    initialize_database(path)
    with connect(path) as connection:
        rows = connection.execute(
            """SELECT g.id, g.game_hash, g.headers_json, g.result, g.imported_at,
               w.name AS white_name, b.name AS black_name
               FROM games AS g LEFT JOIN players AS w ON w.id = g.white_player_id
               LEFT JOIN players AS b ON b.id = g.black_player_id
               ORDER BY g.imported_at DESC, g.id DESC"""
        )
        return [dict(row) for row in rows]


def get_game(game_id: int, path: str | Path | None = None) -> ParsedGame | None:
    initialize_database(path)
    with connect(path) as connection:
        row = connection.execute("SELECT * FROM games WHERE id = ?", (game_id,)).fetchone()
    if row is None:
        return None
    board = chess.Board(row["starting_fen"])
    positions = [GamePosition(0, board.fullmove_number, board.fen(), None, None, None)]
    for ply, uci in enumerate(json.loads(row["moves_uci_json"]), start=1):
        move = board.parse_uci(uci)
        san, move_number = board.san(move), board.fullmove_number
        color = "white" if board.turn == chess.WHITE else "black"
        board.push(move)
        positions.append(GamePosition(ply, move_number, board.fen(), san, uci, color))
    return ParsedGame(headers=json.loads(row["headers_json"]), positions=positions)


@lru_cache(maxsize=32)
def _fingerprint_file(path: str, size: int, modified_ns: int) -> str:
    digest = sha256()
    with open(path, "rb") as executable:
        for chunk in iter(lambda: executable.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def engine_fingerprint(config: EngineConfig) -> str:
    try:
        path = config.path.resolve()
        stat = path.stat()
        return _fingerprint_file(str(path), stat.st_size, stat.st_mtime_ns)
    except OSError:
        return ""


def _validate_analysis(game: ParsedGame, analysis: GameAnalysis) -> None:
    if analysis.game_id != game_identity(game) or len(analysis.positions) != len(game.positions) or len(analysis.moves) != game.total_plies:
        raise ValueError("Analysis is incomplete or does not match the game.")
    for index, (position, evaluation) in enumerate(zip(game.positions, analysis.positions)):
        if position.ply != index or position.fen != evaluation.fen:
            raise ValueError(f"Analysis position {index} does not match the game.")
    for index, move in enumerate(analysis.moves, start=1):
        position = game.positions[index]
        if (move.ply != index or move.played_uci != position.uci or move.played_san != position.san
                or move.move_number != position.move_number or move.color != position.color
                or move.before != analysis.positions[index - 1] or move.after != analysis.positions[index]):
            raise ValueError(f"Analysis move {index} does not match the game.")


def save_analysis(game: ParsedGame, analysis: GameAnalysis, path: str | Path | None = None) -> int:
    _validate_analysis(game, analysis)
    initialize_database(path)
    config = analysis.config
    engine_path = str(config.path.resolve())
    fingerprint = engine_fingerprint(config)
    with connect(path) as connection:
        connection.execute("BEGIN IMMEDIATE")
        game_id = _save_game(connection, game)
        settings = (game_id, engine_path, fingerprint, config.depth, config.threads, config.hash_mb, ANALYSIS_VERSION)
        row = connection.execute(
            """SELECT id FROM analysis_runs WHERE game_id = ? AND engine_path = ? AND engine_fingerprint = ?
               AND depth = ? AND threads = ? AND hash_mb = ? AND analysis_version = ?
               ORDER BY analyzed_at DESC, id DESC LIMIT 1""", settings,
        ).fetchone()
        if row and not connection.execute(
            "SELECT 1 FROM coaching_reports WHERE analysis_run_id = ? LIMIT 1", (row["id"],)
        ).fetchone():
            run_id = row["id"]
            connection.execute("""UPDATE analysis_runs SET engine_identity = ?,
                analyzed_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE id = ?""",
                (analysis.engine_identity, run_id))
        else:
            run_id = connection.execute(
                """INSERT INTO analysis_runs (game_id, engine_path, engine_fingerprint, depth, threads,
                   hash_mb, analysis_version, engine_identity) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (*settings, analysis.engine_identity),
            ).lastrowid
        connection.executemany(
            """INSERT INTO position_evaluations (analysis_run_id, ply, fen, centipawns, mate, terminal,
               outcome, best_move_san, best_move_uci, pv_san_json, pv_uci_json, depth)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT (analysis_run_id, ply) DO UPDATE SET
                   fen = excluded.fen, centipawns = excluded.centipawns, mate = excluded.mate,
                   terminal = excluded.terminal, outcome = excluded.outcome, best_move_san = excluded.best_move_san,
                   best_move_uci = excluded.best_move_uci, pv_san_json = excluded.pv_san_json,
                   pv_uci_json = excluded.pv_uci_json, depth = excluded.depth""",
            [(run_id, index, item.fen, item.centipawns, item.mate, item.terminal, item.outcome,
              item.best_move_san, item.best_move_uci, json.dumps(item.pv_san), json.dumps(item.pv_uci), item.depth)
             for index, item in enumerate(analysis.positions)],
        )
        connection.executemany(
            """INSERT INTO move_analyses (analysis_run_id, ply, move_number, color, played_san, played_uci,
               best_san, best_uci, centipawn_loss, classification, mate_annotation)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT (analysis_run_id, ply) DO UPDATE SET
                   move_number = excluded.move_number, color = excluded.color, played_san = excluded.played_san,
                   played_uci = excluded.played_uci, best_san = excluded.best_san, best_uci = excluded.best_uci,
                   centipawn_loss = excluded.centipawn_loss, classification = excluded.classification,
                   mate_annotation = excluded.mate_annotation""",
            [(run_id, item.ply, item.move_number, item.color, item.played_san, item.played_uci,
              item.best_san, item.best_uci, item.centipawn_loss, item.classification.value, item.mate_annotation)
             for item in analysis.moves],
        )
        return run_id


def list_analysis_runs(game_id: int, path: str | Path | None = None) -> list[dict]:
    initialize_database(path)
    with connect(path) as connection:
        return [dict(row) for row in connection.execute(
            "SELECT * FROM analysis_runs WHERE game_id = ? ORDER BY analyzed_at DESC, id DESC", (game_id,)
        )]


def get_analysis(run_id: int, path: str | Path | None = None) -> GameAnalysis | None:
    initialize_database(path)
    with connect(path) as connection:
        run = connection.execute("SELECT * FROM analysis_runs WHERE id = ?", (run_id,)).fetchone()
        if run is None:
            return None
        if run["analysis_version"] != ANALYSIS_VERSION:
            raise ValueError("Saved analysis uses an unsupported schema version.")
        positions = [PositionAnalysis(
            row["fen"], row["centipawns"], row["mate"], row["best_move_san"], row["best_move_uci"],
            tuple(json.loads(row["pv_san_json"])), tuple(json.loads(row["pv_uci_json"])),
            row["depth"], row["terminal"], row["outcome"],
        ) for row in connection.execute("SELECT * FROM position_evaluations WHERE analysis_run_id = ? ORDER BY ply", (run_id,))]
        rows = connection.execute("SELECT * FROM move_analyses WHERE analysis_run_id = ? ORDER BY ply", (run_id,)).fetchall()
    game = get_game(run["game_id"], path)
    if game is None or len(positions) != len(game.positions) or len(rows) != game.total_plies:
        raise ValueError("Saved analysis is incomplete.")
    moves = [MoveAnalysis(
        row["ply"], row["move_number"], row["color"], row["played_san"], row["played_uci"],
        row["best_san"], row["best_uci"], positions[index - 1], positions[index],
        row["centipawn_loss"], MoveClassification(row["classification"]), row["mate_annotation"],
    ) for index, row in enumerate(rows, start=1)]
    result = GameAnalysis(
        game_identity(game), EngineConfig(Path(run["engine_path"]), run["depth"], run["threads"], run["hash_mb"]),
        tuple(positions), tuple(moves), player_statistics(moves, "white"), player_statistics(moves, "black"),
        run["engine_identity"],
    )
    _validate_analysis(game, result)
    return result


def get_compatible_analysis(game: ParsedGame, config: EngineConfig, path: str | Path | None = None) -> GameAnalysis | None:
    run_id = compatible_run_id(game, config, path)
    return get_analysis(run_id, path) if run_id else None


def compatible_run_id(game: ParsedGame, config: EngineConfig, path: str | Path | None = None) -> int | None:
    fingerprint = engine_fingerprint(config)
    if not fingerprint:
        return None
    initialize_database(path)
    with connect(path) as connection:
        row = connection.execute(
            """SELECT r.id FROM analysis_runs AS r JOIN games AS g ON g.id = r.game_id
               WHERE g.game_hash = ? AND r.engine_path = ? AND r.engine_fingerprint = ?
               AND r.depth = ? AND r.threads = ? AND r.hash_mb = ? AND r.analysis_version = ?
               ORDER BY r.analyzed_at DESC, r.id DESC LIMIT 1""",
            (game_hash(game), str(config.path.resolve()), fingerprint, config.depth, config.threads, config.hash_mb, ANALYSIS_VERSION),
        ).fetchone()
    return row[0] if row else None


def _report_type(color, ply, historical):
    if ply:
        return "move"
    return f"history_{color}" if historical else f"summary_{color}"


def game_reports(identity, path=None):
    """Look up reports by game hash even without a compatible analysis."""
    with connect(path) as connection:
        game = connection.execute("SELECT * FROM games WHERE game_hash = ?", (identity,)).fetchone()
        if not game:
            return {}, {}
        players = {side: game[f"{side}_player_id"] for side in ("white", "black")}
        rows = connection.execute("""
            SELECT c.*, r.depth FROM coaching_reports c JOIN analysis_runs r ON r.id = c.analysis_run_id
            WHERE r.game_id = ? ORDER BY c.id
        """, (game["id"],))
        reports = {}
        for row in rows:
            kind = row["report_type"]
            if kind in ("history_white", "history_black"):
                for side, player_id in players.items():
                    if player_id and player_id == row["player_id"]:
                        reports[(f"history_{side}", None)] = dict(row)
            else:
                reports[(kind, row["move_ply"])] = dict(row)
    return players, reports


def coaching_context(run_id: int, color: str, ply: int | None, path=None, *, historical=False):
    with connect(path) as connection:
        identity = connection.execute("""SELECT g.game_hash FROM games g
            JOIN analysis_runs r ON g.id = r.game_id WHERE r.id = ?""", (run_id,)).fetchone()[0]
    players, reports = game_reports(identity, path)
    return players[color], reports.get((_report_type(color, ply, historical), ply))


def save_coaching_report(run_id, player_id, color, ply, model, version, response, path=None, *,
                         historical=False, history=None, transaction=None):
    snapshot = {key: history[key] for key in ("summary", "by_color")} if history else None
    with (nullcontext(transaction) if transaction else connect(path)) as connection:
        connection.execute("""
            INSERT INTO coaching_reports
            (analysis_run_id, player_id, report_type, move_ply, model_identifier, prompt_version, response, history_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (run_id, player_id, _report_type(color, ply, historical), ply, model, version, response,
              json.dumps(snapshot) if snapshot else None))
