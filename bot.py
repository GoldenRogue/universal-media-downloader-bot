import os
import sys
import html
import time
import uuid
import socket
import asyncio
import logging
import threading
from urllib.parse import urlparse
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from pathlib import Path
from typing import Optional, Dict, Any, List
from telegram import (
    Update,
    InputMediaPhoto,
    InputMediaVideo,
    InputMediaAudio,
    InputMediaAnimation,
    ReplyParameters,
    LinkPreviewOptions,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InlineQueryResultArticle,
    InlineQueryResultCachedAudio,
    InlineQueryResultCachedVideo,
    InlineQueryResultCachedPhoto,
    InputTextMessageContent,
    BotCommand,
)
from telegram.constants import ChatAction, ParseMode
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    CallbackQueryHandler,
    InlineQueryHandler,
    ChosenInlineResultHandler,
    ChatMemberHandler,
    ContextTypes,
    filters,
)

# Optional Telethon MTProto client for single-part uploads > 48 MB (up to 2 GB)
try:
    from telethon import TelegramClient, Button as TgButton
    from telethon.sessions import MemorySession
    from telethon.tl.types import (
        DocumentAttributeVideo,
        DocumentAttributeAudio,
        DocumentAttributeAnimated,
        InputPeerUser,
        InputPeerChat,
        InputPeerChannel,
    )
    TELETHON_AVAILABLE = True
except ImportError:
    TelegramClient = None
    TgButton = None
    MemorySession = None
    DocumentAttributeVideo = None
    DocumentAttributeAudio = None
    DocumentAttributeAnimated = None
    InputPeerUser = None
    InputPeerChat = None
    InputPeerChannel = None
    TELETHON_AVAILABLE = False

# Ensure UTF-8 output on Windows consoles
if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

import config
import analytics
from downloader import (
    MediaDownloader,
    find_urls,
    detect_platform,
    detect_link_type,
    parse_profile_input,
    is_profile_url,
    is_twitter_url,
    is_telegram_url,
    is_getcomics_url,
    is_spotify_url,
    resolve_spotify_url,
    is_spotify_collection_url,
    is_youtube_playlist_url,
    is_instagram_story_url,
    extract_instagram_story_username,
    render_progress_bar,
    DownloaderError,
    VIDEO_EXTS,
)

# Admin branding (overrides legacy defaults from config.py)
ADMIN_HANDLE = os.getenv("ADMIN_USERNAME", "Everydaydreamer").strip().lstrip("@") or "Everydaydreamer"
ADMIN_USERNAME = f"@{ADMIN_HANDLE}"
ADMIN_LINK = f"https://t.me/{ADMIN_HANDLE}"

# Configure logging (suppress httpx INFO to prevent bot token leakage in logs)
logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logging.getLogger("httpx").setLevel(logging.WARNING)
logger = logging.getLogger(__name__)

# Initialize Downloader
downloader = MediaDownloader()

# Concurrency limiter defaults (overridable live by admin via /panel)
MAX_CONCURRENT_DOWNLOADS = int(os.getenv("MAX_CONCURRENT_DOWNLOADS", "1"))
download_semaphore: Optional[asyncio.Semaphore] = None
_semaphore_limit: int = MAX_CONCURRENT_DOWNLOADS

# Anti-spam per-user cooldown default (overridable live by admin via /panel)
USER_COOLDOWN_SECONDS = int(os.getenv("USER_COOLDOWN_SECONDS", "12"))
user_last_request: Dict[int, float] = {}

# Optional hidden staging chat ID for Inline Mode uploads (falls back to user's DM if unset)
CACHE_CHAT_ID = os.getenv("CACHE_CHAT_ID", "").strip()

# Active sessions for quick actions, playlists, inline mode, and admin custom setting input
url_sessions: Dict[str, Dict[str, Any]] = {}
playlist_sessions: Dict[str, Dict[str, Any]] = {}
getcomics_sessions: Dict[str, Dict[str, Any]] = {}
inline_sessions: Dict[str, Dict[str, Any]] = {}
inline_inflight: set = set()
admin_pending_input: Dict[int, str] = {}


def get_max_concurrent_downloads() -> int:
    val = analytics.get_setting_int("max_concurrent_downloads", MAX_CONCURRENT_DOWNLOADS)
    return max(1, min(10, val))


def get_user_cooldown_seconds() -> int:
    val = analytics.get_setting_int("user_cooldown_seconds", USER_COOLDOWN_SECONDS)
    return max(0, min(600, val))


def is_inline_mode_enabled() -> bool:
    return analytics.get_setting_bool("inline_enabled", True)


def is_maintenance_mode() -> bool:
    return analytics.get_setting_bool("maintenance_mode", False)


def is_premium_emojis_enabled() -> bool:
    default_on = os.getenv("ENABLE_PREMIUM_EMOJIS", "true").strip().lower() not in ("0", "false", "no")
    return analytics.get_setting_bool("premium_emojis", default_on)


# Curated visual icon system: supports Telegram Premium Custom Emojis (<tg-emoji>)
# when configured & enabled, with automatic zero-failure Unicode fallback.
UI_ICONS = {
    "x":         (os.getenv("CUSTOM_EMOJI_X", "").strip(),         "𝕏"),
    "user":      (os.getenv("CUSTOM_EMOJI_USER", "").strip(),      "👤"),
    "bot":       (os.getenv("CUSTOM_EMOJI_BOT", "").strip(),       "✈️"),
    "video":     (os.getenv("CUSTOM_EMOJI_VIDEO", "").strip(),     "🎬"),
    "music":     (os.getenv("CUSTOM_EMOJI_MUSIC", "").strip(),     "🎵"),
    "photo":     (os.getenv("CUSTOM_EMOJI_PHOTO", "").strip(),     "📸"),
    "arrow":     (os.getenv("CUSTOM_EMOJI_ARROW", "").strip(),     "⬇️"),
    "hd":        (os.getenv("CUSTOM_EMOJI_HD", "").strip(),        "💎"),
    "sparkle":   (os.getenv("CUSTOM_EMOJI_SPARKLE", "").strip(),   "✨"),
    "settings":  (os.getenv("CUSTOM_EMOJI_SETTINGS", "").strip(),  "⚙️"),
    "check":     (os.getenv("CUSTOM_EMOJI_CHECK", "").strip(),     "✅"),
    "bolt":      (os.getenv("CUSTOM_EMOJI_BOLT", "").strip(),      "⚡"),
}

_TG_EMOJI_RE = None


def ui_icon(key: str) -> str:
    """Return a Telegram Premium <tg-emoji> tag if configured and enabled, else crisp Unicode symbol."""
    eid, fallback = UI_ICONS.get(key, ("", "•"))
    if eid and eid.isdigit() and is_premium_emojis_enabled():
        return f'<tg-emoji emoji-id="{eid}">{fallback}</tg-emoji>'
    return fallback


def strip_tg_emojis(text: str) -> str:
    """Gracefully strip <tg-emoji> tags to their Unicode fallbacks if Bot API rejects custom emojis."""
    global _TG_EMOJI_RE
    if not text or "<tg-emoji" not in text:
        return text
    if _TG_EMOJI_RE is None:
        import re as _re
        _TG_EMOJI_RE = _re.compile(r'<tg-emoji[^>]*>(.*?)</tg-emoji>', _re.DOTALL)
    return _TG_EMOJI_RE.sub(r"\1", text)


def format_bot_signature(context: ContextTypes.DEFAULT_TYPE) -> str:
    """Return sleek bottom bot signature like '✈️ @BotUsername'."""
    uname = getattr(context.bot, "username", None) if context and context.bot else None
    if uname:
        return f"{ui_icon('bot')} @{html.escape(uname)}"
    return f"{ui_icon('bot')} <b>Media Downloader</b>"


# ====================================================================
# Self-Hosted OpenGraph Preview Card Engine (for Altare HTTPS / Render)
# Renders Quote-Tweets & Reply-Tweets with media inside a SINGLE
# Telegram message via LinkPreviewOptions(prefer_large_media=True).
# ====================================================================
PUBLIC_BASE_URL = os.getenv("PUBLIC_BASE_URL", "").strip().rstrip("/")
PREVIEW_CARDS_DIR = Path(__file__).resolve().parent / "data" / "preview_cards"
PREVIEW_CARDS_DIR.mkdir(parents=True, exist_ok=True)
preview_cards_store: Dict[str, Dict[str, Any]] = {}


def _cleanup_card_files(meta: Optional[Dict[str, Any]]) -> None:
    if not meta:
        return
    for k in ("image_path", "video_path"):
        p = meta.get(k)
        if p:
            try:
                Path(p).unlink(missing_ok=True)
            except Exception:
                pass


def _prune_preview_cards(max_items: int = 200, max_age_sec: int = 172800) -> None:
    """Keep preview card memory and disk usage bounded."""
    now = time.time()
    stale = [cid for cid, meta in preview_cards_store.items() if now - meta.get("created", 0) > max_age_sec]
    for cid in stale:
        _cleanup_card_files(preview_cards_store.pop(cid, None))
    if len(preview_cards_store) > max_items:
        ordered = sorted(preview_cards_store.items(), key=lambda kv: kv[1].get("created", 0))
        for cid, meta in ordered[: len(preview_cards_store) - max_items]:
            _cleanup_card_files(preview_cards_store.pop(cid, None))


def _build_card_collage(photo_paths: List[Path], dest_path: Path) -> tuple:
    """
    Save a single photo or stitch 2-4 photos into a crisp grid collage for OpenGraph cards.
    Returns (width, height) or (0, 0) on failure.
    """
    valid = [Path(p) for p in photo_paths if p and Path(p).exists()]
    if not valid:
        return (0, 0)

    try:
        from PIL import Image
    except ImportError:
        import shutil as _sh
        _sh.copy2(valid[0], dest_path)
        return (1200, 900)

    try:
        if len(valid) == 1:
            with Image.open(valid[0]) as im:
                if im.mode != "RGB":
                    im = im.convert("RGB")
                im.thumbnail((1600, 1600), getattr(Image, "Resampling", Image).LANCZOS)
                im.save(dest_path, "JPEG", quality=90, optimize=True)
                return im.size

        # 2 to 4 photos: clean 2-column grid with 6px dark divider (like native X/Twitter)
        imgs = []
        for vp in valid[:4]:
            im = Image.open(vp)
            if im.mode != "RGB":
                im = im.convert("RGB")
            imgs.append(im)

        gap = 6
        if len(imgs) == 2:
            cell_w, cell_h = 640, 720
            canvas = Image.new("RGB", (cell_w * 2 + gap, cell_h), (18, 18, 22))
            coords = [(0, 0), (cell_w + gap, 0)]
        else:
            cell_w, cell_h = 640, 480
            canvas = Image.new("RGB", (cell_w * 2 + gap, cell_h * 2 + gap), (18, 18, 22))
            coords = [(0, 0), (cell_w + gap, 0), (0, cell_h + gap), (cell_w + gap, cell_h + gap)]

        for im, (cx, cy) in zip(imgs, coords):
            iw, ih = im.size
            scale = max(cell_w / iw, cell_h / ih)
            nw, nh = int(round(iw * scale)), int(round(ih * scale))
            resized = im.resize((nw, nh), getattr(Image, "Resampling", Image).LANCZOS)
            left = (nw - cell_w) // 2
            top = (nh - cell_h) // 2
            cropped = resized.crop((left, top, left + cell_w, top + cell_h))
            canvas.paste(cropped, (cx, cy))
            im.close()

        canvas.save(dest_path, "JPEG", quality=90, optimize=True)
        return canvas.size
    except Exception as e:
        logger.debug("Card collage build failed: %s", e)
        try:
            import shutil as _sh
            _sh.copy2(valid[0], dest_path)
            return (1200, 900)
        except Exception:
            return (0, 0)


def create_twitter_preview_card(
    site_name: str,
    title: str,
    description: str,
    photo_paths: List[Path],
    source_url: str = "",
) -> Optional[str]:
    """Create a hosted OpenGraph preview card and return its public HTTPS URL (or None if PUBLIC_BASE_URL unset)."""
    if not PUBLIC_BASE_URL:
        return None
    card_id = uuid.uuid4().hex[:12]
    img_dest = PREVIEW_CARDS_DIR / f"{card_id}.jpg"
    w, h = _build_card_collage(photo_paths, img_dest)
    if not img_dest.exists() or img_dest.stat().st_size < 100:
        return None

    preview_cards_store[card_id] = {
        "kind": "photo",
        "site_name": (site_name or "X (Twitter)")[:120],
        "title": (title or "")[:200],
        "description": (description or "")[:350],
        "image_path": str(img_dest),
        "video_path": "",
        "video_url": "",
        "width": w,
        "height": h,
        "source_url": source_url or "https://x.com",
        "created": time.time(),
    }
    _prune_preview_cards()
    return f"{PUBLIC_BASE_URL}/card/{card_id}"


OG_VIDEO_MAX_MB = float(os.getenv("OG_VIDEO_MAX_MB", "20.0"))


def create_twitter_video_preview_card(
    site_name: str,
    title: str,
    description: str,
    video_item: Dict[str, Any],
    source_url: str = "",
) -> Optional[str]:
    """
    Create a hosted OpenGraph video/GIF preview card for unified single-message Telegram playback.
    Prefers X's direct HTTPS MP4 CDN URL (zero Altare bandwidth), with local /vid/<id>.mp4 fallback.
    """
    if not PUBLIC_BASE_URL or not video_item:
        return None

    card_id = uuid.uuid4().hex[:12]
    vid_file = Path(video_item["file"]) if video_item.get("file") else None
    direct_url = (video_item.get("direct_url") or "").strip()

    served_video_url = ""
    staged_video_path = ""
    if direct_url.startswith("https://") and ".mp4" in direct_url.lower():
        served_video_url = direct_url
    elif vid_file and vid_file.exists():
        import shutil as _sh
        v_dest = PREVIEW_CARDS_DIR / f"{card_id}.mp4"
        try:
            _sh.copy2(vid_file, v_dest)
            staged_video_path = str(v_dest)
            served_video_url = f"{PUBLIC_BASE_URL}/vid/{card_id}.mp4"
        except Exception as e:
            logger.debug("Could not stage local preview video: %s", e)
            return None
    else:
        return None

    img_dest = PREVIEW_CARDS_DIR / f"{card_id}.jpg"
    thumb_src = video_item.get("thumb_file")
    if thumb_src and Path(thumb_src).exists():
        _build_card_collage([Path(thumb_src)], img_dest)
    elif vid_file and vid_file.exists():
        gen_t = downloader._extract_video_thumbnail(vid_file, PREVIEW_CARDS_DIR)
        if gen_t and gen_t.exists():
            try:
                gen_t.replace(img_dest)
            except Exception:
                pass

    w = int(video_item.get("width") or 0)
    h = int(video_item.get("height") or 0)
    if (not w or not h) and vid_file and vid_file.exists():
        pw, ph, _ = downloader.probe_video_metadata(vid_file)
        w = w or (pw or 1280)
        h = h or (ph or 720)
    if not w or not h:
        w, h = 1280, 720

    preview_cards_store[card_id] = {
        "kind": "video",
        "site_name": (site_name or "X (Twitter)")[:120],
        "title": (title or "")[:200],
        "description": (description or "")[:350],
        "image_path": str(img_dest) if img_dest.exists() else "",
        "video_path": staged_video_path,
        "video_url": served_video_url,
        "width": w,
        "height": h,
        "source_url": source_url or "https://x.com",
        "created": time.time(),
    }
    _prune_preview_cards()
    return f"{PUBLIC_BASE_URL}/card/{card_id}"


def is_bot_admin(user) -> bool:
    """Check if a Telegram user is the bot admin."""
    if not user:
        return False
    uname = (getattr(user, "username", None) or "").strip().lstrip("@").lower()
    if uname and uname == ADMIN_HANDLE.lower():
        return True
    return config.is_admin(user)


def check_user_cooldown(user) -> int:
    """Return remaining cooldown seconds for non-admin users, or 0 if allowed."""
    cooldown = get_user_cooldown_seconds()
    if not user or cooldown <= 0 or is_bot_admin(user):
        return 0
    now = time.time()
    last = user_last_request.get(user.id, 0.0)
    elapsed = now - last
    if elapsed < cooldown:
        return max(1, int(round(cooldown - elapsed)))
    user_last_request[user.id] = now
    if len(user_last_request) > 1000:
        cutoff = now - (cooldown * 2)
        stale = [uid for uid, ts in user_last_request.items() if ts < cutoff]
        for uid in stale:
            user_last_request.pop(uid, None)
    return 0


def get_download_semaphore() -> asyncio.Semaphore:
    """Lazy initialize or resize download semaphore according to admin settings."""
    global download_semaphore, _semaphore_limit
    desired = get_max_concurrent_downloads()
    if download_semaphore is None or _semaphore_limit != desired:
        _semaphore_limit = desired
        download_semaphore = asyncio.Semaphore(desired)
    return download_semaphore


def cleanup_expired_sessions() -> None:
    """Purge expired URL, playlist, and inline sessions to keep RAM low."""
    now = time.time()
    for store, ttl in ((url_sessions, 1800), (playlist_sessions, 1800), (getcomics_sessions, 1800), (inline_sessions, 3600)):
        expired = [sid for sid, data in store.items() if now - data.get("time", 0) > ttl]
        for sid in expired:
            store.pop(sid, None)

    done_tids = [
        tid for tid, info in active_download_tasks.items()
        if not info.get("task") or info["task"].done()
    ]
    for tid in done_tids:
        active_download_tasks.pop(tid, None)

    cooldown = get_user_cooldown_seconds()
    stale_users = [
        uid for uid, ts in user_last_request.items()
        if now - ts > max(300, cooldown * 10)
    ]
    for uid in stale_users:
        user_last_request.pop(uid, None)


# Platforms that proceed directly without Yes/No confirmation
DIRECT_PLATFORMS = {"Instagram", "TikTok", "YouTube", "Pinterest", "Reddit", "Spotify", "SoundCloud", "X (Twitter)", "GetComics"}

# Auto-cancel timeout (seconds) when reaching/resolving a YouTube link
YOUTUBE_LINK_TIMEOUT = int(os.getenv("YOUTUBE_LINK_TIMEOUT", "100"))

# Active download tasks keyed by task_id for inline cancel buttons
active_download_tasks: Dict[str, Dict[str, Any]] = {}


def get_cancel_keyboard(task_id: str) -> InlineKeyboardMarkup:
    """Build inline cancel button shown during active downloads."""
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("❌ لغو دانلود", callback_data=f"cancel_dl:{task_id}")]
    ])


def format_media_caption_title(title: str, icon: str = "🎬", max_len: int = 800) -> str:
    """
    Format full post caption for Telegram HTML.
    If the caption is long (> 140 chars or >= 3 lines), wrap it in a collapsible
    Telegram <blockquote expandable> box so users can expand it on demand.
    """
    clean = (title or "Media").strip()
    if len(clean) > max_len:
        clean = clean[: max_len - 3].rstrip() + "..."
    escaped = html.escape(clean)
    if len(clean) > 80 or clean.count("\n") >= 2:
        return f"{icon} <blockquote expandable>{escaped}</blockquote>"
    return f"{icon} <b>{escaped}</b>"


# Active background download tasks per user / chat ID
user_active_tasks: Dict[int, List[asyncio.Task]] = {}


def register_user_task(user_id: int, task: asyncio.Task) -> None:
    """Register an active async task for a user so /stop can cancel it."""
    if user_id not in user_active_tasks:
        user_active_tasks[user_id] = []
    user_active_tasks[user_id].append(task)

    def _cleanup(_):
        tasks = user_active_tasks.get(user_id, [])
        if task in tasks:
            tasks.remove(task)
        if not tasks:
            user_active_tasks.pop(user_id, None)

    task.add_done_callback(_cleanup)


def cancel_user_tasks(user_id: int) -> int:
    """Cancel all active tasks for a user, returning count of tasks cancelled."""
    tasks = user_active_tasks.pop(user_id, [])
    cancelled = 0
    for task in tasks:
        if not task.done():
            task.cancel()
            cancelled += 1
    return cancelled


class ProgressTracker:
    """Handles rate-limited message editing for live download progress."""

    def __init__(
        self,
        message,
        loop: asyncio.AbstractEventLoop,
        platform: str,
        cancel_markup: Optional[InlineKeyboardMarkup] = None,
    ):
        self.message = message
        self.loop = loop
        self.platform = platform
        self.cancel_markup = cancel_markup
        self.last_update_time = 0.0
        self.last_percent = -1.0
        self.has_started_bytes = False

    def on_progress(self, data: Dict[str, Any]):
        downloaded_bytes = data.get("downloaded", 0) or 0
        if downloaded_bytes > 0:
            self.has_started_bytes = True

        now = time.time()
        percent = data.get("percent", 0)

        # Update at most once every 1.6s to avoid Telegram rate limits
        if now - self.last_update_time < 1.6:
            return
        if abs(percent - self.last_percent) < 3.0 and percent < 98.0:
            return

        self.last_update_time = now
        self.last_percent = percent

        bar = render_progress_bar(percent, width=10)
        speed = data.get("speed", 0) or 0
        speed_mb = speed / (1024 * 1024)
        dl_mb = downloaded_bytes / (1024 * 1024)
        total_mb = (data.get("total", 0) or 0) / (1024 * 1024)
        eta = data.get("eta", 0) or 0

        text = (
            f"⏳ <b>در حال دانلود از {html.escape(self.platform)}...</b>\n\n"
            f"<code>{html.escape(bar)}</code>\n"
            f"⚡ <b>سرعت:</b> {speed_mb:.1f} MB/s\n"
            f"📦 <b>حجم:</b> {dl_mb:.1f} MB / {total_mb:.1f} MB\n"
            f"⏱️ <b>زمان باقی‌مانده:</b> {int(eta)} ثانیه"
        )

        async def _edit():
            try:
                await self.message.edit_text(
                    text,
                    reply_markup=self.cancel_markup,
                    parse_mode=ParseMode.HTML,
                )
            except Exception:
                pass

        asyncio.run_coroutine_threadsafe(_edit(), self.loop)


async def require_channel_membership(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    """Require users to join the configured updates channel (if set) before using bot features."""
    user = update.effective_user
    if not user:
        return False

    # Admins always bypass channel requirement
    if is_bot_admin(user):
        return True

    # Group and supergroup chats bypass channel requirement so group downloads work smoothly
    chat = update.effective_chat
    if chat and chat.type in ("group", "supergroup"):
        return True

    channel = config.FORCE_SUB_CHANNEL
    if not channel or channel.lower() in ("none", "off", "false", "disable", "disabled", "@bootscreen", "bootscreen"):
        return True

    clean_channel = channel.lstrip("@")
    channel_url = f"https://t.me/{clean_channel}"

    try:
        member = await context.bot.get_chat_member(chat_id=channel, user_id=user.id)
        if member.status in ("member", "administrator", "creator"):
            return True
    except Exception as e:
        logger.warning(f"Could not verify membership in {channel}: {e}. Failing open.")
        return True

    message = (
        f"🔒 <b>برای استفاده از ربات ابتدا عضو کانال شوید:</b>\n\n"
        f"۱. روی دکمه <b>عضویت در کانال</b> بزنید و عضو {html.escape(channel)} شوید.\n"
        f"۲. برگردید و دکمه <b>عضو شدم</b> را بزنید."
    )
    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton("📢 عضویت در کانال", url=channel_url)],
        [InlineKeyboardButton("✅ عضو شدم", callback_data="check_membership")],
    ])
    if update.message:
        await update.message.reply_text(message, reply_markup=keyboard, parse_mode=ParseMode.HTML)
    elif update.callback_query and update.callback_query.message:
        await update.callback_query.message.reply_text(message, reply_markup=keyboard, parse_mode=ParseMode.HTML)
    return False


