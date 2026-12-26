import json
import sqlite3
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Any, Optional, List, Tuple

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = DATA_DIR / "bot.db"
LEGACY_STATS_FILE = BASE_DIR / "bot_stats.json"

_lock = threading.RLock()
_process_start_time = time.time()


def _get_connection() -> sqlite3.Connection:
    """Create a thread-safe connection to the SQLite database with WAL mode enabled."""
    conn = sqlite3.connect(str(DB_PATH), timeout=30.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    return conn


def _init_db() -> None:
    """Initialize database tables and import legacy bot_stats.json if needed."""
    with _lock:
        with _get_connection() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS users (
                    user_id INTEGER PRIMARY KEY,
                    username TEXT,
                    first_name TEXT,
                    first_seen TEXT,
                    last_seen TEXT,
                    interactions INTEGER DEFAULT 1,
                    downloads INTEGER DEFAULT 0,
                    is_blocked INTEGER DEFAULT 0
                )
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS platforms (
                    platform TEXT PRIMARY KEY,
                    count INTEGER DEFAULT 0
                )
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS media_types (
                    media_type TEXT PRIMARY KEY,
                    count INTEGER DEFAULT 0
                )
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS meta (
                    key TEXT PRIMARY KEY,
                    value TEXT
                )
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS bot_settings (
                    key TEXT PRIMARY KEY,
                    value TEXT
                )
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS daily_usage (
                    user_id INTEGER,
                    usage_date TEXT,
                    downloads INTEGER DEFAULT 0,
                    mb_used REAL DEFAULT 0.0,
                    PRIMARY KEY (user_id, usage_date)
                )
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS groups (
                    chat_id INTEGER PRIMARY KEY,
                    title TEXT,
                    username TEXT,
                    chat_type TEXT,
                    is_enabled INTEGER DEFAULT 1,
                    is_member INTEGER DEFAULT 1,
                    added_at TEXT,
                    last_active TEXT,
                    downloads INTEGER DEFAULT 0
                )
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS media_cache (
                    cache_key TEXT PRIMARY KEY,
                    media_type TEXT,
                    file_id TEXT,
                    title TEXT,
                    performer TEXT,
                    duration INTEGER DEFAULT 0,
                    platform TEXT,
                    created_at TEXT
                )
            """)
            now_iso = datetime.now(timezone.utc).isoformat()
            conn.execute("INSERT OR IGNORE INTO meta (key, value) VALUES ('started_at', ?)", (now_iso,))
            conn.execute("INSERT OR IGNORE INTO meta (key, value) VALUES ('total_downloads_offset', '0')")
            conn.commit()

        _migrate_legacy_json()


def _migrate_legacy_json() -> None:
    """Migrate historical data from bot_stats.json if SQLite database is empty."""
    if not LEGACY_STATS_FILE.exists():
        return

    try:
        with open(LEGACY_STATS_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)

        if not isinstance(data, dict):
            return

        with _get_connection() as conn:
            cur = conn.cursor()
            cur.execute("SELECT COUNT(*) FROM users")
            user_count = cur.fetchone()[0]

            if user_count == 0 and "users" in data:
                for uid_str, u in data.get("users", {}).items():
                    try:
                        uid = int(uid_str)
                    except ValueError:
                        continue
                    cur.execute("""
                        INSERT OR REPLACE INTO users
                        (user_id, username, first_name, first_seen, last_seen, interactions, downloads, is_blocked)
                        VALUES (?, ?, ?, ?, ?, ?, ?, 0)
                    """, (
                        uid,
                        u.get("username", ""),
                        u.get("first_name", ""),
                        u.get("first_seen", datetime.now(timezone.utc).isoformat()),
                        u.get("last_seen", datetime.now(timezone.utc).isoformat()),
                        u.get("interactions", 1),
                        u.get("downloads", 0),
                    ))

                if "platforms" in data:
                    for plat, cnt in data["platforms"].items():
                        cur.execute("INSERT OR REPLACE INTO platforms (platform, count) VALUES (?, ?)", (plat, cnt))

                if "media_types" in data:
                    for mt, cnt in data["media_types"].items():
                        cur.execute("INSERT OR REPLACE INTO media_types (media_type, count) VALUES (?, ?)", (mt, cnt))

                if "started_at" in data:
                    cur.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('started_at', ?)", (data["started_at"],))

                legacy_total = data.get("total_downloads", 0)
                if legacy_total:
                    cur.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('total_downloads_offset', ?)", (str(legacy_total),))

                conn.commit()
    except Exception:
        pass


_init_db()


def track_user(user_id: int, username: Optional[str] = None, first_name: Optional[str] = None) -> None:
    """Record or update user activity (first seen, last seen, interaction count) permanently."""
    if not user_id:
        return

    now_iso = datetime.now(timezone.utc).isoformat()
    with _lock:
        try:
            with _get_connection() as conn:
                conn.execute("""
                    INSERT INTO users (user_id, username, first_name, first_seen, last_seen, interactions, downloads, is_blocked)
                    VALUES (?, ?, ?, ?, ?, 1, 0, 0)
                    ON CONFLICT(user_id) DO UPDATE SET
                        username = CASE WHEN excluded.username != '' THEN excluded.username ELSE users.username END,
                        first_name = CASE WHEN excluded.first_name != '' THEN excluded.first_name ELSE users.first_name END,
                        last_seen = excluded.last_seen,
                        interactions = users.interactions + 1,
                        is_blocked = 0
                """, (user_id, username or "", first_name or "", now_iso, now_iso))
                conn.commit()
        except Exception:
            pass


def track_download(user_id: int, platform: str, media_type: str = "video") -> None:
    """Record a completed media download permanently in SQLite."""
    now_iso = datetime.now(timezone.utc).isoformat()
    plat_clean = platform.strip() if platform else "Other"
    mtype_clean = media_type.strip().lower() if media_type else "video"

    with _lock:
        try:
            with _get_connection() as conn:
                conn.execute("""
                    UPDATE users SET downloads = downloads + 1, last_seen = ? WHERE user_id = ?
                """, (now_iso, user_id))

                conn.execute("""
                    INSERT INTO platforms (platform, count) VALUES (?, 1)
                    ON CONFLICT(platform) DO UPDATE SET count = platforms.count + 1
                """, (plat_clean,))

                conn.execute("""
                    INSERT INTO media_types (media_type, count) VALUES (?, 1)
                    ON CONFLICT(media_type) DO UPDATE SET count = media_types.count + 1
                """, (mtype_clean,))

                conn.commit()
        except Exception:
            pass


def get_all_user_ids(include_blocked: bool = False) -> List[int]:
    """Get list of all recorded unique Telegram user IDs."""
    with _lock:
        try:
            with _get_connection() as conn:
                cur = conn.cursor()
                if include_blocked:
                    cur.execute("SELECT user_id FROM users ORDER BY last_seen DESC")
                else:
                    cur.execute("SELECT user_id FROM users WHERE is_blocked = 0 ORDER BY last_seen DESC")
                rows = cur.fetchall()
                return [r[0] for r in rows]
        except Exception:
            return []


def mark_user_blocked(user_id: int) -> None:
    """Mark a user as having blocked the bot to avoid redundant broadcast attempts."""
    with _lock:
        try:
            with _get_connection() as conn:
                conn.execute("UPDATE users SET is_blocked = 1 WHERE user_id = ?", (user_id,))
                conn.commit()
        except Exception:
            pass


def _time_ago(iso_str: str) -> str:
    """Format ISO timestamp into friendly relative time string (e.g. 5m ago, 2h ago)."""
    try:
        dt = datetime.fromisoformat(iso_str)
        now = datetime.now(timezone.utc)
        diff_sec = max(0, int((now - dt).total_seconds()))
        if diff_sec < 60:
            return f"{diff_sec}s ago"
        elif diff_sec < 3600:
            return f"{diff_sec // 60}m ago"
        elif diff_sec < 86400:
            return f"{diff_sec // 3600}h ago"
        else:
            return f"{diff_sec // 86400}d ago"
    except Exception:
        return "recently"


def format_uptime() -> str:
    """Format bot process uptime into friendly human-readable duration (e.g. 1d 4h 12m 30s)."""
    uptime_sec = max(0, int(time.time() - _process_start_time))
    days, rem = divmod(uptime_sec, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, seconds = divmod(rem, 60)
    parts = []
    if days > 0:
        parts.append(f"{days}d")
    if hours > 0 or days > 0:
        parts.append(f"{hours}h")
    if minutes > 0 or hours > 0 or days > 0:
        parts.append(f"{minutes}m")
    parts.append(f"{seconds}s")
    return " ".join(parts)


def get_analytics_summary() -> Dict[str, Any]:
    """Compute rich statistics from the permanent SQLite database."""
    with _lock:
        try:
            with _get_connection() as conn:
                cur = conn.cursor()

                cur.execute("SELECT COUNT(*) FROM users")
                total_users = cur.fetchone()[0]

                cur.execute("SELECT COUNT(*) FROM users WHERE is_blocked = 0")
                active_users = cur.fetchone()[0]

                cur.execute("SELECT SUM(downloads) FROM users")
                users_downloads = cur.fetchone()[0] or 0

                cur.execute("SELECT SUM(count) FROM platforms")
                platforms_downloads = cur.fetchone()[0] or 0
                total_downloads = max(users_downloads, platforms_downloads)

                cur.execute("SELECT SUM(interactions) FROM users")
                total_interactions = cur.fetchone()[0] or 0

                now = datetime.now(timezone.utc)
                active_today = 0
                active_week = 0

                cur.execute("SELECT last_seen FROM users")
                for (last_seen_str,) in cur.fetchall():
                    if last_seen_str:
                        try:
                            dt = datetime.fromisoformat(last_seen_str)
                            age_seconds = (now - dt).total_seconds()
                            if age_seconds <= 86400:
                                active_today += 1
                            if age_seconds <= 7 * 86400:
                                active_week += 1
                        except Exception:
                            pass

                cur.execute("SELECT platform, count FROM platforms ORDER BY count DESC")
                platforms = [(r[0], r[1]) for r in cur.fetchall()]

                cur.execute("SELECT media_type, count FROM media_types")
                media_types = {r[0]: r[1] for r in cur.fetchall()}

                cur.execute("""
                    SELECT user_id, username, first_name, last_seen, downloads
                    FROM users ORDER BY last_seen DESC LIMIT 5
                """)
                recent_users = []
                for r in cur.fetchall():
                    recent_users.append({
                        "id": r[0],
                        "username": r[1],
                        "first_name": r[2],
                        "last_seen": r[3],
                        "downloads": r[4],
                    })

                cur.execute("SELECT value FROM meta WHERE key = 'started_at'")
                row = cur.fetchone()
                started_at = row[0] if row else now.isoformat()

                return {
                    "total_users": total_users,
                    "active_users": active_users,
                    "active_today": active_today,
                    "active_week": active_week,
                    "total_downloads": total_downloads,
                    "total_interactions": total_interactions,
                    "platforms": platforms,
                    "media_types": media_types,
                    "recent_users": recent_users,
                    "started_at": started_at,
                }
        except Exception:
            return {
                "total_users": 0,
                "active_users": 0,
                "active_today": 0,
                "active_week": 0,
                "total_downloads": 0,
                "total_interactions": 0,
                "platforms": [],
                "media_types": {},
                "recent_users": [],
                "started_at": datetime.now(timezone.utc).isoformat(),
            }


def format_admin_dashboard() -> str:
    """Generate Persian HTML formatted dashboard message for admin."""
    summary = get_analytics_summary()

    total_users = summary["total_users"]
    active_today = summary["active_today"]
    active_week = summary["active_week"]
    total_downloads = summary["total_downloads"]
    total_interactions = summary["total_interactions"]

    plat_lines = []
    if summary["platforms"]:
        for plat, count in summary["platforms"][:7]:
            pct = (count / total_downloads * 100) if total_downloads > 0 else 0
            plat_lines.append(f"• <b>{plat}:</b> {count:,} (<i>{pct:.1f}%</i>)")
    plat_text = "\n".join(plat_lines) if plat_lines else "<i>هنوز دانلودی ثبت نشده است.</i>"

    mt = summary["media_types"]
    vid_c = mt.get("video", 0)
    aud_c = mt.get("audio", 0)
    pho_c = mt.get("photo", 0) + mt.get("album", 0)
    doc_c = mt.get("document", 0)
    art_c = mt.get("article", 0)

    format_lines = [
        f"• 🎬 <b>ویدیو:</b> {vid_c:,}",
        f"• 🎵 <b>صوت MP3:</b> {aud_c:,}",
        f"• 📸 <b>تصویر / آلبوم:</b> {pho_c:,}",
    ]
    if doc_c > 0:
        format_lines.append(f"• 📦 <b>فایل / سند:</b> {doc_c:,}")
    if art_c > 0:
        format_lines.append(f"• 📰 <b>مقاله:</b> {art_c:,}")
    formats_text = "\n".join(format_lines)

    recent_lines = []
    for idx, u in enumerate(summary["recent_users"], 1):
        uname = f"@{u['username']}" if u.get("username") else (u.get("first_name") or f"ID:{u.get('id')}")
        dls = u.get("downloads", 0)
        time_ago = _time_ago(u.get("last_seen", ""))
        recent_lines.append(f"{idx}. <b>{uname}</b> — {dls} دانلود ({time_ago})")
    recent_text = "\n".join(recent_lines) if recent_lines else "<i>هنوز کاربری ثبت نشده است.</i>"

    return (
        "📊 <b>داشبورد آمار و کاربران ربات</b>\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
        f"👥 <b>کل کاربران:</b> <code>{total_users:,}</code>\n"
        f"⚡ <b>فعال امروز (۲۴ ساعت):</b> <code>{active_today:,}</code>\n"
        f"📅 <b>فعال این هفته (۷ روز):</b> <code>{active_week:,}</code>\n"
        f"📥 <b>کل دانلودها:</b> <code>{total_downloads:,}</code>\n"
        f"💬 <b>کل تعاملات:</b> <code>{total_interactions:,}</code>\n\n"
        "🌐 <b>دانلودها بر اساس پلتفرم:</b>\n"
        f"{plat_text}\n\n"
        "📦 <b>فرمت‌های مدیا:</b>\n"
        f"{formats_text}\n\n"
        "🕒 <b>آخرین کاربران:</b>\n"
        f"{recent_text}\n\n"
        "💡 <i>برای ارسال پیام همگانی از دستور <code>/broadcast &lt;متن&gt;</code> استفاده کنید.</i>"
    )


def format_public_dashboard() -> str:
    """Generate Persian public community stats for regular users."""
    summary = get_analytics_summary()
    total_users = summary["total_users"]
    total_downloads = summary["total_downloads"]

    return (
        "📊 <b>آمار ربات دانلودر همه‌کاره مدیا</b>\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
        f"👥 <b>کاربران ثبت‌شده:</b> <code>{total_users:,}</code>\n"
        f"📥 <b>دانلودهای انجام‌شده:</b> <code>{total_downloads:,}</code>\n"
        "⚡ <b>پلتفرم‌ها:</b> اینستاگرام، یوتیوب، تیک‌تاک، اسپاتیفای، ساندکلود، پینترست، ردیت و صدها سایت دیگر\n\n"
        "💬 <i>ربات را با دوستانتان به اشتراک بگذارید یا به گروه‌ها اضافه کنید!</i>"
    )


# ====================================================================
# Dynamic Admin Settings (persisted in SQLite)
# ====================================================================

def get_setting(key: str, default: Any = None) -> Any:
    """Read a dynamic bot setting from SQLite, returning default if unset."""
    with _lock:
        try:
            with _get_connection() as conn:
                cur = conn.cursor()
                cur.execute("SELECT value FROM bot_settings WHERE key = ?", (key,))
                row = cur.fetchone()
                if row is None or row[0] is None:
                    return default
                return row[0]
        except Exception:
            return default


def get_setting_int(key: str, default: int = 0) -> int:
    val = get_setting(key, None)
    if val is None or str(val).strip() == "":
        return default
    try:
        return int(float(val))
    except (ValueError, TypeError):
        return default


def get_setting_float(key: str, default: float = 0.0) -> float:
    val = get_setting(key, None)
    if val is None or str(val).strip() == "":
        return default
    try:
        return float(val)
    except (ValueError, TypeError):
        return default


def get_setting_bool(key: str, default: bool = False) -> bool:
    val = get_setting(key, None)
    if val is None or str(val).strip() == "":
        return default
    return str(val).strip().lower() in ("1", "true", "yes", "on")


def set_setting(key: str, value: Any) -> None:
    """Persist a dynamic bot setting in SQLite."""
    str_val = "1" if value is True else ("0" if value is False else str(value))
    with _lock:
        try:
            with _get_connection() as conn:
                conn.execute(
                    """
                    INSERT INTO bot_settings (key, value) VALUES (?, ?)
                    ON CONFLICT(key) DO UPDATE SET value = excluded.value
                    """,
                    (key, str_val),
                )
                conn.commit()
        except Exception:
            pass


def get_all_settings() -> Dict[str, str]:
    """Return all saved dynamic settings as a dict."""
    with _lock:
        try:
            with _get_connection() as conn:
                cur = conn.cursor()
                cur.execute("SELECT key, value FROM bot_settings")
                return {r[0]: r[1] for r in cur.fetchall()}
        except Exception:
            return {}


# ====================================================================
# Daily User Quotas (Downloads & Data MB)
# ====================================================================

def _today_utc_str() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def get_user_daily_usage(user_id: int) -> Tuple[int, float]:
    """Return (downloads_today, mb_used_today) for a user."""
    if not user_id:
        return (0, 0.0)
    today = _today_utc_str()
    with _lock:
        try:
            with _get_connection() as conn:
                cur = conn.cursor()
                cur.execute(
                    "SELECT downloads, mb_used FROM daily_usage WHERE user_id = ? AND usage_date = ?",
                    (user_id, today),
                )
                row = cur.fetchone()
                if row:
                    return (int(row[0] or 0), float(row[1] or 0.0))
        except Exception:
            pass
    return (0, 0.0)


def record_user_daily_usage(user_id: int, mb_used: float = 0.0) -> None:
    """Increment today's download count and bandwidth MB for a user."""
    if not user_id:
        return
    today = _today_utc_str()
    mb_val = max(0.0, float(mb_used or 0.0))
    with _lock:
        try:
            with _get_connection() as conn:
                conn.execute(
                    """
                    INSERT INTO daily_usage (user_id, usage_date, downloads, mb_used)
                    VALUES (?, ?, 1, ?)
                    ON CONFLICT(user_id, usage_date) DO UPDATE SET
                        downloads = daily_usage.downloads + 1,
                        mb_used = daily_usage.mb_used + excluded.mb_used
                    """,
                    (user_id, today, mb_val),
                )
                conn.commit()
        except Exception:
            pass


def check_user_quota(user_id: int, is_admin: bool = False) -> Tuple[bool, str]:
    """
    Check if a user is within admin-configured daily download count and MB quotas.
    Returns (allowed: bool, persian_error_message: str).
    """
    if is_admin or not user_id:
        return (True, "")

    dl_limit = get_setting_int("daily_download_limit", 0)
    mb_limit = get_setting_float("daily_mb_limit", 0.0)
    if dl_limit <= 0 and mb_limit <= 0:
        return (True, "")

    dls_today, mb_today = get_user_daily_usage(user_id)
    if dl_limit > 0 and dls_today >= dl_limit:
        return (
            False,
            f"⛔ <b>سقف دانلود روزانه شما پر شده است</b> ({dls_today}/{dl_limit} دانلود امروز).\n"
            f"💡 سهمیه روزانه فردا (ساعت 00:00 UTC) مجدداً ریست می‌شود.",
        )
    if mb_limit > 0 and mb_today >= mb_limit:
        return (
            False,
            f"⛔ <b>سهمیه حجم روزانه شما پر شده است</b> ({mb_today:.1f} / {mb_limit:.0f} MB امروز).\n"
            f"💡 سهمیه روزانه فردا مجدداً ریست می‌شود.",
        )
    return (True, "")


# ====================================================================
# Group Management (Track, List, Enable / Disable Groups)
# ====================================================================

def track_group(
    chat_id: int,
    title: str = "",
    username: str = "",
    chat_type: str = "group",
    is_member: Optional[bool] = True,
) -> None:
    """Record or update a Telegram group/supergroup in SQLite."""
    if not chat_id or chat_id > 0:
        return
    now_iso = datetime.now(timezone.utc).isoformat()
    clean_title = (title or f"Group {chat_id}").strip()
    clean_uname = (username or "").strip().lstrip("@")
    member_val = 1 if (is_member is None or is_member) else 0
    with _lock:
        try:
            with _get_connection() as conn:
                conn.execute(
                    """
                    INSERT INTO groups (chat_id, title, username, chat_type, is_enabled, is_member, added_at, last_active, downloads)
                    VALUES (?, ?, ?, ?, 1, ?, ?, ?, 0)
                    ON CONFLICT(chat_id) DO UPDATE SET
                        title = CASE WHEN excluded.title != '' THEN excluded.title ELSE groups.title END,
                        username = CASE WHEN excluded.username != '' THEN excluded.username ELSE groups.username END,
                        chat_type = excluded.chat_type,
                        is_member = CASE WHEN ? IS NOT NULL THEN excluded.is_member ELSE groups.is_member END,
                        last_active = excluded.last_active
                    """,
                    (chat_id, clean_title, clean_uname, chat_type or "group", member_val, now_iso, now_iso, is_member),
                )
                conn.commit()
        except Exception:
            pass


def track_group_download(chat_id: int) -> None:
    """Increment download counter for a group."""
    if not chat_id or chat_id > 0:
        return
    now_iso = datetime.now(timezone.utc).isoformat()
    with _lock:
        try:
            with _get_connection() as conn:
                conn.execute(
                    "UPDATE groups SET downloads = downloads + 1, last_active = ? WHERE chat_id = ?",
                    (now_iso, chat_id),
                )
                conn.commit()
        except Exception:
            pass


def mark_group_left(chat_id: int) -> None:
    """Mark that the bot was removed from or left a group."""
    if not chat_id or chat_id > 0:
        return
    with _lock:
        try:
            with _get_connection() as conn:
                conn.execute("UPDATE groups SET is_member = 0 WHERE chat_id = ?", (chat_id,))
                conn.commit()
        except Exception:
            pass


def is_group_enabled(chat_id: int) -> bool:
    """Return True if the group is enabled (defaults to True for newly joined groups)."""
    if not chat_id or chat_id > 0:
        return True
    with _lock:
        try:
            with _get_connection() as conn:
                cur = conn.cursor()
                cur.execute("SELECT is_enabled FROM groups WHERE chat_id = ?", (chat_id,))
                row = cur.fetchone()
                if row is None:
                    return True
                return bool(row[0])
        except Exception:
            return True


def set_group_enabled(chat_id: int, enabled: bool) -> bool:
    """Enable or disable bot processing in a specific group."""
    if not chat_id or chat_id > 0:
        return False
    val = 1 if enabled else 0
    with _lock:
        try:
            with _get_connection() as conn:
                cur = conn.execute("UPDATE groups SET is_enabled = ? WHERE chat_id = ?", (val, chat_id))
                conn.commit()
                return cur.rowcount > 0
        except Exception:
            return False


def toggle_group_enabled(chat_id: int) -> Optional[bool]:
    """Toggle a group's enabled status and return the new boolean state."""
    if not chat_id or chat_id > 0:
        return None
    new_state = not is_group_enabled(chat_id)
    if set_group_enabled(chat_id, new_state):
        return new_state
    return None


def get_groups(only_member: bool = True) -> List[Dict[str, Any]]:
    """Return all tracked groups ordered by most recently active."""
    with _lock:
        try:
            with _get_connection() as conn:
                cur = conn.cursor()
                if only_member:
                    cur.execute(
                        "SELECT chat_id, title, username, chat_type, is_enabled, is_member, added_at, last_active, downloads "
                        "FROM groups WHERE is_member = 1 ORDER BY last_active DESC"
                    )
                else:
                    cur.execute(
                        "SELECT chat_id, title, username, chat_type, is_enabled, is_member, added_at, last_active, downloads "
                        "FROM groups ORDER BY is_member DESC, last_active DESC"
                    )
                return [
                    {
                        "chat_id": r[0],
                        "title": r[1] or f"Group {r[0]}",
                        "username": r[2] or "",
                        "chat_type": r[3] or "group",
                        "is_enabled": bool(r[4]),
                        "is_member": bool(r[5]),
                        "added_at": r[6] or "",
                        "last_active": r[7] or "",
                        "downloads": int(r[8] or 0),
                    }
                    for r in cur.fetchall()
                ]
        except Exception:
            return []


def get_group(chat_id: int) -> Optional[Dict[str, Any]]:
    """Return metadata dict for a single group by chat_id."""
    with _lock:
        try:
            with _get_connection() as conn:
                cur = conn.cursor()
                cur.execute(
                    "SELECT chat_id, title, username, chat_type, is_enabled, is_member, added_at, last_active, downloads "
                    "FROM groups WHERE chat_id = ?",
                    (chat_id,),
                )
                r = cur.fetchone()
                if not r:
                    return None
                return {
                    "chat_id": r[0],
                    "title": r[1] or f"Group {r[0]}",
                    "username": r[2] or "",
                    "chat_type": r[3] or "group",
                    "is_enabled": bool(r[4]),
                    "is_member": bool(r[5]),
                    "added_at": r[6] or "",
                    "last_active": r[7] or "",
                    "downloads": int(r[8] or 0),
                }
        except Exception:
            return None


# ====================================================================
# Telegram file_id Cache (Powers Instant Inline Mode & Zero-Disk Repeats)
# ====================================================================

def save_media_cache(
    cache_key: str,
    media_type: str,
    file_id: str,
    title: str = "",
    performer: str = "",
    duration: int = 0,
    platform: str = "",
) -> None:
    """Cache a Telegram file_id for instant reuse in Inline Mode or repeat downloads."""
    if not cache_key or not file_id:
        return
    now_iso = datetime.now(timezone.utc).isoformat()
    with _lock:
        try:
            with _get_connection() as conn:
                conn.execute(
                    """
                    INSERT INTO media_cache (cache_key, media_type, file_id, title, performer, duration, platform, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(cache_key) DO UPDATE SET
                        media_type = excluded.media_type,
                        file_id = excluded.file_id,
                        title = excluded.title,
                        performer = excluded.performer,
                        duration = excluded.duration,
                        platform = excluded.platform,
                        created_at = excluded.created_at
                    """,
                    (
                        cache_key.strip()[:300],
                        media_type,
                        file_id,
                        (title or "")[:200],
                        (performer or "")[:120],
                        int(duration or 0),
                        (platform or "")[:50],
                        now_iso,
                    ),
                )
                conn.commit()
        except Exception:
            pass


def get_media_cache(cache_key: str) -> Optional[Dict[str, Any]]:
    """Retrieve a cached Telegram file_id entry by exact key."""
    if not cache_key:
        return None
    with _lock:
        try:
            with _get_connection() as conn:
                cur = conn.cursor()
                cur.execute(
                    "SELECT cache_key, media_type, file_id, title, performer, duration, platform, created_at "
                    "FROM media_cache WHERE cache_key = ?",
                    (cache_key.strip()[:300],),
                )
                r = cur.fetchone()
                if not r:
                    return None
                return {
                    "cache_key": r[0],
                    "media_type": r[1],
                    "file_id": r[2],
                    "title": r[3] or "",
                    "performer": r[4] or "",
                    "duration": int(r[5] or 0),
                    "platform": r[6] or "",
                    "created_at": r[7] or "",
                }
        except Exception:
            return None


def search_media_cache(query: str, limit: int = 5) -> List[Dict[str, Any]]:
    """Search cached media titles/performers for instant inline results."""
    q = (query or "").strip()
    if len(q) < 2:
        return []
    like_pat = f"%{q}%"
    with _lock:
        try:
            with _get_connection() as conn:
                cur = conn.cursor()
                cur.execute(
                    "SELECT cache_key, media_type, file_id, title, performer, duration, platform, created_at "
                    "FROM media_cache WHERE title LIKE ? OR performer LIKE ? ORDER BY created_at DESC LIMIT ?",
                    (like_pat, like_pat, int(limit)),
                )
                return [
                    {
                        "cache_key": r[0],
                        "media_type": r[1],
                        "file_id": r[2],
                        "title": r[3] or "",
                        "performer": r[4] or "",
                        "duration": int(r[5] or 0),
                        "platform": r[6] or "",
                        "created_at": r[7] or "",
                    }
                    for r in cur.fetchall()
                ]
        except Exception:
            return []
