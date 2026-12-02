PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS watch_attention (
  user_id INTEGER PRIMARY KEY REFERENCES users(id),
  seconds INTEGER NOT NULL DEFAULT 0,
  challenge TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  wechat_openid TEXT UNIQUE,
  name TEXT NOT NULL,
  avatar_url TEXT NOT NULL DEFAULT '',
  mobile TEXT NOT NULL DEFAULT '',
  tags TEXT NOT NULL DEFAULT '',
  notes TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE', 'DISABLED')),
  invite_code TEXT NOT NULL UNIQUE,
  points INTEGER NOT NULL DEFAULT 0 CHECK (points >= 0),
  coins INTEGER NOT NULL DEFAULT 0 CHECK (coins >= 0),
  profile_completed_at TEXT,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS user_sessions (
  token_hash TEXT PRIMARY KEY,
  user_id INTEGER NOT NULL REFERENCES users(id),
  expires_at TEXT NOT NULL,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS videos (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  title TEXT NOT NULL,
  summary TEXT NOT NULL,
  cover_url TEXT NOT NULL DEFAULT '',
  media_url TEXT NOT NULL,
  subtitle_cues TEXT NOT NULL DEFAULT '[]',
  category TEXT NOT NULL DEFAULT '氢氧知识',
  duration_seconds INTEGER NOT NULL CHECK (duration_seconds > 0),
  reward_interval_seconds INTEGER NOT NULL DEFAULT 30 CHECK (reward_interval_seconds >= 30),
  reward_points INTEGER NOT NULL DEFAULT 1 CHECK (reward_points > 0),
  reward_revision INTEGER NOT NULL DEFAULT 0,
  view_count INTEGER NOT NULL DEFAULT 0 CHECK (view_count >= 0),
  status TEXT NOT NULL DEFAULT 'PUBLISHED',
  deleted_at TEXT
);

CREATE TABLE IF NOT EXISTS video_collections (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL UNIQUE,
  sort_order INTEGER NOT NULL DEFAULT 0,
  status TEXT NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE', 'INACTIVE')),
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS watch_sessions (
  token TEXT PRIMARY KEY,
  user_id INTEGER NOT NULL REFERENCES users(id),
  video_id INTEGER NOT NULL REFERENCES videos(id),
  status TEXT NOT NULL DEFAULT 'ACTIVE',
  last_position_seconds REAL NOT NULL DEFAULT 0,
  last_heartbeat_at REAL NOT NULL,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS watch_ticks (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL REFERENCES users(id),
  video_id INTEGER NOT NULL REFERENCES videos(id),
  tick_no INTEGER NOT NULL CHECK (tick_no > 0),
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  UNIQUE (user_id, video_id, tick_no)
);

CREATE TABLE IF NOT EXISTS watch_progress (
  user_id INTEGER NOT NULL REFERENCES users(id),
  video_id INTEGER NOT NULL REFERENCES videos(id),
  valid_seconds INTEGER NOT NULL DEFAULT 0,
  rewarded_units INTEGER NOT NULL DEFAULT 0,
  reward_base_seconds INTEGER NOT NULL DEFAULT 0,
  reward_base_points INTEGER NOT NULL DEFAULT 0,
  last_watched_at TEXT,
  position_seconds REAL NOT NULL DEFAULT 0,
  completed INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (user_id, video_id)
);

CREATE INDEX IF NOT EXISTS idx_watch_progress_last_watched
ON watch_progress(last_watched_at DESC);

CREATE INDEX IF NOT EXISTS idx_watch_progress_user_last_watched
ON watch_progress(user_id, last_watched_at DESC);

CREATE TABLE IF NOT EXISTS point_transactions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL REFERENCES users(id),
  amount INTEGER NOT NULL CHECK (amount <> 0),
  balance_after INTEGER NOT NULL CHECK (balance_after >= 0),
  transaction_type TEXT NOT NULL,
  business_key TEXT NOT NULL UNIQUE,
  description TEXT NOT NULL,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS stores (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL,
  address TEXT NOT NULL,
  contact_phone TEXT NOT NULL,
  latitude REAL,
  longitude REAL,
  business_hours TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'ACTIVE'
);

CREATE TABLE IF NOT EXISTS gifts (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL,
  description TEXT NOT NULL,
  market_price INTEGER NOT NULL DEFAULT 0,
  image_key TEXT NOT NULL DEFAULT 'gift',
  image_url TEXT NOT NULL DEFAULT '',
  points_cost INTEGER NOT NULL CHECK (points_cost > 0),
  coins_cost INTEGER NOT NULL DEFAULT 0 CHECK (coins_cost >= 0),
  sort_order INTEGER NOT NULL DEFAULT 0,
  status TEXT NOT NULL DEFAULT 'ACTIVE'
);

CREATE TABLE IF NOT EXISTS gift_images (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  gift_id INTEGER NOT NULL REFERENCES gifts(id) ON DELETE CASCADE,
  image_url TEXT NOT NULL,
  image_type TEXT NOT NULL DEFAULT 'DETAIL' CHECK (image_type IN ('COVER', 'DETAIL')),
  sort_order INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS store_gift_inventory (
  store_id INTEGER NOT NULL REFERENCES stores(id),
  gift_id INTEGER NOT NULL REFERENCES gifts(id),
  available_quantity INTEGER NOT NULL DEFAULT 0 CHECK (available_quantity >= 0),
  locked_quantity INTEGER NOT NULL DEFAULT 0 CHECK (locked_quantity >= 0),
  redeemed_quantity INTEGER NOT NULL DEFAULT 0 CHECK (redeemed_quantity >= 0),
  PRIMARY KEY (store_id, gift_id)
);

CREATE TABLE IF NOT EXISTS pickup_requests (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  request_no TEXT NOT NULL UNIQUE,
  user_id INTEGER NOT NULL REFERENCES users(id),
  gift_id INTEGER NOT NULL REFERENCES gifts(id),
  store_id INTEGER NOT NULL REFERENCES stores(id),
  contact_name TEXT NOT NULL,
  contact_mobile TEXT NOT NULL,
  contact_consent_at TEXT NOT NULL,
  points_cost INTEGER NOT NULL CHECK (points_cost > 0),
  coins_cost INTEGER NOT NULL DEFAULT 0 CHECK (coins_cost >= 0),
  voucher_code TEXT NOT NULL UNIQUE,
  status TEXT NOT NULL DEFAULT 'WAIT_CONTACT',
  expires_at TEXT NOT NULL,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  deleted_at TEXT,
  deleted_by INTEGER REFERENCES staff_users(id)
);

CREATE TABLE IF NOT EXISTS pickup_status_logs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  pickup_id INTEGER NOT NULL REFERENCES pickup_requests(id),
  from_status TEXT,
  to_status TEXT NOT NULL,
  operator_type TEXT NOT NULL,
  remark TEXT,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS store_leads (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  pickup_id INTEGER NOT NULL UNIQUE REFERENCES pickup_requests(id),
  store_id INTEGER NOT NULL REFERENCES stores(id),
  user_id INTEGER NOT NULL REFERENCES users(id),
  status TEXT NOT NULL DEFAULT 'NEW',
  remark TEXT,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS invitations (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  inviter_user_id INTEGER NOT NULL REFERENCES users(id),
  invitee_user_id INTEGER NOT NULL UNIQUE REFERENCES users(id),
  status TEXT NOT NULL DEFAULT 'BOUND',
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  rewarded_at TEXT,
  CHECK (inviter_user_id <> invitee_user_id)
);

CREATE TABLE IF NOT EXISTS poster_templates (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL,
  image_url TEXT NOT NULL,
  width INTEGER NOT NULL CHECK (width > 0),
  height INTEGER NOT NULL CHECK (height > 0),
  qr_x REAL NOT NULL CHECK (qr_x >= 0 AND qr_x <= 1),
  qr_y REAL NOT NULL CHECK (qr_y >= 0 AND qr_y <= 1),
  qr_size REAL NOT NULL CHECK (qr_size > 0 AND qr_size <= 1),
  code_color TEXT NOT NULL DEFAULT '#176f61',
  status TEXT NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE', 'INACTIVE')),
  sort_order INTEGER NOT NULL DEFAULT 0,
  source_note TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS idempotency_records (
  actor_type TEXT NOT NULL,
  actor_id INTEGER NOT NULL,
  operation TEXT NOT NULL,
  request_key TEXT NOT NULL,
  response_json TEXT NOT NULL,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (actor_type, actor_id, operation, request_key)
);

CREATE TABLE IF NOT EXISTS staff_users (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  username TEXT NOT NULL UNIQUE,
  password_salt TEXT NOT NULL,
  password_hash TEXT NOT NULL,
  display_name TEXT NOT NULL,
  wechat_openid TEXT UNIQUE,
  wechat_name TEXT NOT NULL DEFAULT '',
  wechat_avatar_url TEXT NOT NULL DEFAULT '',
  wechat_mobile TEXT NOT NULL DEFAULT '',
  role TEXT NOT NULL CHECK (role IN ('ADMIN', 'STORE_VERIFIER')),
  store_id INTEGER REFERENCES stores(id),
  status TEXT NOT NULL DEFAULT 'ACTIVE',
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS staff_sessions (
  token_hash TEXT PRIMARY KEY,
  staff_id INTEGER NOT NULL REFERENCES staff_users(id),
  expires_at TEXT NOT NULL,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS system_configs (
  config_key TEXT PRIMARY KEY,
  config_value TEXT NOT NULL,
  description TEXT NOT NULL,
  updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS admin_operation_logs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  staff_id INTEGER NOT NULL REFERENCES staff_users(id),
  action TEXT NOT NULL,
  target_type TEXT NOT NULL,
  target_id TEXT NOT NULL,
  details TEXT,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS daily_watch_usage (
  user_id INTEGER NOT NULL REFERENCES users(id),
  day TEXT NOT NULL,
  seconds INTEGER NOT NULL DEFAULT 0 CHECK(seconds BETWEEN 0 AND 7200),
  PRIMARY KEY(user_id, day)
);

CREATE TABLE IF NOT EXISTS coin_transactions (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 user_id INTEGER NOT NULL REFERENCES users(id),
 amount INTEGER NOT NULL CHECK(amount <> 0),
 balance_after INTEGER NOT NULL CHECK(balance_after >= 0),
 transaction_type TEXT NOT NULL,
 business_key TEXT NOT NULL UNIQUE,
 description TEXT NOT NULL,
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_coin_transactions_user ON coin_transactions(user_id, id DESC);

CREATE TABLE IF NOT EXISTS video_quizzes (
 video_id INTEGER PRIMARY KEY REFERENCES videos(id),
 revision INTEGER NOT NULL DEFAULT 1 CHECK(revision > 0),
 unlock_percent INTEGER NOT NULL DEFAULT 80 CHECK(unlock_percent BETWEEN 1 AND 100),
 questions_json TEXT NOT NULL DEFAULT '[]',
 updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS quiz_passes (
 user_id INTEGER NOT NULL REFERENCES users(id),
 video_id INTEGER NOT NULL REFERENCES videos(id),
 revision INTEGER NOT NULL,
 passed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 PRIMARY KEY(user_id, video_id)
);

CREATE TABLE IF NOT EXISTS invitation_qualifications (
    invitation_id INTEGER PRIMARY KEY REFERENCES invitations(id),
    inviter_id INTEGER NOT NULL REFERENCES users(id),
    eligible_points INTEGER NOT NULL,
    qualified_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