async def check_user_auth(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    """Authorize user, enforce group enabled state, maintenance mode, and channel membership."""
    user = update.effective_user
    if not user:
        return False

    is_adm = is_bot_admin(user)
    analytics.track_user(user.id, user.username, user.first_name)

    # Track group membership and enforce admin group toggle
    chat = update.effective_chat
    if chat and chat.type in ("group", "supergroup"):
        analytics.track_group(
            chat.id,
            title=getattr(chat, "title", "") or "",
            username=getattr(chat, "username", "") or "",
            chat_type=chat.type,
            is_member=True,
        )
        if not is_adm and not analytics.is_group_enabled(chat.id):
            return False

    if is_maintenance_mode() and not is_adm:
        if update.callback_query:
            try:
                await update.callback_query.answer("🛠️ ربات موقتاً در حالت تعمیرات است.", show_alert=True)
            except Exception:
                pass
        elif update.effective_message and (not chat or chat.type == "private"):
            await update.effective_message.reply_text(
                "🛠️ <b>ربات موقتاً در حالت تعمیرات است.</b>\nلطفاً کمی بعد دوباره امتحان کنید.",
                parse_mode=ParseMode.HTML,
            )
        return False

    if not config.is_user_allowed(user.id) and not is_adm:
        if update.effective_message:
            await update.effective_message.reply_text(
                f"⛔ <b>دسترسی مجاز نیست</b>\n"
                f"شناسه کاربری شما: <code>{user.id}</code>\n"
                f"ارتباط با ادمین: <a href=\"{ADMIN_LINK}\">{html.escape(ADMIN_USERNAME)}</a>",
                parse_mode=ParseMode.HTML,
            )
        return False

    return await require_channel_membership(update, context)


async def check_user_download_quota(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    """Verify user has remaining daily download count and MB quota."""
    user = update.effective_user
    if not user:
        return False
    allowed, reason = analytics.check_user_quota(user.id, is_admin=is_bot_admin(user))
    if not allowed:
        if update.callback_query:
            try:
                await update.callback_query.answer("⛔ سهمیه روزانه شما تکمیل شده است.", show_alert=True)
            except Exception:
                pass
        if update.effective_message:
            await update.effective_message.reply_text(reason, parse_mode=ParseMode.HTML)
        return False
    return True


async def start_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /start command (including inline deep-links /start dl_<token>)."""
    if not await check_user_auth(update, context):
        return

    user = update.effective_user
    # Handle deep-link from Inline Mode: /start dl_<token>
    if context.args and context.args[0].startswith("dl_"):
        token = context.args[0][3:]
        il_sess = inline_sessions.get(token)
        if il_sess:
            if not await check_user_download_quota(update, context):
                return
            t_url = il_sess["url"]
            t_plat = il_sess.get("platform") or detect_platform(t_url)
            t_action = il_sess.get("action") or "audio"
            t_res = il_sess.get("resolution")
            status_msg = await update.effective_message.reply_text(
                f"⚡ <b>در حال دریافت از {html.escape(t_plat)}...</b>",
                parse_mode=ParseMode.HTML,
            )
            await execute_download(
                chat_id=update.effective_chat.id,
                status_msg=status_msg,
                target_url=t_url,
                platform=t_plat,
                action=t_action,
                context=context,
                resolution=t_res,
                owner_id=user.id,
                chat_username=getattr(user, "username", None),
            )
            return
        await update.effective_message.reply_text(
            "⚠️ <i>مهلت این لینک Inline تمام شده است. لطفاً دوباره جستجو یا لینک را ارسال کنید.</i>",
            parse_mode=ParseMode.HTML,
        )
        return

    bot_username = context.bot.username if (context.bot and context.bot.username) else ""
    add_group_url = f"https://t.me/{bot_username}?startgroup=true" if bot_username else None

    welcome_text = (
        f"👋 <b>سلام {html.escape(user.first_name)}!</b>\n\n"
        f"به ربات <b>دانلودر همه‌کاره مدیا</b> خوش آمدید 📥\n"
        f"دانلود ویدیو، عکس، آلبوم و صوت با کیفیت اصلی از "
        f"<b>توییتر (X)، اینستاگرام، یوتیوب، تیک‌تاک، اسپاتیفای، ساندکلود، پینترست، ردیت</b> و صدها سایت دیگر.\n\n"
        f"👥 <b>قابل استفاده در گروه‌ها:</b>\n"
        f"ربات را به گروه اضافه کنید تا هر لینکی که اعضا می‌فرستند به صورت خودکار دانلود و ارسال شود.\n\n"
        f"📌 <b>دستورات سریع:</b>\n"
        f"• <b>ارسال لینک</b> — دانلود خودکار (برای یوتیوب همراه با انتخاب کیفیت 480p / 720p / 1080p)\n"
        f"• <code>/mp3 &lt;لینک&gt;</code> — استخراج فایل صوتی MP3 با کاور\n"
        f"• <code>/story &lt;یوزرنیم&gt;</code> — دانلود استوری‌های اینستاگرام در یک آلبوم\n"
        f"• <code>/pfp &lt;یوزرنیم یا لینک&gt;</code> — دانلود عکس پروفایل با کیفیت HD\n"
        f"• <b>حالت Inline:</b> در هر چتی <code>@{html.escape(bot_username or 'Bot')} اسم آهنگ یا لینک</code> بنویسید\n"
        f"• <code>/stop</code> — توقف دانلودهای فعال\n"
        f"• <code>/ping</code> — بررسی وضعیت و پینگ سرور\n"
        f"• <code>/help</code> — راهنمای کامل\n\n"
        f"👑 <b>ادمین:</b> <a href=\"{ADMIN_LINK}\">{ADMIN_USERNAME}</a>"
    )

    keyboard = []
    if add_group_url:
        keyboard.append([InlineKeyboardButton("➕ افزودن ربات به گروه", url=add_group_url)])

    keyboard.extend([
        [
            InlineKeyboardButton("📖 راهنما", callback_data="open_help"),
            InlineKeyboardButton("💬 ارتباط با ادمین", callback_data="open_admin"),
        ],
    ])

    await update.effective_message.reply_text(
        welcome_text,
        reply_markup=InlineKeyboardMarkup(keyboard),
        parse_mode=ParseMode.HTML,
        disable_web_page_preview=True,
    )


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /help command."""
    if not await check_user_auth(update, context):
        return

    user = update.effective_user
    is_adm = is_bot_admin(user)

    admin_section = ""
    if is_adm:
        admin_section = (
            "\n👑 <b>دستورات ادمین:</b>\n"
            "• <code>/panel</code> — پنل تنظیمات محدودیت‌ها و مدیریت گروه‌ها\n"
            "• <code>/cookies</code> — وضعیت کوکی‌ها و تنظیمات\n"
            "• <code>/clean</code> — پاکسازی فایل‌های موقت\n"
            "• <code>/stats</code> — آمار کامل کاربران و دانلودها\n"
            "• <code>/broadcast &lt;متن&gt;</code> — ارسال پیام همگانی\n"
            "• <i>فایل cookies.txt را مستقیم بفرستید تا کوکی‌ها آپدیت شوند</i>\n"
        )

    help_text = (
        "📖 <b>راهنمای استفاده از ربات</b>\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
        "📥 <b>نحوه دانلود:</b>\n"
        "۱. لینک ویدیو، ریلز، پست یا عکس را بفرستید.\n"
        "۲. برای لینک‌های یوتیوب، کیفیت دلخواه (480p / 720p / 1080p یا MP3) را انتخاب کنید.\n"
        "۳. سایر پلتفرم‌ها بلافاصله با بهترین کیفیت دانلود و ارسال می‌شوند.\n\n"
        "🎵 <b>دانلود صوت (<code>/mp3</code>):</b>\n"
        "• دستور <code>/mp3 &lt;لینک&gt;</code> را بفرستید یا زیر هر ویدیو روی دکمه <b>استخراج MP3</b> بزنید.\n\n"
        "📌 <b>همه دستورات:</b>\n"
        "• <code>/start</code> — منوی اصلی\n"
        "• <code>/pfp &lt;لینک یا یوزرنیم&gt;</code> — دانلود عکس پروفایل HD\n"
        "• <code>/mp3 &lt;لینک&gt;</code> — استخراج فایل صوتی MP3\n"
        "• <code>/stop</code> — توقف دانلودهای در حال انجام\n"
        "• <code>/ping</code> — بررسی سرعت پاسخ‌گویی سرور\n"
        "• <code>/stats</code> — مشاهده آمار ربات\n"
        "• <code>/admin</code> — ارتباط با ادمین\n"
        "• <code>/help</code> — نمایش این راهنما\n"
        f"{admin_section}\n"
        f"👑 <b>ادمین:</b> <a href=\"{ADMIN_LINK}\">{ADMIN_USERNAME}</a>"
    )

    keyboard = [
        [
            InlineKeyboardButton("💬 پیام به ادمین", url=ADMIN_LINK),
        ]
    ]

    await update.effective_message.reply_text(
        help_text,
        reply_markup=InlineKeyboardMarkup(keyboard),
        parse_mode=ParseMode.HTML,
        disable_web_page_preview=True,
    )


async def admin_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /admin and /contact commands."""
    if not await check_user_auth(update, context):
        return

    admin_text = (
        "👑 <b>پشتیبانی و ارتباط با ادمین</b>\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
        f"• <b>تلگرام:</b> <a href=\"{ADMIN_LINK}\">{ADMIN_USERNAME}</a>\n\n"
        "💬 <i>در صورت بروز مشکل یا پیشنهاد، از طریق دکمه زیر پیام بدهید.</i>"
    )

    keyboard = [
        [
            InlineKeyboardButton(f"💬 پیام به {ADMIN_USERNAME}", url=ADMIN_LINK),
        ]
    ]

    await update.effective_message.reply_text(
        admin_text,
        reply_markup=InlineKeyboardMarkup(keyboard),
        parse_mode=ParseMode.HTML,
        disable_web_page_preview=True,
    )


async def about_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /about command."""
    if not await check_user_auth(update, context):
        return

    user = update.effective_user
    about_text = (
        "🤖 <b>ربات دانلودر همه‌کاره مدیا</b>\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
        f"• <b>نسخه:</b> {config.BOT_VERSION}\n"
        "• <b>موتور:</b> Python 3.11 • yt-dlp • Cobalt • FFmpeg\n"
        f"• <b>آپتایم:</b> {analytics.format_uptime()}\n"
        f"• <b>ادمین:</b> <a href=\"{ADMIN_LINK}\">{ADMIN_USERNAME}</a>"
    )

    row = []
    if is_bot_admin(user):
        row.append(InlineKeyboardButton("📜 تغییرات نسخه", callback_data="show_changelog"))
    row.append(InlineKeyboardButton("💬 ارتباط با ادمین", url=ADMIN_LINK))
    keyboard = [row]

    await update.effective_message.reply_text(
        about_text,
        reply_markup=InlineKeyboardMarkup(keyboard),
        parse_mode=ParseMode.HTML,
        disable_web_page_preview=True,
    )


def get_changelog_text() -> str:
    """Generate the latest release notes for admin."""
    return (
        f"📢 <b>یادداشت تغییرات نسخه {config.BOT_VERSION}</b>\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
        "• 🎵 پشتیبانی کامل از <b>Spotify</b> (خواندن متادیتا و کاور اصلی + دانلود از YouTube Music + تگ کامل ID3v2.3)\n"
        "• ☁️ پشتیبانی کامل از <b>SoundCloud</b> با کاور HD و تگ‌های کامل ID3\n"
        "• ⚡ آپلودر هیبریدی MTProto تا ۲ گیگابایت (تک‌پارت بدون تقسیم)\n"
        "• 🔄 پردازش هم‌زمان درخواست‌ها (Concurrent Updates)\n"
        "• 🔎 حالت Inline (@BotUsername اسم آهنگ یا لینک) + کش هوشمند file_id\n"
        "• 📸 دانلود استوری‌های اینستاگرام (/story) به‌صورت آلبوم واحد\n"
        "• 📋 پشتیبانی هوشمند و صفحه‌بندی‌شده از پلی‌لیست و آلبوم Spotify/YouTube\n"
        "• 𝕏 دانلودر کامل <b>توییتر (X)</b> با نمایش ری‌کوت، ریپلای (همراه فلش)، متن خالی، ویدیو با تغییر کیفیت و آلبوم\n"
        "• 📸 دور زدن محدودیت ۱۰ عکس تلگرام با ارسال تا ۲۰ عکس در قالب آلبوم + کوت پایین آن\n"
        "• ✨ طراحی ظاهری جدید با پشتیبانی از ایموجی‌های پریمیوم تلگرام و مدیریت در /panel\n"
        "• ⚙️ پنل تنظیمات ادمین (/panel) برای تعیین محدودیت‌ها و فعال/غیرفعال کردن گروه‌ها"
    )


async def changelog_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /changelog command (Admin only)."""
    if not await check_user_auth(update, context):
        return

    user = update.effective_user
    if not is_bot_admin(user):
        await update.message.reply_text(
            "⛔ <b>دسترسی محدود:</b> این دستور مخصوص ادمین ربات است.",
            parse_mode=ParseMode.HTML,
        )
        return

    await update.message.reply_text(get_changelog_text(), parse_mode=ParseMode.HTML)


async def stats_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /stats and /analytics commands."""
    if not await check_user_auth(update, context):
        return

    user = update.effective_user
    if is_bot_admin(user):
        text = analytics.format_admin_dashboard()
        keyboard = [
            [
                InlineKeyboardButton("🔄 بروزرسانی آمار", callback_data="refresh_stats"),
            ]
        ]
    else:
        text = analytics.format_public_dashboard()
        keyboard = [
            [
                InlineKeyboardButton("💬 ارتباط با ادمین", url=ADMIN_LINK),
            ]
        ]

    await update.message.reply_text(
        text,
        reply_markup=InlineKeyboardMarkup(keyboard),
        parse_mode=ParseMode.HTML,
        disable_web_page_preview=True,
    )


async def broadcast_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /broadcast <message> - Admin only announcement to all bot users."""
    if not await check_user_auth(update, context):
        return

    user = update.effective_user
    if not is_bot_admin(user):
        await update.message.reply_text(
            "⛔ <b>دسترسی محدود:</b> این دستور مخصوص ادمین ربات است.",
            parse_mode=ParseMode.HTML,
        )
        return

    if not context.args:
        await update.message.reply_text(
            "📢 <b>نحوه استفاده از ارسال همگانی:</b>\n\n"
            "<code>/broadcast &lt;متن پیام&gt;</code>",
            parse_mode=ParseMode.HTML,
        )
        return

    broadcast_text = " ".join(context.args)
    user_ids = analytics.get_all_user_ids(include_blocked=False)

    if not user_ids:
        await update.message.reply_text("⚠️ <i>کاربری برای ارسال پیام یافت نشد.</i>", parse_mode=ParseMode.HTML)
        return

    status_msg = await update.message.reply_text(
        f"⏳ <b>در حال ارسال پیام به {len(user_ids)} کاربر...</b>",
        parse_mode=ParseMode.HTML,
    )

    sent = 0
    blocked = 0
    failed = 0
    formatted_msg = (
        f"📢 <b>اطلاعیه ادمین</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
        f"{html.escape(broadcast_text)}"
    )

    for idx, uid in enumerate(user_ids, 1):
        try:
            await context.bot.send_message(
                chat_id=uid,
                text=formatted_msg,
                parse_mode=ParseMode.HTML,
            )
            sent += 1
            await asyncio.sleep(0.04)
        except Exception as e:
            err_str = str(e).lower()
            if "retry after" in err_str or "flood" in err_str:
                wait_sec = getattr(e, "retry_after", 5) or 5
                await asyncio.sleep(float(wait_sec) + 0.5)
                try:
                    await context.bot.send_message(
                        chat_id=uid,
                        text=formatted_msg,
                        parse_mode=ParseMode.HTML,
                    )
                    sent += 1
                except Exception:
                    failed += 1
            elif "blocked" in err_str or "forbidden" in err_str or "deactivated" in err_str:
                blocked += 1
                analytics.mark_user_blocked(uid)
            else:
                failed += 1

        if idx % 25 == 0 or idx == len(user_ids):
            try:
                await status_msg.edit_text(
                    f"⏳ <b>ارسال همگانی در حال انجام...</b>\n\n"
                    f"• پیشرفت: {idx}/{len(user_ids)}\n"
                    f"• موفق: {sent}\n"
                    f"• مسدود/غیرفعال: {blocked}\n"
                    f"• خطا: {failed}",
                    parse_mode=ParseMode.HTML,
                )
            except Exception:
                pass

    await status_msg.edit_text(
        f"✅ <b>ارسال همگانی تکمیل شد!</b>\n\n"
        f"• 👥 <b>کل کاربران:</b> {len(user_ids)}\n"
        f"• 📬 <b>ارسال‌شده:</b> {sent}\n"
        f"• 🚫 <b>مسدود/غیرفعال:</b> {blocked}\n"
        f"• ⚠️ <b>خطا:</b> {failed}",
        parse_mode=ParseMode.HTML,
    )


def format_duration(seconds: float) -> str:
    """Format duration in seconds into a human-readable time string."""
    if not seconds or seconds <= 0:
        return ""
    total_sec = int(round(seconds))
    hrs = total_sec // 3600
    mins = (total_sec % 3600) // 60
    secs = total_sec % 60
    if hrs > 0:
        return f"{hrs}:{mins:02d}:{secs:02d}"
    return f"{mins:02d}:{secs:02d}"


def get_promo_caption_footer() -> str:
    """Return promotional channel footer text for media captions."""
    return ""


def get_media_post_keyboard(
    vid_session_id: Optional[str] = None,
    doc_session_id: Optional[str] = None,
) -> Optional[InlineKeyboardMarkup]:
    """Build the action keyboard attached to media outputs."""
    rows = []
    action_row = []
    if vid_session_id:
        action_row.append(
            InlineKeyboardButton("🎵 استخراج MP3", callback_data=f"dl:aud:{vid_session_id}")
        )
    if doc_session_id:
        action_row.append(
            InlineKeyboardButton("📁 فایل اصلی (Full HD)", callback_data=f"dl:doc:{doc_session_id}")
        )
    if action_row:
        rows.append(action_row)
    return InlineKeyboardMarkup(rows) if rows else None


# Hybrid MTProto (Telethon) uploader state
MTPROTO_THRESHOLD_MB = 48.0
_mtproto_client = None
_mtproto_lock: Optional[asyncio.Lock] = None


def get_mtproto_credentials() -> tuple:
    """Return (api_id: int, api_hash: str) from environment or config."""
    raw_id = os.getenv("TELEGRAM_API_ID", "").strip() or str(getattr(config, "TELEGRAM_API_ID", "") or "").strip()
    api_hash = os.getenv("TELEGRAM_API_HASH", "").strip() or str(getattr(config, "TELEGRAM_API_HASH", "") or "").strip()
    try:
        api_id = int(raw_id) if raw_id else 0
    except ValueError:
        api_id = 0
    return api_id, api_hash


def is_mtproto_enabled() -> bool:
    """Check if Telethon hybrid MTProto uploader is available and configured."""
    if not TELETHON_AVAILABLE:
        return False
    if os.getenv("DISABLE_MTPROTO_UPLOAD", "").strip().lower() in ("1", "true", "yes"):
        return False
    api_id, api_hash = get_mtproto_credentials()
    return api_id > 0 and bool(api_hash)


async def get_mtproto_client():
    """Lazily initialize and return a connected Telethon bot client (MemorySession)."""
    global _mtproto_client, _mtproto_lock
    if not is_mtproto_enabled():
        return None
    if _mtproto_lock is None:
        _mtproto_lock = asyncio.Lock()
    async with _mtproto_lock:
        if _mtproto_client is None:
            api_id, api_hash = get_mtproto_credentials()
            _mtproto_client = TelegramClient(
                MemorySession(),
                api_id,
                api_hash,
                connection_retries=5,
                retry_delay=2,
            )
            await _mtproto_client.start(bot_token=config.TELEGRAM_BOT_TOKEN)
        elif not _mtproto_client.is_connected():
            await _mtproto_client.connect()
        return _mtproto_client


async def disconnect_mtproto_client() -> None:
    """Cleanly disconnect the Telethon client on bot shutdown."""
    global _mtproto_client
    if _mtproto_client is not None:
        try:
            await _mtproto_client.disconnect()
        except Exception:
            pass
        _mtproto_client = None


async def resolve_mtproto_entity(client, chat_id: int, chat_username: Optional[str] = None):
    """Resolve Telegram peer for MTProto bot upload with raw InputPeer fallback."""
    try:
        return await client.get_input_entity(chat_id)
    except Exception:
        pass
    if chat_username:
        try:
            return await client.get_input_entity(chat_username.lstrip("@"))
        except Exception:
            pass
    if chat_id > 0:
        return InputPeerUser(chat_id, 0)
    chat_str = str(chat_id)
    if chat_str.startswith("-100") and chat_str[4:].isdigit():
        return InputPeerChannel(int(chat_str[4:]), 0)
    return InputPeerChat(abs(chat_id))


async def mtproto_upload_file(
    chat_id: int,
    file_path: Path,
    caption: str,
    media_kind: str = "video",
    thumb_path: Optional[Path] = None,
    duration: int = 0,
    width: Optional[int] = None,
    height: Optional[int] = None,
    title: str = "",
    performer: str = "",
    vid_session_id: Optional[str] = None,
    status_msg=None,
    chat_username: Optional[str] = None,
) -> bool:
    """
    Upload a file up to 2 GB as a single part via Telethon MTProto.
    Returns True on success, False if MTProto is unavailable or fails.
    """
    client = await get_mtproto_client()
    if client is None:
        return False

    entity = await resolve_mtproto_entity(client, chat_id, chat_username=chat_username)

    # Probe video/gif metadata if dimensions or duration are missing
    if media_kind in ("video", "gif") and (not width or not height or not duration):
        p_w, p_h, p_dur = await asyncio.to_thread(downloader.probe_video_metadata, Path(file_path))
        width = width or p_w or 1280
        height = height or p_h or 720
        duration = duration or p_dur

    attributes = []
    force_document = False
    supports_streaming = False

    if media_kind == "gif":
        supports_streaming = True
        if DocumentAttributeAnimated is not None:
            attributes.append(DocumentAttributeAnimated())
        attributes.append(
            DocumentAttributeVideo(
                duration=int(duration or 0),
                w=int(width or 640),
                h=int(height or 360),
                supports_streaming=True,
            )
        )
    elif media_kind == "video":
        supports_streaming = True
        attributes.append(
            DocumentAttributeVideo(
                duration=int(duration or 0),
                w=int(width or 1280),
                h=int(height or 720),
                supports_streaming=True,
            )
        )
    elif media_kind == "audio":
        attributes.append(
            DocumentAttributeAudio(
                duration=int(duration or 0),
                title=(title or "Audio")[:64],
                performer=(performer or "Unknown")[:64],
            )
        )
    else:
        force_document = True

    buttons = None
    if vid_session_id and TgButton is not None:
        buttons = [[TgButton.inline("🎵 استخراج MP3", data=f"dl:aud:{vid_session_id}".encode("utf-8"))]]

    thumb_arg = str(thumb_path) if (thumb_path and Path(thumb_path).exists()) else None

    # Enforce Telegram 1024-char caption ceiling safely
    safe_caption = caption[:1020] if caption else ""
    last_edit = {"t": 0.0}
    file_label = html.escape((title or Path(file_path).name)[:55])

    async def _upload_progress(sent_bytes: int, total_bytes: int):
        if not status_msg or not total_bytes:
            return
        now = time.time()
        if now - last_edit["t"] < 2.5 and sent_bytes < total_bytes:
            return
        last_edit["t"] = now
        pct = (sent_bytes / total_bytes) * 100.0
        bar = render_progress_bar(pct, width=10)
        sent_mb = sent_bytes / (1024 * 1024)
        tot_mb = total_bytes / (1024 * 1024)
        try:
            await status_msg.edit_text(
                f"🚀 <b>در حال آپلود تک‌پارت (MTProto)...</b>\n\n"
                f"<code>{html.escape(bar)}</code>\n"
                f"▫️ <b>فایل:</b> {file_label}\n"
                f"📦 <b>آپلود:</b> {sent_mb:.1f} MB / {tot_mb:.1f} MB",
                parse_mode=ParseMode.HTML,
            )
        except Exception:
            pass

    send_kwargs: Dict[str, Any] = {
        "file": str(file_path),
        "caption": safe_caption,
        "parse_mode": "html",
        "thumb": thumb_arg,
        "attributes": attributes or None,
        "supports_streaming": supports_streaming,
        "force_document": force_document,
        "buttons": buttons,
        "progress_callback": _upload_progress,
    }

    try:
        await client.send_file(entity, **send_kwargs)
        return True
    except Exception as e:
        err_s = str(e).lower()
        # Fallback if Telethon version rejects expandable blockquote or HTML tags
        if any(k in err_s for k in ("html", "parse", "entity", "blockquote", "caption")):
            try:
                clean_cap = safe_caption.replace("<blockquote expandable>", "<blockquote>")
                send_kwargs["caption"] = clean_cap
                await client.send_file(entity, **send_kwargs)
                return True
            except Exception:
                try:
                    plain_cap = f"🎬 {(title or Path(file_path).name)[:200]}"
                    send_kwargs["caption"] = plain_cap
                    send_kwargs["parse_mode"] = None
                    await client.send_file(entity, **send_kwargs)
                    return True
                except Exception as e2:
                    logger.warning("MTProto plain fallback upload failed: %s", e2)
                    return False
        logger.warning("MTProto single-part upload failed (%s); will fall back to Cloud API.", e)
        return False


async def execute_download(
    chat_id: int,
    status_msg,
    target_url: str,
    platform: str,
    action: str,
    context: ContextTypes.DEFAULT_TYPE,
    resolution: Optional[int] = None,
    owner_id: Optional[int] = None,
    force_document: bool = False,
    chat_username: Optional[str] = None,
) -> None:
    """Perform download with live progress bar, inline cancel button, and 100s YouTube timeout."""
    cur_task = asyncio.current_task()
    task_id = uuid.uuid4().hex[:8]
    cancel_kb = get_cancel_keyboard(task_id)
    yt_timeout_flag = {"timed_out": False}

    if cur_task:
        register_user_task(chat_id, cur_task)
        if owner_id and owner_id != chat_id:
            register_user_task(owner_id, cur_task)
        active_download_tasks[task_id] = {
            "task": cur_task,
            "owner_id": owner_id or chat_id,
            "chat_id": chat_id,
        }
        cur_task.add_done_callback(lambda _: active_download_tasks.pop(task_id, None))

    try:
        await status_msg.edit_reply_markup(reply_markup=cancel_kb)
    except Exception:
        pass

    sem = get_download_semaphore()
    if sem.locked():
        try:
            await status_msg.edit_text(
                "⏳ <b>در صف انتظار...</b> سرور در حال پردازش دانلودهای دیگر است. به‌زودی نوبت شما می‌شود!",
                reply_markup=cancel_kb,
                parse_mode=ParseMode.HTML,
            )
        except Exception:
            pass

    async with sem:
        loop = asyncio.get_running_loop()
        tracker = ProgressTracker(status_msg, loop, platform, cancel_markup=cancel_kb)

        watchdog_task: Optional[asyncio.Task] = None
        if platform == "YouTube" and YOUTUBE_LINK_TIMEOUT > 0 and cur_task:
            async def _yt_timeout_watchdog():
                try:
                    await asyncio.sleep(YOUTUBE_LINK_TIMEOUT)
                    if not tracker.has_started_bytes and not cur_task.done():
                        yt_timeout_flag["timed_out"] = True
                        cur_task.cancel()
                except asyncio.CancelledError:
                    pass

            watchdog_task = asyncio.create_task(_yt_timeout_watchdog())
            cur_task.add_done_callback(lambda _: watchdog_task.cancel() if not watchdog_task.done() else None)

        if action == "media":
            link_type = detect_link_type(target_url)
            clean_url_lower = target_url.lower()
            is_profile_link = (link_type == "profile" or is_profile_url(target_url))
            is_video_link = (
                not is_profile_link and (
                    link_type == "video"
                    or any(v_kw in clean_url_lower for v_kw in ("/reel/", "/reels/", "/tv/", "/video/", "/watch", "v.redd.it", "tiktok.com", "youtu", "/shorts/"))
                )
            )
            if is_video_link:
                init_action = ChatAction.UPLOAD_VIDEO
            elif link_type in ("image", "profile") or is_profile_link:
                init_action = ChatAction.UPLOAD_PHOTO
            elif link_type == "document":
                init_action = ChatAction.UPLOAD_DOCUMENT
            elif link_type == "audio":
                init_action = ChatAction.UPLOAD_VOICE
            else:
                init_action = ChatAction.TYPING
            try:
                await context.bot.send_chat_action(chat_id=chat_id, action=init_action)
            except Exception:
                pass

            try:
                result = await downloader.download_media(
                    url=target_url,
                    resolution=resolution,
                    progress_callback=tracker.on_progress,
                )
                if watchdog_task and not watchdog_task.done():
                    watchdog_task.cancel()
                media_type = "document" if force_document else result.get("type", "video")
                dir_path = result.get("dir_path")
                title = result.get("title", "Media")
                duration = result.get("duration", 0)
                filesize_mb = result.get("filesize_mb", 0)

                # Save session for quick post-download action buttons
                vid_session_id = uuid.uuid4().hex[:8]
                url_sessions[vid_session_id] = {
                    "url": target_url,
                    "platform": platform,
                    "time": time.time(),
                    "user_id": chat_id,
                    "file_path": str(result.get("file_path", "")),
                }
                cleanup_expired_sessions()

                # 0. Profile Picture / Avatar delivery
                if result.get("is_profile"):
                    await context.bot.send_chat_action(chat_id=chat_id, action=ChatAction.UPLOAD_PHOTO)
                    file_path = result["file_path"]
                    name = result.get("name") or title
                    username = result.get("username", "")
                    bio = result.get("bio", "").strip()
                    profile_url = result.get("profile_url", "")

                    clean_name = name.lstrip("@").strip()
                    clean_username = username.lstrip("@").strip()
                    if not clean_name or clean_name.lower() == clean_username.lower():
                        caption = f"👤 <b>@{html.escape(clean_username)}</b>"
                    else:
                        caption = f"👤 <b>{html.escape(clean_name)}</b> (<code>@{html.escape(clean_username)}</code>)"
                    caption += f"\n\n▫️ <b>پلتفرم:</b> {html.escape(platform)}"
                    if bio:
                        clean_bio = " ".join(bio.split())[:200] + ("..." if len(bio) > 200 else "")
                        caption += f"\n▫️ <b>بیو:</b> <i>{html.escape(clean_bio)}</i>"
                    caption += f"\n▫️ <b>حجم:</b> {filesize_mb:.2f} MB"

                    pfp_buttons = []
                    action_row = []
                    if profile_url and profile_url.startswith("http"):
                        action_row.append(InlineKeyboardButton("🔗 مشاهده پروفایل", url=profile_url))
                    action_row.append(InlineKeyboardButton("📁 فایل اصلی (Full HD)", callback_data=f"dl:doc:{vid_session_id}"))
                    if action_row:
                        pfp_buttons.append(action_row)
                    pfp_keyboard = InlineKeyboardMarkup(pfp_buttons) if pfp_buttons else None

                    with open(file_path, "rb") as f:
                        try:
                            await context.bot.send_photo(
                                chat_id=chat_id,
                                photo=f,
                                caption=caption,
                                parse_mode=ParseMode.HTML,
                                reply_markup=pfp_keyboard,
                                read_timeout=300,
                                write_timeout=300,
                            )
                        except Exception as e:
                            err_str = str(e).lower()
                            if "parse entities" in err_str:
                                f.seek(0)
                                plain_caption = f"👤 {name} (@{username})\n\n▫️ پلتفرم: {platform}\n▫️ حجم: {filesize_mb:.2f} MB"
                                await context.bot.send_photo(
                                    chat_id=chat_id,
                                    photo=f,
                                    caption=plain_caption,
                                    reply_markup=pfp_keyboard,
                                    read_timeout=300,
                                    write_timeout=300,
                                )
                            elif "image_process_failed" in err_str:
                                f.seek(0)
                                await context.bot.send_document(
                                    chat_id=chat_id,
                                    document=f,
                                    caption=caption,
                                    parse_mode=ParseMode.HTML,
                                    reply_markup=pfp_keyboard,
                                )
                            else:
                                raise
                    analytics.track_download(chat_id, platform, "profile")

                # 0.5. Native GIF / Animation delivery (Reddit GIFs, Tenor, Giphy, RedGIFs, direct .gif)
                elif media_type == "gif":
                    await context.bot.send_chat_action(chat_id=chat_id, action=ChatAction.UPLOAD_VIDEO)
                    file_path = Path(result["file_path"])
                    thumb_file = result.get("thumb_file")
                    g_width = result.get("width")
                    g_height = result.get("height")
                    caption = (
                        f"{format_media_caption_title(title, '🎞️')}\n\n"
                        f"▫️ <b>پلتفرم:</b> {html.escape(platform)}\n"
                        f"▫️ <b>فرمت:</b> GIF\n"
                        f"▫️ <b>حجم:</b> {filesize_mb:.1f} MB"
                    )
                    thumb_handle = open(thumb_file, "rb") if (thumb_file and Path(thumb_file).exists()) else None
                    try:
                        gif_sent_mtproto = False
                        if not config.LOCAL_BOT_API_URL and is_mtproto_enabled() and filesize_mb > MTPROTO_THRESHOLD_MB:
                            gif_sent_mtproto = await mtproto_upload_file(
                                chat_id=chat_id,
                                file_path=file_path,
                                caption=caption,
                                media_kind="gif",
                                thumb_path=Path(thumb_file) if thumb_file else None,
                                duration=int(duration or 0),
                                width=g_width,
                                height=g_height,
                                title=title,
                                status_msg=status_msg,
                                chat_username=chat_username,
                            )
                        if not gif_sent_mtproto:
                            with open(file_path, "rb") as f:
                                try:
                                    await context.bot.send_animation(
                                        chat_id=chat_id,
                                        animation=f,
                                        thumbnail=thumb_handle,
                                        duration=int(duration) if duration else None,
                                        width=g_width,
                                        height=g_height,
                                        caption=caption,
                                        parse_mode=ParseMode.HTML,
                                        read_timeout=300,
                                        write_timeout=300,
                                    )
                                except Exception as e:
                                    if "parse entities" in str(e).lower():
                                        f.seek(0)
                                        if thumb_handle and hasattr(thumb_handle, "seek"):
                                            thumb_handle.seek(0)
                                        plain_caption = f"🎞️ {title[:100]}\n\n▫️ پلتفرم: {platform}\n▫️ حجم: {filesize_mb:.1f} MB"
                                        await context.bot.send_animation(
                                            chat_id=chat_id,
                                            animation=f,
                                            thumbnail=thumb_handle,
                                            duration=int(duration) if duration else None,
                                            width=g_width,
                                            height=g_height,
                                            caption=plain_caption,
                                            read_timeout=300,
                                            write_timeout=300,
                                        )
                                    else:
                                        raise
                    finally:
                        if thumb_handle:
                            thumb_handle.close()
                    analytics.track_download(chat_id, platform, "gif")

                # 1. Single Photo delivery
                elif media_type == "photo":
                    await context.bot.send_chat_action(chat_id=chat_id, action=ChatAction.UPLOAD_PHOTO)
                    file_path = result["file_path"]
                    caption = (
                        f"{format_media_caption_title(title, '🖼️')}\n\n"
                        f"▫️ <b>پلتفرم:</b> {html.escape(platform)}\n"
                        f"▫️ <b>حجم:</b> {filesize_mb:.1f} MB"
                    )
                    photo_keyboard = get_media_post_keyboard(
                        vid_session_id=vid_session_id if is_video_link else None,
                        doc_session_id=vid_session_id,
                    )

                    with open(file_path, "rb") as f:
                        try:
                            await context.bot.send_photo(
                                chat_id=chat_id,
                                photo=f,
                                caption=caption,
                                parse_mode=ParseMode.HTML,
                                reply_markup=photo_keyboard,
                                read_timeout=300,
                                write_timeout=300,
                            )
                        except Exception as e:
                            err_str = str(e).lower()
                            if "parse entities" in err_str:
                                f.seek(0)
                                plain_caption = f"🖼️ {title[:100]}\n\n▫️ پلتفرم: {platform}\n▫️ حجم: {filesize_mb:.1f} MB"
                                await context.bot.send_photo(
                                    chat_id=chat_id,
                                    photo=f,
                                    caption=plain_caption,
                                    reply_markup=photo_keyboard,
                                    read_timeout=300,
                                    write_timeout=300,
                                )
                            elif "image_process_failed" in err_str:
                                logger.warning("send_photo rejected with image_process_failed; falling back to document")
                                f.seek(0)
                                await context.bot.send_document(
                                    chat_id=chat_id,
                                    document=f,
                                    caption=caption,
                                    parse_mode=ParseMode.HTML,
                                    reply_markup=photo_keyboard,
                                )
                            else:
                                raise
                    analytics.track_download(chat_id, platform, "photo")

                # 2. Multi-item album / carousel delivery
                elif media_type == "album":
                    await context.bot.send_chat_action(chat_id=chat_id, action=ChatAction.UPLOAD_PHOTO)
                    file_paths: List[Path] = result.get("file_paths", [])
                    item_count = len(file_paths)
                    caption = (
                        f"{format_media_caption_title(title, '📸')}\n\n"
                        f"▫️ <b>پلتفرم:</b> {html.escape(platform)}\n"
                        f"▫️ <b>تعداد:</b> {item_count} فایل\n"
                        f"▫️ <b>حجم کل:</b> {filesize_mb:.1f} MB"
                    )
                    has_video_in_album = any(fp.suffix.lower() in VIDEO_EXTS for fp in file_paths)
                    album_kb = get_media_post_keyboard(vid_session_id if (has_video_in_album or is_video_link) else None)

                    chunks = [file_paths[i:i + 10] for i in range(0, min(len(file_paths), 20), 10)]
                    open_files = []
                    first_album_msg_id = None
                    try:
                        for chunk_idx, chunk_paths in enumerate(chunks):
                            media = []
                            chunk_open = []
                            for idx, fp in enumerate(chunk_paths):
                                fh = open(fp, "rb")
                                chunk_open.append(fh)
                                open_files.append(fh)
                                if chunk_idx == 0 and idx == 0:
                                    item_caption = caption
                                elif chunk_idx > 0 and idx == 0:
                                    start_num = chunk_idx * 10 + 1
                                    end_num = start_num + len(chunk_paths) - 1
                                    item_caption = (
                                        f"<blockquote>{ui_icon('photo')} ادامه تصاویر ({start_num} تا {end_num} از {min(item_count, 20)})</blockquote>\n"
                                        f"{format_bot_signature(context)}"
                                    )
                                else:
                                    item_caption = None
                                if fp.suffix.lower() in VIDEO_EXTS:
                                    media.append(InputMediaVideo(media=fh, caption=item_caption, parse_mode=ParseMode.HTML))
                                else:
                                    media.append(InputMediaPhoto(media=fh, caption=item_caption, parse_mode=ParseMode.HTML))

                            reply_p = ReplyParameters(message_id=first_album_msg_id) if (chunk_idx > 0 and first_album_msg_id) else None
                            try:
                                sent_grp = await context.bot.send_media_group(
                                    chat_id=chat_id,
                                    media=media,
                                    reply_parameters=reply_p,
                                    read_timeout=300,
                                    write_timeout=300,
                                )
                                if chunk_idx == 0 and sent_grp:
                                    first_album_msg_id = sent_grp[0].message_id
                            except Exception as e:
                                err_str = str(e).lower()
                                if "parse entities" in err_str:
                                    plain_caption = f"📸 {title[:100]}\n\n▫️ پلتفرم: {platform}\n▫️ تعداد: {item_count} فایل\n▫️ حجم کل: {filesize_mb:.1f} MB"
                                    for item in media:
                                        item.parse_mode = None
                                        if item.caption:
                                            item.caption = plain_caption
                                        if hasattr(item.media, "seek"):
                                            item.media.seek(0)
                                    await context.bot.send_media_group(
                                        chat_id=chat_id,
                                        media=media,
                                        read_timeout=300,
                                        write_timeout=300,
                                    )
                                elif "image_process_failed" in err_str or "failed to send message" in err_str or "too large" in err_str or "request entity too large" in err_str:
                                    logger.warning("send_media_group failed with %s; retrying album chunk with compact caption...", e)
                                    compact_caption = (
                                        f"{format_media_caption_title(title, '📸', max_len=600)}\n\n"
                                        f"▫️ <b>پلتفرم:</b> {html.escape(platform)}\n"
                                        f"▫️ <b>تعداد:</b> {item_count} فایل"
                                    )
                                    retry_media = []
                                    retry_files = []
                                    try:
                                        for idx, fp in enumerate(chunk_paths):
                                            fh = open(fp, "rb")
                                            retry_files.append(fh)
                                            c_cap = compact_caption if (chunk_idx == 0 and idx == 0) else None
                                            if fp.suffix.lower() in VIDEO_EXTS:
                                                retry_media.append(InputMediaVideo(media=fh, caption=c_cap, parse_mode=ParseMode.HTML))
                                            else:
                                                retry_media.append(InputMediaPhoto(media=fh, caption=c_cap, parse_mode=ParseMode.HTML))
                                        await context.bot.send_media_group(
                                            chat_id=chat_id,
                                            media=retry_media,
                                            read_timeout=300,
                                            write_timeout=300,
                                        )
                                    finally:
                                        for rfh in retry_files:
                                            rfh.close()
                                else:
                                    raise

                        if album_kb:
                            try:
                                await context.bot.send_message(
                                    chat_id=chat_id,
                                    text=(
                                        f"✨ <b>دانلود تکمیل شد!</b>\n\n"
                                        f"{format_media_caption_title(title, '📸')}\n"
                                        f"▫️ <b>پلتفرم:</b> {html.escape(platform)} ({item_count} فایل)\n"
                                        f"▫️ <b>حجم کل:</b> {filesize_mb:.1f} MB"
                                    ),
                                    reply_markup=album_kb,
                                    parse_mode=ParseMode.HTML,
                                )
                            except Exception:
                                pass

                        analytics.track_download(chat_id, platform, "album")
                    finally:
                        for fh in open_files:
                            fh.close()

                # 3. Document / Comic / ZIP Archive delivery
                elif media_type == "document":
                    await context.bot.send_chat_action(chat_id=chat_id, action=ChatAction.UPLOAD_DOCUMENT)
                    file_path = result["file_path"]
                    doc_icon = "📚" if platform == "GetComics" else "📦"
                    caption = (
                        f"{format_media_caption_title(title, doc_icon)}\n\n"
                        f"▫️ <b>پلتفرم:</b> {html.escape(platform)}\n"
                        f"▫️ <b>حجم:</b> {filesize_mb:.1f} MB"
                    )
                    file_ext = Path(file_path).suffix.lower()
                    is_media_file = file_ext in VIDEO_EXTS or file_ext in (".mp3", ".m4a", ".wav", ".flac", ".ogg", ".opus", ".aac")
                    doc_keyboard = get_media_post_keyboard(vid_session_id if (is_video_link or is_media_file) else None)
                    doc_thumb = result.get("thumb_file")
                    doc_thumb_fh = open(doc_thumb, "rb") if (doc_thumb and Path(doc_thumb).exists()) else None

                    try:
                        doc_sent_mtproto = False
                        if not config.LOCAL_BOT_API_URL and is_mtproto_enabled() and filesize_mb > MTPROTO_THRESHOLD_MB:
                            doc_sent_mtproto = await mtproto_upload_file(
                                chat_id=chat_id,
                                file_path=Path(file_path),
                                caption=caption,
                                media_kind="document",
                                thumb_path=Path(doc_thumb) if doc_thumb else None,
                                title=title,
                                vid_session_id=vid_session_id if (is_video_link or is_media_file) else None,
                                status_msg=status_msg,
                                chat_username=chat_username,
                            )
                        if not doc_sent_mtproto:
                            with open(file_path, "rb") as f:
                                try:
                                    await context.bot.send_document(
                                        chat_id=chat_id,
                                        document=f,
                                        thumbnail=doc_thumb_fh,
                                        caption=caption,
                                        parse_mode=ParseMode.HTML,
                                        reply_markup=doc_keyboard,
                                        read_timeout=600,
                                        write_timeout=600,
                                    )
                                except Exception as e:
                                    if "parse entities" in str(e).lower():
                                        f.seek(0)
                                        if doc_thumb_fh and hasattr(doc_thumb_fh, "seek"):
                                            doc_thumb_fh.seek(0)
                                        plain_caption = f"{doc_icon} {title[:100]}\n\n▫️ پلتفرم: {platform}\n▫️ حجم: {filesize_mb:.1f} MB"
                                        await context.bot.send_document(
                                            chat_id=chat_id,
                                            document=f,
                                            thumbnail=doc_thumb_fh,
                                            caption=plain_caption,
                                            reply_markup=doc_keyboard,
                                            read_timeout=600,
                                            write_timeout=600,
                                        )
                                    else:
                                        raise
                    finally:
                        if doc_thumb_fh:
                            doc_thumb_fh.close()
                    analytics.track_download(chat_id, platform, "document")

                # 3.5. GetComics Multi-Volume / Multi-Part Interactive Picker
                elif media_type == "getcomics_picker":
                    gc_id = uuid.uuid4().hex[:8]
                    getcomics_sessions[gc_id] = {
                        "title": title,
                        "meta_summary": result.get("meta_summary", ""),
                        "source_url": result.get("source_url") or target_url,
                        "cover_url": result.get("cover_url"),
                        "items": result.get("items") or [],
                        "owner_id": owner_id or chat_id,
                        "chat_id": chat_id,
                        "time": time.time(),
                    }
                    cleanup_expired_sessions()
                    gc_text, gc_kb = build_getcomics_picker_page(gc_id, page=0)
                    cov_p = result.get("file_path")
                    if cov_p and Path(cov_p).exists():
                        await context.bot.send_chat_action(chat_id=chat_id, action=ChatAction.UPLOAD_PHOTO)
                        with open(cov_p, "rb") as cf:
                            await context.bot.send_photo(
                                chat_id=chat_id,
                                photo=cf,
                                caption=gc_text[:1020],
                                parse_mode=ParseMode.HTML,
                                reply_markup=gc_kb,
                                read_timeout=120,
                                write_timeout=120,
                            )
                    else:
                        await context.bot.send_message(
                            chat_id=chat_id,
                            text=gc_text[:4090],
                            parse_mode=ParseMode.HTML,
                            reply_markup=gc_kb,
                            disable_web_page_preview=True,
                        )
                    analytics.track_download(chat_id, "GetComics", "document")

                # 3.6. GetComics Direct Links Fallback (when file exceeds upload cap or external-only servers)
                elif media_type == "getcomics_links":
                    meta_sum = result.get("meta_summary", "")
                    ext_links = result.get("external_links") or []
                    src_u = result.get("source_url") or target_url
                    gc_cap = f"📚 <b>{html.escape(title[:160])}</b>"
                    if meta_sum:
                        gc_cap += f"\n{html.escape(meta_sum)}"
                    gc_cap += "\n\n👇 لینک‌های دانلود مستقیم:"
                    l_rows = []
                    for l_itm in ext_links[:8]:
                        l_u = l_itm.get("url") or ""
                        if l_u.startswith("http"):
                            l_rows.append([InlineKeyboardButton(f"⬇️ {(l_itm.get('label') or 'Download')[:42]}", url=l_u)])
                    if src_u and src_u.startswith("http"):
                        l_rows.append([InlineKeyboardButton("🌐 صفحه GetComics", url=src_u)])
                    l_kb = InlineKeyboardMarkup(l_rows) if l_rows else None
                    cov_p = result.get("file_path")
                    if cov_p and Path(cov_p).exists():
                        with open(cov_p, "rb") as cf:
                            await context.bot.send_photo(
                                chat_id=chat_id,
                                photo=cf,
                                caption=gc_cap[:1020],
                                parse_mode=ParseMode.HTML,
                                reply_markup=l_kb,
                                read_timeout=120,
                                write_timeout=120,
                            )
                    else:
                        await context.bot.send_message(
                            chat_id=chat_id,
                            text=gc_cap[:4090],
                            parse_mode=ParseMode.HTML,
                            reply_markup=l_kb,
                            disable_web_page_preview=True,
                        )
                    analytics.track_download(chat_id, "GetComics", "document")

                # 4. Article / Webpage preview card
                elif media_type == "article":
                    file_path = result.get("file_path")
                    desc = result.get("description", "")
                    source_url = result.get("source_url") or target_url

                    full_art_text = f"{title}\n\n{desc}" if desc else title
                    caption = format_media_caption_title(full_art_text, "📰")
                    caption += f"\n\n▫️ <b>منبع:</b> {html.escape(platform)}"

                    article_keyboard = None
                    article_buttons = []
                    if source_url and source_url.startswith("http"):
                        article_buttons.append([InlineKeyboardButton("📖 مشاهده مقاله کامل", url=source_url)])
                    if article_buttons:
                        article_keyboard = InlineKeyboardMarkup(article_buttons)

                    if file_path and Path(file_path).exists():
                        await context.bot.send_chat_action(chat_id=chat_id, action=ChatAction.UPLOAD_PHOTO)
                        with open(file_path, "rb") as f:
                            try:
                                await context.bot.send_photo(
                                    chat_id=chat_id,
                                    photo=f,
                                    caption=caption,
                                    parse_mode=ParseMode.HTML,
                                    reply_markup=article_keyboard,
                                    read_timeout=120,
                                    write_timeout=120,
                                )
                            except Exception as e:
                                if "parse entities" in str(e).lower():
                                    f.seek(0)
                                    plain_caption = f"📰 {title[:120]}\n\n{desc[:300]}\n\n▫️ منبع: {platform}"
                                    await context.bot.send_photo(
                                        chat_id=chat_id,
                                        photo=f,
                                        caption=plain_caption,
                                        reply_markup=article_keyboard,
                                        read_timeout=120,
                                        write_timeout=120,
                                    )
                                else:
                                    raise
                    else:
                        await context.bot.send_chat_action(chat_id=chat_id, action=ChatAction.TYPING)
                        await context.bot.send_message(
                            chat_id=chat_id,
                            text=caption,
                            parse_mode=ParseMode.HTML,
                            reply_markup=article_keyboard,
                            disable_web_page_preview=False,
                        )
                    analytics.track_download(chat_id, platform, "article")

                # 4.2. Rich X (Twitter) Delivery (Video, GIF, Photo, Album up to 20, Text-only, Quote & Reply)
                elif media_type == "twitter_post":
                    bot_sig = format_bot_signature(context)
                    author_name = result.get("author_name") or result.get("uploader") or "X User"
                    author_handle = result.get("author_handle") or ""
                    tweet_text = (result.get("tweet_text") or "").strip()
                    tweet_url = result.get("tweet_url") or target_url
                    main_media = result.get("main_media") or []
                    quote_info = result.get("quote")
                    parent_info = result.get("parent")
                    video_variants = result.get("video_variants") or []

                    # Store variants in session for "Download with different quality" button
                    url_sessions[vid_session_id]["video_variants"] = video_variants
                    url_sessions[vid_session_id]["owner_id"] = owner_id or chat_id

                    def _tw_author_line(name: str, handle: str, icon_key: str = "user") -> str:
                        ic = ui_icon(icon_key)
                        safe_n = html.escape(name or "X User")
                        if handle:
                            safe_h = html.escape(handle)
                            return f'{ic} <b>{safe_n}</b> (<a href="https://x.com/{safe_h}">@{safe_h}</a>)'
                        return f"{ic} <b>{safe_n}</b>"

                    def _tw_quote_block(q_text: str, q_name: str, q_handle: str, max_len: int = 550) -> str:
                        clean_q = (q_text or "").strip()
                        if len(clean_q) > max_len:
                            clean_q = clean_q[: max_len - 3].rstrip() + "..."
                        body = html.escape(clean_q) if clean_q else "<i>(بدون متن)</i>"
                        q_auth_line = _tw_author_line(q_name, q_handle, icon_key="user")
                        tag = "blockquote expandable" if (len(clean_q) > 220 or clean_q.count("\n") >= 4) else "blockquote"
                        return f"<{tag}>{body}\n\n{q_auth_line}</{tag.split()[0]}>"

                    def _build_tw_keyboard(has_video: bool) -> Optional[InlineKeyboardMarkup]:
                        rows = []
                        if has_video:
                            vid_row = []
                            if len(video_variants) >= 2:
                                vid_row.append(InlineKeyboardButton("🎬 کیفیت دیگر (HD)", callback_data=f"twq:{vid_session_id}"))
                            vid_row.append(InlineKeyboardButton("🎵 استخراج MP3", callback_data=f"dl:aud:{vid_session_id}"))
                            rows.append(vid_row)
                        return InlineKeyboardMarkup(rows) if rows else None

                    async def _send_tw_unit(
                        caption_html: str,
                        media_items: List[Dict[str, Any]],
                        caption_above: bool = False,
                        reply_to_id: Optional[int] = None,
                        kb: Optional[InlineKeyboardMarkup] = None,
                    ) -> Optional[int]:
                        """Send one Twitter unit (text-only, single photo, single video/gif, or up to 20-photo album)."""
                        r_param = ReplyParameters(message_id=reply_to_id) if reply_to_id else None
                        safe_cap = caption_html[:1020] if caption_html else ""

                        # A. Text-only unit
                        if not media_items:
                            await context.bot.send_chat_action(chat_id=chat_id, action=ChatAction.TYPING)
                            try:
                                m_obj = await context.bot.send_message(
                                    chat_id=chat_id,
                                    text=caption_html[:4090],
                                    parse_mode=ParseMode.HTML,
                                    reply_markup=kb,
                                    reply_parameters=r_param,
                                    disable_web_page_preview=True,
                                )
                                return m_obj.message_id
                            except Exception as e:
                                if "custom_emoji" in str(e).lower() or "parse" in str(e).lower():
                                    m_obj = await context.bot.send_message(
                                        chat_id=chat_id,
                                        text=strip_tg_emojis(caption_html)[:4090],
                                        parse_mode=ParseMode.HTML,
                                        reply_markup=kb,
                                        reply_parameters=r_param,
                                        disable_web_page_preview=True,
                                    )
                                    return m_obj.message_id
                                raise

                        # B. Single Media item (photo, gif animation, or video)
                        if len(media_items) == 1:
                            itm = media_items[0]
                            fp = Path(itm["file"])
                            itype = itm.get("type", "photo")
                            if itype == "gif":
                                await context.bot.send_chat_action(chat_id=chat_id, action=ChatAction.UPLOAD_VIDEO)
                                thumb_p = itm.get("thumb_file")
                                thumb_fh = open(thumb_p, "rb") if (thumb_p and Path(thumb_p).exists()) else None
                                v_mb = fp.stat().st_size / (1024 * 1024)
                                try:
                                    if not config.LOCAL_BOT_API_URL and is_mtproto_enabled() and v_mb > MTPROTO_THRESHOLD_MB:
                                        ok_mt = await mtproto_upload_file(
                                            chat_id=chat_id,
                                            file_path=fp,
                                            caption=strip_tg_emojis(safe_cap),
                                            media_kind="gif",
                                            thumb_path=Path(thumb_p) if thumb_p else None,
                                            duration=int(itm.get("duration") or 0),
                                            width=itm.get("width"),
                                            height=itm.get("height"),
                                            title=author_name,
                                            status_msg=status_msg,
                                            chat_username=chat_username,
                                        )
                                        if ok_mt:
                                            return None
                                    with open(fp, "rb") as gf:
                                        try:
                                            sm = await context.bot.send_animation(
                                                chat_id=chat_id,
                                                animation=gf,
                                                thumbnail=thumb_fh,
                                                duration=int(itm.get("duration") or 0) or None,
                                                width=itm.get("width"),
                                                height=itm.get("height"),
                                                caption=safe_cap,
                                                parse_mode=ParseMode.HTML,
                                                show_caption_above_media=caption_above,
                                                reply_markup=kb,
                                                reply_parameters=r_param,
                                                read_timeout=600,
                                                write_timeout=600,
                                            )
                                            return sm.message_id
                                        except Exception as e:
                                            if "custom_emoji" in str(e).lower() or "parse" in str(e).lower():
                                                gf.seek(0)
                                                if thumb_fh:
                                                    thumb_fh.seek(0)
                                                sm = await context.bot.send_animation(
                                                    chat_id=chat_id,
                                                    animation=gf,
                                                    thumbnail=thumb_fh,
                                                    duration=int(itm.get("duration") or 0) or None,
                                                    caption=strip_tg_emojis(safe_cap),
                                                    parse_mode=ParseMode.HTML,
                                                    show_caption_above_media=caption_above,
                                                    reply_markup=kb,
                                                    reply_parameters=r_param,
                                                    read_timeout=600,
                                                    write_timeout=600,
                                                )
                                                return sm.message_id
                                            raise
                                finally:
                                    if thumb_fh:
                                        thumb_fh.close()
                            elif itype == "video":
                                await context.bot.send_chat_action(chat_id=chat_id, action=ChatAction.UPLOAD_VIDEO)
                                split_parts = itm.get("split_parts")
                                if split_parts and len(split_parts) > 1:
                                    first_id = None
                                    for p_i, p_path in enumerate(split_parts):
                                        p_cap = f"{safe_cap}\n<i>(پارت {p_i + 1}/{len(split_parts)})</i>"
                                        with open(p_path, "rb") as pf:
                                            sm = await context.bot.send_video(
                                                chat_id=chat_id,
                                                video=pf,
                                                caption=strip_tg_emojis(p_cap)[:1020],
                                                parse_mode=ParseMode.HTML,
                                                supports_streaming=True,
                                                reply_markup=kb if p_i == len(split_parts) - 1 else None,
                                                reply_parameters=r_param if p_i == 0 else None,
                                                read_timeout=1800,
                                                write_timeout=1800,
                                            )
                                            if first_id is None:
                                                first_id = sm.message_id
                                    return first_id

                                thumb_p = itm.get("thumb_file")
                                thumb_fh = open(thumb_p, "rb") if (thumb_p and Path(thumb_p).exists()) else None
                                v_mb = fp.stat().st_size / (1024 * 1024)
                                try:
                                    if not config.LOCAL_BOT_API_URL and is_mtproto_enabled() and v_mb > MTPROTO_THRESHOLD_MB:
                                        ok_mt = await mtproto_upload_file(
                                            chat_id=chat_id,
                                            file_path=fp,
                                            caption=strip_tg_emojis(safe_cap),
                                            media_kind="video",
                                            thumb_path=Path(thumb_p) if thumb_p else None,
                                            duration=int(itm.get("duration") or 0),
                                            width=itm.get("width"),
                                            height=itm.get("height"),
                                            title=author_name,
                                            vid_session_id=vid_session_id,
                                            status_msg=status_msg,
                                            chat_username=chat_username,
                                        )
                                        if ok_mt:
                                            return None
                                    with open(fp, "rb") as vf:
                                        try:
                                            sm = await context.bot.send_video(
                                                chat_id=chat_id,
                                                video=vf,
                                                thumbnail=thumb_fh,
                                                duration=int(itm.get("duration") or 0) or None,
                                                width=itm.get("width"),
                                                height=itm.get("height"),
                                                caption=safe_cap,
                                                parse_mode=ParseMode.HTML,
                                                supports_streaming=True,
                                                show_caption_above_media=caption_above,
                                                reply_markup=kb,
                                                reply_parameters=r_param,
                                                read_timeout=1800,
                                                write_timeout=1800,
                                            )
                                            if sm and sm.video:
                                                analytics.save_media_cache(f"video:{target_url}", "video", sm.video.file_id, title=title[:120], performer=author_name, duration=int(itm.get("duration") or 0), platform="X (Twitter)")
                                            return sm.message_id
                                        except Exception as e:
                                            if "custom_emoji" in str(e).lower() or "parse" in str(e).lower():
                                                vf.seek(0)
                                                if thumb_fh:
                                                    thumb_fh.seek(0)
                                                sm = await context.bot.send_video(
                                                    chat_id=chat_id,
                                                    video=vf,
                                                    thumbnail=thumb_fh,
                                                    duration=int(itm.get("duration") or 0) or None,
                                                    caption=strip_tg_emojis(safe_cap),
                                                    parse_mode=ParseMode.HTML,
                                                    supports_streaming=True,
                                                    show_caption_above_media=caption_above,
                                                    reply_markup=kb,
                                                    reply_parameters=r_param,
                                                    read_timeout=1800,
                                                    write_timeout=1800,
                                                )
                                                return sm.message_id
                                            raise
                                finally:
                                    if thumb_fh:
                                        thumb_fh.close()
                            else:
                                await context.bot.send_chat_action(chat_id=chat_id, action=ChatAction.UPLOAD_PHOTO)
                                with open(fp, "rb") as pf:
                                    try:
                                        sm = await context.bot.send_photo(
                                            chat_id=chat_id,
                                            photo=pf,
                                            caption=safe_cap,
                                            parse_mode=ParseMode.HTML,
                                            show_caption_above_media=caption_above,
                                            reply_markup=kb,
                                            reply_parameters=r_param,
                                            read_timeout=300,
                                            write_timeout=300,
                                        )
                                        return sm.message_id
                                    except Exception as e:
                                        if "custom_emoji" in str(e).lower() or "parse" in str(e).lower():
                                            pf.seek(0)
                                            sm = await context.bot.send_photo(
                                                chat_id=chat_id,
                                                photo=pf,
                                                caption=strip_tg_emojis(safe_cap),
                                                parse_mode=ParseMode.HTML,
                                                show_caption_above_media=caption_above,
                                                reply_markup=kb,
                                                reply_parameters=r_param,
                                                read_timeout=300,
                                                write_timeout=300,
                                            )
                                            return sm.message_id
                                        raise

                        # C. Multi-item Album (supports up to 20 photos/videos via quoted continuation chunk!)
                        await context.bot.send_chat_action(chat_id=chat_id, action=ChatAction.UPLOAD_PHOTO)
                        capped = media_items[:20]
                        tw_chunks = [capped[i:i + 10] for i in range(0, len(capped), 10)]
                        anchor_msg_id = reply_to_id
                        first_sent_id = None
                        for c_idx, c_items in enumerate(tw_chunks):
                            mg = []
                            handles = []
                            try:
                                for i_idx, itm in enumerate(c_items):
                                    fh = open(itm["file"], "rb")
                                    handles.append(fh)
                                    if c_idx == 0 and i_idx == 0:
                                        c_cap = strip_tg_emojis(safe_cap)
                                    elif c_idx > 0 and i_idx == 0:
                                        s_n = c_idx * 10 + 1
                                        e_n = s_n + len(c_items) - 1
                                        c_cap = f"<blockquote>📸 ادامه تصاویر ({s_n} تا {e_n} از {len(capped)})</blockquote>"
                                    else:
                                        c_cap = None
                                    im_kwargs = {"media": fh, "caption": c_cap, "parse_mode": ParseMode.HTML if c_cap else None}
                                    if caption_above:
                                        im_kwargs["show_caption_above_media"] = True
                                    if itm.get("type") in ("video", "gif"):
                                        try:
                                            mg.append(InputMediaVideo(**im_kwargs))
                                        except TypeError:
                                            im_kwargs.pop("show_caption_above_media", None)
                                            mg.append(InputMediaVideo(**im_kwargs))
                                    else:
                                        try:
                                            mg.append(InputMediaPhoto(**im_kwargs))
                                        except TypeError:
                                            im_kwargs.pop("show_caption_above_media", None)
                                            mg.append(InputMediaPhoto(**im_kwargs))
                                cur_rp = ReplyParameters(message_id=anchor_msg_id) if anchor_msg_id else None
                                sent_grp = await context.bot.send_media_group(
                                    chat_id=chat_id,
                                    media=mg,
                                    reply_parameters=cur_rp,
                                    read_timeout=300,
                                    write_timeout=300,
                                )
                                if sent_grp:
                                    if first_sent_id is None:
                                        first_sent_id = sent_grp[0].message_id
                                    anchor_msg_id = sent_grp[0].message_id
                            finally:
                                for h in handles:
                                    h.close()
                        return first_sent_id

                    # --- Dispatch Twitter Layout ---
                    has_any_vid = any(m.get("type") == "video" for m in main_media) or any(
                        m.get("type") == "video" for m in ((quote_info or {}).get("media") or [])
                    )
                    tw_kb = _build_tw_keyboard(has_any_vid)

                    def _build_og_bot_kb(existing_kb: Optional[InlineKeyboardMarkup]) -> Optional[InlineKeyboardMarkup]:
                        rows = list(existing_kb.inline_keyboard) if existing_kb else []
                        b_uname = getattr(context.bot, "username", None) if context and context.bot else None
                        if b_uname:
                            rows.append([InlineKeyboardButton(f"✈️ @{b_uname}", url=f"https://t.me/{b_uname}")])
                        return InlineKeyboardMarkup(rows) if rows else None

                    async def _send_og_card_message(
                        msg_html: str,
                        card_site: str,
                        card_text: str,
                        card_photos: List[Path],
                        src_url: str,
                        kb: Optional[InlineKeyboardMarkup] = None,
                    ) -> bool:
                        """Send a SINGLE unified Telegram message with a large rich OpenGraph card below the text."""
                        if not PUBLIC_BASE_URL or not card_photos:
                            return False
                        clean_ct = (card_text or "").strip()
                        og_title = clean_ct[:180] if clean_ct else card_site
                        og_desc = clean_ct[180:480] if len(clean_ct) > 180 else ""
                        card_url = await asyncio.to_thread(
                            create_twitter_preview_card,
                            card_site,
                            og_title,
                            og_desc,
                            card_photos,
                            src_url,
                        )
                        if not card_url:
                            return False
                        lp_opts = LinkPreviewOptions(
                            is_disabled=False,
                            url=card_url,
                            prefer_large_media=True,
                            show_above_text=False,
                        )
                        final_kb = _build_og_bot_kb(kb)
                        await context.bot.send_chat_action(chat_id=chat_id, action=ChatAction.TYPING)
                        try:
                            await context.bot.send_message(
                                chat_id=chat_id,
                                text=msg_html[:4090],
                                parse_mode=ParseMode.HTML,
                                link_preview_options=lp_opts,
                                reply_markup=final_kb,
                            )
                            return True
                        except Exception as og_e:
                            if "custom_emoji" in str(og_e).lower() or "parse" in str(og_e).lower():
                                await context.bot.send_message(
                                    chat_id=chat_id,
                                    text=strip_tg_emojis(msg_html)[:4090],
                                    parse_mode=ParseMode.HTML,
                                    link_preview_options=lp_opts,
                                    reply_markup=final_kb,
                                )
                                return True
                            logger.warning("OpenGraph card send failed (%s); falling back to native media.", og_e)
                            return False

                    async def _send_og_video_card_message(
                        msg_html: str,
                        card_site: str,
                        card_text: str,
                        video_item: Dict[str, Any],
                        src_url: str,
                        kb: Optional[InlineKeyboardMarkup] = None,
                    ) -> bool:
                        """Send a SINGLE unified Telegram message with an inline playable Video/GIF OpenGraph card."""
                        if not PUBLIC_BASE_URL or not video_item:
                            return False
                        v_fp = Path(video_item["file"]) if video_item.get("file") else None
                        if v_fp and v_fp.exists():
                            v_mb = v_fp.stat().st_size / (1024 * 1024)
                            if v_mb > OG_VIDEO_MAX_MB:
                                return False
                        clean_ct = (card_text or "").strip()
                        og_title = clean_ct[:180] if clean_ct else card_site
                        og_desc = clean_ct[180:480] if len(clean_ct) > 180 else ""
                        card_url = await asyncio.to_thread(
                            create_twitter_video_preview_card,
                            card_site,
                            og_title,
                            og_desc,
                            video_item,
                            src_url,
                        )
                        if not card_url:
                            return False
                        lp_opts = LinkPreviewOptions(
                            is_disabled=False,
                            url=card_url,
                            prefer_large_media=True,
                            show_above_text=False,
                        )
                        final_kb = _build_og_bot_kb(kb)
                        await context.bot.send_chat_action(chat_id=chat_id, action=ChatAction.TYPING)
                        try:
                            await context.bot.send_message(
                                chat_id=chat_id,
                                text=msg_html[:4090],
                                parse_mode=ParseMode.HTML,
                                link_preview_options=lp_opts,
                                reply_markup=final_kb,
                            )
                            return True
                        except Exception as og_e:
                            if "custom_emoji" in str(og_e).lower() or "parse" in str(og_e).lower():
                                await context.bot.send_message(
                                    chat_id=chat_id,
                                    text=strip_tg_emojis(msg_html)[:4090],
                                    parse_mode=ParseMode.HTML,
                                    link_preview_options=lp_opts,
                                    reply_markup=final_kb,
                                )
                                return True
                            logger.warning("OpenGraph video card send failed (%s); falling back to native video.", og_e)
                            return False

                    def _tw_media_key(itm: Dict[str, Any]) -> str:
                        fp = itm.get("file")
                        fsize = Path(fp).stat().st_size if (fp and Path(fp).exists()) else 0
                        return str(
                            itm.get("direct_url")
                            or itm.get("thumbnail")
                            or (f"{itm.get('type')}:{fsize}" if fsize else str(fp))
                        )

                    def _dedupe_media_pair(primary: List[Dict[str, Any]], secondary: List[Dict[str, Any]]):
                        """Remove any duplicate media items copied between main and quoted/parent tweets."""
                        sec_keys = {_tw_media_key(x) for x in (secondary or [])}
                        clean_primary = [x for x in (primary or []) if _tw_media_key(x) not in sec_keys]
                        return clean_primary, list(secondary or [])

                    center_pad = "\u2800" * 10

                    # Layout 1: Reply-Tweet (no bot signature)
                    if parent_info:
                        p_header = _tw_author_line(parent_info["author_name"], parent_info["author_handle"], "user")
                        p_body = html.escape(parent_info["text"][:300]) if parent_info.get("text") else ""
                        p_media_raw = parent_info.get("media") or []
                        clean_main_media, clean_p_media = _dedupe_media_pair(main_media, p_media_raw)
                        arrow_sep = f"{center_pad}{ui_icon('arrow')}"
                        reply_quote = _tw_quote_block(tweet_text, author_name, author_handle, max_len=340)

                        if clean_p_media and clean_main_media:
                            p_cap = f"{p_header}\n\n{p_body}" if p_body else p_header
                            p_msg_id = await _send_tw_unit(p_cap, clean_p_media, caption_above=True)
                            r_header = _tw_author_line(author_name, author_handle, "user")
                            r_body = html.escape(tweet_text[:500]) if tweet_text else ""
                            r_cap = f"{r_header}\n\n{r_body}" if r_body else r_header
                            await _send_tw_unit(
                                r_cap,
                                clean_main_media,
                                caption_above=True,
                                reply_to_id=p_msg_id,
                                kb=tw_kb,
                            )
                        else:
                            single_media = clean_main_media or clean_p_media
                            parts_txt = [p_header]
                            if p_body:
                                parts_txt.append(p_body)
                            parts_txt.append(arrow_sep)
                            parts_txt.append(reply_quote)
                            # If parent has media & reply is text -> media on top (caption_above=False); else caption_above=True
                            cap_above = bool(clean_main_media)
                            await _send_tw_unit("\n\n".join(parts_txt), single_media, caption_above=cap_above, kb=tw_kb)

                    # Layout 2: Quote-Tweet (Original tweet ALWAYS first -> centered 🔁 -> Quoting tweet second; no bot signature)
                    elif quote_info:
                        q_media_raw = quote_info.get("media") or []
                        clean_main_media, clean_q_media = _dedupe_media_pair(main_media, q_media_raw)
                        top_header = _tw_author_line(author_name, author_handle, "user")
                        top_body = html.escape(tweet_text[:300]) if tweet_text else ""
                        main_block = f"{top_header}\n\n{top_body}" if top_body else top_header
                        quoted_block = _tw_quote_block(
                            quote_info.get("text", ""),
                            quote_info.get("author_name", "X User"),
                            quote_info.get("author_handle", ""),
                            max_len=340,
                        )
                        retweet_sep = f"{center_pad}🔁"

                        if clean_main_media and clean_q_media:
                            # Both have distinct media -> 2 reply-linked messages so each media stays with its own tweet
                            q_msg_id = await _send_tw_unit(quoted_block, clean_q_media, caption_above=True)
                            await _send_tw_unit(
                                main_block,
                                clean_main_media,
                                caption_above=True,
                                reply_to_id=q_msg_id,
                                kb=tw_kb,
                            )
                        elif clean_main_media:
                            # Original tweet is text-only (TOP) -> centered 🔁 -> Quoting tweet (BOTTOM) right above its media
                            parts_txt = [quoted_block, retweet_sep, main_block]
                            await _send_tw_unit("\n\n".join(parts_txt), clean_main_media, caption_above=True, kb=tw_kb)
                        elif clean_q_media:
                            # Original tweet has photo/video (standard Telegram media on TOP) -> Original text -> centered 🔁 -> Quoting tweet
                            parts_txt = [quoted_block, retweet_sep, main_block]
                            await _send_tw_unit("\n\n".join(parts_txt), clean_q_media, caption_above=False, kb=tw_kb)
                        else:
                            # Both text-only
                            parts_txt = [quoted_block, retweet_sep, main_block]
                            await _send_tw_unit("\n\n".join(parts_txt), [], caption_above=False, kb=tw_kb)

                    # Layout 3: Standard Tweet (Video / GIF / Photo / Album / Text-only — no bot signature)
                    else:
                        if main_media:
                            icon_k = "x" if (len(main_media) == 1 and main_media[0].get("type") in ("video", "gif")) else "user"
                            body_esc = html.escape(tweet_text[:700]) if tweet_text else ""
                            auth_line = _tw_author_line(author_name, author_handle, icon_k)
                            cap_parts = [p for p in (body_esc, auth_line) if p]
                            full_cap = "\n\n".join(cap_parts)
                            await _send_tw_unit(full_cap, main_media, caption_above=False, kb=tw_kb)
                        else:
                            auth_line = _tw_author_line(author_name, author_handle, "user")
                            body_esc = html.escape(tweet_text[:800]) if tweet_text else ""
                            cap_parts = [auth_line]
                            if body_esc:
                                cap_parts.append(body_esc)
                            full_cap = "\n\n".join(cap_parts)
                            await _send_tw_unit(full_cap, [], caption_above=False, kb=tw_kb)

                    analytics.track_download(chat_id, "X (Twitter)", "video" if has_any_vid else ("photo" if main_media else "article"))

                # 4.5. Audio file delivery (when returned via download_media)
                elif media_type == "audio":
                    await context.bot.send_chat_action(chat_id=chat_id, action=ChatAction.UPLOAD_VOICE)
                    file_path = result["file_path"]
                    thumb_file = result.get("thumb_file")
                    uploader = result.get("uploader", "")
                    album = result.get("album", "")
                    year = result.get("year", "")

                    thumb_handle = None
                    if thumb_file and Path(thumb_file).exists():
                        try:
                            thumb_handle = open(thumb_file, "rb")
                        except Exception:
                            thumb_handle = None

                    dur_formatted = format_duration(duration)
                    artist_line = f"\n▫️ <b>خواننده:</b> {html.escape(uploader)}" if (uploader and uploader != "Unknown") else ""
                    album_line = f"\n▫️ <b>آلبوم:</b> {html.escape(album)}" if album else ""
                    year_line = f" ({html.escape(year)})" if year else ""
                    dur_line = f"\n▫️ <b>مدت زمان:</b> {dur_formatted}" if dur_formatted else ""
                    caption = (
                        f"{format_media_caption_title(title, '🎵')}\n\n"
                        f"▫️ <b>پلتفرم:</b> {html.escape(platform)}{artist_line}{album_line}{year_line}\n"
                        f"▫️ <b>فرمت:</b> MP3 (192 kbps)\n"
                        f"▫️ <b>حجم:</b> {filesize_mb:.1f} MB{dur_line}"
                    )
                    try:
                        aud_sent_mtproto = False
                        if not config.LOCAL_BOT_API_URL and is_mtproto_enabled() and filesize_mb > MTPROTO_THRESHOLD_MB:
                            aud_sent_mtproto = await mtproto_upload_file(
                                chat_id=chat_id,
                                file_path=Path(file_path),
                                caption=caption,
                                media_kind="audio",
                                thumb_path=Path(thumb_file) if thumb_file else None,
                                duration=int(duration or 0),
                                title=title,
                                performer=uploader or platform,
                                status_msg=status_msg,
                                chat_username=chat_username,
                            )
                        if not aud_sent_mtproto:
                            with open(file_path, "rb") as f:
                                await context.bot.send_audio(
                                    chat_id=chat_id,
                                    audio=f,
                                    thumbnail=thumb_handle,
                                    title=title,
                                    performer=uploader or platform,
                                    duration=int(duration) if duration else None,
                                    caption=caption,
                                    parse_mode=ParseMode.HTML,
                                    read_timeout=300,
                                    write_timeout=300,
                                )
                    finally:
                        if thumb_handle:
                            thumb_handle.close()
                    analytics.track_download(chat_id, platform, "audio")

                # 5. Single Video delivery
                else:
                    await context.bot.send_chat_action(chat_id=chat_id, action=ChatAction.UPLOAD_VIDEO)
                    file_path = result["file_path"]
                    thumb_file = result.get("thumb_file")
                    width = result.get("width")
                    height = result.get("height")
                    is_comp = result.get("is_compressed", False)
                    is_split = result.get("is_split", False)
                    file_paths = result.get("file_paths", [file_path])

                    dur_formatted = format_duration(duration)
                    dur_line = f"\n▫️ <b>مدت زمان:</b> {dur_formatted}" if dur_formatted else ""
                    plain_dur_line = f"\n▫️ مدت زمان: {dur_formatted}" if dur_formatted else ""
                    res_line = f"\n▫️ <b>کیفیت:</b> {resolution}p" if (resolution and resolution > 0) else ""
                    comp_str = "\n\n⚡ <i>فشرده‌سازی‌شده برای ارسال در تلگرام</i>" if is_comp else ""

                    post_keyboard = get_media_post_keyboard(vid_session_id)

                    thumb_handle = None
                    if thumb_file and Path(thumb_file).exists():
                        try:
                            thumb_handle = open(thumb_file, "rb")
                        except Exception:
                            thumb_handle = None

                    try:
                        upload_desc = f" ({len(file_paths)} پارت)" if (is_split and len(file_paths) > 1) else ""
                        await status_msg.edit_text(
                            f"🚀 <b>در حال آپلود در تلگرام{upload_desc}...</b>\n\n"
                            f"▫️ <b>فایل:</b> {html.escape(title[:60])}\n"
                            f"▫️ <b>حجم:</b> {filesize_mb:.1f} MB",
                            parse_mode=ParseMode.HTML,
                        )
                    except Exception:
                        pass

                    try:
                        if is_split and len(file_paths) > 1:
                            total_parts = len(file_paths)
                            for part_idx, part_path in enumerate(file_paths):
                                part_size_mb = part_path.stat().st_size / (1024 * 1024)
                                part_caption = (
                                    f"{format_media_caption_title(title, '🎬', max_len=650)} (پارت {part_idx + 1}/{total_parts})\n\n"
                                    f"▫️ <b>پلتفرم:</b> {html.escape(platform)}{res_line}\n"
                                    f"▫️ <b>حجم پارت:</b> {part_size_mb:.1f} MB (کل: {filesize_mb:.1f} MB)\n\n"
                                    f"✂️ <i>تقسیم خودکار زیر ۵۰ مگابایت بدون افت کیفیت</i>"
                                )
                                with open(part_path, "rb") as pf:
                                    try:
                                        await context.bot.send_video(
                                            chat_id=chat_id,
                                            video=pf,
                                            thumbnail=thumb_handle,
                                            caption=part_caption,
                                            parse_mode=ParseMode.HTML,
                                            supports_streaming=True,
                                            reply_markup=post_keyboard,
                                            read_timeout=1800,
                                            write_timeout=1800,
                                        )
                                    except Exception as e:
                                        err_str = str(e).lower()
                                        if "parse entities" in err_str:
                                            pf.seek(0)
                                            plain_part_caption = (
                                                f"🎬 {title[:85]} (پارت {part_idx + 1}/{total_parts})\n\n"
                                                f"▫️ پلتفرم: {platform}\n"
                                                f"▫️ حجم پارت: {part_size_mb:.1f} MB (کل: {filesize_mb:.1f} MB)"
                                            )
                                            await context.bot.send_video(
                                                chat_id=chat_id,
                                                video=pf,
                                                thumbnail=thumb_handle,
                                                caption=plain_part_caption,
                                                supports_streaming=True,
                                                reply_markup=post_keyboard,
                                                read_timeout=1800,
                                                write_timeout=1800,
                                            )
                                        elif any(x in err_str for x in ("entity too large", "too large", "413")):
                                            logger.warning("Split part %d rejected with %s; performing emergency sub-split...", part_idx + 1, e)
                                            sub_parts = downloader._split_video_into_parts(
                                                part_path,
                                                part_path.parent,
                                                target_part_size_mb=25.0,
                                            )
                                            if len(sub_parts) > 1:
                                                for sub_idx, sub_path in enumerate(sub_parts):
                                                    sub_caption = f"{part_caption} ({sub_idx + 1}/{len(sub_parts)})"
                                                    with open(sub_path, "rb") as sub_f:
                                                        await context.bot.send_video(
                                                            chat_id=chat_id,
                                                            video=sub_f,
                                                            thumbnail=thumb_handle,
                                                            caption=sub_caption,
                                                            parse_mode=ParseMode.HTML,
                                                            supports_streaming=True,
                                                            read_timeout=1800,
                                                            write_timeout=1800,
                                                        )
                                            else:
                                                pf.seek(0)
                                                await context.bot.send_document(
                                                    chat_id=chat_id,
                                                    document=pf,
                                                    caption=part_caption,
                                                    parse_mode=ParseMode.HTML,
                                                    read_timeout=1800,
                                                    write_timeout=1800,
                                                )
                                        elif "image_process_failed" in err_str or "video" in err_str:
                                            pf.seek(0)
                                            await context.bot.send_document(
                                                chat_id=chat_id,
                                                document=pf,
                                                caption=part_caption,
                                                parse_mode=ParseMode.HTML,
                                                reply_markup=post_keyboard,
                                                read_timeout=1800,
                                                write_timeout=1800,
                                            )
                                        else:
                                            raise
                                    if thumb_handle and hasattr(thumb_handle, "seek"):
                                        thumb_handle.seek(0)
                        else:
                            caption = (
                                f"{format_media_caption_title(title, '🎬')}\n\n"
                                f"▫️ <b>پلتفرم:</b> {html.escape(platform)}{res_line}\n"
                                f"▫️ <b>حجم:</b> {filesize_mb:.1f} MB{dur_line}{comp_str}"
                            )

                            vid_sent_mtproto = False
                            if not config.LOCAL_BOT_API_URL and is_mtproto_enabled() and filesize_mb > MTPROTO_THRESHOLD_MB:
                                vid_sent_mtproto = await mtproto_upload_file(
                                    chat_id=chat_id,
                                    file_path=Path(file_path),
                                    caption=caption,
                                    media_kind="video",
                                    thumb_path=Path(thumb_file) if thumb_file else None,
                                    duration=int(duration or 0),
                                    width=width,
                                    height=height,
                                    title=title,
                                    vid_session_id=vid_session_id,
                                    status_msg=status_msg,
                                    chat_username=chat_username,
                                )

                            if not vid_sent_mtproto:
                              with open(file_path, "rb") as f:
                                try:
                                    sent_vid_msg = await context.bot.send_video(
                                        chat_id=chat_id,
                                        video=f,
                                        thumbnail=thumb_handle,
                                        duration=int(duration) if duration else None,
                                        width=width,
                                        height=height,
                                        caption=caption,
                                        parse_mode=ParseMode.HTML,
                                        supports_streaming=True,
                                        reply_markup=post_keyboard,
                                        read_timeout=1800,
                                        write_timeout=1800,
                                    )
                                    if sent_vid_msg and sent_vid_msg.video:
                                        v_cache_key = f"video:{target_url}:{resolution or 'best'}"
                                        analytics.save_media_cache(
                                            v_cache_key,
                                            "video",
                                            sent_vid_msg.video.file_id,
                                            title=title,
                                            performer=platform,
                                            duration=int(duration or 0),
                                            platform=platform,
                                        )
                                        analytics.save_media_cache(
                                            f"video:{target_url}",
                                            "video",
                                            sent_vid_msg.video.file_id,
                                            title=title,
                                            performer=platform,
                                            duration=int(duration or 0),
                                            platform=platform,
                                        )
                                except Exception as e:
                                    err_str = str(e).lower()
                                    if "parse entities" in err_str:
                                        f.seek(0)
                                        if thumb_handle and hasattr(thumb_handle, "seek"):
                                            thumb_handle.seek(0)
                                        plain_caption = (
                                            f"🎬 {title[:100]}\n\n"
                                            f"▫️ پلتفرم: {platform}\n"
                                            f"▫️ حجم: {filesize_mb:.1f} MB{plain_dur_line}"
                                        )
                                        await context.bot.send_video(
                                            chat_id=chat_id,
                                            video=f,
                                            thumbnail=thumb_handle,
                                            duration=int(duration) if duration else None,
                                            width=width,
                                            height=height,
                                            caption=plain_caption,
                                            supports_streaming=True,
                                            reply_markup=post_keyboard,
                                            read_timeout=1800,
                                            write_timeout=1800,
                                        )
                                    elif any(x in err_str for x in ("entity too large", "too large", "413")):
                                        logger.warning("Video rejected with %s; performing automatic emergency split...", e)
                                        split_dir = Path(dir_path) if dir_path else Path(file_path).parent
                                        split_parts = downloader._split_video_into_parts(
                                            Path(file_path),
                                            split_dir,
                                            target_part_size_mb=44.0,
                                            duration=duration,
                                        )
                                        if len(split_parts) > 1:
                                            total_parts = len(split_parts)
                                            for part_idx, part_path in enumerate(split_parts):
                                                part_size_mb = part_path.stat().st_size / (1024 * 1024)
                                                part_caption = (
                                                    f"{format_media_caption_title(title, '🎬', max_len=700)} (پارت {part_idx + 1}/{total_parts})\n\n"
                                                    f"▫️ <b>پلتفرم:</b> {html.escape(platform)}{res_line}\n"
                                                    f"▫️ <b>حجم پارت:</b> {part_size_mb:.1f} MB\n\n"
                                                    f"✂️ <i>تقسیم خودکار ویدیو</i>"
                                                )
                                                if thumb_handle and hasattr(thumb_handle, "seek"):
                                                    thumb_handle.seek(0)
                                                is_last_part = (part_idx == total_parts - 1)
                                                part_kb = post_keyboard if is_last_part else None
                                                with open(part_path, "rb") as pf:
                                                    try:
                                                        await context.bot.send_video(
                                                            chat_id=chat_id,
                                                            video=pf,
                                                            thumbnail=thumb_handle,
                                                            caption=part_caption,
                                                            parse_mode=ParseMode.HTML,
                                                            supports_streaming=True,
                                                            reply_markup=part_kb,
                                                            read_timeout=1800,
                                                            write_timeout=1800,
                                                        )
                                                    except Exception as split_err:
                                                        logger.warning("Error sending split part %d as video (%s); trying document...", part_idx + 1, split_err)
                                                        pf.seek(0)
                                                        await context.bot.send_document(
                                                            chat_id=chat_id,
                                                            document=pf,
                                                            caption=part_caption,
                                                            parse_mode=ParseMode.HTML,
                                                            reply_markup=part_kb,
                                                            read_timeout=1800,
                                                            write_timeout=1800,
                                                        )
                                        else:
                                            raise DownloaderError(
                                                f"حجم فایل ({filesize_mb:.1f} MB) از محدودیت {config.MAX_FILE_SIZE_MB:.0f} MB تلگرام بیشتر است."
                                            )
                                    else:
                                        raise
                    finally:
                        if thumb_handle:
                            thumb_handle.close()

                    analytics.track_download(chat_id, platform, "video")

                # Record daily user quota usage & group stats
                analytics.record_user_daily_usage(owner_id or chat_id, filesize_mb)
                if chat_id < 0:
                    analytics.track_group_download(chat_id)

                # Cleanup temp files
                if dir_path:
                    downloader.cleanup(dir_path)
                cleanup_expired_sessions()
                try:
                    await status_msg.delete()
                except Exception:
                    pass

            except asyncio.CancelledError:
                if watchdog_task and not watchdog_task.done():
                    watchdog_task.cancel()
                if yt_timeout_flag["timed_out"]:
                    logger.warning("YouTube download timed out after %ds for chat %s.", YOUTUBE_LINK_TIMEOUT, chat_id)
                    try:
                        await status_msg.edit_text(
                            f"⏱️ <b>زمان انتظار تمام شد:</b> رسیدن به لینک یوتیوب بیش از {YOUTUBE_LINK_TIMEOUT} ثانیه طول کشید و دانلود به صورت خودکار لغو شد.",
                            parse_mode=ParseMode.HTML,
                        )
                    except Exception:
                        pass
                else:
                    logger.info("Download task for chat %s was cancelled.", chat_id)
                    try:
                        await status_msg.edit_text("🛑 <b>دانلود لغو شد.</b>", parse_mode=ParseMode.HTML)
                    except Exception:
                        pass
                raise
            except DownloaderError as e:
                logger.error(f"Download error: {e}")
                raw_err = str(e)
                if platform == "Instagram" and any(x in raw_err.lower() for x in ("requires authentication", "empty media response", "api is not granting access", "redirect to login", "login", "sign in", "unauthorized", "checkpoint", "require_login", "rate limit")):
                    help_note = (
                        "\n\n💡 <b>نکته اینستاگرام:</b> این پست نیازمند نشست فعال (کوکی) یا عمومی بودن پیج است."
                    )
                elif platform != "Reddit" and any(x in raw_err.lower() for x in ("login required", "sign in", "bot detection", "confirm you're not a bot", "ndus", "appicrypt", "terabox links require", "diskwala links are protected")):
                    help_note = (
                        "\n\n💡 <b>نکته احراز هویت:</b> این لینک نیاز به کوکی معتبر دارد. ادمین می‌تواند با <code>/cookies</code> کوکی‌ها را بروزرسانی کند."
                    )
                elif any(x in raw_err.lower() for x in ("too large", "limit", "exceeds")):
                    help_note = (
                        f"\n\n📦 <b>محدودیت حجم:</b> حداکثر حجم مجاز فعلی {config.MAX_FILE_SIZE_MB:.0f} مگابایت است."
                    )
                else:
                    help_note = f"\n\n💬 <i>نیاز به راهنمایی دارید؟ ارتباط با ادمین: <a href=\"{ADMIN_LINK}\">{ADMIN_USERNAME}</a></i>"

                error_text = f"❌ <b>دانلود ناموفق بود:</b>\n<code>{html.escape(raw_err)}</code>{help_note}"
                try:
                    await status_msg.edit_text(
                        text=error_text,
                        parse_mode=ParseMode.HTML,
                        disable_web_page_preview=True,
                    )
                except Exception:
                    try:
                        await status_msg.delete()
                    except Exception:
                        pass
                    await context.bot.send_message(
                        chat_id=chat_id,
                        text=error_text,
                        parse_mode=ParseMode.HTML,
                        disable_web_page_preview=True,
                    )
            except Exception as e:
                logger.exception("Unexpected error sending media")
                raw_err = str(e)
                if "image_process_failed" in raw_err.lower():
                    friendly_err = "تلگرام فرمت تصویر را پردازش نکرد. لطفاً دوباره امتحان کنید."
                elif any(x in raw_err.lower() for x in ("file is too big", "too large", "entity too large", "413")):
                    friendly_err = f"حجم فایل از محدودیت {config.MAX_FILE_SIZE_MB:.0f} مگابایت تلگرام بیشتر است."
                else:
                    friendly_err = html.escape(raw_err)

                error_text = (
                    f"❌ <b>خطا در ارسال مدیا:</b> {friendly_err}\n\n"
                    f"💬 <i>ارتباط با ادمین: <a href=\"{ADMIN_LINK}\">{ADMIN_USERNAME}</a></i>"
                )
                try:
                    await status_msg.edit_text(
                        text=error_text,
                        parse_mode=ParseMode.HTML,
                        disable_web_page_preview=True,
                    )
                except Exception:
                    try:
                        await status_msg.delete()
                    except Exception:
                        pass
                    await context.bot.send_message(
                        chat_id=chat_id,
                        text=error_text,
                        parse_mode=ParseMode.HTML,
                        disable_web_page_preview=True,
                    )

        elif action == "audio":
            try:
                await context.bot.send_chat_action(chat_id=chat_id, action=ChatAction.UPLOAD_VOICE)
            except Exception:
                pass

            try:
                result = await downloader.download_audio(
                    url=target_url,
                    progress_callback=tracker.on_progress,
                )
                if watchdog_task and not watchdog_task.done():
                    watchdog_task.cancel()
                file_path = result["file_path"]
                thumb_file = result.get("thumb_file")
                dir_path = result["dir_path"]
                title = result.get("title", "Audio")
                uploader = result.get("uploader", "Unknown")
                album = result.get("album", "")
                year = result.get("year", "")
                duration = result.get("duration", 0)
                filesize_mb = result.get("filesize_mb", 0)

                thumb_handle = None
                if thumb_file and Path(thumb_file).exists():
                    thumb_handle = open(thumb_file, "rb")

                dur_formatted = format_duration(duration)
                artist_line = f"\n▫️ <b>خواننده:</b> {html.escape(uploader)}" if (uploader and uploader != "Unknown") else ""
                album_line = f"\n▫️ <b>آلبوم:</b> {html.escape(album)}" if album else ""
                year_suffix = f" ({html.escape(year)})" if year else ""
                dur_line = f"\n▫️ <b>مدت زمان:</b> {dur_formatted}" if dur_formatted else ""
                plain_dur_line = f"\n▫️ مدت زمان: {dur_formatted}" if dur_formatted else ""

                caption = (
                    f"{format_media_caption_title(title, '🎵')}\n\n"
                    f"▫️ <b>پلتفرم:</b> {html.escape(platform)}{artist_line}{album_line}{year_suffix}\n"
                    f"▫️ <b>فرمت:</b> MP3 (192 kbps)\n"
                    f"▫️ <b>حجم:</b> {filesize_mb:.1f} MB{dur_line}"
                )
                audio_keyboard = get_media_post_keyboard()

                try:
                    await status_msg.edit_text(
                        f"🚀 <b>در حال آپلود فایل صوتی در تلگرام...</b>\n\n"
                        f"▫️ <b>فایل:</b> {html.escape(title[:60])}\n"
                        f"▫️ <b>حجم:</b> {filesize_mb:.1f} MB",
                        parse_mode=ParseMode.HTML,
                    )
                except Exception:
                    pass

                try:
                    aud_sent_mtproto = False
                    if not config.LOCAL_BOT_API_URL and is_mtproto_enabled() and filesize_mb > MTPROTO_THRESHOLD_MB:
                        aud_sent_mtproto = await mtproto_upload_file(
                            chat_id=chat_id,
                            file_path=Path(file_path),
                            caption=caption,
                            media_kind="audio",
                            thumb_path=Path(thumb_file) if thumb_file else None,
                            duration=int(duration or 0),
                            title=title,
                            performer=uploader,
                            status_msg=status_msg,
                            chat_username=chat_username,
                        )
                    if not aud_sent_mtproto:
                      with open(file_path, "rb") as f:
                        sent_aud_msg = await context.bot.send_audio(
                            chat_id=chat_id,
                            audio=f,
                            thumbnail=thumb_handle,
                            title=title,
                            performer=uploader,
                            duration=int(duration) if duration else None,
                            caption=caption,
                            parse_mode=ParseMode.HTML,
                            reply_markup=audio_keyboard,
                            read_timeout=300,
                            write_timeout=300,
                        )
                        if sent_aud_msg and sent_aud_msg.audio:
                            analytics.save_media_cache(
                                f"audio:{target_url}",
                                "audio",
                                sent_aud_msg.audio.file_id,
                                title=title,
                                performer=uploader,
                                duration=int(duration or 0),
                                platform=platform,
                            )
                except Exception as e:
                    if "parse entities" in str(e).lower():
                        if thumb_handle and hasattr(thumb_handle, "seek"):
                            thumb_handle.seek(0)
                        plain_caption = (
                            f"🎵 {title[:100]}\n\n"
                            f"▫️ پلتفرم: {platform}\n"
                            f"▫️ فرمت: MP3 (192 kbps)\n"
                            f"▫️ حجم: {filesize_mb:.1f} MB{plain_dur_line}"
                        )
                        with open(file_path, "rb") as f:
                            await context.bot.send_audio(
                                chat_id=chat_id,
                                audio=f,
                                thumbnail=thumb_handle,
                                title=title,
                                performer=uploader,
                                duration=int(duration) if duration else None,
                                caption=plain_caption,
                                reply_markup=audio_keyboard,
                                read_timeout=300,
                                write_timeout=300,
                            )
                    else:
                        raise
                finally:
                    if thumb_handle:
                        thumb_handle.close()

                analytics.track_download(owner_id or chat_id, platform, "audio")
                analytics.record_user_daily_usage(owner_id or chat_id, filesize_mb)
                if chat_id < 0:
                    analytics.track_group_download(chat_id)

                if dir_path:
                    downloader.cleanup(dir_path)
                try:
                    await status_msg.delete()
                except Exception:
                    pass

            except asyncio.CancelledError:
                if watchdog_task and not watchdog_task.done():
                    watchdog_task.cancel()
                if yt_timeout_flag["timed_out"]:
                    logger.warning("YouTube download timed out after %ds for chat %s.", YOUTUBE_LINK_TIMEOUT, chat_id)
                    try:
                        await status_msg.edit_text(
                            f"⏱️ <b>زمان انتظار تمام شد:</b> رسیدن به لینک یوتیوب بیش از {YOUTUBE_LINK_TIMEOUT} ثانیه طول کشید و دانلود به صورت خودکار لغو شد.",
                            parse_mode=ParseMode.HTML,
                        )
                    except Exception:
                        pass
                else:
                    logger.info("Download task for chat %s was cancelled.", chat_id)
                    try:
                        await status_msg.edit_text("🛑 <b>دانلود لغو شد.</b>", parse_mode=ParseMode.HTML)
                    except Exception:
                        pass
                raise
            except DownloaderError as e:
                logger.error(f"Audio download error: {e}")
                err_text = (
                    f"❌ <b>استخراج صوت ناموفق بود:</b>\n<code>{html.escape(str(e))}</code>\n\n"
                    f"💬 <i>ارتباط با ادمین: <a href=\"{ADMIN_LINK}\">{ADMIN_USERNAME}</a></i>"
                )
                try:
                    await status_msg.edit_text(text=err_text, parse_mode=ParseMode.HTML, disable_web_page_preview=True)
                except Exception:
                    try:
                        await status_msg.delete()
                    except Exception:
                        pass
                    await context.bot.send_message(
                        chat_id=chat_id,
                        text=err_text,
                        parse_mode=ParseMode.HTML,
                        disable_web_page_preview=True,
                    )
            except Exception as e:
                logger.exception("Unexpected error sending audio")
                err_text = (
                    f"❌ <b>خطا در ارسال صوت:</b> {html.escape(str(e))}\n\n"
                    f"💬 <i>ارتباط با ادمین: <a href=\"{ADMIN_LINK}\">{ADMIN_USERNAME}</a></i>"
                )
                try:
                    await status_msg.edit_text(text=err_text, parse_mode=ParseMode.HTML, disable_web_page_preview=True)
                except Exception:
                    try:
                        await status_msg.delete()
                    except Exception:
                        pass
                    await context.bot.send_message(
                        chat_id=chat_id,
                        text=err_text,
                        parse_mode=ParseMode.HTML,
                        disable_web_page_preview=True,
                    )


# ====================================================================
# Smart Playlist / Album Pagination (Spotify & YouTube)
# ====================================================================

GETCOMICS_PAGE_SIZE = 8


def build_getcomics_picker_page(gc_id: str, page: int = 0) -> tuple:
    """Render a paginated Persian volume/part picker for multi-volume GetComics pages."""
    sess = getcomics_sessions.get(gc_id)
    if not sess:
        return ("⚠️ <i>مهلت این لیست تمام شده است. لطفاً لینک GetComics را دوباره بفرستید.</i>", None)

    items = sess.get("items") or []
    total = len(items)
    total_pages = max(1, (total + GETCOMICS_PAGE_SIZE - 1) // GETCOMICS_PAGE_SIZE)
    page = max(0, min(page, total_pages - 1))
    start = page * GETCOMICS_PAGE_SIZE
    end = min(total, start + GETCOMICS_PAGE_SIZE)

    title = sess.get("title", "GetComics")
    meta_summary = sess.get("meta_summary", "")
    src_u = sess.get("source_url", "")

    text = f"📚 <b>{html.escape(title[:140])}</b>\n"
    if meta_summary:
        text += f"▫️ {html.escape(meta_summary)}\n"
    text += (
        f"▫️ <b>تعداد فایل‌ها:</b> <code>{total}</code> | <b>صفحه:</b> <code>{page + 1}/{total_pages}</code>\n\n"
        f"👇 روی هر جلد یا پارت بزنید تا مستقیم دانلود شود:"
    )

    rows = []
    for idx in range(start, end):
        itm = items[idx]
        lbl = (itm.get("label") or f"پارت {idx + 1}").strip()
        if len(lbl) > 46:
            lbl = lbl[:43].rstrip() + "..."
        rows.append([InlineKeyboardButton(f"📥 {lbl}", callback_data=f"gc:dl:{gc_id}:{idx}")])

    if total_pages > 1:
        nav = []
        if page > 0:
            nav.append(InlineKeyboardButton("⬅️ قبلی", callback_data=f"gc:pg:{gc_id}:{page - 1}"))
        nav.append(InlineKeyboardButton(f"📄 {page + 1}/{total_pages}", callback_data=f"gc:noop:{gc_id}"))
        if page < total_pages - 1:
            nav.append(InlineKeyboardButton("بعدی ➡️", callback_data=f"gc:pg:{gc_id}:{page + 1}"))
        rows.append(nav)

    footer = []
    if src_u and src_u.startswith("http"):
        footer.append(InlineKeyboardButton("🌐 صفحه GetComics", url=src_u))
    footer.append(InlineKeyboardButton("❌ بستن", callback_data=f"gc:close:{gc_id}"))
    rows.append(footer)
    return text, InlineKeyboardMarkup(rows)


PLAYLIST_PAGE_SIZE = 8


def build_playlist_page(pl_id: str, page: int = 0) -> tuple:
    """Render a paginated Persian track list and inline keyboard for a playlist/album."""
    sess = playlist_sessions.get(pl_id)
    if not sess:
        return ("⚠️ <i>مهلت این پلی‌لیست تمام شده است. لطفاً لینک را دوباره بفرستید.</i>", None)

    tracks = sess.get("tracks") or []
    total = len(tracks)
    total_pages = max(1, (total + PLAYLIST_PAGE_SIZE - 1) // PLAYLIST_PAGE_SIZE)
    page = max(0, min(page, total_pages - 1))
    start = page * PLAYLIST_PAGE_SIZE
    end = min(total, start + PLAYLIST_PAGE_SIZE)

    platform = sess.get("platform", "Playlist")
    kind_fa = "آلبوم" if sess.get("kind") == "album" else "پلی‌لیست"
    pl_title = sess.get("title", "Playlist")
    icon = "🎵" if platform == "Spotify" else "🎬"

    text = (
        f"{icon} <b>{html.escape(pl_title[:120])}</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"▫️ <b>پلتفرم:</b> {html.escape(platform)} ({kind_fa})\n"
        f"▫️ <b>تعداد ترک‌ها:</b> <code>{total}</code> | <b>صفحه:</b> <code>{page + 1}/{total_pages}</code>\n\n"
        f"👇 روی هر ترک بزنید تا <b>تکی</b> و بدون فشار به سرور دانلود شود:"
    )

    rows = []
    for idx in range(start, end):
        tr = tracks[idx]
        t_num = tr.get("index", idx + 1)
        t_name = (tr.get("title") or f"Track {t_num}").strip()
        t_art = (tr.get("artist") or "").strip()
        dur_str = format_duration(tr.get("duration") or 0)
        label_core = f"{t_num}. {t_name}"
        if t_art and t_art.lower() not in t_name.lower() and len(label_core) < 32:
            label_core = f"{t_num}. {t_art[:16]} - {t_name}"
        if len(label_core) > 46:
            label_core = label_core[:43].rstrip() + "..."
        if dur_str:
            label_core = f"{label_core} ({dur_str})"
        rows.append([InlineKeyboardButton(label_core, callback_data=f"pl:dl:{pl_id}:{idx}")])

    nav_row = []
    if page > 0:
        nav_row.append(InlineKeyboardButton("⬅️ قبلی", callback_data=f"pl:pg:{pl_id}:{page - 1}"))
    nav_row.append(InlineKeyboardButton(f"📄 {page + 1}/{total_pages}", callback_data=f"pl:noop:{pl_id}"))
    if page < total_pages - 1:
        nav_row.append(InlineKeyboardButton("بعدی ➡️", callback_data=f"pl:pg:{pl_id}:{page + 1}"))
    if total_pages > 1:
        rows.append(nav_row)

    rows.append([InlineKeyboardButton("❌ بستن لیست", callback_data=f"pl:close:{pl_id}")])
    return text, InlineKeyboardMarkup(rows)


# ====================================================================
# Instagram Story Command (/story <username>)
# ====================================================================

async def story_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /story <username> to download all active public Instagram stories as a single album."""
    if not await check_user_auth(update, context):
        return
    if not await check_user_download_quota(update, context):
        return

    message = update.effective_message
    if not message:
        return

    raw_arg = " ".join(context.args).strip() if context.args else ""
    if not raw_arg:
        await message.reply_text(
            "📸 <b>دانلودر استوری اینستاگرام</b>\n"
            "━━━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
            "💡 <b>نحوه استفاده:</b>\n"
            "• <code>/story cristiano</code>\n"
            "• <code>/story @cristiano</code>\n"
            "• <code>/story https://instagram.com/stories/cristiano/</code>",
            parse_mode=ParseMode.HTML,
            disable_web_page_preview=True,
        )
        return

    remaining = check_user_cooldown(update.effective_user)
    if remaining > 0:
        await message.reply_text(
            f"⏳ لطفاً <b>{remaining} ثانیه</b> صبر کنید و بعد دوباره امتحان کنید.",
            parse_mode=ParseMode.HTML,
        )
        return

    username = extract_instagram_story_username(raw_arg)
    if not username:
        await message.reply_text(
            "⚠️ <b>نام کاربری اینستاگرام معتبر نیست.</b>\nمثال: <code>/story cristiano</code>",
            parse_mode=ParseMode.HTML,
        )
        return

    story_url = f"https://www.instagram.com/stories/{username}/"
    status_msg = await message.reply_text(
        f"📸 <b>در حال دریافت استوری‌های فعال @{html.escape(username)}...</b>",
        parse_mode=ParseMode.HTML,
    )
    sender_id = update.effective_user.id if update.effective_user else message.chat.id
    await execute_download(
        chat_id=message.chat.id,
        status_msg=status_msg,
        target_url=story_url,
        platform="Instagram",
        action="media",
        context=context,
        owner_id=sender_id,
        chat_username=getattr(message.chat, "username", None) or getattr(update.effective_user, "username", None),
    )


# ====================================================================
# Admin Settings Panel & Group Management (/panel, /settings)
# ====================================================================

ADMIN_SETTING_META = {
    "daily_download_limit": {
        "label": "📥 سقف دانلود روزانه هر کاربر",
        "unit": "دانلود",
        "presets": [("نامحدود", "0"), ("5", "5"), ("10", "10"), ("20", "20"), ("50", "50"), ("100", "100")],
    },
    "daily_mb_limit": {
        "label": "💾 سهمیه حجم روزانه هر کاربر",
        "unit": "MB",
        "presets": [("نامحدود", "0"), ("200 MB", "200"), ("500 MB", "500"), ("1 GB", "1024"), ("2 GB", "2048"), ("5 GB", "5120")],
    },
    "max_file_size_mb": {
        "label": "📦 حداکثر حجم مجاز هر فایل",
        "unit": "MB",
        "presets": [("پیش‌فرض سرور", "0"), ("50 MB", "50"), ("200 MB", "200"), ("500 MB", "500"), ("1 GB", "1000"), ("2 GB", "2000")],
    },
    "user_cooldown_seconds": {
        "label": "⏱️ کول‌داون ضداسپم کاربران",
        "unit": "ثانیه",
        "presets": [("خاموش (0)", "0"), ("5 ثانیه", "5"), ("12 ثانیه", "12"), ("30 ثانیه", "30"), ("60 ثانیه", "60")],
    },
    "max_concurrent_downloads": {
        "label": "🔄 تعداد دانلود همزمان",
        "unit": "دانلود",
        "presets": [("1", "1"), ("2", "2"), ("3", "3"), ("4", "4"), ("6", "6")],
    },
}


def build_admin_panel_view() -> tuple:
    """Build main admin settings & group management panel."""
    dl_lim = analytics.get_setting_int("daily_download_limit", 0)
    mb_lim = analytics.get_setting_float("daily_mb_limit", 0.0)
    file_cap = analytics.get_setting_float("max_file_size_mb", 0.0)
    cooldown = get_user_cooldown_seconds()
    conc = get_max_concurrent_downloads()
    inline_on = is_inline_mode_enabled()
    maint_on = is_maintenance_mode()

    groups = analytics.get_groups(only_member=True)
    active_g = sum(1 for g in groups if g["is_enabled"])
    eff_limit = downloader._get_effective_upload_limit_mb()

    dl_str = f"{dl_lim} عدد" if dl_lim > 0 else "نامحدود"
    mb_str = f"{mb_lim:.0f} MB" if mb_lim > 0 else "نامحدود"
    fcap_str = f"{file_cap:.0f} MB" if file_cap > 0 else f"پیش‌فرض ({eff_limit:.0f} MB)"

    text = (
        "⚙️ <b>پنل تنظیمات ادمین و مدیریت گروه‌ها</b>\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
        f"📥 <b>سقف دانلود روزانه:</b> <code>{dl_str}</code>\n"
        f"💾 <b>سهمیه حجم روزانه:</b> <code>{mb_str}</code>\n"
        f"📦 <b>حداکثر حجم هر فایل:</b> <code>{fcap_str}</code>\n"
        f"⏱️ <b>کول‌داون ضداسپم:</b> <code>{cooldown} ثانیه</code>\n"
        f"🔄 <b>دانلود همزمان:</b> <code>{conc}</code>\n"
        f"🔎 <b>حالت Inline:</b> <code>{'فعال ✅' if inline_on else 'غیرفعال 🔴'}</code>\n"
        f"🛠️ <b>حالت تعمیرات:</b> <code>{'روشن 🟡' if maint_on else 'خاموش 🟢'}</code>\n"
        f"👥 <b>گروه‌های ربات:</b> <code>{active_g} فعال / {len(groups)} کل</code>\n\n"
        "<i>تمامی محدودیت‌ها برای ادمین اعمال نمی‌شوند و بلافاصله ذخیره می‌گردند.</i>"
    )

    keyboard = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("📥 سقف دانلود روزانه", callback_data="adm:set:daily_download_limit"),
            InlineKeyboardButton("💾 سهمیه حجم روزانه", callback_data="adm:set:daily_mb_limit"),
        ],
        [
            InlineKeyboardButton("📦 حداکثر حجم فایل", callback_data="adm:set:max_file_size_mb"),
            InlineKeyboardButton("⏱️ کول‌داون", callback_data="adm:set:user_cooldown_seconds"),
        ],
        [
            InlineKeyboardButton("🔄 دانلود همزمان", callback_data="adm:set:max_concurrent_downloads"),
            InlineKeyboardButton(f"🔎 Inline: {'✅' if inline_on else '🔴'}", callback_data="adm:toggle:inline_enabled"),
        ],
        [
            InlineKeyboardButton(f"🛠️ تعمیرات: {'🟡' if maint_on else '🟢'}", callback_data="adm:toggle:maintenance_mode"),
            InlineKeyboardButton(f"✨ ایموجی پریمیوم: {'✅' if is_premium_emojis_enabled() else '🔴'}", callback_data="adm:toggle:premium_emojis"),
        ],
        [
            InlineKeyboardButton(f"👥 مدیریت گروه‌ها ({len(groups)})", callback_data="adm:groups:0"),
        ],
        [
            InlineKeyboardButton("🔄 بروزرسانی پنل", callback_data="adm:main"),
        ],
    ])
    return text, keyboard


