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
from http.server import HTTPServer, BaseHTTPRequestHandler
from pathlib import Path
from typing import Optional, Dict, Any, List
from telegram import (
    Update,
    InputMediaPhoto,
    InputMediaVideo,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    BotCommand,
)
from telegram.constants import ChatAction, ParseMode
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    CallbackQueryHandler,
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

# Concurrency limiter to protect host from CPU/memory exhaustion
MAX_CONCURRENT_DOWNLOADS = int(os.getenv("MAX_CONCURRENT_DOWNLOADS", "1"))
download_semaphore: Optional[asyncio.Semaphore] = None

# Anti-spam per-user cooldown (in seconds)
USER_COOLDOWN_SECONDS = int(os.getenv("USER_COOLDOWN_SECONDS", "12"))
user_last_request: Dict[int, float] = {}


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
    if not user or USER_COOLDOWN_SECONDS <= 0 or is_bot_admin(user):
        return 0
    now = time.time()
    last = user_last_request.get(user.id, 0.0)
    elapsed = now - last
    if elapsed < USER_COOLDOWN_SECONDS:
        return max(1, int(round(USER_COOLDOWN_SECONDS - elapsed)))
    user_last_request[user.id] = now
    # Periodic cleanup of old cooldown entries
    if len(user_last_request) > 1000:
        cutoff = now - (USER_COOLDOWN_SECONDS * 2)
        stale = [uid for uid, ts in user_last_request.items() if ts < cutoff]
        for uid in stale:
            user_last_request.pop(uid, None)
    return 0


def get_download_semaphore() -> asyncio.Semaphore:
    """Lazy initialize download semaphore on active event loop."""
    global download_semaphore
    if download_semaphore is None:
        download_semaphore = asyncio.Semaphore(MAX_CONCURRENT_DOWNLOADS)
    return download_semaphore


# Active URL sessions for quick actions
url_sessions: Dict[str, Dict[str, Any]] = {}


def cleanup_expired_sessions() -> None:
    """Purge sessions, completed tasks, and old cooldown records to keep RAM low."""
    now = time.time()
    expired = [sid for sid, data in url_sessions.items() if now - data.get("time", 0) > 1800]
    for sid in expired:
        url_sessions.pop(sid, None)

    done_tids = [
        tid for tid, info in active_download_tasks.items()
        if not info.get("task") or info["task"].done()
    ]
    for tid in done_tids:
        active_download_tasks.pop(tid, None)

    stale_users = [
        uid for uid, ts in user_last_request.items()
        if now - ts > max(300, USER_COOLDOWN_SECONDS * 10)
    ]
    for uid in stale_users:
        user_last_request.pop(uid, None)


# Platforms that proceed directly without Yes/No confirmation
DIRECT_PLATFORMS = {"Instagram", "TikTok", "YouTube", "Pinterest", "Reddit"}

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
    """Authorize user, verify channel membership, and record user activity immediately."""
    user = update.effective_user
    if not user:
        return False

    analytics.track_user(user.id, user.username, user.first_name)

    if not config.is_user_allowed(user.id) and not is_bot_admin(user):
        if update.effective_message:
            await update.effective_message.reply_text(
                f"⛔ <b>دسترسی مجاز نیست</b>\n"
                f"شناسه کاربری شما: <code>{user.id}</code>\n"
                f"ارتباط با ادمین: <a href=\"{ADMIN_LINK}\">{html.escape(ADMIN_USERNAME)}</a>",
                parse_mode=ParseMode.HTML,
            )
        return False

    return await require_channel_membership(update, context)


