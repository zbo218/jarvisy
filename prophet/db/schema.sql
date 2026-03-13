-- Prophet Trading Bot Database Schema

CREATE TABLE IF NOT EXISTS markets (
    id TEXT PRIMARY KEY,
    ticker TEXT NOT NULL,
    title TEXT NOT NULL,
    category TEXT,
    close_time TEXT,
    last_scanned TEXT NOT NULL,
    yes_price REAL,
    no_price REAL,
    volume INTEGER,
    liquidity REAL,
    status TEXT DEFAULT 'active'
);

CREATE TABLE IF NOT EXISTS predictions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    market_id TEXT NOT NULL,
    timestamp TEXT NOT NULL,
    our_probability REAL NOT NULL,
    market_probability REAL NOT NULL,
    edge REAL NOT NULL,
    confidence TEXT,
    reasoning TEXT,
    ml_score REAL,
    claude_score REAL,
    data_sources TEXT,  -- JSON list of sources used
    FOREIGN KEY (market_id) REFERENCES markets(id)
);

CREATE TABLE IF NOT EXISTS trades (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    market_id TEXT NOT NULL,
    prediction_id INTEGER,
    timestamp TEXT NOT NULL,
    side TEXT NOT NULL,  -- 'yes' or 'no'
    price REAL NOT NULL,
    quantity INTEGER NOT NULL,
    cost REAL NOT NULL,
    order_id TEXT,
    status TEXT DEFAULT 'pending',  -- pending, filled, cancelled, paper
    paper_trade INTEGER DEFAULT 1,
    FOREIGN KEY (market_id) REFERENCES markets(id),
    FOREIGN KEY (prediction_id) REFERENCES predictions(id)
);

CREATE TABLE IF NOT EXISTS postmortems (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    market_id TEXT NOT NULL,
    prediction_id INTEGER,
    trade_id INTEGER,
    timestamp TEXT NOT NULL,
    outcome TEXT NOT NULL,  -- 'correct' or 'incorrect'
    our_probability REAL,
    actual_outcome INTEGER,  -- 1 for yes, 0 for no
    pnl REAL,
    analysis TEXT,  -- JSON: 5-point analysis
    lessons TEXT,   -- key takeaways
    brier_score REAL,
    FOREIGN KEY (market_id) REFERENCES markets(id),
    FOREIGN KEY (prediction_id) REFERENCES predictions(id),
    FOREIGN KEY (trade_id) REFERENCES trades(id)
);

CREATE TABLE IF NOT EXISTS daily_stats (
    date TEXT PRIMARY KEY,
    total_trades INTEGER DEFAULT 0,
    winning_trades INTEGER DEFAULT 0,
    losing_trades INTEGER DEFAULT 0,
    total_pnl REAL DEFAULT 0.0,
    max_drawdown REAL DEFAULT 0.0,
    brier_score_avg REAL,
    bankroll REAL
);

CREATE TABLE IF NOT EXISTS risk_state (
    id INTEGER PRIMARY KEY CHECK (id = 1),  -- singleton row
    bankroll REAL NOT NULL DEFAULT 1000.0,
    daily_pnl REAL NOT NULL DEFAULT 0.0,
    daily_loss_limit_hit INTEGER DEFAULT 0,
    last_reset_date TEXT,
    trading_paused INTEGER DEFAULT 0,
    pause_reason TEXT
);

-- Initialize risk state
INSERT OR IGNORE INTO risk_state (id, bankroll, daily_pnl, last_reset_date)
VALUES (1, 1000.0, 0.0, date('now'));

CREATE INDEX IF NOT EXISTS idx_predictions_market ON predictions(market_id);
CREATE INDEX IF NOT EXISTS idx_trades_market ON trades(market_id);
CREATE INDEX IF NOT EXISTS idx_trades_status ON trades(status);
CREATE INDEX IF NOT EXISTS idx_postmortems_market ON postmortems(market_id);