def build_setting_menu_view(setting_key: str) -> tuple:
    """Build preset selection menu for a single admin numeric setting."""
    meta = ADMIN_SETTING_META.get(setting_key)
    if not meta:
        return build_admin_panel_view()

    cur_val = analytics.get_setting(setting_key, "پیش‌فرض")
    text = (
        f"⚙️ <b>تنظیم {meta['label']}</b>\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
        f"▫️ <b>مقدار فعلی:</b> <code>{html.escape(str(cur_val))}</code> ({meta['unit']})\n\n"
        "یکی از مقادیر آماده زیر را انتخاب کنید یا عدد دلخواه وارد کنید:"
    )

    rows = []
    presets = meta["presets"]
    for i in range(0, len(presets), 2):
        row = []
        for label, val in presets[i:i + 2]:
            row.append(InlineKeyboardButton(label, callback_data=f"adm:apply:{setting_key}:{val}"))
        rows.append(row)

    rows.append([InlineKeyboardButton("✏️ وارد کردن عدد دلخواه", callback_data=f"adm:custom:{setting_key}")])
    rows.append([InlineKeyboardButton("🔙 بازگشت به پنل", callback_data="adm:main")])
    return text, InlineKeyboardMarkup(rows)


def build_groups_menu_view(page: int = 0) -> tuple:
    """Build paginated list of groups the bot is in, with 1-click enable/disable toggles."""
    groups = analytics.get_groups(only_member=True)
    page_size = 8
    total = len(groups)
    total_pages = max(1, (total + page_size - 1) // page_size)
    page = max(0, min(page, total_pages - 1))
    start = page * page_size
    end = min(total, start + page_size)

    active_count = sum(1 for g in groups if g["is_enabled"])
    if total == 0:
        text = (
            "👥 <b>مدیریت گروه‌های ربات</b>\n"
            "━━━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
            "<i>ربات هنوز در هیچ گروهی ثبت نشده است.</i>\n"
            "💡 به محض اضافه شدن ربات به یک گروه (یا ارسال اولین پیام در گروه)، نام آن خودکار در این لیست ظاهر می‌شود."
        )
    else:
        text = (
            "👥 <b>مدیریت گروه‌های ربات</b>\n"
            "━━━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
            f"▫️ <b>تعداد کل گروه‌ها:</b> <code>{total}</code> (<b>{active_count}</b> فعال، <b>{total - active_count}</b> غیرفعال)\n"
            f"▫️ <b>صفحه:</b> <code>{page + 1}/{total_pages}</code>\n\n"
            "👇 روی نام هر گروه کلیک کنید تا آن را <b>فعال ✅</b> یا <b>غیرفعال 🔴</b> کنید:"
        )

    rows = []
    for g in groups[start:end]:
        icon = "🟢" if g["is_enabled"] else "🔴"
        g_title = (g["title"] or str(g["chat_id"]))[:32]
        dls = g.get("downloads", 0)
        btn_label = f"{icon} {g_title} ({dls}📥)"
        rows.append([InlineKeyboardButton(btn_label, callback_data=f"adm:gtog:{g['chat_id']}:{page}")])

    if total_pages > 1:
        nav = []
        if page > 0:
            nav.append(InlineKeyboardButton("⬅️ قبلی", callback_data=f"adm:groups:{page - 1}"))
        nav.append(InlineKeyboardButton(f"📄 {page + 1}/{total_pages}", callback_data="adm:noop"))
        if page < total_pages - 1:
            nav.append(InlineKeyboardButton("بعدی ➡️", callback_data=f"adm:groups:{page + 1}"))
        rows.append(nav)

    rows.append([
        InlineKeyboardButton("🔄 بروزرسانی", callback_data=f"adm:groups:{page}"),
        InlineKeyboardButton("🔙 بازگشت به پنل", callback_data="adm:main"),
    ])
    return text, InlineKeyboardMarkup(rows)


async def panel_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /panel and /settings commands (Admin settings & group control panel)."""
    if not await check_user_auth(update, context):
        return
    user = update.effective_user
    if not is_bot_admin(user):
        await update.effective_message.reply_text(
            "⛔ <b>دسترسی محدود:</b> پنل تنظیمات و مدیریت گروه‌ها مخصوص ادمین ربات است.",
            parse_mode=ParseMode.HTML,
        )
        return
    text, kb = build_admin_panel_view()
    await update.effective_message.reply_text(text, reply_markup=kb, parse_mode=ParseMode.HTML)


async def my_chat_member_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Automatically track when the bot is added to or removed from a group/supergroup."""
    my_cm = update.my_chat_member
    if not my_cm or not my_cm.chat:
        return
    chat = my_cm.chat
    if chat.type not in ("group", "supergroup"):
        return
    new_status = getattr(my_cm.new_chat_member, "status", "")
    if new_status in ("member", "administrator", "creator"):
        analytics.track_group(
            chat.id,
            title=getattr(chat, "title", "") or "",
            username=getattr(chat, "username", "") or "",
            chat_type=chat.type,
            is_member=True,
        )
        logger.info("Bot joined/active in group %s (%s)", chat.title, chat.id)
    elif new_status in ("left", "kicked", "banned"):
        analytics.mark_group_left(chat.id)
        logger.info("Bot removed/left group %s (%s)", chat.title, chat.id)


# ====================================================================
# Inline Mode (@BotUsername <song name or link>)
# ====================================================================

async def inline_query_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle @BotUsername <song name or URL> inline queries from any chat or group."""
    iq = update.inline_query
    if not iq:
        return
    user = iq.from_user
    if user:
        analytics.track_user(user.id, user.username, user.first_name)

    bot_username = context.bot.username or ""
    if not is_inline_mode_enabled() and not is_bot_admin(user):
        await iq.answer(
            [
                InlineQueryResultArticle(
                    id="inline_disabled",
                    title="🔴 حالت Inline موقتاً غیرفعال است",
                    description="ادمین ربات حالت Inline را موقتاً خاموش کرده است.",
                    input_message_content=InputTextMessageContent("حالت Inline ربات در حال حاضر غیرفعال است."),
                )
            ],
            cache_time=5,
            is_personal=True,
        )
        return

    if is_maintenance_mode() and not is_bot_admin(user):
        await iq.answer(
            [
                InlineQueryResultArticle(
                    id="inline_maint",
                    title="🛠️ ربات در حالت تعمیرات است",
                    description="لطفاً کمی بعد دوباره امتحان کنید.",
                    input_message_content=InputTextMessageContent("🛠️ ربات موقتاً در حالت تعمیرات است."),
                )
            ],
            cache_time=5,
            is_personal=True,
        )
        return

    query_text = (iq.query or "").strip()
    if len(query_text) < 2:
        await iq.answer(
            [
                InlineQueryResultArticle(
                    id="inline_help",
                    title="🔎 نام آهنگ یا لینک را بنویسید...",
                    description="مثال: blinding lights یا لینک اینستاگرام، تیک‌تاک، یوتیوب، اسپاتیفای",
                    input_message_content=InputTextMessageContent(
                        f"💡 برای استفاده از حالت Inline، آیدی @{bot_username} و سپس نام آهنگ یا لینک را تایپ کنید."
                    ),
                )
            ],
            cache_time=10,
            is_personal=True,
        )
        return

    results = []
    cleanup_expired_sessions()
    urls = find_urls(query_text)

    # Case 1: User typed a URL inline
    if urls:
        target_url = urls[0]
        platform = detect_platform(target_url)
        link_type = detect_link_type(target_url)

        # Check instant file_id cache first
        for c_kind in ("audio", "video"):
            cached = analytics.get_media_cache(f"{c_kind}:{target_url}")
            if cached and cached.get("file_id"):
                c_title = cached.get("title") or platform
                c_cap = f"{format_media_caption_title(c_title, '🎵' if c_kind == 'audio' else '🎬')}\n▫️ <b>پلتفرم:</b> {html.escape(platform)}"
                if c_kind == "audio":
                    results.append(
                        InlineQueryResultCachedAudio(
                            id=f"ca_{uuid.uuid4().hex[:10]}",
                            audio_file_id=cached["file_id"],
                            caption=c_cap,
                            parse_mode=ParseMode.HTML,
                        )
                    )
                else:
                    results.append(
                        InlineQueryResultCachedVideo(
                            id=f"cv_{uuid.uuid4().hex[:10]}",
                            video_file_id=cached["file_id"],
                            title=f"⚡ {c_title[:60]} (ارسال فوری)",
                            description=f"{platform} — آماده در کش",
                            caption=c_cap,
                            parse_mode=ParseMode.HTML,
                        )
                    )

        # Build inline download cards
        options = []
        if platform in ("Spotify", "SoundCloud") or link_type == "audio":
            options.append(("audio", None, f"🎵 دانلود آهنگ از {platform} (MP3)", "تگ کامل ID3 + کاور اصلی"))
        elif platform == "YouTube":
            options.append(("audio", None, "🎵 دانلود صوت MP3 از یوتیوب", "کیفیت 192kbps همراه با کاور"))
            options.append(("media", 720, "🎬 دانلود ویدیو یوتیوب (720p)", "ارسال مستقیم در همین چت"))
        else:
            options.append(("media", None, f"📥 دانلود مدیا از {platform}", "ویدیو یا تصویر با کیفیت اصلی"))
            options.append(("audio", None, f"🎵 استخراج MP3 از {platform}", "تبدیل صوت به MP3 192kbps"))

        for act, res_v, opt_title, opt_desc in options:
            tok = uuid.uuid4().hex[:10]
            inline_sessions[tok] = {
                "url": target_url,
                "platform": platform,
                "action": act,
                "resolution": res_v,
                "title": opt_title,
                "artist": platform,
                "owner_id": user.id if user else 0,
                "time": time.time(),
            }
            kb_rows = [[InlineKeyboardButton("⬇️ دانلود و ارسال در همین چت", callback_data=f"il:go:{tok}")]]
            if bot_username:
                kb_rows.append([InlineKeyboardButton("🤖 دریافت مستقیم در ربات", url=f"https://t.me/{bot_username}?start=dl_{tok}")])
            results.append(
                InlineQueryResultArticle(
                    id=f"il_{tok}",
                    title=opt_title,
                    description=opt_desc,
                    input_message_content=InputTextMessageContent(
                        f"⏳ <b>{html.escape(opt_title)}</b>\n"
                        f"▫️ <b>پلتفرم:</b> {html.escape(platform)}\n\n"
                        f"<i>برای تبدیل این پیام به فایل اصلی، روی دکمه زیر بزنید:</i>",
                        parse_mode=ParseMode.HTML,
                    ),
                    reply_markup=InlineKeyboardMarkup(kb_rows),
                )
            )

        try:
            await iq.answer(results[:10], cache_time=5, is_personal=True)
        except Exception as e:
            logger.debug("Inline URL answer failed: %s", e)
        return

    # Case 2: Song / Video Search Query
    seen_file_ids = set()
    cached_hits = analytics.search_media_cache(query_text, limit=3)
    for ch in cached_hits:
        fid = ch.get("file_id")
        if not fid or fid in seen_file_ids:
            continue
        seen_file_ids.add(fid)
        c_title = ch.get("title") or query_text
        c_plat = ch.get("platform") or "Music"
        if ch.get("media_type") == "audio":
            results.append(
                InlineQueryResultCachedAudio(
                    id=f"ch_{uuid.uuid4().hex[:10]}",
                    audio_file_id=fid,
                    caption=f"{format_media_caption_title(c_title, '🎵')}\n▫️ <b>منبع:</b> {html.escape(c_plat)}",
                    parse_mode=ParseMode.HTML,
                )
            )

    tracks = await downloader.search_inline_tracks(query_text, limit=6)
    for tr in tracks:
        t_url = tr["url"]
        t_title = tr["title"]
        t_artist = tr["artist"]
        t_dur = format_duration(tr.get("duration") or 0)
        cached_tr = analytics.get_media_cache(f"audio:{t_url}")
        if cached_tr and cached_tr.get("file_id") and cached_tr["file_id"] not in seen_file_ids:
            seen_file_ids.add(cached_tr["file_id"])
            results.append(
                InlineQueryResultCachedAudio(
                    id=f"trc_{uuid.uuid4().hex[:10]}",
                    audio_file_id=cached_tr["file_id"],
                    caption=f"{format_media_caption_title(t_title, '🎵')}\n▫️ <b>خواننده:</b> {html.escape(t_artist)}",
                    parse_mode=ParseMode.HTML,
                )
            )
            continue

        tok = uuid.uuid4().hex[:10]
        inline_sessions[tok] = {
            "url": t_url,
            "platform": "YouTube",
            "action": "audio",
            "resolution": None,
            "title": t_title,
            "artist": t_artist,
            "duration": tr.get("duration") or 0,
            "owner_id": user.id if user else 0,
            "time": time.time(),
        }
        desc_parts = [p for p in (t_artist, t_dur, "MP3 192kbps") if p]
        kb_rows = [[InlineKeyboardButton("⬇️ دانلود و ارسال آهنگ (MP3)", callback_data=f"il:go:{tok}")]]
        if bot_username:
            kb_rows.append([InlineKeyboardButton("🤖 دریافت در پیوی ربات", url=f"https://t.me/{bot_username}?start=dl_{tok}")])
        results.append(
            InlineQueryResultArticle(
                id=f"il_{tok}",
                title=f"🎵 {t_title[:65]}",
                description=" • ".join(desc_parts),
                thumbnail_url=tr.get("thumbnail"),
                input_message_content=InputTextMessageContent(
                    f"🎵 <b>{html.escape(t_title[:120])}</b>\n"
                    f"▫️ <b>کانال/خواننده:</b> {html.escape(t_artist[:60])}"
                    + (f" | <b>مدت:</b> {t_dur}" if t_dur else "")
                    + "\n\n<i>روی دکمه زیر بزنید تا فایل MP3 جایگزین این پیام شود:</i>",
                    parse_mode=ParseMode.HTML,
                ),
                reply_markup=InlineKeyboardMarkup(kb_rows),
            )
        )

    if not results:
        results.append(
            InlineQueryResultArticle(
                id="inline_empty",
                title="❌ نتیجه‌ای پیدا نشد",
                description=f"عبارت دیگری برای «{query_text[:40]}» امتحان کنید.",
                input_message_content=InputTextMessageContent(f"❌ نتیجه‌ای برای «{query_text}» پیدا نشد."),
            )
        )

    try:
        await iq.answer(results[:10], cache_time=10, is_personal=True)
    except Exception as e:
        logger.debug("Inline search answer failed: %s", e)


async def fulfill_inline_download(
    token: str,
    inline_message_id: str,
    user,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    """Download an inline selection, obtain a permanent file_id, cache it, and swap the inline message in place."""
    if not inline_message_id or inline_message_id in inline_inflight:
        return
    sess = inline_sessions.get(token)
    if not sess:
        try:
            await context.bot.edit_message_text(
                inline_message_id=inline_message_id,
                text="⚠️ <i>مهلت این درخواست Inline تمام شده است.</i>",
                parse_mode=ParseMode.HTML,
            )
        except Exception:
            pass
        return

    user_id = user.id if user else sess.get("owner_id", 0)
    allowed, reason = analytics.check_user_quota(user_id, is_admin=is_bot_admin(user))
    if not allowed:
        try:
            await context.bot.edit_message_text(
                inline_message_id=inline_message_id,
                text=reason,
                parse_mode=ParseMode.HTML,
            )
        except Exception:
            pass
        return

    inline_inflight.add(inline_message_id)
    dir_path = None
    bot_username = context.bot.username or ""
    deep_kb = (
        InlineKeyboardMarkup([[InlineKeyboardButton("🤖 استارت ربات و دریافت فایل", url=f"https://t.me/{bot_username}?start=dl_{token}")]])
        if bot_username
        else None
    )

    try:
        t_url = sess["url"]
        platform = sess.get("platform") or detect_platform(t_url)
        act = sess.get("action") or "audio"
        res_v = sess.get("resolution")

        try:
            await context.bot.edit_message_text(
                inline_message_id=inline_message_id,
                text=f"⏳ <b>در حال دانلود از {html.escape(platform)}...</b>",
                parse_mode=ParseMode.HTML,
            )
        except Exception:
            pass

        sem = get_download_semaphore()
        async with sem:
            if act == "audio":
                dl_res = await downloader.download_audio(t_url)
            else:
                dl_res = await downloader.download_media(t_url, resolution=res_v)

        dir_path = dl_res.get("dir_path")
        file_path = dl_res.get("file_path")
        if not file_path or not Path(file_path).exists():
            raise DownloaderError("فایلی برای ارسال آماده نشد.")

        filesize_mb = float(dl_res.get("filesize_mb") or (Path(file_path).stat().st_size / (1024 * 1024)))
        if filesize_mb > 49.0 and not config.LOCAL_BOT_API_URL:
            await context.bot.edit_message_text(
                inline_message_id=inline_message_id,
                text=(
                    f"📦 <b>حجم فایل ({filesize_mb:.1f} MB) برای جایگزینی مستقیم Inline زیاد است.</b>\n"
                    f"برای دریافت تک‌پارت (تا ۲ گیگابایت) روی دکمه زیر بزنید:"
                ),
                reply_markup=deep_kb,
                parse_mode=ParseMode.HTML,
            )
            return

        media_type = "audio" if act == "audio" else dl_res.get("type", "video")
        title = dl_res.get("title") or sess.get("title") or "Media"
        uploader = dl_res.get("uploader") or sess.get("artist") or platform
        duration = int(dl_res.get("duration") or 0)
        thumb_file = dl_res.get("thumb_file")

        # Determine staging chat to upload file and capture Telegram file_id
        staging_chat_id = None
        if CACHE_CHAT_ID and CACHE_CHAT_ID.lstrip("-").isdigit():
            staging_chat_id = int(CACHE_CHAT_ID)
        elif user_id:
            staging_chat_id = user_id

        if not staging_chat_id:
            raise DownloaderError("برای ارسال Inline ابتدا یک‌بار ربات را در پیوی استارت کنید.")

        thumb_fh = open(thumb_file, "rb") if (thumb_file and Path(thumb_file).exists()) else None
        staged_msg = None
        try:
            with open(file_path, "rb") as fh:
                if media_type == "audio":
                    staged_msg = await context.bot.send_audio(
                        chat_id=staging_chat_id,
                        audio=fh,
                        thumbnail=thumb_fh,
                        title=title,
                        performer=uploader,
                        duration=duration or None,
                        disable_notification=True,
                        read_timeout=300,
                        write_timeout=300,
                    )
                elif media_type == "gif":
                    staged_msg = await context.bot.send_animation(
                        chat_id=staging_chat_id,
                        animation=fh,
                        thumbnail=thumb_fh,
                        duration=duration or None,
                        disable_notification=True,
                        read_timeout=300,
                        write_timeout=300,
                    )
                elif media_type == "photo":
                    staged_msg = await context.bot.send_photo(
                        chat_id=staging_chat_id,
                        photo=fh,
                        disable_notification=True,
                        read_timeout=300,
                        write_timeout=300,
                    )
                else:
                    staged_msg = await context.bot.send_video(
                        chat_id=staging_chat_id,
                        video=fh,
                        thumbnail=thumb_fh,
                        duration=duration or None,
                        supports_streaming=True,
                        disable_notification=True,
                        read_timeout=300,
                        write_timeout=300,
                    )
        except Exception as stage_err:
            err_l = str(stage_err).lower()
            if any(k in err_l for k in ("forbidden", "can't initiate", "bot was blocked", "chat not found")):
                await context.bot.edit_message_text(
                    inline_message_id=inline_message_id,
                    text=(
                        "🤖 <b>برای ارسال فایل در حالت Inline، ابتدا یک‌بار ربات را استارت کنید</b> "
                        "(یا روی دکمه زیر بزنید تا فایل مستقیم برایتان ارسال شود):"
                    ),
                    reply_markup=deep_kb,
                    parse_mode=ParseMode.HTML,
                )
                return
            raise
        finally:
            if thumb_fh:
                thumb_fh.close()

        # Delete temporary staging copy in user's DM (keep file_id cached)
        if staged_msg and staging_chat_id == user_id and not CACHE_CHAT_ID:
            try:
                await context.bot.delete_message(chat_id=staging_chat_id, message_id=staged_msg.message_id)
            except Exception:
                pass

        # Extract file_id & swap inline message media in place
        dur_str = format_duration(duration)
        dur_line = f"\n▫️ <b>مدت زمان:</b> {dur_str}" if dur_str else ""
        if media_type == "audio" and staged_msg and staged_msg.audio:
            fid = staged_msg.audio.file_id
            analytics.save_media_cache(f"audio:{t_url}", "audio", fid, title=title, performer=uploader, duration=duration, platform=platform)
            cap = (
                f"{format_media_caption_title(title, '🎵')}\n\n"
                f"▫️ <b>خواننده:</b> {html.escape(uploader)}\n"
                f"▫️ <b>پلتفرم:</b> {html.escape(platform)}{dur_line}"
            )
            await context.bot.edit_message_media(
                inline_message_id=inline_message_id,
                media=InputMediaAudio(media=fid, caption=cap, parse_mode=ParseMode.HTML, title=title, performer=uploader, duration=duration or None),
            )
        elif media_type == "gif" and staged_msg and staged_msg.animation:
            fid = staged_msg.animation.file_id
            analytics.save_media_cache(f"gif:{t_url}", "gif", fid, title=title, performer=platform, duration=duration, platform=platform)
            cap = f"{format_media_caption_title(title, '🎞️')}\n\n▫️ <b>پلتفرم:</b> {html.escape(platform)}"
            await context.bot.edit_message_media(
                inline_message_id=inline_message_id,
                media=InputMediaAnimation(media=fid, caption=cap, parse_mode=ParseMode.HTML),
            )
        elif media_type == "photo" and staged_msg and staged_msg.photo:
            fid = staged_msg.photo[-1].file_id
            analytics.save_media_cache(f"photo:{t_url}", "photo", fid, title=title, performer=platform, platform=platform)
            cap = f"{format_media_caption_title(title, '🖼️')}\n\n▫️ <b>پلتفرم:</b> {html.escape(platform)}"
            await context.bot.edit_message_media(
                inline_message_id=inline_message_id,
                media=InputMediaPhoto(media=fid, caption=cap, parse_mode=ParseMode.HTML),
            )
        elif staged_msg and staged_msg.video:
            fid = staged_msg.video.file_id
            analytics.save_media_cache(f"video:{t_url}", "video", fid, title=title, performer=platform, duration=duration, platform=platform)
            cap = f"{format_media_caption_title(title, '🎬')}\n\n▫️ <b>پلتفرم:</b> {html.escape(platform)}{dur_line}"
            await context.bot.edit_message_media(
                inline_message_id=inline_message_id,
                media=InputMediaVideo(media=fid, caption=cap, parse_mode=ParseMode.HTML, supports_streaming=True),
            )

        analytics.track_download(user_id, platform, media_type)
        analytics.record_user_daily_usage(user_id, filesize_mb)

    except Exception as e:
        logger.warning("Inline download fulfillment failed: %s", e)
        try:
            await context.bot.edit_message_text(
                inline_message_id=inline_message_id,
                text=f"❌ <b>خطا در دانلود Inline:</b>\n<code>{html.escape(str(e)[:250])}</code>",
                reply_markup=deep_kb,
                parse_mode=ParseMode.HTML,
            )
        except Exception:
            pass
    finally:
        inline_inflight.discard(inline_message_id)
        if dir_path:
            downloader.cleanup(dir_path)


async def chosen_inline_result_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Auto-trigger inline download immediately when Inline Feedback is enabled in BotFather."""
    cir = update.chosen_inline_result
    if not cir or not cir.inline_message_id or not cir.result_id:
        return
    if cir.result_id.startswith("il_"):
        token = cir.result_id[3:]
        asyncio.create_task(
            fulfill_inline_download(token, cir.inline_message_id, cir.from_user, context)
        )


async def text_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Extract links from user messages and trigger media download."""
    message = update.message
    if not message or not message.text:
        return

    text = message.text.strip()

    # Check if admin is entering a custom numeric value for /panel settings
    user = update.effective_user
    if user and user.id in admin_pending_input and is_bot_admin(user):
        s_key = admin_pending_input.pop(user.id)
        try:
            num_val = float(text.replace(",", ".").strip())
            if num_val < 0:
                raise ValueError("negative")
            if s_key in ("daily_download_limit", "user_cooldown_seconds", "max_concurrent_downloads"):
                save_v = int(round(num_val))
                if s_key == "max_concurrent_downloads":
                    save_v = max(1, min(10, save_v))
                analytics.set_setting(s_key, save_v)
                if s_key == "max_concurrent_downloads":
                    get_download_semaphore()
            else:
                analytics.set_setting(s_key, round(num_val, 1))
            p_text, p_kb = build_admin_panel_view()
            await message.reply_text(
                f"✅ مقدار جدید ذخیره شد!\n\n{p_text}",
                reply_markup=p_kb,
                parse_mode=ParseMode.HTML,
            )
            return
        except Exception:
            await message.reply_text(
                "⚠️ لطفاً فقط یک عدد معتبر (۰ یا بیشتر) ارسال کنید. برای لغو دوباره /panel بزنید.",
                parse_mode=ParseMode.HTML,
            )
            return

    urls = [u for u in find_urls(text) if not is_telegram_url(u)]
    if not urls:
        return

    target_url = urls[0]
    platform = detect_platform(target_url)

    # X (Twitter) links are fully supported with rich Quote, Reply, Video, Photo & Text cards

    if not await check_user_auth(update, context):
        return

    if not await check_user_download_quota(update, context):
        return

    # Anti-spam cooldown check
    remaining = check_user_cooldown(update.effective_user)
    if remaining > 0:
        await message.reply_text(
            f"⏳ لطفاً <b>{remaining} ثانیه</b> صبر کنید و بعد لینک بعدی را بفرستید.",
            parse_mode=ParseMode.HTML,
        )
        return

    link_type = detect_link_type(target_url)
    clean_url_lower = target_url.lower()
    is_profile_link = (link_type == "profile" or is_profile_url(target_url))
    is_video_link = (
        not is_profile_link and (
            link_type == "video"
            or any(v_kw in clean_url_lower for v_kw in ("/reel/", "/reels/", "/tv/", "/video/", "/watch", "v.redd.it", "tiktok.com", "youtu", "/shorts/"))
        )
    )

    # Handle direct Instagram Story links (/stories/<username>/...)
    if is_instagram_story_url(target_url):
        st_user = extract_instagram_story_username(target_url)
        if st_user:
            status_msg = await message.reply_text(
                f"📸 <b>در حال دریافت استوری‌های فعال @{html.escape(st_user)}...</b>",
                parse_mode=ParseMode.HTML,
            )
            sender_id = update.effective_user.id if update.effective_user else message.chat.id
            await execute_download(
                chat_id=message.chat.id,
                status_msg=status_msg,
                target_url=target_url,
                platform="Instagram",
                action="media",
                context=context,
                owner_id=sender_id,
                chat_username=getattr(message.chat, "username", None) or getattr(update.effective_user, "username", None),
            )
            return

    # Smart Paginated Playlist / Album Picker (Spotify Playlists/Albums & YouTube Playlists)
    is_pl_link = is_youtube_playlist_url(target_url)
    resolved_pl_url = target_url
    if not is_pl_link and is_spotify_url(target_url):
        if is_spotify_collection_url(target_url):
            is_pl_link = True
        else:
            resolved_pl_url = await asyncio.to_thread(resolve_spotify_url, target_url)
            is_pl_link = is_spotify_collection_url(resolved_pl_url)

    if is_pl_link:
        pl_status = await message.reply_text(
            f"📋 <b>در حال دریافت لیست ترک‌های {html.escape(platform)}...</b>",
            parse_mode=ParseMode.HTML,
        )
        try:
            pl_data = await downloader.get_playlist_tracks(resolved_pl_url, max_items=80)
            pl_id = uuid.uuid4().hex[:8]
            sender_id = update.effective_user.id if update.effective_user else message.chat.id
            playlist_sessions[pl_id] = {
                **pl_data,
                "owner_id": sender_id,
                "chat_id": message.chat.id,
                "time": time.time(),
            }
            cleanup_expired_sessions()
            pl_text, pl_kb = build_playlist_page(pl_id, page=0)
            await pl_status.edit_text(pl_text, reply_markup=pl_kb, parse_mode=ParseMode.HTML)
        except Exception as pl_err:
            await pl_status.edit_text(
                f"❌ <b>خطا در خواندن پلی‌لیست:</b>\n<code>{html.escape(str(pl_err))}</code>",
                parse_mode=ParseMode.HTML,
            )
        return

    # Show quality selection keyboard for YouTube videos
    if platform == "YouTube" and not is_profile_link:
        session_id = uuid.uuid4().hex[:8]
        sender_id = update.effective_user.id if update.effective_user else message.chat.id
        url_sessions[session_id] = {
            "url": target_url,
            "platform": platform,
            "time": time.time(),
            "user_id": message.chat.id,
            "owner_id": sender_id,
        }
        cleanup_expired_sessions()

        keyboard = InlineKeyboardMarkup([
            [
                InlineKeyboardButton("🎬 480p", callback_data=f"dl:res480:{session_id}"),
                InlineKeyboardButton("🎬 720p", callback_data=f"dl:res720:{session_id}"),
                InlineKeyboardButton("🎬 1080p", callback_data=f"dl:res1080:{session_id}"),
            ],
            [
                InlineKeyboardButton("🎵 صوت MP3", callback_data=f"dl:aud:{session_id}"),
                InlineKeyboardButton("❌ لغو", callback_data=f"dl:can:{session_id}"),
            ],
        ])
        await message.reply_text(
            "🎬 <b>انتخاب کیفیت یوتیوب</b>\n\nکیفیت ویدیو یا فرمت صوتی دلخواه خود را انتخاب کنید:",
            reply_markup=keyboard,
            parse_mode=ParseMode.HTML,
        )
        return

    # Ask Yes/No confirmation for platforms other than Instagram, TikTok, YouTube, Pinterest, Reddit
    if platform not in DIRECT_PLATFORMS and not is_profile_link:
        session_id = uuid.uuid4().hex[:8]
        sender_id = update.effective_user.id if update.effective_user else message.chat.id
        url_sessions[session_id] = {
            "url": target_url,
            "platform": platform,
            "time": time.time(),
            "user_id": message.chat.id,
            "owner_id": sender_id,
        }
        cleanup_expired_sessions()

        keyboard = InlineKeyboardMarkup([
            [
                InlineKeyboardButton("✅ بله، دانلود کن", callback_data=f"dl:confirm:{session_id}"),
                InlineKeyboardButton("❌ خیر، لغو", callback_data=f"dl:can:{session_id}"),
            ]
        ])
        await message.reply_text(
            f"🔗 <b>لینک شناسایی شد ({html.escape(platform)})</b>\n\n"
            f"آیا می‌خواهید ربات این لینک را دانلود کند؟",
            reply_markup=keyboard,
            parse_mode=ParseMode.HTML,
        )
        return

    if is_profile_link:
        status_text = f"👤 <b>در حال دریافت عکس پروفایل از {html.escape(platform)}...</b>"
    elif is_video_link:
        status_text = f"🎬 <b>در حال دریافت ویدیو از {html.escape(platform)}...</b>"
    elif link_type == "gif":
        status_text = f"🎞️ <b>در حال دریافت GIF از {html.escape(platform)}...</b>"
    elif link_type == "image":
        status_text = f"⚡ <b>در حال دریافت تصویر از {html.escape(platform)}...</b>"
    elif platform == "Spotify":
        status_text = "🎵 <b>در حال خواندن اطلاعات آهنگ از Spotify و دریافت از YouTube Music...</b>"
    elif platform == "SoundCloud" or link_type == "audio":
        status_text = f"🎵 <b>در حال دریافت آهنگ از {html.escape(platform)}...</b>"
    elif platform == "GetComics":
        status_text = "📚 <b>در حال دریافت اطلاعات و لینک کمیک از GetComics...</b>"
    elif link_type == "document":
        status_text = f"📦 <b>در حال دانلود فایل از {html.escape(platform)}...</b>"
    elif link_type == "article":
        status_text = f"📰 <b>در حال دریافت مقاله از {html.escape(platform)}...</b>"
    else:
        status_text = f"⚡ <b>در حال اتصال به {html.escape(platform)}...</b>"

    status_msg = await message.reply_text(
        status_text,
        parse_mode=ParseMode.HTML,
    )
    sender_id = update.effective_user.id if update.effective_user else message.chat.id
    dispatch_action = "audio" if (not is_profile_link and (platform in ("Spotify", "SoundCloud") or link_type == "audio")) else "media"
    await execute_download(
        chat_id=message.chat.id,
        status_msg=status_msg,
        target_url=target_url,
        platform=platform,
        action=dispatch_action,
        context=context,
        owner_id=sender_id,
        chat_username=getattr(message.chat, "username", None) or getattr(update.effective_user, "username", None),
    )


async def button_callback_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle callback queries (quality selection, MP3 extraction, admin contact, help, and stats)."""
    query = update.callback_query
    if not query or not query.data:
        return

    data = query.data
    user = update.effective_user
    user_id = user.id if user else 0

    if data == "check_membership":
        if await require_channel_membership(update, context):
            await query.answer("✅ عضویت تایید شد! خوش آمدید.", show_alert=True)
            await start_command(update, context)
        else:
            channel_name = config.FORCE_SUB_CHANNEL or ""
            await query.answer(f"لطفاً ابتدا عضو کانال {channel_name} شوید و دوباره امتحان کنید.", show_alert=True)
        return

    # Inline Mode callback works without chat object, handle before check_user_auth's group checks
    if data.startswith("il:go:"):
        tok = data.split(":", 2)[2]
        if not is_inline_mode_enabled() and not is_bot_admin(user):
            await query.answer("🔴 حالت Inline غیرفعال است.", show_alert=True)
            return
        if not query.inline_message_id:
            await query.answer("⚠️ شناسه پیام Inline یافت نشد.", show_alert=True)
            return
        await query.answer("⏳ دانلود شروع شد...")
        asyncio.create_task(fulfill_inline_download(tok, query.inline_message_id, user, context))
        return

    if not await check_user_auth(update, context):
        return

    # Admin Panel & Group Management callbacks (adm:*)
    if data.startswith("adm:"):
        if not is_bot_admin(user):
            await query.answer("⛔ این پنل مخصوص ادمین ربات است.", show_alert=True)
            return
        parts = data.split(":")
        sub = parts[1] if len(parts) > 1 else "main"
        if sub == "noop":
            await query.answer()
            return
        if sub == "main":
            admin_pending_input.pop(user_id, None)
            await query.answer()
            p_text, p_kb = build_admin_panel_view()
            try:
                await query.edit_message_text(p_text, reply_markup=p_kb, parse_mode=ParseMode.HTML)
            except Exception:
                pass
            return
        if sub == "set" and len(parts) >= 3:
            s_key = parts[2]
            await query.answer()
            s_text, s_kb = build_setting_menu_view(s_key)
            await query.edit_message_text(s_text, reply_markup=s_kb, parse_mode=ParseMode.HTML)
            return
        if sub == "apply" and len(parts) >= 4:
            s_key, s_val = parts[2], parts[3]
            analytics.set_setting(s_key, s_val)
            if s_key == "max_concurrent_downloads":
                get_download_semaphore()
            await query.answer("✅ تنظیمات ذخیره شد!")
            p_text, p_kb = build_admin_panel_view()
            try:
                await query.edit_message_text(p_text, reply_markup=p_kb, parse_mode=ParseMode.HTML)
            except Exception:
                pass
            return
        if sub == "custom" and len(parts) >= 3:
            s_key = parts[2]
            meta = ADMIN_SETTING_META.get(s_key)
            if meta:
                admin_pending_input[user_id] = s_key
                await query.answer()
                await query.edit_message_text(
                    f"✏️ <b>مقدار دلخواه برای {meta['label']}</b>\n\n"
                    f"لطفاً عدد مورد نظر خود را (بر حسب {meta['unit']}؛ عدد <code>0</code> برای نامحدود) در پیام بعدی بفرستید:",
                    reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("❌ انصراف", callback_data="adm:main")]]),
                    parse_mode=ParseMode.HTML,
                )
            return
        if sub == "toggle" and len(parts) >= 3:
            s_key = parts[2]
            cur = analytics.get_setting_bool(s_key, s_key in ("inline_enabled", "premium_emojis"))
            analytics.set_setting(s_key, not cur)
            await query.answer("✅ وضعیت تغییر کرد!")
            p_text, p_kb = build_admin_panel_view()
            try:
                await query.edit_message_text(p_text, reply_markup=p_kb, parse_mode=ParseMode.HTML)
            except Exception:
                pass
            return
        if sub == "groups":
            pg = int(parts[2]) if len(parts) >= 3 and parts[2].isdigit() else 0
            await query.answer()
            g_text, g_kb = build_groups_menu_view(pg)
            try:
                await query.edit_message_text(g_text, reply_markup=g_kb, parse_mode=ParseMode.HTML)
            except Exception:
                pass
            return
        if sub == "gtog" and len(parts) >= 4:
            try:
                target_cid = int(parts[2])
                pg = int(parts[3]) if parts[3].isdigit() else 0
                new_st = analytics.toggle_group_enabled(target_cid)
                await query.answer("🟢 گروه فعال شد!" if new_st else "🔴 گروه غیرفعال شد!")
                g_text, g_kb = build_groups_menu_view(pg)
                await query.edit_message_text(g_text, reply_markup=g_kb, parse_mode=ParseMode.HTML)
            except Exception:
                await query.answer("خطا در تغییر وضعیت گروه.", show_alert=True)
            return
        return

    # GetComics multi-volume / multi-part picker callbacks (gc:*)
    if data.startswith("gc:"):
        parts = data.split(":")
        sub = parts[1] if len(parts) > 1 else ""
        gc_id = parts[2] if len(parts) > 2 else ""
        if sub == "noop":
            await query.answer()
            return
        gc_sess = getcomics_sessions.get(gc_id)
        if not gc_sess:
            await query.answer("⚠️ مهلت این لیست تمام شده است.", show_alert=True)
            return
        owner_id = gc_sess.get("owner_id")
        if owner_id and user_id != owner_id and not is_bot_admin(user):
            await query.answer("⛔ فقط فرستنده لینک یا ادمین می‌تواند از این لیست انتخاب کند.", show_alert=True)
            return
        if sub == "close":
            getcomics_sessions.pop(gc_id, None)
            await query.answer("بسته شد.")
            try:
                if query.message and query.message.photo:
                    await query.edit_message_caption("📚 <i>لیست GetComics بسته شد.</i>", parse_mode=ParseMode.HTML)
                else:
                    await query.edit_message_text("📚 <i>لیست GetComics بسته شد.</i>", parse_mode=ParseMode.HTML)
            except Exception:
                pass
            return
        if sub == "pg" and len(parts) >= 4 and parts[3].isdigit():
            pg = int(parts[3])
            await query.answer()
            gc_text, gc_kb = build_getcomics_picker_page(gc_id, page=pg)
            try:
                if query.message and query.message.photo:
                    await query.edit_message_caption(gc_text[:1020], reply_markup=gc_kb, parse_mode=ParseMode.HTML)
                else:
                    await query.edit_message_text(gc_text[:4090], reply_markup=gc_kb, parse_mode=ParseMode.HTML)
            except Exception:
                pass
            return
        if sub == "dl" and len(parts) >= 4 and parts[3].isdigit():
            idx = int(parts[3])
            items = gc_sess.get("items") or []
            if idx < 0 or idx >= len(items):
                await query.answer("آیتم یافت نشد.", show_alert=True)
                return
            if not await check_user_download_quota(update, context):
                return
            itm = items[idx]
            itm_label = itm.get("label") or f"Part {idx + 1}"
            full_title = f"{gc_sess.get('title', 'GetComics')} - {itm_label}"
            cands = [itm["url"]] + list(itm.get("mirrors") or [])
            await query.answer(f"⏳ {itm_label[:30]}")
            st_msg = await query.message.reply_text(
                f"📚 <b>در حال دانلود «{html.escape(itm_label[:60])}» از GetComics...</b>",
                parse_mode=ParseMode.HTML,
            )
            chat_id = update.effective_chat.id
            chat_uname = getattr(update.effective_chat, "username", None) or getattr(user, "username", None)
            dir_path = None
            try:
                loop = asyncio.get_running_loop()
                tracker = ProgressTracker(st_msg, loop, "GetComics")
                sem = get_download_semaphore()
                async with sem:
                    gc_res = await downloader.download_getcomics_item(
                        candidate_urls=cands,
                        title=full_title,
                        referer=gc_sess.get("source_url") or "https://getcomics.org/",
                        cover_url=gc_sess.get("cover_url"),
                        progress_callback=tracker.on_progress,
                    )
                dir_path = gc_res.get("dir_path")
                fp = Path(gc_res["file_path"])
                mb = float(gc_res.get("filesize_mb") or 0)
                cap = (
                    f"{format_media_caption_title(full_title, '📚')}\n\n"
                    f"▫️ <b>پلتفرم:</b> GetComics\n"
                    f"▫️ <b>حجم:</b> {mb:.1f} MB"
                )
                t_file = gc_res.get("thumb_file")
                t_fh = open(t_file, "rb") if (t_file and Path(t_file).exists()) else None
                try:
                    sent_mt = False
                    if not config.LOCAL_BOT_API_URL and is_mtproto_enabled() and mb > MTPROTO_THRESHOLD_MB:
                        sent_mt = await mtproto_upload_file(
                            chat_id=chat_id,
                            file_path=fp,
                            caption=cap,
                            media_kind="document",
                            thumb_path=Path(t_file) if t_file else None,
                            title=full_title,
                            status_msg=st_msg,
                            chat_username=chat_uname,
                        )
                    if not sent_mt:
                        await context.bot.send_chat_action(chat_id=chat_id, action=ChatAction.UPLOAD_DOCUMENT)
                        with open(fp, "rb") as df:
                            await context.bot.send_document(
                                chat_id=chat_id,
                                document=df,
                                thumbnail=t_fh,
                                caption=cap,
                                parse_mode=ParseMode.HTML,
                                read_timeout=600,
                                write_timeout=600,
                            )
                finally:
                    if t_fh:
                        t_fh.close()
                analytics.track_download(chat_id, "GetComics", "document")
                analytics.record_user_daily_usage(user_id or chat_id, mb)
                if chat_id < 0:
                    analytics.track_group_download(chat_id)
                try:
                    await st_msg.delete()
                except Exception:
                    pass
            except Exception as gc_err:
                fallback_kb = InlineKeyboardMarkup([[InlineKeyboardButton("⬇️ دانلود مستقیم از سرور", url=itm["url"])]])
                try:
                    await st_msg.edit_text(
                        f"❌ <b>دانلود مستقیم این جلد ناموفق بود:</b>\n<code>{html.escape(str(gc_err)[:250])}</code>\n\n"
                        f"می‌توانید از دکمه زیر مستقیم دانلود کنید:",
                        reply_markup=fallback_kb,
                        parse_mode=ParseMode.HTML,
                    )
                except Exception:
                    pass
            finally:
                if dir_path:
                    downloader.cleanup(dir_path)
            return
        return

    # Paginated Playlist / Album callbacks (pl:*)
    if data.startswith("pl:"):
        parts = data.split(":")
        sub = parts[1] if len(parts) > 1 else ""
        pl_id = parts[2] if len(parts) > 2 else ""
        if sub == "noop":
            await query.answer()
            return
        pl_sess = playlist_sessions.get(pl_id)
        if not pl_sess:
            await query.answer("⚠️ مهلت این لیست تمام شده است.", show_alert=True)
            return
        owner_id = pl_sess.get("owner_id")
        if owner_id and user_id != owner_id and not is_bot_admin(user):
            await query.answer("⛔ فقط فرستنده لینک یا ادمین می‌تواند از این لیست انتخاب کند.", show_alert=True)
            return
        if sub == "close":
            playlist_sessions.pop(pl_id, None)
            await query.answer("بسته شد.")
            try:
                await query.edit_message_text("📋 <i>لیست پلی‌لیست بسته شد.</i>", parse_mode=ParseMode.HTML)
            except Exception:
                pass
            return
        if sub == "pg" and len(parts) >= 4 and parts[3].isdigit():
            pg = int(parts[3])
            await query.answer()
            pl_text, pl_kb = build_playlist_page(pl_id, page=pg)
            try:
                await query.edit_message_text(pl_text, reply_markup=pl_kb, parse_mode=ParseMode.HTML)
            except Exception:
                pass
            return
        if sub == "dl" and len(parts) >= 4 and parts[3].isdigit():
            t_idx = int(parts[3])
            tracks = pl_sess.get("tracks") or []
            if t_idx < 0 or t_idx >= len(tracks):
                await query.answer("ترک یافت نشد.", show_alert=True)
                return
            if not await check_user_download_quota(update, context):
                return
            tr = tracks[t_idx]
            t_url = tr["url"]
            t_plat = pl_sess.get("platform") or detect_platform(t_url)
            await query.answer(f"⏳ {tr['title'][:30]}")

            if t_plat == "YouTube":
                sid = uuid.uuid4().hex[:8]
                url_sessions[sid] = {
                    "url": t_url,
                    "platform": "YouTube",
                    "time": time.time(),
                    "user_id": update.effective_chat.id,
                    "owner_id": user_id,
                }
                cleanup_expired_sessions()
                yt_kb = InlineKeyboardMarkup([
                    [
                        InlineKeyboardButton("🎬 480p", callback_data=f"dl:res480:{sid}"),
                        InlineKeyboardButton("🎬 720p", callback_data=f"dl:res720:{sid}"),
                        InlineKeyboardButton("🎬 1080p", callback_data=f"dl:res1080:{sid}"),
                    ],
                    [
                        InlineKeyboardButton("🎵 صوت MP3", callback_data=f"dl:aud:{sid}"),
                        InlineKeyboardButton("❌ لغو", callback_data=f"dl:can:{sid}"),
                    ],
                ])
                await query.message.reply_text(
                    f"🎬 <b>{html.escape(tr['title'][:100])}</b>\n\nکیفیت دلخواه خود را انتخاب کنید:",
                    reply_markup=yt_kb,
                    parse_mode=ParseMode.HTML,
                )
            else:
                st_msg = await query.message.reply_text(
                    f"🎵 <b>در حال دریافت «{html.escape(tr['title'][:70])}» از Spotify...</b>",
                    parse_mode=ParseMode.HTML,
                )
                await execute_download(
                    chat_id=update.effective_chat.id,
                    status_msg=st_msg,
                    target_url=t_url,
                    platform=t_plat,
                    action="audio",
                    context=context,
                    owner_id=user_id,
                    chat_username=getattr(update.effective_chat, "username", None) or getattr(user, "username", None),
                )
            return
        return

    # Show Changelog (Admin only)
    if data == "show_changelog":
        if not is_bot_admin(user):
            await query.answer("⛔ این بخش مخصوص ادمین ربات است.", show_alert=True)
            return
        await query.answer()
        await query.message.reply_text(get_changelog_text(), parse_mode=ParseMode.HTML)
        return

    # 1. Open Admin Contact
    if data == "open_admin":
        await query.answer()
        keyboard = [
            [InlineKeyboardButton(f"💬 پیام به {ADMIN_USERNAME}", url=ADMIN_LINK)]
        ]
        await query.message.reply_text(
            f"👑 <b>پشتیبانی و ارتباط با ادمین</b>\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
            f"• <b>تلگرام:</b> <a href=\"{ADMIN_LINK}\">{ADMIN_USERNAME}</a>\n\n"
            "💬 <i>در صورت بروز مشکل یا پیشنهاد، از طریق دکمه زیر پیام بدهید.</i>",
            reply_markup=InlineKeyboardMarkup(keyboard),
            parse_mode=ParseMode.HTML,
            disable_web_page_preview=True,
        )
        return

    # 2. Open Help
    if data == "open_help":
        await query.answer()
        await help_command(update, context)
        return

    # 3. Refresh Analytics Dashboard
    if data == "refresh_stats":
        await query.answer()
        if is_bot_admin(user):
            text = analytics.format_admin_dashboard()
            keyboard = [
                [
                    InlineKeyboardButton("🔄 بروزرسانی آمار", callback_data="refresh_stats"),
                ]
            ]
        else:
            text = analytics.format_public_dashboard()
            keyboard = [
                [
                    InlineKeyboardButton("💬 ارتباط با ادمین", url=ADMIN_LINK),
                ]
            ]

        try:
            await query.edit_message_text(
                text,
                reply_markup=InlineKeyboardMarkup(keyboard),
                parse_mode=ParseMode.HTML,
                disable_web_page_preview=True,
            )
        except Exception:
            pass
        return

    # 4. Inline Cancel Active Download button: cancel_dl:<task_id>
    if data.startswith("cancel_dl:"):
        task_id = data.split(":", 1)[1]
        task_info = active_download_tasks.get(task_id)
        if not task_info:
            await query.answer("این دانلود قبلاً تمام شده یا لغو شده است.", show_alert=True)
            return
        owner_id = task_info.get("owner_id")
        if owner_id and user_id != owner_id and not is_bot_admin(user):
            await query.answer("⛔ فقط فرستنده لینک یا ادمین می‌تواند این دانلود را لغو کند.", show_alert=True)
            return
        task_obj = task_info.get("task")
        if task_obj and not task_obj.done():
            task_obj.cancel()
        active_download_tasks.pop(task_id, None)
        await query.answer("🛑 دانلود لغو شد.")
        try:
            await query.edit_message_text("🛑 <b>دانلود توسط کاربر لغو شد.</b>", parse_mode=ParseMode.HTML)
        except Exception:
            pass
        return

    # 4.8. Twitter/X Video Quality Picker button: twq:<session_id>
    if data.startswith("twq:"):
        sid = data.split(":", 1)[1]
        sess = url_sessions.get(sid)
        if not sess:
            await query.answer("⚠️ مهلت این لینک تمام شده است.", show_alert=True)
            return
        variants = sess.get("video_variants") or []
        await query.answer()
        q_rows = []
        btn_row = []
        seen_lbl = set()
        for v in variants[:4]:
            h = v.get("height") or 0
            lbl = v.get("label") or (f"{h}p" if h else "HD")
            if lbl in seen_lbl:
                continue
            seen_lbl.add(lbl)
            res_target = h if h > 0 else 720
            btn_row.append(InlineKeyboardButton(f"🎬 {lbl}", callback_data=f"dl:res{res_target}:{sid}"))
            if len(btn_row) == 3:
                q_rows.append(btn_row)
                btn_row = []
        if btn_row:
            q_rows.append(btn_row)
        if not q_rows:
            q_rows.append([
                InlineKeyboardButton("🎬 480p", callback_data=f"dl:res480:{sid}"),
                InlineKeyboardButton("🎬 720p", callback_data=f"dl:res720:{sid}"),
                InlineKeyboardButton("🎬 1080p", callback_data=f"dl:res1080:{sid}"),
            ])
        q_rows.append([
            InlineKeyboardButton("🎵 صوت MP3", callback_data=f"dl:aud:{sid}"),
            InlineKeyboardButton("❌ لغو", callback_data=f"dl:can:{sid}"),
        ])
        await query.message.reply_text(
            f"{ui_icon('x')} <b>انتخاب کیفیت ویدیو توییتر (X)</b>\n\nکیفیت دلخواه خود را انتخاب کنید:",
            reply_markup=InlineKeyboardMarkup(q_rows),
            parse_mode=ParseMode.HTML,
        )
        return

    # 5. Download Buttons: format -> dl:<action>:<session_id> or doc_<session_id>
    if data.startswith("doc_"):
        action_tag = "doc"
        session_id = data[4:]
    elif data.startswith("dl:"):
        parts = data.split(":")
        if len(parts) < 3:
            await query.answer()
            return
        action_tag = parts[1]
        session_id = parts[2]
    else:
        await query.answer()
        return

    session = url_sessions.get(session_id)
    if not session:
        await query.answer()
        await query.edit_message_text(
            "⚠️ <i>مهلت این لینک تمام شده است. لطفاً لینک را دوباره ارسال کنید.</i>",
            parse_mode=ParseMode.HTML,
        )
        return

    # Lock quality selection, confirmation & cancel buttons to the original sender (or admin) in groups
    owner_id = session.get("owner_id")
    if owner_id and (action_tag.startswith("res") or action_tag in ("can", "confirm")):
        if user_id != owner_id and not is_bot_admin(user):
            await query.answer("⛔ فقط فرستنده لینک یا ادمین می‌تواند این گزینه را انتخاب کند.", show_alert=True)
            return

    await query.answer()

    # Cancel button
    if action_tag == "can":
        url_sessions.pop(session_id, None)
        await query.edit_message_text("❌ <i>دانلود لغو شد.</i>", parse_mode=ParseMode.HTML)
        return

    target_url = session["url"]
    platform = session["platform"]
    chat_id = update.effective_chat.id

    # Confirmed download for non-core platforms
    if action_tag == "confirm":
        try:
            await query.edit_message_text(
                f"⚡ <b>در حال دانلود از {html.escape(platform)}...</b>",
                parse_mode=ParseMode.HTML,
            )
            status_msg = query.message
        except Exception:
            status_msg = await query.message.reply_text(
                f"⚡ <b>در حال دانلود از {html.escape(platform)}...</b>",
                parse_mode=ParseMode.HTML,
            )
        await execute_download(
            chat_id=chat_id,
            status_msg=status_msg,
            target_url=target_url,
            platform=platform,
            action="media",
            context=context,
            owner_id=user_id,
        )
        return

    # YouTube quality selection (480p, 720p, 1080p)
    if action_tag.startswith("res") and action_tag[3:].isdigit():
        res_val = int(action_tag[3:])
        try:
            await query.edit_message_text(
                f"🎬 <b>در حال دانلود ویدیو از {html.escape(platform)} ({res_val}p)...</b>",
                parse_mode=ParseMode.HTML,
            )
            status_msg = query.message
        except Exception:
            status_msg = await query.message.reply_text(
                f"🎬 <b>در حال دانلود ویدیو از {html.escape(platform)} ({res_val}p)...</b>",
                parse_mode=ParseMode.HTML,
            )
        await execute_download(
            chat_id=chat_id,
            status_msg=status_msg,
            target_url=target_url,
            platform=platform,
            action="media",
            context=context,
            resolution=res_val,
            owner_id=user_id,
            chat_username=getattr(update.effective_chat, "username", None) or getattr(user, "username", None),
        )
        return

    # Audio extraction (MP3)
    if action_tag == "aud":
        status_msg = await query.message.reply_text(
            f"⏳ <b>در حال استخراج فایل صوتی MP3 از {html.escape(platform)}...</b>",
            parse_mode=ParseMode.HTML,
        )
        await execute_download(
            chat_id=chat_id,
            status_msg=status_msg,
            target_url=target_url,
            platform=platform,
            action="audio",
            context=context,
        )

    # Full HD Document delivery (uncompressed)
    elif action_tag == "doc":
        stored_path = session.get("file_path")
        if stored_path and Path(stored_path).exists():
            await context.bot.send_chat_action(chat_id=chat_id, action=ChatAction.UPLOAD_DOCUMENT)
            doc_caption = f"📁 <b>فایل با کیفیت اصلی (بدون فشرده‌سازی)</b>\n▫️ <b>پلتفرم:</b> {html.escape(platform)}"
            doc_kb = get_media_post_keyboard()
            with open(stored_path, "rb") as f:
                await query.message.reply_document(
                    document=f,
                    caption=doc_caption,
                    parse_mode=ParseMode.HTML,
                    reply_markup=doc_kb,
                    read_timeout=300,
                    write_timeout=300,
                )
        else:
            status_msg = await query.message.reply_text(
                f"⏳ <b>در حال دریافت فایل اصلی از {html.escape(platform)}...</b>",
                parse_mode=ParseMode.HTML,
            )
            await execute_download(
                chat_id=chat_id,
                status_msg=status_msg,
                target_url=target_url,
                platform=platform,
                action="media",
                context=context,
                owner_id=user_id,
                force_document=True,
            )


