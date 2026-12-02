from __future__ import annotations

import argparse
import base64
import binascii
import hashlib
import hmac
import io
import ipaddress
import json
import mimetypes
import math
import os
import re
import secrets
import shutil
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from PIL import Image, ImageDraw, ImageFont, ImageOps, UnidentifiedImageError

if __package__:
    from . import auto_subtitles, video_delivery, quiz, oss_media, quiz_workflow
else:
    import auto_subtitles, video_delivery, quiz, oss_media, quiz_workflow


ROOT = Path(__file__).resolve().parents[1]
MEDIA_ROOT = ROOT / "storage"
ADMIN_ROOT = ROOT / "admin"
DB_PATH = ROOT / "database" / "dev.sqlite3"
SCHEMA_PATH = ROOT / "app" / "schema.sqlite.sql"
PASSWORD_ROUNDS = 210_000
SESSION_HOURS = 12
UNKNOWN_ACCOUNT_SALT = "00" * 16
DEV_ENDPOINTS_ENABLED = os.environ.get("ENABLE_DEV_ENDPOINTS", "0") == "1"
MAX_JSON_BYTES = 1_048_576
MAX_IMAGE_BYTES = 3 * 1_048_576
MAX_VIDEO_BYTES = 5 * 1024 * 1_048_576
STREAM_CHUNK_BYTES = 1_048_576
try:
    PICKUP_EXPIRY_INTERVAL_SECONDS = max(5, int(os.environ.get("PICKUP_EXPIRY_INTERVAL_SECONDS", "60")))
except ValueError:
    PICKUP_EXPIRY_INTERVAL_SECONDS = 60
UPLOAD_ROOT = MEDIA_ROOT / "uploads"
CONFIG_DEFAULTS = [
    ("invite_inviter_coins", "1", "邀请一位新用户奖励金币"),
    ("watch_speed_enabled", "0", "允许倍速播放"),
    ("mini_activity_rules", "每个视频仅首次学习可获得积分，已观看片段不重复计分。每天最多观看2小时，北京时间零点重置。\n\n礼品兑换后凭领取凭证到所选门店领取，不支持邮寄。\n\n每位用户只能绑定一位邀请人，邀请奖励按当前活动规则发放，同一关系不重复奖励。", "活动规则"),
    ("watch_reward_interval_seconds", "30", "每累计多少有效观看秒数发放一次积分"),
    ("watch_reward_points", "1", "每个有效观看周期奖励积分"),
    ("pickup_valid_days", "7", "到店领取凭证有效天数"),
    ("invite_inviter_points", "50", "邀请人奖励积分"),
    ("invite_invitee_points", "10", "受邀新用户奖励积分"),
    ("customer_service_phone", "", "小程序客服电话"),
    ("admin_description_dashboard", "查看用户、观看、领取和邀请的总体情况。", "运营概览页说明"),
    ("admin_description_videos", "发布和维护用户可观看的知识视频。", "知识视频页说明"),
    ("admin_description_watch", "查看会员的有效观看时长和积分结果。", "观看数据页说明"),
    ("admin_description_members", "查询会员资料、积分流水和领取记录。", "会员管理页说明"),
    ("admin_description_gifts", "维护礼品、门店库存和到店领取申请。", "礼品与领取页说明"),
    ("admin_description_invites", "查看邀请关系和双方奖励状态。", "邀请管理页说明"),
    ("admin_description_system", "维护业务参数、后台账号和操作日志。", "配置与日志页说明"),
    ("mini_brand_name", "未病先防吸氢氧", "小程序品牌名称"),
    ("mini_home_subtitle", "线上看科普视频、得积分，\n线下到直营门店、领礼品", "首页副标题"),
    ("mini_home_gift_section_title", "积分礼品", "首页礼品栏目名称"),
    ("mini_home_background_url", "", "首页顶部背景图"),
    ("mini_videos_title", "看视频 懂健康", "视频页主标题"),
    ("mini_videos_subtitle", "首次学习积累积分，每天最多观看2小时", "视频页副标题"),
    ("mini_videos_background_url", "", "视频页顶部背景图"),
    ("mini_exchange_subtitle", "兑换后生成到店领取凭证，不支持邮寄", "兑换页副标题"),
    ("mini_exchange_background_url", "", "兑换页顶部背景图"),
    ("mini_invite_share_title", "一起看健康知识，绑定关系后双方都有积分", "邀请分享标题"),
    ("mini_profile_background_url", "", "个人中心顶部背景图"),
]
CONFIG_DEFAULT_VALUES = {key: value for key, value, _ in CONFIG_DEFAULTS}


def watch_day() -> str:
    return datetime.now(timezone(timedelta(hours=8))).date().isoformat()


def daily_watch_seconds(connection, user_id):
    row = connection.execute("SELECT seconds FROM daily_watch_usage WHERE user_id=? AND day=?", (user_id, watch_day())).fetchone()
    return int(row[0]) if row else 0


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def decode_image_data_url(data_url: str, max_bytes: int = MAX_IMAGE_BYTES) -> tuple[bytes, str]:
    """Decode one supported image while verifying that its bytes match the declared type."""
    match = re.fullmatch(r"data:image/(png|jpeg|webp);base64,([A-Za-z0-9+/=\r\n]+)", str(data_url or ""))
    if not match:
        raise ApiError("INVALID_IMAGE", "请选择 PNG、JPG 或 WebP 图片")
    try:
        image_bytes = base64.b64decode(match.group(2), validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ApiError("INVALID_IMAGE", "图片内容无法读取") from exc
    if not image_bytes or len(image_bytes) > max_bytes:
        raise ApiError("INVALID_IMAGE", f"图片不能为空且不能超过{max_bytes // 1_048_576}MB")
    signatures = {
        "png": image_bytes.startswith(b"\x89PNG\r\n\x1a\n"),
        "jpeg": image_bytes.startswith(b"\xff\xd8\xff"),
        "webp": image_bytes.startswith(b"RIFF") and image_bytes[8:12] == b"WEBP",
    }
    image_type = match.group(1)
    if not signatures[image_type]:
        raise ApiError("INVALID_IMAGE", "图片格式与文件内容不一致")
    return image_bytes, "jpg" if image_type == "jpeg" else image_type


def user_profile_completed(user: sqlite3.Row | dict) -> bool:
    name = str(user["name"] if isinstance(user, sqlite3.Row) else user.get("name", "")).strip()
    avatar = str(user["avatar_url"] if isinstance(user, sqlite3.Row) else user.get("avatar_url", "")).strip()
    mobile = str(user["mobile"] if isinstance(user, sqlite3.Row) else user.get("mobile", "")).strip()
    return bool(name and name != "微信用户" and avatar and mobile)


def connect() -> sqlite3.Connection:
    connection = sqlite3.connect(DB_PATH, timeout=10)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA journal_mode = WAL")
    return connection


@contextmanager
def database():
    connection = connect()
    try:
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def initialize_database(reset: bool = False) -> None:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    if reset and DB_PATH.exists():
        with database() as connection:
            connection.execute("PRAGMA foreign_keys = OFF")
            table_names = [
                row[0]
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
                )
            ]
            for table_name in table_names:
                connection.execute(f'DROP TABLE IF EXISTS "{table_name}"')
            connection.execute("PRAGMA foreign_keys = ON")
    with database() as connection:
        connection.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
        oss_media.initialize(connection)
        pickup_columns = {row[1] for row in connection.execute('PRAGMA table_info(pickup_requests)')}
        for column, definition in [('deleted_at', 'TEXT'), ('deleted_by', 'INTEGER REFERENCES staff_users(id)')]:
            if column not in pickup_columns:
                connection.execute(f'ALTER TABLE pickup_requests ADD COLUMN {column} {definition}')
        for table, column, default in (("users", "coins", 0), ("gifts", "coins_cost", 0), ("pickup_requests", "coins_cost", 0)):
            if column not in {row[1] for row in connection.execute(f"PRAGMA table_info({table})")}:
                connection.execute(f"ALTER TABLE {table} ADD COLUMN {column} INTEGER NOT NULL DEFAULT {default} CHECK ({column} >= 0)")
        connection.execute("INSERT OR IGNORE INTO system_configs(config_key,config_value,description) VALUES ('internal_coins_started_at',?,'金币启用时间')", (utc_now(),))
        user_columns = {row[1] for row in connection.execute("PRAGMA table_info(users)")}
        if "wechat_openid" not in user_columns:
            connection.execute("ALTER TABLE users ADD COLUMN wechat_openid TEXT")
            connection.execute("CREATE UNIQUE INDEX IF NOT EXISTS uk_users_wechat_openid ON users(wechat_openid)")
        for column, definition in {
            "avatar_url": "TEXT NOT NULL DEFAULT ''",
            "mobile": "TEXT NOT NULL DEFAULT ''",
            "tags": "TEXT NOT NULL DEFAULT ''",
            "notes": "TEXT NOT NULL DEFAULT ''",
            "status": "TEXT NOT NULL DEFAULT 'ACTIVE'",
            "profile_completed_at": "TEXT",
        }.items():
            if column not in user_columns:
                connection.execute(f"ALTER TABLE users ADD COLUMN {column} {definition}")
        session_columns = {row[1] for row in connection.execute('PRAGMA table_info(watch_sessions)')}
        if 'heartbeat_count' not in session_columns:
            connection.execute('ALTER TABLE watch_sessions ADD COLUMN heartbeat_count INTEGER NOT NULL DEFAULT 0')
        progress_columns = {row[1] for row in connection.execute("PRAGMA table_info(watch_progress)")}
        if "last_watched_at" not in progress_columns:
            connection.execute("ALTER TABLE watch_progress ADD COLUMN last_watched_at TEXT")
        if "position_seconds" not in progress_columns:
            connection.execute("ALTER TABLE watch_progress ADD COLUMN position_seconds REAL NOT NULL DEFAULT 0")
        if "completed" not in progress_columns:
            connection.execute("ALTER TABLE watch_progress ADD COLUMN completed INTEGER NOT NULL DEFAULT 0")
        for column in ("reward_base_seconds", "reward_base_points"):
            if column not in progress_columns:
                connection.execute(f"ALTER TABLE watch_progress ADD COLUMN {column} INTEGER NOT NULL DEFAULT 0")
        if "reward_closed" not in progress_columns:
            connection.execute("ALTER TABLE watch_progress ADD COLUMN reward_closed INTEGER NOT NULL DEFAULT 0")
            connection.execute("UPDATE watch_progress SET reward_closed=1 WHERE completed=1")
        gift_columns = {row[1] for row in connection.execute("PRAGMA table_info(gifts)")}
        if "sort_order" not in gift_columns:
            connection.execute("ALTER TABLE gifts ADD COLUMN sort_order INTEGER NOT NULL DEFAULT 0")
        if "image_url" not in gift_columns:
            connection.execute("ALTER TABLE gifts ADD COLUMN image_url TEXT NOT NULL DEFAULT ''")
        video_columns = {row[1] for row in connection.execute("PRAGMA table_info(videos)")}
        if "reward_revision" not in video_columns:
            connection.execute("ALTER TABLE videos ADD COLUMN reward_revision INTEGER NOT NULL DEFAULT 0")
        if "reward_interval_seconds" not in video_columns:
            connection.execute(
                "ALTER TABLE videos ADD COLUMN reward_interval_seconds INTEGER NOT NULL DEFAULT 30"
            )
        if "reward_points" not in video_columns:
            connection.execute(
                "ALTER TABLE videos ADD COLUMN reward_points INTEGER NOT NULL DEFAULT 1"
            )
        if "collection_id" not in video_columns:
            connection.execute("ALTER TABLE videos ADD COLUMN collection_id INTEGER REFERENCES video_collections(id)")
        if "cover_url" not in video_columns:
            connection.execute("ALTER TABLE videos ADD COLUMN cover_url TEXT NOT NULL DEFAULT ''")
        if "subtitle_cues" not in video_columns:
            connection.execute("ALTER TABLE videos ADD COLUMN subtitle_cues TEXT NOT NULL DEFAULT '[]'")
        if "deleted_at" not in video_columns:
            connection.execute("ALTER TABLE videos ADD COLUMN deleted_at TEXT")
        auto_subtitles.initialize(connection)
        for catalog_table in ('stores', 'gifts'):
            columns = {row[1] for row in connection.execute(f'PRAGMA table_info({catalog_table})')}
            if 'deleted_at' not in columns:
                connection.execute(f'ALTER TABLE {catalog_table} ADD COLUMN deleted_at TEXT')
        store_columns = {row[1] for row in connection.execute("PRAGMA table_info(stores)")}
        for column, definition in {
            "image_urls": "TEXT NOT NULL DEFAULT '[]'",
            "latitude": "REAL",
            "longitude": "REAL",
        }.items():
            if column not in store_columns:
                connection.execute(f"ALTER TABLE stores ADD COLUMN {column} {definition}")
        staff_columns = {row[1] for row in connection.execute("PRAGMA table_info(staff_users)")}
        for column, definition in {
            "wechat_openid": "TEXT",
            "wechat_name": "TEXT NOT NULL DEFAULT ''",
            "wechat_avatar_url": "TEXT NOT NULL DEFAULT ''",
            "wechat_mobile": "TEXT NOT NULL DEFAULT ''",
        }.items():
            if column not in staff_columns:
                connection.execute(f"ALTER TABLE staff_users ADD COLUMN {column} {definition}")
        connection.execute("CREATE UNIQUE INDEX IF NOT EXISTS uk_staff_users_wechat_openid ON staff_users(wechat_openid)")
        pickup_columns = {row[1] for row in connection.execute("PRAGMA table_info(pickup_requests)")}
        if "contact_consent_at" not in pickup_columns:
            connection.execute("ALTER TABLE pickup_requests ADD COLUMN contact_consent_at TEXT")
            # Historical pickup rows were all created through an endpoint that already
            # required an explicit consent flag. Preserve that fact as an auditable time.
            connection.execute(
                "UPDATE pickup_requests SET contact_consent_at=created_at WHERE contact_consent_at IS NULL"
            )
        if "view_count" not in video_columns:
            connection.execute("ALTER TABLE videos ADD COLUMN view_count INTEGER NOT NULL DEFAULT 0")
        if "rewarded_units" not in progress_columns:
            connection.execute(
                "ALTER TABLE watch_progress ADD COLUMN rewarded_units INTEGER NOT NULL DEFAULT 0"
            )
            if "rewarded_points" in progress_columns:
                connection.execute(
                    "UPDATE watch_progress SET rewarded_units=MAX(0, rewarded_points)"
                )
        if connection.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0:
            seed_database(connection)
        sync_video_collections(connection)
        sync_gift_images(connection)
        ensure_runtime_seed(connection)


def sync_video_collections(connection: sqlite3.Connection) -> None:
    """Backfill editable collections from the legacy category field once."""
    categories = connection.execute(
        "SELECT DISTINCT TRIM(category) FROM videos WHERE TRIM(category) <> '' AND category <> '未分组' ORDER BY category"
    ).fetchall()
    for row in categories:
        name = row[0]
        connection.execute("INSERT OR IGNORE INTO video_collections (name) VALUES (?)", (name,))
    connection.execute(
        """UPDATE videos SET collection_id=(SELECT id FROM video_collections c WHERE c.name=videos.category)
           WHERE collection_id IS NULL AND TRIM(category) <> '' AND category <> '未分组'"""
    )


def sync_gift_images(connection: sqlite3.Connection) -> None:
    """Keep the legacy cover column usable while introducing a gallery."""
    connection.execute(
        """INSERT INTO gift_images (gift_id, image_url, image_type, sort_order)
           SELECT g.id, g.image_url, 'COVER', 0 FROM gifts g
           WHERE TRIM(g.image_url) <> ''
             AND NOT EXISTS (
               SELECT 1 FROM gift_images gi WHERE gi.gift_id=g.id AND gi.image_type='COVER'
             )"""
    )


def seed_database(connection: sqlite3.Connection) -> None:
    connection.execute(
        "INSERT INTO users (name, invite_code, points) VALUES (?, ?, ?)",
        ("王阿姨（主用户）", "WANG2026", 5),
    )
    connection.execute(
        """INSERT INTO point_transactions
           (user_id, amount, balance_after, transaction_type, business_key, description)
           VALUES (1, 5, 5, 'MANUAL_ADJUST', 'seed:initial-points', '新用户体验积分')"""
    )
    video_rows = [
        ("钟南山院士氢氧医学专题会报告", "氢氧医学专题会公开知识整理，仅作健康科普。", "/media/knowledge-demo.mp4", "钟院士谈健康专辑", 45, 30, 1),
        ("氢氧医学专题会要点总结", "从会议内容中了解氢氧医学研究方向。", "/media/knowledge-demo.mp4", "钟院士谈健康专辑", 45, 30, 1),
        ("氢分子健康研究分享", "介绍氢分子相关基础研究与常见概念。", "/media/knowledge-demo.mp4", "氢氧专家健康课", 45, 30, 1),
        ("健康生活方式科普访谈", "以通俗方式分享日常健康管理知识。", "/media/knowledge-demo.mp4", "权威专家健康课", 45, 30, 1),
    ]
    connection.executemany(
        """INSERT INTO videos
           (title, summary, media_url, category, duration_seconds, reward_interval_seconds, reward_points)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        video_rows,
    )
    connection.execute(
        "INSERT INTO stores (name, address, contact_phone, latitude, longitude, business_hours) VALUES (?, ?, ?, ?, ?, ?)",
        ("颐养体验中心（演示门店）", "北京市朝阳区健康路18号", "400-000-2026", 39.9219, 116.4436, "09:00–18:00"),
    )
    gift_rows = [
        ("小氢皂", "温和清洁体验礼，仅限预约到店领取。", 68, "soap", "", 3),
        ("富氢水体验装", "门店健康体验活动礼品，不支持邮寄。", 288, "water", "", 8),
        ("便携氢雾杯", "便携体验用品，具体使用方法由门店人员说明。", 699, "mist", "", 15),
        ("陶瓷富氢水杯", "陶瓷体验杯礼品，需凭领取码到店核销。", 899, "cup", "", 20),
    ]
    connection.executemany(
        """INSERT INTO gifts
           (name, description, market_price, image_key, image_url, points_cost)
           VALUES (?, ?, ?, ?, ?, ?)""",
        gift_rows,
    )
    connection.executemany(
        """INSERT INTO store_gift_inventory
           (store_id, gift_id, available_quantity, locked_quantity, redeemed_quantity)
           VALUES (1, ?, ?, 0, 0)""",
        [(1, 8), (2, 18), (3, 6), (4, 9)],
    )


def password_hash(password: str, salt_hex: str) -> str:
    return hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), PASSWORD_ROUNDS
    ).hex()


def ensure_runtime_seed(connection: sqlite3.Connection) -> None:
    """Create local-only operator accounts and editable configuration defaults."""
    if connection.execute("SELECT COUNT(*) FROM staff_users").fetchone()[0] == 0:
        default_password = os.environ.get("LOCAL_ADMIN_PASSWORD", "").strip()
        if not default_password:
            raise RuntimeError("LOCAL_ADMIN_PASSWORD must be set before initializing the first admin account")
        salt = secrets.token_hex(16)
        connection.execute(
            """INSERT INTO staff_users
               (username, password_salt, password_hash, display_name, role)
               VALUES (?, ?, ?, ?, 'ADMIN')""",
            ("admin", salt, password_hash(default_password, salt), "系统管理员"),
        )
    if not connection.execute("SELECT 1 FROM staff_users WHERE username='verifier'").fetchone():
        verifier_password = os.environ.get("LOCAL_VERIFIER_PASSWORD", "").strip()
        verifier_status = "ACTIVE" if verifier_password else "DISABLED"
        verifier_password = verifier_password or secrets.token_urlsafe(32)
        salt = secrets.token_hex(16)
        connection.execute(
            """INSERT INTO staff_users
               (username, password_salt, password_hash, display_name, role, store_id, status)
               VALUES (?, ?, ?, ?, 'STORE_VERIFIER', 1, ?)""",
            ("verifier", salt, password_hash(verifier_password, salt), "门店核销员", verifier_status),
        )
    connection.executemany(
        """INSERT OR IGNORE INTO system_configs (config_key, config_value, description)
           VALUES (?, ?, ?)""",
        CONFIG_DEFAULTS,
    )
    poster_seeded = connection.execute(
        "SELECT 1 FROM system_configs WHERE config_key='internal_default_invite_poster_v1_seeded'"
    ).fetchone()
    if not poster_seeded:
        default_poster = MEDIA_ROOT / "defaults" / "invite-poster-v1.jpg"
        if default_poster.is_file() and not connection.execute(
            "SELECT 1 FROM poster_templates WHERE image_url='/media/defaults/invite-poster-v1.jpg'"
        ).fetchone():
            connection.execute(
                """INSERT INTO poster_templates
                   (name, image_url, width, height, qr_x, qr_y, qr_size,
                    code_color, status, sort_order, source_note)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'ACTIVE', 0, ?)""",
                (
                    "氢氧科普·健康相伴",
                    "/media/defaults/invite-poster-v1.jpg",
                    1024,
                    1536,
                    0.690,
                    0.725,
                    0.235,
                    "#086B82",
                    "用户提供的正式海报底图；右下留白用于动态小程序码和邀请码",
                ),
            )
        connection.execute(
            """INSERT INTO system_configs (config_key, config_value, description)
               VALUES ('internal_default_invite_poster_v1_seeded', '1', '首张正式邀请海报已初始化')"""
        )
    poster_layout_migrated = connection.execute(
        "SELECT 1 FROM system_configs WHERE config_key='internal_default_invite_poster_v2_layout'"
    ).fetchone()
    if not poster_layout_migrated:
        connection.execute(
            """UPDATE poster_templates
               SET qr_x=0.690, qr_y=0.675, qr_size=0.235,
                   source_note='用户提供的正式海报底图；右下透明小程序码已放大并重新对齐'
               WHERE image_url='/media/defaults/invite-poster-v1.jpg'"""
        )
        connection.execute(
            """INSERT INTO system_configs (config_key, config_value, description)
               VALUES ('internal_default_invite_poster_v2_layout', '1', '正式邀请海报码区已放大、对齐并改为透明底')"""
        )
    poster_vertical_alignment_migrated = connection.execute(
        "SELECT 1 FROM system_configs WHERE config_key='internal_default_invite_poster_v3_vertical_alignment'"
    ).fetchone()
    if not poster_vertical_alignment_migrated:
        connection.execute(
            """UPDATE poster_templates
               SET qr_x=0.690, qr_y=0.725, qr_size=0.235,
                   source_note='用户提供的正式海报底图；右下透明小程序码已下移并平衡上下留白'
               WHERE image_url='/media/defaults/invite-poster-v1.jpg'"""
        )
        connection.execute(
            """INSERT INTO system_configs (config_key, config_value, description)
               VALUES ('internal_default_invite_poster_v3_vertical_alignment', '1', '正式邀请海报码区已下移并平衡上下留白')"""
        )


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def config_int(connection: sqlite3.Connection, key: str, default: int) -> int:
    row = connection.execute("SELECT config_value FROM system_configs WHERE config_key=?", (key,)).fetchone()
    return int(row[0]) if row else default


def config_text(connection: sqlite3.Connection, key: str, default: str = "") -> str:
    row = connection.execute("SELECT config_value FROM system_configs WHERE config_key=?", (key,)).fetchone()
    return str(row[0]) if row else default


def row_dict(row: sqlite3.Row | None) -> dict | None:
    return dict(row) if row is not None else None


def bind_invitation_relation(
    connection: sqlite3.Connection, invitee_id: int, inviter_code: str, strict: bool = False
) -> sqlite3.Row | None:
    """Bind one invitee once; login ignores bad optional codes, manual binding reports them."""
    normalized_code = str(inviter_code or "").strip().upper()
    if not normalized_code:
        return None
    if connection.execute("SELECT 1 FROM invitations WHERE invitee_user_id=?", (invitee_id,)).fetchone():
        if strict:
            raise ApiError("INVITATION_ALREADY_BOUND", "邀请码只能绑定一次", HTTPStatus.CONFLICT)
        return None
    inviter = connection.execute(
        "SELECT id, name, status FROM users WHERE invite_code=?", (normalized_code,)
    ).fetchone()
    if not inviter or inviter["status"] != "ACTIVE":
        if strict:
            raise ApiError("INVITER_NOT_FOUND", "邀请码不存在或已失效", HTTPStatus.NOT_FOUND)
        return None
    if int(inviter["id"]) == invitee_id:
        if strict:
            raise ApiError("SELF_INVITATION", "不能绑定自己的邀请码", HTTPStatus.UNPROCESSABLE_ENTITY)
        return None
    # Follow the inviter's ancestors, using UNION to terminate even on legacy cycles.
    # Binding callers hold the write transaction so simultaneous requests cannot
    # both pass this check and then create a reciprocal invitation.
    creates_cycle = connection.execute(
        """WITH RECURSIVE ancestors(user_id) AS (
               SELECT ? UNION
               SELECT i.inviter_user_id FROM invitations i
               JOIN ancestors a ON i.invitee_user_id=a.user_id
           ) SELECT 1 FROM ancestors WHERE user_id=? LIMIT 1""",
        (int(inviter["id"]), invitee_id),
    ).fetchone()
    if creates_cycle:
        if strict:
            raise ApiError("INVITATION_CYCLE", "不能互相邀请或循环绑定邀请码", HTTPStatus.CONFLICT)
        return None
    try:
        connection.execute(
            "INSERT INTO invitations (inviter_user_id, invitee_user_id) VALUES (?, ?)",
            (int(inviter["id"]), invitee_id),
        )
    except sqlite3.IntegrityError:
        if strict:
            raise ApiError("INVITATION_ALREADY_BOUND", "邀请码只能绑定一次", HTTPStatus.CONFLICT)
        return None
    return inviter


def find_or_create_wechat_user(
    connection: sqlite3.Connection, openid: str, inviter_code: str = ""
) -> tuple[int, bool]:
    """Create the user's permanent identity once and bind only their first valid invitation."""
    existing = connection.execute("SELECT id FROM users WHERE wechat_openid=?", (openid,)).fetchone()
    if existing:
        return int(existing["id"]), False

    while True:
        invite_code = secrets.token_hex(4).upper()
        if not connection.execute("SELECT 1 FROM users WHERE invite_code=?", (invite_code,)).fetchone():
            break
    cursor = connection.execute(
        "INSERT INTO users (wechat_openid, name, invite_code, points) VALUES (?, ?, ?, 0)",
        (openid, "微信用户", invite_code),
    )
    user_id = int(cursor.lastrowid)
    return user_id, bind_invitation_relation(connection, user_id, inviter_code) is not None


def add_points(
    connection: sqlite3.Connection,
    user_id: int,
    amount: int,
    transaction_type: str,
    business_key: str,
    description: str,
) -> int:
    existing = connection.execute(
        "SELECT balance_after FROM point_transactions WHERE business_key = ?", (business_key,)
    ).fetchone()
    if existing:
        return int(existing["balance_after"])

    user = connection.execute("SELECT points FROM users WHERE id = ?", (user_id,)).fetchone()
    if not user:
        raise ApiError("USER_NOT_FOUND", "用户不存在", HTTPStatus.NOT_FOUND)
    if amount == 0:
        return int(user["points"])
    new_balance = int(user["points"]) + amount
    if new_balance < 0:
        raise ApiError("INSUFFICIENT_POINTS", "积分不足，无法完成本次申请", HTTPStatus.CONFLICT)
    connection.execute("UPDATE users SET points = ? WHERE id = ?", (new_balance, user_id))
    connection.execute(
        """INSERT INTO point_transactions
           (user_id, amount, balance_after, transaction_type, business_key, description)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (user_id, amount, new_balance, transaction_type, business_key, description),
    )
    return new_balance


def add_coins(
    connection: sqlite3.Connection,
    user_id: int,
    amount: int,
    transaction_type: str,
    business_key: str,
    description: str,
) -> int:
    existing = connection.execute(
        "SELECT balance_after FROM coin_transactions WHERE business_key = ?", (business_key,)
    ).fetchone()
    if existing:
        return int(existing["balance_after"])

    user = connection.execute("SELECT coins FROM users WHERE id = ?", (user_id,)).fetchone()
    if not user:
        raise ApiError("USER_NOT_FOUND", "用户不存在", HTTPStatus.NOT_FOUND)
    if amount == 0:
        return int(user["coins"])
    new_balance = int(user["coins"]) + amount
    if new_balance < 0:
        raise ApiError("INSUFFICIENT_COINS", "金币不足，无法完成本次申请", HTTPStatus.CONFLICT)
    connection.execute("UPDATE users SET coins = ? WHERE id = ?", (new_balance, user_id))
    connection.execute(
        """INSERT INTO coin_transactions
           (user_id, amount, balance_after, transaction_type, business_key, description)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (user_id, amount, new_balance, transaction_type, business_key, description),
    )
    return new_balance


