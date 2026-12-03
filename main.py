import re
import time
from collections import defaultdict, deque
from urllib.parse import urlparse, quote

import httpx
import yt_dlp
from flask import Flask, Response, jsonify, request, send_from_directory
from werkzeug.middleware.proxy_fix import ProxyFix

app = Flask(__name__, static_folder="static")
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)  # আসল ইউজারের IP পেতে

ALLOWED_HOSTS = ("tiktok.com",)
RATE_LIMIT = 20
RATE_WINDOW = 60
_hits = defaultdict(deque)


def err(msg, code):
    return jsonify({"detail": msg}), code


def rate_ok():
    ip = request.remote_addr or "unknown"
    now = time.time()
    q = _hits[ip]
    while q and now - q[0] > RATE_WINDOW:
        q.popleft()
    if len(q) >= RATE_LIMIT:
        return False
    q.append(now)
    return True


def url_ok(url):
    host = (urlparse(url).hostname or "").lower()
    return any(host == h or host.endswith("." + h) for h in ALLOWED_HOSTS)


def extract(url):
    opts = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "format": "best[format_note!*=watermarked]/best",
    }
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=False)
        headers = dict(info.get("http_headers") or {})
        cookie = ydl.cookiejar.get_cookie_header(info["url"])
        if cookie:
            headers["Cookie"] = cookie
    return {
        "id": info.get("id"),
        "title": info.get("title") or "tiktok_video",
        "uploader": info.get("uploader"),
        "duration": info.get("duration"),
        "thumbnail": info.get("thumbnail"),
        "video_url": info["url"],
        "headers": headers,
    }


@app.get("/")
def home():
    base = request.host_url.rstrip("/")
    with open("static/index.html", encoding="utf-8") as f:
        html = f.read().replace("__BASE__", base)
    return Response(html, mimetype="text/html")


@app.get("/robots.txt")
def robots():
    base = request.host_url.rstrip("/")
    txt = f"User-agent: *\nAllow: /\nDisallow: /api/\nSitemap: {base}/sitemap.xml\n"
    return Response(txt, mimetype="text/plain")


@app.get("/sitemap.xml")
def sitemap():
    base = request.host_url.rstrip("/")
    xml = ('<?xml version="1.0" encoding="UTF-8"?>'
           '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
           f"<url><loc>{base}/</loc></url></urlset>")
    return Response(xml, mimetype="application/xml")


@app.get("/api/info")
def info():
    if not rate_ok():
        return err("অনেক বেশি রিকোয়েস্ট, একটু পরে চেষ্টা করুন", 429)
    url = request.args.get("url", "")
    if not url_ok(url):
        return err("শুধু টিকটকের লিংক দিন", 400)
    try:
        data = extract(url)
    except Exception as e:
        app.logger.error("EXTRACT_ERR: %s", e)
        return err("ভিডিও পাওয়া যায়নি। লিংক ঠিক আছে কিনা দেখুন", 400)
    data.pop("headers")
    data.pop("video_url")
    return jsonify(data)


@app.get("/api/download")
def download():
    if not rate_ok():
        return err("অনেক বেশি রিকোয়েস্ট, একটু পরে চেষ্টা করুন", 429)
    url = request.args.get("url", "")
    if not url_ok(url):
        return err("শুধু টিকটকের লিংক দিন", 400)
    try:
        data = extract(url)
    except Exception as e:
        app.logger.error("EXTRACT_ERR: %s", e)
        return err("ভিডিও পাওয়া যায়নি", 400)

    def gen():
        with httpx.Client(follow_redirects=True, timeout=60) as c:
            with c.stream("GET", data["video_url"], headers=data["headers"]) as r:
                for chunk in r.iter_bytes(64 * 1024):
                    yield chunk

    safe = re.sub(r"[^\w\-]+", "_", data["id"] or "video")
    return Response(
        gen(),
        mimetype="video/mp4",
        headers={"Content-Disposition": f'attachment; filename="tiktok_{safe}.mp4"'},
    )


if __name__ == "__main__":
    import os
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 8000)))