async def audio_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /mp3 and /audio commands to directly extract MP3."""
    if not await check_user_auth(update, context):
        return
    if not await check_user_download_quota(update, context):
        return

    message = update.message
    if not message:
        return

    text = message.text or ""
    urls = find_urls(text)
    if not urls:
        await message.reply_text(
            "💡 <b>نحوه استفاده:</b> <code>/mp3 &lt;لینک&gt;</code>\n"
            "مثال: <code>/mp3 https://youtu.be/dQw4w9WgXcQ</code>",
            parse_mode=ParseMode.HTML,
        )
        return

    remaining = check_user_cooldown(update.effective_user)
    if remaining > 0:
        await message.reply_text(
            f"⏳ لطفاً <b>{remaining} ثانیه</b> صبر کنید و بعد دوباره امتحان کنید.",
            parse_mode=ParseMode.HTML,
        )
        return

    target_url = urls[0]
    platform = detect_platform(target_url)

    # Twitter/X supported

    status_msg = await message.reply_text(
        f"⏳ در حال استخراج صوت MP3 از <b>{html.escape(platform)}</b>...",
        parse_mode=ParseMode.HTML,
    )
    sender_id = update.effective_user.id if update.effective_user else message.chat.id
    await execute_download(
        chat_id=message.chat.id,
        status_msg=status_msg,
        target_url=target_url,
        platform=platform,
        action="audio",
        context=context,
        owner_id=sender_id,
        chat_username=getattr(message.chat, "username", None) or getattr(update.effective_user, "username", None),
    )


async def profile_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /profile, /pfp, and /avatar commands to download HD profile pictures."""
    if not await check_user_auth(update, context):
        return
    if not await check_user_download_quota(update, context):
        return

    message = update.message
    if not message or not message.text:
        return

    parts = message.text.strip().split(maxsplit=1)
    if len(parts) < 2:
        await message.reply_text(
            "👤 <b>دانلودر عکس پروفایل (HD)</b>\n"
            "━━━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
            "💡 <b>مثال‌های استفاده:</b>\n"
            "• <code>/pfp https://instagram.com/cristiano</code>\n"
            "• <code>/pfp instagram cristiano</code>\n"
            "• <code>/pfp @cristiano</code>\n"
            "• <code>/pfp t.me/durov</code>",
            parse_mode=ParseMode.HTML,
            disable_web_page_preview=True,
        )
        return

    remaining = check_user_cooldown(update.effective_user)
    if remaining > 0:
        await message.reply_text(
            f"⏳ لطفاً <b>{remaining} ثانیه</b> صبر کنید و بعد دوباره امتحان کنید.",
            parse_mode=ParseMode.HTML,
        )
        return

    query_str = parts[1].strip()
    parsed = parse_profile_input(query_str)
    if not parsed:
        await message.reply_text(
            "⚠️ <b>پروفایل یا نام کاربری شناسایی نشد.</b>\n\n"
            "مثال: <code>/pfp instagram cristiano</code>",
            parse_mode=ParseMode.HTML,
        )
        return

    platform, username, canonical_url = parsed
    target_url = canonical_url or query_str

    # Twitter/X supported

    status_msg = await message.reply_text(
        f"👤 <b>در حال دریافت عکس پروفایل @{html.escape(username)} از {html.escape(platform)}...</b>",
        parse_mode=ParseMode.HTML,
    )
    await execute_download(
        chat_id=message.chat.id,
        status_msg=status_msg,
        target_url=target_url,
        platform=platform,
        action="media",
        context=context,
    )


