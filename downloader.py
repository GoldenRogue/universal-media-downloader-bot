import asyncio
import time
import os
import re
import sys
import html
import json
import secrets
import shutil
import tempfile
import logging
import subprocess
import socket
import threading
import http.cookiejar
import math
import uuid
import base64
import urllib.parse
from urllib.parse import quote, unquote, urlparse, parse_qs, urlencode, urlunparse
from pathlib import Path
from typing import Optional, Dict, Any, List, Callable, Tuple
from concurrent.futures import ThreadPoolExecutor

STREAM_CHUNK_SIZE = 524288  # 512 KB streaming buffer for high-throughput downloads

try:
    from PIL import Image, ImageFilter
except ImportError:
    Image = None
    ImageFilter = None

try:
    from bs4 import BeautifulSoup
except ImportError:
    BeautifulSoup = None

try:
    from mutagen.id3 import ID3, TIT2, TPE1, TPE2, TALB, TDRC, TYER, COMM, APIC, ID3NoHeaderError
    MUTAGEN_AVAILABLE = True
except ImportError:
    ID3 = TIT2 = TPE1 = TPE2 = TALB = TDRC = TYER = COMM = APIC = ID3NoHeaderError = None
    MUTAGEN_AVAILABLE = False

try:
    import imageio_ffmpeg
    FFMPEG_EXE = imageio_ffmpeg.get_ffmpeg_exe()
except Exception:
    FFMPEG_EXE = shutil.which("ffmpeg") or "ffmpeg"

try:
    import yt_dlp
except ImportError:
    yt_dlp = None

try:
    from pytubefix import YouTube as PytubeYouTube
except ImportError:
    PytubeYouTube = None

try:
    import requests
except ImportError:
    requests = None

try:
    import instaloader
except ImportError:
    instaloader = None

try:
    from curl_cffi import requests as cffi_requests
except ImportError:
    cffi_requests = None

import config

try:
    from pinterest_downloader import Pinterest
except ImportError:
    Pinterest = None

logger = logging.getLogger(__name__)

# Regex pattern to identify URLs in text
URL_REGEX = re.compile(
    r"(https?://(?:www\.|(?!www))[a-zA-Z0-9][a-zA-Z0-9-]+[a-zA-Z0-9]\.[^\s]{2,}|www\.[a-zA-Z0-9][a-zA-Z0-9-]+[a-zA-Z0-9]\.[^\s]{2,}|https?://[^\s]+)"
)

# Supported platform domains for friendly UI labeling
PLATFORM_DOMAINS = {
    "instagram.com": "Instagram",
    "instagr.am": "Instagram",
    "youtube.com": "YouTube",
    "youtu.be": "YouTube",
    "twitter.com": "X (Twitter)",
    "x.com": "X (Twitter)",
    "t.co": "X (Twitter)",
    "tiktok.com": "TikTok",
    "pinterest.com": "Pinterest",
    "pin.it": "Pinterest",
    "reddit.com": "Reddit",
    "redd.it": "Reddit",
    "facebook.com": "Facebook",
    "fb.watch": "Facebook",
    "fb.com": "Facebook",
    "spotify.com": "Spotify",
    "spotify.link": "Spotify",
    "spoti.fi": "Spotify",
    "soundcloud.com": "SoundCloud",
    "snd.sc": "SoundCloud",
    "diskwala.com": "DiskWala",
    "diskwala.fun": "DiskWala",
    "terabox.com": "TeraBox",
    "teraboxapp.com": "TeraBox",
    "terabox.app": "TeraBox",
    "1024tera.com": "TeraBox",
    "1024terabox.com": "TeraBox",
    "terasharelink.com": "TeraBox",
    "teraboxlink.com": "TeraBox",
    "freeterabox.com": "TeraBox",
    "4funbox.com": "TeraBox",
    "mirrobox.com": "TeraBox",
    "nephobox.com": "TeraBox",
    "momerybox.com": "TeraBox",
    "tibibox.com": "TeraBox",
    "getcomics.org": "GetComics",
    "getcomics.info": "GetComics",
    "getcomics.com": "GetComics",
}

DISKWALA_DOMAINS = (
    "diskwala.com",
    "diskwala.fun",
)

TWITTER_DOMAINS = (
    "twitter.com",
    "x.com",
    "t.co",
)

TERABOX_DOMAINS = (
    "terabox.com",
    "teraboxapp.com",
    "terabox.app",
    "1024tera.com",
    "1024terabox.com",
    "terasharelink.com",
    "teraboxlink.com",
    "freeterabox.com",
    "4funbox.com",
    "mirrobox.com",
    "nephobox.com",
    "momerybox.com",
    "tibibox.com",
)

TIKTOK_DOMAINS = (
    "tiktok.com",
    "tiktokv.com",
    "douyin.com",
)

REDDIT_DOMAINS = (
    "reddit.com",
    "redd.it",
    "v.redd.it",
    "i.redd.it",
    "preview.redd.it",
    "reddit.app.link",
    "redditmedia.com",
    "vxreddit.com",
    "rxddit.com",
)

SPOTIFY_DOMAINS = (
    "open.spotify.com",
    "spotify.com",
    "play.spotify.com",
    "spotify.link",
    "spoti.fi",
)

SOUNDCLOUD_DOMAINS = (
    "soundcloud.com",
    "m.soundcloud.com",
    "on.soundcloud.com",
    "snd.sc",
)

TELEGRAM_DOMAINS = (
    "t.me",
    "telegram.me",
    "telegram.dog",
    "telegram.org",
    "telesco.pe",
)

GETCOMICS_DOMAINS = (
    "getcomics.org",
    "getcomics.info",
    "getcomics.com",
)

GIF_HOST_DOMAINS = (
    "tenor.com",
    "media.tenor.com",
    "giphy.com",
    "media.giphy.com",
    "i.giphy.com",
    "gfycat.com",
    "redgifs.com",
)

VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".flv"}
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp"}
AUDIO_EXTS = {".mp3", ".m4a", ".wav", ".ogg", ".flac", ".aac", ".opus", ".wma"}
DOCUMENT_EXTS = {".zip", ".rar", ".7z", ".tar", ".gz", ".bz2", ".xz", ".pdf", ".apk", ".ipa", ".exe", ".dmg", ".doc", ".docx", ".cbr", ".cbz", ".cb7", ".cbt", ".epub"}

NEWS_DOMAINS = {
    "bbc.com": "BBC News",
    "bbc.co.uk": "BBC News",
    "cnn.com": "CNN",
    "edition.cnn.com": "CNN",
    "nytimes.com": "The New York Times",
    "theguardian.com": "The Guardian",
    "reuters.com": "Reuters",
    "bloomberg.com": "Bloomberg",
    "forbes.com": "Forbes",
    "techcrunch.com": "TechCrunch",
    "theverge.com": "The Verge",
    "wired.com": "Wired",
    "arstechnica.com": "Ars Technica",
    "engadget.com": "Engadget",
    "medium.com": "Medium",
    "substack.com": "Substack",
    "wikipedia.org": "Wikipedia",
    "washingtonpost.com": "The Washington Post",
    "wsj.com": "The Wall Street Journal",
    "aljazeera.com": "Al Jazeera",
    "huffpost.com": "HuffPost",
    "vox.com": "Vox",
    "businessinsider.com": "Business Insider",
    "apnews.com": "Associated Press",
    "cnbc.com": "CNBC",
    "time.com": "Time",
    "nationalgeographic.com": "National Geographic",
    "theatlantic.com": "The Atlantic",
    "economist.com": "The Economist",
    "indiatimes.com": "Times of India",
    "hindustantimes.com": "Hindustan Times",
    "ndtv.com": "NDTV",
    "dawn.com": "DAWN",
}

IMAGE_HOST_DOMAINS = {
    "imgur.com": "Imgur",
    "i.imgur.com": "Imgur",
    "unsplash.com": "Unsplash",
    "images.unsplash.com": "Unsplash",
    "pexels.com": "Pexels",
    "flickr.com": "Flickr",
    "postimg.cc": "PostImage",
    "ibb.co": "ImgBB",
    "i.ibb.co": "ImgBB",
}


def find_urls(text: str) -> List[str]:
    """Extract all URLs from a given message text, including scheme-less domain links."""
    if not text:
        return []
    urls = URL_REGEX.findall(text)
    if not urls:
        # Check for naked domain-based URLs (e.g. instagram.com/..., t.me/..., etc.)
        naked_regex = re.compile(
            r"(?:^|\s)((?:[a-zA-Z0-9-]+\.)+(?:com|net|org|me|be|cc|tv|co|io|in|app)/[^\s]+)",
            re.IGNORECASE,
        )
        for m in naked_regex.finditer(text):
            candidate = m.group(1).strip()
            urls.append("https://" + candidate)
    return urls


def _get_url_host(url: str) -> str:
    """Safely extract lowercase hostname from URL without port."""
    if not url:
        return ""
    try:
        from urllib.parse import urlparse
        if not url.startswith(("http://", "https://")):
            url = "https://" + url
        host = urlparse(url).netloc.lower()
        if ":" in host:
            host = host.split(":")[0]
        return host
    except Exception:
        return ""


INSTAGRAM_RESERVED = {
    "p", "reel", "reels", "tv", "stories", "explore", "accounts", "direct",
    "api", "about", "legal", "developer", "static", "directory", "settings",
    "emails", "download", "graphql", "channel",
}

TWITTER_RESERVED = {
    "status", "statuses", "i", "home", "explore", "notifications", "messages",
    "search", "hashtag", "intent", "settings", "tos", "privacy", "about",
    "login", "signup", "help", "download", "rules",
}

GITHUB_RESERVED = {
    "features", "topics", "collections", "trending", "events", "marketplace",
    "pricing", "settings", "notifications", "search", "about", "contact",
    "security", "login", "join", "pulls", "issues", "orgs", "stars",
    "sponsors", "explore", "site", "customer-stories", "enterprise", "git-guides",
}

TELEGRAM_RESERVED = {
    "joinchat", "c", "share", "addstickers", "addtheme", "s", "iv",
    "proxy", "socks", "contact", "setlanguage", "login",
}

PINTEREST_RESERVED = {
    "pin", "ideas", "search", "today", "settings", "business", "about",
    "newsroom", "careers", "press",
}


def _format_canonical_profile_tuple(platform: str, username: str) -> Tuple[str, str, str]:
    """Helper to return standardized tuple (platform, username, canonical_url) for profile."""
    if platform == "Instagram":
        return ("Instagram", username, f"https://www.instagram.com/{username}/")
    elif platform == "GitHub":
        return ("GitHub", username, f"https://github.com/{username}")
    elif platform == "Telegram":
        return ("Telegram", username, f"https://t.me/{username}")
    elif platform == "X (Twitter)":
        return ("X (Twitter)", username, f"https://x.com/{username}")
    elif platform == "YouTube":
        return ("YouTube", username, f"https://www.youtube.com/@{username}")
    elif platform == "TikTok":
        return ("TikTok", username, f"https://www.tiktok.com/@{username}")
    elif platform == "Reddit":
        return ("Reddit", username, f"https://www.reddit.com/user/{username}")
    elif platform == "Pinterest":
        return ("Pinterest", username, f"https://www.pinterest.com/{username}/")
    elif platform == "Threads":
        return ("Threads", username, f"https://www.threads.net/@{username}")
    return (platform, username, "")


def parse_profile_input(text: str) -> Optional[Tuple[str, str, str]]:
    """
    Parse a profile URL, platform:username identifier, naked domain link, or @handle into:
    (Platform, Username, CanonicalProfileURL).
    Supports Instagram, TikTok, X (Twitter), GitHub, Telegram, YouTube, Reddit, Pinterest, and Threads.
    """
    if not text:
        return None
    raw = text.strip()

    # Check for naked domain links like t.me/durov or instagram.com/cristiano
    known_domains = (
        "instagram.com", "instagr.am", "tiktok.com", "twitter.com",
        "x.com", "github.com", "t.me", "telegram.me", "youtube.com",
        "youtu.be", "reddit.com", "pinterest.com", "threads.net"
    )
    first_segment = raw.split("/")[0].lower()
    is_domain_url = any(first_segment == d or first_segment.endswith("." + d) for d in known_domains)

    # 1. URL pattern parsing
    if raw.startswith(("http://", "https://", "www.")) or "://" in raw or is_domain_url:
        u = raw if "://" in raw else "https://" + raw
        try:
            parsed = urlparse(u)
            host = parsed.netloc.lower()
            if host.startswith("www."):
                host = host[4:]
            path = parsed.path.strip("/")
            parts = [p for p in path.split("/") if p]

            # Instagram
            if host in ("instagram.com", "instagr.am"):
                if len(parts) == 1 and parts[0].lower() not in INSTAGRAM_RESERVED:
                    if re.match(r"^[a-zA-Z0-9._]{1,30}$", parts[0]):
                        return ("Instagram", parts[0], f"https://www.instagram.com/{parts[0]}/")

            # TikTok
            if any(host == d or host.endswith("." + d) for d in ("tiktok.com",)):
                if len(parts) == 1 and parts[0].startswith("@"):
                    u_cand = parts[0][1:]
                    if re.match(r"^[a-zA-Z0-9._]{2,24}$", u_cand):
                        return ("TikTok", u_cand, f"https://www.tiktok.com/@{u_cand}")

            # Twitter / X
            if host in ("twitter.com", "x.com", "mobile.twitter.com"):
                if len(parts) == 1 and parts[0].lower() not in TWITTER_RESERVED:
                    if re.match(r"^[a-zA-Z0-9_]{1,15}$", parts[0]):
                        return ("X (Twitter)", parts[0], f"https://x.com/{parts[0]}")

            # GitHub
            if host == "github.com":
                if len(parts) == 1 and parts[0].lower() not in GITHUB_RESERVED:
                    if re.match(r"^[a-zA-Z0-9-]{1,39}$", parts[0]):
                        return ("GitHub", parts[0], f"https://github.com/{parts[0]}")

            # Telegram
            if host in ("t.me", "telegram.me"):
                if len(parts) == 1 and parts[0].lower() not in TELEGRAM_RESERVED:
                    if re.match(r"^[a-zA-Z0-9_]{5,32}$", parts[0]):
                        return ("Telegram", parts[0], f"https://t.me/{parts[0]}")

            # YouTube
            if any(host == d or host.endswith("." + d) for d in ("youtube.com", "youtu.be")):
                m = re.search(r"/(?:@|c/|channel/|user/)([a-zA-Z0-9._-]+)", parsed.path)
                if m and not any(kw in parsed.path for kw in ("/watch", "/shorts/", "/playlist")):
                    cand = m.group(1)
                    c_url = f"https://www.youtube.com/@{cand}" if not cand.startswith("UC") else f"https://www.youtube.com/channel/{cand}"
                    return ("YouTube", cand, c_url)

            # Pinterest
            if any(host == d or host.endswith("." + d) for d in ("pinterest.com",)):
                if len(parts) == 1 and parts[0].lower() not in PINTEREST_RESERVED:
                    if re.match(r"^[a-zA-Z0-9_-]{1,30}$", parts[0]):
                        return ("Pinterest", parts[0], f"https://www.pinterest.com/{parts[0]}/")

            # Reddit
            if any(host == d or host.endswith("." + d) for d in ("reddit.com",)):
                m = re.search(r"/(?:user|u)/([a-zA-Z0-9_-]{3,20})", parsed.path)
                if m and "/comments/" not in parsed.path:
                    return ("Reddit", m.group(1), f"https://www.reddit.com/user/{m.group(1)}")

            # Threads
            if host == "threads.net":
                m = re.search(r"/@([a-zA-Z0-9._]{1,30})", parsed.path)
                if m and "/post/" not in parsed.path:
                    return ("Threads", m.group(1), f"https://www.threads.net/@{m.group(1)}")
        except Exception:
            pass
        return None

    # 2. Key-value prefix or two words: platform:username or platform username
    prefix_map = {
        "instagram": "Instagram", "ig": "Instagram", "insta": "Instagram",
        "twitter": "X (Twitter)", "x": "X (Twitter)",
        "github": "GitHub", "gh": "GitHub",
        "telegram": "Telegram", "tg": "Telegram",
        "youtube": "YouTube", "yt": "YouTube",
        "tiktok": "TikTok", "tik": "TikTok",
        "reddit": "Reddit",
        "pinterest": "Pinterest", "pin": "Pinterest",
        "threads": "Threads",
    }

    # Pattern: "platform:username" or "platform/username"
    m_sep = re.match(r"^([a-zA-Z]+)[:/](@?[a-zA-Z0-9._-]+)$", raw)
    if m_sep:
        p_name = m_sep.group(1).lower()
        u_name = m_sep.group(2).lstrip("@")
        if p_name in prefix_map:
            plat = prefix_map[p_name]
            return _format_canonical_profile_tuple(plat, u_name)

    # Pattern: "platform username"
    words = raw.split()
    if len(words) == 2 and words[0].lower() in prefix_map:
        plat = prefix_map[words[0].lower()]
        u_name = words[1].lstrip("@")
        return _format_canonical_profile_tuple(plat, u_name)

    # Pattern: "@username" -> Default to Instagram
    if raw.startswith("@") and re.match(r"^@[a-zA-Z0-9._]{1,30}$", raw):
        return ("Instagram", raw[1:], f"https://www.instagram.com/{raw[1:]}/")

    # Pattern: single username like "cristiano" or "torvalds" -> default to Instagram
    if re.match(r"^[a-zA-Z0-9._]{2,30}$", raw) and raw.lower() not in prefix_map:
        return ("Instagram", raw, f"https://www.instagram.com/{raw}/")

    return None


def is_profile_url(url: str) -> bool:
    """Check if given URL corresponds to a user/channel profile page across supported platforms."""
    if not url:
        return False
    # Must have URL-like structure (scheme or domain with slash)
    if not (url.startswith(("http://", "https://", "www.")) or "://" in url or "/" in url):
        return False
    return parse_profile_input(url) is not None


def detect_platform(url: str) -> str:
    """Detect platform or brand name from URL using strict host-level matching."""
    if is_profile_url(url):
        p_info = parse_profile_input(url)
        if p_info:
            return p_info[0]

    host = _get_url_host(url)
    if not host:
        return "Web Video"

    # Specific multi-domain platform groups first (prevents substring conflicts like x.com in terabox.com)
    if any(host == d or host.endswith("." + d) for d in TERABOX_DOMAINS):
        return "TeraBox"
    if any(host == d or host.endswith("." + d) for d in DISKWALA_DOMAINS):
        return "DiskWala"
    if any(host == d or host.endswith("." + d) for d in TWITTER_DOMAINS):
        return "X (Twitter)"
    if any(host == d or host.endswith("." + d) for d in ("instagram.com", "instagr.am")):
        return "Instagram"
    if any(host == d or host.endswith("." + d) for d in ("youtube.com", "youtu.be")):
        return "YouTube"
    if any(host == d or host.endswith("." + d) for d in TIKTOK_DOMAINS):
        return "TikTok"
    if any(host == d or host.endswith("." + d) for d in ("pinterest.com", "pin.it")):
        return "Pinterest"
    if any(host == d or host.endswith("." + d) for d in REDDIT_DOMAINS):
        return "Reddit"
    if any(host == d or host.endswith("." + d) for d in ("facebook.com", "fb.watch", "fb.com")):
        return "Facebook"
    if any(host == d or host.endswith("." + d) for d in GITHUB_DOMAINS):
        return "GitHub"
    if any(host == d or host.endswith("." + d) for d in SPOTIFY_DOMAINS):
        return "Spotify"
    if any(host == d or host.endswith("." + d) for d in SOUNDCLOUD_DOMAINS):
        return "SoundCloud"
    if any(host == d or host.endswith("." + d) for d in GETCOMICS_DOMAINS):
        return "GetComics"
    if any(host == d or host.endswith("." + d) for d in TELEGRAM_DOMAINS):
        return "Telegram"

    for domain, name in PLATFORM_DOMAINS.items():
        if host == domain or host.endswith("." + domain):
            return name

    # News & Editorial outlets
    for domain, name in NEWS_DOMAINS.items():
        if host == domain or host.endswith("." + domain):
            return name

    # Image hosting domains
    for domain, name in IMAGE_HOST_DOMAINS.items():
        if host == domain or host.endswith("." + domain):
            return name

    clean_u = url.split("?")[0].lower()
    ext = Path(clean_u).suffix.lower()
    if ext in VIDEO_EXTS:
        return "Web Video"
    if ext in IMAGE_EXTS:
        return "Image File"
    if ext in AUDIO_EXTS:
        return "Audio File"
    if ext in DOCUMENT_EXTS:
        return "Document File"

    # Fallback to cleanly formatted domain brand name
    parts = host.split(".")
    if len(parts) >= 2:
        sub = parts[-2]
        if sub in ("co", "com", "org", "net", "gov", "edu") and len(parts) >= 3:
            sub = parts[-3]
        return sub.capitalize()

    return "Web Video"


def detect_link_type(url: str) -> str:
    """
    Classify the given URL into a semantic category:
    'profile', 'image', 'video', 'audio', 'document', 'article', 'social', 'cloud', or 'webpage'.
    """
    if not url:
        return "webpage"

    # Profile & Avatar links
    if is_profile_url(url):
        return "profile"

    clean_url = url.split("?")[0].lower()
    host = _get_url_host(url)

    # 0. GetComics comic pages & direct downloads
    if is_getcomics_url(url):
        return "document"

    # 1. Direct file extensions
    ext = Path(clean_url).suffix.lower()
    if ext in (".gif", ".gifv") or any(host == d or host.endswith("." + d) for d in GIF_HOST_DOMAINS):
        return "gif"
    if ext in IMAGE_EXTS:
        return "image"
    if ext in AUDIO_EXTS:
        return "audio"
    if ext in DOCUMENT_EXTS:
        return "document"
    if ext in VIDEO_EXTS or ext in (".m3u8", ".mpd"):
        return "video"

    # 2. Known image hosting or direct photo platforms
    if any(host == d or host.endswith("." + d) for d in ("i.redd.it", "preview.redd.it", "i.imgur.com", "images.unsplash.com", "ibb.co", "i.ibb.co")):
        return "image"

    # 3. Dedicated video platforms
    if any(host == d or host.endswith("." + d) for d in ("youtube.com", "youtu.be", "v.redd.it", "vimeo.com", "dailymotion.com", "twitch.tv", "rumble.com", "bilibili.com")):
        return "video"
    if any(host == d or host.endswith("." + d) for d in TIKTOK_DOMAINS):
        if "/photo/" in clean_url or "/photos/" in clean_url:
            return "image"
        return "video"
    if any(host == d or host.endswith("." + d) for d in ("instagram.com", "instagr.am")) and any(k in clean_url for k in ("/reel/", "/reels/", "/tv/")):
        return "video"
    if "fb.watch" in host or ("facebook.com" in host and "/videos/" in clean_url):
        return "video"
    if "/video/" in clean_url and any(host == d or host.endswith("." + d) for d in REDDIT_DOMAINS):
        return "video"

    # 4. Social media posts (video, image, or album)
    if any(host == d or host.endswith("." + d) for d in TWITTER_DOMAINS):
        return "social"
    if any(host == d or host.endswith("." + d) for d in ("instagram.com", "instagr.am")):
        return "social"
    if any(host == d or host.endswith("." + d) for d in REDDIT_DOMAINS):
        return "social"
    if any(host == d or host.endswith("." + d) for d in ("facebook.com", "fb.watch", "fb.com")):
        return "social"
    if is_pinterest_url(url):
        return "social"

    # 5. Cloud storage
    if any(host == d or host.endswith("." + d) for d in TERABOX_DOMAINS) or any(host == d or host.endswith("." + d) for d in DISKWALA_DOMAINS):
        return "cloud"

    # 6. Repositories and developer archives
    if any(host == d or host.endswith("." + d) for d in GITHUB_DOMAINS) or "gitlab.com" in host:
        return "document"

    # 7. Dedicated audio streaming
    if (
        any(host == d or host.endswith("." + d) for d in SPOTIFY_DOMAINS)
        or any(host == d or host.endswith("." + d) for d in SOUNDCLOUD_DOMAINS)
        or any(host == d or host.endswith("." + d) for d in ("bandcamp.com", "mixcloud.com"))
    ):
        return "audio"

    # 8. Known news and editorial article domains
    if any(host == d or host.endswith("." + d) for d in NEWS_DOMAINS):
        return "article"

    # 9. Path-based article heuristics
    if any(marker in clean_url for marker in ("/news/", "/article/", "/articles/", "/story/", "/blog/", "/posts/", "/entry/")):
        return "article"

    return "webpage"


def is_pinterest_url(url: str) -> bool:
    """Check if URL belongs to Pinterest using host matching."""
    host = _get_url_host(url)
    return any(host == d or host.endswith("." + d) for d in ("pinterest.com", "pin.it"))


def resolve_pinterest_url(url: str) -> str:
    """Resolve shortened pin.it redirects to the canonical pinterest.com URL."""
    host = _get_url_host(url)
    if host == "pin.it" or host.endswith(".pin.it"):
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
            )
        }
        try:
            r = requests.get(url, headers=headers, allow_redirects=True, timeout=10)
            if r.url and "pinterest.com" in r.url:
                return r.url
        except Exception:
            pass
    return url


def is_twitter_url(url: str) -> bool:
    """Check if URL belongs to X / Twitter using host matching."""
    host = _get_url_host(url)
    return any(host == d or host.endswith("." + d) for d in TWITTER_DOMAINS)


def is_instagram_url(url: str) -> bool:
    """Check if URL belongs to Instagram using host matching."""
    host = _get_url_host(url)
    return any(host == d or host.endswith("." + d) for d in ("instagram.com", "instagr.am"))


def extract_instagram_shortcode(url: str) -> Optional[str]:
    """Extract standard Instagram post/reel/tv shortcode from any URL format."""
    if not url:
        return None
    clean = re.sub(r"[?#].*$", "", url.strip()).rstrip("/")
    m = re.search(
        r"(?:instagram\.com|instagr\.am)/(?:(?:share/)?(?:[a-zA-Z0-9_.-]+/)?|)(?:p|reel|reels|tv)/([A-Za-z0-9_-]+)",
        url,
    )
    if m:
        return m.group(1)
    parts = [p for p in clean.split("/") if p]
    for i, seg in enumerate(parts):
        if seg.lower() in ("p", "reel", "reels", "tv") and i + 1 < len(parts):
            cand = parts[i + 1]
            if re.match(r"^[A-Za-z0-9_-]+$", cand):
                return cand
    return None


YOUTUBE_DOMAINS = (
    "youtube.com",
    "youtu.be",
    "music.youtube.com",
    "m.youtube.com",
)


def is_youtube_url(url: str) -> bool:
    """Check if URL belongs to YouTube or YouTube Music."""
    host = _get_url_host(url)
    return any(host == d or host.endswith("." + d) for d in YOUTUBE_DOMAINS)


def normalize_youtube_url(url: str) -> str:
    """Strip noisy tracking parameters from YouTube URLs while preserving video/time identifiers."""
    if not url or not is_youtube_url(url):
        return url
    try:
        if not url.startswith(("http://", "https://")):
            url = "https://" + url
        parsed = urlparse(url)
        host = parsed.netloc.lower()
        qs = parse_qs(parsed.query, keep_blank_values=False)
        keep_keys = ("v", "t", "start", "end", "list", "index")
        cleaned_qs = {k: qs[k] for k in keep_keys if k in qs}
        new_query = urlencode(cleaned_qs, doseq=True)
        return urlunparse((parsed.scheme, host, parsed.path, "", new_query, ""))
    except Exception:
        return url


def extract_youtube_video_id(url: str) -> Optional[str]:
    """Extract the 11-character YouTube video ID from watch, shorts, live, embed, or youtu.be URLs."""
    if not url:
        return None
    try:
        candidate = url if url.startswith(("http://", "https://")) else "https://" + url
        parsed = urlparse(candidate)
        host = parsed.netloc.lower()
        if host.endswith("youtu.be"):
            vid = parsed.path.strip("/").split("/")[0]
            if vid and len(vid) >= 11:
                return vid[:11]
        qs = parse_qs(parsed.query)
        if "v" in qs and qs["v"]:
            return qs["v"][0][:11]
        m = re.search(r"/(?:shorts|live|embed|v)/([A-Za-z0-9_-]{11})", parsed.path)
        if m:
            return m.group(1)
    except Exception:
        pass
    return None


def is_tiktok_url(url: str) -> bool:
    """Check if URL belongs to TikTok."""
    host = _get_url_host(url)
    return any(host == d or host.endswith("." + d) for d in TIKTOK_DOMAINS)


def is_spotify_url(url: str) -> bool:
    """Check if URL belongs to Spotify."""
    host = _get_url_host(url)
    return any(host == d or host.endswith("." + d) for d in SPOTIFY_DOMAINS)


def resolve_spotify_url(url: str) -> str:
    """Resolve shortened spotify.link / spoti.fi URLs to canonical open.spotify.com links."""
    if not url:
        return url
    host = _get_url_host(url)
    if requests and any(host == d or host.endswith("." + d) for d in ("spotify.link", "spoti.fi")):
        try:
            r = requests.get(
                url,
                headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/128.0.0.0 Safari/537.36"},
                allow_redirects=True,
                timeout=10,
            )
            if r.url and "spotify.com" in r.url:
                return r.url
        except Exception:
            pass
    return url


def extract_spotify_track_id(url: str) -> Optional[str]:
    """Extract the 22-character Spotify track ID from open.spotify.com/track/... or /intl-xx/track/..."""
    if not url:
        return None
    m = re.search(r"spotify\.com/(?:intl-[a-zA-Z0-9-]+/)?(?:embed/)?track/([A-Za-z0-9]{22})", url)
    if m:
        return m.group(1)
    m2 = re.search(r"spotify:track:([A-Za-z0-9]{22})", url)
    if m2:
        return m2.group(1)
    return None


def extract_spotify_collection_info(url: str) -> Optional[Tuple[str, str]]:
    """Extract ('playlist'|'album', id) from a Spotify playlist or album URL."""
    if not url:
        return None
    m = re.search(r"spotify\.com/(?:intl-[a-zA-Z0-9-]+/)?(?:embed/)?(playlist|album)/([A-Za-z0-9]{22})", url)
    if m:
        return (m.group(1).lower(), m.group(2))
    m2 = re.search(r"spotify:(playlist|album):([A-Za-z0-9]{22})", url)
    if m2:
        return (m2.group(1).lower(), m2.group(2))
    return None


def is_spotify_collection_url(url: str) -> bool:
    """Return True if URL is a Spotify playlist or album link."""
    return extract_spotify_collection_info(url) is not None


def is_youtube_playlist_url(url: str) -> bool:
    """Return True if URL is a dedicated YouTube playlist page (/playlist?list=...)."""
    if not url or not is_youtube_url(url):
        return False
    try:
        candidate = url if url.startswith(("http://", "https://")) else "https://" + url
        parsed = urlparse(candidate)
        qs = parse_qs(parsed.query)
        if "/playlist" in parsed.path.lower() and qs.get("list"):
            return True
    except Exception:
        pass
    return False


def is_instagram_story_url(url: str) -> bool:
    """Return True if URL points to an Instagram story (/stories/<username>/...)."""
    if not url or not is_instagram_url(url):
        return False
    return bool(re.search(r"(?:instagram\.com|instagr\.am)/stories/([a-zA-Z0-9._]{1,30})", url))


def extract_instagram_story_username(text: str) -> Optional[str]:
    """Extract Instagram username from a story URL, profile URL, @handle, or plain username."""
    if not text:
        return None
    raw = text.strip()
    m_story = re.search(r"(?:instagram\.com|instagr\.am)/stories/([a-zA-Z0-9._]{1,30})", raw)
    if m_story:
        cand = m_story.group(1)
        if cand.lower() not in ("highlights",):
            return cand
    m_prof = re.search(r"(?:instagram\.com|instagr\.am)/([a-zA-Z0-9._]{1,30})(?:/|\?|$)", raw)
    if m_prof:
        cand = m_prof.group(1)
        if cand.lower() not in INSTAGRAM_RESERVED:
            return cand
    cleaned = raw.lstrip("@").strip().strip("/")
    if re.match(r"^[a-zA-Z0-9._]{1,30}$", cleaned) and cleaned.lower() not in INSTAGRAM_RESERVED:
        return cleaned
    return None


def is_soundcloud_url(url: str) -> bool:
    """Check if URL belongs to SoundCloud."""
    host = _get_url_host(url)
    return any(host == d or host.endswith("." + d) for d in SOUNDCLOUD_DOMAINS)


def resolve_soundcloud_url(url: str) -> str:
    """Resolve shortened on.soundcloud.com / snd.sc URLs to canonical soundcloud.com links."""
    if not url:
        return url
    host = _get_url_host(url)
    if requests and any(host == d or host.endswith("." + d) for d in ("on.soundcloud.com", "snd.sc")):
        try:
            r = requests.get(
                url,
                headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/128.0.0.0 Safari/537.36"},
                allow_redirects=True,
                timeout=10,
            )
            if r.url and "soundcloud.com" in r.url:
                return r.url
        except Exception:
            pass
    return url


GITHUB_DOMAINS = (
    "github.com",
    "raw.githubusercontent.com",
)


def is_github_url(url: str) -> bool:
    """Check if URL belongs to GitHub."""
    if not url:
        return False
    host = _get_url_host(url)
    return any(host == d or host.endswith("." + d) for d in GITHUB_DOMAINS)


def is_telegram_url(url: str) -> bool:
    """Check if URL belongs to Telegram (t.me, telegram.me, telegram.dog, etc.)."""
    host = _get_url_host(url)
    return any(host == d or host.endswith("." + d) for d in TELEGRAM_DOMAINS)


def is_getcomics_url(url: str) -> bool:
    """Check if URL belongs to GetComics (getcomics.org / getcomics.info)."""
    host = _get_url_host(url)
    return any(host == d or host.endswith("." + d) for d in GETCOMICS_DOMAINS)


def is_gif_host_url(url: str) -> bool:
    """Check if URL belongs to a dedicated GIF host (Tenor, Giphy, RedGIFs, etc.) or ends in .gif/.gifv."""
    if not url:
        return False
    host = _get_url_host(url)
    clean_u = url.split("?")[0].lower()
    return clean_u.endswith((".gif", ".gifv")) or any(host == d or host.endswith("." + d) for d in GIF_HOST_DOMAINS)


def is_reddit_url(url: str) -> bool:
    """Check if URL belongs to Reddit using host and path matching."""
    if not url:
        return False
    host = _get_url_host(url)
    if any(host == d or host.endswith("." + d) for d in REDDIT_DOMAINS):
        return True
    u_lower = url.lower()
    return any(d in u_lower for d in ("reddit.com", "redd.it", "v.redd.it", "i.redd.it", "preview.redd.it", "reddit.app.link"))


def resolve_reddit_url(url: str) -> str:
    """Resolve shortened /s/, redd.it, or mobile app Reddit share URLs to canonical post URLs."""
    if not url:
        return url
    if not url.startswith(("http://", "https://")):
        url = "https://" + url

    # Never resolve direct media endpoints (v.redd.it, i.redd.it, preview.redd.it)
    host = _get_url_host(url)
    if host in ("v.redd.it", "i.redd.it", "preview.redd.it") or host.endswith((".v.redd.it", ".i.redd.it", ".preview.redd.it")):
        return url

    needs_resolving = (
        "/s/" in url
        or host == "redd.it"
        or (host.endswith(".redd.it") and host not in ("v.redd.it", "i.redd.it", "preview.redd.it"))
        or "reddit.app.link" in url
        or "/sharing/link" in url
    )
    if needs_resolving and requests:
        mobile_ua = (
            "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
            "AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148"
        )
        try:
            r = requests.head(url, headers={"User-Agent": mobile_ua}, allow_redirects=False, timeout=8)
            if r.status_code in (301, 302, 303, 307, 308) and r.headers.get("Location"):
                loc = r.headers["Location"]
                if loc.startswith("/"):
                    loc = f"https://www.reddit.com{loc}"
                if "reddit.com" in loc or "redd.it" in loc or "v.redd.it" in loc:
                    return loc
            elif r.status_code in (403, 405):
                r = requests.get(url, headers={"User-Agent": mobile_ua}, allow_redirects=False, stream=True, timeout=8)
                if r.status_code in (301, 302, 303, 307, 308) and r.headers.get("Location"):
                    loc = r.headers["Location"]
                    if loc.startswith("/"):
                        loc = f"https://www.reddit.com{loc}"
                    if "reddit.com" in loc or "redd.it" in loc or "v.redd.it" in loc:
                        return loc
        except Exception:
            pass
    return url


def extract_v_reddit_id(url_or_text: str) -> Optional[str]:
    """Extract direct v.redd.it or /video/ video ID if present."""
    if not url_or_text:
        return None
    m = re.search(r"(?:v\.redd\.it|/video)(?:/|%2F)([a-zA-Z0-9_-]+)", url_or_text)
    if m:
        vid = m.group(1)
        if vid.lower() not in ("hlsplaylist", "dashplaylist", "dash_1080", "dash_720", "dash_480", "dash_audio"):
            return vid
    return None


def extract_reddit_video_id(url_or_text: str) -> Optional[str]:
    """Extract Reddit video or post ID if present."""
    if not url_or_text:
        return None
    m = re.search(r"(?:v\.redd\.it|/video)(?:/|%2F)([a-zA-Z0-9_-]+)", url_or_text)
    if m:
        return m.group(1)
    m = re.search(r"/comments/([a-zA-Z0-9]+)", url_or_text)
    if m:
        return m.group(1)
    m = re.search(r"(?:://|\b)redd\.it/([a-zA-Z0-9]+)", url_or_text)
    if m:
        return m.group(1)
    return None


def is_terabox_url(url: str) -> bool:
    """Check if URL belongs to TeraBox or any of its mirror domains."""
    host = _get_url_host(url)
    return any(host == d or host.endswith("." + d) for d in TERABOX_DOMAINS)


def is_diskwala_url(url: str) -> bool:
    """Check if URL belongs to DiskWala."""
    host = _get_url_host(url)
    return any(host == d or host.endswith("." + d) for d in DISKWALA_DOMAINS)


def extract_diskwala_id(url: str) -> str:
    """Extract file ID or code from DiskWala URL formats."""
    if not url:
        return ""
    try:
        from urllib.parse import urlparse, parse_qs
        parsed = urlparse(url)
        qs = parse_qs(parsed.query)
        if "id" in qs and qs["id"]:
            return qs["id"][0].strip()
        path = parsed.path.strip("/")
        for prefix in ("app/", "s/", "c/", "file/"):
            if prefix in path:
                return path.split(prefix)[1].split("/")[0].split("?")[0].strip()
        parts = [p for p in path.split("/") if p]
        if parts:
            return parts[-1].split("?")[0].strip()
    except Exception:
        pass
    return ""


def extract_terabox_surl(url: str) -> str:
    """Extract canonical short URL key from any TeraBox link format."""
    from urllib.parse import urlparse, parse_qs
    parsed = urlparse(url)
    qs = parse_qs(parsed.query)
    if "surl" in qs and qs["surl"]:
        surl = qs["surl"][0]
    elif "/s/" in parsed.path:
        surl = parsed.path.split("/s/")[1].split("/")[0].split("?")[0]
    elif "/sharing/link" in parsed.path and "surl" in qs:
        surl = qs["surl"][0]
    else:
        surl = parsed.path.strip("/").split("/")[-1]
    if surl.startswith("1"):
        surl = surl[1:]
    return surl


def render_progress_bar(percent: float, width: int = 10) -> str:
    """Generate an ASCII progress bar, e.g. [██████░░░░] 60%."""
    percent = max(0.0, min(100.0, percent))
    filled = int(round(width * percent / 100))
    bar = "█" * filled + "░" * (width - filled)
    return f"[{bar}] {percent:.0f}%"


class DownloaderError(Exception):
    """Custom exception for download errors."""
    pass


def is_animated_gif_file(file_path: Path) -> bool:
    """Return True if file_path is an animated GIF (or animated WebP) with multiple frames."""
    if not file_path or not file_path.exists() or file_path.stat().st_size < 100:
        return False
    try:
        with open(file_path, "rb") as f:
            header = f.read(16)
    except Exception:
        return False

    is_gif_magic = header.startswith((b"GIF87a", b"GIF89a"))
    is_webp_magic = len(header) >= 12 and header[:4] == b"RIFF" and header[8:12] == b"WEBP"
    if not (is_gif_magic or is_webp_magic or file_path.suffix.lower() == ".gif"):
        return False

    if Image:
        try:
            with Image.open(file_path) as img:
                if getattr(img, "is_animated", False) or getattr(img, "n_frames", 1) > 1:
                    return True
                return False
        except Exception:
            return is_gif_magic
    return is_gif_magic


def sanitize_image_file(image_path: Path) -> Optional[Path]:
    """
    Validate that image_path is a real, decodable image and convert static photos to a standard,
    clean sRGB JPEG. Preserves animated GIFs untouched so Telegram can send them as Animations!
    """
    if not image_path or not image_path.exists() or image_path.stat().st_size < 100:
        return None
    # Preserve animated GIFs without flattening them to static JPEG
    if is_animated_gif_file(image_path):
        try:
            with open(image_path, "rb") as f:
                hdr = f.read(6)
            if hdr.startswith((b"GIF87a", b"GIF89a")) and image_path.suffix.lower() != ".gif":
                gif_target = image_path.with_suffix(".gif")
                image_path.replace(gif_target)
                return gif_target
        except Exception:
            pass
        return image_path
    try:
        if not Image:
            return image_path
        with Image.open(image_path) as img:
            w, h = img.size
            if w <= 10 or h <= 10:
                try:
                    image_path.unlink(missing_ok=True)
                except Exception:
                    pass
                return None
            ratio = max(w / h, h / w)
            if ratio > 20:  # Telegram restricts extreme aspect ratios
                try:
                    image_path.unlink(missing_ok=True)
                except Exception:
                    pass
                return None
            if img.mode != "RGB":
                img = img.convert("RGB")
            target_path = image_path.with_suffix(".jpg")
            clean_path = image_path.with_suffix(".clean.jpg")
            img.save(clean_path, "JPEG", quality=92, optimize=True)
            if target_path != image_path and image_path.exists():
                image_path.unlink(missing_ok=True)
            clean_path.replace(target_path)
            return target_path
    except Exception as e:
        logger.warning(f"Could not sanitize image {image_path}: {e}")
        try:
            image_path.unlink(missing_ok=True)
        except Exception:
            pass
        return None


def enhance_profile_avatar(image_path: Path, min_dimension: int = 1080) -> Path:
    """
    Ensure profile avatar is rendered in high-definition (HD) quality.
    If image resolution is below min_dimension (e.g. low-res thumbnail),
    upscales it using Lanczos resampling and unsharp masking for crisp clarity.
    Saves as JPEG with quality=95 and 4:4:4 chroma subsampling.
    """
    if not image_path.exists() or image_path.stat().st_size == 0:
        return image_path
    if not Image:
        return image_path
    try:
        with Image.open(image_path) as img:
            if img.mode != "RGB":
                img = img.convert("RGB")
            w, h = img.size
            if min(w, h) < min_dimension:
                ratio = min_dimension / float(min(w, h))
                new_w = int(round(w * ratio))
                new_h = int(round(h * ratio))
                resample = getattr(Image, "Resampling", Image).LANCZOS
                img = img.resize((new_w, new_h), resample=resample)
                if ImageFilter:
                    img = img.filter(ImageFilter.UnsharpMask(radius=1.2, percent=120, threshold=2))
            clean_path = image_path.with_suffix(".hd.jpg")
            img.save(clean_path, "JPEG", quality=95, subsampling=0, optimize=True)
            if clean_path != image_path:
                image_path.unlink(missing_ok=True)
                target = image_path.with_suffix(".jpg")
                clean_path.replace(target)
                return target
            return clean_path
    except Exception as e:
        logger.warning(f"Could not enhance profile avatar {image_path}: {e}")
        return image_path


class MediaDownloader:
    """High-performance async media downloader supporting videos, photos, carousels, and audio."""

    def __init__(self, download_dir: Optional[Path] = None):
        if download_dir is None:
            self.download_dir = Path(__file__).resolve().parent / "downloads"
        else:
            self.download_dir = download_dir
        self.download_dir.mkdir(parents=True, exist_ok=True)
        self._getcomics_cf_lock = threading.Lock()
        self._getcomics_cf_state: Dict[str, Any] = {
            "cookies": {},
            "user_agent": "",
            "proxy": "",
            "expires_at": 0.0,
            "solved_at": 0.0,
        }

    @staticmethod
    def _is_mtproto_configured() -> bool:
        """Return True if Telethon is installed and TELEGRAM_API_ID/HASH are configured."""
        if os.getenv("DISABLE_MTPROTO_UPLOAD", "").strip().lower() in ("1", "true", "yes"):
            return False
        api_id_raw = os.getenv("TELEGRAM_API_ID", "").strip() or str(getattr(config, "TELEGRAM_API_ID", "") or "").strip()
        api_hash = os.getenv("TELEGRAM_API_HASH", "").strip() or str(getattr(config, "TELEGRAM_API_HASH", "") or "").strip()
        if not api_id_raw or not api_hash:
            return False
        try:
            if int(api_id_raw) <= 0:
                return False
        except ValueError:
            return False
        try:
            import telethon  # noqa: F401
            return True
        except ImportError:
            return False

    def _get_effective_upload_limit_mb(self) -> float:
        """Return effective single-file upload limit in MB, respecting admin dynamic cap and server ceiling."""
        if getattr(config, "LOCAL_BOT_API_URL", ""):
            ceiling = max(float(getattr(config, "MAX_FILE_SIZE_MB", 2000.0)), 2000.0)
        elif self._is_mtproto_configured():
            ceiling = 2000.0
        elif hasattr(config, "get_max_upload_mb"):
            try:
                ceiling = float(config.get_max_upload_mb())
            except Exception:
                ceiling = float(getattr(config, "MAX_FILE_SIZE_MB", 50.0))
        else:
            ceiling = float(getattr(config, "MAX_FILE_SIZE_MB", 50.0))

        try:
            import analytics as _an
            custom_cap = _an.get_setting_float("max_file_size_mb", 0.0)
            if custom_cap > 0:
                return min(ceiling, custom_cap)
        except Exception:
            pass
        return ceiling

    @staticmethod
    def probe_video_metadata(video_path: Path) -> Tuple[Optional[int], Optional[int], int]:
        """Probe (width, height, duration_sec) from a video file using FFmpeg."""
        width: Optional[int] = None
        height: Optional[int] = None
        duration = 0
        try:
            if not video_path or not video_path.exists():
                return (None, None, 0)
            proc = subprocess.run(
                [FFMPEG_EXE, "-i", str(video_path)],
                stderr=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                text=True,
                timeout=10,
            )
            err = proc.stderr or ""
            m_dur = re.search(r"Duration:\s*(\d+):(\d+):(\d+\.\d+)", err)
            if m_dur:
                h, mn, s = m_dur.groups()
                duration = int(int(h) * 3600 + int(mn) * 60 + float(s))
            m_dim = re.search(r"Video:.*?,\s*(\d{2,5})x(\d{2,5})[\s,\[]", err)
            if m_dim:
                width = int(m_dim.group(1))
                height = int(m_dim.group(2))
        except Exception:
            pass
        return (width, height, duration)

    def cleanup_stale_dirs(self, max_age_seconds: int = 7200) -> int:
        """Remove abandoned temporary download directories older than max_age_seconds."""
        removed = 0
        if not self.download_dir.exists():
            return 0
        now = time.time()
        for item in self.download_dir.iterdir():
            if not item.is_dir():
                continue
            try:
                age = now - item.stat().st_mtime
                if age > max_age_seconds:
                    shutil.rmtree(item, ignore_errors=True)
                    removed += 1
            except Exception:
                pass
        return removed

    @staticmethod
    def _get_js_runtimes() -> Dict[str, Dict[str, Any]]:
        """Detect available JS runtimes (Deno, Bun, QuickJS, Node) for yt-dlp EJS YouTube challenge solving."""
        runtimes: Dict[str, Dict[str, Any]] = {}
        deno_path = shutil.which("deno")
        if not deno_path:
            for cand in (
                Path(sys.executable).parent / "deno",
                Path.home() / ".local" / "bin" / "deno",
                Path.home() / ".deno" / "bin" / "deno",
            ):
                if cand.exists() and os.access(cand, os.X_OK):
                    deno_path = str(cand)
                    break
        if not deno_path:
            try:
                import deno as deno_pkg
                found = deno_pkg.find_deno_bin()
                if found and Path(found).exists():
                    deno_path = str(found)
            except Exception:
                pass
        if deno_path:
            runtimes["deno"] = {"path": deno_path}

        bun_path = shutil.which("bun")
        if bun_path:
            runtimes["bun"] = {"path": bun_path}

        qjs_path = shutil.which("qjs") or shutil.which("quickjs")
        if qjs_path:
            runtimes["quickjs"] = {"path": qjs_path}

        node_path = shutil.which("node")
        if node_path:
            runtimes["node"] = {"path": node_path}
        return runtimes

    def _is_valid_cookie_file(self, path: Optional[Path]) -> bool:
        """Verify that the cookie file exists, is non-empty, and has valid Netscape formatted lines."""
        if not path:
            return False
        try:
            p = Path(path)
            if not p.exists() or p.stat().st_size < 10:
                return False
            with open(p, "r", encoding="utf-8", errors="ignore") as f:
                for line in f:
                    line = line.strip()
                    if not line or line.startswith("#"):
                        continue
                    if len(line.split("\t")) == 7:
                        return True
            return False
        except Exception:
            return False

    def _get_ydl_base_opts(
        self,
        use_cookies: bool = True,
        youtube_clients: Optional[List[str]] = None,
        use_proxy: bool = True,
    ) -> Dict[str, Any]:
        """Base options for yt-dlp with anti-bot bypass configuration and fast streaming."""
        opts = {
            "quiet": True,
            "no_warnings": True,
            "noplaylist": True,
            "concurrent_fragment_downloads": 2,
            "retries": 5,
            "fragment_retries": 5,
            "socket_timeout": 30,
            "restrictfilenames": True,
            "windowsfilenames": True,
            "trim_file_name": 50,
            "ffmpeg_location": FFMPEG_EXE,
            "js_runtimes": self._get_js_runtimes(),
            "remote_components": ["ejs:github"],
            "postprocessor_args": {
                "ffmpeg": ["-movflags", "+faststart"],
            },
        }

        # Use local WARP SOCKS5 proxy if configured and enabled for this attempt
        if use_proxy:
            proxy_url = os.getenv("YTDLP_PROXY", "").strip()
            if not proxy_url and os.getenv("WARP_PRIVATE_KEY", "").strip():
                proxy_url = "socks5://127.0.0.1:40000"
            if proxy_url:
                opts["proxy"] = proxy_url

        # Check for valid cookies file
        cookie_file = getattr(config, "COOKIES_FILE", None)
        has_cookies = False
        if use_cookies and self._is_valid_cookie_file(cookie_file):
            opts["cookiefile"] = str(cookie_file)
            has_cookies = True

        non_web_clients = {"android_vr", "android", "ios", "tv", "tv_samsung", "tv_embedded", "visionos"}
        is_non_web = bool(youtube_clients and all(c in non_web_clients for c in youtube_clients))
        if not is_non_web:
            try:
                from yt_dlp.networking.impersonate import ImpersonateTarget
                opts["impersonate"] = ImpersonateTarget.from_str("chrome")
            except Exception:
                pass

        opts["extractor_args"] = {
            "instagram": {
                "app_id": ["ios", "web"],
            },
        }
        if youtube_clients:
            opts["extractor_args"]["youtube"] = {
                "player_client": youtube_clients,
            }
        elif has_cookies:
            # Use cookie-compatible clients that avoid PO Token / reload errors
            opts["extractor_args"]["youtube"] = {
                "player_client": ["tv", "web_embedded"],
            }
        else:
            # Mobile and web client fallback when running without authentication cookies
            opts["extractor_args"]["youtube"] = {
                "player_client": ["android", "ios", "mweb", "web"],
            }

        return opts

    def _has_audio_stream(self, video_path: Path) -> bool:
        """Check whether a video file contains an audio stream using FFmpeg."""
        try:
            if not video_path or not video_path.exists():
                return False
            proc = subprocess.run(
                [FFMPEG_EXE, "-i", str(video_path)],
                stderr=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                text=True,
                timeout=10,
            )
            return bool(re.search(r"Stream #\d+:\d+.*Audio:", proc.stderr or ""))
        except Exception:
            return False

    def _extract_video_thumbnail(self, video_path: Path, temp_dir: Path) -> Optional[Path]:
        """Extract a crisp preview frame from video using FFmpeg for Telegram."""
        thumb_path = temp_dir / f"thumb_{video_path.stem}.jpg"
        try:
            cmd = [
                FFMPEG_EXE, "-y",
                "-ss", "00:00:01",
                "-i", str(video_path),
                "-vframes", "1",
                "-vf", "scale='min(640,iw)':-2",
                "-q:v", "2",
                str(thumb_path),
            ]
            subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True, timeout=10)
            if thumb_path.exists() and thumb_path.stat().st_size > 0:
                return thumb_path
        except Exception:
            pass
        return None

    def _download_pinterest(self, url: str, temp_dir: Path) -> Dict[str, Any]:
        """Download Pinterest image or video pin using direct extraction or pinterest-downloader."""
        if not Pinterest:
            raise DownloaderError("Pinterest downloader library is not installed.")

        url = resolve_pinterest_url(url)
        p = Pinterest()

        # 1. Try to inspect pin metadata first to extract direct 720p MP4 or high-res photo
        try:
            pin_res = p.get_pin(url)
            if pin_res.get("ok"):
                pin_data = pin_res.get("pin", {})
                title = pin_data.get("title") or pin_data.get("description") or "Pinterest Pin"
                author = pin_res.get("author", {}).get("username") or "Pinterest"

                # Check for direct MP4 video stream
                if pin_data.get("media_type") == "video":
                    formats = (pin_data.get("video") or {}).get("formats") or []
                    mp4_formats = [f for f in formats if ".mp4" in f.get("url", "").lower()]
                    if mp4_formats:
                        p1080 = [f for f in mp4_formats if "1080p" in f.get("url", "").lower() or f.get("quality") in ("V_EXP6", "V_1080P")]
                        p720 = [f for f in mp4_formats if "720p" in f.get("url", "").lower() or f.get("quality") in ("V_EXP7", "V_720P")]
                        best_vid = p1080[0] if p1080 else (p720[0] if p720 else mp4_formats[0])
                        vid_url = best_vid.get("url")
                        if vid_url:
                            vid_path = temp_dir / f"{pin_data.get('id', 'pin')}.mp4"
                            headers = {
                                "User-Agent": (
                                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                                    "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
                                )
                            }
                            resp = requests.get(vid_url, headers=headers, stream=True, timeout=30)
                            if resp.status_code == 200:
                                with open(vid_path, "wb") as f:
                                    for chunk in resp.iter_content(chunk_size=STREAM_CHUNK_SIZE):
                                        if chunk:
                                            f.write(chunk)
                                mb = vid_path.stat().st_size / (1024 * 1024)
                                return {
                                    "type": "video",
                                    "file_path": vid_path,
                                    "file_paths": [vid_path],
                                    "dir_path": temp_dir,
                                    "title": title,
                                    "uploader": author,
                                    "duration": (pin_data.get("video") or {}).get("duration", 0) / 1000,
                                    "thumbnail": (pin_data.get("video") or {}).get("poster"),
                                    "filesize_mb": mb,
                                }
        except Exception as e:
            logger.debug("Direct Pinterest inspection error: %s", e)

        # 2. Download via download_pin
        res = p.download_pin(url, path=str(temp_dir))
        if not res.get("ok"):
            err = res.get("error", {}).get("message") or "Failed to download Pinterest pin"
            raise DownloaderError(f"Pinterest error: {err}")

        downloaded_path = Path(res.get("path"))
        if not downloaded_path.exists():
            files = list(temp_dir.glob("*"))
            if not files:
                raise DownloaderError("No Pinterest file saved.")
            downloaded_path = files[0]

        filesize_mb = downloaded_path.stat().st_size / (1024 * 1024)
        if filesize_mb > self._get_effective_upload_limit_mb():
            raise DownloaderError(f"File is too large for Telegram ({filesize_mb:.1f} MB > {config.MAX_FILE_SIZE_MB:.0f} MB limit).")

        # Strictly determine output type by actual saved file extension
        out_type = "video" if downloaded_path.suffix.lower() in VIDEO_EXTS else "photo"

        return {
            "type": out_type,
            "file_path": downloaded_path,
            "file_paths": [downloaded_path],
            "dir_path": temp_dir,
            "title": "Pinterest Pin",
            "uploader": "Pinterest",
            "duration": 0,
            "thumbnail": None,
            "filesize_mb": filesize_mb,
        }

    def _fetch_twitter_status_json(self, tid: str) -> Optional[Dict[str, Any]]:
        """Fetch structured tweet JSON from fxTwitter / vxTwitter APIs."""
        if not requests or not tid:
            return None
        headers = {
            "User-Agent": "TelegramBot (like TwitterBot)",
            "Accept": "application/json, text/plain, */*",
        }
        endpoints = [
            f"https://api.fxtwitter.com/status/{tid}",
            f"https://api.fxtwitter.com/i/status/{tid}",
            f"https://api.vxtwitter.com/Twitter/status/{tid}",
        ]
        for endpoint in endpoints:
            try:
                resp = requests.get(endpoint, headers=headers, timeout=6.0)
                if resp.status_code == 200:
                    res_json = resp.json()
                    if res_json and isinstance(res_json, dict):
                        return res_json
            except Exception:
                continue
        return None

    def _ensure_telegram_gif_file(self, file_path: Path, temp_dir: Path) -> Path:
        """
        Ensure a GIF/animation file will ALWAYS render as a looping GIF in Telegram's send_animation:
        - Native .gif files are kept as-is (Telegram auto-converts them to animations).
        - .mp4 files with an audio track have audio stripped (-an) so Telegram doesn't turn them into videos.
        - .webm/.mkv/.mov or animated .webp files are converted to silent H.264 MP4 (-an -pix_fmt yuv420p).
        """
        if not file_path or not file_path.exists():
            return file_path
        ext = file_path.suffix.lower()
        try:
            with open(file_path, "rb") as f:
                hdr = f.read(12)
        except Exception:
            hdr = b""

        if hdr.startswith((b"GIF87a", b"GIF89a")):
            if ext != ".gif":
                target = file_path.with_suffix(".gif")
                file_path.replace(target)
                return target
            return file_path

        if ext == ".mp4":
            if not self._has_audio_stream(file_path):
                return file_path
            out_mp4 = temp_dir / f"gif_silent_{uuid.uuid4().hex[:8]}.mp4"
            try:
                cmd = [
                    FFMPEG_EXE, "-y", "-i", str(file_path),
                    "-c:v", "copy", "-an", "-movflags", "+faststart",
                    str(out_mp4),
                ]
                res = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=45)
                if res.returncode == 0 and out_mp4.exists() and out_mp4.stat().st_size > 200:
                    try:
                        file_path.unlink(missing_ok=True)
                    except Exception:
                        pass
                    return out_mp4
            except Exception as e:
                logger.debug("Could not strip audio for GIF mp4: %s", e)
            return file_path

        # Animated WebP or WebM/MKV/MOV -> convert to silent H.264 MP4
        out_mp4 = temp_dir / f"gif_conv_{uuid.uuid4().hex[:8]}.mp4"
        try:
            cmd = [
                FFMPEG_EXE, "-y", "-i", str(file_path),
                "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
                "-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2",
                "-pix_fmt", "yuv420p", "-movflags", "+faststart",
                str(out_mp4),
            ]
            res = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=90)
            if res.returncode == 0 and out_mp4.exists() and out_mp4.stat().st_size > 200:
                try:
                    file_path.unlink(missing_ok=True)
                except Exception:
                    pass
                return out_mp4
        except Exception as e:
            logger.debug("Could not convert animation to MP4: %s", e)
        return file_path

    @staticmethod
    def _extract_twitter_raw_items(tw: Dict[str, Any], root_data: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
        """Extract normalized list of media items (video/gif/photo) from a fxTwitter/vxTwitter tweet dict."""
        media = tw.get("media") or {}
        raw_items: List[Dict[str, Any]] = []

        if isinstance(media, dict) and media.get("all"):
            for it in media.get("all", []):
                c_it = dict(it)
                if str(c_it.get("type") or "").lower() in ("gif", "animated_gif") or "tweet_video" in str(c_it.get("url") or "").lower():
                    c_it["type"] = "gif"
                raw_items.append(c_it)
        elif isinstance(media, dict) and (media.get("videos") or media.get("photos")):
            for v in media.get("videos", []):
                v_item = dict(v)
                v_type_raw = str(v.get("type") or "").lower()
                v_url_raw = str(v.get("url") or "").lower()
                v_item["type"] = "gif" if (v_type_raw in ("gif", "animated_gif") or "tweet_video" in v_url_raw) else "video"
                raw_items.append(v_item)
            for p in media.get("photos", []):
                p_item = dict(p)
                p_item["type"] = "photo"
                raw_items.append(p_item)

        if not raw_items:
            rd = root_data or {}
            extended = rd.get("media_extended") or tw.get("media_extended") or []
            for item in extended:
                itype = item.get("type")
                if itype in ("image", "photo"):
                    raw_items.append({"type": "photo", "url": item.get("url")})
                elif itype in ("video", "gif"):
                    raw_items.append({
                        "type": itype,
                        "url": item.get("url"),
                        "duration": item.get("duration", 0),
                        "thumbnail_url": item.get("thumbnail_url"),
                        "variants": item.get("variants") or item.get("formats"),
                    })

            if not raw_items:
                urls = rd.get("mediaURLs") or tw.get("mediaURLs") or []
                for u in urls:
                    if ".mp4" in str(u).lower():
                        raw_items.append({"type": "video", "url": u})
                    else:
                        raw_items.append({"type": "photo", "url": u})

        return raw_items[:20]

    def _download_twitter_media_list(
        self,
        raw_items: List[Dict[str, Any]],
        tid: str,
        prefix: str,
        temp_dir: Path,
        resolution: Optional[int] = None,
    ) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
        """
        Download a tweet's media items concurrently.
        Returns (downloaded_items, video_quality_variants).
        """
        if not raw_items or not requests:
            return ([], [])

        headers = {
            "User-Agent": "TelegramBot (like TwitterBot)",
            "Accept": "*/*",
        }
        active_limit = self._get_effective_upload_limit_mb()
        upload_limit_mb = 48.0 if active_limit <= 50.0 else (active_limit - 10.0)
        collected_variants: List[Dict[str, Any]] = []

        def _extract_height_from_url(u: str) -> int:
            m_res = re.search(r"/(\d{3,4})x(\d{3,4})/", u or "")
            if m_res:
                return min(int(m_res.group(1)), int(m_res.group(2)))
            return 0

        def _select_video_url(item: Dict[str, Any]) -> str:
            candidates = []
            dur = float(item.get("duration") or 0)
            for src_key in ("formats", "variants"):
                for fmt in item.get(src_key) or []:
                    u = fmt.get("url") or ""
                    if not u or ".m3u8" in u.lower() or fmt.get("container") == "m3u8" or "mpegurl" in (fmt.get("content_type") or "").lower():
                        continue
                    br = int(fmt.get("bitrate") or 0)
                    h = int(fmt.get("height") or 0) or _extract_height_from_url(u)
                    candidates.append({"bitrate": br, "height": h, "url": u})

            # Deduplicate by URL and sort descending by bitrate/height
            seen_u = set()
            uniq = []
            for c in sorted(candidates, key=lambda x: (x["bitrate"], x["height"]), reverse=True):
                if c["url"] not in seen_u:
                    seen_u.add(c["url"])
                    uniq.append(c)

            if uniq and not collected_variants:
                for c in uniq:
                    lbl = f"{c['height']}p" if c["height"] else (f"{max(1, c['bitrate'] // 1000)}k" if c["bitrate"] else "HD")
                    collected_variants.append({"height": c["height"], "bitrate": c["bitrate"], "label": lbl, "url": c["url"]})

            if uniq:
                # If user requested a specific resolution (e.g. 360, 480, 720, 1080)
                if resolution and resolution > 0:
                    matching = [c for c in uniq if c["height"] > 0 and c["height"] <= resolution + 60]
                    if matching:
                        return matching[0]["url"]
                    # Fallback by index tier if heights aren't in URL
                    if resolution <= 480 and len(uniq) >= 2:
                        return uniq[-1]["url"]
                    if resolution <= 720 and len(uniq) >= 3:
                        return uniq[1]["url"]

                if dur > 0:
                    fitting = [
                        c for c in uniq
                        if c["bitrate"] > 0 and ((c["bitrate"] * dur) / (8 * 1024 * 1024)) <= upload_limit_mb
                    ]
                    if fitting:
                        return fitting[0]["url"]
                elif active_limit <= 50.0:
                    safe_cloud = [c for c in uniq if 0 < c["bitrate"] <= 3500000]
                    if safe_cloud:
                        return safe_cloud[0]["url"]
                return uniq[0]["url"]

            u = item.get("url") or ""
            return u if ".m3u8" not in u.lower() else ""

        def _upgrade_twimg_photo_url(u: str) -> str:
            if not u:
                return ""
            if "twimg.com" in u:
                if "name=" in u:
                    u = re.sub(r"name=[a-zA-Z0-9_]+", "name=orig", u)
                else:
                    sep = "&" if "?" in u else "?"
                    u = f"{u}{sep}name=orig"
            return u

        def _dl_one(idx: int, item: Dict[str, Any]) -> Optional[Dict[str, Any]]:
            itype = str(item.get("type") or "").lower()
            raw_u_low = str(item.get("url") or "").lower()
            is_gif = (
                itype in ("gif", "animated_gif", "animation")
                or "tweet_video" in raw_u_low
                or any(
                    "tweet_video" in str(f.get("url") or "").lower()
                    for sk in ("formats", "variants")
                    for f in (item.get(sk) or [])
                )
            )
            is_video = is_gif or (itype == "video") or (".mp4" in raw_u_low)
            if is_video:
                vid_url = _select_video_url(item)
                if not vid_url:
                    return None
                if "tweet_video" in vid_url.lower():
                    is_gif = True
                fpath = temp_dir / f"{prefix}_{tid}_{idx}.mp4"
                try:
                    r = requests.get(vid_url, headers=headers, stream=True, timeout=35)
                    if r.status_code == 200:
                        with open(fpath, "wb") as f:
                            for chunk in r.iter_content(STREAM_CHUNK_SIZE):
                                if chunk:
                                    f.write(chunk)
                        if fpath.exists() and fpath.stat().st_size > 200:
                            if is_gif:
                                fpath = self._ensure_telegram_gif_file(fpath, temp_dir)
                            thumb_f = self._extract_video_thumbnail(fpath, temp_dir)
                            v_w = item.get("width")
                            v_h = item.get("height")
                            v_dur = int(item.get("duration") or 0)
                            if not v_w or not v_h or not v_dur:
                                pw, ph, pdur = self.probe_video_metadata(fpath)
                                v_w = v_w or pw
                                v_h = v_h or ph
                                v_dur = v_dur or pdur
                            return {
                                "idx": idx,
                                "type": "gif" if is_gif else "video",
                                "file": fpath,
                                "direct_url": vid_url,
                                "duration": v_dur,
                                "thumbnail": item.get("thumbnail_url"),
                                "thumb_file": thumb_f,
                                "width": v_w,
                                "height": v_h,
                            }
                except Exception as ve:
                    logger.debug("Twitter video item %d failed: %s", idx, ve)
            else:
                p_url = _upgrade_twimg_photo_url(item.get("url") or "")
                if not p_url:
                    return None
                ext = ".png" if ".png" in p_url.lower() else (".webp" if ".webp" in p_url.lower() else ".jpg")
                fpath = temp_dir / f"{prefix}_{tid}_{idx}{ext}"
                try:
                    r = requests.get(p_url, headers=headers, timeout=20)
                    if r.status_code == 200 and r.content:
                        fpath.write_bytes(r.content)
                        valid_img = sanitize_image_file(fpath)
                        if valid_img:
                            return {
                                "idx": idx,
                                "type": "photo",
                                "file": valid_img,
                                "duration": 0,
                                "thumbnail": p_url,
                                "thumb_file": None,
                            }
                except Exception as pe:
                    logger.debug("Twitter photo item %d failed: %s", idx, pe)
            return None

        downloaded: List[Dict[str, Any]] = []
        if len(raw_items) == 1:
            res = _dl_one(0, raw_items[0])
            if res:
                downloaded.append(res)
        else:
            with ThreadPoolExecutor(max_workers=min(len(raw_items), 5)) as pool:
                futs = [pool.submit(_dl_one, idx, itm) for idx, itm in enumerate(raw_items)]
                for fut in futs:
                    try:
                        res = fut.result()
                        if res:
                            downloaded.append(res)
                    except Exception:
                        pass
            downloaded.sort(key=lambda x: x.get("idx", 0))

        return (downloaded, collected_variants)

    def _download_twitter(
        self,
        url: str,
        temp_dir: Path,
        resolution: Optional[int] = None,
    ) -> Optional[Dict[str, Any]]:
        """
        Comprehensive X (Twitter) extractor supporting:
        - Videos & GIFs (with quality variants for HD quality switcher)
        - Single photos & multi-photo albums (up to 20 photos)
        - Text-only tweets
        - Quote-Tweets (quoting tweet on top + original quoted tweet & media below)
        - Reply-Tweets (parent tweet on top + arrow + reply tweet & media below)
        """
        if not requests:
            return None

        # Resolve shortened t.co links first
        if _get_url_host(url) in ("t.co",):
            try:
                r_redir = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, allow_redirects=True, timeout=8)
                if r_redir.url:
                    url = r_redir.url
            except Exception:
                pass

        m = re.search(r"status(?:es)?/(\d+)", url)
        if not m:
            return None
        tid = m.group(1)

        data = self._fetch_twitter_status_json(tid)
        if not data:
            return None

        try:
            tw = data.get("tweet") or data
            author_obj = tw.get("author") or {}
            author_name = (author_obj.get("name") or data.get("user_name") or "X User").strip()
            author_handle = (author_obj.get("screen_name") or data.get("user_screen_name") or "").strip().lstrip("@")
            tweet_text = (tw.get("text") or data.get("text") or "").strip()
            tweet_url = tw.get("url") or f"https://x.com/{author_handle or 'i'}/status/{tid}"

            # 1. Download main tweet media
            main_raw = self._extract_twitter_raw_items(tw, data)
            main_media, video_variants = self._download_twitter_media_list(
                main_raw, tid, "tw_main", temp_dir, resolution=resolution
            )

            # 2. Extract & download Quote-Tweet (if present)
            quote_info = None
            quote_obj = tw.get("quote")
            if isinstance(quote_obj, dict) and (quote_obj.get("text") or quote_obj.get("media") or quote_obj.get("id")):
                q_auth = quote_obj.get("author") or {}
                q_id = str(quote_obj.get("id") or f"q_{tid}")
                q_handle = (q_auth.get("screen_name") or "").strip().lstrip("@")
                q_raw = self._extract_twitter_raw_items(quote_obj)
                q_media, q_variants = self._download_twitter_media_list(q_raw, q_id, "tw_quote", temp_dir)
                if q_variants and not video_variants:
                    video_variants = q_variants
                quote_info = {
                    "id": q_id,
                    "author_name": (q_auth.get("name") or q_handle or "X User").strip(),
                    "author_handle": q_handle,
                    "text": (quote_obj.get("text") or "").strip(),
                    "url": quote_obj.get("url") or (f"https://x.com/{q_handle or 'i'}/status/{q_id}" if q_id.isdigit() else ""),
                    "media": q_media,
                }

            # 3. Extract & download Parent Tweet if this tweet is a Reply
            parent_info = None
            parent_id = str(tw.get("replying_to_status") or "").strip()
            if parent_id and parent_id.isdigit() and parent_id != tid:
                p_data = self._fetch_twitter_status_json(parent_id)
                if p_data:
                    p_tw = p_data.get("tweet") or p_data
                    p_auth = p_tw.get("author") or {}
                    p_handle = (p_auth.get("screen_name") or p_data.get("user_screen_name") or "").strip().lstrip("@")
                    p_raw = self._extract_twitter_raw_items(p_tw, p_data)
                    p_media, _ = self._download_twitter_media_list(p_raw, parent_id, "tw_parent", temp_dir)
                    parent_info = {
                        "id": parent_id,
                        "author_name": (p_auth.get("name") or p_data.get("user_name") or p_handle or "X User").strip(),
                        "author_handle": p_handle,
                        "text": (p_tw.get("text") or p_data.get("text") or "").strip(),
                        "url": p_tw.get("url") or f"https://x.com/{p_handle or 'i'}/status/{parent_id}",
                        "media": p_media,
                    }

            # Compute total file sizes and primary file path
            all_files: List[Path] = []
            for bucket in (main_media, (quote_info or {}).get("media") or [], (parent_info or {}).get("media") or []):
                for item in bucket:
                    fp = item.get("file")
                    if fp and Path(fp).exists():
                        all_files.append(Path(fp))

            total_mb = sum(f.stat().st_size for f in all_files) / (1024 * 1024) if all_files else 0.0
            primary_file = all_files[0] if all_files else None

            # Handle oversized single video if needed
            active_limit = self._get_effective_upload_limit_mb()
            is_compressed = False
            is_split = False
            if len(main_media) == 1 and main_media[0]["type"] in ("video", "gif"):
                v_file = main_media[0]["file"]
                v_mb = v_file.stat().st_size / (1024 * 1024)
                v_dur = main_media[0].get("duration", 0)
                if v_mb > active_limit:
                    if config.ENABLE_VIDEO_COMPRESSION:
                        comp = self._compress_video_to_fit(v_file, temp_dir, duration=v_dur)
                        if comp and comp.exists():
                            main_media[0]["file"] = comp
                            primary_file = comp
                            total_mb = comp.stat().st_size / (1024 * 1024)
                            is_compressed = True
                    if not is_compressed and config.AUTO_SPLIT_OVERSIZED_VIDEOS:
                        parts = self._split_video_into_parts(
                            v_file,
                            temp_dir,
                            target_part_size_mb=(44.0 if active_limit <= 50.0 else None),
                            duration=v_dur,
                        )
                        if len(parts) > 1:
                            main_media[0]["split_parts"] = parts
                            is_split = True

            return {
                "type": "twitter_post",
                "platform": "X (Twitter)",
                "dir_path": temp_dir,
                "file_path": primary_file,
                "file_paths": all_files,
                "title": tweet_text or f"Tweet by {author_name}",
                "uploader": author_name,
                "author_name": author_name,
                "author_handle": author_handle,
                "tweet_text": tweet_text,
                "tweet_url": tweet_url,
                "tweet_id": tid,
                "main_media": main_media,
                "quote": quote_info,
                "parent": parent_info,
                "video_variants": video_variants,
                "likes": int(tw.get("likes") or 0),
                "retweets": int(tw.get("retweets") or 0),
                "views": int(tw.get("views") or 0),
                "duration": main_media[0].get("duration", 0) if main_media else 0,
                "thumb_file": main_media[0].get("thumb_file") if main_media else None,
                "filesize_mb": total_mb,
                "is_compressed": is_compressed,
                "is_split": is_split,
            }
        except Exception as e:
            logger.warning("Error in Twitter extraction: %s", e)

        return None

    @staticmethod
    def _is_cloudflare_challenge(
        status_code: int,
        text: str = "",
        headers: Optional[Dict[str, Any]] = None,
    ) -> bool:
        """Detect Cloudflare Managed Challenge / Turnstile / 403 JS challenge responses."""
        hdrs = {str(k).lower(): str(v).lower() for k, v in (headers or {}).items()}
        if hdrs.get("cf-mitigated") == "challenge":
            return True
        low_text = (text or "")[:12000].lower()
        cf_markers = (
            "just a moment...",
            "just a moment",
            "attention required! | cloudflare",
            "cf-browser-verification",
            "cdn-cgi/challenge-platform",
            "challenge-platform",
            "window._cf_chl_opt",
            "_cf_chl_opt",
            "challenges.cloudflare.com/turnstile",
            "enable javascript and cookies to continue",
            "checking your browser before accessing",
        )
        if any(m in low_text for m in cf_markers):
            return True
        if status_code in (403, 429, 503) and "cloudflare" in hdrs.get("server", ""):
            return True
        return False

    @staticmethod
    def _get_getcomics_proxy() -> str:
        """Return explicit proxy URL for GetComics if configured via GETCOMICS_PROXY."""
        return os.getenv("GETCOMICS_PROXY", "").strip()

    @staticmethod
    def _get_warp_socks_proxy() -> str:
        """Return local wireproxy WARP SOCKS5 URL if WARP_PRIVATE_KEY is set and port 40000 is listening."""
        if not os.getenv("WARP_PRIVATE_KEY", "").strip():
            return ""
        try:
            with socket.create_connection(("127.0.0.1", 40000), timeout=0.35):
                return "socks5h://127.0.0.1:40000"
        except Exception:
            return ""

    @staticmethod
    def _parse_playwright_proxy(proxy_url: str) -> Optional[Dict[str, str]]:
        """Convert a proxy URL (http/https/socks5/socks5h) into a Playwright proxy config dict."""
        if not proxy_url:
            return None
        try:
            p = urlparse(proxy_url)
            scheme = (p.scheme or "http").lower()
            if scheme == "socks5h":
                scheme = "socks5"
            if not p.hostname:
                return None
            server = f"{scheme}://{p.hostname}"
            if p.port:
                server += f":{p.port}"
            cfg: Dict[str, str] = {"server": server}
            if p.username:
                cfg["username"] = unquote(p.username)
            if p.password:
                cfg["password"] = unquote(p.password)
            return cfg
        except Exception:
            return None

    def _get_cached_getcomics_cf(self) -> Tuple[Dict[str, str], str, str]:
        """Return (cookies, user_agent, proxy) if cached Cloudflare clearance is still valid."""
        st = getattr(self, "_getcomics_cf_state", None) or {}
        if st.get("cookies") and time.time() < float(st.get("expires_at") or 0.0):
            return dict(st["cookies"]), str(st.get("user_agent") or ""), str(st.get("proxy") or "")
        return {}, "", ""

    def _save_getcomics_cf(self, cookies: Dict[str, str], user_agent: str, proxy: str = "", ttl_sec: int = 1500) -> None:
        """Cache Cloudflare clearance cookies paired with the exact User-Agent and proxy that solved them."""
        if not hasattr(self, "_getcomics_cf_state"):
            self._getcomics_cf_state = {}
        now = time.time()
        self._getcomics_cf_state = {
            "cookies": dict(cookies or {}),
            "user_agent": str(user_agent or ""),
            "proxy": str(proxy or ""),
            "expires_at": now + max(60, int(ttl_sec)),
            "solved_at": now,
        }

    def _http_get_getcomics(
        self,
        url: str,
        headers: Optional[Dict[str, str]] = None,
        timeout: int = 25,
        stream: bool = False,
        allow_redirects: bool = True,
        proxy_url: Optional[str] = None,
    ):
        """
        HTTP GET for GetComics with:
        - Clean curl_cffi TLS/header alignment (no mismatched manual User-Agent)
        - Cached Cloudflare cf_clearance cookie + matching Firefox/Chrome TLS impersonation
        - Optional proxy support and safe fallback to requests.
        """
        req_headers = dict(headers or {})
        use_getcomics_cf = is_getcomics_url(url)
        cf_cookies, cf_ua, cf_proxy = self._get_cached_getcomics_cf() if use_getcomics_cf else ({}, "", "")

        effective_proxy = proxy_url if proxy_url is not None else (cf_proxy or self._get_getcomics_proxy())
        proxies = {"http": effective_proxy, "https": effective_proxy} if effective_proxy else None

        use_cookies: Optional[Dict[str, str]] = None
        if cf_cookies and (proxy_url is None or proxy_url == cf_proxy):
            use_cookies = cf_cookies

        if cffi_requests is not None:
            cffi_headers = dict(req_headers)
            if use_cookies and cf_ua:
                for k in list(cffi_headers.keys()):
                    if k.lower() == "user-agent":
                        cffi_headers.pop(k, None)
                cffi_headers["User-Agent"] = cf_ua
                imp_candidates = ("firefox", "firefox133", "chrome") if "firefox" in cf_ua.lower() else ("chrome", "chrome124")
            else:
                for k in list(cffi_headers.keys()):
                    if k.lower() == "user-agent":
                        cffi_headers.pop(k, None)
                imp_candidates = ("chrome", "chrome124")

            last_cffi_err = None
            for imp in imp_candidates:
                try:
                    kwargs: Dict[str, Any] = {
                        "headers": cffi_headers,
                        "timeout": timeout,
                        "allow_redirects": allow_redirects,
                        "stream": stream,
                        "impersonate": imp,
                    }
                    if use_cookies:
                        kwargs["cookies"] = use_cookies
                    if proxies:
                        kwargs["proxies"] = proxies
                    return cffi_requests.get(url, **kwargs)
                except Exception as ce:
                    last_cffi_err = ce
                    continue
            logger.debug("curl_cffi GetComics GET failed (%s), falling back to requests", last_cffi_err)

        std_headers = dict(req_headers)
        if use_cookies and cf_ua:
            std_headers["User-Agent"] = cf_ua
        elif not any(k.lower() == "user-agent" for k in std_headers):
            std_headers["User-Agent"] = (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/134.0.0.0 Safari/537.36"
            )
        req_kwargs: Dict[str, Any] = {
            "headers": std_headers,
            "timeout": timeout,
            "allow_redirects": allow_redirects,
            "stream": stream,
        }
        if use_cookies:
            req_kwargs["cookies"] = use_cookies
        if proxies:
            req_kwargs["proxies"] = proxies
        return requests.get(url, **req_kwargs)

    def _fetch_getcomics_via_wp_json(self, url: str, proxy_url: Optional[str] = None) -> Optional[Tuple[str, str]]:
        """Fast fallback: fetch GetComics post content via WordPress REST API (wp-json) when HTML is challenged."""
        try:
            parsed = urlparse(url)
            parts = [p for p in (parsed.path or "").strip("/").split("/") if p]
            if not parts:
                return None
            slug = parts[-1]
            if slug.lower() in ("dlds", "cat", "tag", "page", "go.php-urls") or len(slug) < 3:
                return None
            api_url = f"https://getcomics.org/wp-json/wp/v2/posts?slug={quote(slug)}&_embed=1"
            r = self._http_get_getcomics(
                api_url,
                headers={"Accept": "application/json, */*;q=0.8"},
                timeout=18,
                stream=False,
                proxy_url=proxy_url,
            )
            if r.status_code != 200:
                return None
            data = r.json()
            if not isinstance(data, list) or not data:
                return None
            post = data[0] if isinstance(data[0], dict) else None
            if not post:
                return None
            title_html = (post.get("title") or {}).get("rendered") or ""
            body_html = (post.get("content") or {}).get("rendered") or ""
            if not body_html:
                return None
            cover_u = ""
            try:
                yoast_imgs = ((post.get("yoast_head_json") or {}).get("og_image") or [])
                if yoast_imgs and isinstance(yoast_imgs[0], dict):
                    cover_u = str(yoast_imgs[0].get("url") or "")
            except Exception:
                pass
            if not cover_u:
                try:
                    fm = ((post.get("_embedded") or {}).get("wp:featuredmedia") or [])
                    if fm and isinstance(fm[0], dict):
                        cover_u = str(fm[0].get("source_url") or "")
                except Exception:
                    pass
            canonical = str(post.get("link") or url)
            meta_img = f'<meta property="og:image" content="{html.escape(cover_u, quote=True)}">' if cover_u else ""
            synthetic_html = (
                f"<html><head>{meta_img}</head><body>"
                f"<h1>{title_html}</h1>"
                f'<section class="post-contents">{body_html}</section>'
                f"</body></html>"
            )
            return synthetic_html, canonical
        except Exception as e:
            logger.debug("GetComics wp-json fallback failed for %s: %s", url, e)
            return None

    def _solve_getcomics_via_flaresolverr(self, url: str, endpoint: str) -> Optional[Dict[str, Any]]:
        """Optional external FlareSolverr / Byparr solver if FLARESOLVERR_URL is configured."""
        if not requests or not endpoint:
            return None
        try:
            r = requests.post(
                endpoint,
                json={"cmd": "request.get", "url": url, "maxTimeout": 60000},
                timeout=70,
            )
            if r.status_code != 200:
                return None
            payload = r.json()
            sol = payload.get("solution") or {}
            html_body = sol.get("response") or ""
            ua = sol.get("userAgent") or ""
            final_url = sol.get("url") or url
            cookies = {
                c["name"]: c["value"]
                for c in (sol.get("cookies") or [])
                if isinstance(c, dict) and c.get("name")
            }
            if cookies:
                self._save_getcomics_cf(cookies, ua, proxy=self._get_getcomics_proxy())
            return {
                "html": html_body,
                "url": final_url,
                "resolved_download_url": None,
                "cookies": cookies,
                "user_agent": ua,
            }
        except Exception as e:
            logger.warning("FlareSolverr/Byparr solve failed for %s: %s", url, e)
            return None

    def _run_camoufox_sync(
        self,
        url: str,
        referer: Optional[str] = None,
        resolve_download: bool = False,
        proxy_url: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        """Run anti-detect Camoufox browser synchronously to pass Cloudflare Managed Challenge / Turnstile."""
        try:
            from camoufox.sync_api import Camoufox
        except ImportError:
            logger.warning("camoufox is not installed; cannot solve Cloudflare JS challenge automatically.")
            return None

        eff_proxy = proxy_url if proxy_url is not None else self._get_getcomics_proxy()
        pw_proxy = self._parse_playwright_proxy(eff_proxy)
        headless_modes: List[Any] = []
        if sys.platform.startswith("linux") and shutil.which("Xvfb"):
            headless_modes.append("virtual")
        headless_modes.append(True)

        existing_cookies, _, existing_proxy = self._get_cached_getcomics_cf()
        last_err = None

        for hmode in headless_modes:
            try:
                camo_kwargs: Dict[str, Any] = {
                    "headless": hmode,
                    "humanize": True,
                }
                if pw_proxy:
                    camo_kwargs["proxy"] = pw_proxy

                with Camoufox(**camo_kwargs) as browser:
                    context = browser.new_context(
                        accept_downloads=bool(resolve_download),
                        ignore_https_errors=True,
                    )
                    if existing_cookies and (not existing_proxy or existing_proxy == eff_proxy):
                        try:
                            seed_cookies = [
                                {
                                    "name": k,
                                    "value": v,
                                    "domain": ".getcomics.org",
                                    "path": "/",
                                }
                                for k, v in existing_cookies.items()
                                if k and v
                            ]
                            if seed_cookies:
                                context.add_cookies(seed_cookies)
                        except Exception:
                            pass

                    page = context.new_page()
                    if referer:
                        try:
                            page.set_extra_http_headers({"Referer": referer})
                        except Exception:
                            pass

                    captured: Dict[str, Optional[str]] = {"download_url": None}
                    comic_exts = (".cbr", ".cbz", ".cb7", ".cbt", ".zip", ".rar", ".7z", ".pdf", ".epub")

                    if resolve_download:
                        def _on_response(resp_obj):
                            try:
                                if captured["download_url"]:
                                    return
                                st_code = resp_obj.status
                                r_hdrs = {k.lower(): v for k, v in (resp_obj.headers or {}).items()}
                                loc = r_hdrs.get("location") or ""
                                if st_code in (301, 302, 303, 307, 308) and loc:
                                    abs_loc = urllib.parse.urljoin(resp_obj.url, loc)
                                    low_loc = abs_loc.lower()
                                    if (
                                        not is_getcomics_url(abs_loc)
                                        or "/dlds/" not in low_loc
                                        or any(low_loc.split("?")[0].endswith(e) for e in comic_exts)
                                    ):
                                        if not any(skip in low_loc for skip in ("cdn-cgi/", "challenges.cloudflare.com")):
                                            captured["download_url"] = abs_loc
                                            return
                                cd_hdr = r_hdrs.get("content-disposition") or ""
                                ct_hdr = r_hdrs.get("content-type") or ""
                                if "attachment" in cd_hdr.lower() or (
                                    ct_hdr
                                    and not ct_hdr.lower().startswith(("text/", "application/javascript", "application/json", "image/"))
                                    and any(k in ct_hdr.lower() for k in ("octet-stream", "zip", "rar", "pdf", "comic", "x-cbr", "x-cbz"))
                                ):
                                    captured["download_url"] = resp_obj.url
                            except Exception:
                                pass

                        def _on_download(dl_obj):
                            try:
                                if dl_obj.url and not captured["download_url"]:
                                    captured["download_url"] = dl_obj.url
                                dl_obj.cancel()
                            except Exception:
                                pass

                        page.on("response", _on_response)
                        page.on("download", _on_download)

                    try:
                        page.goto(url, wait_until="domcontentloaded", timeout=45000)
                    except Exception as nav_e:
                        if not (resolve_download and ("download is starting" in str(nav_e).lower() or captured["download_url"])):
                            logger.debug("Camoufox goto notice for %s: %s", url, nav_e)

                    deadline = time.time() + 28.0
                    started_at = time.time()
                    last_click_at = 0.0
                    html_body = ""
                    final_url = url

                    while time.time() < deadline:
                        if resolve_download and captured["download_url"]:
                            break
                        try:
                            cur_title = (page.title() or "").lower()
                            html_body = page.content() or ""
                            final_url = page.url or url
                        except Exception:
                            time.sleep(0.8)
                            continue

                        in_challenge = (
                            "just a moment" in cur_title
                            or "attention required" in cur_title
                            or self._is_cloudflare_challenge(200, html_body)
                        )

                        if not in_challenge:
                            if resolve_download and is_getcomics_url(final_url) and "/dlds/" in final_url.lower():
                                time.sleep(1.2)
                                if captured["download_url"]:
                                    break
                            elif len(html_body) > 1200:
                                time.sleep(1.0)
                                try:
                                    html_body = page.content() or html_body
                                    final_url = page.url or final_url
                                except Exception:
                                    pass
                                break

                        now_t = time.time()
                        if in_challenge and (now_t - started_at) >= 3.2 and (now_t - last_click_at) >= 4.0:
                            last_click_at = now_t
                            for sel in (
                                'iframe[src*="challenges.cloudflare.com"]',
                                'iframe[src*="turnstile"]',
                                ".cf-turnstile",
                                "#turnstile-wrapper",
                            ):
                                try:
                                    loc_el = page.locator(sel).first
                                    if loc_el.count() > 0:
                                        box = loc_el.bounding_box()
                                        if box and box.get("width", 0) > 20 and box.get("height", 0) > 20:
                                            page.mouse.click(
                                                box["x"] + min(30.0, box["width"] * 0.15),
                                                box["y"] + box["height"] / 2.0,
                                            )
                                            break
                                except Exception:
                                    continue

                        time.sleep(1.2)

                    try:
                        ua = page.evaluate("() => navigator.userAgent") or ""
                    except Exception:
                        ua = ""
                    try:
                        raw_cookies = context.cookies()
                    except Exception:
                        raw_cookies = []

                    cookie_dict = {
                        c["name"]: c["value"]
                        for c in raw_cookies
                        if isinstance(c, dict) and c.get("name") and c.get("value") is not None
                    }
                    if cookie_dict:
                        self._save_getcomics_cf(cookie_dict, ua, proxy=eff_proxy)

                    return {
                        "html": html_body,
                        "url": final_url,
                        "resolved_download_url": captured["download_url"],
                        "cookies": cookie_dict,
                        "user_agent": ua,
                    }
            except Exception as e:
                last_err = e
                logger.warning("Camoufox (headless=%s) failed for %s: %s", hmode, url, e)
                continue

        if last_err:
            logger.warning("All Camoufox launch modes failed for %s: %s", url, last_err)
        return None

    def _solve_getcomics_cloudflare(
        self,
        url: str,
        referer: Optional[str] = None,
        resolve_download: bool = False,
        proxy_url: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        """
        Thread-safe Cloudflare challenge solver for GetComics.
        Serializes browser launches via lock so RAM never spikes under concurrent requests.
        """
        lock = getattr(self, "_getcomics_cf_lock", None)
        if lock is None:
            lock = threading.Lock()
            self._getcomics_cf_lock = lock

        with lock:
            st = getattr(self, "_getcomics_cf_state", None) or {}
            if not resolve_download and st.get("cookies") and (time.time() - float(st.get("solved_at") or 0.0)) < 45.0:
                try:
                    r_check = self._http_get_getcomics(
                        url,
                        headers={"Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"},
                        timeout=20,
                        stream=False,
                        proxy_url=proxy_url,
                    )
                    if r_check.status_code == 200 and r_check.text and not self._is_cloudflare_challenge(
                        r_check.status_code, r_check.text, r_check.headers
                    ):
                        return {
                            "html": r_check.text,
                            "url": str(getattr(r_check, "url", url) or url),
                            "resolved_download_url": None,
                            "cookies": dict(st.get("cookies") or {}),
                            "user_agent": str(st.get("user_agent") or ""),
                        }
                except Exception:
                    pass

            fs_url = os.getenv("FLARESOLVERR_URL", "").strip()
            if fs_url and not resolve_download:
                fs_res = self._solve_getcomics_via_flaresolverr(url, fs_url)
                if fs_res and fs_res.get("html") and not self._is_cloudflare_challenge(200, fs_res["html"]):
                    return fs_res

            has_loop = False
            try:
                asyncio.get_running_loop()
                has_loop = True
            except RuntimeError:
                has_loop = False

            if has_loop:
                with ThreadPoolExecutor(max_workers=1) as pool:
                    fut = pool.submit(self._run_camoufox_sync, url, referer, resolve_download, proxy_url)
                    return fut.result(timeout=75)
            return self._run_camoufox_sync(url, referer=referer, resolve_download=resolve_download, proxy_url=proxy_url)

    def _resolve_getcomics_download_url(self, dl_url: str, referer: str, headers: Dict[str, str]) -> Optional[str]:
        """Resolve GetComics /dlds/, Pixeldrain, MediaFire, or direct comic file URLs to a direct file stream URL."""
        if not dl_url or not dl_url.startswith("http"):
            return None
        low = dl_url.lower()
        host = _get_url_host(dl_url)

        # 1. Pixeldrain -> direct file API
        m_pd = re.search(r"pixeldrain\.com/(?:u|api/file)/([a-zA-Z0-9_-]+)", dl_url, re.IGNORECASE)
        if m_pd:
            return f"https://pixeldrain.com/api/file/{m_pd.group(1)}"

        # 2. MediaFire -> scrape direct downloadButton href
        if "mediafire.com" in host and "/file/" in low:
            try:
                r_mf = self._http_get_getcomics(dl_url, headers=headers, timeout=20, stream=False)
                if r_mf.status_code == 200 and r_mf.text:
                    if BeautifulSoup:
                        soup_mf = BeautifulSoup(r_mf.text, "html.parser")
                        btn = soup_mf.find("a", id="downloadButton")
                        if btn and btn.get("href") and btn["href"].startswith("http"):
                            return btn["href"]
                    m_mf = re.search(r'https?://download\d+\.mediafire\.com/[^"\'\s<>]+', r_mf.text)
                    if m_mf:
                        return m_mf.group(0)
            except Exception as mf_e:
                logger.debug("MediaFire resolution failed for %s: %s", dl_url, mf_e)
            return None

        # 3. GetComics /dlds/ or /go.php-urls/ -> probe redirect first so external hosts bypass CF cleanly
        if is_getcomics_url(dl_url) and ("/dlds/" in low or "/go.php" in low):
            try:
                probe = self._http_get_getcomics(
                    dl_url,
                    headers=headers,
                    timeout=20,
                    stream=False,
                    allow_redirects=False,
                )
                loc = (probe.headers.get("Location") or probe.headers.get("location") or "").strip()
                if probe.status_code in (301, 302, 303, 307, 308) and loc:
                    abs_loc = urllib.parse.urljoin(dl_url, loc)
                    if abs_loc != dl_url:
                        sub_resolved = self._resolve_getcomics_download_url(abs_loc, referer, headers)
                        return sub_resolved or abs_loc
                if self._is_cloudflare_challenge(probe.status_code, getattr(probe, "text", ""), probe.headers):
                    solved = self._solve_getcomics_cloudflare(dl_url, referer=referer, resolve_download=True)
                    if solved:
                        cap_u = solved.get("resolved_download_url")
                        if cap_u and cap_u != dl_url:
                            sub_resolved = self._resolve_getcomics_download_url(cap_u, referer, headers)
                            return sub_resolved or cap_u
            except Exception as p_err:
                logger.debug("GetComics /dlds/ probe failed for %s: %s", dl_url, p_err)
            return dl_url

        # 4. Direct comic files or known GetComics file servers
        if (
            is_getcomics_url(dl_url)
            or any(low.split("?")[0].endswith(ext) for ext in (".cbr", ".cbz", ".cb7", ".cbt", ".zip", ".rar", ".pdf", ".epub"))
            or any(k in host for k in ("shriekingtree", "comicfiles", "getcomics"))
        ):
            return dl_url

        return None

    def _stream_getcomics_file(
        self,
        candidate_urls: List[str],
        temp_dir: Path,
        title: str,
        referer: str,
        cover_url: Optional[str] = None,
        progress_callback: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> Optional[Dict[str, Any]]:
        """Try streaming a comic file from prioritized candidate URLs with live progress and cover thumbnail."""
        base_headers = {
            "Accept": "*/*",
            "Referer": referer or "https://getcomics.org/",
        }
        active_limit = self._get_effective_upload_limit_mb()
        last_too_large_mb = 0.0

        for raw_u in candidate_urls:
            resolved = self._resolve_getcomics_download_url(raw_u, referer, base_headers)
            if not resolved:
                continue
            try:
                resp = self._http_get_getcomics(resolved, headers=base_headers, timeout=60, stream=True)

                if resp.status_code in (403, 503) and is_getcomics_url(resolved):
                    try:
                        resp.close()
                    except Exception:
                        pass
                    solved = self._solve_getcomics_cloudflare(resolved, referer=referer, resolve_download=True)
                    retry_target = (solved or {}).get("resolved_download_url") or resolved
                    if retry_target != resolved:
                        retry_target = self._resolve_getcomics_download_url(retry_target, referer, base_headers) or retry_target
                    resp = self._http_get_getcomics(retry_target, headers=base_headers, timeout=60, stream=True)
                    resolved = retry_target

                if resp.status_code not in (200, 206):
                    try:
                        resp.close()
                    except Exception:
                        pass
                    continue

                ct = (resp.headers.get("Content-Type") or "").lower()
                if "text/html" in ct and not any(
                    str(getattr(resp, "url", resolved)).split("?")[0].lower().endswith(e)
                    for e in (".cbr", ".cbz", ".zip", ".rar", ".pdf", ".cb7", ".cbt", ".epub")
                ):
                    try:
                        resp.close()
                    except Exception:
                        pass
                    continue

                total_bytes = int(resp.headers.get("Content-Length") or 0)
                if total_bytes > 0 and (total_bytes / (1024 * 1024)) > active_limit:
                    last_too_large_mb = total_bytes / (1024 * 1024)
                    try:
                        resp.close()
                    except Exception:
                        pass
                    continue

                fname = ""
                cd = resp.headers.get("Content-Disposition") or ""
                m_cd_star = re.search(r"filename\*=UTF-8''([^;\r\n]+)", cd, re.IGNORECASE)
                m_cd = re.search(r'filename="?([^";\r\n]+)"?', cd, re.IGNORECASE)
                if m_cd_star:
                    fname = unquote(m_cd_star.group(1)).strip()
                elif m_cd:
                    fname = unquote(m_cd.group(1)).strip()

                final_url = str(getattr(resp, "url", resolved) or resolved)
                if not fname:
                    path_name = unquote(Path(final_url.split("?")[0]).name).strip()
                    if "." in path_name and len(path_name) > 4:
                        fname = path_name

                fname = re.sub(r'[\\/:*?"<>|]+', "_", fname).strip(" .")
                ext = Path(fname).suffix.lower() if fname else ""
                valid_comic_exts = {".cbr", ".cbz", ".cb7", ".cbt", ".zip", ".rar", ".7z", ".pdf", ".epub"}
                if ext not in valid_comic_exts:
                    if "pdf" in ct:
                        ext = ".pdf"
                    elif "rar" in ct:
                        ext = ".cbr"
                    elif "zip" in ct:
                        ext = ".cbz"
                    else:
                        ext = ".cbz"
                    safe_stem = re.sub(r'[\\/:*?"<>|]+', "_", (title or "GetComics_Issue"))[:80].strip(" .") or "GetComics_Issue"
                    fname = f"{safe_stem}{ext}"
                elif len(fname) > 110:
                    fname = fname[: 110 - len(ext)] + ext

                fpath = temp_dir / fname
                downloaded = 0
                start_t = time.time()
                first_chunk_checked = False
                aborted_html = False
                aborted_large = False

                with open(fpath, "wb") as f:
                    for chunk in resp.iter_content(STREAM_CHUNK_SIZE):
                        if not chunk:
                            continue
                        if not first_chunk_checked:
                            first_chunk_checked = True
                            head_low = chunk[:256].lstrip().lower()
                            if head_low.startswith((b"<!doctype html", b"<html", b"<?xml")):
                                aborted_html = True
                                break
                        f.write(chunk)
                        downloaded += len(chunk)
                        if (downloaded / (1024 * 1024)) > active_limit:
                            aborted_large = True
                            last_too_large_mb = downloaded / (1024 * 1024)
                            break
                        if progress_callback and total_bytes > 0:
                            elapsed = max(0.1, time.time() - start_t)
                            speed = downloaded / elapsed
                            pct = min(99.0, (downloaded / total_bytes) * 100.0)
                            eta = (total_bytes - downloaded) / speed if speed > 0 else 0
                            progress_callback({
                                "percent": pct,
                                "downloaded": downloaded,
                                "total": total_bytes,
                                "speed": speed,
                                "eta": eta,
                            })

                try:
                    resp.close()
                except Exception:
                    pass

                if aborted_html or aborted_large:
                    fpath.unlink(missing_ok=True)
                    continue

                if fpath.exists() and fpath.stat().st_size > 2048:
                    thumb_path = None
                    if cover_url and cover_url.startswith("http"):
                        try:
                            rc = self._http_get_getcomics(cover_url, headers=base_headers, timeout=12, stream=False)
                            if rc.status_code == 200 and rc.content:
                                raw_cov = temp_dir / "comic_cover.jpg"
                                raw_cov.write_bytes(rc.content)
                                clean_cov = sanitize_image_file(raw_cov)
                                if clean_cov and clean_cov.exists():
                                    if Image:
                                        with Image.open(clean_cov) as im:
                                            if im.mode != "RGB":
                                                im = im.convert("RGB")
                                            im.thumbnail((320, 320), getattr(Image, "Resampling", Image).LANCZOS)
                                            t_out = temp_dir / "comic_thumb.jpg"
                                            im.save(t_out, "JPEG", quality=85, optimize=True)
                                            thumb_path = t_out
                                    else:
                                        thumb_path = clean_cov
                        except Exception:
                            pass

                    mb = fpath.stat().st_size / (1024 * 1024)
                    return {
                        "type": "document",
                        "platform": "GetComics",
                        "file_path": fpath,
                        "file_paths": [fpath],
                        "dir_path": temp_dir,
                        "title": title or fpath.stem,
                        "uploader": "GetComics",
                        "duration": 0,
                        "thumbnail": cover_url,
                        "thumb_file": thumb_path,
                        "filesize_mb": mb,
                    }
            except Exception as dl_e:
                logger.debug("GetComics candidate %s failed: %s", raw_u, dl_e)
                continue

        if last_too_large_mb > 0:
            raise DownloaderError(
                f"حجم کمیک ({last_too_large_mb:.1f} MB) از حداکثر سقف مجاز ({active_limit:.0f} MB) بیشتر است."
            )
        return None

    def _download_getcomics(
        self,
        url: str,
        temp_dir: Path,
        progress_callback: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> Dict[str, Any]:
        """
        Full GetComics.org / GetComics.info extractor with 4-tier Cloudflare bypass:
        1. Clean curl_cffi (TLS/UA aligned + cached cf_clearance)
        2. Local WARP SOCKS5 (wireproxy) when active
        3. WordPress REST API (wp-json) fallback
        4. Built-in Camoufox anti-detect browser solver (or external FLARESOLVERR_URL)
        """
        if not requests and cffi_requests is None:
            raise DownloaderError("requests یا curl_cffi برای GetComics لازم است.")

        if not url.startswith(("http://", "https://")):
            url = "https://" + url

        headers = {
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
        }

        low_u = url.lower()
        clean_path = low_u.split("?")[0]

        # Case 1: Direct GetComics download redirect (/dlds/ or /go.php-urls/) or direct comic file
        if "/dlds/" in low_u or "/go.php" in low_u or any(clean_path.endswith(e) for e in (".cbr", ".cbz", ".cb7", ".cbt", ".zip", ".rar", ".pdf", ".epub")):
            res = self._stream_getcomics_file(
                [url],
                temp_dir=temp_dir,
                title=Path(unquote(clean_path)).stem or "GetComics Issue",
                referer="https://getcomics.org/",
                progress_callback=progress_callback,
            )
            if res:
                return res
            raise DownloaderError("دانلود مستقیم این لینک GetComics ناموفق بود. ممکن است لینک منقضی یا محافظت‌شده باشد.")

        # Case 2: GetComics post page -> 4-tier Cloudflare-resilient fetch
        page_html = ""
        page_url = url
        last_status = 0

        # Tier 1: Direct curl_cffi (or cached cf_clearance)
        try:
            resp = self._http_get_getcomics(url, headers=headers, timeout=25, stream=False)
            last_status = int(getattr(resp, "status_code", 0) or 0)
            resp_text = getattr(resp, "text", "") or ""
            resp_hdrs = getattr(resp, "headers", {}) or {}
            if last_status == 200 and resp_text and not self._is_cloudflare_challenge(last_status, resp_text, resp_hdrs):
                page_html = resp_text
                page_url = str(getattr(resp, "url", url) or url)
        except Exception as e1:
            logger.debug("GetComics direct fetch error for %s: %s", url, e1)

        # Tier 2: Local WARP SOCKS5 (wireproxy) if active and no custom GETCOMICS_PROXY is set
        if not page_html and not self._get_getcomics_proxy():
            warp_p = self._get_warp_socks_proxy()
            if warp_p:
                try:
                    rw = self._http_get_getcomics(url, headers=headers, timeout=20, stream=False, proxy_url=warp_p)
                    w_st = int(getattr(rw, "status_code", 0) or 0)
                    w_txt = getattr(rw, "text", "") or ""
                    w_hdrs = getattr(rw, "headers", {}) or {}
                    if w_st == 200 and w_txt and not self._is_cloudflare_challenge(w_st, w_txt, w_hdrs):
                        page_html = w_txt
                        page_url = str(getattr(rw, "url", url) or url)
                        w_cookies = dict(getattr(rw, "cookies", {}) or {})
                        if w_cookies:
                            self._save_getcomics_cf(w_cookies, "", proxy=warp_p, ttl_sec=900)
                except Exception as ew:
                    logger.debug("GetComics WARP fetch error for %s: %s", url, ew)

        # Tier 3: WordPress REST API (wp-json) fast bypass
        if not page_html:
            wp_res = self._fetch_getcomics_via_wp_json(url)
            if wp_res:
                page_html, page_url = wp_res
                logger.info("GetComics page fetched via wp-json fallback: %s", url)

        # Tier 4: Full Cloudflare Managed Challenge solver (FLARESOLVERR_URL or built-in Camoufox)
        if not page_html:
            logger.info("GetComics hit Cloudflare challenge (HTTP %s); solving via anti-detect browser...", last_status)
            solved = self._solve_getcomics_cloudflare(url, referer="https://getcomics.org/", resolve_download=False)
            if solved and solved.get("html") and not self._is_cloudflare_challenge(200, solved["html"]):
                page_html = solved["html"]
                page_url = solved.get("url") or url

        if not page_html:
            raise DownloaderError(
                f"دسترسی به صفحه GetComics ممکن نشد (کد {last_status or 403} - محافظت Cloudflare). "
                "اگر تازه آپدیت کرده‌اید، داکر را دوباره بیلد کنید تا Camoufox نصب شود."
            )

        if not BeautifulSoup:
            raise DownloaderError("BeautifulSoup برای خواندن صفحه GetComics نصب نیست.")

        soup = BeautifulSoup(page_html, "html.parser")

        # Title
        title_el = soup.find("h1") or soup.find("meta", property="og:title") or soup.find("title")
        raw_title = ""
        if title_el:
            raw_title = (title_el.get("content") if title_el.name == "meta" else title_el.get_text(" ", strip=True)) or ""
        title = re.sub(r"\s*[-–|]\s*GetComics.*$", "", raw_title, flags=re.IGNORECASE).strip() or "GetComics Issue"

        # Cover image
        cover_url = None
        cov_div = soup.find("div", class_="post-header-image")
        if cov_div:
            cov_img = cov_div.find("img")
            if cov_img:
                cover_url = cov_img.get("data-src") or cov_img.get("src")
        if not cover_url:
            og_img = soup.find("meta", property="og:image")
            if og_img and og_img.get("content"):
                cover_url = og_img["content"].strip()

        # Scan article content for download buttons
        content_root = soup.find("section", class_="post-contents") or soup.find("article") or soup

        # Extract quick metadata line (Year / Size)
        page_text = content_root.get_text("\n", strip=True)
        meta_bits = []
        m_yr = re.search(r"Year\s*:\s*([0-9]{4}(?:\s*[-–]\s*[0-9]{4})?)", page_text, re.IGNORECASE)
        m_sz = re.search(r"Size\s*:\s*([0-9.,]+\s*(?:MB|GB|KB))", page_text, re.IGNORECASE)
        if m_yr:
            meta_bits.append(f"سال: {m_yr.group(1).strip()}")
        if m_sz:
            meta_bits.append(f"حجم: {m_sz.group(1).strip()}")
        meta_summary = " | ".join(meta_bits)

        def _extract_context_label(a_tag) -> str:
            """Look at preceding sibling/parent heading/bold text to label multi-part GetComics buttons."""
            btn_txt = (a_tag.get_text(" ", strip=True) or a_tag.get("title") or "").strip()
            generic_btn = re.sub(r"[^a-z0-9 ]+", "", btn_txt.lower()).strip()
            is_generic = generic_btn in (
                "", "download now", "main server", "download", "direct download",
                "mirror download", "mirror", "download main server", "server 1", "server 2",
            )
            if not is_generic and len(btn_txt) >= 3:
                return btn_txt[:60]

            node = a_tag
            for _ in range(3):
                parent = node.parent
                if not parent:
                    break
                cls_str = " ".join(parent.get("class") or []).lower()
                if any(k in cls_str for k in ("aio-button", "aio-pulse", "wp-block-button")):
                    node = parent
                else:
                    break

            prev = node.find_previous_sibling()
            steps = 0
            while prev and steps < 3:
                ptxt = prev.get_text(" ", strip=True)
                if ptxt and len(ptxt) <= 110 and not any(skip in ptxt.lower() for skip in ("read online", "mega", "mediafire", "note:", "how to download")):
                    return ptxt[:60]
                prev = prev.find_previous_sibling()
                steps += 1
            return btn_txt[:60] or "Download Now"

        primary_items: List[Dict[str, Any]] = []
        fallback_hosts: List[str] = []
        external_links: List[Dict[str, str]] = []
        seen_hrefs = set()

        for a in content_root.find_all("a", href=True):
            href = (a.get("href") or "").strip()
            if not href.startswith("http") or href in seen_hrefs:
                continue
            low_h = href.lower()
            h_host = _get_url_host(href)
            txt = (a.get_text(" ", strip=True) or a.get("title") or "").strip()
            low_t = txt.lower()
            cls_s = " ".join(a.get("class") or []).lower()

            if any(skip in low_h for skip in ("/tag/", "/cat/", "/page/", "facebook.com", "twitter.com", "x.com", "instagram.com", "patreon.com", "paypal.com", "ko-fi.com", "discord", "#comment", "wp-login")):
                continue
            if "read online" in low_t or "readcomiconline" in h_host:
                continue

            is_dlds = ("/dlds/" in low_h or "/go.php" in low_h)
            is_direct_ext = any(low_h.split("?")[0].endswith(e) for e in (".cbr", ".cbz", ".cb7", ".cbt", ".zip", ".rar", ".pdf", ".epub"))
            is_aio_btn = any(k in cls_s for k in ("aio-red", "aio-blue", "aio-orange", "aio-purple", "aio-green"))
            is_pixeldrain = "pixeldrain.com" in h_host
            is_mediafire = "mediafire.com" in h_host
            is_mega = "mega.nz" in h_host or "mega.co.nz" in h_host
            is_terabox_or_other = any(k in h_host for k in ("terabox", "userscloud", "gofile", "drive.google", "dropbox", "zippyshare", "ufile", "workupload", "1fichier", "send.cm", "krakenfiles"))

            if not (is_dlds or is_direct_ext or is_aio_btn or is_pixeldrain or is_mediafire or is_mega or is_terabox_or_other):
                continue

            seen_hrefs.add(href)

            if is_dlds or is_direct_ext or any(k in h_host for k in ("shriekingtree", "comicfiles")):
                is_mirror_btn = any(k in low_t for k in ("mirror", "backup", "server 2", "server 3", "alt"))
                if is_mirror_btn and primary_items:
                    primary_items[-1]["mirrors"].append(href)
                else:
                    lbl = _extract_context_label(a)
                    primary_items.append({"label": lbl, "url": href, "mirrors": []})
                external_links.append({"label": txt or "Main Server", "url": href})
            elif is_pixeldrain or is_mediafire:
                fallback_hosts.append(href)
                if primary_items:
                    primary_items[-1]["mirrors"].append(href)
                host_lbl = "Pixeldrain" if is_pixeldrain else "MediaFire"
                external_links.append({"label": txt or host_lbl, "url": href})
            elif is_mega or is_terabox_or_other or is_aio_btn:
                if is_mega:
                    external_links.append({"label": txt or "MEGA", "url": href})
                elif "torrent" in low_t or "magnet:" in low_h:
                    external_links.append({"label": txt or "Torrent", "url": href})
                else:
                    external_links.append({"label": txt or h_host, "url": href})

        def _fetch_cover_file() -> Optional[Path]:
            if not cover_url or not cover_url.startswith("http"):
                return None
            try:
                rc = self._http_get_getcomics(cover_url, headers=headers, timeout=12, stream=False)
                if rc.status_code == 200 and rc.content:
                    cov_p = temp_dir / "getcomics_cover.jpg"
                    cov_p.write_bytes(rc.content)
                    return sanitize_image_file(cov_p) or cov_p
            except Exception:
                return None
            return None

        if len(primary_items) >= 2:
            for idx, itm in enumerate(primary_items, 1):
                if not itm["label"] or itm["label"].lower() in ("download now", "main server", "download"):
                    itm["label"] = f"پارت / جلد {idx}"
            cov_file = _fetch_cover_file()
            return {
                "type": "getcomics_picker",
                "platform": "GetComics",
                "dir_path": temp_dir,
                "file_path": cov_file,
                "title": title,
                "meta_summary": meta_summary,
                "source_url": page_url,
                "cover_url": cover_url,
                "items": primary_items[:32],
                "external_links": external_links[:8],
                "filesize_mb": 0.0,
            }

        candidates: List[str] = []
        if primary_items:
            candidates.append(primary_items[0]["url"])
            candidates.extend(primary_items[0].get("mirrors") or [])
        for fh_u in fallback_hosts:
            if fh_u not in candidates:
                candidates.append(fh_u)

        if candidates:
            try:
                dl_res = self._stream_getcomics_file(
                    candidates,
                    temp_dir=temp_dir,
                    title=title,
                    referer=page_url,
                    cover_url=cover_url,
                    progress_callback=progress_callback,
                )
                if dl_res:
                    return dl_res
            except DownloaderError as size_err:
                cov_file = _fetch_cover_file()
                return {
                    "type": "getcomics_links",
                    "platform": "GetComics",
                    "dir_path": temp_dir,
                    "file_path": cov_file,
                    "title": title,
                    "meta_summary": f"{meta_summary}\n⚠️ {size_err}".strip(),
                    "source_url": page_url,
                    "external_links": external_links[:8] or [{"label": "دانلود مستقیم", "url": candidates[0]}],
                    "filesize_mb": 0.0,
                }

        if external_links:
            cov_file = _fetch_cover_file()
            return {
                "type": "getcomics_links",
                "platform": "GetComics",
                "dir_path": temp_dir,
                "file_path": cov_file,
                "title": title,
                "meta_summary": meta_summary,
                "source_url": page_url,
                "external_links": external_links[:8],
                "filesize_mb": 0.0,
            }

        raise DownloaderError("لینک دانلودی در این صفحه GetComics پیدا نشد. لطفاً مطمئن شوید لینک مربوط به صفحه یک کمیک است.")

    def _download_terabox(
        self,
        url: str,
        temp_dir: Path,
        progress_callback: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> Dict[str, Any]:
        """
        Download files/videos from TeraBox and all supported mirror domains:
        1. Canonicalize HTTP redirects to extract direct shorturl/surl.
        2. Unified resolver gateways (Cloudflare Worker proxies, diskwala.fun/api/resolve).
        3. Direct TeraBox share/list API with optional ndus cookie.
        4. Fallback public resolver APIs and direct HTML scraping.
        Supports chunked resume-enabled streaming and live progress reporting.
        """
        if not requests:
            raise DownloaderError("Requests library not available.")

        # Follow fast redirects to unmask canonical sharing link if necessary
        try:
            head_headers = {
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
                ),
                "Accept": "*/*",
            }
            test_url = url
            if "terabox.com" in test_url and "terabox.app" not in test_url:
                test_url = test_url.replace("terabox.com", "www.terabox.app")
            head_resp = requests.head(test_url, headers=head_headers, allow_redirects=True, timeout=4)
            if head_resp.url and head_resp.url != url:
                url = head_resp.url
        except Exception:
            pass

        surl = extract_terabox_surl(url)
        if not surl:
            raise DownloaderError("Could not extract TeraBox file ID from link.")

        # Prepare both surl with '1' and clean surl for maximum resolver compatibility
        surls_to_try = [surl]
        if surl.startswith("1") and len(surl) > 1:
            surls_to_try.append(surl[1:])
        elif not surl.startswith("1"):
            surls_to_try.append("1" + surl)

        # Check for user-provided TeraBox cookie (ndus)
        raw_cookie = os.getenv("TERABOX_COOKIE", "").strip() or os.getenv("NDUS", "").strip()
        ndus_cookie = ""
        if raw_cookie:
            if "ndus=" in raw_cookie:
                ndus_cookie = raw_cookie.split("ndus=")[1].split(";")[0].strip()
            else:
                ndus_cookie = raw_cookie
        elif getattr(config, "COOKIES_FILE", None) and Path(config.COOKIES_FILE).exists():
            try:
                with open(config.COOKIES_FILE, "r", encoding="utf-8", errors="ignore") as f:
                    for line in f:
                        if "ndus" in line:
                            if "\t" in line:
                                parts = line.strip().split("\t")
                                if len(parts) >= 7 and "ndus" in parts[5]:
                                    ndus_cookie = parts[6].strip()
                                    break
                            elif "ndus=" in line:
                                ndus_cookie = line.split("ndus=")[1].split(";")[0].split()[0].strip()
                                break
            except Exception:
                pass

        logger.info(f"Extracting TeraBox link for surl={surl} (has_ndus={bool(ndus_cookie)})...")

        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
            ),
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "en-US,en;q=0.9",
            "Referer": "https://www.terabox.app/",
        }
        if ndus_cookie:
            headers["Cookie"] = f"ndus={ndus_cookie}"

        file_info = None

        # Tier 1: Direct Webpage HTML Token Extraction & API (www.terabox.app & www.1024tera.com)
        for s in surls_to_try:
            for web_host in ("www.terabox.app", "www.1024tera.com"):
                try:
                    web_url = f"https://{web_host}/sharing/link?surl={s}"
                    s_resp = requests.get(
                        web_url,
                        headers={
                            "User-Agent": headers["User-Agent"],
                            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                            "Cookie": headers.get("Cookie", ""),
                        },
                        timeout=8,
                        allow_redirects=True,
                    )
                    if s_resp.status_code == 200:
                        html_text = s_resp.text
                        js_token = None
                        if 'fn%28%22' in html_text and '%22%29' in html_text:
                            js_token = html_text.split('fn%28%22')[1].split('%22%29')[0]
                        elif 'window.jsToken' in html_text:
                            js_m = re.search(r'jsToken\s*=\s*["\']([^"\']+)["\']', html_text)
                            if js_m:
                                js_token = js_m.group(1)

                        if js_token:
                            api_headers = dict(headers)
                            api_headers["Referer"] = web_url
                            params = {
                                "app_id": "250528",
                                "web": "1",
                                "channel": "dubox",
                                "clienttype": "0",
                                "jsToken": js_token,
                                "page": "1",
                                "num": "20",
                                "by": "name",
                                "order": "asc",
                                "shorturl": s,
                                "root": "1",
                            }
                            r2 = requests.get(f"https://{web_host}/share/list", headers=api_headers, params=params, timeout=10)
                            if r2.status_code == 200:
                                data = r2.json()
                                items = data.get("list") or []
                                if items and isinstance(items, list):
                                    first = items[0]
                                    if first.get("dlink"):
                                        file_info = {
                                            "file_name": first.get("server_filename") or f"terabox_{s}.mp4",
                                            "dlink": first.get("dlink"),
                                            "size": int(first.get("size", 0)),
                                            "thumb": (first.get("thumbs") or {}).get("url3"),
                                        }
                                        break
                except Exception as e:
                    logger.debug("Direct TeraBox web resolution failed on %s for %s: %s", web_host, s, e)
            if file_info:
                break

        # Tier 2: Cloudflare Worker Unified Proxies (mode=resolve)
        if not file_info:
            proxy_endpoints = []
            for s in surls_to_try:
                proxy_endpoints.append(f"https://tbx-proxy.shakir-ansarii075.workers.dev/?mode=resolve&surl={s}")
                proxy_endpoints.append(f"https://terabox-dl.qtcloud.workers.dev/api/get-info?shorturl={s}")

            for p_url in proxy_endpoints:
                try:
                    r = requests.get(p_url, headers=headers, timeout=10)
                    if r.status_code == 200:
                        data = r.json()
                        if isinstance(data, list) and data:
                            first = data[0]
                            d = first.get("dlink") or first.get("download_link") or first.get("download_url")
                            if d:
                                file_info = {
                                    "file_name": first.get("server_filename") or first.get("file_name") or "terabox_media.mp4",
                                    "dlink": d,
                                    "size": int(first.get("size") or first.get("size_bytes") or 0),
                                    "thumb": (first.get("thumbs") or {}).get("url3") or first.get("thumbnail"),
                                }
                                break
                        elif isinstance(data, dict):
                            first = (data.get("list") or [None])[0] or data.get("data") or data
                            if isinstance(first, dict):
                                d = first.get("dlink") or first.get("download_link") or first.get("download_url")
                                if d:
                                    file_info = {
                                        "file_name": first.get("server_filename") or first.get("file_name") or "terabox_media.mp4",
                                        "dlink": d,
                                        "size": int(first.get("size") or first.get("size_bytes") or 0),
                                        "thumb": (first.get("thumbs") or {}).get("url3") or first.get("thumbnail"),
                                    }
                                    break
                except Exception as e:
                    logger.debug("Proxy resolution failed for %s: %s", p_url, e)

        # Tier 3: Public Multi-Platform Resolver (diskwala.fun/api/resolve)
        if not file_info:
            try:
                fun_resp = requests.post(
                    "https://diskwala.fun/api/resolve",
                    json={"url": url},
                    headers={
                        "Content-Type": "application/json",
                        "User-Agent": headers["User-Agent"],
                        "Referer": "https://diskwala.fun/",
                        "Origin": "https://diskwala.fun",
                        "Accept": "application/json",
                    },
                    timeout=12,
                )
                if fun_resp.status_code == 200:
                    data = fun_resp.json()
                    res = data.get("result") or data.get("data") or {}
                    d = res.get("downloadUrl") or res.get("watchUrl") or res.get("url") or res.get("dlink")
                    if d:
                        file_info = {
                            "file_name": res.get("title") or res.get("fileName") or f"terabox_{surl}.mp4",
                            "dlink": d,
                            "size": int(res.get("size") or res.get("fileSize") or 0),
                            "thumb": res.get("thumbnail") or res.get("thumb"),
                        }
            except Exception as e:
                logger.debug("Diskwala resolver tier failed for TeraBox: %s", e)

        # Tier 4: Direct TeraBox API with app_id=250528
        if not file_info:
            api_hosts = ["www.terabox.app", "www.1024tera.com"]
            for host in api_hosts:
                for s in surls_to_try:
                    try:
                        api_url = f"https://{host}/share/list?app_id=250528&shorturl={s}&root=1"
                        r = requests.get(api_url, headers=headers, timeout=10)
                        if r.status_code == 200:
                            data = r.json()
                            items = data.get("list") or []
                            if items and isinstance(items, list):
                                first = items[0]
                                if first.get("dlink"):
                                    file_info = {
                                        "file_name": first.get("server_filename") or f"terabox_{s}.mp4",
                                        "dlink": first.get("dlink"),
                                        "size": int(first.get("size", 0)),
                                        "thumb": (first.get("thumbs") or {}).get("url3"),
                                    }
                                    break
                    except Exception as e:
                        logger.debug("Direct TeraBox API failed on %s for %s: %s", host, s, e)
                if file_info:
                    break

        if not file_info or not file_info.get("dlink"):
            if not ndus_cookie:
                raise DownloaderError(
                    "TeraBox links require an account session cookie (NDUS). "
                    "TeraBox restricts unauthenticated access with verification challenges.\n\n"
                    "💡 How to configure TeraBox:\n"
                    "1. Log in to terabox.com in your browser.\n"
                    "2. Open Developer Tools (F12) -> Application -> Cookies -> Copy 'ndus'.\n"
                    "3. Set TERABOX_COOKIE=<your_ndus> in .env or send your cookies.txt with /cookies."
                )
            else:
                raise DownloaderError(
                    "Unable to resolve TeraBox download link. "
                    "The provided session cookie may be expired, or the file is private/removed. "
                    "Please update your cookie using /cookies."
                )

        file_name = file_info["file_name"]
        dlink = file_info["dlink"]
        expected_size = file_info.get("size", 0)

        # Sanitize filename
        safe_name = re.sub(r'[\\/*?:"<>|]', "", file_name).strip() or f"terabox_{surl}.mp4"
        out_path = temp_dir / safe_name

        # Download stream with progress hooks
        dl_headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
            ),
            "Accept": "*/*",
            "Referer": "https://www.terabox.app/",
            "Connection": "keep-alive",
        }
        if ndus_cookie:
            dl_headers["Cookie"] = f"ndus={ndus_cookie}"

        logger.info(f"Downloading TeraBox file '{safe_name}'...")
        with requests.get(dlink, headers=dl_headers, stream=True, timeout=60) as resp:
            resp.raise_for_status()
            total_bytes = int(resp.headers.get("content-length", 0)) or expected_size
            downloaded = 0
            start_t = time.time()
            last_t = start_t
            last_bytes = 0

            with open(out_path, "wb") as f:
                for chunk in resp.iter_content(chunk_size=STREAM_CHUNK_SIZE):
                    if chunk:
                        f.write(chunk)
                        downloaded += len(chunk)
                        cur_t = time.time()
                        if progress_callback and (cur_t - last_t >= 1.5 or (total_bytes and downloaded >= total_bytes)):
                            elapsed = cur_t - last_t
                            speed = (downloaded - last_bytes) / elapsed if elapsed > 0 else 0
                            pct = (downloaded / total_bytes * 100) if total_bytes > 0 else 0
                            rem = (total_bytes - downloaded) if total_bytes > 0 else 0
                            eta = rem / speed if speed > 0 else 0
                            last_t = cur_t
                            last_bytes = downloaded
                            progress_callback({
                                "percent": pct,
                                "downloaded": downloaded,
                                "total": total_bytes,
                                "speed": speed,
                                "eta": eta,
                            })

        filesize_mb = out_path.stat().st_size / (1024 * 1024)
        is_vid = out_path.suffix.lower() in VIDEO_EXTS
        is_img = out_path.suffix.lower() in IMAGE_EXTS
        is_comp = False

        # Attempt optional compression or zero-loss splitting if video exceeds configured limit
        is_split = False
        parts = [out_path]
        if filesize_mb > config.MAX_FILE_SIZE_MB and is_vid and config.ENABLE_VIDEO_COMPRESSION:
            logger.info("TeraBox video exceeds %.0fMB (%.1f MB), attempting fast compression...", config.MAX_FILE_SIZE_MB, filesize_mb)
            compressed = self._compress_video_to_fit(out_path, temp_dir, duration=0)
            if compressed and compressed.exists():
                out_path = compressed
                filesize_mb = out_path.stat().st_size / (1024 * 1024)
                parts = [out_path]
                is_comp = True

        if not is_comp and filesize_mb > config.MAX_FILE_SIZE_MB and is_vid and config.AUTO_SPLIT_OVERSIZED_VIDEOS:
            split_parts = self._split_video_into_parts(out_path, temp_dir)
            if len(split_parts) > 1:
                parts = split_parts
                out_path = split_parts[0]
                is_split = True
                logger.info("Auto-split oversized TeraBox video into %d parts", len(parts))

        if not is_split and not is_comp and filesize_mb > config.MAX_FILE_SIZE_MB:
            raise DownloaderError(
                f"File is too large for Telegram bot delivery ({filesize_mb:.1f} MB exceeds {config.MAX_FILE_SIZE_MB:.0f} MB limit)."
            )

        # Extract crisp thumbnail for video
        thumb_file = None
        duration = 0
        if is_vid:
            thumb_file = self._extract_video_thumbnail(out_path, temp_dir)
            try:
                cmd = [FFMPEG_EXE, "-i", str(out_path)]
                p = subprocess.run(cmd, stderr=subprocess.PIPE, stdout=subprocess.DEVNULL, text=True, timeout=10)
                m = re.search(r"Duration:\s*(\d+):(\d+):(\d+\.\d+)", p.stderr)
                if m:
                    h, mn, s = m.groups()
                    duration = int(h) * 3600 + int(mn) * 60 + float(s)
            except Exception:
                pass

        out_type = "video" if is_vid else ("photo" if is_img else "video")

        return {
            "type": out_type,
            "file_path": out_path,
            "file_paths": parts,
            "dir_path": temp_dir,
            "title": safe_name,
            "uploader": "TeraBox",
            "duration": duration,
            "thumbnail": file_info.get("thumb"),
            "thumb_file": thumb_file,
            "is_compressed": is_comp,
            "is_split": is_split,
            "filesize_mb": filesize_mb,
        }

    def _download_diskwala(
        self,
        url: str,
        temp_dir: Path,
        progress_callback: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> Dict[str, Any]:
        """
        Download files/videos from DiskWala (diskwala.com, diskwala.fun):
        1. Custom API endpoint if configured (DISKWALA_API_URL / DISKWALA_API_KEY).
        2. Direct resolution gateway (https://diskwala.fun/api/resolve).
        3. Web metadata & direct CDN scraping.
        Supports chunked resume-enabled streaming and live progress reporting.
        """
        if not requests:
            raise DownloaderError("Requests library not available.")

        file_id = extract_diskwala_id(url)
        logger.info(f"Extracting DiskWala file for id='{file_id}' (url={url})...")

        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
            ),
            "Accept": "application/json, text/plain, */*",
            "Referer": "https://diskwala.com/",
            "Origin": "https://diskwala.com",
        }

        file_info = None

        # Tier 1: Configured Custom API (e.g. diskwaladevapi or private resolver)
        api_url = getattr(config, "DISKWALA_API_URL", "").strip()
        api_key = getattr(config, "DISKWALA_API_KEY", "").strip()
        if api_url:
            try:
                custom_headers = dict(headers)
                if api_key:
                    custom_headers["x-api-key"] = api_key
                    custom_headers["Authorization"] = f"Bearer {api_key}"
                r = requests.post(api_url, json={"url": url, "id": file_id}, headers=custom_headers, timeout=20)
                if r.status_code == 200:
                    data = r.json()
                    dl = data.get("download_url") or data.get("downloadUrl") or data.get("url") or data.get("dlink")
                    if dl:
                        file_info = {
                            "file_name": data.get("file_name") or data.get("title") or f"diskwala_{file_id}.mp4",
                            "dlink": dl,
                            "size": int(data.get("size") or data.get("file_size") or 0),
                            "thumb": data.get("thumbnail") or data.get("thumb"),
                        }
            except Exception as e:
                logger.debug(f"Custom DiskWala API failed: {e}")

        # Tier 2: Public Resolver Gateways (thediskwala.com & playdiskwala.in)
        if not file_info:
            import urllib.parse
            encoded_url = urllib.parse.quote(url, safe="")
            free_endpoints = [
                f"https://thediskwala.com/api/diskwala-free?url={encoded_url}",
                f"https://playdiskwala.in/api/diskwala-free?url={encoded_url}",
            ]
            for ep in free_endpoints:
                try:
                    ref_host = "https://thediskwala.com/" if "thediskwala" in ep else "https://playdiskwala.in/"
                    r = requests.get(
                        ep,
                        headers={
                            "User-Agent": (
                                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                                "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
                            ),
                            "Referer": ref_host,
                            "Accept": "application/json, text/plain, */*",
                        },
                        timeout=12,
                    )
                    if r.status_code == 200:
                        data = r.json()
                        dl = (
                            data.get("downloadUrl")
                            or data.get("download_url")
                            or data.get("videoUrl")
                            or data.get("video_url")
                            or data.get("streamUrl")
                            or data.get("url")
                            or data.get("dlink")
                        )
                        if dl:
                            file_info = {
                                "file_name": data.get("title") or data.get("file_name") or f"diskwala_{file_id}.mp4",
                                "dlink": dl,
                                "size": int(data.get("size") or data.get("file_size") or 0),
                                "thumb": data.get("thumbnail") or data.get("thumb"),
                            }
                            break
                except Exception as e:
                    logger.debug(f"Free DiskWala resolver {ep} failed: {e}")

        # Tier 3: Upstream Multi-Platform Resolver (diskwala.fun/api/resolve)
        if not file_info:
            try:
                fun_resp = requests.post(
                    "https://diskwala.fun/api/resolve",
                    json={"url": url},
                    headers={
                        "Content-Type": "application/json",
                        "User-Agent": (
                            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                            "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
                        ),
                        "Referer": "https://diskwala.fun/",
                        "Origin": "https://diskwala.fun",
                        "Accept": "application/json",
                    },
                    timeout=15,
                )
                if fun_resp.status_code == 200:
                    data = fun_resp.json()
                    res = data.get("result") or data.get("data") or {}
                    dlink = res.get("downloadUrl") or res.get("watchUrl") or res.get("url") or res.get("dlink")
                    if dlink:
                        file_info = {
                            "file_name": res.get("title") or res.get("fileName") or f"diskwala_{file_id}.mp4",
                            "dlink": dlink,
                            "size": int(res.get("size") or res.get("fileSize") or 0),
                            "thumb": res.get("thumbnail") or res.get("thumb"),
                        }
            except Exception as e:
                logger.debug(f"DiskWala fun resolver failed: {e}")

        # Tier 4: Direct Webpage HTML Token / og:video Scraping
        if not file_info:
            try:
                candidate_urls = [url]
                if file_id:
                    candidate_urls.extend([
                        f"https://diskwala.com/app/{file_id}",
                        f"https://diskwala.fun/s/{file_id}",
                        f"https://www.diskwala.com/s/{file_id}",
                    ])
                for c_url in candidate_urls:
                    try:
                        r = requests.get(c_url, headers=headers, timeout=12, allow_redirects=True)
                        if r.status_code == 200:
                            html_text = r.text
                            v_match = re.search(r'property="og:video(?::secure_url)?"\s+content="([^"]+)"', html_text, re.I)
                            if not v_match:
                                v_match = re.search(r'content="([^"]+)"\s+property="og:video(?::secure_url)?"', html_text, re.I)
                            if not v_match:
                                v_match = re.search(r'(?:source\s+src|video\s+src)="([^"]+)"', html_text, re.I)

                            title_m = re.search(r'property="og:title"\s+content="([^"]+)"', html_text, re.I)
                            title = title_m.group(1).strip() if title_m else f"diskwala_{file_id}.mp4"

                            if v_match:
                                file_info = {
                                    "file_name": title,
                                    "dlink": v_match.group(1),
                                    "size": 0,
                                    "thumb": None,
                                }
                                break
                    except Exception:
                        pass
            except Exception as e:
                logger.debug(f"Direct HTML scraping for DiskWala failed: {e}")

        if not file_info or not file_info.get("dlink"):
            raise DownloaderError(
                "Unable to resolve DiskWala link. DiskWala links are protected by AppiCrypt DRM verification. "
                "To enable automated DiskWala downloads, configure a private resolver in .env (DISKWALA_API_URL and DISKWALA_API_KEY) "
                "or upload an active cookies.txt via /cookies."
            )

        file_name = file_info["file_name"]
        dlink = file_info["dlink"]
        expected_size = file_info.get("size", 0)

        # Sanitize filename
        safe_name = re.sub(r'[\\/*?:"<>|]', "", file_name).strip() or f"diskwala_{file_id}.mp4"
        if not any(safe_name.lower().endswith(ext) for ext in VIDEO_EXTS | IMAGE_EXTS):
            safe_name += ".mp4"
        out_path = temp_dir / safe_name

        dl_headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
            ),
            "Accept": "*/*",
            "Referer": "https://diskwala.com/",
            "Connection": "keep-alive",
        }

        logger.info(f"Downloading DiskWala file '{safe_name}'...")
        with requests.get(dlink, headers=dl_headers, stream=True, timeout=60) as resp:
            resp.raise_for_status()
            total_bytes = int(resp.headers.get("content-length", 0)) or expected_size
            downloaded = 0
            start_t = time.time()
            last_t = start_t
            last_bytes = 0

            with open(out_path, "wb") as f:
                for chunk in resp.iter_content(chunk_size=STREAM_CHUNK_SIZE):
                    if chunk:
                        f.write(chunk)
                        downloaded += len(chunk)
                        cur_t = time.time()
                        if progress_callback and (cur_t - last_t >= 1.5 or (total_bytes and downloaded >= total_bytes)):
                            elapsed = cur_t - last_t
                            speed = (downloaded - last_bytes) / elapsed if elapsed > 0 else 0
                            pct = (downloaded / total_bytes * 100) if total_bytes > 0 else 0
                            rem = (total_bytes - downloaded) if total_bytes > 0 else 0
                            eta = rem / speed if speed > 0 else 0
                            last_t = cur_t
                            last_bytes = downloaded
                            progress_callback({
                                "percent": pct,
                                "downloaded": downloaded,
                                "total": total_bytes,
                                "speed": speed,
                                "eta": eta,
                            })

        filesize_mb = out_path.stat().st_size / (1024 * 1024)
        is_vid = out_path.suffix.lower() in VIDEO_EXTS
        is_img = out_path.suffix.lower() in IMAGE_EXTS
        is_comp = False

        # Attempt optional compression or zero-loss splitting if video exceeds configured limit
        is_split = False
        parts = [out_path]
        if filesize_mb > config.MAX_FILE_SIZE_MB and is_vid and config.ENABLE_VIDEO_COMPRESSION:
            logger.info("DiskWala video exceeds %.0fMB (%.1f MB), attempting fast compression...", config.MAX_FILE_SIZE_MB, filesize_mb)
            compressed = self._compress_video_to_fit(out_path, temp_dir, duration=0)
            if compressed and compressed.exists():
                out_path = compressed
                filesize_mb = out_path.stat().st_size / (1024 * 1024)
                parts = [out_path]
                is_comp = True

        if not is_comp and filesize_mb > config.MAX_FILE_SIZE_MB and is_vid and config.AUTO_SPLIT_OVERSIZED_VIDEOS:
            split_parts = self._split_video_into_parts(out_path, temp_dir)
            if len(split_parts) > 1:
                parts = split_parts
                out_path = split_parts[0]
                is_split = True
                logger.info("Auto-split oversized DiskWala video into %d parts", len(parts))

        if not is_split and not is_comp and filesize_mb > config.MAX_FILE_SIZE_MB:
            raise DownloaderError(
                f"File is too large for Telegram bot delivery ({filesize_mb:.1f} MB exceeds {config.MAX_FILE_SIZE_MB:.0f} MB limit)."
            )

        # Extract crisp thumbnail for video
        thumb_file = None
        duration = 0
        if is_vid:
            thumb_file = self._extract_video_thumbnail(out_path, temp_dir)
            try:
                cmd = [FFMPEG_EXE, "-i", str(out_path)]
                p = subprocess.run(cmd, stderr=subprocess.PIPE, stdout=subprocess.DEVNULL, text=True, timeout=10)
                m = re.search(r"Duration:\s*(\d+):(\d+):(\d+\.\d+)", p.stderr)
                if m:
                    h, mn, s = m.groups()
                    duration = int(h) * 3600 + int(mn) * 60 + float(s)
            except Exception:
                pass

        out_type = "video" if is_vid else ("photo" if is_img else "video")

        return {
            "type": out_type,
            "file_path": out_path,
            "file_paths": parts,
            "dir_path": temp_dir,
            "title": safe_name,
            "uploader": "DiskWala",
            "duration": duration,
            "thumbnail": file_info.get("thumb"),
            "thumb_file": thumb_file,
            "is_compressed": is_comp,
            "is_split": is_split,
            "filesize_mb": filesize_mb,
        }

    def _download_tiktok(
        self,
        url: str,
        temp_dir: Path,
        progress_callback: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> Optional[Dict[str, Any]]:
        """
        Download TikTok media using high-speed watermark-free direct API (TikWM)
        with regional ISP bypass (essential for regions where tiktok.com is blocked).
        Supports:
        - Clean watermark-free HD videos
        - Photo slide/carousel albums
        - Video title, creator, cover art, and duration
        """
        if not requests:
            return None

        logger.info(f"Extracting TikTok media for {url} via direct bypass API...")
        api_url = "https://www.tikwm.com/api/"
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
            ),
            "Accept": "application/json, text/plain, */*",
        }

        try:
            resp = requests.post(
                api_url,
                data={"url": url, "hd": 1},
                headers=headers,
                timeout=15,
            )
            if resp.status_code != 200:
                logger.warning(f"TikWM API status {resp.status_code}")
                return None

            data = resp.json()
            if data.get("code") != 0 or not data.get("data"):
                logger.warning(f"TikWM API error: {data.get('msg')}")
                return None

            tt_data = data["data"]
            vid_id = str(tt_data.get("id") or int(time.time()))
            title = tt_data.get("title") or "TikTok Media"
            author = (tt_data.get("author") or {}).get("nickname") or (tt_data.get("author") or {}).get("unique_id") or "TikTok"
            duration = int(tt_data.get("duration") or 0)
            cover_url = tt_data.get("cover")

            # 1. Download Cover Art if available
            thumb_file = None
            if cover_url:
                try:
                    c_resp = requests.get(cover_url, headers=headers, timeout=10)
                    if c_resp.status_code == 200:
                        t_path = temp_dir / f"tiktok_thumb_{vid_id}.jpg"
                        with open(t_path, "wb") as f:
                            f.write(c_resp.content)
                        thumb_file = t_path
                except Exception:
                    thumb_file = None

            # 2. Check for Photo Carousel / Slide Images (single album message, sanitized)
            images = tt_data.get("images") or []
            if images:
                img_paths = []
                for idx, img_url in enumerate(images[:20]):
                    try:
                        i_resp = requests.get(img_url, headers=headers, timeout=15)
                        if i_resp.status_code == 200 and i_resp.content:
                            raw_path = temp_dir / f"tiktok_{vid_id}_{idx+1}.jpg"
                            with open(raw_path, "wb") as f:
                                f.write(i_resp.content)
                            clean_img = sanitize_image_file(raw_path) or raw_path
                            if clean_img.exists() and clean_img.stat().st_size > 100:
                                img_paths.append(clean_img)
                    except Exception as e:
                        logger.debug(f"Failed to download TikTok slide image {idx}: {e}")

                if img_paths:
                    return {
                        "type": "album",
                        "file_paths": img_paths,
                        "file_path": img_paths[0],
                        "dir_path": temp_dir,
                        "title": title,
                        "uploader": author,
                        "duration": 0,
                        "thumbnail": cover_url,
                        "thumb_file": thumb_file,
                        "filesize_mb": sum(p.stat().st_size for p in img_paths) / (1024 * 1024),
                    }

            # 3. Video Download (HD preferred, fallback to standard non-watermarked)
            video_url = tt_data.get("hdplay") or tt_data.get("play")
            if not video_url:
                return None

            video_path = temp_dir / f"tiktok_{vid_id}.mp4"
            with requests.get(video_url, headers=headers, stream=True, timeout=30) as v_resp:
                v_resp.raise_for_status()
                total_bytes = int(v_resp.headers.get("content-length", 0)) or int(tt_data.get("hd_size") or tt_data.get("size") or 0)
                downloaded = 0
                start_t = time.time()
                last_t = start_t
                last_bytes = 0

                with open(video_path, "wb") as f:
                    for chunk in v_resp.iter_content(chunk_size=STREAM_CHUNK_SIZE):
                        if chunk:
                            f.write(chunk)
                            downloaded += len(chunk)
                            cur_t = time.time()
                            if progress_callback and (cur_t - last_t >= 1.5 or (total_bytes and downloaded >= total_bytes)):
                                elapsed = cur_t - last_t
                                speed = (downloaded - last_bytes) / elapsed if elapsed > 0 else 0
                                pct = (downloaded / total_bytes * 100) if total_bytes > 0 else 0
                                rem = (total_bytes - downloaded) if total_bytes > 0 else 0
                                eta = rem / speed if speed > 0 else 0
                                last_t = cur_t
                                last_bytes = downloaded
                                progress_callback({
                                    "percent": pct,
                                    "downloaded": downloaded,
                                    "total": total_bytes,
                                    "speed": speed,
                                    "eta": eta,
                                })

            filesize_mb = video_path.stat().st_size / (1024 * 1024)
            is_split = False
            parts = [video_path]

            if not thumb_file:
                thumb_file = self._extract_video_thumbnail(video_path, temp_dir)

            if filesize_mb > self._get_effective_upload_limit_mb() and config.AUTO_SPLIT_OVERSIZED_VIDEOS:
                split_parts = self._split_video_into_parts(video_path, temp_dir)
                if len(split_parts) > 1:
                    parts = split_parts
                    video_path = split_parts[0]
                    is_split = True

            return {
                "type": "video",
                "file_path": video_path,
                "file_paths": parts,
                "dir_path": temp_dir,
                "title": title,
                "uploader": author,
                "duration": duration,
                "thumbnail": cover_url,
                "thumb_file": thumb_file,
                "filesize_mb": filesize_mb,
                "is_split": is_split,
            }

        except Exception as e:
            logger.warning(f"TikTok direct extractor exception: {e}")
            return None

    def _download_tiktok_audio(
        self,
        url: str,
        temp_dir: Path,
        progress_callback: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> Optional[Dict[str, Any]]:
        """Direct audio extraction for TikTok via TikWM API."""
        if not requests:
            return None

        try:
            api_url = "https://www.tikwm.com/api/"
            headers = {"User-Agent": "Mozilla/5.0"}
            resp = requests.post(api_url, data={"url": url}, headers=headers, timeout=12)
            if resp.status_code != 200:
                return None
            data = resp.json()
            if data.get("code") != 0 or not data.get("data"):
                return None

            tt_data = data["data"]
            vid_id = str(tt_data.get("id") or int(time.time()))
            title = tt_data.get("title") or "TikTok Audio"
            author = (tt_data.get("author") or {}).get("nickname") or "TikTok"
            music_url = tt_data.get("music") or tt_data.get("play")
            if not music_url:
                return None

            # Download audio stream
            raw_audio_path = temp_dir / f"tiktok_{vid_id}.raw"
            r = requests.get(music_url, headers=headers, stream=True, timeout=20)
            if r.status_code != 200:
                return None

            with open(raw_audio_path, "wb") as f:
                for chunk in r.iter_content(chunk_size=32768):
                    if chunk:
                        f.write(chunk)

            # Download thumbnail for album art
            thumb_file = None
            cover_url = tt_data.get("cover")
            if cover_url:
                try:
                    c_resp = requests.get(cover_url, headers=headers, timeout=8)
                    if c_resp.status_code == 200:
                        thumb_file = temp_dir / f"tiktok_cover_{vid_id}.jpg"
                        with open(thumb_file, "wb") as f:
                            f.write(c_resp.content)
                except Exception:
                    thumb_file = None

            # Convert to standard 192k MP3 using FFmpeg
            clean_title = re.sub(r'[\\/*?:"<>|]', "", title)[:40].strip() or "TikTok_Audio"
            mp3_path = temp_dir / f"{clean_title}.mp3"
            cmd = [
                FFMPEG_EXE,
                "-y",
                "-i", str(raw_audio_path),
                "-vn",
                "-acodec", "libmp3lame",
                "-b:a", "192k",
                str(mp3_path),
            ]
            subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True, timeout=30)
            try:
                raw_audio_path.unlink()
            except Exception:
                pass

            filesize_mb = mp3_path.stat().st_size / (1024 * 1024)
            return {
                "file_path": mp3_path,
                "thumb_file": thumb_file,
                "dir_path": temp_dir,
                "title": title,
                "uploader": author,
                "duration": int(tt_data.get("duration") or 0),
                "filesize_mb": filesize_mb,
            }
        except Exception as e:
            logger.warning(f"TikTok audio direct conversion failed: {e}")
            return None

    def _get_instagram_metadata(self, shortcode: str) -> Dict[str, Any]:
        """
        Extract authentic caption, author username, and duration from Instagram logged-out embed context.
        """
        result = {
            "title": "Instagram Post",
            "uploader": "Instagram",
            "duration": 0,
        }
        if not requests:
            return result

        candidates = [
            f"https://www.instagram.com/reel/{shortcode}/embed/captioned/",
            f"https://www.instagram.com/p/{shortcode}/embed/captioned/",
        ]
        bot_headers = {
            "User-Agent": "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
        }

        for emb_url in candidates:
            try:
                r = requests.get(emb_url, headers=bot_headers, timeout=8, allow_redirects=False)
                if r.status_code == 200 and r.text:
                    html_text = r.text
                    idx = html_text.find('"contextJSON":')
                    if idx != -1:
                        decoder = json.JSONDecoder()
                        raw_str, _ = decoder.raw_decode(html_text[idx + len('"contextJSON":'):])
                        if raw_str:
                            ctx_obj = json.loads(raw_str)
                            gql_media = (ctx_obj.get("gql_data") or {}).get("shortcode_media") or {}
                            edges = (gql_media.get("edge_media_to_caption") or {}).get("edges") or []
                            if edges and edges[0].get("node", {}).get("text"):
                                result["title"] = edges[0]["node"]["text"].strip()
                            owner = gql_media.get("owner") or {}
                            if owner.get("username"):
                                result["uploader"] = owner["username"]
                            if gql_media.get("video_duration"):
                                result["duration"] = int(gql_media["video_duration"])
                            return result

                    if BeautifulSoup:
                        soup = BeautifulSoup(html_text, "html.parser")
                        og_desc = soup.find("meta", property="og:description")
                        og_title = soup.find("meta", property="og:title")
                        if og_desc and og_desc.get("content"):
                            result["title"] = og_desc["content"].strip()
                        if og_title and og_title.get("content"):
                            t_val = og_title["content"].strip()
                            if "@" in t_val:
                                result["uploader"] = t_val.split("@")[-1].split(")")[0].strip()
                        if result["title"] != "Instagram Post":
                            return result
            except Exception as e:
                logger.debug("Instagram embed metadata extraction failed for %s: %s", shortcode, e)

        return result

    def _download_instagram_saveinsta(
        self,
        canonical_url: str,
        shortcode: str,
        temp_dir: Path,
        meta_info: Dict[str, Any],
    ) -> Optional[Dict[str, Any]]:
        """
        Download Instagram reel, video, photo, or multi-item carousel album using SaveInsta API
        with JWT token decoding directly to Meta CDN endpoints.
        """
        if not requests:
            return None

        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
            ),
            "Referer": "https://saveinsta.to/en",
        }

        try:
            h_res = requests.get("https://saveinsta.to/en", headers=headers, timeout=10)
            if h_res.status_code != 200:
                return None
            k_exp_m = re.search(r'k_exp\s*=\s*["\']([^"\']+)["\']', h_res.text)
            k_token_m = re.search(r'k_token\s*=\s*["\']([^"\']+)["\']', h_res.text)
            if not k_exp_m or not k_token_m:
                return None
            k_exp = k_exp_m.group(1)
            k_token = k_token_m.group(1)

            v_res = requests.post(
                "https://saveinsta.to/api/userverify",
                data={"url": canonical_url},
                headers={**headers, "X-Requested-With": "XMLHttpRequest", "Origin": "https://saveinsta.to"},
                timeout=10,
            )
            cftoken = (v_res.json() if v_res.status_code == 200 else {}).get("token")
            if not cftoken:
                return None

            s_data = {
                "q": canonical_url,
                "t": "media",
                "lang": "en",
                "v": "v2",
                "k_exp": k_exp,
                "k_token": k_token,
                "cftoken": cftoken,
            }
            s_res = requests.post(
                "https://saveinsta.to/api/ajaxSearch",
                data=s_data,
                headers={**headers, "X-Requested-With": "XMLHttpRequest", "Origin": "https://saveinsta.to"},
                timeout=18,
            )
            if s_res.status_code != 200:
                return None
            s_json = s_res.json()
            if s_json.get("status") != "ok":
                return None
            d_html = s_json.get("data", "")
            if not d_html:
                return None

            li_items = re.findall(r'<li\b[^>]*>([\s\S]*?)</li>', d_html) or [d_html]
            tasks = []

            for idx, li_block in enumerate(li_items[:20]):
                btn_matches = re.findall(r'href=["\'](https://dl\.snapcdn\.app/saveinsta\?token=[^\s"\'<>]+)["\']', li_block)
                if not btn_matches:
                    continue

                best_url = None
                is_vid = False
                for b_url in btn_matches:
                    t_val = urllib.parse.parse_qs(urllib.parse.urlparse(b_url).query).get("token", [""])[0]
                    if t_val:
                        try:
                            payload = t_val.split(".")[1]
                            padded = payload + "=" * (-len(payload) % 4)
                            d = json.loads(base64.urlsafe_b64decode(padded).decode("utf-8"))
                            direct = d.get("url", "")
                            if ".mp4" in direct or "video" in direct:
                                best_url = direct
                                is_vid = True
                                break
                        except Exception:
                            pass

                if not best_url:
                    first_b = btn_matches[0]
                    t_val = urllib.parse.parse_qs(urllib.parse.urlparse(first_b).query).get("token", [""])[0]
                    if t_val:
                        try:
                            payload = t_val.split(".")[1]
                            padded = payload + "=" * (-len(payload) % 4)
                            d = json.loads(base64.urlsafe_b64decode(padded).decode("utf-8"))
                            best_url = d.get("url") or first_b
                        except Exception:
                            best_url = first_b
                    else:
                        best_url = first_b
                    is_vid = False

                if best_url:
                    ext = ".mp4" if is_vid else ".jpg"
                    dest_path = temp_dir / f"ig_si_{shortcode}_{idx}{ext}"
                    tasks.append((idx, best_url, is_vid, dest_path))

            if not tasks:
                return None

            downloaded_files: List[Path] = []
            ua_header = {"User-Agent": headers["User-Agent"]}

            def _dl_single_task(task_item):
                i_idx, b_url, is_v, d_path = task_item
                try:
                    dl_resp = requests.get(b_url, headers=ua_header, stream=True, timeout=30)
                    if dl_resp.status_code == 200:
                        with open(d_path, "wb") as f:
                            for chunk in dl_resp.iter_content(STREAM_CHUNK_SIZE):
                                f.write(chunk)
                        if is_v:
                            return (i_idx, d_path)
                        else:
                            val_img = sanitize_image_file(d_path)
                            if val_img:
                                return (i_idx, val_img)
                except Exception as dle:
                    logger.debug("SaveInsta download task %s error: %s", i_idx, dle)
                return (i_idx, None)

            if len(tasks) == 1:
                _, res_f = _dl_single_task(tasks[0])
                if res_f:
                    downloaded_files.append(res_f)
            else:
                with ThreadPoolExecutor(max_workers=min(len(tasks), 5)) as pool:
                    res_items = list(pool.map(_dl_single_task, tasks))
                    res_items.sort(key=lambda x: x[0])
                    for _, res_f in res_items:
                        if res_f:
                            downloaded_files.append(res_f)

            if not downloaded_files:
                return None

            title = meta_info.get("title") or "Instagram Post"
            author = meta_info.get("uploader") or "Instagram"
            duration = meta_info.get("duration", 0)

            if len(downloaded_files) == 1:
                target = downloaded_files[0]
                mb = target.stat().st_size / (1024 * 1024)
                is_single_vid = target.suffix.lower() in VIDEO_EXTS
                thumb_file = self._extract_video_thumbnail(target, temp_dir) if is_single_vid else None
                return {
                    "type": "video" if is_single_vid else "photo",
                    "file_path": target,
                    "file_paths": [target],
                    "dir_path": temp_dir,
                    "title": title,
                    "uploader": author,
                    "duration": duration,
                    "thumbnail": None,
                    "thumb_file": thumb_file,
                    "filesize_mb": mb,
                }
            else:
                mb = sum(f.stat().st_size for f in downloaded_files) / (1024 * 1024)
                return {
                    "type": "album",
                    "file_path": downloaded_files[0],
                    "file_paths": downloaded_files,
                    "dir_path": temp_dir,
                    "title": title,
                    "uploader": author,
                    "duration": 0,
                    "thumbnail": None,
                    "filesize_mb": mb,
                }
        except Exception as e:
            logger.debug("SaveInsta extraction failed for %s: %s", shortcode, e)
            return None

    def _download_instagram_cobalt(
        self,
        canonical_url: str,
        shortcode: str,
        temp_dir: Path,
        meta_info: Dict[str, Any],
    ) -> Optional[Dict[str, Any]]:
        """
        Download Instagram media using public Cobalt instances.
        """
        if not requests:
            return None

        instances = [
            "https://cobaltapi.cjs.nz/",
        ]

        title = meta_info.get("title") or "Instagram Post"
        author = meta_info.get("uploader") or "Instagram"
        duration = meta_info.get("duration", 0)

        for inst in instances:
            try:
                c_resp = requests.post(
                    inst,
                    json={"url": canonical_url},
                    headers={
                        "Content-Type": "application/json",
                        "Accept": "application/json",
                        "User-Agent": "UniversalMediaDownloader/1.0",
                    },
                    timeout=15,
                )
                if c_resp.status_code != 200:
                    continue
                c_data = c_resp.json()
                status = c_data.get("status")

                if status in ("redirect", "tunnel") and c_data.get("url"):
                    media_url = c_data["url"]
                    fn = c_data.get("filename", "")
                    is_vid = fn.endswith(".mp4") or "reel" in canonical_url or "/tv/" in canonical_url
                    ext = ".mp4" if is_vid else ".jpg"
                    dest = temp_dir / f"ig_cobalt_{shortcode}{ext}"
                    dl = requests.get(media_url, headers={"User-Agent": "Mozilla/5.0"}, stream=True, timeout=30)
                    if dl.status_code == 200:
                        with open(dest, "wb") as f:
                            for chunk in dl.iter_content(STREAM_CHUNK_SIZE):
                                f.write(chunk)
                        if is_vid:
                            mb = dest.stat().st_size / (1024 * 1024)
                            thumb_file = self._extract_video_thumbnail(dest, temp_dir)
                            return {
                                "type": "video",
                                "file_path": dest,
                                "file_paths": [dest],
                                "dir_path": temp_dir,
                                "title": title,
                                "uploader": author,
                                "duration": duration,
                                "thumbnail": None,
                                "thumb_file": thumb_file,
                                "filesize_mb": mb,
                            }
                        else:
                            val_img = sanitize_image_file(dest) or dest
                            mb = val_img.stat().st_size / (1024 * 1024)
                            return {
                                "type": "photo",
                                "file_path": val_img,
                                "file_paths": [val_img],
                                "dir_path": temp_dir,
                                "title": title,
                                "uploader": author,
                                "duration": 0,
                                "thumbnail": None,
                                "filesize_mb": mb,
                            }
                elif status == "picker" and c_data.get("picker"):
                    picker_items = c_data["picker"]
                    picker_tasks = []
                    for idx, item in enumerate(picker_items[:20]):
                        p_url = item.get("url")
                        if not p_url:
                            continue
                        p_type = item.get("type", "photo")
                        is_vid = (p_type == "video")
                        ext = ".mp4" if is_vid else ".jpg"
                        dest = temp_dir / f"ig_cobalt_picker_{shortcode}_{idx}{ext}"
                        picker_tasks.append((idx, p_url, is_vid, dest))

                    downloaded_files: List[Path] = []

                    def _dl_cobalt_item(task_item):
                        i_idx, p_url, is_v, d_path = task_item
                        try:
                            dl = requests.get(p_url, headers={"User-Agent": "Mozilla/5.0"}, stream=True, timeout=30)
                            if dl.status_code == 200:
                                with open(d_path, "wb") as f:
                                    for chunk in dl.iter_content(STREAM_CHUNK_SIZE):
                                        f.write(chunk)
                                if is_v:
                                    return (i_idx, d_path)
                                else:
                                    val_img = sanitize_image_file(d_path)
                                    if val_img:
                                        return (i_idx, val_img)
                        except Exception as ce:
                            logger.debug("Cobalt item %s error: %s", i_idx, ce)
                        return (i_idx, None)

                    if len(picker_tasks) == 1:
                        _, res_f = _dl_cobalt_item(picker_tasks[0])
                        if res_f:
                            downloaded_files.append(res_f)
                    elif len(picker_tasks) > 1:
                        with ThreadPoolExecutor(max_workers=min(len(picker_tasks), 5)) as pool:
                            c_items = list(pool.map(_dl_cobalt_item, picker_tasks))
                            c_items.sort(key=lambda x: x[0])
                            for _, res_f in c_items:
                                if res_f:
                                    downloaded_files.append(res_f)

                    if downloaded_files:
                        if len(downloaded_files) == 1:
                            target = downloaded_files[0]
                            mb = target.stat().st_size / (1024 * 1024)
                            is_single_vid = target.suffix.lower() in VIDEO_EXTS
                            thumb_file = self._extract_video_thumbnail(target, temp_dir) if is_single_vid else None
                            return {
                                "type": "video" if is_single_vid else "photo",
                                "file_path": target,
                                "file_paths": [target],
                                "dir_path": temp_dir,
                                "title": title,
                                "uploader": author,
                                "duration": duration,
                                "thumbnail": None,
                                "thumb_file": thumb_file,
                                "filesize_mb": mb,
                            }
                        else:
                            mb = sum(f.stat().st_size for f in downloaded_files) / (1024 * 1024)
                            return {
                                "type": "album",
                                "file_path": downloaded_files[0],
                                "file_paths": downloaded_files,
                                "dir_path": temp_dir,
                                "title": title,
                                "uploader": author,
                                "duration": 0,
                                "thumbnail": None,
                                "filesize_mb": mb,
                            }
            except Exception as e:
                logger.debug("Cobalt instance %s failed for %s: %s", inst, shortcode, e)
                continue

        return None

    def _download_instagram(self, url: str, temp_dir: Path) -> Optional[Dict[str, Any]]:
        """
        Download Instagram posts (single photos, multi-image carousels, mixed albums, or reels)
        using multi-strategy extraction:
        1. SaveInsta engine (works seamlessly without cookies for reels, posts, albums)
        2. Cobalt engine (direct high-speed CDN resolver)
        3. Instaloader engine (with session cookies if available)
        4. gallery-dl engine (with canonical URL and session cookies if available)
        5. yt-dlp with TLS browser impersonation
        6. Logged-out GraphQL Polaris query with live LSD token & session cookies
        7. Embed page & OpenGraph meta tag extractor (with mirror fallbacks)
        8. Instagram public oEmbed API
        """
        if not requests:
            return None

        shortcode = extract_instagram_shortcode(url)
        if not shortcode:
            return None

        canonical_url = f"https://www.instagram.com/p/{shortcode}/"

        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
            ),
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
        }

        meta_info = self._get_instagram_metadata(shortcode)

        silent_fallback: Optional[Dict[str, Any]] = None

        # Strategy 1: SaveInsta Engine (works without cookies across reels, photos, carousels)
        try:
            si_res = self._download_instagram_saveinsta(canonical_url, shortcode, temp_dir, meta_info)
            if si_res:
                if si_res.get("type") == "video" and not self._has_audio_stream(si_res["file_path"]):
                    logger.warning("SaveInsta returned video without audio for %s; trying next engine for audio...", shortcode)
                    silent_fallback = si_res
                else:
                    return si_res
        except Exception as e:
            logger.debug("SaveInsta extraction failed for %s: %s", shortcode, e)

        # Strategy 2: Cobalt Engine (direct high-speed CDN resolver)
        try:
            cobalt_res = self._download_instagram_cobalt(canonical_url, shortcode, temp_dir, meta_info)
            if cobalt_res:
                if cobalt_res.get("type") == "video" and not self._has_audio_stream(cobalt_res["file_path"]):
                    logger.warning("Cobalt returned video without audio for %s; trying next engine for audio...", shortcode)
                    if not silent_fallback:
                        silent_fallback = cobalt_res
                else:
                    return cobalt_res
        except Exception as e:
            logger.debug("Cobalt instagram extraction failed for %s: %s", shortcode, e)

        # Strategy 1: Instaloader Engine (handles photos, multi-image carousels, videos, reels)
        if instaloader:
            try:
                L = instaloader.Instaloader(
                    download_pictures=True,
                    download_videos=True,
                    download_video_thumbnails=False,
                    save_metadata=False,
                    compress_json=False,
                    post_metadata_txt_pattern="",
                    max_connection_attempts=2,
                    dirname_pattern=str(temp_dir),
                )
                if getattr(config, "COOKIES_FILE", None) and self._is_valid_cookie_file(config.COOKIES_FILE):
                    try:
                        cj = http.cookiejar.MozillaCookieJar(str(config.COOKIES_FILE))
                        cj.load(ignore_discard=True, ignore_expires=True)
                        for cookie in cj:
                            if "instagram.com" in (cookie.domain or ""):
                                L.context._session.cookies.set_cookie(cookie)
                    except Exception as ce:
                        logger.debug("Failed to inject cookies into Instaloader: %s", ce)

                post = instaloader.Post.from_shortcode(L.context, shortcode)
                caption = post.caption or "Instagram Post"
                author = post.owner_username or "Instagram"

                L.download_post(post, target="media")

                all_files = sorted([f for f in temp_dir.rglob("*") if f.is_file()], key=lambda f: f.name)
                media_files: List[Path] = []
                for f in all_files:
                    if f.suffix.lower() in VIDEO_EXTS:
                        media_files.append(f)
                    elif f.suffix.lower() in IMAGE_EXTS:
                        valid_img = sanitize_image_file(f)
                        if valid_img:
                            media_files.append(valid_img)

                if media_files:
                    if len(media_files) == 1:
                        target = media_files[0]
                        mb = target.stat().st_size / (1024 * 1024)
                        is_vid = target.suffix.lower() in VIDEO_EXTS
                        thumb_file = self._extract_video_thumbnail(target, temp_dir) if is_vid else None
                        return {
                            "type": "video" if is_vid else "photo",
                            "file_path": target,
                            "file_paths": [target],
                            "dir_path": temp_dir,
                            "title": caption,
                            "uploader": author,
                            "duration": 0,
                            "thumbnail": None,
                            "thumb_file": thumb_file,
                            "filesize_mb": mb,
                        }
                    else:
                        mb = sum(f.stat().st_size for f in media_files) / (1024 * 1024)
                        return {
                            "type": "album",
                            "file_path": media_files[0],
                            "file_paths": media_files,
                            "dir_path": temp_dir,
                            "title": caption,
                            "uploader": author,
                            "duration": 0,
                            "thumbnail": None,
                            "filesize_mb": mb,
                        }
            except Exception as e:
                logger.debug("Instaloader extraction failed for %s: %s", shortcode, e)

        # Strategy 2: gallery-dl engine with canonical clean URL
        try:
            gdl_res = self._download_gallery_dl(canonical_url, temp_dir)
            if gdl_res:
                return gdl_res
        except Exception as e:
            logger.debug("gallery-dl instagram extraction failed for %s: %s", shortcode, e)

        # Strategy 3: yt-dlp with TLS browser impersonation (explicitly merge video + audio)
        try:
            ydl_opts = self._get_ydl_base_opts(use_cookies=True)
            ydl_opts.update({
                "paths": {"home": temp_dir.as_posix()},
                "outtmpl": {"default": "%(id).30s.%(ext)s"},
                "format": "bestvideo+bestaudio/best",
                "merge_output_format": "mp4",
            })
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(canonical_url, download=True)
            files = [f for f in temp_dir.glob("*") if f.is_file() and not f.name.startswith(("ig_si_", "ig_cobalt_"))]
            vid_files = [f for f in files if f.suffix.lower() in VIDEO_EXTS]
            img_files = [f for f in files if f.suffix.lower() in IMAGE_EXTS]
            if vid_files:
                target = vid_files[0]
                mb = target.stat().st_size / (1024 * 1024)
                thumb_file = self._extract_video_thumbnail(target, temp_dir)
                return {
                    "type": "video",
                    "file_path": target,
                    "file_paths": [target],
                    "dir_path": temp_dir,
                    "title": (info or {}).get("title") or "Instagram Video",
                    "uploader": (info or {}).get("uploader") or "Instagram",
                    "duration": int((info or {}).get("duration") or 0),
                    "thumbnail": (info or {}).get("thumbnail"),
                    "thumb_file": thumb_file,
                    "filesize_mb": mb,
                }
            elif img_files:
                target = img_files[0]
                valid_img = sanitize_image_file(target)
                if valid_img:
                    mb = valid_img.stat().st_size / (1024 * 1024)
                    return {
                        "type": "photo",
                        "file_path": valid_img,
                        "file_paths": [valid_img],
                        "dir_path": temp_dir,
                        "title": (info or {}).get("title") or "Instagram Photo",
                        "uploader": (info or {}).get("uploader") or "Instagram",
                        "duration": 0,
                        "thumbnail": None,
                        "filesize_mb": mb,
                    }
        except Exception as e:
            logger.debug("yt-dlp instagram direct extraction failed for %s: %s", shortcode, e)

        # Strategy 4: Logged-out GraphQL Polaris query with live LSD token & session cookies
        try:
            sess = requests.Session()
            sess.headers.update(headers)
            r_init = sess.get("https://www.instagram.com/", timeout=8)
            lsd_match = (
                re.search(r'\["LSD",\[\],\{"token":"([^"]+)"', r_init.text)
                or re.search(r'"LSD",\[\],\{"token":"([^"]+)"', r_init.text)
                or re.search(r'name="lsd"\s+value="([^"]+)"', r_init.text)
            )
            lsd = lsd_match.group(1) if lsd_match else secrets.token_hex(12)

            for doc_id in ("27130156389949648", "27128499623469141"):
                variables = {
                    "shortcode": shortcode,
                    "__relay_internal__pv__PolarisAIGMMediaWebLabelEnabledrelayprovider": False,
                }
                gql_data = {
                    "variables": json.dumps(variables, separators=(",", ":")),
                    "doc_id": doc_id,
                    "server_timestamps": "true",
                    "lsd": lsd,
                }
                gql_headers = {
                    **headers,
                    "Content-Type": "application/x-www-form-urlencoded",
                    "X-Fb-Friendly-Name": "PolarisLoggedOutDesktopWWWPostRootContentQuery",
                    "X-Fb-Lsd": lsd,
                    "X-IG-App-ID": "936619743392459",
                    "X-ASBD-ID": "129477",
                    "X-CSRFToken": sess.cookies.get("csrftoken", ""),
                }
                gr = sess.post("https://www.instagram.com/graphql/query/", data=gql_data, headers=gql_headers, timeout=10)
                if gr.status_code == 200 and gr.headers.get("content-type", "").startswith("application/json"):
                    gdata = gr.json()
                    media_data = gdata.get("data", {}).get("xdt_shortcode_media") or gdata.get("data", {}).get("shortcode_media")
                    if media_data:
                        caption = (((media_data.get("edge_media_to_caption") or {}).get("edges") or [{}])[0].get("node") or {}).get("text") or "Instagram Post"
                        author = (media_data.get("owner") or {}).get("username") or "Instagram"
                        edges = (media_data.get("edge_sidecar_to_children") or {}).get("edges") or []
                        items_to_download = []
                        if edges:
                            for edge in edges[:20]:
                                node = edge.get("node") or {}
                                if node.get("is_video") and node.get("video_url"):
                                    items_to_download.append(("video", node.get("video_url")))
                                elif node.get("display_url"):
                                    items_to_download.append(("photo", node.get("display_url")))
                        else:
                            if media_data.get("is_video") and media_data.get("video_url"):
                                items_to_download.append(("video", media_data.get("video_url")))
                            elif media_data.get("display_url"):
                                items_to_download.append(("photo", media_data.get("display_url")))

                        downloaded: List[Path] = []
                        for idx, (m_type, m_url) in enumerate(items_to_download):
                            ext = ".mp4" if m_type == "video" else ".jpg"
                            fpath = temp_dir / f"ig_gql_{shortcode}_{idx}{ext}"
                            r_dl = sess.get(m_url, headers=headers, stream=(m_type == "video"), timeout=25)
                            if r_dl.status_code == 200:
                                with open(fpath, "wb") as f:
                                    for chunk in r_dl.iter_content(STREAM_CHUNK_SIZE):
                                        f.write(chunk)
                                if m_type == "video":
                                    downloaded.append(fpath)
                                else:
                                    v_img = sanitize_image_file(fpath)
                                    if v_img:
                                        downloaded.append(v_img)

                        if downloaded:
                            if len(downloaded) == 1:
                                target = downloaded[0]
                                mb = target.stat().st_size / (1024 * 1024)
                                is_vid = target.suffix.lower() in VIDEO_EXTS
                                thumb_file = self._extract_video_thumbnail(target, temp_dir) if is_vid else None
                                return {
                                    "type": "video" if is_vid else "photo",
                                    "file_path": target,
                                    "file_paths": [target],
                                    "dir_path": temp_dir,
                                    "title": caption,
                                    "uploader": author,
                                    "duration": 0,
                                    "thumbnail": None,
                                    "thumb_file": thumb_file,
                                    "filesize_mb": mb,
                                }
                            else:
                                mb = sum(f.stat().st_size for f in downloaded) / (1024 * 1024)
                                return {
                                    "type": "album",
                                    "file_path": downloaded[0],
                                    "file_paths": downloaded,
                                    "dir_path": temp_dir,
                                    "title": caption,
                                    "uploader": author,
                                    "duration": 0,
                                    "thumbnail": None,
                                    "filesize_mb": mb,
                                }
        except Exception as e:
            logger.debug("Instagram GraphQL fallback failed for %s: %s", shortcode, e)

        # Strategy 5: OpenGraph & Embed extraction (handles photo & video posts)
        try:
            embed_candidates = [
                f"https://www.instagram.com/p/{shortcode}/embed/captioned/",
                f"https://eeinstagram.com/p/{shortcode}/",
            ]
            for embed_url in embed_candidates:
                try:
                    r_emb = requests.get(embed_url, headers=headers, timeout=10)
                    if r_emb.status_code == 200 and len(r_emb.text) > 200:
                        soup = BeautifulSoup(r_emb.text, "html.parser") if BeautifulSoup else None
                        og_vid = None
                        og_img = None
                        og_title = "Instagram Post"

                        if soup:
                            v_tag = soup.find("meta", property="og:video") or soup.find("meta", property="og:video:secure_url")
                            if v_tag and v_tag.get("content"):
                                og_vid = v_tag["content"]
                            i_tag = soup.find("meta", property="og:image") or soup.find("meta", property="og:image:secure_url")
                            if i_tag and i_tag.get("content") and "static.cdninstagram.com" not in i_tag["content"]:
                                og_img = i_tag["content"]
                            t_tag = soup.find("meta", property="og:title")
                            if t_tag and t_tag.get("content"):
                                og_title = t_tag["content"]

                        if not og_vid:
                            vid_match = re.search(r'property="og:video(?::secure_url)?"\s+content="([^"]+)"', r_emb.text)
                            if vid_match:
                                og_vid = vid_match.group(1)
                        if not og_img:
                            img_match = re.search(r'property="og:image(?::secure_url)?"\s+content="([^"]+)"', r_emb.text)
                            if img_match and "static.cdninstagram.com" not in img_match.group(1):
                                og_img = img_match.group(1)

                        if og_vid:
                            fpath = temp_dir / f"ig_emb_{shortcode}.mp4"
                            r_v = requests.get(og_vid, headers=headers, stream=True, timeout=25)
                            if r_v.status_code == 200:
                                with open(fpath, "wb") as f:
                                    for chunk in r_v.iter_content(STREAM_CHUNK_SIZE):
                                        f.write(chunk)
                                if fpath.stat().st_size > 1024:
                                    mb = fpath.stat().st_size / (1024 * 1024)
                                    thumb_file = self._extract_video_thumbnail(fpath, temp_dir)
                                    return {
                                        "type": "video",
                                        "file_path": fpath,
                                        "file_paths": [fpath],
                                        "dir_path": temp_dir,
                                        "title": og_title,
                                        "uploader": "Instagram",
                                        "duration": 0,
                                        "thumbnail": None,
                                        "thumb_file": thumb_file,
                                        "filesize_mb": mb,
                                    }
                        elif og_img:
                            fpath = temp_dir / f"ig_emb_{shortcode}.jpg"
                            r_i = requests.get(og_img, headers=headers, timeout=20)
                            if r_i.status_code == 200 and r_i.content:
                                with open(fpath, "wb") as f:
                                    f.write(r_i.content)
                                valid_img = sanitize_image_file(fpath)
                                if valid_img:
                                    mb = valid_img.stat().st_size / (1024 * 1024)
                                    return {
                                        "type": "photo",
                                        "file_path": valid_img,
                                        "file_paths": [valid_img],
                                        "dir_path": temp_dir,
                                        "title": og_title,
                                        "uploader": "Instagram",
                                        "duration": 0,
                                        "thumbnail": None,
                                        "filesize_mb": mb,
                                    }
                except Exception as e_emb:
                    logger.debug("Embed candidate %s failed: %s", embed_url, e_emb)
        except Exception as e:
            logger.debug("OpenGraph embed extraction failed for %s: %s", shortcode, e)

        # Strategy 6: Official Instagram public oEmbed API
        is_reel_link = any(p in url.lower() for p in ("/reel/", "/reels/", "/tv/"))
        if not is_reel_link:
            try:
                oembed_url = f"https://www.instagram.com/api/v1/oembed/?url={canonical_url}"
                r = requests.get(oembed_url, headers=headers, timeout=12)
                if r.status_code == 200:
                    data = r.json()
                    caption = data.get("title") or "Instagram Post"
                    author = data.get("author_name") or "Instagram"
                    thumb_url = data.get("thumbnail_url")
                    if thumb_url and "static.cdninstagram.com" not in thumb_url:
                        fpath = temp_dir / f"ig_{shortcode}.jpg"
                        resp = requests.get(thumb_url, headers=headers, timeout=20)
                        if resp.status_code == 200 and resp.content:
                            with open(fpath, "wb") as f:
                                f.write(resp.content)
                            valid_img = sanitize_image_file(fpath)
                            if valid_img:
                                mb = valid_img.stat().st_size / (1024 * 1024)
                                return {
                                    "type": "photo",
                                    "file_path": valid_img,
                                    "file_paths": [valid_img],
                                    "dir_path": temp_dir,
                                    "title": caption,
                                    "uploader": author,
                                    "duration": 0,
                                    "thumbnail": None,
                                    "filesize_mb": mb,
                                }
            except Exception as e:
                logger.debug("Instagram oEmbed API failed for %s: %s", shortcode, e)

        if silent_fallback and silent_fallback.get("file_path") and Path(silent_fallback["file_path"]).exists():
            return silent_fallback

        return None

    def _download_reddit(
        self,
        url: str,
        temp_dir: Path,
        progress_callback: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> Optional[Dict[str, Any]]:
        """
        Specialized multi-engine Reddit downloader.
        Downloads videos with full audio tracks, single photo posts, multi-photo albums/carousels,
        and GIFs without ever triggering Reddit account authentication or Cloudflare blocks.
        """
        if not requests:
            return None

        # 1. Normalize and resolve URL
        if not url.startswith(("http://", "https://")):
            url = "https://" + url
        url = resolve_reddit_url(url)
        clean_url = url.split("?")[0].rstrip("/")
        host = _get_url_host(clean_url)

        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
            )
        }

        def _reddit_post_is_gif() -> bool:
            if ".gif" in clean_url.lower() or "format=mp4" in url.lower() or is_gif_host_url(url):
                return True
            m_cid = re.search(r"/comments/([a-zA-Z0-9]+)", clean_url)
            if not m_cid:
                return False
            try:
                j_resp = requests.get(
                    f"https://www.reddit.com/comments/{m_cid.group(1)}.json",
                    headers={"User-Agent": "python:universal_media_bot:v3.5"},
                    timeout=5,
                )
                if j_resp.status_code == 200:
                    j_data = j_resp.json()
                    if isinstance(j_data, list) and j_data:
                        post = j_data[0].get("data", {}).get("children", [{}])[0].get("data", {})
                        if post.get("is_gif"):
                            return True
                        for mk in ("secure_media", "media"):
                            rv = (post.get(mk) or {}).get("reddit_video") or {}
                            if rv.get("is_gif"):
                                return True
                        dest_u = str(post.get("url_overridden_by_dest") or post.get("url") or "").lower()
                        if ".gif" in dest_u or is_gif_host_url(dest_u):
                            return True
            except Exception:
                pass
            return False

        post_is_gif = _reddit_post_is_gif()

        def _finalize_reddit_result(res_dict: Dict[str, Any], force_gif: bool = False) -> Dict[str, Any]:
            if not res_dict:
                return res_dict
            fp = res_dict.get("file_path")
            if fp and Path(fp).exists():
                p_fp = Path(fp)
                if force_gif or post_is_gif or is_animated_gif_file(p_fp):
                    fixed = self._ensure_telegram_gif_file(p_fp, temp_dir)
                    res_dict["file_path"] = fixed
                    res_dict["file_paths"] = [fixed]
                    res_dict["type"] = "gif"
                    res_dict["filesize_mb"] = fixed.stat().st_size / (1024 * 1024)
                    if fixed.suffix.lower() == ".mp4" and not res_dict.get("thumb_file"):
                        res_dict["thumb_file"] = self._extract_video_thumbnail(fixed, temp_dir)
            return res_dict

        # Step 1: Direct image/GIF link (i.redd.it, preview.redd.it, or image extensions)
        if host in ("i.redd.it", "preview.redd.it") or host.endswith(".i.redd.it") or any(clean_url.lower().endswith(ext) for ext in IMAGE_EXTS):
            try:
                r = requests.get(url, headers=headers, stream=True, timeout=30)
                if r.status_code == 200:
                    ct = (r.headers.get("Content-Type") or "").lower()
                    ext = Path(clean_url).suffix.lower()
                    if "mp4" in ct:
                        ext = ".mp4"
                    elif "gif" in ct:
                        ext = ".gif"
                    elif ext not in IMAGE_EXTS:
                        ext = ".jpg"
                    fpath = temp_dir / f"reddit_media_{uuid.uuid4().hex[:8]}{ext}"
                    with open(fpath, "wb") as f:
                        for chunk in r.iter_content(STREAM_CHUNK_SIZE):
                            f.write(chunk)
                    if ext == ".mp4":
                        if fpath.exists() and fpath.stat().st_size > 200:
                            is_g = post_is_gif or (".gif" in url.lower()) or (not self._has_audio_stream(fpath))
                            if is_g:
                                fpath = self._ensure_telegram_gif_file(fpath, temp_dir)
                            thumb_f = self._extract_video_thumbnail(fpath, temp_dir)
                            pw, ph, pdur = self.probe_video_metadata(fpath)
                            return {
                                "type": "gif" if is_g else "video",
                                "file_path": fpath,
                                "file_paths": [fpath],
                                "dir_path": temp_dir,
                                "title": "Reddit GIF" if is_g else "Reddit Video",
                                "uploader": "Reddit",
                                "duration": pdur,
                                "width": pw,
                                "height": ph,
                                "thumbnail": clean_url,
                                "thumb_file": thumb_f,
                                "filesize_mb": fpath.stat().st_size / (1024 * 1024),
                            }
                    valid_img = sanitize_image_file(fpath) or fpath
                    if valid_img.exists() and valid_img.stat().st_size > 100:
                        is_g = is_animated_gif_file(valid_img)
                        mb = valid_img.stat().st_size / (1024 * 1024)
                        return {
                            "type": "gif" if is_g else "photo",
                            "file_path": valid_img,
                            "file_paths": [valid_img],
                            "dir_path": temp_dir,
                            "title": "Reddit GIF" if is_g else "Reddit Image",
                            "uploader": "Reddit",
                            "duration": 0,
                            "thumbnail": clean_url,
                            "filesize_mb": mb,
                        }
            except Exception as e:
                logger.warning(f"Direct Reddit image download failed: {e}")

        # Step 2: Direct v.redd.it or /video/ video link
        vid = extract_v_reddit_id(clean_url) or extract_v_reddit_id(url)
        if not vid and ("v.redd.it" in host or "/video/" in clean_url or "/video/" in url):
            vid = extract_reddit_video_id(clean_url) or extract_reddit_video_id(url)

        if vid and ("v.redd.it" in host or "/video/" in clean_url or "/video/" in url):
            hls_url = f"https://v.redd.it/{vid}/HLSPlaylist.m3u8"
            try:
                res = self._download_ytdlp(hls_url, temp_dir, progress_callback=progress_callback)
                if res:
                    res["platform"] = "Reddit"
                    res["title"] = res.get("title") or "Reddit Video"
                    if res["title"] == "HLSPlaylist":
                        res["title"] = "Reddit Video"
                    return _finalize_reddit_result(res)
            except Exception as e:
                logger.info("Direct v.redd.it HLS download failed: %s", e)

        # Step 3: Jackhammer Media API (handles video, photo, and gallery/carousels)
        try:
            # Check gallery first
            gallery_res = requests.get(
                "https://jackhammer.pythonanywhere.com/reddit/media/gallery",
                params={"url": clean_url},
                timeout=10,
            )
            if gallery_res.status_code == 200 and gallery_res.text:
                try:
                    gallery_urls = json.loads(gallery_res.text)
                    if isinstance(gallery_urls, list) and len(gallery_urls) > 0:
                        post_title = "Reddit Album"
                        try:
                            t_res = requests.get(
                                "https://jackhammer.pythonanywhere.com/reddit/media/title",
                                params={"url": clean_url},
                                timeout=6,
                            )
                            if t_res.status_code == 200 and t_res.text.strip() and not t_res.text.strip().startswith("<"):
                                post_title = t_res.text.strip()
                        except Exception:
                            pass

                        downloaded_imgs: List[Path] = []
                        for idx, g_url in enumerate(gallery_urls):
                            try:
                                ext = Path(g_url.split("?")[0]).suffix or ".jpg"
                                if ext.lower() not in IMAGE_EXTS:
                                    ext = ".jpg"
                                fpath = temp_dir / f"reddit_gallery_{idx}_{uuid.uuid4().hex[:6]}{ext}"
                                r_img = requests.get(g_url, headers=headers, timeout=25)
                                if r_img.status_code == 200 and r_img.content:
                                    fpath.write_bytes(r_img.content)
                                    clean_img = sanitize_image_file(fpath) or fpath
                                    if clean_img.exists() and clean_img.stat().st_size > 100:
                                        downloaded_imgs.append(clean_img)
                            except Exception as ge:
                                logger.warning(f"Error downloading gallery item {idx}: {ge}")

                        if len(downloaded_imgs) == 1:
                            mb = downloaded_imgs[0].stat().st_size / (1024 * 1024)
                            return {
                                "type": "photo",
                                "file_path": downloaded_imgs[0],
                                "file_paths": downloaded_imgs,
                                "dir_path": temp_dir,
                                "title": post_title,
                                "uploader": "Reddit",
                                "duration": 0,
                                "thumbnail": gallery_urls[0],
                                "filesize_mb": mb,
                            }
                        elif len(downloaded_imgs) > 1:
                            mb = sum(f.stat().st_size for f in downloaded_imgs) / (1024 * 1024)
                            return {
                                "type": "album",
                                "file_path": downloaded_imgs[0],
                                "file_paths": downloaded_imgs,
                                "dir_path": temp_dir,
                                "title": post_title,
                                "uploader": "Reddit",
                                "duration": 0,
                                "thumbnail": gallery_urls[0],
                                "filesize_mb": mb,
                            }
                except (json.JSONDecodeError, ValueError):
                    pass

            # Check single media (video or photo)
            media_res = requests.get(
                "https://jackhammer.pythonanywhere.com/reddit/media/downloader",
                params={"url": clean_url},
                timeout=10,
            )
            if media_res.status_code == 200 and media_res.text and media_res.text.strip().startswith("http"):
                resolved_media = media_res.text.strip().strip('"')
                post_title = "Reddit Post"
                try:
                    t_res = requests.get(
                        "https://jackhammer.pythonanywhere.com/reddit/media/title",
                        params={"url": clean_url},
                        timeout=6,
                    )
                    if t_res.status_code == 200 and t_res.text.strip() and not t_res.text.strip().startswith("<"):
                        post_title = t_res.text.strip()
                except Exception:
                    pass

                # If resolved to v.redd.it video
                if "v.redd.it" in resolved_media:
                    vid = extract_v_reddit_id(resolved_media)
                    if vid:
                        hls_url = f"https://v.redd.it/{vid}/HLSPlaylist.m3u8"
                        try:
                            res = self._download_ytdlp(hls_url, temp_dir, progress_callback=progress_callback)
                            if res:
                                res["platform"] = "Reddit"
                                res["title"] = post_title
                                return _finalize_reddit_result(res)
                        except Exception as e:
                            logger.info("yt-dlp via Jackhammer HLS failed: %s", e)

                # If resolved to i.redd.it / image URL
                elif any(resolved_media.lower().endswith(ext) for ext in IMAGE_EXTS) or "i.redd.it" in resolved_media or "preview.redd.it" in resolved_media:
                    r_ext = ".gif" if ".gif" in resolved_media.lower() else ".jpg"
                    fpath = temp_dir / f"reddit_image_{uuid.uuid4().hex[:8]}{r_ext}"
                    r_img = requests.get(resolved_media, headers=headers, timeout=25)
                    if r_img.status_code == 200 and r_img.content:
                        fpath.write_bytes(r_img.content)
                        clean_img = sanitize_image_file(fpath) or fpath
                        if clean_img.exists() and clean_img.stat().st_size > 100:
                            is_g = is_animated_gif_file(clean_img)
                            mb = clean_img.stat().st_size / (1024 * 1024)
                            return {
                                "type": "gif" if is_g else "photo",
                                "file_path": clean_img,
                                "file_paths": [clean_img],
                                "dir_path": temp_dir,
                                "title": post_title,
                                "uploader": "Reddit",
                                "duration": 0,
                                "thumbnail": resolved_media,
                                "filesize_mb": mb,
                            }
        except Exception as jh_err:
            logger.debug(f"Jackhammer API attempt error: {jh_err}")

        # Step 4: RapidSave / RedditSave video extractor
        for save_endpoint in ("https://rapidsave.com/info?url=", "https://redditsave.com/info?url="):
            try:
                rs_url = f"{save_endpoint}{quote(clean_url, safe='')}"
                resp = requests.get(rs_url, headers=headers, timeout=12)
                if resp.status_code == 200 and BeautifulSoup:
                    soup = BeautifulSoup(resp.text, "html.parser")
                    dl_btn = soup.find("a", class_="downloadbutton")
                    if dl_btn and dl_btn.get("href"):
                        dl_href = dl_btn["href"]
                        post_title_el = soup.find("h2", class_="text-truncate") or soup.find("h2") or soup.find("h1")
                        page_title = post_title_el.text.strip() if post_title_el else "Reddit Video"

                        # Try HLS first for best audio/video quality
                        m_hls_vid = re.search(r"v\.redd\.it(?:/|%2F)([a-zA-Z0-9_-]+)", dl_href)
                        if m_hls_vid:
                            vid = m_hls_vid.group(1)
                            hls_url = f"https://v.redd.it/{vid}/HLSPlaylist.m3u8"
                            try:
                                res = self._download_ytdlp(hls_url, temp_dir, progress_callback=progress_callback)
                                if res:
                                    res["platform"] = "Reddit"
                                    res["title"] = page_title
                                    return _finalize_reddit_result(res)
                            except Exception as e:
                                logger.info("yt-dlp via RapidSave HLS failed, trying direct stream: %s", e)

                        # Direct stream from RapidSave / RedditSave
                        target_dl = dl_href if dl_href.startswith("http") else f"https://rapidsave.com{dl_href}"
                        fpath = temp_dir / f"reddit_{uuid.uuid4().hex[:8]}.mp4"
                        dl_hdrs = dict(headers)
                        dl_hdrs["Referer"] = "https://rapidsave.com/"
                        r = requests.get(target_dl, headers=dl_hdrs, stream=True, timeout=60)
                        if r.status_code == 200:
                            with open(fpath, "wb") as f:
                                for chunk in r.iter_content(STREAM_CHUNK_SIZE):
                                    f.write(chunk)
                            if fpath.exists() and fpath.stat().st_size > 1000:
                                mb = fpath.stat().st_size / (1024 * 1024)
                                thumb_file = self._extract_video_thumbnail(fpath, temp_dir)
                                return _finalize_reddit_result({
                                    "type": "video",
                                    "file_path": fpath,
                                    "file_paths": [fpath],
                                    "dir_path": temp_dir,
                                    "title": page_title,
                                    "uploader": "Reddit",
                                    "duration": 0,
                                    "thumbnail": None,
                                    "thumb_file": thumb_file,
                                    "filesize_mb": mb,
                                })
            except Exception as rs_err:
                logger.debug("Save service extraction failed: %s", rs_err)

        # Step 5: vxreddit parser (handles albums, single photos, and video fallback)
        try:
            clean_reddit_url = re.sub(r"/gallery/([a-zA-Z0-9]+)", r"/comments/\1", clean_url)
            vx_url = re.sub(r"https?://(?:www\.|old\.)?reddit\.com", "https://vxreddit.com", clean_reddit_url)
            if "vxreddit.com" not in vx_url:
                m_rid = re.search(r"redd\.it/([a-zA-Z0-9]+)", clean_url)
                if m_rid:
                    vx_url = f"https://vxreddit.com/comments/{m_rid.group(1)}"

            vx_headers = {"User-Agent": "TelegramBot (like TwitterBot)"}
            resp = requests.get(vx_url, headers=vx_headers, timeout=12)
            if resp.status_code == 200 and BeautifulSoup:
                soup = BeautifulSoup(resp.text, "html.parser")
                title_meta = soup.find("meta", property="og:title")
                title = title_meta["content"].strip() if title_meta and title_meta.get("content") else "Reddit Post"
                if title == "vxReddit":
                    title = "Reddit Post"

                # Check if it has a video
                vid_meta = soup.find("meta", property="og:video") or soup.find("meta", property="twitter:player:stream")
                if vid_meta and vid_meta.get("content"):
                    vid_content = vid_meta["content"]
                    vid = extract_v_reddit_id(vid_content)
                    if vid:
                        hls_url = f"https://v.redd.it/{vid}/HLSPlaylist.m3u8"
                        try:
                            res = self._download_ytdlp(hls_url, temp_dir, progress_callback=progress_callback)
                            if res:
                                res["platform"] = "Reddit"
                                res["title"] = title
                                return _finalize_reddit_result(res)
                        except Exception:
                            pass

                    # Stream direct video
                    fpath = temp_dir / f"reddit_video_{uuid.uuid4().hex[:8]}.mp4"
                    r_vid = requests.get(vid_content, headers=vx_headers, stream=True, timeout=60)
                    if r_vid.status_code == 200:
                        with open(fpath, "wb") as f:
                            for chunk in r_vid.iter_content(STREAM_CHUNK_SIZE):
                                f.write(chunk)
                        if fpath.exists() and fpath.stat().st_size > 1000:
                            mb = fpath.stat().st_size / (1024 * 1024)
                            thumb_file = self._extract_video_thumbnail(fpath, temp_dir)
                            return _finalize_reddit_result({
                                "type": "video",
                                "file_path": fpath,
                                "file_paths": [fpath],
                                "dir_path": temp_dir,
                                "title": title,
                                "uploader": "Reddit",
                                "duration": 0,
                                "thumbnail": None,
                                "thumb_file": thumb_file,
                                "filesize_mb": mb,
                            }, force_gif=(".gif" in vid_content.lower()))

                # Check images
                img_metas = soup.find_all("meta", property="og:image")
                img_urls = []
                for im in img_metas:
                    c = im.get("content")
                    if c and c not in img_urls and not any(skip in c for skip in ("redditstatic", "favicon")):
                        img_urls.append(c)

                if img_urls:
                    downloaded_images: List[Path] = []
                    for idx, i_url in enumerate(img_urls):
                        try:
                            ext = Path(i_url.split("?")[0]).suffix or ".jpg"
                            fpath = temp_dir / f"reddit_{idx}_{uuid.uuid4().hex[:6]}{ext}"
                            r_img = requests.get(i_url, headers=headers, timeout=20)
                            if r_img.status_code == 200 and r_img.content:
                                fpath.write_bytes(r_img.content)
                                valid = sanitize_image_file(fpath) or fpath
                                if valid and valid.exists() and valid.stat().st_size > 100:
                                    downloaded_images.append(valid)
                        except Exception as e:
                            logger.warning("Error downloading reddit image %s: %s", i_url, e)

                    if len(downloaded_images) == 1:
                        is_g = is_animated_gif_file(downloaded_images[0])
                        mb = downloaded_images[0].stat().st_size / (1024 * 1024)
                        return {
                            "type": "gif" if is_g else "photo",
                            "file_path": downloaded_images[0],
                            "file_paths": downloaded_images,
                            "dir_path": temp_dir,
                            "title": title,
                            "uploader": "Reddit",
                            "duration": 0,
                            "thumbnail": img_urls[0],
                            "filesize_mb": mb,
                        }
                    elif len(downloaded_images) > 1:
                        mb = sum(f.stat().st_size for f in downloaded_images) / (1024 * 1024)
                        return {
                            "type": "album",
                            "file_path": downloaded_images[0],
                            "file_paths": downloaded_images,
                            "dir_path": temp_dir,
                            "title": title,
                            "uploader": "Reddit",
                            "duration": 0,
                            "thumbnail": img_urls[0],
                            "filesize_mb": mb,
                        }
        except Exception as vx_err:
            logger.debug("vxreddit extraction failed: %s", vx_err)

        # Step 6: Direct yt-dlp attempt on Reddit URL
        try:
            res = self._download_ytdlp(clean_url, temp_dir, progress_callback=progress_callback)
            if res:
                res["platform"] = "Reddit"
                return _finalize_reddit_result(res)
        except Exception as e:
            logger.debug("Direct yt-dlp Reddit download failed: %s", e)

        return None

    def _get_file_duration(self, file_path: Path) -> int:
        """Extract media duration in seconds using ffmpeg."""
        try:
            cmd = [FFMPEG_EXE, "-i", str(file_path)]
            p = subprocess.run(cmd, stderr=subprocess.PIPE, stdout=subprocess.DEVNULL, text=True, timeout=8)
            m = re.search(r"Duration:\s*(\d+):(\d+):(\d+\.\d+)", p.stderr)
            if m:
                h, mn, s = m.groups()
                return int(int(h) * 3600 + int(mn) * 60 + float(s))
        except Exception:
            pass
        return 0

    def _download_reddit_audio(
        self,
        url: str,
        temp_dir: Path,
        progress_callback: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> Optional[Dict[str, Any]]:
        """Download Reddit video post audio as 192k MP3 with accurate title & metadata."""
        if not url.startswith(("http://", "https://")):
            url = "https://" + url
        url = resolve_reddit_url(url)
        clean_url = url.split("?")[0].rstrip("/")
        vid = extract_v_reddit_id(clean_url) or extract_v_reddit_id(url)
        post_title: Optional[str] = None
        discovered_audio_url: Optional[str] = None
        is_confirmed_silent = False

        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
            )
        }

        # 1. Check Jackhammer API for direct v.redd.it link & title
        if requests:
            try:
                t_res = requests.get(
                    "https://jackhammer.pythonanywhere.com/reddit/media/title",
                    params={"url": clean_url},
                    timeout=5,
                )
                if t_res.status_code == 200 and t_res.text.strip() and not t_res.text.strip().startswith("<"):
                    post_title = t_res.text.strip()
            except Exception:
                pass

            if not vid:
                try:
                    media_res = requests.get(
                        "https://jackhammer.pythonanywhere.com/reddit/media/downloader",
                        params={"url": clean_url},
                        timeout=7,
                    )
                    if media_res.status_code == 200 and media_res.text and "v.redd.it" in media_res.text:
                        vid = extract_v_reddit_id(media_res.text.strip().strip('"'))
                except Exception:
                    pass

        # 2. Inspect RapidSave / RedditSave
        if requests and (not vid or not discovered_audio_url or not post_title):
            for save_endpoint in ("https://rapidsave.com/info?url=", "https://redditsave.com/info?url="):
                try:
                    rs_url = f"{save_endpoint}{quote(clean_url, safe='')}"
                    resp = requests.get(rs_url, headers=headers, timeout=10)
                    if resp.status_code == 200 and BeautifulSoup:
                        soup = BeautifulSoup(resp.text, "html.parser")
                        if not post_title:
                            post_title_el = soup.find("h2", class_="text-truncate") or soup.find("h2") or soup.find("h1")
                            if post_title_el and post_title_el.text.strip():
                                post_title = post_title_el.text.strip()

                        dl_btns = soup.find_all("a", class_="downloadbutton") or soup.find_all("a")
                        for btn in dl_btns:
                            href = btn.get("href", "")
                            if not href:
                                continue
                            if "audio_url=false" in href:
                                is_confirmed_silent = True
                            m_aud = re.search(r"audio_url=(https?%3A%2F%2F[^\s&\"']+)", href)
                            if m_aud:
                                from urllib.parse import unquote
                                discovered_audio_url = unquote(m_aud.group(1))
                            elif re.search(r"audio_url=(https?://[^\s&\"']+)", href):
                                discovered_audio_url = re.search(r"audio_url=(https?://[^\s&\"']+)", href).group(1)

                            if not vid:
                                vid = extract_v_reddit_id(href)
                        if vid or discovered_audio_url:
                            break
                except Exception:
                    pass

        # 3. Check vxreddit for metadata, video ID and audio URL
        if requests and (not vid or not discovered_audio_url or not post_title):
            try:
                clean_reddit_url = re.sub(r"/gallery/([a-zA-Z0-9]+)", r"/comments/\1", clean_url)
                vx_url = re.sub(r"https?://(?:www\.|old\.)?reddit\.com", "https://vxreddit.com", clean_reddit_url)
                if "vxreddit.com" not in vx_url:
                    m_rid = re.search(r"redd\.it/([a-zA-Z0-9]+)", clean_url)
                    if m_rid:
                        vx_url = f"https://vxreddit.com/comments/{m_rid.group(1)}"

                resp = requests.get(vx_url, headers={"User-Agent": "TelegramBot"}, timeout=10)
                if resp.status_code == 200 and BeautifulSoup:
                    soup = BeautifulSoup(resp.text, "html.parser")
                    if not post_title:
                        title_meta = soup.find("meta", property="og:title")
                        if title_meta and title_meta.get("content"):
                            cand_t = title_meta["content"].strip()
                            if cand_t and cand_t != "vxReddit":
                                post_title = cand_t

                    vid_meta = soup.find("meta", property="og:video") or soup.find("meta", property="twitter:player:stream")
                    if vid_meta and vid_meta.get("content"):
                        v_content = vid_meta["content"]
                        if not vid:
                            vid = extract_v_reddit_id(v_content)
                        m_vx_aud = re.search(r"audio_url=(https?%3A%2F%2F[^\s&\"']+)", v_content)
                        if m_vx_aud:
                            from urllib.parse import unquote
                            discovered_audio_url = unquote(m_vx_aud.group(1))
                        elif re.search(r"audio_url=(https?://[^\s&\"']+)", v_content):
                            discovered_audio_url = re.search(r"audio_url=(https?://[^\s&\"']+)", v_content).group(1)
            except Exception:
                pass

        final_title = post_title or "Reddit Audio"

        # 4. Direct Audio Stream Extraction (instantaneous, high fidelity)
        audio_candidates = []
        if discovered_audio_url:
            audio_candidates.append(discovered_audio_url)
        if vid:
            audio_candidates.extend([
                f"https://v.redd.it/{vid}/audio",
                f"https://v.redd.it/{vid}/DASH_audio.mp4",
                f"https://v.redd.it/{vid}/DASH_AUDIO_128.mp4",
                f"https://v.redd.it/{vid}/DASH_audio_128.mp4",
                f"https://v.redd.it/{vid}/DASH_AUDIO_64.mp4",
            ])

        if requests and audio_candidates:
            for cand_url in audio_candidates:
                try:
                    r_head = requests.head(cand_url, headers=headers, timeout=5, allow_redirects=True)
                    if r_head.status_code == 200:
                        raw_ext = ".mp4" if "mp4" in cand_url else ".aac"
                        raw_temp = temp_dir / f"reddit_raw_audio_{uuid.uuid4().hex[:8]}{raw_ext}"
                        r_stream = requests.get(cand_url, headers=headers, stream=True, timeout=30)
                        if r_stream.status_code == 200:
                            with open(raw_temp, "wb") as f:
                                for chunk in r_stream.iter_content(STREAM_CHUNK_SIZE):
                                    f.write(chunk)
                            if raw_temp.exists() and raw_temp.stat().st_size > 1000:
                                out_mp3 = temp_dir / f"reddit_audio_{uuid.uuid4().hex[:8]}.mp3"
                                cmd = [
                                    FFMPEG_EXE, "-y", "-i", str(raw_temp),
                                    "-vn", "-acodec", "libmp3lame", "-ab", "192k",
                                    "-metadata", f"title={final_title}",
                                    "-metadata", "artist=Reddit",
                                    str(out_mp3)
                                ]
                                subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
                                raw_temp.unlink(missing_ok=True)
                                if out_mp3.exists() and out_mp3.stat().st_size > 1000:
                                    mb = out_mp3.stat().st_size / (1024 * 1024)
                                    dur = self._get_file_duration(out_mp3)
                                    return {
                                        "type": "audio",
                                        "file_path": out_mp3,
                                        "file_paths": [out_mp3],
                                        "dir_path": temp_dir,
                                        "title": final_title,
                                        "uploader": "Reddit",
                                        "duration": dur,
                                        "thumbnail": None,
                                        "filesize_mb": mb,
                                    }
                except Exception as stream_err:
                    logger.debug("Direct audio stream candidate %s failed: %s", cand_url, stream_err)

        # 5. HLS Playlist extraction via yt-dlp
        if vid and yt_dlp:
            hls_url = f"https://v.redd.it/{vid}/HLSPlaylist.m3u8"
            ydl_opts = self._get_ydl_base_opts()
            ydl_opts.update({
                "paths": {"home": temp_dir.as_posix()},
                "outtmpl": {"default": "%(id).30s.%(ext)s"},
                "format": "bestaudio/best",
                "writethumbnail": False,
                "postprocessors": [
                    {
                        "key": "FFmpegExtractAudio",
                        "preferredcodec": "mp3",
                        "preferredquality": "192",
                    },
                    {
                        "key": "FFmpegMetadata",
                        "add_metadata": True,
                    },
                ],
            })
            if progress_callback:
                def _hook(d):
                    if d.get("status") == "downloading":
                        total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
                        downloaded = d.get("downloaded_bytes") or 0
                        speed = d.get("speed") or 0
                        eta = d.get("eta") or 0
                        percent = (downloaded / total * 100) if total > 0 else 0
                        progress_callback({
                            "percent": percent,
                            "downloaded": downloaded,
                            "total": total,
                            "speed": speed,
                            "eta": eta,
                        })
                ydl_opts["progress_hooks"] = [_hook]

            try:
                with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                    info = ydl.extract_info(hls_url, download=True)
                    mp3_files = list(temp_dir.glob("*.mp3"))
                    if mp3_files:
                        fpath = mp3_files[0]
                        mb = fpath.stat().st_size / (1024 * 1024)
                        dur = int(info.get("duration") or 0)
                        if dur <= 0:
                            dur = self._get_file_duration(fpath)
                        return {
                            "type": "audio",
                            "file_path": fpath,
                            "file_paths": [fpath],
                            "dir_path": temp_dir,
                            "title": final_title,
                            "uploader": "Reddit",
                            "duration": dur,
                            "thumbnail": None,
                            "filesize_mb": mb,
                        }
            except Exception as e:
                logger.info(f"HLS audio extraction failed: {e}")

        # 6. Fallback: Download video first via _download_reddit and extract audio with ffmpeg
        try:
            vid_res = self._download_reddit(clean_url, temp_dir, progress_callback)
            if vid_res and vid_res.get("type") == "video" and vid_res.get("file_path"):
                v_path = Path(vid_res["file_path"])
                if v_path.exists():
                    # Probe if video actually contains an audio stream
                    has_audio = False
                    try:
                        p_probe = subprocess.run(
                            [FFMPEG_EXE, "-i", str(v_path)],
                            stderr=subprocess.PIPE,
                            stdout=subprocess.DEVNULL,
                            text=True,
                            timeout=8,
                        )
                        if "Audio:" in p_probe.stderr:
                            has_audio = True
                    except Exception:
                        has_audio = True

                    if not has_audio:
                        v_path.unlink(missing_ok=True)
                        raise DownloaderError("This Reddit video does not contain an audio track (silent video/GIF).")

                    out_mp3 = temp_dir / f"reddit_audio_{uuid.uuid4().hex[:8]}.mp3"
                    cmd = [
                        FFMPEG_EXE, "-y", "-i", str(v_path),
                        "-vn", "-acodec", "libmp3lame", "-ab", "192k",
                        "-metadata", f"title={vid_res.get('title') or final_title}",
                        "-metadata", "artist=Reddit",
                        str(out_mp3)
                    ]
                    subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
                    v_path.unlink(missing_ok=True)
                    if out_mp3.exists() and out_mp3.stat().st_size > 1000:
                        mb = out_mp3.stat().st_size / (1024 * 1024)
                        dur = vid_res.get("duration") or self._get_file_duration(out_mp3)
                        return {
                            "type": "audio",
                            "file_path": out_mp3,
                            "file_paths": [out_mp3],
                            "dir_path": temp_dir,
                            "title": vid_res.get("title") or final_title,
                            "uploader": "Reddit",
                            "duration": dur,
                            "thumbnail": None,
                            "filesize_mb": mb,
                        }
        except DownloaderError:
            raise
        except Exception as e:
            logger.warning(f"Reddit fallback video-to-audio extraction failed: {e}")

        if is_confirmed_silent:
            raise DownloaderError("This Reddit video does not contain an audio track (silent video/GIF).")

        return None

    def _download_github(
        self,
        url: str,
        temp_dir: Path,
        progress_callback: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> Dict[str, Any]:
        """Download GitHub repository as a ZIP archive or download direct raw/release assets."""
        if not requests:
            raise DownloaderError("Network library unavailable for GitHub download.")

        # 1. Direct raw file download
        if "raw.githubusercontent.com" in url or "/raw/" in url:
            fname = Path(url.split("?")[0]).name or "file.bin"
            target = temp_dir / fname
            r = requests.get(url, stream=True, timeout=60)
            if r.status_code == 200:
                with open(target, "wb") as f:
                    for chunk in r.iter_content(STREAM_CHUNK_SIZE):
                        f.write(chunk)
                mb = target.stat().st_size / (1024 * 1024)
                return {
                    "type": "document",
                    "file_path": target,
                    "file_paths": [target],
                    "dir_path": temp_dir,
                    "title": fname,
                    "uploader": "GitHub",
                    "filesize_mb": mb,
                    "platform": "GitHub",
                }

        # 2. Repository ZIP archive download
        from urllib.parse import urlparse
        path = urlparse(url).path.strip("/")
        if path.endswith(".git"):
            path = path[:-4]
        parts = [p for p in path.split("/") if p]
        if len(parts) >= 2:
            owner, repo = parts[0], parts[1]
            zip_target = temp_dir / f"{repo}.zip"
            # Try main branch then master branch
            success = False
            for branch in ("main", "master"):
                zip_url = f"https://github.com/{owner}/{repo}/archive/refs/heads/{branch}.zip"
                try:
                    r = requests.get(zip_url, stream=True, timeout=60)
                    if r.status_code == 200:
                        with open(zip_target, "wb") as f:
                            for chunk in r.iter_content(STREAM_CHUNK_SIZE):
                                f.write(chunk)
                        if zip_target.exists() and zip_target.stat().st_size > 100:
                            success = True
                            break
                except Exception:
                    pass

            if success:
                mb = zip_target.stat().st_size / (1024 * 1024)
                return {
                    "type": "document",
                    "file_path": zip_target,
                    "file_paths": [zip_target],
                    "dir_path": temp_dir,
                    "title": f"{repo} (GitHub Repository)",
                    "uploader": owner,
                    "filesize_mb": mb,
                    "platform": "GitHub",
                }

        raise DownloaderError(f"Unable to download GitHub repository from {url}. Please ensure the repository is public.")

    def _download_profile_avatar(
        self,
        platform: str,
        username: str,
        profile_url: str,
        temp_dir: Path,
    ) -> Dict[str, Any]:
        """
        Extract and download full-resolution profile picture/avatar for a user.
        Supports Instagram, GitHub, Telegram, X (Twitter), YouTube, TikTok, Reddit, Pinterest, Threads.
        """
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
            ),
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
        }

        avatar_url: Optional[str] = None
        name: str = username
        bio: str = ""
        plat_lower = platform.lower()

        # 1. GitHub
        if "github" in plat_lower or plat_lower == "gh":
            profile_url = profile_url or f"https://github.com/{username}"
            if requests:
                try:
                    r = requests.get(f"https://api.github.com/users/{username}", headers=headers, timeout=12)
                    if r.status_code == 200:
                        data = r.json()
                        raw_av = data.get("avatar_url")
                        if raw_av:
                            avatar_url = raw_av.split("?")[0] + "?s=1024"
                        name = data.get("name") or username
                        bio = data.get("bio") or ""
                except Exception as e:
                    logger.debug("GitHub API profile fetch error: %s", e)
            if not avatar_url:
                avatar_url = f"https://avatars.githubusercontent.com/{username}"

        # 2. Telegram
        elif "telegram" in plat_lower or plat_lower == "tg":
            profile_url = profile_url or f"https://t.me/{username}"
            if requests and BeautifulSoup:
                try:
                    for preview_url in (f"https://t.me/s/{username}", profile_url):
                        r = requests.get(preview_url, headers=headers, timeout=12)
                        if r.status_code == 200:
                            soup = BeautifulSoup(r.text, "html.parser")
                            og_img = soup.find("meta", property="og:image")
                            og_title = soup.find("meta", property="og:title")
                            og_desc = soup.find("meta", property="og:description")
                            if og_img and og_img.get("content"):
                                avatar_url = og_img.get("content")
                            if og_title and og_title.get("content"):
                                name = og_title.get("content").strip()
                            if og_desc and og_desc.get("content"):
                                bio = og_desc.get("content").strip()
                            if avatar_url:
                                break
                except Exception as e:
                    logger.debug("Telegram profile fetch error: %s", e)

        # 3. Twitter / X
        elif "twitter" in plat_lower or plat_lower in ("x", "x (twitter)"):
            profile_url = profile_url or f"https://x.com/{username}"
            if requests:
                try:
                    r = requests.get(f"https://api.fxtwitter.com/{username}", headers=headers, timeout=12)
                    if r.status_code == 200:
                        u_data = r.json().get("user", {})
                        raw_av = u_data.get("avatar_url", "")
                        if raw_av:
                            avatar_url = raw_av.replace("_normal.", ".")
                        name = u_data.get("name") or username
                        bio = u_data.get("description") or ""
                except Exception as e:
                    logger.debug("FxTwitter avatar fetch error: %s", e)
            if not avatar_url and requests and BeautifulSoup:
                try:
                    r = requests.get(f"https://x.com/{username}", headers=headers, timeout=10)
                    if r.status_code == 200:
                        soup = BeautifulSoup(r.text, "html.parser")
                        og_img = soup.find("meta", property="og:image")
                        if og_img and og_img.get("content"):
                            avatar_url = og_img.get("content").replace("_normal.", ".")
                except Exception:
                    pass

        # 4. Instagram
        elif "instagram" in plat_lower or plat_lower == "ig":
            profile_url = profile_url or f"https://www.instagram.com/{username}/"
            client = cffi_requests if cffi_requests else requests
            kwargs = {"impersonate": "chrome124"} if cffi_requests else {}

            # Strategy A0: SaveInsta native 1080p Instagram CDN profile avatar
            if not avatar_url and requests:
                try:
                    s_headers = {
                        "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
                        "Referer": "https://saveinsta.to/en/profile",
                    }
                    h_page = requests.get("https://saveinsta.to/en/profile", headers=s_headers, timeout=8).text
                    k_exp_m = re.search(r'k_exp\s*=\s*["\']([^"\']+)["\']', h_page)
                    k_token_m = re.search(r'k_token\s*=\s*["\']([^"\']+)["\']', h_page)
                    if k_exp_m and k_token_m:
                        k_exp = k_exp_m.group(1)
                        k_token = k_token_m.group(1)
                        target_p_url = f"https://www.instagram.com/{username}/"
                        v_res = requests.post(
                            "https://saveinsta.to/api/userverify",
                            data={"url": target_p_url},
                            headers={**s_headers, "X-Requested-With": "XMLHttpRequest", "Origin": "https://saveinsta.to"},
                            timeout=8,
                        ).json()
                        cftoken = v_res.get("token")
                        if cftoken:
                            s_data = {
                                "q": target_p_url,
                                "t": "profile",
                                "lang": "en",
                                "v": "v2",
                                "k_exp": k_exp,
                                "k_token": k_token,
                                "cftoken": cftoken,
                            }
                            s_res = requests.post(
                                "https://saveinsta.to/api/ajaxSearch",
                                data=s_data,
                                headers={**s_headers, "X-Requested-With": "XMLHttpRequest", "Origin": "https://saveinsta.to"},
                                timeout=12,
                            ).json()
                            d_html = s_res.get("data", "")
                            first_img = re.search(r'<img[^>]+src=["\'](https://i\.snapcdn\.app/photo\?token=[^"\']+)["\']', d_html)
                            if first_img:
                                token_val = urllib.parse.parse_qs(urllib.parse.urlparse(first_img.group(1)).query).get("token", [""])[0]
                                if token_val:
                                    payload_part = token_val.split(".")[1]
                                    padded = payload_part + "=" * (-len(payload_part) % 4)
                                    decoded_data = json.loads(base64.urlsafe_b64decode(padded).decode("utf-8"))
                                    direct_av = decoded_data.get("url")
                                    if direct_av and ("fbcdn.net" in direct_av or "cdninstagram.com" in direct_av):
                                        avatar_url = direct_av
                                        logger.info(f"Retrieved official 1080p Instagram CDN avatar for @{username} via SaveInsta")
                except Exception as se:
                    logger.debug("SaveInsta profile avatar fetch error: %s", se)

            # Strategy A: Session-authenticated web profile info API
            if client and (getattr(config, "INSTAGRAM_SESSION_ID", "") or getattr(config, "INSTAGRAM_COOKIES", "")):
                try:
                    ig_headers = dict(headers)
                    ig_headers["X-IG-App-ID"] = "936619743392459"
                    cookie_header = ""
                    if getattr(config, "INSTAGRAM_SESSION_ID", ""):
                        cookie_header = f"sessionid={config.INSTAGRAM_SESSION_ID}; "
                    if cookie_header:
                        ig_headers["Cookie"] = cookie_header
                    r = client.get(
                        f"https://www.instagram.com/api/v1/users/web_profile_info/?username={username}",
                        headers=ig_headers,
                        timeout=12,
                        **kwargs,
                    )
                    if r.status_code == 200:
                        u_data = r.json().get("data", {}).get("user", {})
                        avatar_url = u_data.get("profile_pic_url_hd") or u_data.get("profile_pic_url")
                        name = u_data.get("full_name") or username
                        bio = u_data.get("biography") or ""
                except Exception as e:
                    logger.debug("Instagram auth web profile info error: %s", e)

            # Strategy B: High-definition mirrors (Dumpor / Greatfon) for authentic 1080x1080 original DP
            if not avatar_url and requests:
                for mirror_base in ("https://dumpor.io/v/", "https://greatfon.com/v/"):
                    try:
                        m_req = requests.get(f"{mirror_base}{username}", headers=headers, timeout=8)
                        if m_req.status_code == 200 and m_req.text:
                            m_match = re.search(
                                r'<img[^>]+src=["\']([^"\']+)["\'][^>]+alt=["\'][^"\']*avatar[^"\']*["\']',
                                m_req.text,
                                re.IGNORECASE,
                            )
                            if not m_match:
                                m_match = re.search(
                                    r'<img[^>]+alt=["\'][^"\']*avatar[^"\']*["\'][^>]+src=["\']([^"\']+)["\']',
                                    m_req.text,
                                    re.IGNORECASE,
                                )
                            if m_match:
                                m_url = m_match.group(1).strip()
                                if m_url.startswith("//"):
                                    m_url = "https:" + m_url
                                if m_url.startswith("http"):
                                    avatar_url = m_url
                                    logger.info(f"Retrieved 1080p HD avatar for @{username} via mirror {mirror_base}")
                                    if BeautifulSoup:
                                        m_soup = BeautifulSoup(m_req.text, "html.parser")
                                        h1 = m_soup.find("h1")
                                        if h1 and h1.text:
                                            name = h1.text.strip()
                                        m_desc = m_soup.find("meta", attrs={"name": "description"}) or m_soup.find("meta", property="og:description")
                                        if m_desc and m_desc.get("content"):
                                            bio = m_desc.get("content").strip()
                                    break
                    except Exception as me:
                        logger.debug("Instagram mirror fetch error from %s: %s", mirror_base, me)

            # Strategy C: OpenGraph & HTML parsing fallback
            if not avatar_url and client:
                try:
                    r = client.get(profile_url, headers=headers, timeout=12, **kwargs)
                    if r.status_code == 200:
                        if BeautifulSoup:
                            soup = BeautifulSoup(r.text, "html.parser")
                            og_img = soup.find("meta", property="og:image")
                            og_title = soup.find("meta", property="og:title")
                            og_desc = soup.find("meta", property="og:description")
                            if og_img and og_img.get("content"):
                                avatar_url = og_img.get("content")
                            if og_title and og_title.get("content"):
                                title_text = og_title.get("content")
                                name = title_text.split("•")[0].strip() or username
                            if og_desc and og_desc.get("content"):
                                bio = og_desc.get("content").strip()
                        if not avatar_url:
                            matches = re.findall(r'"profile_pic_url_hd":"([^"]+)"', r.text) or re.findall(r'"profile_pic_url":"([^"]+)"', r.text)
                            if matches:
                                avatar_url = matches[0].replace(r"\u0026", "&")
                except Exception as e:
                    logger.debug("Instagram HTML avatar scrape error: %s", e)

        # 5. YouTube
        elif "youtube" in plat_lower or plat_lower == "yt":
            profile_url = profile_url or f"https://www.youtube.com/@{username}"
            if requests and BeautifulSoup:
                try:
                    r = requests.get(profile_url, headers=headers, timeout=12)
                    if r.status_code == 200:
                        soup = BeautifulSoup(r.text, "html.parser")
                        og_img = soup.find("meta", property="og:image")
                        og_title = soup.find("meta", property="og:title")
                        og_desc = soup.find("meta", property="og:description")
                        if og_img and og_img.get("content"):
                            raw_img = og_img.get("content")
                            avatar_url = re.sub(r"=s\d+[^=]*$", "=s1024-c-k-c0x00ffffff-no-rj", raw_img)
                        if og_title and og_title.get("content"):
                            name = og_title.get("content").strip()
                        if og_desc and og_desc.get("content"):
                            bio = og_desc.get("content").strip()
                except Exception as e:
                    logger.debug("YouTube profile fetch error: %s", e)

        # 6. Pinterest
        elif "pinterest" in plat_lower:
            profile_url = profile_url or f"https://www.pinterest.com/{username}/"
            if requests and BeautifulSoup:
                try:
                    r = requests.get(profile_url, headers=headers, timeout=12)
                    if r.status_code == 200:
                        soup = BeautifulSoup(r.text, "html.parser")
                        og_img = soup.find("meta", property="og:image")
                        og_title = soup.find("meta", property="og:title")
                        og_desc = soup.find("meta", property="og:description")
                        if og_img and og_img.get("content"):
                            raw_img = og_img.get("content")
                            avatar_url = raw_img.replace("/75x75/", "/originals/").replace("/140x140/", "/originals/")
                        if og_title and og_title.get("content"):
                            name = og_title.get("content").split("|")[0].strip()
                        if og_desc and og_desc.get("content"):
                            bio = og_desc.get("content").strip()
                except Exception as e:
                    logger.debug("Pinterest profile fetch error: %s", e)

        # 7. Reddit
        elif "reddit" in plat_lower:
            profile_url = profile_url or f"https://www.reddit.com/user/{username}"
            if requests:
                try:
                    r = requests.get(f"https://www.reddit.com/user/{username}/about.json", headers=headers, timeout=12)
                    if r.status_code == 200:
                        data = r.json().get("data", {})
                        raw_icon = data.get("icon_img") or data.get("snoovatar_img")
                        if raw_icon:
                            avatar_url = raw_icon.split("?")[0]
                        name = data.get("subreddit", {}).get("title") or username
                        bio = data.get("subreddit", {}).get("public_description") or ""
                except Exception as e:
                    logger.debug("Reddit profile fetch error: %s", e)
            if not avatar_url and requests and BeautifulSoup:
                try:
                    r = requests.get(f"https://www.reddit.com/user/{username}/", headers=headers, timeout=10)
                    if r.status_code == 200:
                        soup = BeautifulSoup(r.text, "html.parser")
                        og_img = soup.find("meta", property="og:image")
                        if og_img and og_img.get("content"):
                            avatar_url = og_img.get("content").split("?")[0]
                except Exception:
                    pass

        # 8. TikTok
        elif "tiktok" in plat_lower:
            profile_url = profile_url or f"https://www.tiktok.com/@{username}"
            client = cffi_requests if cffi_requests else requests
            kwargs = {"impersonate": "chrome124"} if cffi_requests else {}
            if client:
                try:
                    r = client.get(profile_url, headers=headers, timeout=12, **kwargs)
                    if r.status_code == 200 and BeautifulSoup:
                        soup = BeautifulSoup(r.text, "html.parser")
                        og_img = soup.find("meta", property="og:image")
                        og_title = soup.find("meta", property="og:title")
                        og_desc = soup.find("meta", property="og:description")
                        if og_img and og_img.get("content"):
                            avatar_url = og_img.get("content")
                        if og_title and og_title.get("content"):
                            name = og_title.get("content").split("•")[0].strip()
                        if og_desc and og_desc.get("content"):
                            bio = og_desc.get("content").strip()
                except Exception as e:
                    logger.debug("TikTok profile fetch error: %s", e)

        # 9. Threads
        elif "threads" in plat_lower:
            profile_url = profile_url or f"https://www.threads.net/@{username}"
            client = cffi_requests if cffi_requests else requests
            kwargs = {"impersonate": "chrome124"} if cffi_requests else {}
            if client:
                try:
                    r = client.get(profile_url, headers=headers, timeout=12, **kwargs)
                    if r.status_code == 200 and BeautifulSoup:
                        soup = BeautifulSoup(r.text, "html.parser")
                        og_img = soup.find("meta", property="og:image")
                        og_title = soup.find("meta", property="og:title")
                        og_desc = soup.find("meta", property="og:description")
                        if og_img and og_img.get("content"):
                            avatar_url = og_img.get("content")
                        if og_title and og_title.get("content"):
                            name = og_title.get("content").split("•")[0].strip()
                        if og_desc and og_desc.get("content"):
                            bio = og_desc.get("content").strip()
                except Exception as e:
                    logger.debug("Threads profile fetch error: %s", e)

        # 10. Generic Webpage fallback
        if not avatar_url and profile_url and requests and BeautifulSoup:
            try:
                r = requests.get(profile_url, headers=headers, timeout=10)
                if r.status_code == 200:
                    soup = BeautifulSoup(r.text, "html.parser")
                    og_img = (
                        soup.find("meta", property="og:image")
                        or soup.find("meta", property="twitter:image")
                        or soup.find("link", rel="apple-touch-icon")
                    )
                    if og_img:
                        avatar_url = og_img.get("content") or og_img.get("href")
                    og_title = soup.find("meta", property="og:title") or soup.find("title")
                    if og_title:
                        name = (og_title.get("content") or og_title.text or "").strip()
            except Exception:
                pass

        if not avatar_url:
            raise DownloaderError(
                f"Could not retrieve profile picture for @{username} on {platform}. "
                "The account may be private, restricted, or does not exist."
            )

        # Download the avatar image file
        client = cffi_requests if cffi_requests else requests
        kwargs = {"impersonate": "chrome124"} if cffi_requests else {}
        try:
            img_r = client.get(avatar_url, headers=headers, timeout=18, **kwargs)
            if img_r.status_code != 200 or not img_r.content:
                raise DownloaderError(f"Failed to download image data from profile CDN (status {img_r.status_code}).")
        except Exception as e:
            raise DownloaderError(f"Error downloading profile avatar: {e}")

        # Determine extension from content-type or magic bytes
        c_type = (img_r.headers.get("content-type") or "").lower()
        content = img_r.content
        if "png" in c_type or content.startswith(b"\x89PNG"):
            ext = ".png"
        elif "webp" in c_type or (content.startswith(b"RIFF") and b"WEBP" in content[:16]):
            ext = ".webp"
        elif "gif" in c_type or content.startswith(b"GIF8"):
            ext = ".gif"
        else:
            ext = ".jpg"

        out_file = temp_dir / f"{username}_profile{ext}"
        with open(out_file, "wb") as f:
            f.write(content)

        valid_file = sanitize_image_file(out_file) or out_file
        valid_file = enhance_profile_avatar(valid_file, min_dimension=1080)
        mb = valid_file.stat().st_size / (1024 * 1024)

        clean_name = name.lstrip("@").strip()
        clean_username = username.lstrip("@").strip()
        if not clean_name or clean_name.lower() == clean_username.lower():
            disp_title = f"@{clean_username}"
            clean_name = f"@{clean_username}"
        else:
            disp_title = f"{clean_name} (@{clean_username})"

        return {
            "type": "photo",
            "file_path": valid_file,
            "file_paths": [valid_file],
            "dir_path": temp_dir,
            "title": disp_title,
            "name": clean_name,
            "username": clean_username,
            "platform": platform,
            "bio": bio[:300] if bio else "",
            "profile_url": profile_url or f"https://{platform.lower()}.com/{clean_username}",
            "duration": 0,
            "thumbnail": avatar_url,
            "filesize_mb": mb,
            "is_profile": True,
        }

    async def download_profile(
        self,
        platform: str,
        username: str,
        profile_url: str = "",
    ) -> Dict[str, Any]:
        """Download profile picture asynchronously."""
        temp_dir = Path(tempfile.mkdtemp(dir=str(self.download_dir)))
        return await asyncio.to_thread(self._download_profile_avatar, platform, username, profile_url, temp_dir)

    def _download_direct_image(self, url: str, temp_dir: Path) -> Optional[Dict[str, Any]]:
        """Download a direct image file (.jpg, .png, .webp, etc.)."""
        if not requests:
            return None
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
            )
        }
        try:
            clean_url = url.split("?")[0]
            ext = Path(clean_url).suffix.lower()
            if ext not in IMAGE_EXTS:
                ext = ".jpg"
            fpath = temp_dir / f"image_{uuid.uuid4().hex[:8]}{ext}"
            r = requests.get(url, headers=headers, stream=True, timeout=25)
            if r.status_code == 200:
                ct = (r.headers.get("Content-Type") or "").lower()
                if "gif" in ct and fpath.suffix.lower() != ".gif":
                    fpath = fpath.with_suffix(".gif")
                with open(fpath, "wb") as f:
                    for chunk in r.iter_content(STREAM_CHUNK_SIZE):
                        f.write(chunk)
                valid = sanitize_image_file(fpath) or fpath
                if valid.exists() and valid.stat().st_size > 100:
                    is_g = is_animated_gif_file(valid)
                    mb = valid.stat().st_size / (1024 * 1024)
                    fname = Path(clean_url).stem.replace("-", " ").replace("_", " ") or ("GIF" if is_g else "Image")
                    return {
                        "type": "gif" if is_g else "photo",
                        "file_path": valid,
                        "file_paths": [valid],
                        "dir_path": temp_dir,
                        "title": fname.title()[:100],
                        "uploader": detect_platform(url),
                        "duration": 0,
                        "thumbnail": url,
                        "filesize_mb": mb,
                    }
        except Exception as e:
            logger.debug("Direct image download failed: %s", e)
        return None

    def _extract_webpage_article(self, url: str, temp_dir: Path) -> Optional[Dict[str, Any]]:
        """Extract article/webpage title, summary, and lead image from OpenGraph metadata."""
        if not requests or not BeautifulSoup:
            return None

        # Never extract articles from media/social platforms
        host = _get_url_host(url)
        if (
            is_instagram_url(url)
            or is_reddit_url(url)
            or is_tiktok_url(url)
            or is_twitter_url(url)
            or is_pinterest_url(url)
            or is_terabox_url(url)
            or is_diskwala_url(url)
            or is_github_url(url)
            or is_getcomics_url(url)
            or any(host == d or host.endswith("." + d) for d in ("youtube.com", "youtu.be", "v.redd.it", "vimeo.com", "dailymotion.com"))
        ):
            return None

        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
            )
        }
        try:
            r = requests.get(url, headers=headers, timeout=12)
            if r.status_code == 200 and r.text:
                soup = BeautifulSoup(r.text, "html.parser")
                t_el = (
                    soup.find("meta", property="og:title")
                    or soup.find("meta", property="twitter:title")
                    or soup.find("title")
                )
                title = ""
                if t_el:
                    title = (t_el.get("content") or t_el.text or "").strip()
                if not title:
                    title = detect_platform(url) + " Article"

                d_el = (
                    soup.find("meta", property="og:description")
                    or soup.find("meta", property="twitter:description")
                    or soup.find("meta", attrs={"name": "description"})
                )
                desc = (d_el.get("content") or "").strip() if d_el else ""

                site_el = soup.find("meta", property="og:site_name")
                site_name = (site_el.get("content") or "").strip() if site_el else detect_platform(url)

                im_el = soup.find("meta", property="og:image") or soup.find("meta", property="twitter:image")
                img_url = (im_el.get("content") or "").strip() if im_el else None

                downloaded_image: Optional[Path] = None
                if img_url and img_url.startswith("http"):
                    try:
                        ext = Path(img_url.split("?")[0]).suffix.lower()
                        if ext not in IMAGE_EXTS:
                            ext = ".jpg"
                        img_path = temp_dir / f"article_{uuid.uuid4().hex[:8]}{ext}"
                        r_img = requests.get(img_url, headers=headers, timeout=15)
                        if r_img.status_code == 200 and len(r_img.content) > 1000:
                            img_path.write_bytes(r_img.content)
                            clean_img = sanitize_image_file(img_path) or img_path
                            if clean_img.exists() and clean_img.stat().st_size > 1000:
                                downloaded_image = clean_img
                    except Exception as e:
                        logger.debug("Article image fetch error: %s", e)

                mb = (downloaded_image.stat().st_size / (1024 * 1024)) if downloaded_image else 0
                return {
                    "type": "article",
                    "file_path": downloaded_image,
                    "file_paths": [downloaded_image] if downloaded_image else [],
                    "dir_path": temp_dir,
                    "title": title[:120],
                    "description": desc,
                    "source_url": url,
                    "uploader": site_name or detect_platform(url),
                    "duration": 0,
                    "thumbnail": img_url,
                    "filesize_mb": mb,
                }
        except Exception as e:
            logger.debug("Article metadata extraction failed: %s", e)
        return None

    def _download_gallery_dl(self, url: str, temp_dir: Path) -> Optional[Dict[str, Any]]:
        """Fallback extractor for image posts/galleries/carousels using gallery-dl."""
        try:
            user_gdl = Path.home() / ".local" / "bin" / "gallery-dl"
            if shutil.which("gallery-dl"):
                cmd = [shutil.which("gallery-dl"), "--dest", str(temp_dir), "--no-mtime"]
            elif user_gdl.exists():
                cmd = [str(user_gdl), "--dest", str(temp_dir), "--no-mtime"]
            else:
                cmd = [sys.executable, "-m", "gallery_dl", "--dest", str(temp_dir), "--no-mtime"]

            if getattr(config, "COOKIES_FILE", None) and self._is_valid_cookie_file(config.COOKIES_FILE):
                cmd.extend(["--cookies", str(config.COOKIES_FILE)])

            cmd.append(url)
            subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)

            all_files = sorted([f for f in temp_dir.rglob("*") if f.is_file()], key=lambda f: f.name)
            vids = [f for f in all_files if f.suffix.lower() in VIDEO_EXTS]
            raw_imgs = [f for f in all_files if f.suffix.lower() in IMAGE_EXTS]
            sanitized_imgs = []
            for img in raw_imgs:
                s = sanitize_image_file(img)
                if s:
                    sanitized_imgs.append(s)

            media_files = sorted(vids + sanitized_imgs, key=lambda f: f.name)
            if not media_files:
                return None

            uploader = detect_platform(url)
            if len(media_files) == 1:
                target = media_files[0]
                mb = target.stat().st_size / (1024 * 1024)
                is_vid = target.suffix.lower() in VIDEO_EXTS
                thumb_file = self._extract_video_thumbnail(target, temp_dir) if is_vid else None
                return {
                    "type": "video" if is_vid else "photo",
                    "file_path": target,
                    "file_paths": [target],
                    "dir_path": temp_dir,
                    "title": f"{uploader} Post",
                    "uploader": uploader,
                    "duration": 0,
                    "thumbnail": None,
                    "thumb_file": thumb_file,
                    "filesize_mb": mb,
                }
            else:
                mb = sum(f.stat().st_size for f in media_files) / (1024 * 1024)
                return {
                    "type": "album",
                    "file_path": media_files[0],
                    "file_paths": media_files,
                    "dir_path": temp_dir,
                    "title": f"{uploader} Album",
                    "uploader": uploader,
                    "duration": 0,
                    "thumbnail": None,
                    "filesize_mb": mb,
                }
        except Exception as e:
            logger.warning(f"gallery-dl error: {e}")

        return None

    def _compress_video_to_fit(self, input_path: Path, temp_dir: Path, duration: float) -> Optional[Path]:
        """
        Compress video using FFmpeg to fit under the configured maximum limit.
        Calculates optimal video & audio bitrates based on duration.
        """
        if duration <= 0:
            try:
                cmd = [FFMPEG_EXE, "-i", str(input_path)]
                proc = subprocess.run(cmd, stderr=subprocess.PIPE, stdout=subprocess.DEVNULL, text=True, timeout=10)
                match = re.search(r"Duration:\s*(\d+):(\d+):(\d+\.\d+)", proc.stderr)
                if match:
                    hours, mins, secs = match.groups()
                    duration = int(hours) * 3600 + int(mins) * 60 + float(secs)
            except Exception:
                duration = 600

        if duration <= 0:
            duration = 600

        # Don't attempt to compress ultra-long videos (> 45 minutes) as quality degrades too much
        if duration > 2700:
            return None

        output_path = temp_dir / f"compressed_{input_path.stem}.mp4"

        # Target size safely under configured limit
        target_mb = 45.5 if config.MAX_FILE_SIZE_MB <= 50 else min(config.MAX_FILE_SIZE_MB - 5.0, 1950.0)
        target_size_bits = target_mb * 1024 * 1024 * 8
        total_bitrate = int(target_size_bits / duration)

        audio_bitrate = min(96000, max(48000, int(total_bitrate * 0.15)))
        video_bitrate = max(150000, total_bitrate - audio_bitrate)

        # Scale resolution down to 480p or 720p if needed to preserve visual quality
        scale_filter = "scale='min(854,iw)':-2" if video_bitrate < 650000 else "scale='min(1280,iw)':-2"

        cmd = [
            FFMPEG_EXE,
            "-y",
            "-i", str(input_path),
            "-c:v", "libx264",
            "-b:v", f"{video_bitrate}",
            "-maxrate", f"{int(video_bitrate * 1.3)}",
            "-bufsize", f"{int(video_bitrate * 2)}",
            "-vf", scale_filter,
            "-preset", "ultrafast",
            "-threads", "0",
            "-c:a", "aac",
            "-b:a", f"{audio_bitrate}",
            "-movflags", "+faststart",
            str(output_path),
        ]

        try:
            logger.info("Compressing video (%s) to fit %.0fMB (bitrate: %d bps)...", input_path.name, config.MAX_FILE_SIZE_MB, video_bitrate)
            subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True, timeout=120)
            if output_path.exists() and output_path.stat().st_size > 0:
                compressed_size_mb = output_path.stat().st_size / (1024 * 1024)
                if compressed_size_mb <= (config.MAX_FILE_SIZE_MB - 0.5):
                    logger.info("Auto-compression succeeded: %.1f MB", compressed_size_mb)
                    return output_path
        except Exception as e:
            logger.warning("Auto-compression failed: %s", e)

        return None

    def _smart_compress_video(
        self,
        input_path: Path,
        temp_dir: Path,
        duration: float = 0,
    ) -> Optional[Path]:
        """
        Smart visually-lossless compression for videos above COMPRESS_ABOVE_MB (default 20 MB).
        Uses H.264 CRF (default 25) with veryfast preset and 2 threads to stay safe on 512MB RAM hosts.
        Only replaces the original file if the compressed output is at least 10% smaller.
        """
        if not input_path or not input_path.exists():
            return None

        try:
            threshold_mb = float(os.getenv("COMPRESS_ABOVE_MB", "0"))
        except ValueError:
            threshold_mb = 0.0

        if threshold_mb <= 0:
            return None

        orig_size = input_path.stat().st_size
        orig_mb = orig_size / (1024 * 1024)
        # Skip small videos or huge videos (>120 MB) to protect Render free-tier RAM/CPU
        if orig_mb < threshold_mb or orig_mb > 120.0:
            return None

        if duration and duration > 900:
            return None

        try:
            crf = int(os.getenv("COMPRESS_CRF", "25"))
        except ValueError:
            crf = 25
        crf = max(18, min(30, crf))

        output_path = temp_dir / f"opt_{input_path.stem}.mp4"
        cmd = [
            FFMPEG_EXE,
            "-y",
            "-i", str(input_path),
            "-c:v", "libx264",
            "-crf", str(crf),
            "-preset", "veryfast",
            "-threads", "2",
            "-c:a", "aac",
            "-b:a", "128k",
            "-movflags", "+faststart",
            str(output_path),
        ]

        try:
            logger.info(
                "Smart-compressing video %s (%.1f MB, CRF=%d)...",
                input_path.name,
                orig_mb,
                crf,
            )
            subprocess.run(
                cmd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=True,
                timeout=120,
            )
            if output_path.exists() and output_path.stat().st_size > 1024:
                new_size = output_path.stat().st_size
                if new_size < orig_size * 0.90:
                    logger.info(
                        "Smart compression reduced size: %.1f MB -> %.1f MB",
                        orig_mb,
                        new_size / (1024 * 1024),
                    )
                    return output_path
                output_path.unlink(missing_ok=True)
        except Exception as e:
            logger.warning("Smart compression skipped/failed: %s", e)
            try:
                output_path.unlink(missing_ok=True)
            except Exception:
                pass

        return None

    def _apply_smart_compression(self, result: Optional[Dict[str, Any]], temp_dir: Path) -> Optional[Dict[str, Any]]:
        """Apply smart compression to a single video result if eligible."""
        if not result or result.get("type") != "video":
            return result
        if result.get("is_compressed") or result.get("is_split"):
            return result
        file_path = result.get("file_path")
        if not file_path:
            return result
        p = Path(file_path)
        opt = self._smart_compress_video(p, temp_dir, duration=float(result.get("duration") or 0))
        if opt and opt.exists():
            result["file_path"] = opt
            result["file_paths"] = [opt]
            result["filesize_mb"] = opt.stat().st_size / (1024 * 1024)
            result["is_compressed"] = True
        return result

    def _split_video_into_parts(
        self,
        input_path: Path,
        temp_dir: Path,
        target_part_size_mb: Optional[float] = None,
        duration: float = 0,
    ) -> List[Path]:
        """
        Split an oversized video into seamless playable segments using FFmpeg stream copy (-c copy).
        Supports videos of any size (2GB, 3GB, 5GB, 10GB+) into ~1.95 GB (or ~44 MB on Cloud) parts.
        Runs in ~2-3 seconds without re-encoding and ensures +faststart streaming.
        """
        if not input_path.exists():
            return []

        # Determine target part size safely under Telegram's upload ceiling
        eff_limit = self._get_effective_upload_limit_mb()
        if target_part_size_mb and target_part_size_mb > 0:
            limit_mb = target_part_size_mb
        elif eff_limit > 50.0:
            limit_mb = min(eff_limit - 50.0, 1950.0)
        else:
            limit_mb = 45.0  # Ultra-safe margin strictly under Telegram Cloud 50 MiB limit

        filesize_mb = input_path.stat().st_size / (1024 * 1024)
        if filesize_mb <= limit_mb:
            return [input_path]

        if duration <= 0:
            try:
                cmd = ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", str(input_path)]
                res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, timeout=10)
                dur_str = res.stdout.strip()
                if dur_str:
                    duration = float(dur_str)
            except Exception:
                duration = 0

        if duration <= 0:
            try:
                cmd = [FFMPEG_EXE, "-i", str(input_path)]
                proc = subprocess.run(cmd, stderr=subprocess.PIPE, stdout=subprocess.DEVNULL, text=True, timeout=15)
                m = re.search(r"Duration:\s*(\d+):(\d+):(\d+\.\d+)", proc.stderr)
                if m:
                    h, mn, s = m.groups()
                    duration = int(h) * 3600 + int(mn) * 60 + float(s)
            except Exception:
                duration = 0

        if duration <= 0:
            duration = max(30.0, filesize_mb / 1.5)

        num_parts = max(2, int(math.ceil(filesize_mb / limit_mb)))
        segment_time = max(8, int((duration / num_parts) * 0.90))

        safe_stem = re.sub(r"[^a-zA-Z0-9_-]", "_", input_path.stem)[:32] or "video"
        ext = input_path.suffix.lower() or ".mp4"
        split_pattern = temp_dir / f"part_%03d_{safe_stem}{ext}"
        cmd = [
            FFMPEG_EXE,
            "-y",
            "-i", str(input_path),
            "-c", "copy",
            "-map", "0",
            "-f", "segment",
            "-segment_time", str(segment_time),
            "-reset_timestamps", "1",
            "-movflags", "+faststart",
            str(split_pattern),
        ]

        try:
            logger.info("Splitting %s (%.1f MB) into ~%.0f MB parts (~%d sec segments)...", input_path.name, filesize_mb, limit_mb, segment_time)
            subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True, timeout=600)
            parts = sorted([
                p for p in temp_dir.glob(f"part_*_{safe_stem}{ext}")
                if p.is_file() and p != input_path and p.stat().st_size > 0
            ])
            if not parts:
                parts = sorted([
                    p for p in temp_dir.glob(f"part_*{ext}")
                    if p.is_file() and p != input_path and p.stat().st_size > 0
                ])
            if parts:
                logger.info("Successfully split video into %d parts", len(parts))
                return parts
        except Exception as e:
            logger.warning("Video splitting failed: %s", e)

        return [input_path]

    def _download_youtube_pytubefix(
        self,
        url: str,
        temp_dir: Path,
        resolution: Optional[int] = None,
        audio_only: bool = False,
        progress_callback: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> Optional[Dict[str, Any]]:
        """Independent YouTube fallback engine powered by pytubefix (with WARP proxy support)."""
        if not PytubeYouTube:
            return None

        clean_url = normalize_youtube_url(url)
        proxy_url = os.getenv("YTDLP_PROXY", "").strip()
        if not proxy_url and os.getenv("WARP_PRIVATE_KEY", "").strip():
            proxy_url = "socks5://127.0.0.1:40000"
        proxies = {"http": proxy_url, "https": proxy_url} if proxy_url else None

        proxy_modes = [proxies, None] if proxies else [None]
        clients_to_try = [(c, pm) for pm in proxy_modes for c in ("VISION_OS", "ANDROID_VR", "IOS", "TV_SIMPLY")]
        for client, cur_proxies in clients_to_try:
            try:
                def _on_prog(stream, chunk, bytes_remaining):
                    if progress_callback and stream and stream.filesize:
                        total = stream.filesize
                        downloaded = max(0, total - bytes_remaining)
                        progress_callback({
                            "percent": (downloaded / total * 100) if total else 0,
                            "downloaded": downloaded,
                            "total": total,
                            "speed": 0,
                            "eta": 0,
                        })

                yt = PytubeYouTube(
                    clean_url,
                    client=client,
                    proxies=cur_proxies,
                    on_progress_callback=_on_prog,
                )
                title = yt.title or ("YouTube Audio" if audio_only else "YouTube Video")
                uploader = yt.author or "YouTube"
                duration = int(yt.length or 0)

                if audio_only:
                    stream = yt.streams.get_audio_only()
                    if not stream:
                        continue
                    raw_path = Path(stream.download(output_path=str(temp_dir), filename="pt_audio_raw.m4a"))
                    mp3_path = temp_dir / f"pt_{uuid.uuid4().hex[:8]}.mp3"
                    subprocess.run(
                        [FFMPEG_EXE, "-y", "-i", str(raw_path), "-vn", "-acodec", "libmp3lame", "-b:a", "192k", str(mp3_path)],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        check=True,
                        timeout=90,
                    )
                    raw_path.unlink(missing_ok=True)
                    if not mp3_path.exists() or mp3_path.stat().st_size < 1024:
                        continue
                    filesize_mb = mp3_path.stat().st_size / (1024 * 1024)
                    if filesize_mb > self._get_effective_upload_limit_mb():
                        raise DownloaderError(f"Audio file is too large for Telegram ({filesize_mb:.1f} MB > {config.MAX_FILE_SIZE_MB:.0f} MB limit).")
                    return {
                        "type": "audio",
                        "file_path": mp3_path,
                        "thumb_file": None,
                        "dir_path": temp_dir,
                        "title": title,
                        "uploader": uploader,
                        "duration": duration,
                        "filesize_mb": filesize_mb,
                    }

                # Video: try adaptive video+audio at requested resolution first, then progressive mp4
                out_file = None
                target_res = resolution if (resolution and resolution > 0) else 720
                adap_vids = yt.streams.filter(adaptive=True, only_video=True, file_extension="mp4").order_by("resolution").desc()
                v_stream = None
                for s in adap_vids:
                    try:
                        h = int((s.resolution or "0p").rstrip("p"))
                        if h <= target_res:
                            v_stream = s
                            break
                    except Exception:
                        pass
                a_stream = yt.streams.get_audio_only()
                if v_stream and a_stream:
                    v_raw = Path(v_stream.download(output_path=str(temp_dir), filename=f"pt_v_{uuid.uuid4().hex[:6]}.mp4"))
                    a_raw = Path(a_stream.download(output_path=str(temp_dir), filename=f"pt_a_{uuid.uuid4().hex[:6]}.m4a"))
                    merged = temp_dir / f"pt_{uuid.uuid4().hex[:8]}.mp4"
                    subprocess.run(
                        [FFMPEG_EXE, "-y", "-i", str(v_raw), "-i", str(a_raw), "-c:v", "copy", "-c:a", "aac", "-movflags", "+faststart", str(merged)],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        check=True,
                        timeout=120,
                    )
                    v_raw.unlink(missing_ok=True)
                    a_raw.unlink(missing_ok=True)
                    if merged.exists() and merged.stat().st_size > 1024:
                        out_file = merged

                if not out_file:
                    prog_streams = yt.streams.filter(progressive=True, file_extension="mp4").order_by("resolution").desc()
                    chosen = prog_streams.first()
                    if not chosen:
                        continue
                    out_file = Path(chosen.download(output_path=str(temp_dir), filename=f"pt_{uuid.uuid4().hex[:8]}.mp4"))
                if not out_file.exists() or out_file.stat().st_size < 1024:
                    continue

                filesize_mb = out_file.stat().st_size / (1024 * 1024)
                active_limit = self._get_effective_upload_limit_mb()
                out_files = [out_file]
                is_compressed = False
                is_split = False

                if filesize_mb > active_limit:
                    if config.ENABLE_VIDEO_COMPRESSION:
                        comp = self._compress_video_to_fit(out_file, temp_dir, duration)
                        if comp and comp.exists():
                            out_file = comp
                            out_files = [out_file]
                            filesize_mb = out_file.stat().st_size / (1024 * 1024)
                            is_compressed = True
                    if not is_compressed and config.AUTO_SPLIT_OVERSIZED_VIDEOS:
                        parts = self._split_video_into_parts(out_file, temp_dir, target_part_size_mb=(44.0 if active_limit <= 50.0 else None), duration=duration)
                        if len(parts) > 1:
                            out_files = parts
                            out_file = parts[0]
                            is_split = True
                    if not is_compressed and not is_split:
                        raise DownloaderError(f"Original video is {filesize_mb:.1f} MB, which exceeds the {active_limit:.0f} MB limit.")

                thumb_file = self._extract_video_thumbnail(out_file, temp_dir)
                return {
                    "type": "video",
                    "file_path": out_file,
                    "file_paths": out_files,
                    "dir_path": temp_dir,
                    "title": title,
                    "uploader": uploader,
                    "duration": duration,
                    "thumbnail": yt.thumbnail_url,
                    "thumb_file": thumb_file,
                    "is_compressed": is_compressed,
                    "is_split": is_split,
                    "filesize_mb": filesize_mb,
                }
            except DownloaderError:
                raise
            except Exception as e:
                logger.debug("pytubefix client %s failed: %s", client, e)
                continue
        return None

    def _download_youtube_cobalt(
        self,
        url: str,
        temp_dir: Path,
        resolution: Optional[int] = None,
        audio_only: bool = False,
        progress_callback: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> Optional[Dict[str, Any]]:
        """Fallback YouTube downloader via Cobalt API when yt-dlp hits 403/bot blocks."""
        if not requests:
            return None

        instances: List[str] = []
        custom_urls = os.getenv("COBALT_API_URL", "").strip()
        if custom_urls:
            for u in custom_urls.split(","):
                u = u.strip()
                if u:
                    instances.append(u)
        for default_inst in ("https://cobaltapi.cjs.nz/", "https://api.cobalt.tools/"):
            if default_inst not in instances:
                instances.append(default_inst)

        api_key = os.getenv("COBALT_API_KEY", "").strip()
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "UniversalMediaDownloader/1.0",
        }
        if api_key:
            headers["Authorization"] = f"Api-Key {api_key}"

        quality = str(resolution) if (resolution and resolution > 0) else "720"
        payload: Dict[str, Any] = {
            "url": url,
            "videoQuality": quality,
            "downloadMode": "audio" if audio_only else "auto",
            "filenameStyle": "basic",
        }
        if audio_only:
            payload["audioFormat"] = "mp3"

        for inst in instances:
            try:
                c_resp = requests.post(inst, json=payload, headers=headers, timeout=18)
                if c_resp.status_code != 200:
                    continue
                c_data = c_resp.json()
                status = c_data.get("status")
                if status in ("redirect", "tunnel") and c_data.get("url"):
                    media_url = c_data["url"]
                    raw_fn = c_data.get("filename") or ("youtube_audio.mp3" if audio_only else "youtube_video.mp4")
                    safe_name = re.sub(r'[\\/*?:"<>|]', "", raw_fn).strip()
                    if audio_only and not safe_name.lower().endswith(".mp3"):
                        safe_name = Path(safe_name).stem + ".mp3"
                    elif not audio_only and Path(safe_name).suffix.lower() not in VIDEO_EXTS:
                        safe_name = Path(safe_name).stem + ".mp4"
                    dest = temp_dir / safe_name

                    dl_headers = {
                        "User-Agent": (
                            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                            "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
                        )
                    }
                    with requests.get(media_url, headers=dl_headers, stream=True, timeout=60) as dl:
                        if dl.status_code != 200:
                            continue
                        total_bytes = int(dl.headers.get("content-length", 0))
                        downloaded = 0
                        last_t = time.time()
                        last_bytes = 0
                        with open(dest, "wb") as f:
                            for chunk in dl.iter_content(chunk_size=STREAM_CHUNK_SIZE):
                                if chunk:
                                    f.write(chunk)
                                    downloaded += len(chunk)
                                    cur_t = time.time()
                                    if progress_callback and (cur_t - last_t >= 1.5 or (total_bytes and downloaded >= total_bytes)):
                                        elapsed = cur_t - last_t
                                        speed = (downloaded - last_bytes) / elapsed if elapsed > 0 else 0
                                        pct = (downloaded / total_bytes * 100) if total_bytes > 0 else 0
                                        rem = (total_bytes - downloaded) if total_bytes > 0 else 0
                                        eta = rem / speed if speed > 0 else 0
                                        last_t = cur_t
                                        last_bytes = downloaded
                                        progress_callback({
                                            "percent": pct,
                                            "downloaded": downloaded,
                                            "total": total_bytes,
                                            "speed": speed,
                                            "eta": eta,
                                        })

                    if not dest.exists() or dest.stat().st_size < 1024:
                        continue

                    filesize_mb = dest.stat().st_size / (1024 * 1024)
                    duration = self._get_file_duration(dest)
                    title = Path(safe_name).stem or ("YouTube Audio" if audio_only else "YouTube Video")

                    if audio_only:
                        if filesize_mb > self._get_effective_upload_limit_mb():
                            raise DownloaderError(
                                f"Audio file is too large for Telegram ({filesize_mb:.1f} MB > {config.MAX_FILE_SIZE_MB:.0f} MB limit)."
                            )
                        return {
                            "type": "audio",
                            "file_path": dest,
                            "thumb_file": None,
                            "dir_path": temp_dir,
                            "title": title,
                            "uploader": "YouTube",
                            "duration": duration,
                            "filesize_mb": filesize_mb,
                        }

                    active_limit = self._get_effective_upload_limit_mb()
                    target_file = dest
                    out_files = [target_file]
                    is_compressed = False
                    is_split = False

                    if filesize_mb > active_limit:
                        if config.ENABLE_VIDEO_COMPRESSION:
                            compressed = self._compress_video_to_fit(target_file, temp_dir, duration)
                            if compressed and compressed.exists():
                                target_file = compressed
                                out_files = [target_file]
                                filesize_mb = target_file.stat().st_size / (1024 * 1024)
                                is_compressed = True
                        if not is_compressed and config.AUTO_SPLIT_OVERSIZED_VIDEOS:
                            split_parts = self._split_video_into_parts(
                                target_file,
                                temp_dir,
                                target_part_size_mb=(44.0 if active_limit <= 50.0 else None),
                                duration=duration,
                            )
                            if len(split_parts) > 1:
                                out_files = split_parts
                                target_file = split_parts[0]
                                is_split = True
                        if not is_compressed and not is_split:
                            raise DownloaderError(
                                f"Original video is {filesize_mb:.1f} MB, which exceeds the {active_limit:.0f} MB limit."
                            )

                    thumb_file = self._extract_video_thumbnail(target_file, temp_dir)
                    return {
                        "type": "video",
                        "file_path": target_file,
                        "file_paths": out_files,
                        "dir_path": temp_dir,
                        "title": title,
                        "uploader": "YouTube",
                        "duration": duration,
                        "thumbnail": None,
                        "thumb_file": thumb_file,
                        "is_compressed": is_compressed,
                        "is_split": is_split,
                        "filesize_mb": filesize_mb,
                    }
            except DownloaderError:
                raise
            except Exception as e:
                logger.debug("Cobalt YouTube instance %s failed: %s", inst, e)
                continue

        return None

    def _download_ytdlp(
        self,
        url: str,
        temp_dir: Path,
        resolution: Optional[int] = None,
        progress_callback: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> Dict[str, Any]:
        """Download media using yt-dlp with optional resolution tier."""
        # Safety guard: Never invoke yt-dlp directly on reddit.com (causes Account authentication is required)
        if is_reddit_url(url) and not ("v.redd.it" in url or "hlsplaylist" in url.lower()):
            reddit_res = self._download_reddit(url, temp_dir, progress_callback)
            if reddit_res:
                return reddit_res
            raise DownloaderError("Unable to extract media from this Reddit post. Please ensure the post is public and contains active video or photo media.")

        ydl_opts = self._get_ydl_base_opts()

        if resolution and resolution > 0:
            # Respect the selected resolution, but do not filter by individual
            # stream filesize: separate video/audio streams can exceed that
            # threshold even when the final merged file is suitable.
            format_spec = (
                f"bestvideo[height<={resolution}]+bestaudio/"
                f"best[height<={resolution}]"
            )
        else:
            # Download the source's highest available stream
            format_spec = "bestvideo+bestaudio/best"

        ydl_opts.update({
            "paths": {"home": temp_dir.as_posix()},
            "outtmpl": {"default": "%(id).30s.%(ext)s"},
            "format": format_spec,
        })

        if progress_callback:
            def _hook(d):
                if d.get("status") == "downloading":
                    total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
                    downloaded = d.get("downloaded_bytes") or 0
                    speed = d.get("speed") or 0
                    eta = d.get("eta") or 0
                    percent = (downloaded / total * 100) if total > 0 else 0
                    progress_callback({
                        "percent": percent,
                        "downloaded": downloaded,
                        "total": total,
                        "speed": speed,
                        "eta": eta,
                    })

            ydl_opts["progress_hooks"] = [_hook]

        is_youtube = is_youtube_url(url)
        if is_youtube:
            url = normalize_youtube_url(url)
        has_cookies = self._is_valid_cookie_file(getattr(config, "COOKIES_FILE", None))
        single_file_spec = f"best[height<={resolution}][ext=mp4]/best[height<={resolution}]/best" if (resolution and resolution > 0) else "best[ext=mp4]/best"

        if is_youtube:
            attempts = [
                {"use_cookies": True, "clients": ["tv", "web_embedded"], "fmt": format_spec, "use_proxy": True},
                {"use_cookies": False, "clients": ["tv_samsung", "visionos", "android_vr"], "fmt": format_spec, "use_proxy": True},
                {"use_cookies": False, "clients": ["android_vr", "tv"], "fmt": single_file_spec, "use_proxy": True},
                {"use_cookies": True, "clients": ["web_safari", "mweb"], "fmt": format_spec, "use_proxy": True},
                {"use_cookies": True, "clients": ["tv", "web_embedded"], "fmt": format_spec, "use_proxy": False},
                {"use_cookies": False, "clients": ["tv_samsung", "android_vr"], "fmt": single_file_spec, "use_proxy": False},
            ]
            if not has_cookies:
                attempts = [a for a in attempts if not a["use_cookies"]]
        else:
            attempts = [{"use_cookies": True, "clients": None, "fmt": format_spec, "use_proxy": True}]
            if has_cookies:
                attempts.append({"use_cookies": False, "clients": None, "fmt": format_spec, "use_proxy": True})

        info = None
        ytdl_dl_err = None

        for att_idx, att in enumerate(attempts):
            cur_opts = self._get_ydl_base_opts(
                use_cookies=att["use_cookies"],
                youtube_clients=att["clients"],
                use_proxy=att.get("use_proxy", True),
            )
            cur_opts.update({
                "paths": {"home": temp_dir.as_posix()},
                "outtmpl": {"default": "%(id).30s.%(ext)s"},
                "format": att.get("fmt", format_spec),
                "merge_output_format": "mp4",
            })
            if progress_callback:
                cur_opts["progress_hooks"] = ydl_opts.get("progress_hooks", [])

            try:
                with yt_dlp.YoutubeDL(cur_opts) as ydl:
                    info = ydl.extract_info(url, download=True)
                ytdl_dl_err = None
                break
            except Exception as err:
                ytdl_dl_err = err
                err_str = str(err).lower()
                is_retryable = any(
                    k in err_str
                    for k in (
                        "sign in",
                        "bot",
                        "confirm you",
                        "reload",
                        "cookie",
                        "login",
                        "authentication",
                        "account authentication",
                        "429",
                        "400",
                        "403",
                        "forbidden",
                        "netscape",
                        "precondition check failed",
                        "failed to extract any player response",
                        "requested format is not available",
                        "unable to download api page",
                        "http error",
                        "unavailable",
                    )
                )
                if is_retryable and att_idx < len(attempts) - 1:
                    logger.warning(
                        "Download attempt %d failed (%s); retrying with alternative configuration...",
                        att_idx + 1,
                        err,
                    )
                    continue
                break

        if ytdl_dl_err:
            # If download failed because there are no video formats (e.g. photo post or image carousel),
            # probe metadata without stream requirement and download photos/slides directly
            if requests and ("no video format" in str(ytdl_dl_err).lower() or "formats" in str(ytdl_dl_err).lower()):
                logger.info("No video formats found in yt-dlp, attempting image/carousel metadata download...")
                try:
                    opts_meta = self._get_ydl_base_opts()
                    opts_meta["skip_download"] = True
                    with yt_dlp.YoutubeDL(opts_meta) as ydl_meta:
                        info = ydl_meta.extract_info(url, download=False)
                    entries = (info or {}).get("entries")
                    if entries:
                        for idx, entry in enumerate(entries[:10]):
                            img_u = entry.get("url") or entry.get("thumbnail")
                            if img_u:
                                ext = ".mp4" if entry.get("vcodec") != "none" and ".mp4" in img_u.lower() else ".jpg"
                                fpath = temp_dir / f"post_{idx}{ext}"
                                r = requests.get(img_u, timeout=25)
                                if r.status_code == 200 and r.content:
                                    with open(fpath, "wb") as f:
                                        f.write(r.content)
                    elif info and (info.get("url") or info.get("thumbnail")):
                        img_u = info.get("url") or info.get("thumbnail")
                        fpath = temp_dir / "post_photo.jpg"
                        r = requests.get(img_u, timeout=25)
                        if r.status_code == 200 and r.content:
                            with open(fpath, "wb") as f:
                                f.write(r.content)
                except Exception:
                    pass
            if not list(temp_dir.glob("*")):
                raise ytdl_dl_err

        files = [f for f in temp_dir.glob("*") if f.is_file()]
        if not files:
            raise DownloaderError("No file was saved during download.")

        video_files = [f for f in files if f.suffix.lower() in VIDEO_EXTS]
        image_files = [f for f in files if f.suffix.lower() in IMAGE_EXTS]
        audio_files = [f for f in files if f.suffix.lower() in AUDIO_EXTS]
        doc_files = [f for f in files if f.suffix.lower() in DOCUMENT_EXTS]

        if video_files:
            target_file = video_files[0]
            media_type = "video"
            out_files = [target_file]
        elif len(image_files) > 1:
            media_type = "album"
            target_file = image_files[0]
            out_files = image_files
        elif len(image_files) == 1:
            media_type = "photo"
            target_file = image_files[0]
            out_files = [target_file]
        elif audio_files:
            target_file = audio_files[0]
            media_type = "audio"
            out_files = [target_file]
        elif doc_files:
            target_file = doc_files[0]
            media_type = "document"
            out_files = [target_file]
        else:
            target_file = files[0]
            media_type = "video"
            out_files = [target_file]

        filesize = sum(f.stat().st_size for f in out_files)
        filesize_mb = filesize / (1024 * 1024)
        duration = (info or {}).get("duration", 0)
        is_compressed = False
        is_split = False

        active_limit = self._get_effective_upload_limit_mb()

        # Check Telegram file limit: attempt optional compression or zero-loss auto-splitting
        if filesize_mb > active_limit:
            if media_type == "video":
                if config.ENABLE_VIDEO_COMPRESSION:
                    logger.info(
                        "Video size (%.1f MB) exceeds limit (%.0f MB); attempting compression...",
                        filesize_mb,
                        active_limit,
                    )
                    compressed = self._compress_video_to_fit(target_file, temp_dir, duration)
                    if compressed and compressed.exists():
                        target_file = compressed
                        out_files = [target_file]
                        filesize_mb = target_file.stat().st_size / (1024 * 1024)
                        is_compressed = True

                if not is_compressed and config.AUTO_SPLIT_OVERSIZED_VIDEOS:
                    split_parts = self._split_video_into_parts(
                        target_file,
                        temp_dir,
                        target_part_size_mb=(45.0 if active_limit <= 50.0 else None),
                        duration=duration,
                    )
                    if len(split_parts) > 1:
                        out_files = split_parts
                        target_file = split_parts[0]
                        is_split = True
                        logger.info("Auto-split video into %d parts", len(split_parts))
                    else:
                        dur_mins = int(duration // 60) if duration else 0
                        dur_msg = f" (~{dur_mins} mins)" if dur_mins > 0 else ""
                        raise DownloaderError(
                            f"Original video is {filesize_mb:.1f} MB, which exceeds the {active_limit:.0f} MB limit{dur_msg}."
                        )
                elif not is_compressed:
                    dur_mins = int(duration // 60) if duration else 0
                    dur_msg = f" (~{dur_mins} mins)" if dur_mins > 0 else ""
                    raise DownloaderError(
                        f"Original video is {filesize_mb:.1f} MB, which exceeds the {active_limit:.0f} MB limit{dur_msg}."
                    )
            else:
                raise DownloaderError(
                    f"Media size is {filesize_mb:.1f} MB, which exceeds the {active_limit:.0f} MB limit."
                )

        title = (info or {}).get("title", "Video")
        uploader = (info or {}).get("uploader") or (info or {}).get("channel", "Unknown")
        thumbnail = (info or {}).get("thumbnail")

        # Detect animated GIFs from any source (Tenor, Giphy, RedGIFs, Imgur gifv, Reddit/Twitter GIFs, .gif files)
        info_ext_key = str((info or {}).get("extractor_key") or "").lower()
        info_ext = str((info or {}).get("ext") or "").lower()
        is_ytdlp_gif = (
            is_animated_gif_file(target_file)
            or info_ext == "gif"
            or is_gif_host_url(url)
            or "tweet_video" in url.lower()
            or info_ext_key in ("tenor", "giphy", "gfycat", "redgifs")
        )
        if is_ytdlp_gif and target_file.exists() and not is_split:
            target_file = self._ensure_telegram_gif_file(target_file, temp_dir)
            out_files = [target_file]
            filesize_mb = target_file.stat().st_size / (1024 * 1024)
            media_type = "gif"

        # Generate a video/gif thumbnail for fast Telegram player preview
        thumb_file = None
        if media_type in ("video", "gif") and target_file.exists() and target_file.suffix.lower() != ".gif":
            thumb_file = self._extract_video_thumbnail(target_file, temp_dir)

        width = (info or {}).get("width")
        height = (info or {}).get("height")

        return {
            "type": media_type,
            "file_path": target_file,
            "file_paths": out_files,
            "dir_path": temp_dir,
            "title": title,
            "uploader": uploader,
            "duration": duration,
            "thumbnail": thumbnail,
            "thumb_file": thumb_file,
            "width": width,
            "height": height,
            "is_compressed": is_compressed,
            "is_split": is_split,
            "filesize_mb": filesize_mb,
        }

    @staticmethod
    def _sanitize_audio_filename(artist: str, title: str, fallback: str = "track") -> str:
        """Build a clean, filesystem-safe filename like 'Artist - Title.mp3'."""
        a = re.sub(r'[\\/*?:"<>|\r\n\t]+', " ", (artist or "")).strip()
        t = re.sub(r'[\\/*?:"<>|\r\n\t]+', " ", (title or "")).strip()
        if a and t and a.lower() not in t.lower():
            base = f"{a} - {t}"
        else:
            base = t or a or fallback
        base = re.sub(r"\s+", " ", base).strip(" .-")[:80].strip()
        return f"{base or fallback}.mp3"

    @staticmethod
    def _prepare_audio_cover_art(
        cover_url: Optional[str],
        temp_dir: Path,
        prefix: str = "cover",
    ) -> Tuple[Optional[Path], Optional[Path]]:
        """
        Download cover artwork and return (full_cover_jpg_for_id3, tg_thumb_320px_under_200kb).
        Telegram silently drops send_audio thumbnails > 200 KB or > 320x320, so we prepare both.
        """
        if not cover_url or not requests:
            return (None, None)
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
            )
        }
        try:
            r = requests.get(cover_url, headers=headers, timeout=15)
            if r.status_code != 200 or len(r.content) < 200:
                return (None, None)
            raw_path = temp_dir / f"{prefix}_raw.img"
            raw_path.write_bytes(r.content)
            full_path = temp_dir / f"{prefix}_full.jpg"
            tg_thumb_path = temp_dir / f"{prefix}_tg_thumb.jpg"

            if Image:
                with Image.open(raw_path) as img:
                    if img.mode != "RGB":
                        img = img.convert("RGB")
                    # Full cover for MP3 ID3 APIC (capped at 1000x1000 for fast embedding)
                    full_img = img.copy()
                    full_img.thumbnail((1000, 1000), getattr(Image, "Resampling", Image).LANCZOS)
                    full_img.save(full_path, "JPEG", quality=92, optimize=True)

                    # Compact 320x320 thumbnail strictly under 200 KB for Telegram player
                    thumb_img = img.copy()
                    thumb_img.thumbnail((320, 320), getattr(Image, "Resampling", Image).LANCZOS)
                    for q in (88, 78, 65):
                        thumb_img.save(tg_thumb_path, "JPEG", quality=q, optimize=True)
                        if tg_thumb_path.stat().st_size <= 190 * 1024:
                            break
                raw_path.unlink(missing_ok=True)
                return (
                    full_path if full_path.exists() else None,
                    tg_thumb_path if tg_thumb_path.exists() else full_path,
                )
            else:
                raw_path.replace(full_path)
                return (full_path, full_path)
        except Exception as e:
            logger.debug("Cover art preparation failed for %s: %s", cover_url, e)
            return (None, None)

    @staticmethod
    def _tag_mp3_file(
        mp3_path: Path,
        title: str,
        artist: str = "",
        album: str = "",
        year: str = "",
        cover_path: Optional[Path] = None,
        source_url: str = "",
    ) -> Path:
        """
        Embed complete ID3v2.3 tags (TIT2, TPE1, TPE2, TALB, TDRC/TYER, COMM, APIC front cover)
        into an MP3 file using mutagen, with FFmpeg stream-copy fallback.
        """
        if not mp3_path or not mp3_path.exists():
            return mp3_path

        clean_title = (title or "Audio").strip()
        clean_artist = (artist or "").strip()
        clean_album = (album or "").strip()
        clean_year = re.sub(r"[^0-9]", "", str(year or ""))[:4]
        has_cover = bool(cover_path and Path(cover_path).exists() and Path(cover_path).stat().st_size > 100)

        if MUTAGEN_AVAILABLE and ID3 is not None:
            try:
                try:
                    tags = ID3(str(mp3_path))
                except ID3NoHeaderError:
                    tags = ID3()

                tags.delall("TIT2")
                tags.add(TIT2(encoding=3, text=clean_title))

                if clean_artist:
                    tags.delall("TPE1")
                    tags.add(TPE1(encoding=3, text=clean_artist))
                    tags.delall("TPE2")
                    tags.add(TPE2(encoding=3, text=clean_artist))

                if clean_album:
                    tags.delall("TALB")
                    tags.add(TALB(encoding=3, text=clean_album))

                if clean_year:
                    tags.delall("TDRC")
                    tags.add(TDRC(encoding=3, text=clean_year))
                    tags.delall("TYER")
                    tags.add(TYER(encoding=3, text=clean_year))

                if source_url:
                    tags.delall("COMM")
                    tags.add(COMM(encoding=3, lang="eng", desc="source", text=source_url))

                if has_cover:
                    tags.delall("APIC")
                    cover_bytes = Path(cover_path).read_bytes()
                    tags.add(
                        APIC(
                            encoding=3,
                            mime="image/jpeg",
                            type=3,  # Front Cover
                            desc="Cover",
                            data=cover_bytes,
                        )
                    )

                tags.save(str(mp3_path), v2_version=3)
                return mp3_path
            except Exception as e:
                logger.warning("Mutagen ID3 tagging failed (%s); falling back to FFmpeg tagging...", e)

        # Fallback: FFmpeg ID3v2.3 metadata & attached picture stream copy
        try:
            tagged_tmp = mp3_path.with_suffix(".tagged.mp3")
            cmd = [FFMPEG_EXE, "-y", "-i", str(mp3_path)]
            if has_cover:
                cmd.extend(["-i", str(cover_path), "-map", "0:a", "-map", "1:v", "-c:v", "mjpeg", "-disposition:v:0", "attached_pic"])
            else:
                cmd.extend(["-map", "0:a"])
            cmd.extend(["-c:a", "copy", "-id3v2_version", "3", "-metadata", f"title={clean_title}"])
            if clean_artist:
                cmd.extend(["-metadata", f"artist={clean_artist}", "-metadata", f"album_artist={clean_artist}"])
            if clean_album:
                cmd.extend(["-metadata", f"album={clean_album}"])
            if clean_year:
                cmd.extend(["-metadata", f"date={clean_year}"])
            if source_url:
                cmd.extend(["-metadata", f"comment={source_url}"])
            cmd.append(str(tagged_tmp))

            subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True, timeout=30)
            if tagged_tmp.exists() and tagged_tmp.stat().st_size > 1024:
                tagged_tmp.replace(mp3_path)
        except Exception as e:
            logger.debug("FFmpeg ID3 fallback tagging failed: %s", e)

        return mp3_path

    def _extract_spotify_metadata(self, url: str) -> Dict[str, Any]:
        """
        Extract track title, artist(s), album, release year, duration, and high-res cover URL
        from a public Spotify track link without requiring API credentials.
        Uses a 3-tier resilient pipeline: Embed __NEXT_DATA__ -> Track Page OpenGraph -> oEmbed API.
        """
        if not requests:
            raise DownloaderError("Network library unavailable for Spotify metadata extraction.")

        resolved = resolve_spotify_url(url)
        track_id = extract_spotify_track_id(resolved)
        if not track_id:
            if any(seg in resolved.lower() for seg in ("/playlist/", "/album/", "/artist/", "/episode/", "/show/")):
                raise DownloaderError(
                    "در حال حاضر فقط دانلود تک‌آهنگ اسپاتیفای (Track) پشتیبانی می‌شود. لطفاً لینک مستقیم خود آهنگ را بفرستید."
                )
            raise DownloaderError("لینک اسپاتیفای معتبر نیست. لطفاً لینک مستقیم یک آهنگ (Track) را ارسال کنید.")

        canonical_url = f"https://open.spotify.com/track/{track_id}"
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
            ),
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
        }

        meta: Dict[str, Any] = {
            "track_id": track_id,
            "canonical_url": canonical_url,
            "title": "",
            "artist": "",
            "album": "",
            "year": "",
            "duration": 0,
            "cover_url": "",
        }

        # Tier 1: Spotify Embed page (__NEXT_DATA__ JSON — cleanest & fastest structured metadata)
        try:
            r_emb = requests.get(f"https://open.spotify.com/embed/track/{track_id}", headers=headers, timeout=12)
            if r_emb.status_code == 200 and r_emb.text:
                m_nd = re.search(r'<script[^>]+id="__NEXT_DATA__"[^>]*>(.*?)</script>', r_emb.text, re.DOTALL)
                if m_nd:
                    nd = json.loads(m_nd.group(1))
                    entity = (
                        nd.get("props", {})
                        .get("pageProps", {})
                        .get("state", {})
                        .get("data", {})
                        .get("entity", {})
                    )
                    if isinstance(entity, dict) and entity:
                        meta["title"] = (entity.get("name") or entity.get("title") or "").strip()
                        artists_raw = entity.get("artists") or []
                        artist_names = [a.get("name", "").strip() for a in artists_raw if isinstance(a, dict) and a.get("name")]
                        if artist_names:
                            meta["artist"] = ", ".join(artist_names)
                        elif entity.get("subtitle"):
                            meta["artist"] = str(entity.get("subtitle")).strip()

                        dur_ms = entity.get("duration") or entity.get("duration_ms") or 0
                        if isinstance(dur_ms, (int, float)) and dur_ms > 0:
                            meta["duration"] = int(round(dur_ms / 1000.0)) if dur_ms > 1000 else int(dur_ms)

                        rel = entity.get("releaseDate") or {}
                        if isinstance(rel, dict) and rel.get("isoString"):
                            meta["year"] = str(rel["isoString"])[:4]
                        elif isinstance(rel, str) and len(rel) >= 4:
                            meta["year"] = rel[:4]

                        # Album name if present
                        alb = entity.get("albumOfTrack") or entity.get("album") or {}
                        if isinstance(alb, dict) and alb.get("name"):
                            meta["album"] = str(alb["name"]).strip()

                        # Highest resolution cover art
                        images = (
                            (entity.get("visualIdentity") or {}).get("image")
                            or (entity.get("coverArt") or {}).get("sources")
                            or (alb.get("images") if isinstance(alb, dict) else None)
                            or []
                        )
                        if isinstance(images, list) and images:
                            valid_imgs = [im for im in images if isinstance(im, dict) and im.get("url")]
                            if valid_imgs:
                                valid_imgs.sort(key=lambda im: int(im.get("maxWidth") or im.get("width") or 0), reverse=True)
                                meta["cover_url"] = valid_imgs[0]["url"]
        except Exception as e:
            logger.debug("Spotify embed metadata parse failed for %s: %s", track_id, e)

        # Tier 2: Full track page OpenGraph metadata (fills album, release date, or fallback title/artist)
        if not (meta["title"] and meta["artist"] and meta["cover_url"] and meta["album"]):
            try:
                r_page = requests.get(canonical_url, headers=headers, timeout=12)
                if r_page.status_code == 200 and r_page.text and BeautifulSoup:
                    soup = BeautifulSoup(r_page.text, "html.parser")

                    def _meta_content(prop=None, name=None):
                        tag = soup.find("meta", property=prop) if prop else soup.find("meta", attrs={"name": name})
                        return (tag.get("content") or "").strip() if tag else ""

                    og_title = _meta_content(prop="og:title")
                    og_desc = _meta_content(prop="og:description")
                    og_img = _meta_content(prop="og:image")
                    m_dur = _meta_content(name="music:duration")
                    m_rel = _meta_content(name="music:release_date")
                    m_art = _meta_content(name="music:musician_description")

                    if not meta["title"] and og_title:
                        meta["title"] = og_title
                    if not meta["cover_url"] and og_img:
                        meta["cover_url"] = og_img
                    if not meta["duration"] and m_dur.isdigit():
                        meta["duration"] = int(m_dur)
                    if not meta["year"] and len(m_rel) >= 4:
                        meta["year"] = m_rel[:4]
                    if not meta["artist"] and m_art:
                        meta["artist"] = m_art

                    # Parse og:description: e.g. "Artist · Album · Song · 2021" or "Listen to X on Spotify. Artist · Song · 2021"
                    if og_desc:
                        desc_clean = re.sub(r"^Listen to .*? on Spotify\.\s*", "", og_desc, flags=re.IGNORECASE).strip()
                        parts = [p.strip() for p in desc_clean.split("·") if p.strip()]
                        if parts:
                            if not meta["artist"]:
                                meta["artist"] = parts[0]
                            for p_item in parts[1:]:
                                if re.match(r"^(19|20)\d{2}$", p_item):
                                    if not meta["year"]:
                                        meta["year"] = p_item
                                elif p_item.lower() not in ("song", "single", "track", "ep", "podcast"):
                                    if not meta["album"]:
                                        meta["album"] = p_item

                    # Parse <title>: e.g. "Blinding Lights - song and lyrics by The Weeknd | Spotify"
                    if not meta["artist"] and soup.title and soup.title.text:
                        t_txt = soup.title.text.strip()
                        m_by = re.search(r"by\s+(.+?)\s*\|\s*Spotify", t_txt, re.IGNORECASE)
                        if m_by:
                            meta["artist"] = m_by.group(1).strip()
                        if not meta["title"] and " - " in t_txt:
                            meta["title"] = t_txt.split(" - ", 1)[0].strip()
            except Exception as e:
                logger.debug("Spotify OpenGraph parse failed for %s: %s", track_id, e)

        # Tier 3: Spotify Public oEmbed API (extremely reliable fallback for title & cover)
        if not (meta["title"] and meta["cover_url"]):
            try:
                r_oe = requests.get(
                    f"https://open.spotify.com/oembed?url={quote(canonical_url, safe='')}",
                    headers=headers,
                    timeout=10,
                )
                if r_oe.status_code == 200:
                    oe = r_oe.json()
                    if not meta["title"] and oe.get("title"):
                        raw_t = str(oe["title"]).strip()
                        meta["title"] = raw_t
                    if not meta["cover_url"] and oe.get("thumbnail_url"):
                        meta["cover_url"] = str(oe["thumbnail_url"]).strip()
            except Exception as e:
                logger.debug("Spotify oEmbed fetch failed for %s: %s", track_id, e)

        if not meta["title"]:
            raise DownloaderError("امکان خواندن اطلاعات این آهنگ از اسپاتیفای وجود نداشت. مطمئن شوید لینک عمومی و معتبر است.")

        return meta

    @staticmethod
    def _score_youtube_music_candidate(
        entry: Dict[str, Any],
        target_title: str,
        target_artist: str,
        expected_duration: int = 0,
    ) -> float:
        """
        Score a YouTube search result against Spotify track metadata so we select
        the authentic YouTube Music / Official Audio stream rather than live/remix/covers.
        """
        score = 0.0
        cand_title = (entry.get("title") or "").lower()
        cand_channel = (entry.get("channel") or entry.get("uploader") or "").lower()
        t_low = (target_title or "").lower()
        a_low = (target_artist or "").lower()
        primary_artist = a_low.split(",")[0].strip() if a_low else ""

        # Official YouTube Music auto-generated "Artist - Topic" channel
        if cand_channel.endswith(" - topic") or " - topic" in cand_channel:
            score += 35.0
        if primary_artist and primary_artist in cand_channel:
            score += 20.0
        if t_low and t_low in cand_title:
            score += 20.0
        if primary_artist and primary_artist in cand_title:
            score += 10.0

        if "official audio" in cand_title or "(audio)" in cand_title or "[audio]" in cand_title:
            score += 12.0
        elif "official lyric" in cand_title:
            score += 6.0
        elif "official music video" in cand_title or "official video" in cand_title:
            score += 3.0

        # Penalize covers, remixes, live, slowed/reverb unless present in Spotify title
        penalties = (
            "live", "cover", "remix", "slowed", "reverb", "nightcore", "karaoke",
            "instrumental", "8d", "sped up", "reaction", "tutorial", "piano",
            "guitar", "acoustic", "mashup", "parody", "1 hour", "loop", "shorts",
        )
        for bad_kw in penalties:
            if bad_kw in cand_title and bad_kw not in t_low:
                score -= 25.0

        # Duration matching
        cand_dur = entry.get("duration") or 0
        if expected_duration > 0 and cand_dur and cand_dur > 0:
            diff = abs(float(cand_dur) - float(expected_duration))
            if diff <= 5:
                score += 30.0
            elif diff <= 15:
                score += 20.0
            elif diff <= 30:
                score += 10.0
            elif diff > 90:
                score -= 35.0
            else:
                score -= 10.0

        return score

    def _search_youtube_music_url(
        self,
        title: str,
        artist: str,
        expected_duration: int = 0,
    ) -> Optional[str]:
        """Find the best matching official YouTube Music / YouTube audio URL for a Spotify track."""
        if not yt_dlp:
            return None

        primary_artist = (artist or "").split(",")[0].strip()
        queries = []
        if primary_artist:
            queries.append(f"ytsearch5:{primary_artist} - {title} Topic")
            queries.append(f"ytsearch5:{primary_artist} - {title} official audio")
            queries.append(f"ytsearch5:{primary_artist} {title}")
        else:
            queries.append(f"ytsearch5:{title} official audio")

        best_url: Optional[str] = None
        best_score = -9999.0

        for q in queries:
            try:
                opts = self._get_ydl_base_opts(use_cookies=False, youtube_clients=["android_vr", "web"])
                opts.update({
                    "extract_flat": True,
                    "skip_download": True,
                    "noplaylist": True,
                    "quiet": True,
                })
                with yt_dlp.YoutubeDL(opts) as ydl:
                    res = ydl.extract_info(q, download=False)
                entries = (res or {}).get("entries") or []
                for entry in entries:
                    if not isinstance(entry, dict):
                        continue
                    vid_id = entry.get("id")
                    entry_url = entry.get("url") or (f"https://www.youtube.com/watch?v={vid_id}" if vid_id else None)
                    if not entry_url:
                        continue
                    if not entry_url.startswith("http"):
                        entry_url = f"https://www.youtube.com/watch?v={entry_url}"
                    sc = self._score_youtube_music_candidate(entry, title, artist, expected_duration)
                    if sc > best_score:
                        best_score = sc
                        best_url = entry_url
                # Early exit if we found an exact high-confidence official Topic/Audio match
                if best_url and best_score >= 55.0:
                    break
            except Exception as e:
                logger.debug("YouTube Music search failed for '%s': %s", q, e)
                continue

        return best_url

    def _download_spotify(
        self,
        url: str,
        temp_dir: Path,
        progress_callback: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> Dict[str, Any]:
        """
        Download a Spotify track by:
        1. Extracting authentic track title, artist(s), album, year, duration & high-res cover from Spotify.
        2. Finding the best matching official audio track on YouTube Music / YouTube.
        3. Downloading high-quality 192 kbps MP3 (with multi-client yt-dlp + Cobalt + pytubefix fallback).
        4. Embedding full ID3v2.3 tags + original Spotify front cover artwork.
        """
        meta = self._extract_spotify_metadata(url)
        title = meta["title"]
        artist = meta["artist"] or "Spotify"
        album = meta["album"]
        year = meta["year"]
        expected_dur = meta["duration"]
        cover_url = meta["cover_url"]
        canonical_url = meta["canonical_url"]

        logger.info("Spotify track resolved: '%s' by '%s' (album='%s', dur=%ds)", title, artist, album, expected_dur)

        yt_url = self._search_youtube_music_url(title, artist, expected_duration=expected_dur)
        if not yt_url:
            raise DownloaderError(
                f"آهنگ «{title}» ({artist}) در یوتیوب‌موزیک پیدا نشد."
            )

        # Download MP3 from the matched YouTube Music URL using resilient multi-engine YouTube pipeline
        mp3_path: Optional[Path] = None
        dl_err: Optional[Exception] = None

        if yt_dlp:
            has_cookies = self._is_valid_cookie_file(getattr(config, "COOKIES_FILE", None))
            attempts = [
                {"use_cookies": True, "clients": ["tv", "web_embedded"], "use_proxy": True},
                {"use_cookies": False, "clients": ["tv_samsung", "visionos", "android_vr"], "use_proxy": True},
                {"use_cookies": False, "clients": ["android_vr", "tv"], "use_proxy": False},
            ]
            if not has_cookies:
                attempts = [a for a in attempts if not a["use_cookies"]]

            for att in attempts:
                cur_opts = self._get_ydl_base_opts(
                    use_cookies=att["use_cookies"],
                    youtube_clients=att["clients"],
                    use_proxy=att["use_proxy"],
                )
                cur_opts.update({
                    "paths": {"home": temp_dir.as_posix()},
                    "outtmpl": {"default": "sp_audio_%(id).20s.%(ext)s"},
                    "format": "bestaudio/best",
                    "writethumbnail": False,
                    "postprocessors": [
                        {
                            "key": "FFmpegExtractAudio",
                            "preferredcodec": "mp3",
                            "preferredquality": "192",
                        }
                    ],
                })
                if progress_callback:
                    def _hook(d):
                        if d.get("status") == "downloading":
                            total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
                            downloaded = d.get("downloaded_bytes") or 0
                            speed = d.get("speed") or 0
                            eta = d.get("eta") or 0
                            percent = (downloaded / total * 100) if total > 0 else 0
                            progress_callback({
                                "percent": percent,
                                "downloaded": downloaded,
                                "total": total,
                                "speed": speed,
                                "eta": eta,
                            })
                    cur_opts["progress_hooks"] = [_hook]

                try:
                    with yt_dlp.YoutubeDL(cur_opts) as ydl:
                        ydl.extract_info(yt_url, download=True)
                    found = list(temp_dir.glob("*.mp3"))
                    if found:
                        mp3_path = found[0]
                        dl_err = None
                        break
                except Exception as e:
                    dl_err = e
                    logger.debug("Spotify->YouTube yt-dlp audio attempt failed: %s", e)

        if not mp3_path:
            try:
                cb = self._download_youtube_cobalt(yt_url, temp_dir, None, True, progress_callback)
                if cb and cb.get("file_path") and Path(cb["file_path"]).exists():
                    mp3_path = Path(cb["file_path"])
            except Exception as e:
                logger.debug("Spotify->Cobalt fallback failed: %s", e)

        if not mp3_path:
            try:
                pt = self._download_youtube_pytubefix(yt_url, temp_dir, None, True, progress_callback)
                if pt and pt.get("file_path") and Path(pt["file_path"]).exists():
                    mp3_path = Path(pt["file_path"])
            except Exception as e:
                logger.debug("Spotify->pytubefix fallback failed: %s", e)

        if not mp3_path or not mp3_path.exists():
            raise DownloaderError(f"دانلود صوت آهنگ «{title}» از یوتیوب‌موزیک ناموفق بود: {dl_err or 'No audio stream'}")

        # Prepare original Spotify cover art (full res for ID3 + 320px <200KB for Telegram)
        full_cover, tg_thumb = self._prepare_audio_cover_art(cover_url, temp_dir, prefix="spotify_cover")

        # Embed complete ID3v2.3 tags and original Spotify cover art
        self._tag_mp3_file(
            mp3_path=mp3_path,
            title=title,
            artist=artist,
            album=album,
            year=year,
            cover_path=full_cover,
            source_url=canonical_url,
        )

        # Clean final filename: "Artist - Title.mp3"
        final_name = self._sanitize_audio_filename(artist, title, fallback=meta["track_id"])
        final_path = temp_dir / final_name
        if final_path != mp3_path:
            try:
                mp3_path.replace(final_path)
                mp3_path = final_path
            except Exception:
                pass

        filesize_mb = mp3_path.stat().st_size / (1024 * 1024)
        if filesize_mb > self._get_effective_upload_limit_mb():
            raise DownloaderError(
                f"Audio file is too large for Telegram ({filesize_mb:.1f} MB > {self._get_effective_upload_limit_mb():.0f} MB limit)."
            )

        actual_duration = expected_dur or self._get_file_duration(mp3_path)

        return {
            "type": "audio",
            "file_path": mp3_path,
            "file_paths": [mp3_path],
            "thumb_file": tg_thumb or full_cover,
            "dir_path": temp_dir,
            "title": title,
            "uploader": artist,
            "album": album,
            "year": year,
            "duration": actual_duration,
            "thumbnail": cover_url,
            "filesize_mb": filesize_mb,
            "platform": "Spotify",
        }

    def _download_soundcloud(
        self,
        url: str,
        temp_dir: Path,
        progress_callback: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> Dict[str, Any]:
        """
        Download SoundCloud tracks as 192 kbps MP3 with full ID3v2.3 tags and high-res artwork.
        Supports shortened on.soundcloud.com / snd.sc links and Cobalt fallback.
        """
        resolved_url = resolve_soundcloud_url(url)
        info: Dict[str, Any] = {}
        mp3_path: Optional[Path] = None
        last_err: Optional[Exception] = None

        if yt_dlp:
            ydl_opts = self._get_ydl_base_opts(use_cookies=False)
            ydl_opts.update({
                "paths": {"home": temp_dir.as_posix()},
                "outtmpl": {"default": "sc_%(id).30s.%(ext)s"},
                "format": "bestaudio/best",
                "noplaylist": True,
                "writethumbnail": False,
                "postprocessors": [
                    {
                        "key": "FFmpegExtractAudio",
                        "preferredcodec": "mp3",
                        "preferredquality": "192",
                    }
                ],
            })
            if progress_callback:
                def _hook(d):
                    if d.get("status") == "downloading":
                        total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
                        downloaded = d.get("downloaded_bytes") or 0
                        speed = d.get("speed") or 0
                        eta = d.get("eta") or 0
                        percent = (downloaded / total * 100) if total > 0 else 0
                        progress_callback({
                            "percent": percent,
                            "downloaded": downloaded,
                            "total": total,
                            "speed": speed,
                            "eta": eta,
                        })
                ydl_opts["progress_hooks"] = [_hook]

            try:
                with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                    extracted = ydl.extract_info(resolved_url, download=True)
                    if isinstance(extracted, dict):
                        if extracted.get("entries"):
                            entries = [e for e in extracted["entries"] if e]
                            info = entries[0] if entries else extracted
                        else:
                            info = extracted
                found = list(temp_dir.glob("*.mp3"))
                if found:
                    mp3_path = found[0]
            except Exception as e:
                last_err = e
                logger.warning("SoundCloud yt-dlp download failed (%s); trying Cobalt fallback...", e)

        if not mp3_path:
            try:
                cb = self._download_youtube_cobalt(resolved_url, temp_dir, None, True, progress_callback)
                if cb and cb.get("file_path") and Path(cb["file_path"]).exists():
                    mp3_path = Path(cb["file_path"])
                    info.setdefault("title", cb.get("title") or "SoundCloud Track")
                    info.setdefault("uploader", "SoundCloud")
            except Exception as e:
                logger.debug("SoundCloud Cobalt fallback failed: %s", e)

        if not mp3_path or not mp3_path.exists():
            raise DownloaderError(f"دانلود از ساندکلود ناموفق بود: {last_err or 'Unable to extract audio stream'}")

        title = (info.get("track") or info.get("title") or "SoundCloud Track").strip()
        artist = (info.get("artist") or info.get("uploader") or info.get("creator") or "SoundCloud").strip()
        album = (info.get("album") or "SoundCloud").strip()
        upload_date = str(info.get("release_year") or info.get("upload_date") or "")
        year = upload_date[:4] if len(upload_date) >= 4 else ""
        duration = int(info.get("duration") or 0) or self._get_file_duration(mp3_path)

        # Upgrade SoundCloud cover art to 500x500 HD if available
        cover_url = (info.get("thumbnail") or "").strip()
        if cover_url and "sndcdn.com" in cover_url:
            cover_url = re.sub(r"-(?:large|t200x200|t300x300|badge|small|tiny)\.", "-t500x500.", cover_url)

        full_cover, tg_thumb = self._prepare_audio_cover_art(cover_url, temp_dir, prefix="sc_cover")

        # Embed full ID3v2.3 tags + cover art
        self._tag_mp3_file(
            mp3_path=mp3_path,
            title=title,
            artist=artist,
            album=album,
            year=year,
            cover_path=full_cover,
            source_url=resolved_url,
        )

        # Clean final filename: "Artist - Title.mp3"
        final_name = self._sanitize_audio_filename(artist, title, fallback="soundcloud_track")
        final_path = temp_dir / final_name
        if final_path != mp3_path:
            try:
                mp3_path.replace(final_path)
                mp3_path = final_path
            except Exception:
                pass

        filesize_mb = mp3_path.stat().st_size / (1024 * 1024)
        if filesize_mb > self._get_effective_upload_limit_mb():
            raise DownloaderError(
                f"Audio file is too large for Telegram ({filesize_mb:.1f} MB > {self._get_effective_upload_limit_mb():.0f} MB limit)."
            )

        return {
            "type": "audio",
            "file_path": mp3_path,
            "file_paths": [mp3_path],
            "thumb_file": tg_thumb or full_cover,
            "dir_path": temp_dir,
            "title": title,
            "uploader": artist,
            "album": album,
            "year": year,
            "duration": duration,
            "thumbnail": cover_url,
            "filesize_mb": filesize_mb,
            "platform": "SoundCloud",
        }

    def _load_instagram_cookies_dict(self) -> Dict[str, str]:
        """Extract Instagram cookies from config.COOKIES_FILE and env variables as a dict."""
        cookies: Dict[str, str] = {}
        try:
            config.reload_cookies()
        except Exception:
            pass
        cookie_file = getattr(config, "COOKIES_FILE", None)
        if cookie_file and self._is_valid_cookie_file(cookie_file):
            try:
                cj = http.cookiejar.MozillaCookieJar(str(cookie_file))
                cj.load(ignore_discard=True, ignore_expires=True)
                for c in cj:
                    if "instagram.com" in (c.domain or ""):
                        cookies[c.name] = c.value
            except Exception as e:
                logger.debug("Could not load Instagram cookies from file: %s", e)
        ig_sess = os.getenv("INSTAGRAM_SESSION_ID", "").strip()
        if ig_sess and "sessionid" not in cookies:
            cookies["sessionid"] = ig_sess
        return cookies

    def _download_instagram_stories(
        self,
        username: str,
        temp_dir: Path,
        max_items: int = 20,
    ) -> Dict[str, Any]:
        """
        Download all active Instagram stories for a public account using:
        1. Instaloader with the bot's configured Instagram cookies
        2. Direct Instagram reels_media Web API with cookies
        3. SaveInsta story resolver fallback (cookie-less for public accounts)
        Returns a single grouped album (or single photo/video if only 1 story exists).
        """
        clean_user = (username or "").strip().lstrip("@")
        if not clean_user:
            raise DownloaderError("نام کاربری اینستاگرام معتبر نیست.")

        ig_cookies = self._load_instagram_cookies_dict()
        has_ig_auth = bool(ig_cookies.get("sessionid"))
        downloaded_files: List[Path] = []
        found_no_stories = False

        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
            ),
            "Accept": "*/*",
            "Accept-Language": "en-US,en;q=0.9",
        }

        def _download_story_urls(items: List[Tuple[str, str]]) -> List[Path]:
            """Concurrently download list of (media_kind, url) into temp_dir."""
            if not items or not requests:
                return []

            def _dl_one(args):
                idx, kind, m_url = args
                ext = ".mp4" if kind == "video" else ".jpg"
                dest = temp_dir / f"story_{clean_user}_{idx:02d}{ext}"
                try:
                    r = requests.get(m_url, headers=headers, stream=(kind == "video"), timeout=30)
                    if r.status_code == 200:
                        with open(dest, "wb") as f:
                            for chunk in r.iter_content(STREAM_CHUNK_SIZE):
                                if chunk:
                                    f.write(chunk)
                        if dest.exists() and dest.stat().st_size > 200:
                            if kind == "video":
                                return (idx, dest)
                            valid_img = sanitize_image_file(dest)
                            if valid_img:
                                return (idx, valid_img)
                except Exception as de:
                    logger.debug("Story item %d download failed: %s", idx, de)
                return (idx, None)

            tasks = [(i, k, u) for i, (k, u) in enumerate(items[:max_items])]
            results: List[Path] = []
            with ThreadPoolExecutor(max_workers=min(len(tasks), 4)) as pool:
                out = list(pool.map(_dl_one, tasks))
                out.sort(key=lambda x: x[0])
                for _, fp in out:
                    if fp:
                        results.append(fp)
            return results

        # Tier 1: Direct Instagram API with configured session cookies (fastest & cleanest)
        if requests and has_ig_auth:
            try:
                sess = requests.Session()
                for k, v in ig_cookies.items():
                    sess.cookies.set(k, v, domain=".instagram.com")
                api_headers = {
                    **headers,
                    "X-IG-App-ID": "936619743392459",
                    "X-CSRFToken": ig_cookies.get("csrftoken", ""),
                    "Referer": f"https://www.instagram.com/{clean_user}/",
                }
                r_prof = sess.get(
                    f"https://www.instagram.com/api/v1/users/web_profile_info/?username={clean_user}",
                    headers=api_headers,
                    timeout=12,
                )
                if r_prof.status_code == 200:
                    u_obj = (r_prof.json().get("data") or {}).get("user") or {}
                    uid = u_obj.get("id")
                    if uid:
                        r_reel = sess.get(
                            f"https://www.instagram.com/api/v1/feed/reels_media/?reel_ids={uid}",
                            headers=api_headers,
                            timeout=12,
                        )
                        if r_reel.status_code == 200:
                            reels = r_reel.json().get("reels_media") or []
                            if not reels and isinstance(r_reel.json().get("reels"), dict):
                                reel_obj = r_reel.json()["reels"].get(str(uid))
                                if reel_obj:
                                    reels = [reel_obj]
                            story_urls: List[Tuple[str, str]] = []
                            for reel in reels:
                                for item in (reel.get("items") or []):
                                    v_vers = item.get("video_versions") or []
                                    if v_vers and isinstance(v_vers, list) and v_vers[0].get("url"):
                                        story_urls.append(("video", v_vers[0]["url"]))
                                    else:
                                        i_cands = (item.get("image_versions2") or {}).get("candidates") or []
                                        if i_cands and isinstance(i_cands, list) and i_cands[0].get("url"):
                                            story_urls.append(("photo", i_cands[0]["url"]))
                            if story_urls:
                                downloaded_files = _download_story_urls(story_urls)
                            else:
                                found_no_stories = True
            except Exception as e:
                logger.debug("Instagram reels_media API story fetch failed for @%s: %s", clean_user, e)

        # Tier 2: Instaloader with injected cookies
        if not downloaded_files and not found_no_stories and instaloader and has_ig_auth:
            try:
                L = instaloader.Instaloader(
                    download_pictures=True,
                    download_videos=True,
                    download_video_thumbnails=False,
                    save_metadata=False,
                    compress_json=False,
                    max_connection_attempts=2,
                    dirname_pattern=str(temp_dir),
                )
                for k, v in ig_cookies.items():
                    L.context._session.cookies.set(k, v, domain=".instagram.com")
                profile = instaloader.Profile.from_username(L.context, clean_user)
                story_urls_il: List[Tuple[str, str]] = []
                for story in L.get_stories(userids=[profile.userid]):
                    for item in story.get_items():
                        if item.is_video and item.video_url:
                            story_urls_il.append(("video", item.video_url))
                        elif item.url:
                            story_urls_il.append(("photo", item.url))
                if story_urls_il:
                    downloaded_files = _download_story_urls(story_urls_il)
                else:
                    found_no_stories = True
            except Exception as e:
                logger.debug("Instaloader story fetch failed for @%s: %s", clean_user, e)

        # Tier 3: SaveInsta public story API fallback (works for public accounts without cookies)
        if not downloaded_files and not found_no_stories and requests:
            try:
                si_headers = {
                    **headers,
                    "Referer": "https://saveinsta.to/en/instagram-story-download",
                }
                h_res = requests.get("https://saveinsta.to/en/instagram-story-download", headers=si_headers, timeout=10)
                if h_res.status_code == 200:
                    k_exp_m = re.search(r'k_exp\s*=\s*["\']([^"\']+)["\']', h_res.text)
                    k_token_m = re.search(r'k_token\s*=\s*["\']([^"\']+)["\']', h_res.text)
                    if k_exp_m and k_token_m:
                        story_page_url = f"https://www.instagram.com/stories/{clean_user}/"
                        v_res = requests.post(
                            "https://saveinsta.to/api/userverify",
                            data={"url": story_page_url},
                            headers={**si_headers, "X-Requested-With": "XMLHttpRequest", "Origin": "https://saveinsta.to"},
                            timeout=10,
                        )
                        cftoken = (v_res.json() if v_res.status_code == 200 else {}).get("token")
                        if cftoken:
                            s_res = requests.post(
                                "https://saveinsta.to/api/ajaxSearch",
                                data={
                                    "q": story_page_url,
                                    "t": "story",
                                    "lang": "en",
                                    "v": "v2",
                                    "k_exp": k_exp_m.group(1),
                                    "k_token": k_token_m.group(1),
                                    "cftoken": cftoken,
                                },
                                headers={**si_headers, "X-Requested-With": "XMLHttpRequest", "Origin": "https://saveinsta.to"},
                                timeout=18,
                            )
                            if s_res.status_code == 200:
                                s_json = s_res.json()
                                d_html = s_json.get("data", "") if s_json.get("status") == "ok" else ""
                                if d_html:
                                    li_items = re.findall(r'<li\b[^>]*>([\s\S]*?)</li>', d_html) or [d_html]
                                    si_urls: List[Tuple[str, str]] = []
                                    for li_block in li_items[:max_items]:
                                        btn_matches = re.findall(
                                            r'href=["\'](https://dl\.snapcdn\.app/saveinsta\?token=[^\s"\'<>]+)["\']',
                                            li_block,
                                        )
                                        if not btn_matches:
                                            continue
                                        best_u = None
                                        is_v = False
                                        for b_url in btn_matches:
                                            t_val = urllib.parse.parse_qs(urllib.parse.urlparse(b_url).query).get("token", [""])[0]
                                            if t_val:
                                                try:
                                                    payload = t_val.split(".")[1]
                                                    padded = payload + "=" * (-len(payload) % 4)
                                                    d = json.loads(base64.urlsafe_b64decode(padded).decode("utf-8"))
                                                    direct = d.get("url", "")
                                                    if ".mp4" in direct or "video" in direct:
                                                        best_u = direct
                                                        is_v = True
                                                        break
                                                    elif not best_u and direct:
                                                        best_u = direct
                                                except Exception:
                                                    pass
                                        if best_u:
                                            si_urls.append(("video" if is_v else "photo", best_u))
                                    if si_urls:
                                        downloaded_files = _download_story_urls(si_urls)
            except Exception as e:
                logger.debug("SaveInsta story fallback failed for @%s: %s", clean_user, e)

        if not downloaded_files:
            if found_no_stories:
                raise DownloaderError(f"هیچ استوری فعالی در حال حاضر برای @{clean_user} وجود ندارد.")
            if not has_ig_auth:
                raise DownloaderError(
                    f"دریافت استوری‌های @{clean_user} بدون کوکی ممکن نشد. "
                    "ادمین می‌تواند با ارسال فایل cookies.txt (یا /cookies) نشست اینستاگرام را فعال کند."
                )
            raise DownloaderError(
                f"امکان دریافت استوری‌های @{clean_user} وجود نداشت. ممکن است پیج خصوصی باشد، استوری فعالی نداشته باشد، یا کوکی منقضی شده باشد."
            )

        total_mb = sum(f.stat().st_size for f in downloaded_files) / (1024 * 1024)
        if len(downloaded_files) == 1:
            target = downloaded_files[0]
            is_vid = target.suffix.lower() in VIDEO_EXTS
            thumb_file = self._extract_video_thumbnail(target, temp_dir) if is_vid else None
            return {
                "type": "video" if is_vid else "photo",
                "file_path": target,
                "file_paths": [target],
                "dir_path": temp_dir,
                "title": f"استوری @{clean_user}",
                "uploader": clean_user,
                "duration": self._get_file_duration(target) if is_vid else 0,
                "thumbnail": None,
                "thumb_file": thumb_file,
                "filesize_mb": total_mb,
                "platform": "Instagram",
                "is_story": True,
            }

        return {
            "type": "album",
            "file_path": downloaded_files[0],
            "file_paths": downloaded_files,
            "dir_path": temp_dir,
            "title": f"استوری‌های @{clean_user}",
            "uploader": clean_user,
            "duration": 0,
            "thumbnail": None,
            "filesize_mb": total_mb,
            "platform": "Instagram",
            "is_story": True,
        }

    async def download_instagram_stories(self, username: str) -> Dict[str, Any]:
        """Download all active Instagram stories for a username asynchronously."""
        temp_dir = Path(tempfile.mkdtemp(dir=str(self.download_dir)))
        try:
            return await asyncio.to_thread(self._download_instagram_stories, username, temp_dir)
        except Exception:
            shutil.rmtree(temp_dir, ignore_errors=True)
            raise

    def _extract_spotify_collection_tracks(self, url: str, max_items: int = 100) -> Dict[str, Any]:
        """
        Extract lightweight track metadata from a Spotify playlist or album without downloading any audio.
        Uses Spotify Embed __NEXT_DATA__ JSON (zero API key required, up to 100 tracks).
        """
        if not requests:
            raise DownloaderError("Network library unavailable.")
        resolved = resolve_spotify_url(url)
        info = extract_spotify_collection_info(resolved)
        if not info:
            raise DownloaderError("لینک پلی‌لیست یا آلبوم اسپاتیفای معتبر نیست.")
        kind, cid = info
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
            ),
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
        }

        col_title = f"Spotify {'Album' if kind == 'album' else 'Playlist'}"
        col_author = "Spotify"
        tracks: List[Dict[str, Any]] = []

        # Tier 1: Spotify Embed page (__NEXT_DATA__ JSON)
        try:
            r = requests.get(f"https://open.spotify.com/embed/{kind}/{cid}", headers=headers, timeout=14)
            if r.status_code == 200 and r.text:
                m_nd = re.search(r'<script[^>]+id="__NEXT_DATA__"[^>]*>(.*?)</script>', r.text, re.DOTALL)
                if m_nd:
                    nd = json.loads(m_nd.group(1))
                    entity = (
                        nd.get("props", {})
                        .get("pageProps", {})
                        .get("state", {})
                        .get("data", {})
                        .get("entity", {})
                    )
                    if isinstance(entity, dict) and entity:
                        col_title = (entity.get("name") or entity.get("title") or col_title).strip()
                        col_author = (entity.get("subtitle") or col_author).strip()
                        raw_list = entity.get("trackList") or []
                        for idx, item in enumerate(raw_list[:max_items], 1):
                            if not isinstance(item, dict):
                                continue
                            uri = item.get("uri") or item.get("uid") or ""
                            tid = extract_spotify_track_id(uri)
                            if not tid and isinstance(uri, str) and len(uri) == 22 and uri.isalnum():
                                tid = uri
                            if not tid:
                                continue
                            t_title = (item.get("title") or item.get("name") or f"Track {idx}").strip()
                            t_artist = (item.get("subtitle") or col_author or "").strip()
                            dur_ms = item.get("duration") or 0
                            dur_s = int(round(dur_ms / 1000.0)) if isinstance(dur_ms, (int, float)) and dur_ms > 1000 else int(dur_ms or 0)
                            tracks.append({
                                "index": idx,
                                "title": t_title,
                                "artist": t_artist,
                                "duration": dur_s,
                                "url": f"https://open.spotify.com/track/{tid}",
                            })
        except Exception as e:
            logger.debug("Spotify embed collection parse failed for %s/%s: %s", kind, cid, e)

        # Tier 2: Full page meta tags fallback (<meta name="music:song" content="...">)
        if not tracks:
            try:
                r2 = requests.get(f"https://open.spotify.com/{kind}/{cid}", headers=headers, timeout=14)
                if r2.status_code == 200 and r2.text and BeautifulSoup:
                    soup = BeautifulSoup(r2.text, "html.parser")
                    og_t = soup.find("meta", property="og:title")
                    if og_t and og_t.get("content"):
                        col_title = og_t["content"].strip()
                    song_tags = soup.find_all("meta", attrs={"name": "music:song"})
                    for idx, tag in enumerate(song_tags[:max_items], 1):
                        s_url = (tag.get("content") or "").strip()
                        tid = extract_spotify_track_id(s_url)
                        if tid:
                            tracks.append({
                                "index": idx,
                                "title": f"Track {idx}",
                                "artist": col_author,
                                "duration": 0,
                                "url": f"https://open.spotify.com/track/{tid}",
                            })
            except Exception as e:
                logger.debug("Spotify HTML collection fallback failed: %s", e)

        if not tracks:
            raise DownloaderError("هیچ آهنگی در این پلی‌لیست/آلبوم اسپاتیفای پیدا نشد. مطمئن شوید لینک عمومی است.")

        return {
            "platform": "Spotify",
            "kind": kind,
            "title": col_title,
            "uploader": col_author,
            "tracks": tracks,
        }

    def _extract_youtube_playlist_tracks(self, url: str, max_items: int = 80) -> Dict[str, Any]:
        """Extract lightweight flat video list from a YouTube playlist without downloading media."""
        if not yt_dlp:
            raise DownloaderError("yt-dlp is unavailable.")

        opts = self._get_ydl_base_opts(use_cookies=False, youtube_clients=["android_vr", "web"])
        opts.update({
            "extract_flat": "in_playlist",
            "skip_download": True,
            "noplaylist": False,
            "playlistend": max_items,
            "quiet": True,
        })

        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)

        if not isinstance(info, dict):
            raise DownloaderError("امکان خواندن اطلاعات این پلی‌لیست یوتیوب وجود نداشت.")

        pl_title = (info.get("title") or "YouTube Playlist").strip()
        pl_uploader = (info.get("uploader") or info.get("channel") or "YouTube").strip()
        entries = info.get("entries") or []
        tracks: List[Dict[str, Any]] = []

        for entry in entries:
            if not isinstance(entry, dict):
                continue
            vid_id = entry.get("id")
            t_title = (entry.get("title") or "").strip()
            if not vid_id or t_title in ("[Deleted video]", "[Private video]"):
                continue
            e_url = entry.get("url") or f"https://www.youtube.com/watch?v={vid_id}"
            if not str(e_url).startswith("http"):
                e_url = f"https://www.youtube.com/watch?v={vid_id}"
            tracks.append({
                "index": len(tracks) + 1,
                "title": t_title or f"Video {len(tracks) + 1}",
                "artist": (entry.get("channel") or entry.get("uploader") or pl_uploader).strip(),
                "duration": int(entry.get("duration") or 0),
                "url": e_url,
            })
            if len(tracks) >= max_items:
                break

        if not tracks:
            raise DownloaderError("هیچ ویدیوی قابل دانلودی در این پلی‌لیست یوتیوب پیدا نشد.")

        return {
            "platform": "YouTube",
            "kind": "playlist",
            "title": pl_title,
            "uploader": pl_uploader,
            "tracks": tracks,
        }

    async def get_playlist_tracks(self, url: str, max_items: int = 80) -> Dict[str, Any]:
        """Extract lightweight paginated track list for Spotify playlists/albums or YouTube playlists."""
        if is_spotify_url(url):
            resolved = await asyncio.to_thread(resolve_spotify_url, url)
            if is_spotify_collection_url(resolved):
                return await asyncio.to_thread(self._extract_spotify_collection_tracks, resolved, max_items)
        if is_youtube_playlist_url(url):
            return await asyncio.to_thread(self._extract_youtube_playlist_tracks, url, max_items)
        raise DownloaderError("این لینک به عنوان پلی‌لیست یا آلبوم پشتیبانی‌شده شناسایی نشد.")

    def _search_inline_tracks(self, query: str, limit: int = 6) -> List[Dict[str, Any]]:
        """Fast lightweight YouTube Music / YouTube search for Telegram Inline Mode."""
        if not yt_dlp or not query or len(query.strip()) < 2:
            return []
        q_clean = query.strip()
        opts = self._get_ydl_base_opts(use_cookies=False, youtube_clients=["android_vr", "web"])
        opts.update({
            "extract_flat": True,
            "skip_download": True,
            "noplaylist": True,
            "quiet": True,
            "socket_timeout": 8,
        })
        results: List[Dict[str, Any]] = []
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(f"ytsearch{limit}:{q_clean}", download=False)
            for entry in (info or {}).get("entries") or []:
                if not isinstance(entry, dict):
                    continue
                vid_id = entry.get("id")
                if not vid_id:
                    continue
                e_url = f"https://www.youtube.com/watch?v={vid_id}"
                thumb = None
                thumbs = entry.get("thumbnails") or []
                if thumbs and isinstance(thumbs, list):
                    thumb = thumbs[-1].get("url") or thumbs[0].get("url")
                if not thumb:
                    thumb = f"https://i.ytimg.com/vi/{vid_id}/hqdefault.jpg"
                results.append({
                    "id": vid_id,
                    "title": (entry.get("title") or "Track").strip(),
                    "artist": (entry.get("channel") or entry.get("uploader") or "YouTube").strip(),
                    "duration": int(entry.get("duration") or 0),
                    "url": e_url,
                    "thumbnail": thumb,
                })
        except Exception as e:
            logger.debug("Inline search failed for '%s': %s", q_clean, e)
        return results

    async def search_inline_tracks(self, query: str, limit: int = 6) -> List[Dict[str, Any]]:
        """Async wrapper for fast inline song/video search."""
        return await asyncio.to_thread(self._search_inline_tracks, query, limit)

    async def download_media(
        self,
        url: str,
        resolution: Optional[int] = None,
        progress_callback: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> Dict[str, Any]:
        """Download media and apply smart visually-lossless compression when enabled."""
        result = await self._download_media_core(url, resolution=resolution, progress_callback=progress_callback)
        if result and result.get("type") == "video" and not result.get("is_compressed") and not result.get("is_split"):
            dir_path = result.get("dir_path") or (Path(result["file_path"]).parent if result.get("file_path") else None)
            if dir_path:
                try:
                    result = await asyncio.to_thread(self._apply_smart_compression, result, Path(dir_path))
                except Exception:
                    shutil.rmtree(Path(dir_path), ignore_errors=True)
                    raise
        return result

    async def _download_media_core(
        self,
        url: str,
        resolution: Optional[int] = None,
        progress_callback: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> Dict[str, Any]:
        """
        Main media downloader entrypoint.
        Routes to Twitter fast extractor, yt-dlp (YouTube, Pinterest video, Instagram, TikTok, etc.),
        and specialized fallbacks (Pinterest photo downloader, gallery-dl).
        """
        temp_dir = Path(tempfile.mkdtemp(dir=str(self.download_dir)))

        # Resolve Pinterest pin.it redirects upfront
        if is_pinterest_url(url):
            url = resolve_pinterest_url(url)

        # Resolve Reddit mobile share links upfront
        if is_reddit_url(url):
            url = resolve_reddit_url(url)

        try:
            # Profile & Avatar links (Instagram, GitHub, Telegram, X/Twitter, YouTube, TikTok, Reddit, Pinterest, Threads)
            if is_profile_url(url):
                parsed = parse_profile_input(url)
                if parsed:
                    plat, u_name, c_url = parsed
                    return await asyncio.to_thread(self._download_profile_avatar, plat, u_name, c_url or url, temp_dir)

            # Direct image links (.jpg, .png, .webp, i.redd.it, imgur, etc.)
            clean_u = url.split("?")[0].lower()
            host = _get_url_host(url)
            if any(clean_u.endswith(ext) for ext in IMAGE_EXTS) or any(host == h or host.endswith("." + h) for h in ("i.redd.it", "preview.redd.it", "i.imgur.com", "i.ibb.co")):
                img_res = await asyncio.to_thread(self._download_direct_image, url, temp_dir)
                if img_res:
                    return img_res

            # 0. Specialized Spotify & SoundCloud Audio Downloaders
            if is_spotify_url(url):
                return await asyncio.to_thread(self._download_spotify, url, temp_dir, progress_callback)

            if is_soundcloud_url(url):
                return await asyncio.to_thread(self._download_soundcloud, url, temp_dir, progress_callback)

            # 0.4. Specialized GetComics Downloader (direct .cbr/.cbz/.zip/.pdf & multi-volume picker)
            if is_getcomics_url(url):
                return await asyncio.to_thread(self._download_getcomics, url, temp_dir, progress_callback)

            # 0.5. Specialized GitHub Downloader (repositories as zip, releases, and raw assets)
            if is_github_url(url):
                return await asyncio.to_thread(self._download_github, url, temp_dir, progress_callback)

            # 1. Specialized TeraBox Downloader
            if is_terabox_url(url):
                return await asyncio.to_thread(self._download_terabox, url, temp_dir, progress_callback)

            # 2. Specialized DiskWala Downloader
            if is_diskwala_url(url):
                return await asyncio.to_thread(self._download_diskwala, url, temp_dir, progress_callback)

            # 3. Specialized Twitter / X Downloader (video, photo, album, text-only, quote & reply tweets)
            if is_twitter_url(url):
                try:
                    tw_res = await asyncio.to_thread(self._download_twitter, url, temp_dir, resolution)
                    if tw_res:
                        return tw_res
                except Exception as e:
                    logger.warning(f"Twitter engine error, trying fallback: {e}")

            # 4. Specialized TikTok Downloader (watermark-free direct API with regional ISP bypass)
            if is_tiktok_url(url):
                try:
                    tt_res = await asyncio.to_thread(self._download_tiktok, url, temp_dir, progress_callback)
                    if tt_res:
                        return tt_res
                except Exception as e:
                    logger.warning(f"TikTok direct engine error, trying fallback: {e}")

            # 4.9. Specialized Instagram Story Downloader
            if is_instagram_story_url(url):
                st_user = extract_instagram_story_username(url)
                if st_user:
                    return await asyncio.to_thread(self._download_instagram_stories, st_user, temp_dir)

            # 5. Specialized Instagram Downloader (photos, multi-image carousels, reels)
            if is_instagram_url(url):
                try:
                    ig_res = await asyncio.to_thread(self._download_instagram, url, temp_dir)
                    if ig_res:
                        return ig_res
                except Exception as e:
                    logger.warning(f"Instagram engine error, trying fallback: {e}")

            # 6. Specialized Reddit Downloader (videos with merged audio, single images, photo galleries)
            if is_reddit_url(url):
                try:
                    red_res = await asyncio.to_thread(self._download_reddit, url, temp_dir, progress_callback)
                    if red_res:
                        return red_res
                except Exception as e:
                    logger.warning(f"Reddit specialized extractor error, trying fallback: {e}")

                raise DownloaderError(
                    "Unable to extract media from this Reddit post. Please ensure the link is public and contains downloadable video or image media."
                )

            # 6.5. Direct article extraction for news and editorial articles
            if detect_link_type(url) == "article":
                art_res = await asyncio.to_thread(self._extract_webpage_article, url, temp_dir)
                if art_res:
                    return art_res

            # 7. Main yt-dlp download (handles YouTube, Instagram, TikTok, Reddit, Pinterest, Facebook, etc.)
            try:
                return await asyncio.to_thread(self._download_ytdlp, url, temp_dir, resolution, progress_callback)
            except Exception as ytdl_err:
                logger.info(f"yt-dlp attempt failed for {url}: {ytdl_err}")

                # 3.5. Fallback to Cobalt API and pytubefix for YouTube when yt-dlp hits 403/bot blocks
                if is_youtube_url(url):
                    clean_yt = normalize_youtube_url(url)
                    try:
                        cb_res = await asyncio.to_thread(
                            self._download_youtube_cobalt, clean_yt, temp_dir, resolution, False, progress_callback
                        )
                        if cb_res:
                            return cb_res
                    except DownloaderError:
                        raise
                    except Exception as cb_err:
                        logger.warning(f"YouTube Cobalt fallback error: {cb_err}")
                    try:
                        pt_res = await asyncio.to_thread(
                            self._download_youtube_pytubefix, clean_yt, temp_dir, resolution, False, progress_callback
                        )
                        if pt_res:
                            return pt_res
                    except DownloaderError:
                        raise
                    except Exception as pt_err:
                        logger.warning(f"YouTube pytubefix fallback error: {pt_err}")

                # 4. Fallback to specialized Pinterest handler (for image pins or pins with no video streams)
                if is_pinterest_url(url) and Pinterest:
                    try:
                        return await asyncio.to_thread(self._download_pinterest, url, temp_dir)
                    except Exception as pin_err:
                        logger.warning(f"Pinterest fallback error: {pin_err}")

                # 5. Secondary fallback to Instagram extractor
                if is_instagram_url(url):
                    try:
                        ig_res = await asyncio.to_thread(self._download_instagram, url, temp_dir)
                        if ig_res:
                            return ig_res
                    except Exception as ig_err:
                        logger.warning(f"Instagram fallback error: {ig_err}")

                # 6. Fallback to gallery-dl for posts without video streams (Instagram photos, carousels, Pinterest images)
                gdl_res = await asyncio.to_thread(self._download_gallery_dl, url, temp_dir)
                if gdl_res:
                    return gdl_res

                # 7. Fallback to webpage/article extraction ONLY if link is classified as article
                if detect_link_type(url) == "article":
                    art_res = await asyncio.to_thread(self._extract_webpage_article, url, temp_dir)
                    if art_res:
                        return art_res

                if is_instagram_url(url):
                    raise DownloaderError(
                        "Instagram requires authentication or an active session to access this post. "
                        "Please export your cookies using the 'Get cookies.txt LOCALLY' browser extension "
                        "and upload them using /cookies, or configure INSTAGRAM_COOKIES in .env."
                    )

                raise DownloaderError(f"Download failed: {ytdl_err}")

        except Exception:
            shutil.rmtree(temp_dir, ignore_errors=True)
            raise

    async def download_audio(
        self,
        url: str,
        progress_callback: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> Dict[str, Any]:
        """
        Download audio as 192k MP3 with embedded metadata & official album art.
        """
        if is_pinterest_url(url):
            url = resolve_pinterest_url(url)

        if is_reddit_url(url):
            url = resolve_reddit_url(url)

        temp_dir = Path(tempfile.mkdtemp(dir=str(self.download_dir)))

        # Specialized Spotify track downloader (metadata + YouTube Music + full ID3v2.3 & cover)
        if is_spotify_url(url):
            try:
                return await asyncio.to_thread(self._download_spotify, url, temp_dir, progress_callback)
            except Exception:
                shutil.rmtree(temp_dir, ignore_errors=True)
                raise

        # Specialized SoundCloud track downloader (high-res cover + full ID3v2.3)
        if is_soundcloud_url(url):
            try:
                return await asyncio.to_thread(self._download_soundcloud, url, temp_dir, progress_callback)
            except Exception:
                shutil.rmtree(temp_dir, ignore_errors=True)
                raise

        # Specialized TikTok direct audio extraction (bypasses ISP blocks)
        if is_tiktok_url(url):
            try:
                tt_audio = await asyncio.to_thread(self._download_tiktok_audio, url, temp_dir, progress_callback)
                if tt_audio:
                    return tt_audio
            except Exception as e:
                logger.warning(f"TikTok direct audio extraction error: {e}")

        # Specialized Reddit direct audio extraction
        if is_reddit_url(url):
            try:
                red_audio = await asyncio.to_thread(self._download_reddit_audio, url, temp_dir, progress_callback)
                if red_audio:
                    return red_audio
            except DownloaderError:
                raise
            except Exception as e:
                logger.warning(f"Reddit direct audio extraction error: {e}")
            raise DownloaderError(
                "Unable to extract audio from this Reddit post. Please ensure the post contains an active video with sound."
            )

        ydl_opts = self._get_ydl_base_opts()
        ydl_opts.update({
            "paths": {"home": temp_dir.as_posix()},
            "outtmpl": {"default": "%(id).30s.%(ext)s"},
            "format": "bestaudio/best",
            "writethumbnail": True,
            "postprocessors": [
                {
                    "key": "FFmpegExtractAudio",
                    "preferredcodec": "mp3",
                    "preferredquality": "192",
                },
                {
                    "key": "FFmpegMetadata",
                    "add_metadata": True,
                },
            ],
        })

        if progress_callback:
            def _hook(d):
                if d.get("status") == "downloading":
                    total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
                    downloaded = d.get("downloaded_bytes") or 0
                    speed = d.get("speed") or 0
                    eta = d.get("eta") or 0
                    percent = (downloaded / total * 100) if total > 0 else 0
                    progress_callback({
                        "percent": percent,
                        "downloaded": downloaded,
                        "total": total,
                        "speed": speed,
                        "eta": eta,
                    })

            ydl_opts["progress_hooks"] = [_hook]

        def _download():
            is_youtube = ("youtube.com" in url.lower() or "youtu.be" in url.lower())
            has_cookies = self._is_valid_cookie_file(getattr(config, "COOKIES_FILE", None))

            if is_youtube and has_cookies:
                attempts = [
                    {"use_cookies": True, "clients": ["tv", "web_embedded"]},
                    {"use_cookies": False, "clients": ["android_vr", "tv"]},
                    {"use_cookies": True, "clients": ["mweb", "web"]},
                    {"use_cookies": False, "clients": ["android", "ios"]},
                ]
            else:
                attempts = [{"use_cookies": True, "clients": None}]
                if has_cookies:
                    attempts.append({"use_cookies": False, "clients": None})
                if is_youtube:
                    attempts.append({"use_cookies": False, "clients": ["android_vr", "tv"]})
                    attempts.append({"use_cookies": False, "clients": ["web", "mweb"]})

            for att_idx, att in enumerate(attempts):
                cur_opts = self._get_ydl_base_opts(
                    use_cookies=att["use_cookies"],
                    youtube_clients=att["clients"],
                )
                cur_opts.update({
                    "paths": {"home": temp_dir.as_posix()},
                    "outtmpl": {"default": "%(id).30s.%(ext)s"},
                    "format": "bestaudio/best",
                    "writethumbnail": True,
                    "postprocessors": [
                        {
                            "key": "FFmpegExtractAudio",
                            "preferredcodec": "mp3",
                            "preferredquality": "192",
                        },
                        {
                            "key": "FFmpegMetadata",
                            "add_metadata": True,
                        },
                    ],
                })
                if progress_callback:
                    cur_opts["progress_hooks"] = ydl_opts.get("progress_hooks", [])

                try:
                    with yt_dlp.YoutubeDL(cur_opts) as ydl:
                        return ydl.extract_info(url, download=True)
                except Exception as e:
                    err_str = str(e).lower()
                    is_retryable = any(
                        k in err_str
                        for k in (
                            "sign in",
                            "bot",
                            "confirm you",
                            "reload",
                            "cookie",
                            "login",
                            "authentication",
                            "account authentication",
                            "429",
                            "400",
                            "403",
                            "forbidden",
                            "netscape",
                            "precondition check failed",
                            "failed to extract any player response",
                            "requested format is not available",
                            "unable to download api page",
                            "http error",
                            "unavailable",
                        )
                    )
                    if is_retryable and att_idx < len(attempts) - 1:
                        logger.warning("Audio download attempt %d failed (%s), retrying with alternative configuration...", att_idx + 1, e)
                        continue
                    raise

        try:
            info = await asyncio.to_thread(_download)
        except Exception as e:
            if is_youtube_url(url):
                clean_yt = normalize_youtube_url(url)
                try:
                    cb_audio = await asyncio.to_thread(
                        self._download_youtube_cobalt, clean_yt, temp_dir, None, True, progress_callback
                    )
                    if cb_audio:
                        return cb_audio
                except DownloaderError:
                    shutil.rmtree(temp_dir, ignore_errors=True)
                    raise
                except Exception as cb_err:
                    logger.warning(f"YouTube Cobalt audio fallback error: {cb_err}")
                try:
                    pt_audio = await asyncio.to_thread(
                        self._download_youtube_pytubefix, clean_yt, temp_dir, None, True, progress_callback
                    )
                    if pt_audio:
                        return pt_audio
                except DownloaderError:
                    shutil.rmtree(temp_dir, ignore_errors=True)
                    raise
                except Exception as pt_err:
                    logger.warning(f"YouTube pytubefix audio fallback error: {pt_err}")
            shutil.rmtree(temp_dir, ignore_errors=True)
            logger.error(f"Audio download failed: {e}")
            raise DownloaderError(f"Audio download failed: {e}")

        mp3_files = list(temp_dir.glob("*.mp3"))
        if not mp3_files:
            shutil.rmtree(temp_dir, ignore_errors=True)
            raise DownloaderError("Audio file was not generated.")

        target_file = mp3_files[0]
        filesize_mb = target_file.stat().st_size / (1024 * 1024)

        if filesize_mb > self._get_effective_upload_limit_mb():
            shutil.rmtree(temp_dir, ignore_errors=True)
            raise DownloaderError(f"Audio file is too large for Telegram ({filesize_mb:.1f} MB > {config.MAX_FILE_SIZE_MB:.0f} MB limit).")

        # Process thumbnail for Telegram audio player cover art
        thumb_file = None
        for img_ext in ("*.jpg", "*.jpeg", "*.webp", "*.png"):
            imgs = list(temp_dir.glob(img_ext))
            if imgs:
                raw_thumb = imgs[0]
                try:
                    with Image.open(raw_thumb) as img:
                        thumb_path = temp_dir / "thumb.jpg"
                        img.convert("RGB").save(thumb_path, "JPEG", quality=90)
                        thumb_file = thumb_path
                except Exception:
                    thumb_file = raw_thumb
                break

        title = (info or {}).get("title", "Audio")
        uploader = (info or {}).get("uploader") or (info or {}).get("channel", "Unknown")
        duration = (info or {}).get("duration", 0)

        return {
            "type": "audio",
            "file_path": target_file,
            "thumb_file": thumb_file,
            "dir_path": temp_dir,
            "title": title,
            "uploader": uploader,
            "duration": duration,
            "filesize_mb": filesize_mb,
        }

    async def download_getcomics_item(
        self,
        candidate_urls: List[str],
        title: str,
        referer: str = "https://getcomics.org/",
        cover_url: Optional[str] = None,
        progress_callback: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> Dict[str, Any]:
        """Download a specific selected volume/part from a GetComics multi-volume page."""
        temp_dir = Path(tempfile.mkdtemp(dir=str(self.download_dir)))
        try:
            res = await asyncio.to_thread(
                self._stream_getcomics_file,
                candidate_urls,
                temp_dir,
                title,
                referer,
                cover_url,
                progress_callback,
            )
            if res:
                return res
            raise DownloaderError("دانلود این فایل از سرورهای GetComics ناموفق بود. لطفاً از لینک مستقیم استفاده کنید.")
        except Exception:
            shutil.rmtree(temp_dir, ignore_errors=True)
            raise

    @staticmethod
    def cleanup(dir_path: Path) -> None:
        """Safely clean up temporary files."""
        try:
            if dir_path and dir_path.exists():
                shutil.rmtree(dir_path, ignore_errors=True)
        except Exception as e:
            logger.warning(f"Error cleaning up temp directory {dir_path}: {e}")
