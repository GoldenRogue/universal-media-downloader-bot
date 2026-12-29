FROM python:3.12-slim

# Keep Camoufox browser cache in a shared path accessible to root and non-root container users
ENV XDG_CACHE_HOME=/opt/cache

# Install FFmpeg, curl, xvfb (for Camoufox virtual display), and wireproxy
RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg \
    curl \
    ca-certificates \
    xvfb \
    && curl -L https://github.com/octeep/wireproxy/releases/latest/download/wireproxy_linux_amd64.tar.gz -o /tmp/wireproxy.tar.gz \
    && tar -xzf /tmp/wireproxy.tar.gz -C /usr/local/bin wireproxy \
    && chmod +x /usr/local/bin/wireproxy \
    && rm -rf /tmp/wireproxy.tar.gz /var/lib/apt/lists/*

WORKDIR /app

# Install Python dependencies + Firefox/Camoufox runtime libs & browser binary
COPY requirements.txt .
RUN pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir -r requirements.txt && \
    python -m playwright install-deps firefox && \
    mkdir -p /opt/cache && \
    python -m camoufox fetch && \
    chmod -R a+rX /opt/cache && \
    rm -rf /root/.cache/pip /var/lib/apt/lists/* /tmp/*

# Copy project files
COPY . .

# Ensure clean downloads directory exists
RUN mkdir -p downloads && chmod -R a+rwX downloads

# Startup script: launch wireproxy if WARP_PRIVATE_KEY is set, then run bot unbuffered
CMD sh -c 'if [ -n "$WARP_PRIVATE_KEY" ]; then \
  printf "[Interface]\nPrivateKey = %s\nAddress = 172.16.0.2/32\nDNS = 1.1.1.1\n\n[Peer]\nPublicKey = bmXOC+F1FxEMF9dyiK2H5/1SUtzH0JuVo51h2wPfgyo=\nEndpoint = 162.159.192.1:2408\nAllowedIPs = 0.0.0.0/0\n\n[Socks5]\nBindAddress = 127.0.0.1:40000\n" "$WARP_PRIVATE_KEY" > /tmp/wireproxy.conf && \
  wireproxy -c /tmp/wireproxy.conf & \
  sleep 2; \
fi; \
python -u bot.py'