async def stop_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /stop and /cancel - Stop current download tasks and clear pending sessions."""
    if not await check_user_auth(update, context):
        return

    user = update.effective_user
    chat_id = update.effective_chat.id

    cancelled = cancel_user_tasks(user.id)
    if chat_id != user.id:
        cancelled += cancel_user_tasks(chat_id)

    cleared_sessions = 0
    to_remove = [sid for sid, d in url_sessions.items() if d.get("user_id") in (user.id, chat_id) or d.get("owner_id") == user.id]
    for sid in to_remove:
        url_sessions.pop(sid, None)
        cleared_sessions += 1

    if cancelled > 0 or cleared_sessions > 0:
        text = (
            "🛑 <b>دانلودها متوقف شدند</b>\n"
            "━━━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
            f"• ⏹️ <b>تسک‌های لغوشده:</b> <code>{cancelled}</code>\n"
            f"• 🗑️ <b>نشست‌های پاک‌شده:</b> <code>{cleared_sessions}</code>"
        )
    else:
        text = (
            "🛑 <b>دانلود فعالی وجود ندارد</b>\n\n"
            "💡 <i>هر زمان آماده بودید لینک جدید ارسال کنید.</i>"
        )

    keyboard = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("📖 راهنما", callback_data="open_help"),
            InlineKeyboardButton("💬 ارتباط با ادمین", url=ADMIN_LINK),
        ]
    ])
    await update.effective_message.reply_text(text, reply_markup=keyboard, parse_mode=ParseMode.HTML)


async def ping_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /ping command: check bot response latency and server status."""
    if not await check_user_auth(update, context):
        return

    start_time = time.time()
    msg = await update.effective_message.reply_text("🏓 <i>در حال بررسی...</i>", parse_mode=ParseMode.HTML)
    latency_ms = int((time.time() - start_time) * 1000)

    sem = get_download_semaphore()
    cur_max_conc = get_max_concurrent_downloads()
    cur_cooldown = get_user_cooldown_seconds()
    active_downloads = cur_max_conc - sem._value if sem else 0

    ping_text = (
        "🏓 <b>پونگ! وضعیت سرور: آنلاین</b>\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
        f"⚡ <b>پینگ:</b> <code>{latency_ms} ms</code>\n"
        f"⏱️ <b>آپتایم:</b> <code>{analytics.format_uptime()}</code>\n"
        f"🔄 <b>دانلودهای فعال:</b> <code>{max(0, active_downloads)} / {cur_max_conc}</code>\n"
        f"🛡️ <b>محدودیت اسپم:</b> <code>{cur_cooldown} ثانیه</code>"
    )
    keyboard = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("📊 آمار", callback_data="refresh_stats"),
            InlineKeyboardButton("💬 ارتباط با ادمین", url=ADMIN_LINK),
        ]
    ])
    await msg.edit_text(ping_text, reply_markup=keyboard, parse_mode=ParseMode.HTML)


