CREATE TABLE IF NOT EXISTS players (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL COLLATE NOCASE UNIQUE CHECK (length(trim(name)) > 0)
);

CREATE TABLE IF NOT EXISTS games (
    id INTEGER PRIMARY KEY,
    game_hash TEXT NOT NULL UNIQUE,
    white_player_id INTEGER REFERENCES players(id),
    black_player_id INTEGER REFERENCES players(id),
    headers_json TEXT NOT NULL,
    moves_uci_json TEXT NOT NULL,
    starting_fen TEXT NOT NULL,
    result TEXT NOT NULL,
    imported_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE TABLE IF NOT EXISTS analysis_runs (
    id INTEGER PRIMARY KEY,
    game_id INTEGER NOT NULL REFERENCES games(id) ON DELETE CASCADE,
    engine_path TEXT NOT NULL,
    engine_fingerprint TEXT NOT NULL,
    engine_identity TEXT,
    depth INTEGER NOT NULL CHECK (depth > 0),
    threads INTEGER NOT NULL CHECK (threads > 0),
    hash_mb INTEGER NOT NULL CHECK (hash_mb > 0),
    analysis_version INTEGER NOT NULL,
    analyzed_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE TABLE IF NOT EXISTS position_evaluations (
    analysis_run_id INTEGER NOT NULL REFERENCES analysis_runs(id) ON DELETE CASCADE,
    ply INTEGER NOT NULL CHECK (ply >= 0),
    fen TEXT NOT NULL,
    centipawns INTEGER,
    mate INTEGER,
    terminal TEXT,
    outcome TEXT,
    best_move_san TEXT,
    best_move_uci TEXT,
    pv_san_json TEXT NOT NULL,
    pv_uci_json TEXT NOT NULL,
    depth INTEGER,
    CHECK (centipawns IS NULL OR mate IS NULL),
    PRIMARY KEY (analysis_run_id, ply)
);

CREATE TABLE IF NOT EXISTS move_analyses (
    analysis_run_id INTEGER NOT NULL REFERENCES analysis_runs(id) ON DELETE CASCADE,
    ply INTEGER NOT NULL CHECK (ply > 0),
    move_number INTEGER NOT NULL CHECK (move_number > 0),
    color TEXT NOT NULL CHECK (color IN ('white', 'black')),
    played_san TEXT NOT NULL,
    played_uci TEXT NOT NULL,
    best_san TEXT,
    best_uci TEXT,
    centipawn_loss INTEGER CHECK (centipawn_loss >= 0),
    classification TEXT NOT NULL CHECK (classification IN ('Best', 'Excellent', 'Good', 'Inaccuracy', 'Mistake', 'Blunder', 'Unclassified')),
    mate_annotation TEXT,
    PRIMARY KEY (analysis_run_id, ply),
    FOREIGN KEY (analysis_run_id, ply) REFERENCES position_evaluations(analysis_run_id, ply)
);

CREATE TABLE IF NOT EXISTS coaching_reports (
    id INTEGER PRIMARY KEY,
    analysis_run_id INTEGER NOT NULL REFERENCES analysis_runs(id) ON DELETE CASCADE,
    player_id INTEGER REFERENCES players(id),
    report_type TEXT NOT NULL,
    move_ply INTEGER CHECK (move_ply > 0),
    model_identifier TEXT NOT NULL,
    prompt_version TEXT NOT NULL,
    response TEXT NOT NULL,
    history_json TEXT,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    FOREIGN KEY (analysis_run_id, move_ply) REFERENCES move_analyses(analysis_run_id, ply)
);

CREATE INDEX IF NOT EXISTS idx_games_white ON games(white_player_id);
CREATE INDEX IF NOT EXISTS idx_games_black ON games(black_player_id);
CREATE INDEX IF NOT EXISTS idx_analysis_runs_game ON analysis_runs(game_id, analyzed_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS idx_move_analyses_color ON move_analyses(analysis_run_id, color);
CREATE INDEX IF NOT EXISTS idx_coaching_reports_run ON coaching_reports(analysis_run_id);

-- Preserve legacy duplicates but reject new reports for the same game and selection.
CREATE TRIGGER IF NOT EXISTS coaching_once BEFORE INSERT ON coaching_reports
WHEN EXISTS (
    SELECT 1 FROM coaching_reports c
    JOIN analysis_runs old_run ON old_run.id = c.analysis_run_id
    JOIN analysis_runs new_run ON new_run.game_id = old_run.game_id
    WHERE new_run.id = NEW.analysis_run_id AND (
        (NEW.report_type = 'move' AND c.report_type = 'move' AND c.move_ply = NEW.move_ply)
        OR (NEW.report_type IN ('summary_white', 'summary_black') AND c.report_type = NEW.report_type)
        OR (NEW.report_type IN ('history_white', 'history_black')
            AND c.report_type IN ('history_white', 'history_black') AND c.player_id IS NEW.player_id)
    )
)
BEGIN
    SELECT RAISE(ABORT, 'Coaching report already saved');
END;
