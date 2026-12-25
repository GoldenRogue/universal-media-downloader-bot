<div align="center">

# ⚡ Universal Media Downloader Bot

**A high-performance, modular Telegram bot for downloading videos, photos, carousels, and MP3 audio in full original quality from 1,000+ platforms — with single-part uploads up to 2 GB.**

[![Release](https://img.shields.io/badge/Release-v3.0.0-blue.svg?style=for-the-badge)](CHANGELOG.md)
[![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB.svg?style=for-the-badge&logo=python&logoColor=white)](https://www.python.org/)
[![License](https://img.shields.io/badge/License-MIT-green.svg?style=for-the-badge)](LICENSE)
[![Telegram Bot API](https://img.shields.io/badge/Telegram_Bot_API-21.0%2B-2CA5E0.svg?style=for-the-badge&logo=telegram&logoColor=white)](https://github.com/python-telegram-bot/python-telegram-bot)
[![MTProto Hybrid](https://img.shields.io/badge/MTProto_Hybrid-Up_to_2GB-orange.svg?style=for-the-badge)](CHANGELOG.md)
[![Docker](https://img.shields.io/badge/Docker-Ready-2496ED.svg?style=for-the-badge&logo=docker&logoColor=white)](docker-compose.yml)

<p align="center">
  <a href="#-key-features">Key Features</a> •
  <a href="#-supported-platforms">Supported Platforms</a> •
  <a href="#-architecture">Architecture</a> •
  <a href="#-quick-start">Quick Start</a> •
  <a href="#-configuration">Configuration</a> •
  <a href="#-commands">Commands</a> •
  <a href="#-deployment">Deployment</a> •
  <a href="#-license">License</a>
</p>

</div>

---

## 🌟 Overview

**Universal Media Downloader** is a fast, resilient Telegram bot built for lossless media downloads across **YouTube, Instagram, TikTok, Pinterest, Reddit**, and 1,000+ web platforms.

With its **MTProto Hybrid Uploader (Telethon)**, any file larger than 48 MB is automatically uploaded as a **single part up to 2,000 MB (2 GB)** without needing a separate Docker container or Local Bot API daemon — making it ideal for lightweight Python hosts like **Altare.gg** and **Render**.

---

## ✨ Key Features

| Feature | Description |
|---|---|
| ⚡ **MTProto Hybrid 2 GB Uploads** | Automatically switches to Telethon (`MemorySession`, zero disk lock) for files > 48 MB to deliver single-part uploads up to **2,000 MB**. |
| 🔄 **True Concurrent Downloads** | Powered by `concurrent_updates(True)` and an async semaphore (`MAX_CONCURRENT_DOWNLOADS`), allowing multiple downloads simultaneously while commands (`/ping`, `/stop`) stay instant. |
| 🎬 **YouTube Quality Selector** | Interactive inline menu (`480p` / `720p` / `1080p` / `MP3`) with sender-lock protection in group chats and automatic Cobalt / `pytubefix` fallbacks. |
| 📸 **Grouped Photo Carousels** | Downloads multi-image posts from **Instagram** and **TikTok (`/photo/`)** as a single grouped Telegram album with collapsible `<blockquote expandable>` captions. |
| 👤 **HD Profile Downloader** | Download full-resolution profile avatars from Instagram, TikTok, GitHub, Telegram, YouTube, Pinterest, Reddit, and Threads via `/pfp`, profile link, or `@handle`. |
| 🎵 **Instant MP3 Extraction** | Extract 192 kbps MP3 audio with embedded cover art via `/mp3 <url>` or the inline button under videos. |
| ✂️ **Lossless Auto-Splitting Fallback** | If MTProto/Local API is not configured, oversized videos are automatically split via FFmpeg stream-copy (`-c copy`) without re-encoding. |
| 🛡️ **Anti-Spam & RAM Protection** | Per-user request cooldown (`USER_COOLDOWN_SECONDS`), periodic session cleanup, and live inline cancel buttons. |
| 🇮🇷 **Full Persian UI** | Clean, localized Persian interface for menus, live progress bars, captions, and `/stats` dashboards. |

---

## 🌐 Supported Platforms

| Platform | Supported Formats | Engine / Extractor | Highlights |
|---|---|---|---|
| **YouTube** | Videos, Shorts, Audio | `yt-dlp` + `Cobalt` + `pytubefix` | Quality picker (`480p` / `720p` / `1080p` / `MP3`), single-part up to 2 GB |
| **Instagram** | Reels, Posts, Multi-item Carousels | `SaveInsta` + `Cobalt` + `instaloader` + `gallery-dl` | Cookie-less extraction, grouped album delivery, collapsible captions |
| **TikTok** | Videos, Photo Slideshows (`/photo/`), Audio | `TikWM` + `yt-dlp` | Watermark-free HD videos & grouped photo carousels |
| **Reddit** | Videos with Audio, Photos, Galleries | Native API + `RapidSave` + `vxReddit` + `yt-dlp` | Automatic DASH audio + video merge |
| **Pinterest** | Video Pins, Image Pins | `pinterest-downloader` + `yt-dlp` | Direct HD MP4 and original image extraction |
| **TeraBox / DiskWala** | Shared Videos & Files | Multi-tier Resolvers | Direct streaming with optional `NDUS` / API key support |
| **1,000+ Others** | Vimeo, Twitch, SoundCloud, GitHub Repos, etc. | `yt-dlp` + Direct Extractors | Confirmation prompt for non-core platforms |

---

## 🏗️ Architecture

```mermaid
flowchart TD
    A["📩 Incoming URL / Command"] --> B["⚡ Concurrent Update Dispatcher"]
    B --> C{"Platform Router"}

    C -->|"YouTube"| D["🎬 Quality Picker -> yt-dlp / Cobalt / pytubefix"]
    C -->|"Instagram"| E["📸 SaveInsta / Cobalt / Instaloader"]
    C -->|"TikTok"| F["🎵 TikWM (HD Video & Photo Carousels)"]
    C -->|"Reddit / Pinterest / 1,000+ Sites"| G["🌐 Specialized Extractors & yt-dlp"]

    D & E & F & G --> H{"File Size > 48 MB?"}

    H -->|"Yes + MTProto Enabled"| I["🚀 Telethon MTProto Single-Part Upload (up to 2 GB)"]
    H -->|"Yes + Cloud Only"| J["✂️ FFmpeg Stream-Copy Auto-Split (< 50 MB)"]
    H -->|"No"| K["☁️ Standard Telegram Bot API Upload"]

    I & J & K --> L["✨ Delivered with Collapsible Caption & Action Buttons"]
```

---

## ⚡ Quick Start

### Prerequisites
* **Python 3.10+** (tested up to Python 3.13)
* **FFmpeg** (or `imageio-ffmpeg` from `requirements.txt`)
* A Telegram Bot Token from [@BotFather](https://t.me/BotFather)
* *(Recommended)* `TELEGRAM_API_ID` and `TELEGRAM_API_HASH` from [my.telegram.org](https://my.telegram.org) to unlock **2 GB single-part uploads**

### 1. Clone & Install

```bash
git clone https://github.com/GoldenRogue/universal-media-downloader-bot.git
cd universal-media-downloader-bot

python3 -m venv venv
source venv/bin/activate

pip install --no-cache-dir -r requirements.txt
```

### 2. Configure Environment

```bash
cp .env.example .env
nano .env
```

Minimum recommended `.env`:
```env
TELEGRAM_BOT_TOKEN=123456789:ABCDefGhIJKlmNoPQRsTUVwxyZ
TELEGRAM_API_ID=12345678
TELEGRAM_API_HASH=0123456789abcdef0123456789abcdef
MAX_CONCURRENT_DOWNLOADS=2
```

### 3. Run the Bot

```bash
python -u bot.py
```

---

## ⚙️ Configuration Reference

| Variable | Default | Description |
|---|---|---|
| `TELEGRAM_BOT_TOKEN` | *Required* | Bot token from [@BotFather](https://t.me/BotFather) |
| `TELEGRAM_API_ID` | *Recommended* | Telegram App `api_id` (enables 2 GB single-part MTProto uploads) |
| `TELEGRAM_API_HASH` | *Recommended* | Telegram App `api_hash` (enables 2 GB single-part MTProto uploads) |
| `MAX_CONCURRENT_DOWNLOADS` | `1` | Max simultaneous downloads (set `2` on Altare.gg or 2–4 GB RAM hosts) |
| `USER_COOLDOWN_SECONDS` | `12` | Anti-spam cooldown between requests per non-admin user |
| `ADMIN_USERNAME` | `Everydaydreamer` | Bot administrator Telegram username |
| `ADMIN_ID` | *Empty* | Comma-separated Telegram user IDs with admin access |
| `AUTO_SPLIT_OVERSIZED_VIDEOS` | `true` | Auto-split oversized videos when MTProto/Local API is unavailable |
| `ENABLE_VIDEO_COMPRESSION` | `false` | Optional FFmpeg compression to fit upload limits |
| `COMPRESS_ABOVE_MB` | `0` | Smart CRF compression threshold in MB (`0` = disabled) |
| `COBALT_API_URL` | *Empty* | Comma-separated custom Cobalt API instances for YouTube fallback |
| `LOCAL_BOT_API_URL` | *Empty* | Optional self-hosted `telegram-bot-api` URL (e.g. `http://127.0.0.1:8081`) |
| `FORCE_SUB_CHANNEL` | *Empty* | Optional channel username for forced subscription (empty = disabled) |
| `ALLOWED_TELEGRAM_USER_IDS` | *Empty* | Optional comma-separated whitelist for private bots |

---

## 🤖 Commands

### User Commands

| Command | Shortcut | Description |
|---|---|---|
| `/start` | — | Main menu and quick-start guide |
| `/pfp <url or user>` | `/profile`, `/avatar` | Download HD profile picture / avatar |
| `/mp3 <url>` | `/audio` | Extract 192 kbps MP3 audio with cover art |
| `/stop` | `/cancel` | Cancel active downloads and clear sessions |
| `/ping` | — | Check latency, uptime, and active download slots |
| `/server` | `/api` | Check active upload engine (MTProto 2 GB / Local API / Cloud 50 MB) |
| `/stats` | `/analytics` | View bot download statistics |
| `/help` | — | Display usage instructions |
| `/about` | — | View bot version and engine info |
| `/admin` | `/contact` | Contact bot administrator |

### Admin Commands

| Command | Shortcut | Description |
|---|---|---|
| `/stats` | `/analytics` | Full admin analytics dashboard (users, platforms, formats) |
| `/cookies` | `/cookie` | Inspect or update `cookies.txt` (or send file directly in chat) |
| `/clean` | `/clearcache` | Purge temporary download files |
| `/broadcast <msg>` | — | Send announcement to all registered users |
| `/changelog` | — | View latest release notes |

---

## 🚀 Deployment

### Option 1: Altare.gg (Recommended)

1. Connect your GitHub repository in **Altare Console** (Runtime: **Python 3.13**).
2. In **Deployments → Settings → Build and start commands**:
   * **Install command:**
     ```bash
     mkdir -p .tmp && TMPDIR=$PWD/.tmp pip install --no-cache-dir -r requirements.txt && rm -rf .tmp ~/.cache/pip /tmp/*
     ```
   * **Build command:** *(leave empty)*
   * **Start command:**
     ```bash
     python -u bot.py
     ```
3. Add Environment Variables: `TELEGRAM_BOT_TOKEN`, `TELEGRAM_API_ID`, `TELEGRAM_API_HASH`, `MAX_CONCURRENT_DOWNLOADS=2`.
4. Deploy and verify with `/server` and `/ping`.

### Option 2: Docker / Docker Compose

```bash
docker compose up -d
docker compose logs -f
```

### Option 3: Render

Uses the included `render.yaml` blueprint with `--no-cache-dir` and the built-in health check server on `$PORT`.

---

## 📂 Project Structure

```
universal-media-downloader-bot/
├── bot.py                  # Main Telegram bot, concurrent handlers & MTProto hybrid uploader
├── downloader.py           # Multi-platform media & carousel download engine
├── config.py               # Environment configuration, cookie manager & upload limits
├── analytics.py            # SQLite telemetry & Persian stats dashboards
├── local_api_manager.py    # Optional Local Telegram Bot API lifecycle manager
├── test_downloader.py      # Unit test suite
├── requirements.txt        # Python dependencies (including Telethon)
├── Dockerfile              # Optimized low-disk container image
├── docker-compose.yml      # Multi-container Docker stack
├── render.yaml             # Render deployment blueprint
├── .env.example            # Environment variables template
├── CHANGELOG.md            # Version history
└── README.md               # Documentation
```

---

## 📄 License

Distributed under the **MIT License**. See [`LICENSE`](LICENSE) for more information.