async def start_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /start command with Persian greeting and quick buttons."""
    if not await check_user_auth(update, context):
        return

    user = update.effective_user
    bot_username = context.bot.username if (context.bot and context.bot.username) else ""
    add_group_url = f"https://t.me/{bot_username}?startgroup=true" if bot_username else None

    welcome_text = (
        f"👋 <b>سلام {html.escape(user.first_name)}!</b>\n\n"
        f"به ربات <b>دانلودر همه‌کاره مدیا</b> خوش آمدید 📥\n"
        f"دانلود ویدیو، عکس، آلبوم و صوت با کیفیت اصلی از "
        f"<b>اینستاگرام، یوتیوب، تیک‌تاک، پینترست، ردیت</b> و صدها سایت دیگر.\n\n"
        f"👥 <b>قابل استفاده در گروه‌ها:</b>\n"
        f"ربات را به گروه اضافه کنید تا هر لینکی که اعضا می‌فرستند به صورت خودکار دانلود و ارسال شود.\n\n"
        f"📌 <b>دستورات سریع:</b>\n"
        f"• <b>ارسال لینک</b> — دانلود خودکار (برای یوتیوب همراه با انتخاب کیفیت 480p / 720p / 1080p)\n"
        f"• <code>/mp3 &lt;لینک&gt;</code> — استخراج فایل صوتی MP3 با کاور\n"
        f"• <code>/pfp &lt;یوزرنیم یا لینک&gt;</code> — دانلود عکس پروفایل با کیفیت HD\n"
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
        "• 🎬 انتخاب کیفیت یوتیوب (480p / 720p / 1080p / MP3) با قفل فرستنده در گروه\n"
        "• 🛡️ سیستم ضداسپم (Cooldown) برای محافظت از رم سرور در گروه‌ها\n"
        "• 🌐 مسیر‌دهی WARP + پشتیبان خودکار Cobalt API و پلاگین PO Token برای یوتیوب\n"
        "• 📸 فعال‌سازی کامل موتور SaveInsta برای دانلود سریع اینستاگرام\n"
        "• 🇮🇷 فارسی‌سازی کامل پیام‌ها و دکمه‌ها"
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

    # Probe video metadata if dimensions or duration are missing
    if media_kind == "video" and (not width or not height or not duration):
        p_w, p_h, p_dur = await asyncio.to_thread(downloader.probe_video_metadata, Path(file_path))
        width = width or p_w or 1280
        height = height or p_h or 720
        duration = duration or p_dur

    attributes = []
    force_document = False
    supports_streaming = False

    if media_kind == "video":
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

                    media = []
                    open_files = []
                    try:
                        for idx, fp in enumerate(file_paths[:10]):
                            fh = open(fp, "rb")
                            open_files.append(fh)
                            item_caption = caption if idx == 0 else None
                            if fp.suffix.lower() in VIDEO_EXTS:
                                media.append(InputMediaVideo(media=fh, caption=item_caption, parse_mode=ParseMode.HTML))
                            else:
                                media.append(InputMediaPhoto(media=fh, caption=item_caption, parse_mode=ParseMode.HTML))

                        try:
                            await context.bot.send_media_group(
                                chat_id=chat_id,
                                media=media,
                                read_timeout=300,
                                write_timeout=300,
                            )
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
                                logger.warning("send_media_group failed with %s; retrying album with quoted caption / compact photos...", e)
                                compact_caption = (
                                    f"{format_media_caption_title(title, '📸', max_len=600)}\n\n"
                                    f"▫️ <b>پلتفرم:</b> {html.escape(platform)}\n"
                                    f"▫️ <b>تعداد:</b> {item_count} فایل"
                                )
                                retry_media = []
                                retry_files = []
                                try:
                                    for idx, fp in enumerate(file_paths[:10]):
                                        fh = open(fp, "rb")
                                        retry_files.append(fh)
                                        c_cap = compact_caption if idx == 0 else None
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

                # 3. Document / ZIP Archive delivery
                elif media_type == "document":
                    await context.bot.send_chat_action(chat_id=chat_id, action=ChatAction.UPLOAD_DOCUMENT)
                    file_path = result["file_path"]
                    caption = (
                        f"{format_media_caption_title(title, '📦')}\n\n"
                        f"▫️ <b>پلتفرم:</b> {html.escape(platform)}\n"
                        f"▫️ <b>حجم:</b> {filesize_mb:.1f} MB"
                    )
                    file_ext = Path(file_path).suffix.lower()
                    is_media_file = file_ext in VIDEO_EXTS or file_ext in (".mp3", ".m4a", ".wav", ".flac", ".ogg", ".opus", ".aac")
                    doc_keyboard = get_media_post_keyboard(vid_session_id if (is_video_link or is_media_file) else None)

                    doc_sent_mtproto = False
                    if not config.LOCAL_BOT_API_URL and is_mtproto_enabled() and filesize_mb > MTPROTO_THRESHOLD_MB:
                        doc_sent_mtproto = await mtproto_upload_file(
                            chat_id=chat_id,
                            file_path=Path(file_path),
                            caption=caption,
                            media_kind="document",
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
                                caption=caption,
                                parse_mode=ParseMode.HTML,
                                reply_markup=doc_keyboard,
                                read_timeout=600,
                                write_timeout=600,
                            )
                        except Exception as e:
                            if "parse entities" in str(e).lower():
                                f.seek(0)
                                plain_caption = f"📦 {title[:100]}\n\n▫️ پلتفرم: {platform}\n▫️ حجم: {filesize_mb:.1f} MB"
                                await context.bot.send_document(
                                    chat_id=chat_id,
                                    document=f,
                                    caption=plain_caption,
                                    reply_markup=doc_keyboard,
                                    read_timeout=600,
                                    write_timeout=600,
                                )
                            else:
                                raise
                    analytics.track_download(chat_id, platform, "document")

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
                                    await context.bot.send_video(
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
                duration = result.get("duration", 0)
                filesize_mb = result.get("filesize_mb", 0)

                thumb_handle = None
                if thumb_file and Path(thumb_file).exists():
                    thumb_handle = open(thumb_file, "rb")

                dur_formatted = format_duration(duration)
                dur_line = f"\n▫️ <b>مدت زمان:</b> {dur_formatted}" if dur_formatted else ""
                plain_dur_line = f"\n▫️ مدت زمان: {dur_formatted}" if dur_formatted else ""

                caption = (
                    f"{format_media_caption_title(title, '🎵')}\n\n"
                    f"▫️ <b>پلتفرم:</b> {html.escape(platform)}\n"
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
                        await context.bot.send_audio(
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

                analytics.track_download(chat_id, platform, "audio")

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


async def text_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Extract links from user messages and trigger media download."""
    message = update.message
    if not message or not message.text:
        return

    text = message.text.strip()
    urls = find_urls(text)
    if not urls:
        return

    target_url = urls[0]
    platform = detect_platform(target_url)

    # Completely ignore X / Twitter links
    if is_twitter_url(target_url) or platform == "X (Twitter)":
        return

    if not await check_user_auth(update, context):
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
    elif link_type == "image":
        status_text = f"⚡ <b>در حال دریافت تصویر از {html.escape(platform)}...</b>"
    elif link_type == "audio":
        status_text = f"⏳ <b>در حال استخراج صوت از {html.escape(platform)}...</b>"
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
    await execute_download(
        chat_id=message.chat.id,
        status_msg=status_msg,
        target_url=target_url,
        platform=platform,
        action="media",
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

    if not await check_user_auth(update, context):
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

    if is_twitter_url(target_url) or platform == "X (Twitter)":
        return

    status_msg = await message.reply_text(
        f"⏳ در حال استخراج صوت MP3 از <b>{html.escape(platform)}</b>...",
        parse_mode=ParseMode.HTML,
    )
    await execute_download(
        chat_id=message.chat.id,
        status_msg=status_msg,
        target_url=target_url,
        platform=platform,
        action="audio",
        context=context,
    )


async def profile_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /profile, /pfp, and /avatar commands to download HD profile pictures."""
    if not await check_user_auth(update, context):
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

    if is_twitter_url(target_url) or platform == "X (Twitter)":
        return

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
    active_downloads = MAX_CONCURRENT_DOWNLOADS - sem._value if sem else 0

    ping_text = (
        "🏓 <b>پونگ! وضعیت سرور: آنلاین</b>\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
        f"⚡ <b>پینگ:</b> <code>{latency_ms} ms</code>\n"
        f"⏱️ <b>آپتایم:</b> <code>{analytics.format_uptime()}</code>\n"
        f"🔄 <b>دانلودهای فعال:</b> <code>{max(0, active_downloads)} / {MAX_CONCURRENT_DOWNLOADS}</code>\n"
        f"🛡️ <b>محدودیت اسپم:</b> <code>{USER_COOLDOWN_SECONDS} ثانیه</code>"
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
    """Simple HTTP handler to satisfy cloud health checks and enable keep-alive pings."""

    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-type", "text/plain; charset=utf-8")
        self.end_headers()
        self.wfile.write(b"OK - Universal Media Downloader Bot is running!\n")

    def log_message(self, format, *args):
        pass


def start_health_server():
    """Start lightweight HTTP server in a daemon thread for cloud hosting (e.g. Render)."""
    port = int(os.environ.get("PORT", "8080"))
    try:
        server = HTTPServer(("0.0.0.0", port), HealthHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        logger.info("Health check server active on port %d", port)
    except Exception as e:
        logger.warning("Could not start health check server on port %d: %s", port, e)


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

    app.add_handler(CallbackQueryHandler(button_callback_handler))
    app.add_handler(MessageHandler(filters.Document.ALL & ~filters.COMMAND, admin_document_handler))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, text_handler))
    app.add_error_handler(global_error_handler)

    print(f"✅ Bot is running! Admin: {ADMIN_USERNAME}")
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