async def server_status_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /server and /api - Show Telegram Bot API server status."""
    if not await check_user_auth(update, context):
        return

    is_local = False
    try:
        import local_api_manager
        status = local_api_manager.get_local_api_status()
        is_local = bool(config.LOCAL_BOT_API_URL and status.get("is_running"))
    except Exception:
        is_local = bool(config.LOCAL_BOT_API_URL)

    mtproto_active = (not is_local) and is_mtproto_enabled()
    if is_local:
        mode_title = "🌐 Local Bot API (تا ۲ گیگابایت)"
        status_icon = "🟢 فعال (Local)"
    elif mtproto_active:
        mode_title = "⚡ MTProto Hybrid / Telethon (تک‌پارت تا ۲ گیگابایت)"
        status_icon = "🟢 فعال (MTProto)"
    else:
        mode_title = "☁️ Cloud Telegram API (تا ۵۰ مگابایت)"
        status_icon = "🟡 حالت ابری"

    text = (
        f"🚀 <b>وضعیت سرور API:</b> <code>{status_icon}</code>\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
        f"▫️ <b>حالت فعلی:</b> {mode_title}\n"
        f"▫️ <b>حداکثر حجم هر فایل:</b> <code>{config.MAX_FILE_SIZE_MB:.0f} MB</code>\n"
        f"▫️ <b>تقسیم خودکار ویدیوهای حجیم:</b> <code>{'فعال' if config.AUTO_SPLIT_OVERSIZED_VIDEOS else 'غیرفعال'}</code>\n"
        f"▫️ <b>آدرس سرور:</b> <code>{html.escape(config.LOCAL_BOT_API_URL or 'https://api.telegram.org')}</code>"
    )
    keyboard = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("📊 آمار", callback_data="refresh_stats"),
            InlineKeyboardButton("💬 ارتباط با ادمین", url=ADMIN_LINK),
        ]
    ])
    await update.effective_message.reply_text(text, reply_markup=keyboard, parse_mode=ParseMode.HTML)


async def clean_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /clean and /clearcache - Admin command to purge temporary downloaded files."""
    if not await check_user_auth(update, context):
        return

    user = update.effective_user
    if not is_bot_admin(user):
        await update.effective_message.reply_text(
            "⛔ <b>دسترسی محدود:</b> این دستور مخصوص ادمین ربات است.",
            parse_mode=ParseMode.HTML,
        )
        return

    status_msg = await update.effective_message.reply_text("🧹 <i>در حال پاکسازی فایل‌های موقت...</i>", parse_mode=ParseMode.HTML)

    download_dir = Path(downloader.download_dir)
    freed_bytes = 0
    deleted_files = 0
    deleted_dirs = 0

    if download_dir.exists():
        import shutil
        for item in download_dir.iterdir():
            try:
                if item.is_file():
                    freed_bytes += item.stat().st_size
                    item.unlink()
                    deleted_files += 1
                elif item.is_dir():
                    for sub in item.rglob("*"):
                        if sub.is_file():
                            freed_bytes += sub.stat().st_size
                    shutil.rmtree(item, ignore_errors=True)
                    deleted_dirs += 1
            except Exception as e:
                logger.warning(f"Could not remove {item}: {e}")

    freed_mb = freed_bytes / (1024 * 1024)
    await status_msg.edit_text(
        f"✅ <b>پاکسازی کش انجام شد!</b>\n\n"
        f"• 🗑️ <b>فایل‌های حذف‌شده:</b> <code>{deleted_files}</code>\n"
        f"• 📁 <b>پوشه‌های پاک‌شده:</b> <code>{deleted_dirs}</code>\n"
        f"• 💾 <b>فضای آزادشده:</b> <code>{freed_mb:.2f} MB</code>",
        parse_mode=ParseMode.HTML,
    )