def expire_due_pickups(connection: sqlite3.Connection, as_of: str | None = None) -> int:
    """Release uncompleted pickup reservations whose voucher has expired."""
    cutoff = as_of or utc_now()
    pickups = connection.execute(
        """SELECT * FROM pickup_requests
           WHERE status IN ('WAIT_CONTACT', 'WAIT_ARRIVAL') AND expires_at <= ?
           ORDER BY id""",
        (cutoff,),
    ).fetchall()
    for pickup in pickups:
        add_points(
            connection,
            int(pickup["user_id"]),
            int(pickup["points_cost"]),
            "PICKUP_REFUND",
            f"pickup:{pickup['request_no']}:refund",
            "领取凭证已过期，退回积分",
        )
        add_coins(
            connection,
            int(pickup["user_id"]),
            int(pickup["coins_cost"]),
            "PICKUP_REFUND",
            f"pickup:{pickup['request_no']}:refund",
            "领取凭证已过期，退回金币",
        )
        connection.execute(
            """UPDATE store_gift_inventory
               SET available_quantity = available_quantity + 1,
                   locked_quantity = locked_quantity - 1
               WHERE store_id = ? AND gift_id = ? AND locked_quantity > 0""",
            (pickup["store_id"], pickup["gift_id"]),
        )
        connection.execute(
            "UPDATE pickup_requests SET status = 'EXPIRED', updated_at = ? WHERE id = ?",
            (utc_now(), pickup["id"]),
        )
        connection.execute("UPDATE store_leads SET status = 'CLOSED' WHERE pickup_id = ?", (pickup["id"],))
        connection.execute(
            """INSERT INTO pickup_status_logs
               (pickup_id, from_status, to_status, operator_type, remark)
               VALUES (?, ?, 'EXPIRED', 'SYSTEM', '领取凭证已过期，系统退回积分并恢复库存')""",
            (pickup["id"], pickup["status"]),
        )
    return len(pickups)


def expire_due_pickups_once(as_of: str | None = None) -> int:
    """Run one transactional expiry pass; used by the worker and tests."""
    with database() as connection:
        connection.execute("BEGIN IMMEDIATE")
        return expire_due_pickups(connection, as_of)


def pickup_expiry_worker(stop_event: threading.Event) -> None:
    while not stop_event.wait(PICKUP_EXPIRY_INTERVAL_SECONDS):
        try:
            expired_count = expire_due_pickups_once()
            if expired_count:
                print(f"Pickup expiry task completed: {expired_count} request(s)")
        except Exception as error:
            print(f"Pickup expiry task failed: {error!r}")


def replay_idempotent(
    connection: sqlite3.Connection, actor_type: str, actor_id: int, operation: str, request_key: str
) -> dict | None:
    row = connection.execute(
        """SELECT response_json FROM idempotency_records
           WHERE actor_type = ? AND actor_id = ? AND operation = ? AND request_key = ?""",
        (actor_type, actor_id, operation, request_key),
    ).fetchone()
    return json.loads(row["response_json"]) if row else None


def save_idempotent(
    connection: sqlite3.Connection,
    actor_type: str,
    actor_id: int,
    operation: str,
    request_key: str,
    response: dict,
) -> None:
    connection.execute(
        """INSERT INTO idempotency_records
           (actor_type, actor_id, operation, request_key, response_json)
           VALUES (?, ?, ?, ?, ?)""",
        (actor_type, actor_id, operation, request_key, json.dumps(response, ensure_ascii=False)),
    )


def learning_rules_enabled(connection):
    return bool(config_int(connection, 'learning_rules_v2_enabled', 0))


def activate_learning_rules(connection):
    """One-time release boundary. Existing users and paid ledger entries stay intact."""
    if learning_rules_enabled(connection):
        return
    defaults = {
        'learning_rules_v2_enabled': '1',
        'learning_v2_existing_user_id': str(connection.execute('SELECT COALESCE(MAX(id),0) FROM users').fetchone()[0]),
        'learning_v2_started_at': utc_now(),
        'profile_completion_points': '30', 'invite_qualification_points': '70',
        'invite_batch_size': '5', 'invite_batch_points': '350', 'invite_inviter_coins': '1',
    }
    descriptions = {'profile_completion_points':'新人首次完善资料奖励积分','invite_qualification_points':'新人达标所需累计学习积分','invite_batch_size':'每批达标邀请人数','invite_batch_points':'每批达标邀请奖励积分','invite_inviter_coins':'每位达标新人奖励金币'}
    for key, value in defaults.items():
        connection.execute("INSERT INTO system_configs(config_key,config_value,description) VALUES (?,?,?) ON CONFLICT(config_key) DO UPDATE SET config_value=excluded.config_value,description=excluded.description", (key, value, descriptions.get(key, '学习规则启用记录')))


def eligible_learning_points(connection, user_id):
    return int(connection.execute("SELECT COALESCE(SUM(amount),0) FROM point_transactions WHERE user_id=? AND amount>0 AND transaction_type IN ('PROFILE_COMPLETION_REWARD','VIDEO_REWARD')", (user_id,)).fetchone()[0])


def reward_completed_profile(connection, user_id):
    if not learning_rules_enabled(connection) or user_id <= config_int(connection, 'learning_v2_existing_user_id', 0):
        return
    user = connection.execute('SELECT * FROM users WHERE id=?', (user_id,)).fetchone()
    if user and user_profile_completed(dict(user)):
        add_points(connection, user_id, config_int(connection, 'profile_completion_points', 30),
                   'PROFILE_COMPLETION_REWARD', f'profile:{user_id}:complete', '首次完善手机号、昵称和头像')
        maybe_reward_invitation(connection, user_id)


def reward_qualified_invitation(connection, invitee_id):
    if invitee_id <= config_int(connection, 'learning_v2_existing_user_id', 0):
        return None
    user = connection.execute('SELECT * FROM users WHERE id=?', (invitee_id,)).fetchone()
    points = eligible_learning_points(connection, invitee_id)
    if not user or not user_profile_completed(dict(user)) or points < config_int(connection, 'invite_qualification_points', 70):
        return None
    invitation = connection.execute("SELECT * FROM invitations WHERE invitee_user_id=? AND status='BOUND'", (invitee_id,)).fetchone()
    if not invitation:
        return None
    iid, inviter = int(invitation['id']), int(invitation['inviter_user_id'])
    connection.execute('INSERT INTO invitation_qualifications(invitation_id,inviter_id,eligible_points) VALUES (?,?,?)', (iid, inviter, points))
    add_coins(connection, inviter, config_int(connection, 'invite_inviter_coins', 1), 'INVITE_REWARD', f'invite:{iid}:coin', '邀请新人完成学习达标')
    count = connection.execute('SELECT COUNT(*) FROM invitation_qualifications WHERE inviter_id=?', (inviter,)).fetchone()[0]
    size = max(1, config_int(connection, 'invite_batch_size', 5))
    if count % size == 0:
        add_points(connection, inviter, config_int(connection, 'invite_batch_points', 350), 'INVITE_REWARD',
                   f'invite-qualified:{inviter}:milestone:{count}', f'累计邀请{count}位新人学习达标')
    connection.execute("UPDATE invitations SET status='REWARDED',rewarded_at=? WHERE id=?", (utc_now(), iid))
    return {'qualifiedCount': count, 'inviterBalance': connection.execute('SELECT points FROM users WHERE id=?', (inviter,)).fetchone()[0]}


def maybe_reward_invitation(connection: sqlite3.Connection, invitee_id: int) -> dict | None:
    if learning_rules_enabled(connection):
        return reward_qualified_invitation(connection, invitee_id)
    invitation = connection.execute(
        "SELECT * FROM invitations WHERE invitee_user_id = ? AND status = 'BOUND'", (invitee_id,)
    ).fetchone()
    if not invitation:
        return None

    invite_id = int(invitation["id"])
    inviter_id = int(invitation["inviter_user_id"])
    invitee = connection.execute("SELECT created_at FROM users WHERE id=?", (invitee_id,)).fetchone()
    eligible = connection.execute("SELECT datetime(?) >= datetime(?)", (invitee["created_at"], config_text(connection,"internal_coins_started_at"))).fetchone()[0]
    if eligible:
        add_coins(connection, inviter_id, config_int(connection,"invite_inviter_coins",1), "INVITE_REWARD", f"invite:{invite_id}:coin", "邀请一位新用户")
    inviter_balance = add_points(
        connection,
        inviter_id,
        config_int(connection, "invite_inviter_points", 50),
        "INVITE_REWARD",
        f"invite:{invite_id}:inviter",
        "邀请绑定成功，邀请人奖励",
    )
    invitee_balance = add_points(
        connection,
        invitee_id,
        config_int(connection, "invite_invitee_points", 10),
        "INVITE_REWARD",
        f"invite:{invite_id}:invitee",
        "邀请绑定成功，新用户奖励",
    )
    connection.execute(
        "UPDATE invitations SET status = 'REWARDED', rewarded_at = ? WHERE id = ?",
        (utc_now(), invite_id),
    )
    return {"inviterBalance": inviter_balance, "inviteeBalance": invitee_balance}


def video_reward_interval(video) -> int:
    """Let a sub-minute video complete one reward cycle without changing saved rules."""
    duration, interval = int(video["duration_seconds"]), int(video["reward_interval_seconds"])
    return min(duration, interval) if 0 < duration < 60 else interval


def video_total_points(video) -> int:
    return int(video["duration_seconds"]) // video_reward_interval(video) * int(video["reward_points"])