async def cookies_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /cookies - Admin diagnostic command to check YouTube and platform cookies status, or /cookies clear."""
    if not await check_user_auth(update, context):
        return

    user = update.effective_user
    if not is_bot_admin(user):
        await update.message.reply_text(
            "⛔ <b>دسترسی محدود:</b> این دستور مخصوص ادمین ربات است.",
            parse_mode=ParseMode.HTML,
        )
        return

    if context.args:
        arg_lower = context.args[0].lower()
        if arg_lower in ("clear", "delete", "reset", "remove"):
            config.delete_cookies_file()
            await update.message.reply_text(
                "🗑️ <b>کوکی‌ها پاک شدند!</b>\n\n"
                "فایل <code>cookies.txt</code> حذف شد و ربات در حالت بدون کوکی ادامه می‌دهد.",
                parse_mode=ParseMode.HTML,
            )
            return

        raw_text = update.message.text.split(None, 1)[1] if " " in update.message.text else ""
        if raw_text and config.save_cookies_file(raw_text):
            st = config.get_cookies_status()
            await update.message.reply_text(
                f"✅ <b>کوکی‌ها با موفقیت بروزرسانی شدند!</b>\n\n"
                f"• <b>کل کوکی‌ها:</b> <code>{st.get('total_cookies', 0)}</code>\n"
                f"• <b>یوتیوب:</b> <code>{st.get('youtube_cookies', 0)}</code>\n"
                f"• <b>اینستاگرام:</b> <code>{st.get('instagram_cookies', 0)}</code>\n"
                f"• <b>مسیر فایل:</b> <code>{html.escape(str(st.get('path')))}</code>",
                parse_mode=ParseMode.HTML,
            )
            return

    st = config.get_cookies_status()
    api_st = config.get_api_server_info()
    loaded_icon = "✅ فعال" if st.get("loaded") else "⚠️ غیرفعال / ناموجود"
    yt_login_icon = "🔑 لاگین‌شده" if st.get("has_login") else "👤 مهمان"
    ig_login_icon = "🔑 لاگین‌شده" if st.get("has_ig_login") else ("👤 مهمان" if st.get("instagram_cookies", 0) > 0 else "ندارد")
    api_engine_icon = "🚀 Local Bot API" if api_st.get("is_local") else "☁️ Cloud Bot API"

    msg = (
        "🍪 <b>وضعیت کوکی‌ها و سرور</b>\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
        f"🌐 <b>موتور تلگرام:</b> {api_engine_icon}\n"
        f"• <b>سقف حجم فایل:</b> <code>{api_st.get('max_filesize_mb', 50):.0f} MB</code>\n"
        f"• <b>تقسیم خودکار:</b> <code>{'فعال' if api_st.get('auto_split') else 'غیرفعال'}</code>\n\n"
        f"🍪 <b>وضعیت کوکی:</b> {loaded_icon}\n"
        f"• <b>کل کوکی‌ها:</b> <code>{st.get('total_cookies', 0)}</code>\n"
        f"• <b>یوتیوب:</b> <code>{st.get('youtube_cookies', 0)}</code> ({yt_login_icon})\n"
        f"• <b>اینستاگرام:</b> <code>{st.get('instagram_cookies', 0)}</code> ({ig_login_icon})\n"
        f"• <b>مسیر فایل:</b> <code>{html.escape(str(st.get('path') or 'None'))}</code>\n\n"
        "📤 <b>مدیریت کوکی‌ها:</b>\n"
        "۱. فایل <code>cookies.txt</code> را مستقیم اینجا ارسال کنید.\n"
        "۲. برای حذف کوکی: <code>/cookies clear</code>"
    )
    await update.message.reply_text(msg, parse_mode=ParseMode.HTML)


async def admin_document_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Allow admin to send cookies.txt or cookies.json directly to the bot to update authentication."""
    message = update.message
    if not message or not message.document:
        return

    user = update.effective_user
    if not is_bot_admin(user):
        return

    doc = message.document
    filename = (doc.file_name or "").lower()

    if not (filename.endswith((".txt", ".json", ".tsv")) or "cookie" in filename):
        return

    status_msg = await message.reply_text("⏳ <i>در حال پردازش فایل کوکی...</i>", parse_mode=ParseMode.HTML)

    try:
        file = await doc.get_file()
        file_bytes = await file.download_as_bytearray()
        content = file_bytes.decode("utf-8", errors="ignore")

        success = config.save_cookies_file(content)
        if success:
            st = config.get_cookies_status()
            await status_msg.edit_text(
                f"✅ <b>کوکی‌ها با موفقیت ثبت شدند!</b>\n\n"
                f"• <b>کل کوکی‌ها:</b> <code>{st.get('total_cookies', 0)}</code>\n"
                f"• <b>یوتیوب:</b> <code>{st.get('youtube_cookies', 0)}</code>\n"
                f"• <b>اینستاگرام:</b> <code>{st.get('instagram_cookies', 0)}</code>\n"
                f"• <b>مسیر ذخیره:</b> <code>{html.escape(str(st.get('path')))}</code>",
                parse_mode=ParseMode.HTML,
            )
        else:
            await status_msg.edit_text(
                "❌ <b>فایل کوکی نامعتبر است:</b> فرمت Netscape (.txt) یا JSON معتبر پیدا نشد.",
                parse_mode=ParseMode.HTML,
            )
    except Exception as e:
        logger.exception("Error updating cookies from document")
        await status_msg.edit_text(
            f"❌ <b>خطا در پردازش کوکی‌ها:</b> {html.escape(str(e))}",
            parse_mode=ParseMode.HTML,
        )


async def global_error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Log any unhandled exceptions during update processing."""
    logger.error("Exception while handling an update: %s", context.error, exc_info=context.error)


async def post_shutdown(application: Application) -> None:
    """Cleanly close background MTProto session on bot shutdown."""
    await disconnect_mtproto_client()


async def post_init(application: Application) -> None:
    """Register bot commands in Telegram's native command menu."""
    commands = [
        BotCommand("start", "شروع و منوی اصلی"),
        BotCommand("story", "دانلود استوری اینستاگرام"),
        BotCommand("pfp", "دانلود عکس پروفایل HD"),
        BotCommand("mp3", "استخراج فایل صوتی MP3"),
        BotCommand("stop", "توقف دانلودهای فعال"),
        BotCommand("ping", "بررسی وضعیت و پینگ سرور"),
        BotCommand("stats", "مشاهده آمار دانلودها"),
        BotCommand("help", "راهنمای استفاده"),
        BotCommand("about", "درباره ربات"),
        BotCommand("admin", "ارتباط با ادمین"),
    ]
    try:
        await application.bot.set_my_commands(commands)
        logger.info("Telegram command menu successfully registered.")
    except Exception as e:
        logger.warning("Could not register Telegram command menu: %s", e)


class HealthHandler(BaseHTTPRequestHandler):
    """
    Threaded HTTP handler serving:
    - / and /health: cloud health checks & keep-alive pings
    - /card/<id>: OpenGraph HTML cards for unified Telegram Quote/Reply Link Previews
    - /img/<id>.jpg: crisp JPEG images & multi-photo collages for OpenGraph cards
    """

    def do_HEAD(self):
        path = urlparse(self.path).path.rstrip("/") or "/"
        if path.startswith("/img/") and path.endswith(".jpg"):
            cid = path[5:-4]
            img_p = PREVIEW_CARDS_DIR / f"{cid}.jpg"
            if cid.isalnum() and img_p.exists():
                self.send_response(200)
                self.send_header("Content-Type", "image/jpeg")
                self.send_header("Content-Length", str(img_p.stat().st_size))
                self.send_header("Cache-Control", "public, max-age=86400")
                self.end_headers()
                return
            self.send_response(404)
            self.end_headers()
            return
        if path.startswith("/vid/") and path.endswith(".mp4"):
            cid = path[5:-4]
            vid_p = PREVIEW_CARDS_DIR / f"{cid}.mp4"
            if cid.isalnum() and vid_p.exists():
                self.send_response(200)
                self.send_header("Content-Type", "video/mp4")
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Length", str(vid_p.stat().st_size))
                self.send_header("Cache-Control", "public, max-age=86400")
                self.end_headers()
                return
            self.send_response(404)
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8" if path.startswith("/card/") else "text/plain; charset=utf-8")
        self.end_headers()

    def do_GET(self):
        path = urlparse(self.path).path.rstrip("/") or "/"

        # 1. Serve OpenGraph HTML preview card (supports both Photo/Collage and Video/GIF cards)
        if path.startswith("/card/"):
            cid = path[6:].strip("/")
            meta = preview_cards_store.get(cid)
            if not meta:
                self.send_response(404)
                self.send_header("Content-Type", "text/plain; charset=utf-8")
                self.end_headers()
                self.wfile.write(b"Card expired or not found")
                return

            kind = meta.get("kind", "photo")
            site_esc = html.escape(meta.get("site_name", "X (Twitter)"), quote=True)
            title_esc = html.escape(meta.get("title", ""), quote=True)
            desc_esc = html.escape(meta.get("description", ""), quote=True)
            src_esc = html.escape(meta.get("source_url", "https://x.com"), quote=True)
            has_img = bool(meta.get("image_path") and Path(meta["image_path"]).exists())
            img_url = (f"{PUBLIC_BASE_URL}/img/{cid}.jpg" if PUBLIC_BASE_URL else f"/img/{cid}.jpg") if has_img else ""
            w = int(meta.get("width") or 0)
            h = int(meta.get("height") or 0)

            import json as _json
            src_js = _json.dumps(meta.get("source_url", "https://x.com"))
            js_redir = f'<script>window.location.replace({src_js});</script>'

            if kind == "video" and meta.get("video_url"):
                vid_url_esc = html.escape(meta["video_url"], quote=True)
                img_tag = f'<meta property="og:image" content="{html.escape(img_url, quote=True)}">' if img_url else ""
                tw_img_tag = f'<meta name="twitter:image" content="{html.escape(img_url, quote=True)}">' if img_url else ""
                v_dims = (
                    f'<meta property="og:video:width" content="{w}">'
                    f'<meta property="og:video:height" content="{h}">'
                    if (w > 0 and h > 0) else ""
                )
                page_html = (
                    "<!doctype html><html><head><meta charset=\"utf-8\">"
                    f"<title>{title_esc or site_esc}</title>"
                    '<meta property="og:type" content="video.other">'
                    f'<meta property="og:site_name" content="{site_esc}">'
                    f'<meta property="og:title" content="{title_esc}">'
                    + (f'<meta property="og:description" content="{desc_esc}">' if desc_esc else "")
                    + img_tag
                    + f'<meta property="og:video" content="{vid_url_esc}">'
                    + f'<meta property="og:video:secure_url" content="{vid_url_esc}">'
                    + '<meta property="og:video:type" content="video/mp4">'
                    + v_dims
                    + '<meta name="twitter:card" content="player">'
                    + f'<meta name="twitter:title" content="{title_esc}">'
                    + (f'<meta name="twitter:description" content="{desc_esc}">' if desc_esc else "")
                    + tw_img_tag
                    + f'<meta name="twitter:player:stream" content="{vid_url_esc}">'
                    + '<meta name="twitter:player:stream:content_type" content="video/mp4">'
                    + f'</head><body><a href="{src_esc}">Open on X</a>{js_redir}</body></html>'
                ).encode("utf-8")
            else:
                dim_tags = ""
                if w > 0 and h > 0:
                    dim_tags = (
                        f'<meta property="og:image:width" content="{w}">\n'
                        f'<meta property="og:image:height" content="{h}">\n'
                    )
                page_html = (
                    "<!doctype html><html><head><meta charset=\"utf-8\">"
                    f"<title>{title_esc or site_esc}</title>"
                    '<meta property="og:type" content="photo">'
                    f'<meta property="og:site_name" content="{site_esc}">'
                    f'<meta property="og:title" content="{title_esc}">'
                    + (f'<meta property="og:description" content="{desc_esc}">' if desc_esc else "")
                    + f'<meta property="og:image" content="{html.escape(img_url, quote=True)}">'
                    + '<meta property="og:image:type" content="image/jpeg">'
                    + dim_tags
                    + '<meta name="twitter:card" content="summary_large_image">'
                    + f'<meta name="twitter:title" content="{title_esc}">'
                    + (f'<meta name="twitter:description" content="{desc_esc}">' if desc_esc else "")
                    + f'<meta name="twitter:image" content="{html.escape(img_url, quote=True)}">'
                    + f'</head><body><a href="{src_esc}">Open on X</a>{js_redir}</body></html>'
                ).encode("utf-8")

            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(page_html)))
            self.send_header("Cache-Control", "public, max-age=3600")
            self.end_headers()
            self.wfile.write(page_html)
            return

        # 2. Serve OpenGraph JPEG image
        if path.startswith("/img/") and path.endswith(".jpg"):
            cid = path[5:-4]
            img_p = PREVIEW_CARDS_DIR / f"{cid}.jpg"
            if cid.isalnum() and img_p.exists():
                data = img_p.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "image/jpeg")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "public, max-age=86400")
                self.end_headers()
                self.wfile.write(data)
                return
            self.send_response(404)
            self.end_headers()
            return

        # 2.5. Serve local fallback MP4 video with full HTTP Range (206 Partial Content) streaming
        if path.startswith("/vid/") and path.endswith(".mp4"):
            cid = path[5:-4]
            vid_p = PREVIEW_CARDS_DIR / f"{cid}.mp4"
            if not (cid.isalnum() and vid_p.exists()):
                self.send_response(404)
                self.end_headers()
                return
            file_size = vid_p.stat().st_size
            range_hdr = self.headers.get("Range")
            start, end = 0, file_size - 1
            status_code = 200
            if range_hdr and range_hdr.startswith("bytes="):
                try:
                    r_spec = range_hdr[6:].split(",")[0].strip()
                    s_part, e_part = r_spec.split("-", 1)
                    if s_part:
                        start = int(s_part)
                        end = int(e_part) if e_part else file_size - 1
                    else:
                        suffix = int(e_part)
                        start = max(0, file_size - suffix)
                        end = file_size - 1
                    end = min(end, file_size - 1)
                    if start > end or start < 0:
                        self.send_response(416)
                        self.send_header("Content-Range", f"bytes */{file_size}")
                        self.end_headers()
                        return
                    status_code = 206
                except Exception:
                    start, end, status_code = 0, file_size - 1, 200

            length = (end - start) + 1
            self.send_response(status_code)
            self.send_header("Content-Type", "video/mp4")
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(length))
            if status_code == 206:
                self.send_header("Content-Range", f"bytes {start}-{end}/{file_size}")
            self.send_header("Cache-Control", "public, max-age=86400")
            self.end_headers()
            try:
                with open(vid_p, "rb") as vf:
                    vf.seek(start)
                    remaining = length
                    while remaining > 0:
                        chunk = vf.read(min(262144, remaining))
                        if not chunk:
                            break
                        self.wfile.write(chunk)
                        remaining -= len(chunk)
            except (BrokenPipeError, ConnectionResetError):
                pass
            return

        # 3. Default health check
        body = b"OK - Universal Media Downloader Bot is running!\n"
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):
        pass


def start_health_server():
    """Start threaded HTTP server for cloud health checks & OpenGraph preview cards (Altare/Render)."""
    raw_port = os.environ.get("PORT") or os.environ.get("SERVER_PORT") or "8080"
    try:
        port = int(str(raw_port).strip())
    except ValueError:
        port = 8080
    try:
        server = ThreadingHTTPServer(("0.0.0.0", port), HealthHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        if PUBLIC_BASE_URL:
            logger.info("HTTP & OpenGraph Preview server active on port %d (%s)", port, PUBLIC_BASE_URL)
        else:
            logger.info("Health check server active on port %d", port)
    except Exception as e:
        logger.warning("Could not start HTTP server on port %d: %s", port, e)


def main():
    """Start the Telegram Downloader Bot."""
    if not config.TELEGRAM_BOT_TOKEN or config.TELEGRAM_BOT_TOKEN == "your_telegram_bot_token_here":
        print("Error: TELEGRAM_BOT_TOKEN is not configured!")
        return

    start_health_server()
    cleaned = downloader.cleanup_stale_dirs()
    if cleaned:
        logger.info("Cleaned up %d stale temporary download directories on startup.", cleaned)

    try:
        import local_api_manager
        if getattr(config, "AUTO_START_LOCAL_BOT_API", True) and config.TELEGRAM_API_ID and config.TELEGRAM_API_HASH:
            if not local_api_manager.is_server_listening(port=8081):
                if local_api_manager.start_local_bot_api(config.TELEGRAM_API_ID, config.TELEGRAM_API_HASH, port=8081):
                    config.LOCAL_BOT_API_URL = "http://127.0.0.1:8081"
                    config.LOCAL_BOT_API_LOCAL_MODE = True
                    config.MAX_FILE_SIZE_MB = 2000.0
            elif not config.LOCAL_BOT_API_URL:
                config.LOCAL_BOT_API_URL = "http://127.0.0.1:8081"
                config.LOCAL_BOT_API_LOCAL_MODE = True
                config.MAX_FILE_SIZE_MB = 2000.0
    except Exception as e:
        logger.debug("Local Bot API manager skipped: %s", e)

    print("🚀 Initializing Universal Media Downloader Bot...")
    builder = (
        Application.builder()
        .token(config.TELEGRAM_BOT_TOKEN)
        .concurrent_updates(True)
        .read_timeout(1800)
        .write_timeout(1800)
        .connect_timeout(60)
        .pool_timeout(60)
        .post_init(post_init)
        .post_shutdown(post_shutdown)
    )

    if config.LOCAL_BOT_API_URL:
        local_healthy = False
        parsed_u = urlparse(config.LOCAL_BOT_API_URL)
        host = parsed_u.hostname or "localhost"
        port = parsed_u.port or 8081
        try:
            with socket.create_connection((host, port), timeout=1.5):
                local_healthy = True
        except Exception:
            local_healthy = False

        if local_healthy:
            base_url = config.LOCAL_BOT_API_URL.rstrip("/")
            if not base_url.endswith("/bot"):
                bot_base = f"{base_url}/bot"
                file_base = f"{base_url}/file/bot"
            else:
                bot_base = base_url
                file_base = base_url.replace("/bot", "/file/bot")
            builder = builder.base_url(bot_base).base_file_url(file_base)
            if config.LOCAL_BOT_API_LOCAL_MODE:
                builder = builder.local_mode(True)
            print(f"🌐 Local Bot API Server active: {bot_base}")
        else:
            print(f"⚠️ Warning: LOCAL_BOT_API_URL ({config.LOCAL_BOT_API_URL}) is not running. Falling back to Cloud/MTProto mode.")
            config.LOCAL_BOT_API_URL = ""
            config.LOCAL_BOT_API_LOCAL_MODE = False
            config.MAX_FILE_SIZE_MB = 2000.0 if is_mtproto_enabled() else 50.0

    if not config.LOCAL_BOT_API_URL:
        if is_mtproto_enabled():
            config.MAX_FILE_SIZE_MB = 2000.0
            if hasattr(config, "get_max_upload_mb"):
                config.get_max_upload_mb = lambda: 2000.0
            print("⚡ MTProto Hybrid Uploader active (Telethon — Single-part up to 2000 MB).")
        else:
            print(f"☁️ Cloud Telegram API active (Max {config.MAX_FILE_SIZE_MB:.0f} MB).")

    app = builder.build()

    app.add_handler(CommandHandler("start", start_command))
    app.add_handler(CommandHandler("help", help_command))
    app.add_handler(CommandHandler("server", server_status_command))
    app.add_handler(CommandHandler("api", server_status_command))
    app.add_handler(CommandHandler("admin", admin_command))
    app.add_handler(CommandHandler("contact", admin_command))
    app.add_handler(CommandHandler("about", about_command))
    app.add_handler(CommandHandler("changelog", changelog_command))
    app.add_handler(CommandHandler("stats", stats_command))
    app.add_handler(CommandHandler("analytics", stats_command))
    app.add_handler(CommandHandler("stop", stop_command))
    app.add_handler(CommandHandler("cancel", stop_command))
    app.add_handler(CommandHandler("ping", ping_command))
    app.add_handler(CommandHandler("clean", clean_command))
    app.add_handler(CommandHandler("clearcache", clean_command))
    app.add_handler(CommandHandler("broadcast", broadcast_command))
    app.add_handler(CommandHandler("cookies", cookies_command))
    app.add_handler(CommandHandler("cookie", cookies_command))
    app.add_handler(CommandHandler("mp3", audio_command))
    app.add_handler(CommandHandler("audio", audio_command))
    app.add_handler(CommandHandler("pfp", profile_command))
    app.add_handler(CommandHandler("profile", profile_command))
    app.add_handler(CommandHandler("avatar", profile_command))
    app.add_handler(CommandHandler("story", story_command))
    app.add_handler(CommandHandler("stories", story_command))
    app.add_handler(CommandHandler("panel", panel_command))
    app.add_handler(CommandHandler("settings", panel_command))

    app.add_handler(InlineQueryHandler(inline_query_handler))
    app.add_handler(ChosenInlineResultHandler(chosen_inline_result_handler))
    app.add_handler(ChatMemberHandler(my_chat_member_handler, ChatMemberHandler.MY_CHAT_MEMBER))
    app.add_handler(CallbackQueryHandler(button_callback_handler))
    app.add_handler(MessageHandler(filters.Document.ALL & ~filters.COMMAND, admin_document_handler))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, text_handler))
    app.add_error_handler(global_error_handler)

    print(f"✅ Bot is running! Admin: {ADMIN_USERNAME}")
    app.run_polling(drop_pending_updates=True, allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