def reward_progress(video, progress=None):
    """Preserve settled rewards across rule changes; carry only uncredited seconds."""
    interval, points = video_reward_interval(video), int(video["reward_points"])
    base_seconds = int(progress["reward_base_seconds"]) if progress else 0
    base_points = int(progress["reward_base_points"]) if progress else 0
    units = int(progress["rewarded_units"]) if progress else 0
    valid = min(int(progress["valid_seconds"]), int(video["duration_seconds"])) if progress else 0
    earned = base_points + units * points
    total = base_points + max(0, int(video["duration_seconds"]) - base_seconds) // interval * points
    return {"intervalSeconds": interval, "points": points,
            "cycleSeconds": max(0, valid - base_seconds - units * interval),
            "earnedPoints": earned, "totalPoints": max(earned, total),
            "pendingPoints": max(0, (valid-base_seconds)//interval-units)*points,
            "complete": earned >= total, "revision": int(video["reward_revision"])}


def preserve_settled_video_rewards(connection, video):
    connection.execute("""UPDATE watch_progress SET
        reward_base_seconds=reward_base_seconds+rewarded_units*?,
        reward_base_points=reward_base_points+rewarded_units*?, rewarded_units=0
        WHERE video_id=?""", (video_reward_interval(video), video["reward_points"], video["id"]))
    connection.execute("UPDATE videos SET reward_revision=reward_revision+1 WHERE id=?", (video["id"],))


def synchronize_reward_rules(connection, interval, points):
    rows = connection.execute("SELECT * FROM videos WHERE deleted_at IS NULL AND (reward_interval_seconds!=? OR reward_points!=?)", (interval, points)).fetchall()
    for video in rows:
        preserve_settled_video_rewards(connection, video)
        connection.execute("UPDATE videos SET reward_interval_seconds=?,reward_points=? WHERE id=?", (interval, points, video["id"]))
    return len(rows)


def enrich_video(connection, video, user_id=None, include_subtitles=True):
    item = dict(video)
    item["total_points"] = video_total_points(item)
    item["subtitleCues"] = json.loads(item.pop("subtitle_cues", "[]"))
    item['subtitleCount'] = len(item['subtitleCues'])
    if not include_subtitles:
        item['subtitleCues'] = []
    media_url = str(item.get("media_url", ""))
    if media_url.startswith("/media/uploads/") and media_url.lower().endswith((".mp4", ".webm")):
        source = (MEDIA_ROOT / media_url.removeprefix("/media/")).resolve()
        sidecar = source.with_name(source.stem + ".mobile.mp4")
        if not sidecar.is_file():
            sidecar = source.with_name(source.stem + ".faststart.mp4")
        # Enable a validated pilot independently from uploading it. Its unique
        # URL keeps existing range readers on the unchanged previous file.
        pilot = source.with_name(source.stem + ".pilot.mobile.mp4")
        ready = source.with_name(source.stem + ".pilot-ready")
        if ready.is_file() and pilot.is_file():
            sidecar = pilot
        standard = source.with_name(source.stem + '.v2.mobile.mp4')
        if standard.is_file():
            sidecar = standard
        if sidecar.is_relative_to(UPLOAD_ROOT.resolve()) and sidecar.is_file():
            item["playback_url"] = "/media/" + sidecar.relative_to(MEDIA_ROOT.resolve()).as_posix()
    cloud_playback = oss_media.playback_url(connection, oss_media.local_name(media_url))
    if cloud_playback:
        item['playback_url'] = cloud_playback
    if user_id is not None:
        progress = connection.execute("SELECT * FROM watch_progress WHERE user_id=? AND video_id=?", (user_id, item["id"])).fetchone()
        reward = reward_progress(video, progress)
        item.update(user_valid_seconds=int(progress["valid_seconds"]) if progress else 0,
                    user_rewarded_points=reward["earnedPoints"], total_points=reward["totalPoints"], rewardProgress=reward,
                    resume_position_seconds=float(progress["position_seconds"]) if progress else 0,
                    last_watched_at=progress["last_watched_at"] if progress else None,
                    completed=bool(progress["completed"]) if progress else False)
        if learning_rules_enabled(connection):
            item['quizState'] = {key: value for key, value in video_quiz_state(connection, video, user_id).items() if key != 'questions'}
    return item


def video_quiz_state(connection, video, user_id):
    config = connection.execute('SELECT * FROM video_quizzes WHERE video_id=?', (video['id'],)).fetchone()
    questions = json.loads(config['questions_json']) if config else []
    progress = connection.execute('SELECT * FROM watch_progress WHERE user_id=? AND video_id=?', (user_id, video['id'])).fetchone()
    valid = int(progress['valid_seconds']) if progress else 0
    percent = int(config['unlock_percent']) if config else 80
    required = math.ceil(int(video['duration_seconds']) * percent / 100)
    passed = bool(connection.execute('SELECT 1 FROM quiz_passes WHERE user_id=? AND video_id=?', (user_id, video['id'])).fetchone())
    return {'videoId': video['id'], 'title': video['title'], 'enabled': learning_rules_enabled(connection),
            'revision': config['revision'] if config else 0, 'unlockPercent': percent, 'requiredSeconds': required,
            'validSeconds': valid, 'configured': bool(questions), 'unlocked': valid >= required, 'passed': passed,
            'questions': quiz.public_questions(questions) if valid >= required else [],
            'rewardProgress': reward_progress(video, progress)}


def settle_video_reward(connection, user_id, video):
    progress = connection.execute('SELECT * FROM watch_progress WHERE user_id=? AND video_id=?', (user_id, video['id'])).fetchone()
    if not progress:
        return 0
    if learning_rules_enabled(connection):
        config = connection.execute('SELECT questions_json FROM video_quizzes WHERE video_id=?', (video['id'],)).fetchone()
        if not config or not json.loads(config['questions_json']):
            return 0
        if not connection.execute('SELECT 1 FROM quiz_passes WHERE user_id=? AND video_id=?', (user_id, video['id'])).fetchone():
            return 0
    elif progress['reward_closed']:
        return 0
    units = max(0, min(int(progress['valid_seconds']), int(video['duration_seconds']))-int(progress['reward_base_seconds'])) // video_reward_interval(video)
    amount = max(0, units-int(progress['rewarded_units']))*int(video['reward_points'])
    if amount:
        add_points(connection, user_id, amount, 'VIDEO_REWARD', f"watch:{user_id}:{video['id']}:revision:{video['reward_revision']}:unit:{units}", '有效学习积分')
        connection.execute('UPDATE watch_progress SET rewarded_units=? WHERE user_id=? AND video_id=?', (units,user_id,video['id']))
        maybe_reward_invitation(connection, user_id)
    return amount


def apply_watch_tick(connection: sqlite3.Connection, user_id: int, video_id: int, tick_no: int, credit_seconds=5) -> dict:
    video = connection.execute(
        "SELECT * FROM videos WHERE id = ? AND status = 'PUBLISHED' AND deleted_at IS NULL", (video_id,)
    ).fetchone()
    if not video:
        raise ApiError("VIDEO_UNAVAILABLE", "视频不存在或未上架", HTTPStatus.NOT_FOUND)
    if tick_no <= 0 or tick_no * 5 > int(video["duration_seconds"]) + 5:
        raise ApiError("WATCH_HEARTBEAT_REJECTED", "播放位置不在有效范围", HTTPStatus.UNPROCESSABLE_ENTITY)

    cursor = connection.execute(
        "INSERT OR IGNORE INTO watch_ticks (user_id, video_id, tick_no) VALUES (?, ?, ?)",
        (user_id, video_id, tick_no),
    )
    prior = connection.execute("SELECT valid_seconds, reward_closed FROM watch_progress WHERE user_id=? AND video_id=?", (user_id, video_id)).fetchone()
    accepted_seconds = min(credit_seconds, max(0, int(video["duration_seconds"]) - (int(prior[0]) if prior else 0))) if cursor.rowcount == 1 and not (prior and prior[1]) else 0
    awarded_points = 0
    invitation_reward = None

    connection.execute(
        """INSERT OR IGNORE INTO watch_progress
           (user_id, video_id, valid_seconds, rewarded_units) VALUES (?, ?, 0, 0)""",
        (user_id, video_id),
    )
    if accepted_seconds:
        connection.execute(
            """UPDATE watch_progress SET valid_seconds = valid_seconds + ?, last_watched_at = ?
               WHERE user_id = ? AND video_id = ?""",
            (accepted_seconds, utc_now(), user_id, video_id),
        )

    progress = connection.execute(
        "SELECT * FROM watch_progress WHERE user_id = ? AND video_id = ?", (user_id, video_id)
    ).fetchone()
    reward_units = max(0, min(int(progress["valid_seconds"]), int(video["duration_seconds"])) - int(progress["reward_base_seconds"])) // video_reward_interval(video)
    previous_units = int(progress["rewarded_units"])
    if learning_rules_enabled(connection):
        awarded_points = settle_video_reward(connection, user_id, video)
    elif reward_units > previous_units and not progress["reward_closed"]:
        new_units = reward_units - previous_units
        awarded_points = new_units * int(video["reward_points"])
        add_points(
            connection,
            user_id,
            awarded_points,
            "VIDEO_REWARD",
            f"watch:{user_id}:{video_id}:revision:{video['reward_revision']}:unit:{reward_units}",
            f"有效观看满{video_reward_interval(video)}秒",
        )
        connection.execute(
            "UPDATE watch_progress SET rewarded_units = ? WHERE user_id = ? AND video_id = ?",
            (reward_units, user_id, video_id),
        )
        if previous_units == 0:
            invitation_reward = maybe_reward_invitation(connection, user_id)

    balance = connection.execute("SELECT points FROM users WHERE id = ?", (user_id,)).fetchone()[0]
    current_progress = connection.execute("SELECT * FROM watch_progress WHERE user_id=? AND video_id=?", (user_id, video_id)).fetchone()
    return {
        "acceptedSeconds": accepted_seconds,
        "validSeconds": int(progress["valid_seconds"]),
        "awardedPoints": awarded_points,
        "balance": int(balance),
        "invitationReward": invitation_reward,
        "rewardProgress": reward_progress(video, current_progress),
    }


def snapshot(user_id: int, store_id: int | None = None) -> dict:
    with database() as connection:
        connection.execute("BEGIN IMMEDIATE")
        expire_due_pickups(connection)
        user = connection.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        if not user:
            raise ApiError("USER_NOT_FOUND", "用户不存在", HTTPStatus.NOT_FOUND)
        if user["status"] == "DISABLED":
            raise ApiError("USER_DISABLED", "会员账号已停用", HTTPStatus.FORBIDDEN)
        active_stores = [dict(row) for row in connection.execute(
            "SELECT * FROM stores WHERE status='ACTIVE' ORDER BY id"
        )]
        for store_item in active_stores:
            store_item["image_urls"] = json.loads(store_item.get("image_urls") or "[]")
        if not active_stores:
            selected_store = {'id': 0}
        elif store_id is None:
            selected_store = active_stores[0]
        else:
            selected_store = next(
                (store for store in active_stores if int(store["id"]) == int(store_id)),
                None,
            )
            if selected_store is None:
                removed = connection.execute('SELECT 1 FROM stores WHERE id=? AND deleted_at IS NOT NULL', (store_id,)).fetchone()
                if not removed:
                    raise ApiError("STORE_NOT_FOUND", "所选门店不存在或已停用", HTTPStatus.NOT_FOUND)
                selected_store = active_stores[0]
        selected_store_id = int(selected_store["id"])
        video = connection.execute("SELECT * FROM videos WHERE id = 1").fetchone()
        videos = [dict(row) for row in connection.execute(
            """SELECT v.*, c.name AS collection_name
               FROM videos v LEFT JOIN video_collections c ON c.id=v.collection_id
               WHERE v.status = 'PUBLISHED' AND v.deleted_at IS NULL
               ORDER BY COALESCE(c.sort_order, 9999), v.id"""
        )]
        collections = [dict(row) for row in connection.execute(
            "SELECT * FROM video_collections WHERE status='ACTIVE' ORDER BY sort_order, id"
        )]
        progress = connection.execute(
            "SELECT * FROM watch_progress WHERE user_id = ? AND video_id = 1", (user_id,)
        ).fetchone()
        gift = connection.execute("SELECT * FROM gifts WHERE id = 1").fetchone()
        gifts = [
            dict(row)
            for row in connection.execute(
                """SELECT g.*, i.store_id, COALESCE(i.available_quantity, 0) AS available_quantity,
                          COALESCE(i.locked_quantity, 0) AS locked_quantity,
                          COALESCE(i.redeemed_quantity, 0) AS redeemed_quantity
                   FROM gifts g
                   LEFT JOIN store_gift_inventory i ON i.gift_id = g.id AND i.store_id IN (SELECT id FROM stores WHERE deleted_at IS NULL) AND i.store_id = ?
                   WHERE g.status = 'ACTIVE' AND g.deleted_at IS NULL ORDER BY g.sort_order, g.id""",
                (selected_store_id,),
            )
        ]
        for gift_row in gifts:
            gift_row["image_urls"] = [row[0] for row in connection.execute(
                "SELECT image_url FROM gift_images WHERE gift_id=? ORDER BY image_type='DETAIL', sort_order, id",
                (gift_row["id"],),
            )]
            gift_row["detail_image_urls"] = [row[0] for row in connection.execute(
                "SELECT image_url FROM gift_images WHERE gift_id=? AND image_type='DETAIL' ORDER BY sort_order, id",
                (gift_row["id"],),
            )]
        store = connection.execute("SELECT * FROM stores WHERE id = ?", (selected_store_id,)).fetchone()
        inventory = connection.execute(
            "SELECT * FROM store_gift_inventory WHERE store_id = ? AND gift_id = 1",
            (selected_store_id,),
        ).fetchone()
        transactions = [
            dict(row)
            for row in connection.execute(
                "SELECT * FROM point_transactions WHERE user_id = ? ORDER BY id DESC", (user_id,)
            )
        ]
        pickups = [
            dict(row)
            for row in connection.execute(
                """SELECT p.*, g.name AS gift_name, g.description AS gift_description,
                          g.market_price AS gift_market_price, g.image_url AS gift_image_url,
                          s.name AS store_name, s.address AS store_address,
                          s.contact_phone AS store_phone, s.business_hours AS store_business_hours,
                          s.latitude AS store_latitude, s.longitude AS store_longitude
                   FROM pickup_requests p
                   JOIN gifts g ON g.id = p.gift_id
                   JOIN stores s ON s.id = p.store_id
                   WHERE p.user_id = ? ORDER BY p.id DESC""",
                (user_id,),
            )
        ]
        invitations = [
            dict(row)
            for row in connection.execute(
                """SELECT i.id, i.invitee_user_id, i.status, i.created_at, i.rewarded_at,
                          b.name AS invitee_name
                   FROM invitations i JOIN users b ON b.id=i.invitee_user_id
                   WHERE i.inviter_user_id=? ORDER BY i.id DESC""",
                (user_id,),
            )
        ]
        if learning_rules_enabled(connection):
            for invitation in invitations:
                invitation['eligiblePoints'] = eligible_learning_points(connection, invitation['invitee_user_id'])
                invitation['newUserEligible'] = invitation['invitee_user_id'] > config_int(connection, 'learning_v2_existing_user_id', 0)
        invitation_binding = connection.execute(
            """SELECT i.id, i.status, i.created_at, a.name AS inviter_name
               FROM invitations i JOIN users a ON a.id=i.inviter_user_id
               WHERE i.invitee_user_id=?""",
            (user_id,),
        ).fetchone()
        customer_service = connection.execute(
            "SELECT config_value FROM system_configs WHERE config_key='customer_service_phone'"
        ).fetchone()
        total_valid_watch_seconds = int(connection.execute(
            "SELECT COALESCE(SUM(valid_seconds), 0) FROM watch_progress WHERE user_id=?",
            (user_id,),
        ).fetchone()[0])
        mobile_config = {
            "speedEnabled": bool(config_int(connection, "watch_speed_enabled", 0)),
            "activityRules": config_text(connection, "mini_activity_rules", CONFIG_DEFAULT_VALUES["mini_activity_rules"]),
            "brandName": config_text(connection, "mini_brand_name", "未病先防吸氢氧"),
            "homeSubtitle": config_text(connection, "mini_home_subtitle", "线上看科普视频、得积分，\n线下到直营门店、领礼品"),
            "homeGiftSectionTitle": config_text(connection, "mini_home_gift_section_title", "积分礼品"),
            "homeBackgroundUrl": config_text(connection, "mini_home_background_url") or "/media/defaults/mobile-home-banner-reference.jpg",
            "videosTitle": config_text(connection, "mini_videos_title", "看视频 懂健康"),
            "videosSubtitle": config_text(connection, "mini_videos_subtitle", "首次学习积累积分，每天最多观看2小时"),
            "videosBackgroundUrl": config_text(connection, "mini_videos_background_url"),
            "exchangeSubtitle": config_text(connection, "mini_exchange_subtitle", "兑换后生成到店领取凭证，不支持邮寄"),
            "exchangeBackgroundUrl": config_text(connection, "mini_exchange_background_url"),
            "inviteShareTitle": config_text(connection, "mini_invite_share_title", "一起看健康知识，绑定关系后双方都有积分"),
            "profileBackgroundUrl": config_text(connection, "mini_profile_background_url"),
        }
        invitation_policy = {
            "inviterPoints": config_int(connection, "invite_inviter_points", 50),
            "inviteePoints": config_int(connection, "invite_invitee_points", 10),
            "qualificationSeconds": config_int(connection, "watch_reward_interval_seconds", 30),
            "inviterCoins": config_int(connection, "invite_inviter_coins", 1),
            "qualificationEnabled": learning_rules_enabled(connection),
            "qualificationPoints": config_int(connection, 'invite_qualification_points', 70),
            "profilePoints": config_int(connection, 'profile_completion_points', 30),
            "batchSize": config_int(connection, 'invite_batch_size', 5),
            "batchPoints": config_int(connection, 'invite_batch_points', 350),
        }
        user_payload = dict(user)
        user_payload["profile_completed"] = user_profile_completed(user_payload)
        return {
            "user": user_payload,
            "video": {key: value for key, value in dict(video).items() if key != 'subtitle_cues'},
            "videos": [enrich_video(connection, row, user_id, include_subtitles=False) for row in videos],
            "videoCollections": collections,
            "progress": dict(progress) if progress else {"valid_seconds": 0, "rewarded_units": 0},
            "totalValidWatchSeconds": total_valid_watch_seconds,
            "transactions": transactions,
            "coinTransactions": [dict(row) for row in connection.execute("SELECT * FROM coin_transactions WHERE user_id=? ORDER BY id DESC LIMIT 200", (user_id,))],
            "gift": dict(gift) if gift and not gift['deleted_at'] else {},
            "gifts": gifts if selected_store_id else [],
            "store": dict(store) if store else {},
            "stores": active_stores,
            "selectedStoreId": selected_store_id,
            "inventory": dict(inventory) if inventory else {"store_id": selected_store_id, "gift_id": 1, "available_quantity": 0, "locked_quantity": 0, "redeemed_quantity": 0},
            "pickups": pickups,
            "invitations": invitations,
            "invitationBinding": dict(invitation_binding) if invitation_binding else None,
            "customerServicePhone": customer_service[0] if customer_service else "",
            "mobileConfig": mobile_config,
            "invitationPolicy": invitation_policy,
        }


class ApiError(Exception):
    def __init__(self, code: str, message: str, status: HTTPStatus = HTTPStatus.BAD_REQUEST):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


def _env_int(name: str, default: int, minimum: int = 1) -> int:
    try:
        return max(minimum, int(os.environ.get(name, str(default))))
    except ValueError:
        return default


class LoginGuard:
    """Throttle failed staff logins in memory.

    Two independent limits inside one sliding window:
    - one (account, client IP) pair: stops guessing one account's password;
    - one client IP across all accounts: stops spraying many account names.
    The account alone is never locked, so an attacker elsewhere cannot lock
    the real administrator out. State resets when the process restarts.
    """

    def __init__(self, pair_limit: int, ip_limit: int, window_seconds: int, lock_seconds: int):
        self.pair_limit = pair_limit
        self.ip_limit = ip_limit
        self.window = window_seconds
        self.lock = lock_seconds
        self._failures: dict[tuple, list[float]] = {}
        self._locked_until: dict[tuple, float] = {}
        self._mutex = threading.Lock()

    def _keys(self, username: str, ip: str) -> tuple[tuple, tuple]:
        return ("pair", username.lower(), ip), ("ip", ip)

    def retry_after(self, username: str, ip: str, now: float | None = None) -> int:
        """Seconds until this attempt is allowed again; 0 means allowed."""
        now = time.monotonic() if now is None else now
        with self._mutex:
            waits = [self._locked_until.get(key, 0) - now for key in self._keys(username, ip)]
        return max(0, math.ceil(max(waits)))

    def record_failure(self, username: str, ip: str, now: float | None = None) -> bool:
        """Record one failed attempt; return True when it starts a lock."""
        now = time.monotonic() if now is None else now
        locked = False
        with self._mutex:
            for key, limit in zip(self._keys(username, ip), (self.pair_limit, self.ip_limit)):
                recent = [t for t in self._failures.get(key, []) if now - t < self.window]
                recent.append(now)
                if len(recent) >= limit:
                    self._locked_until[key] = now + self.lock
                    self._failures.pop(key, None)
                    locked = True
                else:
                    self._failures[key] = recent
            self._prune(now)
        return locked

    def record_success(self, username: str, ip: str) -> None:
        with self._mutex:
            self._failures.pop(self._keys(username, ip)[0], None)

    def reset(self) -> None:
        with self._mutex:
            self._failures.clear()
            self._locked_until.clear()

    def _prune(self, now: float) -> None:
        if len(self._failures) + len(self._locked_until) < 10_000:
            return
        self._locked_until = {k: v for k, v in self._locked_until.items() if v > now}
        self._failures = {
            k: [t for t in v if now - t < self.window]
            for k, v in self._failures.items()
            if any(now - t < self.window for t in v)
        }


LOGIN_GUARD = LoginGuard(
    pair_limit=_env_int("LOGIN_MAX_FAILURES_PER_ACCOUNT", 5),
    ip_limit=_env_int("LOGIN_MAX_FAILURES_PER_IP", 20),
    window_seconds=_env_int("LOGIN_FAILURE_WINDOW_SECONDS", 15 * 60),
    lock_seconds=_env_int("LOGIN_LOCK_SECONDS", 15 * 60),
)


class MiniCodeProviderError(Exception):
    """A safe, non-secret summary of a WeChat mini-program-code failure."""

    def __init__(self, provider_code: str, provider_message: str):
        super().__init__(provider_message)
        self.provider_code = provider_code
        self.provider_message = provider_message


def mini_code_mime_type(image_bytes: bytes) -> str:
    """Return a data-uri MIME type for the image formats WeChat may return."""
    if image_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if image_bytes.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if image_bytes.startswith(b"RIFF") and image_bytes[8:12] == b"WEBP":
        return "image/webp"
    return ""


def image_data_uri(image_bytes: bytes) -> str:
    mime_type = mini_code_mime_type(image_bytes)
    if not mime_type:
        raise MiniCodeProviderError("INVALID_IMAGE", "微信未返回有效小程序码图片")
    return f"data:{mime_type};base64,{base64.b64encode(image_bytes).decode('ascii')}"


def load_poster_template_bytes(image_url: str) -> bytes:
    """Load one administrator-selected poster without exposing arbitrary local files."""
    if image_url.startswith("/media/"):
        relative_path = image_url.removeprefix("/media/")
        candidate = (MEDIA_ROOT / relative_path).resolve()
        media_root = MEDIA_ROOT.resolve()
        if not candidate.is_relative_to(media_root) or not candidate.is_file():
            raise ApiError("POSTER_TEMPLATE_NOT_FOUND", "邀请海报底图不存在", HTTPStatus.NOT_FOUND)
        image_bytes = candidate.read_bytes()
    elif image_url.startswith("https://"):
        request = Request(image_url, headers={"User-Agent": "KnowledgePointsPoster/1.0"})
        try:
            with urlopen(request, timeout=10) as response:
                image_bytes = response.read(MAX_IMAGE_BYTES + 1)
        except Exception as exc:
            raise ApiError("POSTER_TEMPLATE_UNAVAILABLE", "邀请海报底图暂时无法读取", HTTPStatus.BAD_GATEWAY) from exc
    else:
        raise ApiError("INVALID_POSTER_TEMPLATE", "邀请海报底图地址无效")
    if not image_bytes or len(image_bytes) > MAX_IMAGE_BYTES:
        raise ApiError("INVALID_POSTER_TEMPLATE", "邀请海报底图不能为空且不能超过3MB")
    return image_bytes


def compose_invitation_poster(
    template_bytes: bytes,
    mini_code_bytes: bytes,
    invite_code: str,
    qr_x: float,
    qr_y: float,
    qr_size: float,
    code_color: str,
) -> tuple[bytes, int, int]:
    """Render the final full-resolution poster on the server for consistent phone exports."""
    try:
        with Image.open(io.BytesIO(template_bytes)) as source:
            source.load()
            poster = ImageOps.exif_transpose(source).convert("RGB")
        with Image.open(io.BytesIO(mini_code_bytes)) as source_code:
            source_code.load()
            mini_code = ImageOps.exif_transpose(source_code).convert("RGBA")
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise ApiError("INVALID_POSTER_IMAGE", "邀请海报或小程序码图片无法读取") from exc

    width, height = poster.size
    if width < 100 or height < 100 or width * height > 25_000_000:
        raise ApiError("INVALID_POSTER_IMAGE", "邀请海报尺寸不符合要求")
    size = max(80, round(width * qr_size))
    x = round(width * qr_x)
    y = round(height * qr_y)
    if x < 0 or y < 0 or x + size > width or y + size > height:
        raise ApiError("INVALID_POSTER_TEMPLATE", "小程序码位置超出邀请海报")

    padding = max(10, round(width * 0.012))
    font_size = max(18, round(width * 0.023))
    font = ImageFont.load_default(size=font_size)
    draw = ImageDraw.Draw(poster)
    text = str(invite_code or "").strip().upper()
    text_box = draw.textbbox((0, 0), text, font=font)
    text_height = max(0, text_box[3] - text_box[1])
    footer_height = text_height + padding if text and y + size + text_height + padding * 2 <= height else 0
    # Nearest-neighbour keeps the machine-readable code edges crisp after resizing.
    mini_code = mini_code.resize((size, size), Image.Resampling.NEAREST)
    # The official API is requested with is_hyaline=true. This fallback also
    # removes near-white pixels when older provider responses still contain a
    # solid white canvas, so the poster artwork remains visible around the code.
    transparent_pixels = []
    for red, green, blue, alpha in mini_code.get_flattened_data():
        lightest_channel = min(red, green, blue)
        if lightest_channel >= 248:
            alpha = 0
        elif lightest_channel >= 232:
            alpha = min(alpha, round(alpha * (248 - lightest_channel) / 16))
        transparent_pixels.append((red, green, blue, alpha))
    mini_code.putdata(transparent_pixels)
    poster.paste(mini_code, (x, y), mini_code)
    if footer_height:
        draw.text(
            (x + size / 2, y + size + padding),
            text,
            fill=code_color,
            font=font,
            anchor="ma",
        )

    output = io.BytesIO()
    poster.save(output, format="JPEG", quality=94, optimize=True, progressive=True)
    return output.getvalue(), width, height


def generate_wechat_mini_code(scene: str, page: str, env_version: str = "release") -> bytes:
    if env_version not in {"release", "trial", "develop"}:
        raise ApiError("INVALID_MINI_VERSION", "小程序版本不正确")
    app_id = os.environ.get("WX_APPID", "")
    app_secret = os.environ.get("WX_APPSECRET", "")
    if not app_id or not app_secret:
        raise MiniCodeProviderError("WECHAT_LOGIN_NOT_CONFIGURED", "微信服务尚未配置")
    token_query = urlencode({"grant_type": "client_credential", "appid": app_id, "secret": app_secret})
    with urlopen(f"https://api.weixin.qq.com/cgi-bin/token?{token_query}", timeout=8) as response:
        token_result = json.loads(response.read().decode("utf-8"))
    if token_result.get("errcode") or not token_result.get("access_token"):
        raise MiniCodeProviderError(
            str(token_result.get("errcode", "MISSING_ACCESS_TOKEN"))[:40],
            re.sub(r"[\r\n]+", " ", str(token_result.get("errmsg", "微信令牌获取失败")))[:160],
        )
    request = Request(
        f"https://api.weixin.qq.com/wxa/getwxacodeunlimit?access_token={token_result['access_token']}",
        data=json.dumps({"scene": scene, "page": page, "check_path": False, "is_hyaline": True, "env_version": env_version}).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urlopen(request, timeout=12) as response:
        image_bytes = response.read()
        content_type = response.headers.get_content_type().lower()
    if not content_type.startswith("image/"):
        try:
            result = json.loads(image_bytes.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise MiniCodeProviderError("INVALID_PROVIDER_RESPONSE", "微信未返回有效小程序码") from exc
        raise MiniCodeProviderError(
            str(result.get("errcode", "UNKNOWN"))[:40],
            re.sub(r"[\r\n]+", " ", str(result.get("errmsg", "小程序码生成失败")))[:160],
        )
    if not mini_code_mime_type(image_bytes):
        raise MiniCodeProviderError("INVALID_IMAGE", "微信未返回有效小程序码图片")
    return image_bytes


class AppHandler(BaseHTTPRequestHandler):
    server_version = "KnowledgePointsSystem/0.2"

    def log_message(self, format_string: str, *args) -> None:
        print(f"[{self.log_date_time_string()}] {format_string % args}")

    def send_json(self, payload: dict | list, status: HTTPStatus = HTTPStatus.OK) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        self.wfile.write(body)

    def read_json(self) -> dict:
        length = int(self.headers.get("Content-Length", "0"))
        image_json_paths = ("/api/admin/uploads/images", "/api/profile/avatar")
        limit = MAX_IMAGE_BYTES * 2 if self.path.startswith(image_json_paths) else MAX_JSON_BYTES
        if re.fullmatch(r'/api/admin/videos/\d+/quiz/task', self.path):
            limit = 4 * MAX_JSON_BYTES
        if length > limit:
            raise ApiError("PAYLOAD_TOO_LARGE", "请求内容过大", HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
        if length <= 0:
            return {}
        try:
            return json.loads(self.rfile.read(length).decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise ApiError("INVALID_JSON", "请求内容不是有效JSON") from exc

    def require_staff(self, allowed_roles: set[str] | None = None) -> dict:
        authorization = self.headers.get("Authorization", "")
        if not authorization.startswith("Bearer "):
            raise ApiError("UNAUTHORIZED", "请先登录后台", HTTPStatus.UNAUTHORIZED)
        raw_token = authorization[7:].strip()
        with database() as connection:
            row = connection.execute(
                """SELECT u.id, u.username, u.display_name, u.role, u.store_id, u.status,
                          s.expires_at
                   FROM staff_sessions s
                   JOIN staff_users u ON u.id = s.staff_id
                   WHERE s.token_hash = ?""",
                (token_hash(raw_token),),
            ).fetchone()
            if not row or row["status"] != "ACTIVE" or row["expires_at"] <= utc_now():
                raise ApiError("UNAUTHORIZED", "登录已失效，请重新登录", HTTPStatus.UNAUTHORIZED)
            staff = dict(row)
        if allowed_roles and staff["role"] not in allowed_roles:
            raise ApiError("FORBIDDEN", "当前账号无权执行该操作", HTTPStatus.FORBIDDEN)
        return staff

    def require_user(self) -> dict:
        authorization = self.headers.get("Authorization", "")
        if not authorization.startswith("Bearer "):
            raise ApiError("UNAUTHORIZED", "请先完成微信登录", HTTPStatus.UNAUTHORIZED)
        with database() as connection:
            row = connection.execute(
                """SELECT u.* FROM user_sessions s JOIN users u ON u.id=s.user_id
                   WHERE s.token_hash=? AND s.expires_at>?""",
                (token_hash(authorization[7:].strip()), utc_now()),
            ).fetchone()
        if not row:
            raise ApiError("UNAUTHORIZED", "用户登录已失效", HTTPStatus.UNAUTHORIZED)
        if row["status"] == "DISABLED":
            raise ApiError("USER_DISABLED", "会员账号已停用", HTTPStatus.FORBIDDEN)
        return dict(row)

    def current_user_id(self, body: dict | None = None, parsed=None) -> int:
        authorization = self.headers.get("Authorization", "")
        if authorization.startswith("Bearer "):
            return int(self.require_user()["id"])
        if DEV_ENDPOINTS_ENABLED:
            if parsed is not None:
                raw = parse_qs(parsed.query).get("userId", ["1"])[0]
                return int(raw)
            return int((body or {}).get("userId", 1))
        raise ApiError("UNAUTHORIZED", "请先完成微信登录", HTTPStatus.UNAUTHORIZED)

    @staticmethod
    def write_admin_log(
        connection: sqlite3.Connection,
        staff_id: int,
        action: str,
        target_type: str,
        target_id: str | int,
        details: dict | None = None,
    ) -> None:
        connection.execute(
            """INSERT INTO admin_operation_logs
               (staff_id, action, target_type, target_id, details)
               VALUES (?, ?, ?, ?, ?)""",
            (
                staff_id,
                action,
                target_type,
                str(target_id),
                json.dumps(details or {}, ensure_ascii=False),
            ),
        )

    def handle_api(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        method = self.command
        if method == "POST" and path == "/api/admin/uploads/videos":
            self.admin_upload_video(parsed)
            return
        body = self.read_json() if method in {"POST", "PUT", "PATCH"} else {}

        if method == 'GET' and path == '/api/admin/uploads/video-capabilities':
            self.require_staff({'ADMIN'})
            self.send_json({'directUpload': oss_media.direct_enabled()})
            return
        if method == 'GET' and path == '/api/admin/uploads/oss/link':
            self.require_staff({'ADMIN'})
            name = parse_qs(parsed.query).get('filename', [''])[0]
            with database() as connection:
                self.send_json({'url': oss_media.object_url(connection, name)})
            return
        if method == 'POST' and path in ('/api/admin/uploads/oss/init', '/api/admin/uploads/oss/complete'):
            self.admin_oss_upload(path, body)
            return

        match = re.fullmatch(r"/api/videos/(\d+)", path)
        if method == "GET" and match:
            user_id = self.current_user_id(parsed=parsed)
            with database() as connection:
                row = connection.execute("SELECT * FROM videos WHERE id=? AND status='PUBLISHED' AND deleted_at IS NULL", (int(match[1]),)).fetchone()
                if not row:
                    raise ApiError("VIDEO_UNAVAILABLE", "视频不存在或已下架", HTTPStatus.NOT_FOUND)
                video = enrich_video(connection, row, user_id)
                # Opening a shared video must not wait for the full catalogue,
                # gifts, orders and invitation records in /api/snapshot.
                video['playerContext'] = {
                    'userId': user_id,
                    'speedEnabled': bool(config_int(connection, 'watch_speed_enabled', 0)),
                    'brandName': config_text(connection, 'mini_brand_name', '未病先防吸氢氧'),
                }
                self.send_json(video)
            return
        match = re.fullmatch(r"/api/videos/(\d+)/quiz", path)
        if match and method in {'GET', 'POST'}:
            self.user_video_quiz(int(match[1]), body if method == 'POST' else None, parsed)
            return
        if method == "POST" and path == "/api/watch/position":
            self.save_watch_position(body)
            return
        if method == "GET" and path == "/api/health":
            self.send_json({"status": "ok", "database": str(DB_PATH.name)})
            return
        if method == "GET" and path == "/api/snapshot":
            user_id = self.current_user_id(parsed=parsed)
            requested_store = parse_qs(parsed.query).get("storeId", [""])[0]
            try:
                store_id = int(requested_store) if requested_store else None
            except ValueError as exc:
                raise ApiError("INVALID_STORE", "门店编号不正确") from exc
            self.send_json(snapshot(user_id, store_id))
            return
        if method == "GET" and path == "/api/invitations/mini-code":
            self.user_invitation_mini_code()
            return
        if method == "GET" and path == "/api/invitations/poster":
            self.user_invitation_poster(parsed)
            return
        match = re.fullmatch(r"/api/pickups/(\d+)/mini-code", path)
        if method == "GET" and match:
            self.pickup_mini_code(int(match.group(1)), parsed)
            return
        if method == "POST" and path == "/api/watch/attention/confirm":
            self.confirm_watch_attention(body)
            return
        if method == "GET" and path == "/api/posters/templates":
            self.list_active_poster_templates()
            return
        if method == "POST" and path == "/api/auth/dev-login":
            if not DEV_ENDPOINTS_ENABLED:
                raise ApiError("NOT_FOUND", "接口不存在", HTTPStatus.NOT_FOUND)
            self.user_dev_login(body)
            return
        if method == "POST" and path == "/api/auth/wechat-login":
            self.user_wechat_login(body)
            return
        if method == "PATCH" and path == "/api/profile":
            self.update_user_profile(body)
            return
        if method == "POST" and path == "/api/profile/avatar":
            self.upload_user_avatar(body)
            return
        if method == "POST" and path == "/api/profile/phone":
            self.update_user_phone(body)
            return
        if method == "POST" and path == "/api/account/deactivate":
            self.deactivate_account(body)
            return
        if method == "POST" and path == "/api/account/logout":
            self.logout_user_account()
            return
        if method == "POST" and path == "/api/dev/reset":
            if not DEV_ENDPOINTS_ENABLED:
                raise ApiError("NOT_FOUND", "接口不存在", HTTPStatus.NOT_FOUND)
            initialize_database(reset=True)
            self.send_json({"ok": True, "message": "演示数据已重置"})
            return
        if method == "POST" and path == "/api/admin/login":
            self.admin_login(body)
            return
        if method == "POST" and path == "/api/admin/logout":
            self.admin_logout()
            return
        if method == "GET" and path == "/api/admin/me":
            self.send_json({"staff": self.require_staff()})
            return
        if method == "GET" and path == "/api/admin/videos":
            self.admin_list_videos()
            return
        if method == "GET" and path == "/api/admin/video-collections":
            self.admin_list_video_collections()
            return
        if method == "PATCH" and path == "/api/admin/video-collections/order":
            self.admin_sort_video_collections(body)
            return
        match = re.fullmatch(r"/api/admin/video-collections/(\d+)", path)
        if match and method in {"PATCH", "DELETE"}:
            self.admin_change_video_collection(int(match.group(1)), body, method == "DELETE")
            return
        if method == "POST" and path == "/api/admin/video-collections":
            self.admin_create_video_collection(body)
            return
        if method == "POST" and path == "/api/admin/videos":
            self.admin_create_video(body)
            return
        if method == 'POST' and path == '/api/admin/quiz/toolkit':
            self.require_staff({'ADMIN'})
            package = quiz_workflow.toolkit_package(ROOT / 'tools/video-quiz-agent')
            self.send_json(dict(filename=f'video-quiz-{quiz_workflow.TOOLKIT_VERSION}.zip',
                                contentBase64=base64.b64encode(package).decode('ascii')))
            return
        match = re.fullmatch(r"/api/admin/videos/(\d+)/quiz/(task|import-preview|import)", path)
        if method == 'POST' and match:
            self.admin_quiz_workflow(int(match[1]), match[2], body)
            return
        match = re.fullmatch(r"/api/admin/videos/(\d+)/quiz", path)
        if match and method in {"GET", "PUT"}:
            self.admin_video_quiz(int(match.group(1)), body if method == "PUT" else None)
            return
        match = re.fullmatch(r"/api/admin/videos/(\d+)/auto-subtitles", path)
        if method == "POST" and match:
            self.admin_retry_subtitles(int(match.group(1)))
            return
        match = re.fullmatch(r"/api/admin/videos/(\d+)", path)
        if method == 'GET' and match:
            self.require_staff({'ADMIN'})
            with database() as connection:
                row = connection.execute('SELECT * FROM videos WHERE id=? AND deleted_at IS NULL', (int(match.group(1)),)).fetchone()
                if row is None:
                    raise ApiError('VIDEO_NOT_FOUND', '视频不存在', HTTPStatus.NOT_FOUND)
                result = enrich_video(connection, row)
                job = connection.execute('SELECT state,error_code FROM subtitle_jobs WHERE video_id=?', (row['id'],)).fetchone()
                result['autoSubtitle'] = dict(job) if job else {'state': 'NONE', 'error_code': ''}
            self.send_json(result)
            return
        if method == "PATCH" and match:
            self.admin_update_video(int(match.group(1)), body)
            return
        if method == "DELETE" and match:
            self.admin_delete_video(int(match.group(1)))
            return
        if method == "GET" and path == "/api/admin/users":
            self.admin_list_users()
            return
        match = re.fullmatch(r"/api/admin/users/(\d+)", path)
        if method == "GET" and match:
            self.admin_get_user(int(match.group(1)))
            return
        if method == "PATCH" and match:
            self.admin_update_user(int(match.group(1)), body)
            return
        if method == "GET" and path == "/api/admin/watch-details":
            self.admin_watch_details(parsed)
            return
        if method == "GET" and path == "/api/admin/point-transactions":
            self.admin_list_point_transactions(parsed)
            return
        if method == "POST" and path == "/api/admin/coins/adjust":
            self.admin_adjust_coins(body)
            return
        if method == "POST" and path == "/api/admin/points/adjust":
            self.admin_adjust_points(body)
            return
        if method == "GET" and path == "/api/admin/gifts":
            self.admin_list_gifts()
            return
        if path == "/api/admin/gifts/order" and method in {"GET", "PATCH"}:
            self.admin_gift_order(body if method == "PATCH" else None)
            return
        if method == "GET" and path == "/api/admin/stores":
            self.admin_list_stores()
            return
        if method == 'GET' and path == '/api/staff/profile':
            user = self.require_user()
            with database() as connection:
                staff = connection.execute("SELECT role,store_id FROM staff_users WHERE wechat_openid=? AND status='ACTIVE'", (user['wechat_openid'],)).fetchone()
                can_verify = bool(staff and (staff['role']=='ADMIN' or (staff['store_id'] and connection.execute("SELECT 1 FROM stores WHERE id=? AND status='ACTIVE' AND deleted_at IS NULL", (staff['store_id'],)).fetchone())))
            self.send_json({'canVerify':can_verify})
            return
        if method == 'PATCH' and path == '/api/staff/account':
            self.update_own_staff_account(body)
            return
        if method == 'POST' and path == '/api/staff/wechat-login':
            self.staff_wechat_login()
            return
        if method == 'POST' and path == '/api/staff/pickups/preview':
            self.staff_pickup_preview(body)
            return
        if method == "POST" and path == "/api/admin/stores":
            self.admin_create_store(body)
            return
        match = re.fullmatch(r"/api/admin/stores/(\d+)", path)
        if method == 'DELETE' and match:
            self.admin_delete_catalog('STORE', int(match.group(1)))
            return
        if method == "PATCH" and match:
            self.admin_update_store(int(match.group(1)), body)
            return
        if method == "POST" and path == "/api/admin/gifts":
            self.admin_create_gift(body)
            return
        if method == "POST" and path == "/api/admin/uploads/images":
            self.admin_upload_image(body)
            return
        if method == "GET" and path == "/api/admin/poster-templates":
            self.admin_list_poster_templates()
            return
        if method == "POST" and path == "/api/admin/poster-templates":
            self.admin_create_poster_template(body)
            return
        match = re.fullmatch(r"/api/admin/poster-templates/(\d+)", path)
        if method == "PATCH" and match:
            self.admin_update_poster_template(int(match.group(1)), body)
            return
        if method == "DELETE" and match:
            self.admin_delete_poster_template(int(match.group(1)))
            return
        match = re.fullmatch(r"/api/admin/gifts/(\d+)", path)
        if method == 'DELETE' and match:
            self.admin_delete_catalog('GIFT', int(match.group(1)))
            return
        if method == "PATCH" and match:
            self.admin_update_gift(int(match.group(1)), body)
            return
        match = re.fullmatch(r"/api/admin/inventory/(\d+)/(\d+)", path)
        if method == "PATCH" and match:
            self.admin_update_inventory(int(match.group(1)), int(match.group(2)), body)
            return
        if method == "GET" and path == "/api/admin/pickups":
            self.admin_list_pickups()
            return
        if method == 'POST' and path == '/api/admin/pickups/batch':
            self.admin_batch_pickups(body)
            return
        if method == "GET" and path == "/api/admin/invitations":
            self.admin_list_invitations()
            return
        if method == "GET" and path == "/api/admin/dashboard":
            self.admin_dashboard()
            return
        if method == "GET" and path == "/api/admin/configs":
            self.admin_list_configs()
            return
        if method == "PATCH" and path == "/api/admin/configs":
            self.admin_update_configs(body)
            return
        if method == "GET" and path == "/api/admin/logs":
            self.admin_list_logs()
            return
        if method == "GET" and path == "/api/admin/staff":
            self.admin_list_staff()
            return
        if method == "POST" and path == "/api/admin/staff":
            self.admin_create_staff(body)
            return
        match = re.fullmatch(r"/api/admin/staff/(\d+)", path)
        if method == "PATCH" and match:
            self.admin_update_staff(int(match.group(1)), body)
            return
        if method == "POST" and path == "/api/watch/sessions":
            self.create_watch_session(body)
            return
        if method == "POST" and path == "/api/watch/heartbeat":
            self.submit_watch_heartbeat(body)
            return
        if method == "POST" and path == "/api/dev/watch-step":
            if not DEV_ENDPOINTS_ENABLED:
                raise ApiError("NOT_FOUND", "接口不存在", HTTPStatus.NOT_FOUND)
            self.dev_watch_step(body)
            return
        if method == "POST" and path == "/api/pickups":
            self.create_pickup(body)
            return
        match = re.fullmatch(r"/api/pickups/(\d+)/cancel", path)
        if method == "POST" and match:
            self.cancel_pickup(int(match.group(1)), body)
            return
        match = re.fullmatch(r"/api/staff/pickups/(\d+)/(contacted|verify|reject)", path)
        if method == "POST" and match:
            self.staff_pickup_action(int(match.group(1)), match.group(2), body, self.require_staff())
            return
        if method == "POST" and path == "/api/invitations/create-invitee":
            self.create_invitee(body)
            return
        if method == "POST" and path == "/api/invitations/bind":
            self.bind_invitation(body)
            return
        raise ApiError("NOT_FOUND", "接口不存在", HTTPStatus.NOT_FOUND)

    def client_ip(self) -> str:
        """The caller's IP. X-Forwarded-For is trusted only from a private peer
        (Nginx on the host or the Docker bridge); its last entry is the one
        Nginx appended, earlier entries are client-supplied and ignored."""
        peer = self.client_address[0] if self.client_address else ""
        try:
            trusted = ipaddress.ip_address(peer).is_private
        except ValueError:
            trusted = False
        forwarded = self.headers.get("X-Forwarded-For", "") if trusted else ""
        candidate = forwarded.split(",")[-1].strip() if forwarded else ""
        try:
            return str(ipaddress.ip_address(candidate)) if candidate else peer
        except ValueError:
            return peer

    def admin_login(self, body: dict) -> None:
        username = str(body.get("username", "")).strip()
        password = str(body.get("password", ""))
        ip = self.client_ip()
        wait = LOGIN_GUARD.retry_after(username, ip)
        if wait:
            raise ApiError(
                "LOGIN_LOCKED",
                f"登录失败次数过多，请 {math.ceil(wait / 60)} 分钟后再试",
                HTTPStatus.TOO_MANY_REQUESTS,
            )
        with database() as connection:
            staff = connection.execute(
                """SELECT u.*, s.name AS store_name
                   FROM staff_users u LEFT JOIN stores s ON s.id=u.store_id
                   WHERE u.username = ? AND u.status = 'ACTIVE'""",
                (username,),
            ).fetchone()
            # Hash even for unknown accounts so response time does not reveal which names exist.
            supplied_hash = password_hash(password, staff["password_salt"] if staff else UNKNOWN_ACCOUNT_SALT)
            if not staff or not hmac.compare_digest(supplied_hash, staff["password_hash"]):
                if LOGIN_GUARD.record_failure(username, ip):
                    print(f"[auth] staff login locked ip={ip} account={username[:40]!r}")
                raise ApiError("LOGIN_FAILED", "账号或密码错误", HTTPStatus.UNAUTHORIZED)
            LOGIN_GUARD.record_success(username, ip)
            token = secrets.token_urlsafe(32)
            expires_at = (datetime.now(timezone.utc) + timedelta(hours=SESSION_HOURS)).isoformat(
                timespec="seconds"
            )
            connection.execute("DELETE FROM staff_sessions WHERE expires_at <= ?", (utc_now(),))
            connection.execute(
                "INSERT INTO staff_sessions (token_hash, staff_id, expires_at) VALUES (?, ?, ?)",
                (token_hash(token), staff["id"], expires_at),
            )
            self.write_admin_log(connection, int(staff["id"]), "LOGIN", "SESSION", "self")
        self.send_json(
            {
                "token": token,
                "expiresAt": expires_at,
                "staff": {
                    "id": staff["id"],
                    "username": staff["username"],
                    "displayName": staff["display_name"],
                    "role": staff["role"],
                    "storeId": staff["store_id"],
                    "storeName": staff["store_name"],
                },
            }
        )

    def issue_user_session(self, user_id: int, extra: dict | None = None) -> None:
        raw_token = secrets.token_urlsafe(32)
        expires_at = (datetime.now(timezone.utc) + timedelta(days=30)).isoformat(timespec="seconds")
        with database() as connection:
            connection.execute("DELETE FROM user_sessions WHERE expires_at<=?", (utc_now(),))
            connection.execute(
                "INSERT INTO user_sessions (token_hash, user_id, expires_at) VALUES (?, ?, ?)",
                (token_hash(raw_token), user_id, expires_at),
            )
            user = dict(connection.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone())
        self.send_json({"token": raw_token, "expiresAt": expires_at, "user": user, **(extra or {})})

    def user_dev_login(self, body: dict) -> None:
        user_id = int(body.get("userId", 1))
        with database() as connection:
            if not connection.execute("SELECT 1 FROM users WHERE id=?", (user_id,)).fetchone():
                raise ApiError("USER_NOT_FOUND", "演示用户不存在", HTTPStatus.NOT_FOUND)
        self.issue_user_session(user_id)

    def user_wechat_login(self, body: dict) -> None:
        code = str(body.get("code", "")).strip()
        app_id = os.environ.get("WX_APPID", "")
        app_secret = os.environ.get("WX_APPSECRET", "")
        if not code or not app_id or not app_secret:
            raise ApiError("WECHAT_LOGIN_NOT_CONFIGURED", "微信登录参数尚未配置", HTTPStatus.SERVICE_UNAVAILABLE)
        query = urlencode({"appid": app_id, "secret": app_secret, "js_code": code, "grant_type": "authorization_code"})
        try:
            with urlopen(f"https://api.weixin.qq.com/sns/jscode2session?{query}", timeout=8) as response:
                result = json.loads(response.read().decode("utf-8"))
        except Exception as exc:
            raise ApiError("WECHAT_LOGIN_FAILED", "微信登录服务暂时不可用", HTTPStatus.BAD_GATEWAY) from exc
        openid = result.get("openid")
        if not openid:
            raise ApiError("WECHAT_LOGIN_FAILED", "微信登录凭证无效", HTTPStatus.UNAUTHORIZED)
        with database() as connection:
            connection.execute("BEGIN IMMEDIATE")
            invitation_code = str(body.get("inviteCode", ""))
            user_id, invitation_bound = find_or_create_wechat_user(connection, openid, invitation_code)
            if not invitation_bound:
                invitation_bound = bool(
                    connection.execute(
                        "SELECT 1 FROM invitations WHERE invitee_user_id=?", (user_id,)
                    ).fetchone()
                )
                if not invitation_bound:
                    invitation_bound = bind_invitation_relation(connection, user_id, invitation_code) is not None
            invitation_reward = maybe_reward_invitation(connection, user_id)
        self.issue_user_session(
            user_id,
            {"invitationBound": invitation_bound, "invitationReward": invitation_reward},
        )

    @staticmethod
    def profile_payload(user: sqlite3.Row | dict) -> dict:
        payload = dict(user)
        payload["profile_completed"] = user_profile_completed(payload)
        return payload

    def update_user_profile(self, body: dict) -> None:
        user = self.require_user()
        has_name = "name" in body
        has_avatar = "avatarUrl" in body or "avatar_url" in body
        if not has_name and not has_avatar:
            raise ApiError("PROFILE_INPUT_REQUIRED", "请先授权头像和昵称")
        name = str(body.get("name", "")).strip() if has_name else str(user["name"] or "").strip()
        avatar_url = str(body.get("avatarUrl", body.get("avatar_url", ""))).strip() if has_avatar else str(user["avatar_url"] or "").strip()
        if has_name and (not name or len(name) > 50):
            raise ApiError("PROFILE_INPUT_INVALID", "昵称不能为空且不能超过50个字")
        if has_avatar and avatar_url and not avatar_url.startswith("https://"):
            raise ApiError("PROFILE_INPUT_INVALID", "头像地址必须使用HTTPS")
        user_id = int(user["id"])
        with database() as connection:
            current = connection.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
            if not current:
                raise ApiError("USER_NOT_FOUND", "用户不存在", HTTPStatus.NOT_FOUND)
            completed_at = utc_now() if user_profile_completed({**dict(current), "name": name, "avatar_url": avatar_url}) else None
            connection.execute(
                "UPDATE users SET name=?, avatar_url=?, profile_completed_at=? WHERE id=?",
                (name, avatar_url, completed_at, user_id),
            )
            reward_completed_profile(connection, user_id)
            updated = connection.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
        self.send_json({"user": self.profile_payload(updated)})

    def upload_user_avatar(self, body: dict) -> None:
        user = self.require_user()
        image_bytes, extension = decode_image_data_url(str(body.get("dataUrl", "")), 2 * 1_048_576)
        UPLOAD_ROOT.mkdir(parents=True, exist_ok=True)
        filename = f"avatar-{int(user['id'])}-{uuid.uuid4().hex}.{extension}"
        (UPLOAD_ROOT / filename).write_bytes(image_bytes)
        avatar_url = f"/media/uploads/{filename}"
        with database() as connection:
            current = connection.execute("SELECT * FROM users WHERE id=?", (int(user["id"]),)).fetchone()
            if not current:
                raise ApiError("USER_NOT_FOUND", "用户不存在", HTTPStatus.NOT_FOUND)
            completed_at = utc_now() if user_profile_completed({**dict(current), "avatar_url": avatar_url}) else None
            connection.execute(
                "UPDATE users SET avatar_url=?, profile_completed_at=? WHERE id=?",
                (avatar_url, completed_at, int(user["id"])),
            )
            reward_completed_profile(connection, int(user["id"]))
            updated = connection.execute("SELECT * FROM users WHERE id=?", (int(user["id"]),)).fetchone()
        self.send_json({"url": avatar_url, "size": len(image_bytes), "user": self.profile_payload(updated)}, HTTPStatus.CREATED)

    def update_user_phone(self, body: dict) -> None:
        user = self.require_user()
        code = str(body.get("code", "")).strip()
        app_id = os.environ.get("WX_APPID", "")
        app_secret = os.environ.get("WX_APPSECRET", "")
        if not code:
            raise ApiError("PHONE_CODE_REQUIRED", "请点击按钮授权手机号")
        if not app_id or not app_secret:
            raise ApiError("WECHAT_LOGIN_NOT_CONFIGURED", "微信服务尚未配置", HTTPStatus.SERVICE_UNAVAILABLE)
        token_query = urlencode({"grant_type": "client_credential", "appid": app_id, "secret": app_secret})
        try:
            with urlopen(f"https://api.weixin.qq.com/cgi-bin/token?{token_query}", timeout=8) as response:
                token_result = json.loads(response.read().decode("utf-8"))
            if token_result.get("errcode") or not token_result.get("access_token"):
                raise MiniCodeProviderError(
                    str(token_result.get("errcode", "MISSING_ACCESS_TOKEN"))[:40],
                    re.sub(r"[\r\n]+", " ", str(token_result.get("errmsg", "微信令牌获取失败")))[:160],
                )
            request = Request(
                f"https://api.weixin.qq.com/wxa/business/getuserphonenumber?access_token={token_result['access_token']}",
                data=json.dumps({"code": code}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urlopen(request, timeout=8) as response:
                result = json.loads(response.read().decode("utf-8"))
            if result.get("errcode"):
                raise MiniCodeProviderError(
                    str(result.get("errcode"))[:40],
                    re.sub(r"[\r\n]+", " ", str(result.get("errmsg", "手机号授权失败")))[:160],
                )
            phone_info = result.get("phone_info") or {}
            mobile = str(phone_info.get("purePhoneNumber") or phone_info.get("phoneNumber") or "").strip()
            if not mobile:
                raise MiniCodeProviderError("MISSING_PHONE", "微信未返回手机号")
        except MiniCodeProviderError as exc:
            print(f"[phone-auth] provider_code={exc.provider_code} provider_message={exc.provider_message}")
            raise ApiError("PHONE_AUTH_FAILED", "手机号授权失败，请稍后重试", HTTPStatus.BAD_GATEWAY) from exc
        except Exception as exc:
            print(f"[phone-auth] provider_code={type(exc).__name__}")
            raise ApiError("PHONE_AUTH_FAILED", "手机号授权服务暂时不可用，请稍后重试", HTTPStatus.BAD_GATEWAY) from exc
        user_id = int(user["id"])
        with database() as connection:
            current = connection.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
            if not current:
                raise ApiError("USER_NOT_FOUND", "用户不存在", HTTPStatus.NOT_FOUND)
            completed_at = utc_now() if user_profile_completed({**dict(current), "mobile": mobile}) else None
            connection.execute(
                "UPDATE users SET mobile=?, profile_completed_at=? WHERE id=?",
                (mobile, completed_at, user_id),
            )
            reward_completed_profile(connection, user_id)
            updated = connection.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
        self.send_json({"mobile": mobile, "user": self.profile_payload(updated)})

    def user_invitation_mini_code(self) -> None:
        user = self.require_user()
        invite_code = str(user["invite_code"]).strip().upper()
        trace_id = uuid.uuid4().hex[:12].upper()
        try:
            image_bytes = generate_wechat_mini_code(f"i={invite_code}", "pages/home/home")
        except MiniCodeProviderError as exc:
            print(
                f"[mini-code] trace={trace_id} provider_code={exc.provider_code} "
                f"provider_message={exc.provider_message}"
            )
            raise ApiError(
                "MINI_CODE_FAILED",
                f"小程序码暂时生成失败，请稍后重试（记录号 {trace_id}）",
                HTTPStatus.BAD_GATEWAY,
            ) from exc
        except Exception as exc:
            print(f"[mini-code] trace={trace_id} provider_code={type(exc).__name__}")
            raise ApiError(
                "MINI_CODE_FAILED",
                f"小程序码暂时生成失败，请稍后重试（记录号 {trace_id}）",
                HTTPStatus.BAD_GATEWAY,
            ) from exc
        self.send_json({"inviteCode": invite_code, "imageData": image_data_uri(image_bytes)})

    def user_invitation_poster(self, parsed) -> None:
        user = self.require_user()
        invite_code = str(user["invite_code"]).strip().upper()
        raw_template_id = parse_qs(parsed.query).get("templateId", [""])[0]
        try:
            template_id = int(raw_template_id) if raw_template_id else 0
        except ValueError as exc:
            raise ApiError("INVALID_POSTER_TEMPLATE", "邀请海报模板编号不正确") from exc
        with database() as connection:
            if template_id:
                template = connection.execute(
                    "SELECT * FROM poster_templates WHERE id=? AND status='ACTIVE'",
                    (template_id,),
                ).fetchone()
            else:
                template = connection.execute(
                    "SELECT * FROM poster_templates WHERE status='ACTIVE' ORDER BY sort_order, id LIMIT 1"
                ).fetchone()
        if not template:
            raise ApiError("POSTER_TEMPLATE_NOT_FOUND", "邀请海报暂未配置", HTTPStatus.NOT_FOUND)

        trace_id = uuid.uuid4().hex[:12].upper()
        try:
            template_bytes = load_poster_template_bytes(str(template["image_url"]))
            mini_code_bytes = generate_wechat_mini_code(f"i={invite_code}", "pages/home/home", parse_qs(parsed.query).get("envVersion", ["release"])[0])
            poster_bytes, width, height = compose_invitation_poster(
                template_bytes,
                mini_code_bytes,
                invite_code,
                float(template["qr_x"]),
                float(template["qr_y"]),
                float(template["qr_size"]),
                str(template["code_color"]),
            )
        except MiniCodeProviderError as exc:
            print(
                f"[poster] trace={trace_id} provider_code={exc.provider_code} "
                f"provider_message={exc.provider_message}"
            )
            raise ApiError(
                "POSTER_GENERATION_FAILED",
                f"邀请海报暂时生成失败，请稍后重试（记录号 {trace_id}）",
                HTTPStatus.BAD_GATEWAY,
            ) from exc
        except ApiError:
            raise
        except Exception as exc:
            print(f"[poster] trace={trace_id} provider_code={type(exc).__name__}")
            raise ApiError(
                "POSTER_GENERATION_FAILED",
                f"邀请海报暂时生成失败，请稍后重试（记录号 {trace_id}）",
                HTTPStatus.BAD_GATEWAY,
            ) from exc
        self.send_json({
            "inviteCode": invite_code,
            "templateId": int(template["id"]),
            "width": width,
            "height": height,
            "mimeType": "image/jpeg",
            "imageData": image_data_uri(poster_bytes),
        })

    def bind_invitation(self, body: dict) -> None:
        user = self.require_user()
        invite_code = str(body.get("inviteCode", "")).strip().upper()
        if not re.fullmatch(r"[A-Z0-9]{8}", invite_code):
            raise ApiError("INVALID_INVITE_CODE", "请输入8位邀请码")
        user_id = int(user["id"])
        with database() as connection:
            connection.execute("BEGIN IMMEDIATE")
            inviter = bind_invitation_relation(connection, user_id, invite_code, strict=True)
            invitation_reward = maybe_reward_invitation(connection, user_id)
        self.send_json(
            {
                "bound": True,
                "inviterName": inviter["name"],
                "status": "REWARDED" if invitation_reward else "BOUND",
                "invitationReward": invitation_reward,
            },
            HTTPStatus.CREATED,
        )

    def pickup_mini_code(self, pickup_id: int, parsed) -> None:
        user = self.require_user()
        with database() as connection:
            pickup = connection.execute(
                """SELECT p.id, p.voucher_code, p.status, p.expires_at, g.name AS gift_name,
                          s.name AS store_name
                   FROM pickup_requests p JOIN gifts g ON g.id=p.gift_id
                   JOIN stores s ON s.id=p.store_id
                   WHERE p.id=? AND p.user_id=?""",
                (pickup_id, int(user["id"])),
            ).fetchone()
        if not pickup:
            raise ApiError("PICKUP_NOT_FOUND", "领取申请不存在", HTTPStatus.NOT_FOUND)
        if pickup["status"] not in {"WAIT_CONTACT", "WAIT_ARRIVAL"}:
            raise ApiError("PICKUP_STATE_CONFLICT", "当前状态不能生成核销二维码", HTTPStatus.CONFLICT)
        trace_id = uuid.uuid4().hex[:12].upper()
        try:
            image_bytes = generate_wechat_mini_code(
                f"p{int(pickup['id'])}v{str(pickup['voucher_code']).upper()}",
                "pages/verifier/verifier",
                parse_qs(parsed.query).get("envVersion", ["release"])[0],
            )
        except MiniCodeProviderError as exc:
            print(
                f"[pickup-mini-code] trace={trace_id} provider_code={exc.provider_code} "
                f"provider_message={exc.provider_message}"
            )
            raise ApiError(
                "MINI_CODE_FAILED",
                f"核销二维码暂时生成失败，请稍后重试（记录号 {trace_id}）",
                HTTPStatus.BAD_GATEWAY,
            ) from exc
        except Exception as exc:
            print(f"[pickup-mini-code] trace={trace_id} provider_code={type(exc).__name__}")
            raise ApiError(
                "MINI_CODE_FAILED",
                f"核销二维码暂时生成失败，请稍后重试（记录号 {trace_id}）",
                HTTPStatus.BAD_GATEWAY,
            ) from exc
        self.send_json({
            "pickupId": int(pickup["id"]),
            "status": pickup["status"],
            "expiresAt": pickup["expires_at"],
            "imageData": image_data_uri(image_bytes),
        })

    def deactivate_account(self, body: dict) -> None:
        user = self.require_user()
        if body.get("confirm") is not True:
            raise ApiError("CONFIRMATION_REQUIRED", "请确认后再注销账号")
        user_id = int(user["id"])
        with database() as connection:
            pending = connection.execute(
                "SELECT COUNT(*) FROM pickup_requests WHERE user_id=? AND status IN ('WAIT_CONTACT','WAIT_ARRIVAL')",
                (user_id,),
            ).fetchone()[0]
            if pending:
                raise ApiError("PICKUP_PENDING", "请先取消未完成的领取申请", HTTPStatus.CONFLICT)
            connection.execute("BEGIN IMMEDIATE")
            connection.execute("DELETE FROM user_sessions WHERE user_id=?", (user_id,))
            connection.execute(
                "UPDATE pickup_requests SET contact_name='已注销用户', contact_mobile='' WHERE user_id=?",
                (user_id,),
            )
            connection.execute(
                """UPDATE users SET wechat_openid=NULL, name='已注销用户', mobile='', tags='', notes='', status='DISABLED'
                   WHERE id=?""",
                (user_id,),
            )
        self.send_json({"ok": True})

    def logout_user_account(self) -> None:
        self.require_user()
        raw_token = self.headers.get("Authorization", "")[7:].strip()
        with database() as connection:
            connection.execute("DELETE FROM user_sessions WHERE token_hash=?", (token_hash(raw_token),))
        self.send_json({"ok": True})

    def admin_logout(self) -> None:
        staff = self.require_staff()
        raw_token = self.headers.get("Authorization", "")[7:].strip()
        with database() as connection:
            connection.execute("DELETE FROM staff_sessions WHERE token_hash = ?", (token_hash(raw_token),))
            self.write_admin_log(connection, int(staff["id"]), "LOGOUT", "SESSION", "self")
        self.send_json({"ok": True})

    def admin_list_videos(self) -> None:
        self.require_staff({"ADMIN"})
        with database() as connection:
            rows = [dict(row) for row in connection.execute(
                """SELECT v.*, c.name AS collection_name, q.questions_json AS _quiz_questions
                   FROM videos v LEFT JOIN video_collections c ON c.id=v.collection_id
                   LEFT JOIN video_quizzes q ON q.video_id=v.id
                   WHERE v.deleted_at IS NULL
                   ORDER BY COALESCE(c.sort_order, 9999), v.id DESC"""
            )]
            collections = [dict(row) for row in connection.execute(
                "SELECT * FROM video_collections WHERE status='ACTIVE' ORDER BY sort_order, id"
            )]
        with database() as connection:
            for row in rows:
                row['quizQuestionCount'] = len(json.loads(row.pop('_quiz_questions') or '[]'))
            rows = [enrich_video(connection, row, include_subtitles=False) for row in rows]
            for row in rows:
                job = connection.execute('SELECT state,error_code FROM subtitle_jobs WHERE video_id=?', (row['id'],)).fetchone()
                row['autoSubtitle'] = dict(job) if job else {'state': 'NONE', 'error_code': ''}
        with database() as connection:
            defaults = {"interval": config_int(connection, "watch_reward_interval_seconds", 30), "points": config_int(connection, "watch_reward_points", 1)}
        self.send_json({"items": rows, "collections": collections, "rewardDefaults": defaults})

    def admin_list_video_collections(self) -> None:
        self.require_staff({"ADMIN"})
        with database() as connection:
            rows = [dict(row) for row in connection.execute(
                "SELECT * FROM video_collections ORDER BY sort_order, id"
            )]
        self.send_json({"items": rows})

    def admin_change_video_collection(self, collection_id: int, body: dict, deleting: bool) -> None:
        staff = self.require_staff({"ADMIN"})
        name = str(body.get("name", "")).strip()
        if not deleting and (not name or len(name) > 80 or name in {"全部", "未分组"}):
            raise ApiError("INVALID_COLLECTION", "请填写1至80字的合集名称，不能使用全部或未分组")
        with database() as connection:
            connection.execute("BEGIN IMMEDIATE")
            old = connection.execute("SELECT * FROM video_collections WHERE id=?", (collection_id,)).fetchone()
            if old is None:
                raise ApiError("COLLECTION_NOT_FOUND", "合集不存在或已删除", HTTPStatus.NOT_FOUND)
            if deleting:
                moved = connection.execute("UPDATE videos SET collection_id=NULL, category='未分组' WHERE collection_id=?", (collection_id,)).rowcount
                connection.execute("DELETE FROM video_collections WHERE id=?", (collection_id,))
                detail = {"name": old["name"], "movedVideos": moved}
            else:
                try:
                    connection.execute("UPDATE video_collections SET name=? WHERE id=?", (name, collection_id))
                except sqlite3.IntegrityError as exc:
                    raise ApiError("COLLECTION_EXISTS", "合集名称已存在") from exc
                connection.execute("UPDATE videos SET category=? WHERE collection_id=? AND category=?", (name, collection_id, old["name"]))
                detail = {"name": name, "previousName": old["name"]}
            self.write_admin_log(connection, int(staff["id"]), "DELETE" if deleting else "UPDATE", "VIDEO_COLLECTION", collection_id, detail)
        self.send_json({"id": collection_id, **detail})

    def admin_sort_video_collections(self, body: dict) -> None:
        staff = self.require_staff({"ADMIN"})
        ids = body.get("ids")
        if not isinstance(ids, list) or any(type(item) is not int for item in ids) or len(set(ids)) != len(ids):
            raise ApiError("INVALID_COLLECTION_ORDER", "请提交完整且不重复的合集顺序")
        with database() as connection:
            connection.execute("BEGIN IMMEDIATE")
            current = [row[0] for row in connection.execute("SELECT id FROM video_collections WHERE status='ACTIVE'")]
            if set(ids) != set(current):
                raise ApiError("COLLECTION_ORDER_CHANGED", "合集已变化，请刷新后重新排序", HTTPStatus.CONFLICT)
            connection.executemany("UPDATE video_collections SET sort_order=? WHERE id=?", [(index, item) for index, item in enumerate(ids)])
            self.write_admin_log(connection, int(staff["id"]), "SORT", "VIDEO_COLLECTION", 0, {"ids": ids})
        self.send_json({"ids": ids})

    def admin_create_video_collection(self, body: dict) -> None:
        staff = self.require_staff({"ADMIN"})
        name = str(body.get("name", "")).strip()
        if not name or len(name) > 80 or name in {"全部", "未分组"}:
            raise ApiError("INVALID_COLLECTION", "合集名称不能为空且不能超过80个字")
        with database() as connection:
            try:
                cursor = connection.execute("INSERT INTO video_collections (name, sort_order) VALUES (?, (SELECT COALESCE(MAX(sort_order), -1)+1 FROM video_collections))", (name,))
            except sqlite3.IntegrityError as exc:
                raise ApiError("COLLECTION_EXISTS", "合集名称已存在") from exc
            collection_id = int(cursor.lastrowid)
            self.write_admin_log(connection, int(staff["id"]), "CREATE", "VIDEO_COLLECTION", collection_id, {"name": name})
            created = dict(connection.execute("SELECT * FROM video_collections WHERE id=?", (collection_id,)).fetchone())
        self.send_json(created, HTTPStatus.CREATED)

    @staticmethod
    def normalize_video_input(body: dict, existing: sqlite3.Row | None = None) -> dict:
        def value(api_key: str, db_key: str | None = None, default=None):
            if api_key in body:
                return body[api_key]
            if db_key and db_key in body:
                return body[db_key]
            return existing[db_key or api_key] if existing is not None else default

        with database() as defaults_connection:
            default_interval = config_int(defaults_connection, "watch_reward_interval_seconds", 30)
            default_points = config_int(defaults_connection, "watch_reward_points", 1)
        item = {
            "title": str(value("title", default="")).strip(),
            "summary": str(value("summary", default="")).strip(),
            "cover_url": str(value("coverUrl", "cover_url", "")).strip(),
            "media_url": str(value("mediaUrl", "media_url", "")).strip(),
            "category": str(value("category", default="氢氧知识")).strip(),
            "collection_id": value("collectionId", "collection_id", None),
            "duration_seconds": int(value("durationSeconds", "duration_seconds", 0)),
            "reward_interval_seconds": int(
                value("rewardIntervalSeconds", "reward_interval_seconds", default_interval)
            ),
            "reward_points": int(value("rewardPoints", "reward_points", default_points)),
            "status": str(value("status", default="DRAFT")).upper(),
        }
        if not item["title"] or not item["summary"] or not item["media_url"] or not item["category"]:
            raise ApiError("INVALID_VIDEO_INPUT", "标题、简介、分类和视频文件不能为空")
        media_url_changed = existing is None or "mediaUrl" in body or "media_url" in body
        cover_url_changed = existing is None or "coverUrl" in body or "cover_url" in body
        if media_url_changed and not item["media_url"].startswith(("/media/uploads/", "/media/", "https://")):
            raise ApiError("INVALID_VIDEO_INPUT", "视频文件地址不受支持")
        if cover_url_changed and item["cover_url"] and not item["cover_url"].startswith(("/media/uploads/", "/media/", "https://")):
            raise ApiError("INVALID_VIDEO_INPUT", "封面文件地址不受支持")
        if item["duration_seconds"] <= 0 or item["reward_interval_seconds"] < 30:
            raise ApiError("INVALID_VIDEO_INPUT", "视频时长必须大于0，积分周期不能少于30秒")
        if item["reward_points"] <= 0 or item["status"] not in {"DRAFT", "PUBLISHED", "OFFLINE"}:
            raise ApiError("INVALID_VIDEO_INPUT", "积分或状态设置不正确")
        if item["collection_id"] not in (None, ""):
            item["collection_id"] = int(item["collection_id"])
        else:
            item["collection_id"] = None
        cues = value("subtitleCues", "subtitle_cues", [])
        if existing is not None and item['media_url'] != existing['media_url'] and not any(k in body for k in ('subtitleCues', 'subtitle_cues')):
            cues = []
        if isinstance(cues, str):
            try: cues = json.loads(cues)
            except ValueError: raise ApiError("INVALID_SUBTITLES", "字幕格式无效")
        if not isinstance(cues, list) or len(cues) > 10000:
            raise ApiError("INVALID_SUBTITLES", "字幕条目过多或格式无效")
        previous = -1
        for cue in cues:
            if not isinstance(cue, dict) or not isinstance(cue.get("text"), str) or not 0 < len(cue["text"]) <= 500:
                raise ApiError("INVALID_SUBTITLES", "字幕文本无效")
            start, end = cue.get("start"), cue.get("end")
            if not isinstance(start, (int,float)) or not isinstance(end, (int,float)) or not math.isfinite(start) or not math.isfinite(end) or not 0 <= start < end <= item["duration_seconds"] + 1 or start < previous:
                raise ApiError("INVALID_SUBTITLES", "字幕时间轴无效")
            previous = start
        item["subtitle_cues"] = json.dumps(cues, ensure_ascii=False)
        return item

    def admin_create_video(self, body: dict) -> None:
        staff = self.require_staff({"ADMIN"})
        item = self.normalize_video_input(body)
        with database() as connection:
            cursor = connection.execute(
                """INSERT INTO videos
                   (title, summary, cover_url, media_url, category, duration_seconds,
                    reward_interval_seconds, reward_points, status, collection_id, subtitle_cues)
                   VALUES (:title, :summary, :cover_url, :media_url, :category, :duration_seconds,
                           :reward_interval_seconds, :reward_points, :status, :collection_id, :subtitle_cues)""",
                item,
            )
            video_id = int(cursor.lastrowid)
            auto_subtitles.enqueue(connection, video_id, item['media_url'], json.loads(item['subtitle_cues']))
            self.write_admin_log(connection, int(staff["id"]), "CREATE", "VIDEO", video_id, item)
            created = dict(connection.execute("SELECT * FROM videos WHERE id = ?", (video_id,)).fetchone())
        self.send_json(created, HTTPStatus.CREATED)

    def admin_update_video(self, video_id: int, body: dict) -> None:
        staff = self.require_staff({"ADMIN"})
        with database() as connection:
            connection.execute('BEGIN IMMEDIATE')
            existing = connection.execute(
                "SELECT * FROM videos WHERE id = ? AND deleted_at IS NULL", (video_id,)
            ).fetchone()
            if not existing:
                raise ApiError("VIDEO_NOT_FOUND", "视频不存在", HTTPStatus.NOT_FOUND)
            item = self.normalize_video_input(body, existing)
            if item["duration_seconds"] != existing["duration_seconds"] and connection.execute("SELECT 1 FROM watch_progress WHERE video_id=? AND valid_seconds>0", (video_id,)).fetchone():
                raise ApiError("REWARD_RULE_LOCKED", "该视频已有观看记录，不能直接修改时长；请新增视频版本", HTTPStatus.CONFLICT)
            if any(item[k] != existing[k] for k in ("reward_interval_seconds", "reward_points")):
                preserve_settled_video_rewards(connection, existing)
            connection.execute(
                """UPDATE videos SET title = :title, summary = :summary, cover_url = :cover_url,
                   media_url = :media_url,
                   category = :category, duration_seconds = :duration_seconds,
                   reward_interval_seconds = :reward_interval_seconds,
                   reward_points = :reward_points, status = :status, collection_id = :collection_id, subtitle_cues = :subtitle_cues WHERE id = :id""",
                {**item, "id": video_id},
            )
            if item['media_url'] != existing['media_url']:
                auto_subtitles.enqueue(connection, video_id, item['media_url'], json.loads(item['subtitle_cues']), replace=True)
            elif any(k in body for k in ('subtitleCues', 'subtitle_cues')):
                auto_subtitles.enqueue(connection, video_id, item['media_url'], True, replace=True)
            self.write_admin_log(connection, int(staff["id"]), "UPDATE", "VIDEO", video_id, item)
            updated = dict(connection.execute("SELECT * FROM videos WHERE id = ?", (video_id,)).fetchone())
        self.send_json(updated)

    def user_video_quiz(self, video_id, body=None, parsed=None):
        user_id = self.current_user_id(body) if body is not None else self.current_user_id(parsed=parsed)
        with database() as connection:
            connection.execute('BEGIN IMMEDIATE')
            video = connection.execute("SELECT * FROM videos WHERE id=? AND status='PUBLISHED' AND deleted_at IS NULL", (video_id,)).fetchone()
            if not video: raise ApiError('VIDEO_UNAVAILABLE', '视频不存在或已下架', HTTPStatus.NOT_FOUND)
            state = video_quiz_state(connection, video, user_id)
            if body is not None:
                if not state['enabled']: raise ApiError('QUIZ_NOT_ACTIVE', '答题功能尚未开放', HTTPStatus.CONFLICT)
                request_id = body.get('requestId')
                if not isinstance(request_id, str) or not 1 <= len(request_id) <= 100:
                    raise ApiError('REQUEST_ID_REQUIRED', '缺少有效提交编号')
                operation = f'quiz:{video_id}'
                replay = replay_idempotent(connection, 'USER', user_id, operation, request_id)
                if replay is not None:
                    self.send_json(replay)
                    return
                if not state['configured']: raise ApiError('QUIZ_NOT_CONFIGURED', '题目准备中，已学习积分会保留', HTTPStatus.CONFLICT)
                if type(body.get('revision')) is not int or body['revision'] != state['revision']:
                    raise ApiError('QUIZ_VERSION_CONFLICT', '题目已更新，请重新打开后作答', HTTPStatus.CONFLICT)
                if not state['unlocked']: raise ApiError('QUIZ_LOCKED', f"有效观看达到{state['unlockPercent']}%后可答题", HTTPStatus.CONFLICT)
                recent = connection.execute("SELECT COUNT(*) FROM idempotency_records WHERE actor_type='USER' AND actor_id=? AND operation=? AND datetime(created_at)>datetime('now','-1 minute')", (user_id, operation)).fetchone()[0]
                if recent >= 10: raise ApiError('QUIZ_TOO_FREQUENT', '提交较频繁，请稍后重试', HTTPStatus.TOO_MANY_REQUESTS)
                config = connection.execute('SELECT * FROM video_quizzes WHERE video_id=?', (video_id,)).fetchone()
                passed = state['passed'] or quiz.correct(json.loads(config['questions_json']), body.get('answers'))
                awarded = 0
                if passed:
                    connection.execute('INSERT OR IGNORE INTO quiz_passes(user_id,video_id,revision) VALUES (?,?,?)', (user_id,video_id,state['revision']))
                    awarded = settle_video_reward(connection, user_id, video)
                state = video_quiz_state(connection, video, user_id)
                state.update(correct=bool(passed), awardedPoints=awarded,
                             balance=connection.execute('SELECT points FROM users WHERE id=?', (user_id,)).fetchone()[0])
                save_idempotent(connection, 'USER', user_id, operation, request_id, state)
        self.send_json(state)

    def admin_quiz_workflow(self, video_id, operation, body):
        staff = self.require_staff({'ADMIN'})
        if not isinstance(body, dict):
            raise ApiError('INVALID_QUIZ', '请求格式不正确')
        with database() as connection:
            if operation == 'import':
                connection.execute('BEGIN IMMEDIATE')
            video = connection.execute('SELECT * FROM videos WHERE id=? AND deleted_at IS NULL', (video_id,)).fetchone()
            if not video:
                raise ApiError('VIDEO_NOT_FOUND', '视频不存在', HTTPStatus.NOT_FOUND)
            current = connection.execute('SELECT * FROM video_quizzes WHERE video_id=?', (video_id,)).fetchone()
            config = dict(revision=current['revision'] if current else 0,
                          unlockPercent=current['unlock_percent'] if current else 80)
            old_questions = json.loads(current['questions_json']) if current else []
            try:
                if operation == 'task':
                    job, package = quiz_workflow.task_package(video, config, body.get('subtitleText'), ROOT / 'tools/video-quiz-agent')
                    result = dict(filename=f"出题材料-{quiz_workflow.file_title(video['title'])}-{job}.zip",
                                  job=job, prompt=quiz_workflow.task_prompt(job),
                                  outputFilename=quiz_workflow.output_filename(video, job),
                                  contentBase64=base64.b64encode(package).decode('ascii'))
                else:
                    result = quiz_workflow.validate_import(body.get('draft'), video, config)
                    result['previousQuestions'] = old_questions
                    if operation == 'import':
                        if body.get('confirmed') is not True:
                            raise ValueError('请预览并确认后再保存题目')
                        revision = config['revision'] + 1
                        connection.execute('''INSERT INTO video_quizzes(video_id,revision,unlock_percent,questions_json,updated_at)
                            VALUES (?,?,?,?,?) ON CONFLICT(video_id) DO UPDATE SET revision=excluded.revision,
                            unlock_percent=excluded.unlock_percent,questions_json=excluded.questions_json,updated_at=excluded.updated_at''',
                            (video_id, revision, config['unlockPercent'], json.dumps(result['questions'], ensure_ascii=False), utc_now()))
                        self.write_admin_log(connection, int(staff['id']), 'IMPORT', 'VIDEO_QUIZ', video_id,
                            dict(revision=revision, sourceDigest=body['draft']['items'][0]['sourceDigest'],
                                 questions=result['questions'], evidence=result['evidence']))
                        result['revision'] = revision
            except ValueError as error:
                raise ApiError('INVALID_QUIZ', str(error)) from error
            except RuntimeError as error:
                raise ApiError('QUIZ_VERSION_CONFLICT', str(error), HTTPStatus.CONFLICT) from error
        self.send_json(result)

    def admin_video_quiz(self, video_id, body=None):
        staff = self.require_staff({'ADMIN'})
        with database() as connection:
            connection.execute('BEGIN IMMEDIATE')
            video = connection.execute('SELECT id,title FROM videos WHERE id=? AND deleted_at IS NULL', (video_id,)).fetchone()
            if video is None: raise ApiError('VIDEO_NOT_FOUND', '视频不存在', HTTPStatus.NOT_FOUND)
            current = connection.execute('SELECT * FROM video_quizzes WHERE video_id=?', (video_id,)).fetchone()
            revision = current['revision'] if current else 0
            if body is not None:
                if type(body.get('revision')) is not int or body['revision'] != revision:
                    raise ApiError('QUIZ_VERSION_CONFLICT', '题目已被其他管理员修改，请重新加载后再保存', HTTPStatus.CONFLICT)
                try: parsed = quiz.normalize(body)
                except ValueError as error: raise ApiError('INVALID_QUIZ', str(error))
                connection.execute('''INSERT INTO video_quizzes(video_id,revision,unlock_percent,questions_json,updated_at)
                    VALUES (?,?,?,?,?) ON CONFLICT(video_id) DO UPDATE SET revision=excluded.revision,
                    unlock_percent=excluded.unlock_percent,questions_json=excluded.questions_json,updated_at=excluded.updated_at''',
                    (video_id, revision+1, parsed['unlockPercent'], json.dumps(parsed['questions'], ensure_ascii=False), utc_now()))
                self.write_admin_log(connection, int(staff['id']), 'UPDATE', 'VIDEO_QUIZ', video_id,
                    {'revision':revision+1,'questionCount':len(parsed['questions']),'unlockPercent':parsed['unlockPercent']})
                current = connection.execute('SELECT * FROM video_quizzes WHERE video_id=?', (video_id,)).fetchone()
            result = {'videoId':video_id,'title':video['title'],'revision':current['revision'] if current else 0,
                      'unlockPercent':current['unlock_percent'] if current else 80,
                      'questions':json.loads(current['questions_json']) if current else []}
        self.send_json(result)

    def admin_retry_subtitles(self, video_id: int) -> None:
        staff = self.require_staff({'ADMIN'})
        with database() as connection:
            connection.execute('BEGIN IMMEDIATE')
            video = connection.execute('SELECT * FROM videos WHERE id=? AND deleted_at IS NULL', (video_id,)).fetchone()
            if video is None:
                raise ApiError('VIDEO_NOT_FOUND', '视频不存在', HTTPStatus.NOT_FOUND)
            job = connection.execute('SELECT * FROM subtitle_jobs WHERE video_id=?', (video_id,)).fetchone()
            if json.loads(video['subtitle_cues']):
                raise ApiError('SUBTITLES_EXIST', '已有字幕，无需重复识别', HTTPStatus.CONFLICT)
            if job and job['state'] == 'UNKNOWN':
                raise ApiError('SUBTITLE_SUBMIT_UNKNOWN', '请先在百炼核实上次任务，避免重复识别费用', HTTPStatus.CONFLICT)
            if not job or job['state'] in ('FAILED', 'EMPTY', 'DISABLED'):
                task_id = job['task_id'] if job else ''
                auto_subtitles.enqueue(connection, video_id, video['media_url'], [], replace=True)
                if task_id:
                    connection.execute("UPDATE subtitle_jobs SET state='RUNNING',task_id=? WHERE video_id=?", (task_id, video_id))
                self.write_admin_log(connection, int(staff['id']), 'RETRY_SUBTITLES', 'VIDEO', video_id)
        self.send_json({'queued': True})

    def admin_delete_video(self, video_id: int) -> None:
        staff = self.require_staff({"ADMIN"})
        deleted_at = utc_now()
        with database() as connection:
            existing = connection.execute(
                "SELECT * FROM videos WHERE id = ? AND deleted_at IS NULL", (video_id,)
            ).fetchone()
            if not existing:
                raise ApiError("VIDEO_NOT_FOUND", "视频不存在", HTTPStatus.NOT_FOUND)
            watch_progress_count = int(connection.execute(
                "SELECT COUNT(*) FROM watch_progress WHERE video_id = ?", (video_id,)
            ).fetchone()[0])
            watch_session_count = int(connection.execute(
                "SELECT COUNT(*) FROM watch_sessions WHERE video_id = ?", (video_id,)
            ).fetchone()[0])
            connection.execute(
                "UPDATE videos SET status='OFFLINE', deleted_at=? WHERE id=?",
                (deleted_at, video_id),
            )
            self.write_admin_log(
                connection,
                int(staff["id"]),
                "DELETE",
                "VIDEO",
                video_id,
                {
                    "title": existing["title"],
                    "previous_status": existing["status"],
                    "watch_progress_rows_preserved": watch_progress_count,
                    "watch_session_rows_preserved": watch_session_count,
                },
            )
        self.send_json({"ok": True, "id": video_id, "deletedAt": deleted_at})

    def admin_list_users(self) -> None:
        self.require_staff({"ADMIN"})
        with database() as connection:
            rows = [
                dict(row)
                for row in connection.execute(
                    """SELECT u.id, u.name, u.avatar_url, u.mobile, u.tags, u.notes, u.status,
                              u.invite_code, u.points, u.coins, u.profile_completed_at, u.created_at,
                              COALESCE(w.valid_watch_seconds, 0) AS valid_watch_seconds,
                              COALESCE(w.watched_video_count, 0) AS watched_video_count,
                              COALESCE(p.pickup_count, 0) AS pickup_count,
                              COALESCE(i.invite_count, 0) AS invite_count
                       FROM users u
                       LEFT JOIN (
                         SELECT user_id, SUM(valid_seconds) AS valid_watch_seconds,
                                COUNT(*) AS watched_video_count
                         FROM watch_progress GROUP BY user_id
                       ) w ON w.user_id = u.id
                       LEFT JOIN (
                         SELECT user_id, COUNT(*) AS pickup_count
                         FROM pickup_requests GROUP BY user_id
                       ) p ON p.user_id = u.id
                       LEFT JOIN (
                         SELECT inviter_user_id, COUNT(*) AS invite_count
                         FROM invitations GROUP BY inviter_user_id
                       ) i ON i.inviter_user_id = u.id
                       ORDER BY u.id DESC"""
                )
            ]
        for item in rows:
            item["profile_completed"] = user_profile_completed(item)
        self.send_json({"items": rows})

    def admin_get_user(self, user_id: int) -> None:
        self.require_staff({"ADMIN"})
        with database() as connection:
            user = connection.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
            if not user:
                raise ApiError("USER_NOT_FOUND", "会员不存在", HTTPStatus.NOT_FOUND)
            watch = [dict(row) for row in connection.execute(
                """SELECT w.*, v.title AS video_title, v.duration_seconds
                   FROM watch_progress w JOIN videos v ON v.id=w.video_id
                   WHERE w.user_id=? ORDER BY w.last_watched_at DESC""", (user_id,)
            )]
            transactions = [dict(row) for row in connection.execute(
                "SELECT * FROM point_transactions WHERE user_id=? ORDER BY id DESC LIMIT 100", (user_id,)
            )]
            pickups = [dict(row) for row in connection.execute(
                """SELECT p.*, g.name AS gift_name, s.name AS store_name
                   FROM pickup_requests p JOIN gifts g ON g.id=p.gift_id
                   JOIN stores s ON s.id=p.store_id WHERE p.user_id=? ORDER BY p.id DESC""", (user_id,)
            )]
            coin_transactions = [dict(row) for row in connection.execute("SELECT * FROM coin_transactions WHERE user_id=? ORDER BY id DESC LIMIT 200", (user_id,))]
        self.send_json({"user": dict(user), "watch": watch, "transactions": transactions, "coinTransactions": coin_transactions, "pickups": pickups})

    def admin_update_user(self, user_id: int, body: dict) -> None:
        staff = self.require_staff({"ADMIN"})
        name = str(body.get("name", "")).strip()
        mobile = str(body.get("mobile", "")).strip()
        tags = str(body.get("tags", "")).strip()
        notes = str(body.get("notes", "")).strip()
        status = str(body.get("status", "ACTIVE")).upper()
        if not name or len(name) > 50:
            raise ApiError("INVALID_USER_INPUT", "会员姓名不能为空且不能超过50个字")
        if mobile and not re.fullmatch(r"[0-9+\- ]{6,20}", mobile):
            raise ApiError("INVALID_USER_INPUT", "手机号格式不正确")
        if len(tags) > 200 or len(notes) > 1000 or status not in {"ACTIVE", "DISABLED"}:
            raise ApiError("INVALID_USER_INPUT", "会员标签、备注或状态设置不正确")
        with database() as connection:
            existing = connection.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
            if not existing:
                raise ApiError("USER_NOT_FOUND", "会员不存在", HTTPStatus.NOT_FOUND)
            item = {"name": name, "mobile": mobile, "tags": tags, "notes": notes, "status": status}
            connection.execute(
                """UPDATE users SET name=:name, mobile=:mobile, tags=:tags,
                   notes=:notes, status=:status WHERE id=:id""", {**item, "id": user_id}
            )
            if status == "DISABLED":
                connection.execute("DELETE FROM user_sessions WHERE user_id=?", (user_id,))
            self.write_admin_log(connection, int(staff["id"]), "UPDATE", "USER", user_id, item)
            updated = dict(connection.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone())
        self.send_json(updated)

    def admin_watch_details(self, parsed) -> None:
        self.require_staff({"ADMIN"})
        query = parse_qs(parsed.query)
        mode = query.get("mode", ["users"])[0]
        try:
            page = max(1, int(query.get("page", ["1"])[0] or 1))
            page_size = min(100, max(10, int(query.get("pageSize", ["20"])[0] or 20)))
        except ValueError as exc:
            raise ApiError("INVALID_PAGINATION", "分页参数不正确") from exc
        if mode not in {"users", "details"}:
            raise ApiError("INVALID_WATCH_MODE", "观看数据查询方式不正确")

        with database() as connection:
            summary_row = connection.execute(
                """SELECT COALESCE(SUM(w.valid_seconds), 0) AS total_valid_seconds,
                          COUNT(DISTINCT w.user_id) AS active_users,
                          COUNT(DISTINCT w.video_id) AS watched_videos,
                          COALESCE(SUM(w.reward_base_points + w.rewarded_units * v.reward_points), 0) AS reward_points
                   FROM watch_progress w JOIN videos v ON v.id=w.video_id"""
            ).fetchone()
            summary = {
                "totalValidSeconds": int(summary_row["total_valid_seconds"]),
                "activeUsers": int(summary_row["active_users"]),
                "watchedVideos": int(summary_row["watched_videos"]),
                "rewardPoints": int(summary_row["reward_points"]),
            }

            if mode == "details":
                raw_user_id = query.get("userId", [""])[0]
                try:
                    user_id = int(raw_user_id)
                except ValueError as exc:
                    raise ApiError("INVALID_USER", "会员编号不正确") from exc
                if user_id <= 0:
                    raise ApiError("INVALID_USER", "请选择需要查看的会员")
                user = connection.execute(
                    "SELECT id, name, mobile, invite_code, status FROM users WHERE id=?", (user_id,)
                ).fetchone()
                if not user:
                    raise ApiError("USER_NOT_FOUND", "会员不存在", HTTPStatus.NOT_FOUND)
                total = int(connection.execute(
                    "SELECT COUNT(*) FROM watch_progress WHERE user_id=?", (user_id,)
                ).fetchone()[0])
                rows = [dict(row) for row in connection.execute(
                    """SELECT w.user_id, w.video_id, v.title AS video_title, v.category,
                              v.status AS video_status, v.duration_seconds, w.valid_seconds,
                              w.rewarded_units, w.last_watched_at,
                              w.reward_base_points + w.rewarded_units * v.reward_points AS earned_points
                       FROM watch_progress w JOIN videos v ON v.id=w.video_id
                       WHERE w.user_id=?
                       ORDER BY w.last_watched_at DESC, w.valid_seconds DESC
                       LIMIT ? OFFSET ?""",
                    (user_id, page_size, (page - 1) * page_size),
                )]
                for row in rows:
                    row["completion_percent"] = min(
                        100, round(row["valid_seconds"] * 100 / max(1, row["duration_seconds"]), 1)
                    )
                self.send_json({
                    "mode": mode,
                    "user": dict(user),
                    "items": rows,
                    "summary": summary,
                    "pagination": {
                        "page": page,
                        "pageSize": page_size,
                        "total": total,
                        "totalPages": (total + page_size - 1) // page_size,
                    },
                })
                return

            search = query.get("q", [""])[0].strip()
            sort = query.get("sort", ["recent"])[0]
            if sort not in {"recent", "duration_desc"}:
                raise ApiError("INVALID_SORT", "排序方式不正确")
            where_sql = ""
            parameters: list = []
            if search:
                where_sql = "WHERE LOWER(u.name) LIKE ? OR LOWER(COALESCE(u.mobile,'')) LIKE ? OR LOWER(u.invite_code) LIKE ?"
                keyword = f"%{search.lower()}%"
                parameters.extend([keyword, keyword, keyword])
            total = int(connection.execute(
                f"""SELECT COUNT(*) FROM users u
                    JOIN (SELECT DISTINCT user_id FROM watch_progress) w ON w.user_id=u.id
                    {where_sql}""",
                parameters,
            ).fetchone()[0])
            order_sql = "total_valid_seconds DESC, last_watched_at DESC" if sort == "duration_desc" else "last_watched_at DESC, total_valid_seconds DESC"
            rows = [dict(row) for row in connection.execute(
                f"""SELECT u.id AS user_id, u.name AS user_name, u.mobile, u.invite_code,
                           u.status AS user_status, SUM(w.valid_seconds) AS total_valid_seconds,
                           COUNT(*) AS watched_video_count, MAX(w.last_watched_at) AS last_watched_at,
                           SUM(w.reward_base_points + w.rewarded_units * v.reward_points) AS earned_points
                    FROM watch_progress w
                    JOIN users u ON u.id=w.user_id JOIN videos v ON v.id=w.video_id
                    {where_sql}
                    GROUP BY u.id, u.name, u.mobile, u.invite_code, u.status
                    ORDER BY {order_sql} LIMIT ? OFFSET ?""",
                [*parameters, page_size, (page - 1) * page_size],
            )]
        self.send_json({
            "mode": mode,
            "items": rows,
            "summary": summary,
            "pagination": {
                "page": page,
                "pageSize": page_size,
                "total": total,
                "totalPages": (total + page_size - 1) // page_size,
            },
        })

    def admin_list_point_transactions(self, parsed) -> None:
        self.require_staff({"ADMIN"})
        raw_user_id = parse_qs(parsed.query).get("userId", [""])[0]
        with database() as connection:
            if raw_user_id:
                rows = [
                    dict(row)
                    for row in connection.execute(
                        """SELECT t.*, u.name AS user_name FROM point_transactions t
                           JOIN users u ON u.id = t.user_id
                           WHERE t.user_id = ? ORDER BY t.id DESC LIMIT 200""",
                        (int(raw_user_id),),
                    )
                ]
            else:
                rows = [
                    dict(row)
                    for row in connection.execute(
                        """SELECT t.*, u.name AS user_name FROM point_transactions t
                           JOIN users u ON u.id = t.user_id ORDER BY t.id DESC LIMIT 200"""
                    )
                ]
            coin_rows = [dict(row) for row in connection.execute("SELECT * FROM coin_transactions WHERE (?=0 OR user_id=?) ORDER BY id DESC LIMIT 200", (int(raw_user_id or 0),int(raw_user_id or 0)))]
        self.send_json({"items": rows, "coinItems": coin_rows})

    def admin_adjust_points(self, body: dict) -> None:
        staff = self.require_staff({"ADMIN"})
        user_id = int(body.get("userId", 0))
        amount = int(body.get("amount", 0))
        reason = str(body.get("reason", "")).strip()
        request_key = str(body.get("requestId", "")).strip()
        if amount == 0 or not reason or not request_key:
            raise ApiError("INVALID_POINT_ADJUSTMENT", "积分数量、调整原因和请求编号不能为空")
        if abs(amount) > 100_000:
            raise ApiError("INVALID_POINT_ADJUSTMENT", "单次调整积分超过安全范围")
        with database() as connection:
            connection.execute("BEGIN IMMEDIATE")
            replay = replay_idempotent(
                connection, "STAFF", int(staff["id"]), "admin-point-adjust", request_key
            )
            if replay is not None:
                connection.rollback()
                self.send_json(replay)
                return
            balance = add_points(
                connection,
                user_id,
                amount,
                "MANUAL_ADJUST",
                f"admin:{staff['id']}:{request_key}",
                reason,
            )
            result = {"userId": user_id, "amount": amount, "balance": balance}
            save_idempotent(
                connection, "STAFF", int(staff["id"]), "admin-point-adjust", request_key, result
            )
            self.write_admin_log(
                connection,
                int(staff["id"]),
                "ADJUST_POINTS",
                "USER",
                user_id,
                {"amount": amount, "reason": reason, "balance": balance},
            )
            connection.commit()
        self.send_json(result)

    def admin_adjust_coins(self, body: dict) -> None:
        staff = self.require_staff({"ADMIN"})
        user_id = int(body.get("userId", 0))
        amount = int(body.get("amount", 0))
        reason = str(body.get("reason", "")).strip()
        request_key = str(body.get("requestId", "")).strip()
        if amount == 0 or not reason or not request_key:
            raise ApiError("INVALID_COIN_ADJUSTMENT", "金币数量、调整原因和请求编号不能为空")
        if abs(amount) > 100_000:
            raise ApiError("INVALID_COIN_ADJUSTMENT", "单次调整金币超过安全范围")
        with database() as connection:
            connection.execute("BEGIN IMMEDIATE")
            replay = replay_idempotent(
                connection, "STAFF", int(staff["id"]), "admin-coin-adjust", request_key
            )
            if replay is not None:
                connection.rollback()
                self.send_json(replay)
                return
            balance = add_coins(
                connection,
                user_id,
                amount,
                "MANUAL_ADJUST",
                f"admin:{staff['id']}:{request_key}",
                reason,
            )
            result = {"userId": user_id, "amount": amount, "balance": balance}
            save_idempotent(
                connection, "STAFF", int(staff["id"]), "admin-coin-adjust", request_key, result
            )
            self.write_admin_log(
                connection,
                int(staff["id"]),
                "ADJUST_COINS",
                "USER",
                user_id,
                {"amount": amount, "reason": reason, "balance": balance},
            )
            connection.commit()
        self.send_json(result)

    def admin_list_gifts(self) -> None:
        self.require_staff({"ADMIN"})
        with database() as connection:
            stores = [dict(row) for row in connection.execute(
                "SELECT id, name, address, contact_phone, business_hours, status, image_urls, CASE WHEN latitude IS NOT NULL AND longitude IS NOT NULL THEN printf('%.8f,%.8f', longitude, latitude) ELSE '' END AS map_location FROM stores WHERE deleted_at IS NULL ORDER BY id"
            )]
            gifts = [
                dict(row)
                for row in connection.execute(
                    """SELECT g.*, i.store_id, s.name AS store_name, i.available_quantity,
                              i.locked_quantity, i.redeemed_quantity
                       FROM gifts g
                       LEFT JOIN store_gift_inventory i ON i.gift_id = g.id AND i.store_id IN (SELECT id FROM stores WHERE deleted_at IS NULL)
                       LEFT JOIN stores s ON s.id = i.store_id WHERE g.deleted_at IS NULL ORDER BY g.sort_order, g.id"""
                )
            ]
            for gift in gifts:
                gallery = [dict(row) for row in connection.execute(
                    "SELECT image_url, image_type, sort_order FROM gift_images WHERE gift_id=? ORDER BY image_type='DETAIL', sort_order, id",
                    (gift["id"],),
                )]
                gift["image_urls"] = [item["image_url"] for item in gallery]
                gift["detail_image_urls"] = [item["image_url"] for item in gallery if item["image_type"] == "DETAIL"]
        self.send_json({"items": gifts, "stores": stores})

    def admin_gift_order(self, body: dict | None) -> None:
        staff = self.require_staff({"ADMIN"})
        with database() as connection:
            if body is not None:
                connection.execute("BEGIN IMMEDIATE")
            items = [dict(row) for row in connection.execute(
                "SELECT id, name, status FROM gifts WHERE deleted_at IS NULL ORDER BY sort_order, id"
            )]
            if body is not None:
                ids, previous = body.get("ids"), body.get("previousIds")
                for sequence in (ids, previous):
                    if (not isinstance(sequence, list) or
                            any(type(value) is not int or value <= 0 for value in sequence) or
                            len(set(sequence)) != len(sequence)):
                        raise ApiError("INVALID_GIFT_ORDER", "礼品顺序格式不正确")
                current = [item["id"] for item in items]
                if previous != current or set(ids) != set(current):
                    raise ApiError("GIFT_ORDER_CHANGED", "礼品列表已更新，请关闭后重新调整", HTTPStatus.CONFLICT)
                if ids != current:
                    connection.executemany("UPDATE gifts SET sort_order=? WHERE id=?", enumerate(ids, 1))
                    self.write_admin_log(connection, int(staff["id"]), "SORT", "GIFT", 0,
                                         {"before": current, "after": ids})
                by_id = {item["id"]: item for item in items}
                items = [by_id[value] for value in ids]
        self.send_json({"items": items})

    @staticmethod
    def normalize_store_input(body: dict, existing: sqlite3.Row | None = None) -> dict:
        def pick(api_key: str, db_key: str | None = None, default=""):
            if api_key in body:
                return body[api_key]
            return existing[db_key or api_key] if existing is not None else default

        images = pick("imageUrls", "image_urls", "[]")
        if isinstance(images, str):
            try: images = json.loads(images)
            except ValueError: raise ApiError("INVALID_STORE_IMAGES", "门店照片格式不正确")
        if not isinstance(images, list) or len(images) > 12 or any(not isinstance(url, str) or len(url)>500 or not url.startswith(("/media/uploads/", "https://")) for url in images):
            raise ApiError("INVALID_STORE_IMAGES", "最多上传12张门店照片，请使用上传图片或HTTPS地址")
        address = str(pick("address")).strip()
        existing_address = str(existing["address"] or "").strip() if existing is not None else ""
        same_address = existing is not None and address == existing_address
        item = {
            "name": str(pick("name")).strip(),
            "image_urls": json.dumps(images, ensure_ascii=False),
            "address": address,
            "contact_phone": str(pick("contactPhone", "contact_phone")).strip(),
            "business_hours": str(pick("businessHours", "business_hours")).strip(),
            # 地图定位点由管理员通过定位工具设置；普通用户不可写入。
            # 地址变化后必须清空旧缓存，避免用户被导航到旧门店位置。
            "latitude": existing["latitude"] if same_address else None,
            "longitude": existing["longitude"] if same_address else None,
            "status": str(pick("status", default="ACTIVE")).upper(),
        }
        if "mapLocation" in body:
            point = str(body.get("mapLocation") or "").strip()
            if point:
                try:
                    longitude, latitude = [float(value.strip()) for value in point.replace('，', ',').split(',')]
                    if not (math.isfinite(latitude) and math.isfinite(longitude) and -90 <= latitude <= 90 and -180 <= longitude <= 180 and (latitude or longitude)):
                        raise ValueError()
                except (ValueError, TypeError):
                    raise ApiError("INVALID_MAP_LOCATION", "请粘贴地图定位工具中的经度、纬度")
                if not same_address and existing is not None and latitude == existing['latitude'] and longitude == existing['longitude']:
                    raise ApiError("STALE_MAP_LOCATION", "地址已修改，请重新选择地图位置，或清空原定位点")
                item.update(latitude=latitude, longitude=longitude)
            else:
                item.update(latitude=None, longitude=None)
        if not item["name"] or len(item["name"]) > 100 or not item["address"] or len(item["address"]) > 255:
            raise ApiError("INVALID_STORE", "请填写门店名称和可识别的具体地址")
        if len(item["contact_phone"]) > 32 or len(item["business_hours"]) > 100:
            raise ApiError("INVALID_STORE", "门店电话或营业时间过长")
        if item["status"] not in {"ACTIVE", "INACTIVE"}:
            raise ApiError("INVALID_STORE", "门店状态不正确")
        return item

    def admin_list_stores(self) -> None:
        self.require_staff({"ADMIN"})
        with database() as connection:
            items = [dict(row) for row in connection.execute(
                "SELECT id, name, address, contact_phone, business_hours, status, image_urls, CASE WHEN latitude IS NOT NULL AND longitude IS NOT NULL THEN printf('%.8f,%.8f', longitude, latitude) ELSE '' END AS map_location FROM stores WHERE deleted_at IS NULL ORDER BY id"
            )]
        self.send_json({"items": items})

    def admin_create_store(self, body: dict) -> None:
        staff = self.require_staff({"ADMIN"})
        item = self.normalize_store_input(body)
        with database() as connection:
            cursor = connection.execute(
                """INSERT INTO stores
                   (name, address, contact_phone, latitude, longitude, business_hours, status, image_urls)
                   VALUES (:name, :address, :contact_phone, :latitude, :longitude, :business_hours, :status, :image_urls)""",
                item,
            )
            store_id = int(cursor.lastrowid)
            self.write_admin_log(connection, int(staff["id"]), "CREATE", "STORE", store_id, item)
            row = dict(connection.execute(
                "SELECT id, name, address, contact_phone, business_hours, status, image_urls, CASE WHEN latitude IS NOT NULL AND longitude IS NOT NULL THEN printf('%.8f,%.8f', longitude, latitude) ELSE '' END AS map_location FROM stores WHERE id=?",
                (store_id,),
            ).fetchone())
        self.send_json(row, HTTPStatus.CREATED)

    def admin_update_store(self, store_id: int, body: dict) -> None:
        staff = self.require_staff({"ADMIN"})
        with database() as connection:
            connection.execute('BEGIN IMMEDIATE')
            existing = connection.execute("SELECT * FROM stores WHERE id=? AND deleted_at IS NULL", (store_id,)).fetchone()
            if not existing:
                raise ApiError("STORE_NOT_FOUND", "门店不存在", HTTPStatus.NOT_FOUND)
            item = self.normalize_store_input(body, existing)
            connection.execute(
                """UPDATE stores SET name=:name, address=:address, contact_phone=:contact_phone,
                   latitude=:latitude, longitude=:longitude, business_hours=:business_hours, status=:status, image_urls=:image_urls
                   WHERE id=:id""",
                {**item, "id": store_id},
            )
            self.write_admin_log(connection, int(staff["id"]), "UPDATE", "STORE", store_id, item)
            row = dict(connection.execute(
                "SELECT id, name, address, contact_phone, business_hours, status, image_urls, CASE WHEN latitude IS NOT NULL AND longitude IS NOT NULL THEN printf('%.8f,%.8f', longitude, latitude) ELSE '' END AS map_location FROM stores WHERE id=?",
                (store_id,),
            ).fetchone())
        self.send_json(row)

    @staticmethod
    def normalize_gift_input(body: dict, existing: sqlite3.Row | None = None) -> dict:
        def pick(api_key: str, db_key: str | None = None, default=None):
            if api_key in body:
                return body[api_key]
            return existing[db_key or api_key] if existing is not None else default

        item = {
            "name": str(pick("name", default="")).strip(),
            "description": str(pick("description", default="")).strip(),
            "market_price": int(pick("marketPrice", "market_price", 0)),
            "image_key": str(pick("imageKey", "image_key", "gift")).strip(),
            "image_url": str(pick("imageUrl", "image_url", "")).strip(),
            "points_cost": int(pick("pointsCost", "points_cost", 0)),
            "coins_cost": int(pick("coinsCost", "coins_cost", 0)),
            "status": str(pick("status", default="ACTIVE")).upper(),
        }
        image_urls = body.get("imageUrls", body.get("image_urls", []))
        if not isinstance(image_urls, list):
            image_urls = []
        image_urls = [str(url).strip() for url in image_urls if str(url).strip()]
        if not image_urls and item["image_url"]:
            image_urls = [item["image_url"]]
        item["image_urls"] = image_urls
        if image_urls:
            item["image_url"] = image_urls[0]
        if not item["name"] or not item["description"] or item["points_cost"] <= 0:
            raise ApiError("INVALID_GIFT_INPUT", "礼品名称、说明和兑换积分设置不正确")
        if any(not url.startswith(("/assets/", "/media/", "/uploads/", "https://")) for url in item["image_urls"]):
            raise ApiError("INVALID_GIFT_INPUT", "礼品图片必须是已上传图片或 HTTPS 地址")
        if item["coins_cost"] < 0 or item["coins_cost"] > 100000:
            raise ApiError("INVALID_GIFT_INPUT", "金币需求必须在0到100000之间")
        if item["market_price"] < 0 or item["status"] not in {"ACTIVE", "INACTIVE"}:
            raise ApiError("INVALID_GIFT_INPUT", "礼品价格或状态设置不正确")
        return item

    def admin_create_gift(self, body: dict) -> None:
        staff = self.require_staff({"ADMIN"})
        item = self.normalize_gift_input(body)
        try:
            store_id = int(body.get("storeId", 0))
        except (TypeError, ValueError) as exc:
            raise ApiError("STORE_NOT_FOUND", "请选择礼品所属门店", HTTPStatus.NOT_FOUND) from exc
        available = int(body.get("availableQuantity", 0))
        if available < 0:
            raise ApiError("INVALID_INVENTORY", "库存不能为负数")
        with database() as connection:
            connection.execute('BEGIN IMMEDIATE')
            if not connection.execute("SELECT 1 FROM stores WHERE id = ? AND deleted_at IS NULL", (store_id,)).fetchone():
                raise ApiError("STORE_NOT_FOUND", "门店不存在", HTTPStatus.NOT_FOUND)
            cursor = connection.execute(
                """INSERT INTO gifts (name, description, market_price, image_key, image_url, points_cost, coins_cost, status, sort_order)
                   VALUES (:name, :description, :market_price, :image_key, :image_url, :points_cost, :coins_cost, :status,
                           (SELECT COALESCE(MAX(sort_order),0)+1 FROM gifts))""",
                item,
            )
            gift_id = int(cursor.lastrowid)
            connection.execute(
                """INSERT INTO store_gift_inventory
                   (store_id, gift_id, available_quantity) VALUES (?, ?, ?)""",
                (store_id, gift_id, available),
            )
            connection.executemany(
                "INSERT INTO gift_images (gift_id, image_url, image_type, sort_order) VALUES (?, ?, ?, ?)",
                [(gift_id, url, "COVER" if index == 0 else "DETAIL", index) for index, url in enumerate(item["image_urls"])],
            )
            self.write_admin_log(connection, int(staff["id"]), "CREATE", "GIFT", gift_id, item)
        self.send_json({"id": gift_id, **item, "storeId": store_id, "availableQuantity": available}, HTTPStatus.CREATED)

    def admin_update_gift(self, gift_id: int, body: dict) -> None:
        staff = self.require_staff({"ADMIN"})
        available = int(body.get("availableQuantity", -1)) if "availableQuantity" in body else None
        if available is not None and available < 0:
            raise ApiError("INVALID_INVENTORY", "库存不能为负数")
        with database() as connection:
            connection.execute('BEGIN IMMEDIATE')
            existing = connection.execute("SELECT * FROM gifts WHERE id = ? AND deleted_at IS NULL", (gift_id,)).fetchone()
            if not existing:
                raise ApiError("GIFT_NOT_FOUND", "礼品不存在", HTTPStatus.NOT_FOUND)
            item = self.normalize_gift_input(body, existing)
            connection.execute(
                """UPDATE gifts SET name=:name, description=:description, market_price=:market_price,
                   image_key=:image_key, image_url=:image_url, points_cost=:points_cost, coins_cost=:coins_cost,
                   status=:status WHERE id=:id""",
                {**item, "id": gift_id},
            )
            connection.execute("DELETE FROM gift_images WHERE gift_id=?", (gift_id,))
            connection.executemany(
                "INSERT INTO gift_images (gift_id, image_url, image_type, sort_order) VALUES (?, ?, ?, ?)",
                [(gift_id, url, "COVER" if index == 0 else "DETAIL", index) for index, url in enumerate(item["image_urls"])],
            )
            inventory_store_id = None
            if "storeId" in body:
                try:
                    inventory_store_id = int(body["storeId"])
                except (TypeError, ValueError) as exc:
                    raise ApiError("STORE_NOT_FOUND", "请选择礼品所属门店", HTTPStatus.NOT_FOUND) from exc
                if not connection.execute("SELECT 1 FROM stores WHERE id=? AND deleted_at IS NULL", (inventory_store_id,)).fetchone():
                    raise ApiError("STORE_NOT_FOUND", "门店不存在", HTTPStatus.NOT_FOUND)
            if available is not None or inventory_store_id is not None:
                if inventory_store_id is None:
                    inventory = connection.execute(
                        "SELECT store_id FROM store_gift_inventory WHERE gift_id=? ORDER BY store_id LIMIT 1", (gift_id,)
                    ).fetchone()
                    inventory_store_id = int(inventory["store_id"]) if inventory else None
                if inventory_store_id is not None:
                    current = connection.execute(
                        "SELECT 1 FROM store_gift_inventory WHERE store_id=? AND gift_id=?",
                        (inventory_store_id, gift_id),
                    ).fetchone()
                    if current and available is not None:
                        connection.execute(
                            "UPDATE store_gift_inventory SET available_quantity=? WHERE store_id=? AND gift_id=?",
                            (available, inventory_store_id, gift_id),
                        )
                    elif not current:
                        connection.execute(
                            "INSERT INTO store_gift_inventory (store_id, gift_id, available_quantity) VALUES (?, ?, ?)",
                            (inventory_store_id, gift_id, available or 0),
                        )
            self.write_admin_log(connection, int(staff["id"]), "UPDATE", "GIFT", gift_id, item)
        self.send_json({"id": gift_id, **item, "storeId": inventory_store_id})

    def admin_delete_catalog(self, kind: str, item_id: int) -> None:
        staff = self.require_staff({'ADMIN'})
        table, field, label = ('stores', 'store_id', '门店') if kind == 'STORE' else ('gifts', 'gift_id', '礼品')
        with database() as connection:
            connection.execute('BEGIN IMMEDIATE')
            item = connection.execute(f'SELECT * FROM {table} WHERE id=?', (item_id,)).fetchone()
            if item is None:
                raise ApiError(f'{kind}_NOT_FOUND', f'{label}不存在', HTTPStatus.NOT_FOUND)
            if item['deleted_at']:
                self.send_json({'deleted': True, 'id': item_id})
                return
            expire_due_pickups(connection)
            if connection.execute(f"SELECT 1 FROM pickup_requests WHERE {field}=? AND status IN ('WAIT_CONTACT','WAIT_ARRIVAL') LIMIT 1", (item_id,)).fetchone():
                raise ApiError('PENDING_PICKUPS', f'该{label}还有未完成的领取申请，请先处理后再删除', HTTPStatus.CONFLICT)
            connection.execute(f"UPDATE {table} SET status='INACTIVE',deleted_at=? WHERE id=?", (utc_now(), item_id))
            self.write_admin_log(connection, int(staff['id']), 'DELETE', kind, item_id, {'name': item['name']})
        self.send_json({'deleted': True, 'id': item_id})

    def admin_upload_image(self, body: dict) -> None:
        staff = self.require_staff({"ADMIN"})
        image_bytes, extension = decode_image_data_url(str(body.get("dataUrl", "")))
        UPLOAD_ROOT.mkdir(parents=True, exist_ok=True)
        kind = str(body.get("kind", "gift")).strip().lower()
        if kind not in {"gift", "background", "poster"}:
            raise ApiError("INVALID_IMAGE", "图片用途不正确")
        filename = f"{kind}-{uuid.uuid4().hex}.{extension}"
        (UPLOAD_ROOT / filename).write_bytes(image_bytes)
        image_url = f"/media/uploads/{filename}"
        with database() as connection:
            self.write_admin_log(connection, int(staff["id"]), "UPLOAD", "IMAGE", filename, {"bytes": len(image_bytes)})
        self.send_json({"url": image_url, "size": len(image_bytes)}, HTTPStatus.CREATED)

    def admin_upload_video(self, parsed) -> None:
        staff = self.require_staff({"ADMIN"})
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError as exc:
            raise ApiError("INVALID_VIDEO", "无法读取视频文件大小") from exc
        if length <= 0:
            raise ApiError("INVALID_VIDEO", "请选择需要上传的视频文件")
        if length > MAX_VIDEO_BYTES:
            raise ApiError("VIDEO_TOO_LARGE", "视频文件不能超过5GB", HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
        original_name = parse_qs(parsed.query).get("filename", [""])[0].strip()
        extension = Path(original_name).suffix.lower()
        if extension not in {".mp4", ".webm"}:
            raise ApiError("INVALID_VIDEO", "请选择 MP4 或 WebM 视频")
        available_bytes = shutil.disk_usage(UPLOAD_ROOT.parent).free
        if available_bytes < length + 100 * 1_048_576:
            raise ApiError("STORAGE_FULL", "服务器存储空间不足，请联系管理员", HTTPStatus.INSUFFICIENT_STORAGE)
        UPLOAD_ROOT.mkdir(parents=True, exist_ok=True)
        safe_name = f"video-{uuid.uuid4().hex}{extension}"
        final_path = UPLOAD_ROOT / safe_name
        temporary_path = UPLOAD_ROOT / f".{safe_name}.part"
        written = 0
        signature = b""
        try:
            with temporary_path.open("wb") as output:
                while written < length:
                    chunk = self.rfile.read(min(STREAM_CHUNK_BYTES, length - written))
                    if not chunk:
                        raise ApiError("UPLOAD_INTERRUPTED", "视频上传中断，请重新选择文件上传")
                    if len(signature) < 16:
                        signature += chunk[: 16 - len(signature)]
                    output.write(chunk)
                    written += len(chunk)
            is_mp4 = extension == ".mp4" and len(signature) >= 8 and signature[4:8] == b"ftyp"
            is_webm = extension == ".webm" and signature.startswith(b"\x1aE\xdf\xa3")
            if not (is_mp4 or is_webm):
                raise ApiError("INVALID_VIDEO", "文件内容不是有效的 MP4 或 WebM 视频")
            temporary_path.replace(final_path)
            video_delivery.notify_upload()
        except Exception:
            temporary_path.unlink(missing_ok=True)
            raise
        video_url = f"/media/uploads/{safe_name}"
        with database() as connection:
            self.write_admin_log(
                connection, int(staff["id"]), "UPLOAD", "VIDEO", safe_name,
                {"bytes": written, "originalName": Path(original_name).name},
            )
        self.send_json({"url": video_url, "size": written}, HTTPStatus.CREATED)

    def admin_oss_upload(self, path, body):
        staff = self.require_staff({'ADMIN'})
        if not oss_media.direct_enabled():
            raise ApiError('OSS_UPLOAD_DISABLED', '视频直传尚未启用', HTTPStatus.SERVICE_UNAVAILABLE)
        try:
            with database() as connection:
                if path.endswith('/init'):
                    result = oss_media.create_ticket(connection, int(staff['id']), body.get('filename'), body.get('size'))
                    self.write_admin_log(connection,int(staff['id']),'INIT_UPLOAD','VIDEO',result['uploadId'],{'bytes':result['size']})
                else:
                    name = str(body.get('uploadId',''))
                    result = oss_media.complete_ticket(connection,int(staff['id']),name)
                    self.write_admin_log(connection,int(staff['id']),'COMPLETE_UPLOAD','VIDEO',name,{'bytes':result['size']})
            video_delivery.notify_upload()
            self.send_json(result, HTTPStatus.CREATED)
        except oss_media.MediaError as error:
            messages = {'InvalidVideoSize':'视频大小应大于0且不超过5GB',
                'InvalidVideoType':'请选择MP4或WebM视频', 'TooManyPendingUploads':'未完成上传较多，请稍后重试',
                'UploadNotFound':'上传任务不存在', 'UploadIncomplete':'视频尚未完整上传，请重试',
                'InvalidVideoContent':'文件内容不是有效的视频'}
            raise ApiError('OSS_UPLOAD_FAILED',messages.get(str(error),'视频存储暂时不可用，请稍后重试')) from None
        except Exception:
            raise ApiError('OSS_UNAVAILABLE','视频存储暂时不可用，请稍后重试',HTTPStatus.SERVICE_UNAVAILABLE) from None

    def admin_update_inventory(self, store_id: int, gift_id: int, body: dict) -> None:
        staff = self.require_staff({"ADMIN"})
        has_absolute = "availableQuantity" in body
        has_adjustment = "adjustment" in body
        if has_absolute == has_adjustment:
            raise ApiError("INVALID_INVENTORY", "请只选择增加减少或直接设置一种方式")
        raw = body['availableQuantity'] if has_absolute else body['adjustment']
        if type(raw) is not int or abs(raw) > 1000000000:
            raise ApiError('INVALID_INVENTORY', '库存必须为整数，且不超过10亿件')
        with database() as connection:
            connection.execute('BEGIN IMMEDIATE')
            if not connection.execute('SELECT 1 FROM stores s, gifts g WHERE s.id=? AND g.id=? AND s.deleted_at IS NULL AND g.deleted_at IS NULL', (store_id, gift_id)).fetchone():
                raise ApiError('INVENTORY_NOT_FOUND', '门店或礼品已删除，不能修改库存', HTTPStatus.NOT_FOUND)
            inventory = connection.execute(
                "SELECT * FROM store_gift_inventory WHERE store_id=? AND gift_id=?",
                (store_id, gift_id),
            ).fetchone()
            if not inventory and not has_absolute:
                raise ApiError("INVENTORY_NOT_FOUND", "请先设置该门店的初始库存", HTTPStatus.NOT_FOUND)
            before = int(inventory["available_quantity"]) if inventory else 0
            if 'expectedAvailable' in body and (type(body['expectedAvailable']) is not int or body['expectedAvailable'] != before):
                raise ApiError('INVENTORY_CHANGED', '库存已发生变化，请刷新库存后重试', HTTPStatus.CONFLICT)
            adjustment = int(body["adjustment"]) if has_adjustment else None
            available = int(body["availableQuantity"]) if has_absolute else before + adjustment
            if available < 0:
                raise ApiError("INVALID_INVENTORY", "库存调整后不能少于0件")
            if not inventory:
                connection.execute('INSERT INTO store_gift_inventory (store_id,gift_id,available_quantity) VALUES (?,?,0)', (store_id, gift_id))
            connection.execute(
                """UPDATE store_gift_inventory SET available_quantity=?
                   WHERE store_id=? AND gift_id=?""",
                (available, store_id, gift_id),
            )
            self.write_admin_log(
                connection, int(staff["id"]), "SET_INVENTORY", "GIFT", gift_id,
                {"storeId": store_id, "mode": "ADJUST" if has_adjustment else "SET", "adjustment": adjustment, "before": before, "after": available},
            )
        self.send_json({"storeId": store_id, "giftId": gift_id, "availableQuantity": available, "adjustment": adjustment})

    def admin_list_pickups(self) -> None:
        staff = self.require_staff()
        where = "WHERE p.deleted_at IS NULL" + (" AND p.store_id = ?" if staff["role"] == "STORE_VERIFIER" else "")
        params = (staff["store_id"],) if staff["role"] == "STORE_VERIFIER" else ()
        with database() as connection:
            connection.execute("BEGIN IMMEDIATE")
            expire_due_pickups(connection)
            rows = [
                dict(row)
                for row in connection.execute(
                    f"""SELECT p.*, u.name AS user_name, g.name AS gift_name, s.name AS store_name,
                               l.status AS lead_status
                        FROM pickup_requests p JOIN users u ON u.id=p.user_id
                        JOIN gifts g ON g.id=p.gift_id JOIN stores s ON s.id=p.store_id
                        LEFT JOIN store_leads l ON l.pickup_id=p.id {where} ORDER BY p.id DESC""",
                    params,
                )
            ]
        self.send_json({"items": rows})

    def admin_batch_pickups(self, body: dict) -> None:
        staff = self.require_staff()
        action = body.get('action')
        ids = body.get('ids')
        request_id = str(body.get('requestId', '')).strip()
        if not isinstance(action, str) or action not in {'approve', 'reject', 'delete'} or not isinstance(ids, list) or not 1 <= len(ids) <= 100 or any(type(i) is not int or i <= 0 for i in ids):
            raise ApiError('INVALID_BATCH', '请选择1至100条申请和有效操作')
        if not request_id or len(request_id) > 120:
            raise ApiError('REQUEST_ID_REQUIRED', '缺少有效的防重复请求编号')
        if action == 'delete' and staff['role'] != 'ADMIN':
            raise ApiError('FORBIDDEN', '仅管理员可以删除申请', HTTPStatus.FORBIDDEN)
        ids = list(dict.fromkeys(ids))
        scope = f'pickup-batch-{action}'
        with database() as connection:
            connection.execute('BEGIN IMMEDIATE')
            replay = replay_idempotent(connection, 'STAFF', int(staff['id']), scope, request_id)
            if replay is not None:
                connection.rollback()
                self.send_json(replay)
                return
            rows = connection.execute(f"SELECT * FROM pickup_requests WHERE id IN ({','.join('?' for _ in ids)})", ids).fetchall()
            if len(rows) != len(ids):
                raise ApiError('PICKUP_NOT_FOUND', '部分申请不存在，请刷新后重试', HTTPStatus.NOT_FOUND)
            if staff['role'] == 'STORE_VERIFIER' and any(int(row['store_id']) != int(staff['store_id'] or 0) for row in rows):
                raise ApiError('FORBIDDEN', '门店人员只能处理本店申请', HTTPStatus.FORBIDDEN)
            expire_due_pickups(connection)
            rows = connection.execute(f"SELECT * FROM pickup_requests WHERE id IN ({','.join('?' for _ in ids)})", ids).fetchall()
            updated, skipped = [], []
            for row in rows:
                active = row['status'] in {'WAIT_CONTACT', 'WAIT_ARRIVAL'}
                if row['deleted_at'] or (action == 'approve' and row['status'] != 'WAIT_CONTACT') or (action == 'reject' and not active):
                    skipped.append(row['id'])
                    continue
                new_status = 'WAIT_ARRIVAL' if action == 'approve' else 'REJECTED' if active else row['status']
                if action in {'reject', 'delete'} and active:
                    for add, field, noun in [(add_points, 'points_cost', '积分'), (add_coins, 'coins_cost', '金币')]:
                        add(connection, int(row['user_id']), int(row[field]), 'PICKUP_REFUND', f"pickup:{row['request_no']}:refund", f'后台{ "删除" if action == "delete" else "拒绝" }领取申请，退回{noun}')
                    connection.execute('UPDATE store_gift_inventory SET available_quantity=available_quantity+1, locked_quantity=locked_quantity-1 WHERE store_id=? AND gift_id=?', (row['store_id'], row['gift_id']))
                connection.execute('UPDATE pickup_requests SET status=?,updated_at=? WHERE id=?', (new_status, utc_now(), row['id']))
                if action == 'approve' or active:
                    connection.execute('UPDATE store_leads SET status=? WHERE pickup_id=?', ('CONTACTED' if action == 'approve' else 'CLOSED', row['id']))
                if action == 'delete':
                    connection.execute('UPDATE pickup_requests SET deleted_at=?,deleted_by=? WHERE id=?', (utc_now(), staff['id'], row['id']))
                connection.execute("INSERT INTO pickup_status_logs(pickup_id,from_status,to_status,operator_type,remark) VALUES(?,?,?,'STAFF',?)", (row['id'],row['status'],new_status,f'后台批量{action}'))
                self.write_admin_log(connection,int(staff['id']),f'PICKUP_BATCH_{action.upper()}','PICKUP',row['id'],{'from':row['status'],'to':new_status,'deleted':action=='delete'})
                updated.append(row['id'])
            response = {'updatedIds':updated, 'skippedIds':skipped}
            save_idempotent(connection,'STAFF',int(staff['id']),scope,request_id,response)
        self.send_json(response)

    def admin_list_invitations(self) -> None:
        self.require_staff({"ADMIN"})
        with database() as connection:
            rows = [
                dict(row)
                for row in connection.execute(
                    """SELECT i.*, a.name AS inviter_name, a.invite_code AS inviter_code,
                              b.name AS invitee_name
                       FROM invitations i JOIN users a ON a.id=i.inviter_user_id
                       JOIN users b ON b.id=i.invitee_user_id ORDER BY i.id DESC"""
                )
            ]
            policy = {'trigger': 'QUALIFIED' if learning_rules_enabled(connection) else 'FIRST_BIND',
                      'batchSize':config_int(connection,'invite_batch_size',5), 'batchPoints':config_int(connection,'invite_batch_points',350),
                      'profilePoints':config_int(connection,'profile_completion_points',30), 'qualificationPoints':config_int(connection,'invite_qualification_points',70)}
            for item in rows:
                item['eligiblePoints'] = eligible_learning_points(connection,item['invitee_user_id'])
                item['newUserEligible'] = item['invitee_user_id'] > config_int(connection,'learning_v2_existing_user_id',0)
                item['qualifiedReward'] = bool(connection.execute('SELECT 1 FROM invitation_qualifications WHERE invitation_id=?',(item['id'],)).fetchone())
            inviter_coins = config_int(connection, "invite_inviter_coins", 1)
            inviter_points = config_int(connection, "invite_inviter_points", 50)
            invitee_points = config_int(connection, "invite_invitee_points", 10)
        self.send_json(
            {
                "items": rows,
                "policy": {**policy, "inviterCoins": inviter_coins, "inviterPoints": inviter_points, "inviteePoints": invitee_points},
                "summary": {
                    "total": len(rows),
                    "rewarded": sum(1 for item in rows if item["status"] == "REWARDED"),
                    "bound": sum(1 for item in rows if item["status"] == "BOUND"),
                },
            }
        )

    def admin_dashboard(self) -> None:
        staff = self.require_staff()
        scoped = staff["role"] == "STORE_VERIFIER"
        scope_clause = " AND p.store_id=?" if scoped else ""
        scope_params = (staff["store_id"],) if scoped else ()
        with database() as connection:
            counts = {
                "users": connection.execute("SELECT COUNT(*) FROM users").fetchone()[0],
                "publishedVideos": connection.execute(
                    "SELECT COUNT(*) FROM videos WHERE status='PUBLISHED' AND deleted_at IS NULL"
                ).fetchone()[0],
                "activeGifts": connection.execute("SELECT COUNT(*) FROM gifts WHERE status='ACTIVE'").fetchone()[0],
                "pendingPickups": connection.execute(
                    f"SELECT COUNT(*) FROM pickup_requests p WHERE p.status IN ('WAIT_CONTACT','WAIT_ARRIVAL'){scope_clause}",
                    scope_params,
                ).fetchone()[0],
                "completedPickups": connection.execute(
                    f"SELECT COUNT(*) FROM pickup_requests p WHERE p.status='PICKED_UP'{scope_clause}",
                    scope_params,
                ).fetchone()[0],
                "validWatchSeconds": connection.execute("SELECT COALESCE(SUM(valid_seconds),0) FROM watch_progress").fetchone()[0],
                "rewardedInvites": connection.execute("SELECT COUNT(*) FROM invitations WHERE status='REWARDED'").fetchone()[0],
            }
            contact_pickups = [
                dict(row)
                for row in connection.execute(
                    f"""SELECT p.id, p.request_no, p.contact_name, p.contact_mobile,
                               p.contact_consent_at, p.status, p.created_at,
                               u.name AS user_name, g.name AS gift_name, s.name AS store_name
                        FROM pickup_requests p JOIN users u ON u.id=p.user_id
                        JOIN gifts g ON g.id=p.gift_id JOIN stores s ON s.id=p.store_id
                        WHERE p.status='WAIT_CONTACT' AND p.contact_consent_at IS NOT NULL{scope_clause}
                        ORDER BY p.id DESC LIMIT 12""",
                    scope_params,
                )
            ]
            recent = [
                dict(row)
                for row in connection.execute(
                    f"""SELECT p.request_no, u.name AS user_name, g.name AS gift_name,
                               s.name AS store_name, p.status, p.created_at
                       FROM pickup_requests p JOIN users u ON u.id=p.user_id
                       JOIN gifts g ON g.id=p.gift_id JOIN stores s ON s.id=p.store_id
                       WHERE p.deleted_at IS NULL{scope_clause} ORDER BY p.id DESC LIMIT 8""",
                    scope_params,
                )
            ]
        self.send_json({"counts": counts, "contactPickups": contact_pickups, "recentPickups": recent})

    @staticmethod
    def normalize_poster_template(body: dict, existing: sqlite3.Row | None = None) -> dict:
        def pick(api_key: str, db_key: str | None = None, default=None):
            if api_key in body:
                return body[api_key]
            return existing[db_key or api_key] if existing is not None else default

        try:
            item = {
                "name": str(pick("name", default="")).strip(),
                "image_url": str(pick("imageUrl", "image_url", "")).strip(),
                "width": int(pick("width", default=0)),
                "height": int(pick("height", default=0)),
                "qr_x": float(pick("qrX", "qr_x", 0)),
                "qr_y": float(pick("qrY", "qr_y", 0)),
                "qr_size": float(pick("qrSize", "qr_size", 0)),
                "code_color": str(pick("codeColor", "code_color", "#176f61")).strip(),
                "status": str(pick("status", default="ACTIVE")).upper(),
                "sort_order": int(pick("sortOrder", "sort_order", 0)),
                "source_note": str(pick("sourceNote", "source_note", "")).strip(),
            }
        except (TypeError, ValueError) as exc:
            raise ApiError("INVALID_POSTER_TEMPLATE", "海报模板尺寸或小程序码位置格式不正确") from exc
        if not item["name"] or len(item["name"]) > 100:
            raise ApiError("INVALID_POSTER_TEMPLATE", "海报模板名称不能为空且不能超过100个字")
        if not item["image_url"].startswith(("/media/", "https://")):
            raise ApiError("INVALID_POSTER_TEMPLATE", "海报图片必须由后台上传，或使用 HTTPS 图片地址")
        if not 100 <= item["width"] <= 10000 or not 100 <= item["height"] <= 10000:
            raise ApiError("INVALID_POSTER_TEMPLATE", "海报原图尺寸必须在100到10000之间")
        if not 0 <= item["qr_x"] <= 1 or not 0 <= item["qr_y"] <= 1 or not 0 < item["qr_size"] <= 1:
            raise ApiError("INVALID_POSTER_TEMPLATE", "小程序码位置和尺寸必须是0到1之间的比例")
        if item["qr_x"] + item["qr_size"] > 1 or item["qr_y"] + item["qr_size"] > 1:
            raise ApiError("INVALID_POSTER_TEMPLATE", "小程序码不能超出海报边界")
        if not re.fullmatch(r"#[0-9A-Fa-f]{6}", item["code_color"]):
            raise ApiError("INVALID_POSTER_TEMPLATE", "邀请码文字颜色必须是六位十六进制颜色")
        if item["status"] not in {"ACTIVE", "INACTIVE"} or not -100000 <= item["sort_order"] <= 100000:
            raise ApiError("INVALID_POSTER_TEMPLATE", "海报模板状态或排序不正确")
        if len(item["source_note"]) > 255:
            raise ApiError("INVALID_POSTER_TEMPLATE", "海报素材说明不能超过255个字")
        return item

    def list_active_poster_templates(self) -> None:
        with database() as connection:
            rows = [
                dict(row)
                for row in connection.execute(
                    """SELECT id, name, image_url, width, height, qr_x, qr_y, qr_size,
                              code_color, sort_order FROM poster_templates
                       WHERE status='ACTIVE' ORDER BY sort_order, id"""
                )
            ]
        self.send_json({"items": rows})

    def admin_list_poster_templates(self) -> None:
        self.require_staff({"ADMIN"})
        with database() as connection:
            rows = [
                dict(row)
                for row in connection.execute(
                    "SELECT * FROM poster_templates ORDER BY sort_order, id"
                )
            ]
        self.send_json({"items": rows})

    def admin_create_poster_template(self, body: dict) -> None:
        staff = self.require_staff({"ADMIN"})
        item = self.normalize_poster_template(body)
        with database() as connection:
            cursor = connection.execute(
                """INSERT INTO poster_templates
                   (name, image_url, width, height, qr_x, qr_y, qr_size,
                    code_color, status, sort_order, source_note)
                   VALUES (:name, :image_url, :width, :height, :qr_x, :qr_y, :qr_size,
                           :code_color, :status, :sort_order, :source_note)""",
                item,
            )
            template_id = int(cursor.lastrowid)
            self.write_admin_log(connection, int(staff["id"]), "CREATE", "POSTER_TEMPLATE", template_id, item)
        self.send_json({"id": template_id, **item}, HTTPStatus.CREATED)

    def admin_update_poster_template(self, template_id: int, body: dict) -> None:
        staff = self.require_staff({"ADMIN"})
        with database() as connection:
            existing = connection.execute(
                "SELECT * FROM poster_templates WHERE id=?", (template_id,)
            ).fetchone()
            if not existing:
                raise ApiError("POSTER_TEMPLATE_NOT_FOUND", "海报模板不存在", HTTPStatus.NOT_FOUND)
            item = self.normalize_poster_template(body, existing)
            connection.execute(
                """UPDATE poster_templates SET name=:name, image_url=:image_url,
                   width=:width, height=:height, qr_x=:qr_x, qr_y=:qr_y, qr_size=:qr_size,
                   code_color=:code_color, status=:status, sort_order=:sort_order,
                   source_note=:source_note, updated_at=:updated_at WHERE id=:id""",
                {**item, "id": template_id, "updated_at": utc_now()},
            )
            self.write_admin_log(connection, int(staff["id"]), "UPDATE", "POSTER_TEMPLATE", template_id, item)
        self.send_json({"id": template_id, **item})

    def admin_delete_poster_template(self, template_id: int) -> None:
        staff = self.require_staff({"ADMIN"})
        with database() as connection:
            existing = connection.execute(
                "SELECT * FROM poster_templates WHERE id=?", (template_id,)
            ).fetchone()
            if not existing:
                raise ApiError("POSTER_TEMPLATE_NOT_FOUND", "海报模板不存在", HTTPStatus.NOT_FOUND)
            connection.execute("DELETE FROM poster_templates WHERE id=?", (template_id,))
            self.write_admin_log(
                connection,
                int(staff["id"]),
                "REMOVE",
                "POSTER_TEMPLATE",
                template_id,
                {"name": existing["name"], "imageUrl": existing["image_url"], "assetRetained": True},
            )
        self.send_json({"id": template_id, "removed": True})

    def admin_list_configs(self) -> None:
        self.require_staff({"ADMIN"})
        with database() as connection:
            rows = [dict(row) for row in connection.execute("SELECT * FROM system_configs ORDER BY config_key")]
        rows = [row for row in rows if row["config_key"] not in {"mini_home_title", "mini_home_video_section_title"}]
        for row in rows:
            row["default_value"] = CONFIG_DEFAULT_VALUES.get(row["config_key"], "")
        self.send_json({"items": rows})

    def admin_update_configs(self, body: dict) -> None:
        staff = self.require_staff({"ADMIN"})
        values = body.get("values", {})
        numeric_allowed = {
            "watch_speed_enabled": (0, 1),
            "watch_reward_interval_seconds": (30, 86400), "watch_reward_points": (1, 10000),
            "profile_completion_points": (0,100000), "invite_qualification_points": (1,100000), "invite_batch_size": (1,10000), "invite_batch_points": (0,100000),
            "invite_inviter_coins": (0, 100000), "pickup_valid_days": (1, 90), "invite_inviter_points": (0, 100000),
            "invite_invitee_points": (0, 100000),
        }
        text_allowed = {
            "mini_activity_rules": 10000,
            "mini_brand_name": 30,
            "admin_description_dashboard": 200,
            "admin_description_gifts": 200,
            "admin_description_invites": 200,
            "admin_description_members": 200,
            "admin_description_system": 200,
            "admin_description_videos": 200,
            "admin_description_watch": 200,
            "customer_service_phone": 30,
            "mini_home_subtitle": 80,
            "mini_home_gift_section_title": 20,
            "mini_home_background_url": 500,
            "mini_videos_title": 30,
            "mini_videos_subtitle": 80,
            "mini_videos_background_url": 500,
            "mini_exchange_subtitle": 80,
            "mini_exchange_background_url": 500,
            "mini_invite_share_title": 80,
            "mini_profile_background_url": 500,
        }
        if not isinstance(values, dict) or not values:
            raise ApiError("INVALID_CONFIG", "没有可更新的配置")
        normalized = {}
        for key, raw in values.items():
            if key not in numeric_allowed and key not in text_allowed:
                raise ApiError("INVALID_CONFIG", f"不允许修改配置：{key}")
            if key in numeric_allowed:
                number = int(raw); low, high = numeric_allowed[key]
                if number < low or number > high:
                    raise ApiError("INVALID_CONFIG", f"配置 {key} 超出安全范围")
                normalized[key] = str(number)
            else:
                text = str(raw).strip()
                if len(text) > text_allowed[key]:
                    raise ApiError("INVALID_CONFIG", f"配置 {key} 内容过长")
                if key.endswith("_background_url") and text:
                    # Built-in images are also returned by existing appearance settings.
                    # Only accept a real image directly in defaults, never arbitrary paths.
                    default_name = text.removeprefix("/media/defaults/")
                    builtin_image = (
                        text.startswith("/media/defaults/")
                        and re.fullmatch(r"[\w-]+\.(?:png|jpe?g|webp)", default_name, re.IGNORECASE)
                        and (MEDIA_ROOT / "defaults" / default_name).is_file()
                    )
                    if not builtin_image and not text.startswith(("/media/uploads/", "https://")):
                        label = {"mini_home_background_url": "首页", "mini_videos_background_url": "视频页",
                                 "mini_exchange_background_url": "兑换页", "mini_profile_background_url": "个人中心"}[key]
                        raise ApiError("INVALID_CONFIG", f"{label}背景图地址无效，请重新上传图片或恢复默认图")
                normalized[key] = text
        with database() as connection:
            connection.execute("BEGIN IMMEDIATE")
            for key, value in normalized.items():
                connection.execute(
                    "UPDATE system_configs SET config_value=?, updated_at=? WHERE config_key=?",
                    (value, utc_now(), key),
                )
            affected = 0
            if {"watch_reward_interval_seconds", "watch_reward_points"} & normalized.keys():
                affected = synchronize_reward_rules(connection, config_int(connection, "watch_reward_interval_seconds", 30), config_int(connection, "watch_reward_points", 1))
            self.write_admin_log(connection, int(staff["id"]), "UPDATE", "CONFIG", "business", {**normalized, "rewardVideosUpdated": affected})
        self.send_json({"values": normalized, "rewardVideosUpdated": affected})

    def admin_list_logs(self) -> None:
        self.require_staff({"ADMIN"})
        with database() as connection:
            rows = [
                dict(row)
                for row in connection.execute(
                    """SELECT l.*, s.display_name, s.username FROM admin_operation_logs l
                       JOIN staff_users s ON s.id=l.staff_id ORDER BY l.id DESC LIMIT 300"""
                )
            ]
        self.send_json({"items": rows})

    def update_own_staff_account(self, body):
        staff = self.require_staff()
        username = str(body.get('username', staff['username'])).strip().lower()
        password = str(body.get('newPassword', ''))
        if not re.fullmatch(r'[a-z0-9_.-]{3,32}', username):
            raise ApiError('INVALID_STAFF','账号需为3至32位字母、数字、点、横线或下划线')
        if password and not 9 <= len(password) <= 128:
            raise ApiError('INVALID_STAFF','新密码至少需要9位')
        with database() as connection:
            connection.execute('BEGIN IMMEDIATE')
            current = connection.execute('SELECT * FROM staff_users WHERE id=?',(staff['id'],)).fetchone()
            if not hmac.compare_digest(password_hash(str(body.get('currentPassword','')),current['password_salt']),current['password_hash']):
                raise ApiError('INVALID_PASSWORD','当前密码不正确',HTTPStatus.FORBIDDEN)
            if connection.execute('SELECT 1 FROM staff_users WHERE username=? AND id!=?',(username,staff['id'])).fetchone():
                raise ApiError('STAFF_EXISTS','该登录账号已被使用',HTTPStatus.CONFLICT)
            salt = secrets.token_hex(16) if password else current['password_salt']
            hashed = password_hash(password,salt) if password else current['password_hash']
            connection.execute('UPDATE staff_users SET username=?,password_salt=?,password_hash=? WHERE id=?',(username,salt,hashed,staff['id']))
            connection.execute('DELETE FROM staff_sessions WHERE staff_id=?',(staff['id'],))
            self.write_admin_log(connection,staff['id'],'UPDATE','STAFF_ACCOUNT',staff['id'],{'username':username,'passwordChanged':bool(password)})
        self.send_json({'updated':True,'requiresLogin':True})

    def resolve_staff_member(self, body):
        if not body.get('memberId'):
            return body
        with database() as connection:
            user = connection.execute("SELECT * FROM users WHERE id=? AND status='ACTIVE'", (body['memberId'],)).fetchone()
            if not user or not user['wechat_openid']:
                raise ApiError('MEMBER_NOT_FOUND', '请选择已登录小程序的有效用户')
            duplicate = connection.execute('SELECT id FROM staff_users WHERE wechat_openid=?', (user['wechat_openid'],)).fetchone()
            if duplicate and int(body.get('staffId') or 0) != duplicate['id']:
                raise ApiError('STAFF_EXISTS', '该用户已关联工作人员账号，请编辑原账号', HTTPStatus.CONFLICT)
            return {**body, 'wechatOpenid': user['wechat_openid'], 'wechatName': user['name'], 'wechatAvatarUrl': user['avatar_url'], 'wechatMobile': user['mobile']}

    def staff_wechat_login(self):
        user = self.require_user()
        with database() as connection:
            row = connection.execute("SELECT u.*,s.name AS store_name FROM staff_users u LEFT JOIN stores s ON s.id=u.store_id WHERE u.wechat_openid=? AND u.status='ACTIVE'", (user['wechat_openid'],)).fetchone()
            if not row:
                raise ApiError('NOT_STAFF', '当前微信未关联工作人员账号，可使用账号密码登录', HTTPStatus.FORBIDDEN)
            token = secrets.token_urlsafe(32)
            expires = (datetime.now(timezone.utc)+timedelta(hours=SESSION_HOURS)).isoformat(timespec='seconds')
            connection.execute('INSERT INTO staff_sessions (token_hash,staff_id,expires_at) VALUES (?,?,?)', (token_hash(token),row['id'],expires))
            self.write_admin_log(connection,row['id'],'LOGIN','SESSION','wechat')
        self.send_json({'token':token,'expiresAt':expires,'staff':{'id':row['id'],'username':row['username'],'displayName':row['display_name'],'role':row['role'],'storeId':row['store_id'],'storeName':row['store_name']}})

    def staff_pickup_preview(self, body):
        staff = self.require_staff()
        code = str(body.get('voucherCode','')).strip().upper()
        if not code:
            raise ApiError('VOUCHER_INVALID','请输入领取凭证')
        with database() as connection:
            connection.execute('BEGIN IMMEDIATE')
            expire_due_pickups(connection)
            row = connection.execute('SELECT p.*,g.name AS gift_name,s.name AS store_name FROM pickup_requests p JOIN gifts g ON g.id=p.gift_id JOIN stores s ON s.id=p.store_id WHERE p.voucher_code=?', (code,)).fetchone()
            if not row or (body.get('pickupId') and int(body['pickupId']) != row['id']):
                raise ApiError('VOUCHER_INVALID','领取凭证不存在',HTTPStatus.NOT_FOUND)
            if staff['role']=='STORE_VERIFIER' and row['store_id'] != staff['store_id']:
                raise ApiError('FORBIDDEN','只能查看所属门店的领取凭证',HTTPStatus.FORBIDDEN)
            if row['status'] not in {'WAIT_CONTACT','WAIT_ARRIVAL'}:
                raise ApiError('PICKUP_STATE_CONFLICT','凭证已使用、取消或过期',HTTPStatus.CONFLICT)
        self.send_json({'id':row['id'],'giftName':row['gift_name'],'storeName':row['store_name'],'contactName':row['contact_name'],'voucherCode':row['voucher_code'],'status':row['status']})

    def admin_list_staff(self) -> None:
        self.require_staff({"ADMIN"})
        with database() as connection:
            rows = [
                dict(row)
                for row in connection.execute(
                    """SELECT u.id, u.username, u.display_name, u.wechat_openid, u.wechat_name,
                              u.wechat_avatar_url, u.wechat_mobile, u.role, u.store_id, u.status,
                              s.name AS store_name, u.created_at FROM staff_users u
                       LEFT JOIN stores s ON s.id=u.store_id ORDER BY u.id"""
                )
            ]
            stores = [dict(row) for row in connection.execute(
                "SELECT id, name, status FROM stores WHERE status='ACTIVE' ORDER BY id"
            )]
        self.send_json({"items": rows, "stores": stores})

    def admin_create_staff(self, body: dict) -> None:
        operator = self.require_staff({"ADMIN"})
        body = self.resolve_staff_member(body)
        username = str(body.get("username", "")).strip().lower()
        display_name = str(body.get("displayName", "")).strip()
        wechat_openid = str(body.get("wechatOpenid", "")).strip() or None
        wechat_name = str(body.get("wechatName", "")).strip()
        wechat_avatar_url = str(body.get("wechatAvatarUrl", "")).strip()
        wechat_mobile = str(body.get("wechatMobile", "")).strip()
        password = str(body.get("initialPassword", ""))
        role = str(body.get("role", "STORE_VERIFIER")).strip().upper()
        if role not in {"ADMIN", "STORE_VERIFIER"}:
            raise ApiError("INVALID_STAFF", "员工角色只能是管理员或门店核销员")
        try:
            store_id = int(body.get("storeId", 0)) if body.get("storeId") not in {None, ""} else 0
        except (TypeError, ValueError) as exc:
            raise ApiError("INVALID_STAFF", "所属门店编号不正确") from exc
        store_id = store_id or None
        if role == "ADMIN":
            store_id = None
        if not re.fullmatch(r"[a-z0-9_.-]{3,32}", username):
            raise ApiError("INVALID_STAFF", "账号需为3至32位字母、数字、点、横线或下划线")
        if not display_name or len(display_name) > 50:
            raise ApiError("INVALID_STAFF", "请填写50字以内的员工姓名")
        if any(len(value or "") > limit for value, limit in [(wechat_openid, 100), (wechat_name, 50), (wechat_avatar_url, 500), (wechat_mobile, 30)]):
            raise ApiError("INVALID_STAFF", "工作人员微信资料长度不正确")
        if len(password) < 9 or len(password) > 128:
            raise ApiError("INVALID_STAFF", "初始密码至少需要9位")
        salt = secrets.token_hex(16)
        with database() as connection:
            if role == "STORE_VERIFIER" and store_id and not connection.execute("SELECT 1 FROM stores WHERE id=? AND status='ACTIVE'", (store_id,)).fetchone():
                raise ApiError("STORE_NOT_FOUND", "所选门店不存在或已停用", HTTPStatus.NOT_FOUND)
            try:
                cursor = connection.execute(
                    """INSERT INTO staff_users
                       (username, password_salt, password_hash, display_name, wechat_openid,
                        wechat_name, wechat_avatar_url, wechat_mobile, role, store_id, status)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'ACTIVE')""",
                    (username, salt, password_hash(password, salt), display_name, wechat_openid,
                     wechat_name, wechat_avatar_url, wechat_mobile, role, store_id),
                )
            except sqlite3.IntegrityError as exc:
                raise ApiError("STAFF_EXISTS", "该后台账号已存在", HTTPStatus.CONFLICT) from exc
            staff_id = int(cursor.lastrowid)
            requested_status = str(body.get('status','ACTIVE'))
            if requested_status not in {'ACTIVE','DISABLED'}:
                raise ApiError('INVALID_STAFF','工作人员状态不正确')
            connection.execute('UPDATE staff_users SET status=? WHERE id=?', (requested_status,staff_id))
            self.write_admin_log(
                connection, int(operator["id"]), "CREATE", "STAFF", staff_id,
                {"username": username, "displayName": display_name, "role": role, "storeId": store_id},
            )
            row = dict(connection.execute(
                """SELECT u.id, u.username, u.display_name, u.wechat_openid, u.wechat_name,
                          u.wechat_avatar_url, u.wechat_mobile, u.role, u.store_id, u.status,
                          s.name AS store_name, u.created_at FROM staff_users u
                   LEFT JOIN stores s ON s.id=u.store_id WHERE u.id=?""",
                (staff_id,),
            ).fetchone())
        self.send_json(row, HTTPStatus.CREATED)

    def admin_update_staff(self, staff_id: int, body: dict) -> None:
        operator = self.require_staff({"ADMIN"})
        body = self.resolve_staff_member({**body, 'staffId':staff_id})
        requested_status = str(body.get("status", "")).strip().upper()
        requested_role = str(body.get("role", "")).strip().upper()
        with database() as connection:
            connection.execute("BEGIN IMMEDIATE")
            target = connection.execute("SELECT * FROM staff_users WHERE id=?", (staff_id,)).fetchone()
            if not target:
                raise ApiError("STAFF_NOT_FOUND", "后台账号不存在", HTTPStatus.NOT_FOUND)
            status = requested_status or str(target["status"])
            role = requested_role or str(target["role"])
            if status not in {"ACTIVE", "DISABLED"} or role not in {"ADMIN", "STORE_VERIFIER"}:
                raise ApiError("INVALID_STAFF", "员工状态或角色不正确")
            if staff_id == int(operator["id"]) and (status != "ACTIVE" or role != "ADMIN"):
                raise ApiError("FORBIDDEN", "不能停用或转出当前正在使用的管理员账号", HTTPStatus.FORBIDDEN)
            store_id = target["store_id"]
            if role == "STORE_VERIFIER":
                try:
                    store_id = int(body.get("storeId", store_id) or 0) or None
                except (TypeError, ValueError) as exc:
                    raise ApiError("INVALID_STAFF", "所属门店编号不正确") from exc
                if store_id and not connection.execute("SELECT 1 FROM stores WHERE id=? AND status='ACTIVE'", (store_id,)).fetchone():
                    raise ApiError("STORE_NOT_FOUND", "所选门店不存在或已停用", HTTPStatus.NOT_FOUND)
            else:
                store_id = None
            display_name = str(body.get("displayName", target["display_name"])).strip()
            wechat_openid = str(body.get("wechatOpenid", target["wechat_openid"] or "")).strip() or None
            wechat_name = str(body.get("wechatName", target["wechat_name"] or "")).strip()
            wechat_avatar_url = str(body.get("wechatAvatarUrl", target["wechat_avatar_url"] or "")).strip()
            wechat_mobile = str(body.get("wechatMobile", target["wechat_mobile"] or "")).strip()
            if not display_name or len(display_name) > 50 or any(len(value or "") > limit for value, limit in [(wechat_openid, 100), (wechat_name, 50), (wechat_avatar_url, 500), (wechat_mobile, 30)]):
                raise ApiError("INVALID_STAFF", "工作人员资料长度不正确")
            leaving_admin = str(target["role"]) == "ADMIN" and (role != "ADMIN" or status != "ACTIVE")
            if leaving_admin:
                active_admins = connection.execute(
                    "SELECT COUNT(*) FROM staff_users WHERE role='ADMIN' AND status='ACTIVE'"
                ).fetchone()[0]
                if int(active_admins) <= 1:
                    raise ApiError("LAST_ADMIN", "系统至少需要保留一名启用中的管理员", HTTPStatus.CONFLICT)
            connection.execute(
                """UPDATE staff_users SET status=?, role=?, store_id=?, display_name=?,
                   wechat_openid=?, wechat_name=?, wechat_avatar_url=?, wechat_mobile=? WHERE id=?""",
                (status, role, store_id, display_name, wechat_openid, wechat_name, wechat_avatar_url, wechat_mobile, staff_id),
            )
            new_password = str(body.get('newPassword', ''))
            username = str(body.get('username', target['username'])).strip().lower()
            if not re.fullmatch(r'[a-z0-9_.-]{3,32}', username):
                raise ApiError('INVALID_STAFF', '账号需为3至32位字母、数字、点、横线或下划线')
            if connection.execute('SELECT 1 FROM staff_users WHERE username=? AND id!=?', (username,staff_id)).fetchone():
                raise ApiError('STAFF_EXISTS', '该账号已存在', HTTPStatus.CONFLICT)
            connection.execute('UPDATE staff_users SET username=? WHERE id=?', (username,staff_id))
            if new_password:
                if not 9 <= len(new_password) <= 128:
                    raise ApiError('INVALID_STAFF', '新密码至少需要9位')
                salt = secrets.token_hex(16)
                connection.execute('UPDATE staff_users SET password_salt=?,password_hash=? WHERE id=?', (salt,password_hash(new_password,salt),staff_id))
            if new_password or username != target['username'] or store_id != target['store_id'] or wechat_openid != target['wechat_openid'] or status == "DISABLED" or role != str(target["role"]):
                connection.execute("DELETE FROM staff_sessions WHERE staff_id=?", (staff_id,))
            self.write_admin_log(
                connection, int(operator["id"]), "UPDATE", "STAFF", staff_id,
                {"status": status, "role": role, "storeId": store_id},
            )
            row = dict(connection.execute(
                """SELECT u.id, u.username, u.display_name, u.wechat_openid, u.wechat_name,
                          u.wechat_avatar_url, u.wechat_mobile, u.role, u.store_id, u.status,
                          s.name AS store_name, u.created_at FROM staff_users u
                   LEFT JOIN stores s ON s.id=u.store_id WHERE u.id=?""",
                (staff_id,),
            ).fetchone())
        self.send_json(row)

    def save_watch_position(self, body: dict) -> None:
        user_id = self.current_user_id(body)
        position = float(body.get("positionSeconds", 0))
        with database() as connection:
            session = connection.execute("SELECT * FROM watch_sessions WHERE token=? AND user_id=? AND status='ACTIVE'", (str(body.get("sessionToken", "")), user_id)).fetchone()
            if not session:
                raise ApiError("WATCH_SESSION_INVALID", "观看会话无效", HTTPStatus.CONFLICT)
            video = connection.execute("SELECT * FROM videos WHERE id=? AND status='PUBLISHED' AND deleted_at IS NULL", (session["video_id"],)).fetchone()
            if not video or not math.isfinite(position) or position < 0 or position > video["duration_seconds"] + 1:
                raise ApiError("INVALID_POSITION", "播放位置无效")
            connection.execute("INSERT OR IGNORE INTO watch_progress(user_id,video_id) VALUES (?,?)", (user_id, video["id"]))
            connection.execute("UPDATE watch_progress SET position_seconds=?, completed=?, last_watched_at=? WHERE user_id=? AND video_id=?", (min(position,video["duration_seconds"]), int(bool(body.get("ended")) and position >= video["duration_seconds"]-1), utc_now(), user_id, video["id"]))
            if body.get("ended") and position >= video["duration_seconds"]-1:
                connection.execute("UPDATE watch_progress SET reward_closed=1 WHERE user_id=? AND video_id=?", (user_id, video["id"]))
            if body.get("rebase"):
                connection.execute("UPDATE watch_sessions SET last_position_seconds=?,last_heartbeat_at=?,heartbeat_count=0 WHERE token=?", (position,time.time(),session["token"]))
        self.send_json({"ok": True})

    def create_watch_session(self, body: dict) -> None:
        user_id = self.current_user_id(body)
        video_id = int(body.get("videoId", 0))
        token = str(uuid.uuid4())
        with database() as connection:
            connection.execute("BEGIN IMMEDIATE")
            if daily_watch_seconds(connection, user_id) >= 7200 and not learning_rules_enabled(connection):
                raise ApiError("DAILY_WATCH_LIMIT", "今天已观看2小时，请明天再来学习", HTTPStatus.CONFLICT)
            if not connection.execute("SELECT 1 FROM users WHERE id = ?", (user_id,)).fetchone():
                raise ApiError("USER_NOT_FOUND", "用户不存在", HTTPStatus.NOT_FOUND)
            if not connection.execute(
                "SELECT 1 FROM videos WHERE id = ? AND status = 'PUBLISHED' AND deleted_at IS NULL",
                (video_id,),
            ).fetchone():
                raise ApiError("VIDEO_UNAVAILABLE", "视频不存在", HTTPStatus.NOT_FOUND)
            position = float(body.get("positionSeconds", 0))
            duration = connection.execute("SELECT duration_seconds FROM videos WHERE id=?", (video_id,)).fetchone()[0]
            if not math.isfinite(position) or position < 0 or position > duration:
                raise ApiError("INVALID_POSITION", "播放位置无效")
            connection.execute("UPDATE watch_sessions SET status='CLOSED' WHERE user_id=?", (user_id,))
            connection.execute(
                """INSERT INTO watch_sessions
                   (token, user_id, video_id, last_heartbeat_at, last_position_seconds) VALUES (?, ?, ?, ?, ?)""",
                (token, user_id, video_id, time.time(), position),
            )
            connection.execute("UPDATE videos SET view_count = view_count + 1 WHERE id = ?", (video_id,))
            speed_enabled = bool(config_int(connection, "watch_speed_enabled", 0))
        self.send_json({"sessionToken": token, "heartbeatIntervalSeconds": 5, "speedEnabled": speed_enabled}, HTTPStatus.CREATED)

    def confirm_watch_attention(self, body):
        user_id = self.current_user_id(body)
        with database() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute("SELECT * FROM watch_attention WHERE user_id=?", (user_id,)).fetchone()
            if not row or not row["challenge"] or not hmac.compare_digest(row["challenge"], str(body.get("challenge", ""))):
                raise ApiError("ATTENTION_CHALLENGE_INVALID", "确认已失效，请重新播放", HTTPStatus.CONFLICT)
            connection.execute("UPDATE watch_attention SET seconds=0,challenge='' WHERE user_id=?", (user_id,))
            connection.execute("UPDATE watch_sessions SET status='CLOSED' WHERE user_id=?", (user_id,))
        self.send_json({"ok": True})

    def submit_watch_heartbeat(self, body: dict) -> None:
        user_id = self.current_user_id(body)
        token = str(body.get("sessionToken", ""))
        request_key = str(body.get("requestId", ""))
        position = float(body.get("positionSeconds", 0))
        if not request_key:
            raise ApiError("REQUEST_ID_REQUIRED", "缺少防重复请求编号")
        with database() as connection:
            connection.execute("BEGIN IMMEDIATE")
            session = connection.execute(
                "SELECT * FROM watch_sessions WHERE token = ? AND status = 'ACTIVE'", (token,)
            ).fetchone()
            if not session or int(session["user_id"]) != user_id:
                raise ApiError("WATCH_SESSION_INVALID", "观看会话不存在或已结束", HTTPStatus.CONFLICT)
            replay = replay_idempotent(connection, "USER", int(session["user_id"]), "watch-heartbeat", request_key)
            if replay is not None:
                connection.rollback()
                self.send_json(replay)
                return
            rate = float(body.get("playbackRate", 0))
            if not math.isfinite(position) or not body.get("playing") or not body.get("pageVisible") or rate not in (1, 1.25, 1.5, 2):
                raise ApiError("WATCH_HEARTBEAT_REJECTED", "暂停、离开页面或不支持的倍速不计时", HTTPStatus.UNPROCESSABLE_ENTITY)
            if rate != 1 and not config_int(connection, "watch_speed_enabled", 0):
                raise ApiError("WATCH_SPEED_DISABLED", "当前已关闭倍速，请使用正常速度播放", HTTPStatus.CONFLICT)
            if daily_watch_seconds(connection, user_id) >= 7200 and not learning_rules_enabled(connection):
                raise ApiError("DAILY_WATCH_LIMIT", "今天已观看2小时，请明天再来学习", HTTPStatus.CONFLICT)
            connection.execute("INSERT OR IGNORE INTO watch_attention(user_id) VALUES (?)", (user_id,))
            attention = connection.execute("SELECT * FROM watch_attention WHERE user_id=?", (user_id,)).fetchone()
            if attention["seconds"] >= 600:
                challenge = attention["challenge"] or secrets.token_urlsafe(24)
                connection.execute("UPDATE watch_attention SET challenge=? WHERE user_id=?", (challenge, user_id))
                connection.commit()
                self.send_json({"code": "WATCH_ATTENTION_REQUIRED", "message": "已连续观看10分钟，请确认继续学习", "challenge": challenge}, HTTPStatus.CONFLICT)
                return
            elapsed = time.time() - float(session["last_heartbeat_at"])
            position_delta = position - float(session["last_position_seconds"])
            video = connection.execute("SELECT * FROM videos WHERE id=? AND status='PUBLISHED' AND deleted_at IS NULL", (session['video_id'],)).fetchone()
            if not video: raise ApiError('VIDEO_UNAVAILABLE', '视频不存在或已下架', HTTPStatus.NOT_FOUND)
            final_tick = learning_rules_enabled(connection) and body.get('ended') is True and abs(position-int(video['duration_seconds'])) < .01
            minimum_elapsed, minimum_delta = (.05, .01) if final_tick else (4.5, 4*rate)
            if elapsed < minimum_elapsed or elapsed > 12 or position_delta < minimum_delta or position_delta > min(elapsed + 1.5, 7) * rate:
                connection.execute("UPDATE watch_sessions SET last_position_seconds=?,last_heartbeat_at=?,heartbeat_count=0 WHERE token=?", (position,time.time(),token))
                connection.commit()
                raise ApiError("WATCH_HEARTBEAT_REJECTED", "心跳间隔或播放位置异常", HTTPStatus.UNPROCESSABLE_ENTITY)
            remaining_daily = max(0, 7200-daily_watch_seconds(connection, user_id))
            # One active session per user; repeats also consume the daily viewing allowance.
            day = watch_day()
            connection.execute("INSERT INTO daily_watch_usage(user_id,day,seconds) VALUES (?,?,?) ON CONFLICT(user_id,day) DO UPDATE SET seconds=MIN(7200,seconds+excluded.seconds)", (user_id,day,min(7200-daily_watch_seconds(connection,user_id),max(1,round(elapsed)))))
            connection.execute("UPDATE watch_attention SET seconds=seconds+? WHERE user_id=?", (min(7,max(1,int(elapsed))), user_id))
            tick_no = max(1, math.ceil(position/5) if final_tick else int(position//5))
            credit_seconds = 5
            if final_tick:
                credit_seconds = int(video['duration_seconds']) % 5 or 5
                if not session['heartbeat_count'] or rate != 1:
                    credit_seconds = min(credit_seconds, max(0,int(position_delta/rate)))
            credit_seconds = min(credit_seconds, remaining_daily)
            if credit_seconds > 0:
                result = apply_watch_tick(connection, int(session["user_id"]), int(session["video_id"]), tick_no, credit_seconds)
            else:
                row = connection.execute('SELECT * FROM videos WHERE id=?', (session['video_id'],)).fetchone()
                progress = connection.execute('SELECT * FROM watch_progress WHERE user_id=? AND video_id=?', (user_id,row['id'])).fetchone()
                result = {'acceptedSeconds':0,'awardedPoints':0,'rewardProgress':reward_progress(row,progress)}
            if learning_rules_enabled(connection):
                row = connection.execute('SELECT * FROM videos WHERE id=?', (session['video_id'],)).fetchone()
                result['quizState'] = {key:value for key,value in video_quiz_state(connection,row,user_id).items() if key != 'questions'}
            connection.execute(
                "UPDATE watch_sessions SET last_position_seconds = ?, last_heartbeat_at = ?, heartbeat_count=heartbeat_count+1 WHERE token = ?",
                (position, time.time(), token),
            )
            result["dailyWatchSeconds"] = daily_watch_seconds(connection, user_id)
            result["dailyLimitReached"] = result["dailyWatchSeconds"] >= 7200
            save_idempotent(connection, "USER", int(session["user_id"]), "watch-heartbeat", request_key, result)
            connection.commit()
        self.send_json(result)

    def dev_watch_step(self, body: dict) -> None:
        user_id = self.current_user_id(body)
        video_id = int(body.get("videoId", 0))
        request_key = str(body.get("requestId", ""))
        if not request_key:
            raise ApiError("REQUEST_ID_REQUIRED", "缺少防重复请求编号")
        with database() as connection:
            connection.execute("BEGIN IMMEDIATE")
            replay = replay_idempotent(connection, "USER", user_id, "dev-watch-step", request_key)
            if replay is not None:
                connection.rollback()
                self.send_json(replay)
                return
            tick_row = connection.execute(
                "SELECT COALESCE(MAX(tick_no), 0) + 1 FROM watch_ticks WHERE user_id = ? AND video_id = ?",
                (user_id, video_id),
            ).fetchone()
            result = apply_watch_tick(connection, user_id, video_id, int(tick_row[0]))
            save_idempotent(connection, "USER", user_id, "dev-watch-step", request_key, result)
            connection.commit()
        self.send_json(result)

    def create_pickup(self, body: dict) -> None:
        user_id = self.current_user_id(body)
        gift_id = int(body.get("giftId", 0))
        store_id = int(body.get("storeId", 0))
        request_key = str(body.get("requestId", ""))
        contact_name = str(body.get("contactName", "")).strip()
        contact_mobile = str(body.get("contactMobile", "")).strip()
        if body.get("privacyConsent") is not True:
            raise ApiError("PRIVACY_CONSENT_REQUIRED", "请先阅读并同意隐私保护指引")
        if not request_key or not contact_name or len(contact_mobile) < 6:
            raise ApiError("INVALID_PICKUP_INPUT", "请填写联系人、手机号和请求编号")
        with database() as connection:
            connection.execute("BEGIN IMMEDIATE")
            expire_due_pickups(connection)
            replay = replay_idempotent(connection, "USER", user_id, "create-pickup", request_key)
            if replay is not None:
                connection.rollback()
                self.send_json(replay, HTTPStatus.CREATED)
                return
            gift = connection.execute("SELECT * FROM gifts WHERE id = ? AND status = 'ACTIVE'", (gift_id,)).fetchone()
            store = connection.execute("SELECT * FROM stores WHERE id = ? AND status = 'ACTIVE'", (store_id,)).fetchone()
            inventory = connection.execute(
                "SELECT * FROM store_gift_inventory WHERE store_id = ? AND gift_id = ?",
                (store_id, gift_id),
            ).fetchone()
            if not gift:
                raise ApiError("GIFT_UNAVAILABLE", "礼品不存在或已下架", HTTPStatus.NOT_FOUND)
            if not store:
                raise ApiError("STORE_NOT_FOUND", "所选门店不存在或已停用", HTTPStatus.NOT_FOUND)
            if not inventory or int(inventory["available_quantity"]) <= 0:
                raise ApiError("INVENTORY_NOT_AVAILABLE", "您选择的门店暂时没有库存", HTTPStatus.CONFLICT)
            # 领取表单是用户实际填写联系方式的入口。把手机号同步到会员档案，
            # 后台会员列表即可直接查看；已存在的实名资料不被联系人姓名覆盖。
            connection.execute(
                """UPDATE users SET mobile=?,
                   name=CASE WHEN trim(COALESCE(name, ''))='' OR name='微信用户' THEN ? ELSE name END
                   WHERE id=?""",
                (contact_mobile, contact_name, user_id),
            )
            request_no = f"PU{datetime.now().strftime('%m%d%H%M%S')}{secrets.randbelow(1000):03d}"
            voucher = secrets.token_hex(8).upper()
            add_points(
                connection,
                user_id,
                -int(gift["points_cost"]),
                "PICKUP_DEBIT",
                f"pickup:{request_no}:debit",
                f"申请到店领取：{gift['name']}",
            )
            add_coins(connection, user_id, -int(gift["coins_cost"]), "PICKUP_DEBIT", f"pickup:{request_no}:debit", f"申请到店领取：{gift['name']}")
            connection.execute(
                """UPDATE store_gift_inventory
                   SET available_quantity = available_quantity - 1,
                       locked_quantity = locked_quantity + 1
                   WHERE store_id = ? AND gift_id = ?""",
                (store_id, gift_id),
            )
            expires_at = (
                datetime.now(timezone.utc)
                + timedelta(days=config_int(connection, "pickup_valid_days", 7))
            ).isoformat(timespec="seconds")
            cursor = connection.execute(
                """INSERT INTO pickup_requests
                   (request_no, user_id, gift_id, store_id, contact_name, contact_mobile,
                    contact_consent_at, points_cost, coins_cost, voucher_code, expires_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    request_no,
                    user_id,
                    gift_id,
                    store_id,
                    contact_name,
                    contact_mobile,
                    utc_now(),
                    int(gift["points_cost"]),
                    int(gift["coins_cost"]),
                    voucher,
                    expires_at,
                ),
            )
            pickup_id = int(cursor.lastrowid)
            connection.execute(
                """INSERT INTO pickup_status_logs
                   (pickup_id, from_status, to_status, operator_type, remark)
                   VALUES (?, NULL, 'WAIT_CONTACT', 'USER', '用户提交到店领取申请')""",
                (pickup_id,),
            )
            connection.execute(
                "INSERT INTO store_leads (pickup_id, store_id, user_id) VALUES (?, ?, ?)",
                (pickup_id, store_id, user_id),
            )
            response = {
                "id": pickup_id,
                "requestNo": request_no,
                "voucherCode": voucher,
                "status": "WAIT_CONTACT",
                "expiresAt": expires_at,
            }
            save_idempotent(connection, "USER", user_id, "create-pickup", request_key, response)
            connection.commit()
        self.send_json(response, HTTPStatus.CREATED)

    def cancel_pickup(self, pickup_id: int, body: dict) -> None:
        user_id = self.current_user_id(body)
        request_key = str(body.get("requestId", ""))
        if not request_key:
            raise ApiError("REQUEST_ID_REQUIRED", "缺少防重复请求编号")
        with database() as connection:
            connection.execute("BEGIN IMMEDIATE")
            expire_due_pickups(connection)
            replay = replay_idempotent(connection, "USER", user_id, "cancel-pickup", request_key)
            if replay is not None:
                connection.rollback()
                self.send_json(replay)
                return
            pickup = connection.execute(
                "SELECT * FROM pickup_requests WHERE id = ? AND user_id = ?", (pickup_id, user_id)
            ).fetchone()
            if not pickup:
                raise ApiError("PICKUP_NOT_FOUND", "领取申请不存在", HTTPStatus.NOT_FOUND)
            if pickup["status"] not in {"WAIT_CONTACT", "WAIT_ARRIVAL"}:
                raise ApiError("PICKUP_STATE_CONFLICT", "当前状态不能取消", HTTPStatus.CONFLICT)
            add_points(
                connection,
                user_id,
                int(pickup["points_cost"]),
                "PICKUP_REFUND",
                f"pickup:{pickup['request_no']}:refund",
                "取消到店领取，退回积分",
            )
            add_coins(
                connection,
                user_id,
                int(pickup["coins_cost"]),
                "PICKUP_REFUND",
                f"pickup:{pickup['request_no']}:refund",
                "取消到店领取，退回金币",
            )
            connection.execute(
                """UPDATE store_gift_inventory
                   SET available_quantity = available_quantity + 1,
                       locked_quantity = locked_quantity - 1
                   WHERE store_id = ? AND gift_id = ?""",
                (pickup["store_id"], pickup["gift_id"]),
            )
            connection.execute(
                "UPDATE pickup_requests SET status = 'CANCELLED', updated_at = ? WHERE id = ?",
                (utc_now(), pickup_id),
            )
            connection.execute(
                """INSERT INTO pickup_status_logs
                   (pickup_id, from_status, to_status, operator_type, remark)
                   VALUES (?, ?, 'CANCELLED', 'USER', ?)""",
                (pickup_id, pickup["status"], str(body.get("reason", "用户取消"))),
            )
            response = {"id": pickup_id, "status": "CANCELLED", "refundedPoints": int(pickup["points_cost"])}
            save_idempotent(connection, "USER", user_id, "cancel-pickup", request_key, response)
            connection.commit()
        self.send_json(response)

    def staff_pickup_action(self, pickup_id: int, action: str, body: dict, staff: dict) -> None:
        staff_store_id = int(staff["store_id"] or 0) if staff["role"] == "STORE_VERIFIER" else None
        request_key = str(body.get("requestId", ""))
        if not request_key:
            raise ApiError("REQUEST_ID_REQUIRED", "缺少防重复请求编号")
        with database() as connection:
            connection.execute("BEGIN IMMEDIATE")
            expire_due_pickups(connection)
            replay = replay_idempotent(connection, "STAFF", int(staff["id"]), f"pickup-{action}", request_key)
            if replay is not None:
                connection.rollback()
                self.send_json(replay)
                return
            pickup = connection.execute("SELECT * FROM pickup_requests WHERE id = ?", (pickup_id,)).fetchone()
            if not pickup:
                raise ApiError("PICKUP_NOT_FOUND", "领取申请不存在", HTTPStatus.NOT_FOUND)
            if staff_store_id is not None and int(pickup["store_id"]) != staff_store_id:
                raise ApiError("FORBIDDEN", "门店人员只能处理本店申请", HTTPStatus.FORBIDDEN)
            if staff_store_id is None:
                staff_store_id = int(pickup["store_id"])

            if action == "contacted":
                if pickup["status"] != "WAIT_CONTACT":
                    raise ApiError("PICKUP_STATE_CONFLICT", "当前状态不能标记联系", HTTPStatus.CONFLICT)
                new_status = "WAIT_ARRIVAL"
                lead_status = "CONTACTED"
            elif action == "verify":
                if pickup["status"] not in {"WAIT_CONTACT", "WAIT_ARRIVAL"}:
                    raise ApiError("PICKUP_STATE_CONFLICT", "当前申请不能核销", HTTPStatus.CONFLICT)
                if str(body.get("voucherCode", "")) != pickup["voucher_code"]:
                    raise ApiError("VOUCHER_INVALID", "领取凭证不正确", HTTPStatus.CONFLICT)
                new_status = "PICKED_UP"
                lead_status = "ARRIVED"
                connection.execute(
                    """UPDATE store_gift_inventory
                       SET locked_quantity = locked_quantity - 1,
                           redeemed_quantity = redeemed_quantity + 1
                       WHERE store_id = ? AND gift_id = ?""",
                    (pickup["store_id"], pickup["gift_id"]),
                )
            else:
                if pickup["status"] not in {"WAIT_CONTACT", "WAIT_ARRIVAL"}:
                    raise ApiError("PICKUP_STATE_CONFLICT", "当前状态不能拒绝", HTTPStatus.CONFLICT)
                new_status = "REJECTED"
                lead_status = "CLOSED"
                add_points(
                    connection,
                    int(pickup["user_id"]),
                    int(pickup["points_cost"]),
                    "PICKUP_REFUND",
                    f"pickup:{pickup['request_no']}:refund",
                    "门店拒绝申请，退回积分",
                )
                add_coins(
                    connection,
                    int(pickup["user_id"]),
                    int(pickup["coins_cost"]),
                    "PICKUP_REFUND",
                    f"pickup:{pickup['request_no']}:refund",
                    "门店拒绝申请，退回金币",
                )
                connection.execute(
                    """UPDATE store_gift_inventory
                       SET available_quantity = available_quantity + 1,
                           locked_quantity = locked_quantity - 1
                       WHERE store_id = ? AND gift_id = ?""",
                    (pickup["store_id"], pickup["gift_id"]),
                )

            connection.execute(
                "UPDATE pickup_requests SET status = ?, updated_at = ? WHERE id = ?",
                (new_status, utc_now(), pickup_id),
            )
            connection.execute("UPDATE store_leads SET status = ? WHERE pickup_id = ?", (lead_status, pickup_id))
            connection.execute(
                """INSERT INTO pickup_status_logs
                   (pickup_id, from_status, to_status, operator_type, remark)
                   VALUES (?, ?, ?, 'STAFF', ?)""",
                (pickup_id, pickup["status"], new_status, str(body.get("remark", "门店处理"))),
            )
            self.write_admin_log(
                connection, int(staff["id"]), f"PICKUP_{action.upper()}", "PICKUP", pickup_id,
                {"from": pickup["status"], "to": new_status, "storeId": staff_store_id},
            )
            response = {"id": pickup_id, "status": new_status}
            save_idempotent(connection, "STAFF", int(staff["id"]), f"pickup-{action}", request_key, response)
            connection.commit()
        self.send_json(response)

    def create_invitee(self, body: dict) -> None:
        if not DEV_ENDPOINTS_ENABLED:
            raise ApiError("NOT_FOUND", "接口不存在", HTTPStatus.NOT_FOUND)
        inviter_id = self.current_user_id({"userId": body.get("inviterId", 0)})
        name = str(body.get("name", "李叔叔（受邀用户）")).strip() or "李叔叔（受邀用户）"
        request_key = str(body.get("requestId", ""))
        if not request_key:
            raise ApiError("REQUEST_ID_REQUIRED", "缺少防重复请求编号")
        with database() as connection:
            connection.execute("BEGIN IMMEDIATE")
            replay = replay_idempotent(connection, "USER", inviter_id, "create-invitee", request_key)
            if replay is not None:
                connection.rollback()
                self.send_json(replay, HTTPStatus.CREATED)
                return
            inviter = connection.execute("SELECT * FROM users WHERE id = ?", (inviter_id,)).fetchone()
            if not inviter:
                raise ApiError("USER_NOT_FOUND", "邀请人不存在", HTTPStatus.NOT_FOUND)
            cursor = connection.execute(
                "INSERT INTO users (name, invite_code, points) VALUES (?, ?, 0)",
                (name, secrets.token_hex(4).upper()),
            )
            invitee_id = int(cursor.lastrowid)
            invitation_cursor = connection.execute(
                "INSERT INTO invitations (inviter_user_id, invitee_user_id) VALUES (?, ?)",
                (inviter_id, invitee_id),
            )
            response = {
                "invitationId": int(invitation_cursor.lastrowid),
                "inviteeUserId": invitee_id,
                "status": "BOUND",
                "inviterCode": inviter["invite_code"],
            }
            save_idempotent(connection, "USER", inviter_id, "create-invitee", request_key, response)
            connection.commit()
        self.send_json(response, HTTPStatus.CREATED)

    def serve_static(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/admin" or parsed.path.startswith("/admin/"):
            static_root = ADMIN_ROOT
            relative = parsed.path.removeprefix("/admin").lstrip("/") or "index.html"
        elif parsed.path.startswith("/media/"):
            static_root = MEDIA_ROOT
            relative = parsed.path.removeprefix("/media").lstrip("/")
        elif parsed.path.startswith("/uploads/"):
            # Compatibility for records created before media URLs were namespaced.
            static_root = MEDIA_ROOT
            relative = parsed.path.removeprefix("/").lstrip("/")
        else:
            self.send_json(
                {"code": "NOT_FOUND", "message": "浏览器用户端已移除，请使用微信小程序"},
                HTTPStatus.NOT_FOUND,
            )
            return
        candidate = (static_root / relative).resolve()
        if static_root.resolve() not in candidate.parents and candidate != static_root.resolve():
            self.send_error(HTTPStatus.FORBIDDEN)
            return
        if oss_media.enabled() and parsed.path.startswith('/media/uploads/'):
            with database() as connection:
                cloud_url = oss_media.object_url(connection, oss_media.local_name(parsed.path))
            if cloud_url:
                self.send_response(HTTPStatus.FOUND)
                self.send_header('Location', cloud_url)
                self.send_header('Cache-Control', 'no-store')
                self.send_header('Content-Length', '0')
                self.end_headers()
                return
        if not candidate.is_file():
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        content_type = mimetypes.guess_type(candidate.name)[0] or "application/octet-stream"
        file_size = candidate.stat().st_size
        start, end = 0, file_size - 1
        range_header = self.headers.get("Range", "")
        partial = False
        if range_header:
            match = re.fullmatch(r"bytes=(\d*)-(\d*)", range_header.strip())
            if not match or (not match.group(1) and not match.group(2)):
                self.send_error(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                return
            if match.group(1):
                start = int(match.group(1))
                end = int(match.group(2)) if match.group(2) else file_size - 1
            else:
                suffix_length = int(match.group(2))
                start = max(0, file_size - suffix_length)
            end = min(end, file_size - 1)
            if start < 0 or start > end or start >= file_size:
                self.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                self.send_header("Content-Range", f"bytes */{file_size}")
                self.end_headers()
                return
            partial = True
        content_length = end - start + 1
        self.send_response(HTTPStatus.PARTIAL_CONTENT if partial else HTTPStatus.OK)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(content_length))
        self.send_header("Accept-Ranges", "bytes")
        if partial:
            self.send_header("Content-Range", f"bytes {start}-{end}/{file_size}")
        # 管理后台是带状态的单页应用；禁止浏览器继续使用旧的 HTML/JS/CSS，
        # 避免已部署的新栏目和交互被当前浏览器缓存遮住。
        immutable_media = parsed.path.startswith("/media/uploads/")
        self.send_header("Cache-Control", "no-store" if parsed.path.startswith("/admin") else "public, max-age=86400" if immutable_media else "public, max-age=3600" if parsed.path.startswith("/media/defaults/") else "no-cache")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' data: blob:; media-src 'self' blob: "
            + (oss_media.client().public_origin if oss_media.enabled() else '')
            + "; connect-src 'self' "
            + (oss_media.client().public_origin if oss_media.enabled() else '')
            + "; style-src 'self'; script-src 'self'",
        )
        self.end_headers()
        with candidate.open("rb") as source:
            source.seek(start)
            remaining = content_length
            try:
                while remaining > 0:
                    chunk = source.read(min(STREAM_CHUNK_BYTES, remaining))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)
            except (BrokenPipeError, ConnectionResetError):
                return

    def do_GET(self) -> None:
        try:
            if self.path.startswith("/api/"):
                self.handle_api()
            else:
                self.serve_static()
        except ApiError as error:
            self.send_json({"code": error.code, "message": error.message}, error.status)
        except Exception as error:
            print(f"Unhandled error: {error!r}")
            self.send_json({"code": "INTERNAL_ERROR", "message": "服务器内部错误"}, HTTPStatus.INTERNAL_SERVER_ERROR)

    def do_POST(self) -> None:
        try:
            self.handle_api()
        except ApiError as error:
            self.send_json({"code": error.code, "message": error.message}, error.status)
        except sqlite3.IntegrityError as error:
            print(f"Integrity error: {error!r}")
            self.send_json({"code": "DATA_CONFLICT", "message": "数据发生冲突，请刷新后重试"}, HTTPStatus.CONFLICT)
        except Exception as error:
            print(f"Unhandled error: {error!r}")
            self.send_json({"code": "INTERNAL_ERROR", "message": "服务器内部错误"}, HTTPStatus.INTERNAL_SERVER_ERROR)

    def do_PATCH(self) -> None:
        self.do_POST()

    def do_DELETE(self) -> None:
        self.do_POST()

    def do_PUT(self) -> None:
        self.do_POST()


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the local mini-program business system")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=47615)
    parser.add_argument("--reset", action="store_true")
    args = parser.parse_args()
    initialize_database(reset=args.reset)
    if os.environ.get('AUTO_SUBTITLES_ENABLED', '0') == '1':
        with database() as connection:
            auto_subtitles.backfill(connection)
    expire_due_pickups_once()
    server = ThreadingHTTPServer((args.host, args.port), AppHandler)
    expiry_stop_event = threading.Event()
    expiry_thread = threading.Thread(target=pickup_expiry_worker, args=(expiry_stop_event,), daemon=True)
    expiry_thread.start()
    subtitle_thread = None
    if os.environ.get('AUTO_SUBTITLES_ENABLED', '0') == '1':
        subtitle_thread = threading.Thread(target=auto_subtitles.worker, args=(database, expiry_stop_event), daemon=True)
        subtitle_thread.start()
    if os.environ.get("VIDEO_DELIVERY_ENABLED", "0") == "1":
        threading.Thread(target=video_delivery.worker, args=(database, UPLOAD_ROOT, expiry_stop_event), daemon=True).start()
    print(f"Mini-program: http://{args.host}:{args.port}")
    print(f"Admin console: http://{args.host}:{args.port}/admin")
    print(f"Database: {DB_PATH}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        expiry_stop_event.set()
        expiry_thread.join(timeout=2)
        if subtitle_thread:
            subtitle_thread.join(timeout=2)
        server.server_close()


if __name__ == "__main__":
    main()
