"""
build_static.py - Secret-free static site generator for ikiz.in (GitHub Pages + GitHub Actions).
Usage:
  python _generator/build_static.py          # Build static HTML/JSON/XML from cache.json
  python _generator/build_static.py --sync   # Sync @IkizStudio via yt-dlp first, then build
"""
import argparse
from datetime import datetime, timezone
import json
import os
import sys
from xml.sax.saxutils import escape as xml_escape

from flask import Flask, render_template
from PIL import Image

GEN_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(GEN_DIR)
CACHE_PATH = os.path.join(GEN_DIR, "cache.json")

sys.path.insert(0, GEN_DIR)
from scraper import CHANNEL_URL, fetch_channel_content  # noqa: E402
from seo_utils import SITE_URL, enrich_videos_for_web  # noqa: E402

app = Flask(__name__, template_folder=os.path.join(GEN_DIR, "templates"))


def compress_site_images(max_kb: int = 100) -> None:
    """
    Automatically convert new JPG/PNG assets to WebP and losslessly/visually-losslessly
    optimize images in static/images without inflating already-compressed files.
    """
    img_root = os.path.join(ROOT_DIR, "static", "images")
    if not os.path.isdir(img_root):
        return

    icon_names = {"favicon.png", "favicon-16x16.png", "favicon-32x32.png", "apple-touch-icon.png", "logo.png"}
    converted = 0
    optimized = 0

    for root, _, files in os.walk(img_root):
        for fname in files:
            path = os.path.join(root, fname)
            lower = fname.lower()
            ext = os.path.splitext(lower)[1]

            if ext in (".jpg", ".jpeg", ".png") and lower not in icon_names:
                webp_path = os.path.splitext(path)[0] + ".webp"
                with Image.open(path) as im:
                    mode = "RGBA" if im.mode in ("RGBA", "LA", "P") else "RGB"
                    im = im.convert(mode)
                    im.save(webp_path, format="WEBP", quality=90, method=6)
                os.remove(path)
                converted += 1
            elif ext == ".png" and lower in icon_names:
                orig_size = os.path.getsize(path)
                if orig_size > max_kb * 1024:
                    tmp_path = path + ".tmp.png"
                    with Image.open(path) as im:
                        im = im.convert("RGBA")
                        q = im.quantize(colors=256, method=Image.Quantize.FASTOCTREE)
                        q.save(tmp_path, format="PNG", optimize=True)
                    if os.path.getsize(tmp_path) < orig_size:
                        os.replace(tmp_path, path)
                        optimized += 1
                    else:
                        os.remove(tmp_path)
            elif ext == ".webp":
                orig_size = os.path.getsize(path)
                if orig_size > max_kb * 1024:
                    tmp_path = path + ".tmp.webp"
                    with Image.open(path) as im:
                        mode = "RGBA" if im.mode in ("RGBA", "LA", "P") else "RGB"
                        im = im.convert(mode)
                        im.save(tmp_path, format="WEBP", quality=88, method=6)
                    if os.path.getsize(tmp_path) < orig_size:
                        os.replace(tmp_path, path)
                        optimized += 1
                    else:
                        os.remove(tmp_path)

    if converted or optimized:
        print(f"Image compression: {converted} converted to WebP, {optimized} optimized.")


def load_cache() -> dict:
    with open(CACHE_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def sync_cache_from_youtube(cache_data: dict) -> dict:
    """Try refreshing cache.json from YouTube; keep existing cache if scrape fails."""
    known = {v.get("id"): v for v in (cache_data.get("videos") or []) if v.get("id")}
    try:
        fresh = fetch_channel_content(CHANNEL_URL, known_videos_by_id=known)
        if fresh and (fresh.get("videos") or fresh.get("shorts")):
            updated = {
                "channel": fresh.get("channel") or cache_data.get("channel") or {},
                "videos": fresh.get("videos") or cache_data.get("videos") or [],
                "shorts": fresh.get("shorts") or cache_data.get("shorts") or [],
                "counts": fresh.get("counts") or cache_data.get("counts") or {},
                "last_updated": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            }
            with open(CACHE_PATH, "w", encoding="utf-8") as f:
                json.dump(updated, f, indent=2, ensure_ascii=False)
            print(f"Synced YouTube cache: {len(updated['videos'])} videos, {len(updated['shorts'])} shorts")
            return updated
    except Exception as exc:
        print(f"YouTube sync skipped (using existing cache.json): {exc}")
    return cache_data


def slim_videos_for_json(enriched_videos: list[dict]) -> list[dict]:
    drop_keys = ("video_schema_json", "breadcrumb_schema_json", "description_paragraphs", "description")
    return [{k: val for k, val in v.items() if k not in drop_keys} for v in enriched_videos]


def write_text(rel_path: str, content: str) -> None:
    target = os.path.join(ROOT_DIR, rel_path)
    os.makedirs(os.path.dirname(target), exist_ok=True)
    with open(target, "w", encoding="utf-8") as f:
        f.write(content)


def build_sitemap(enriched_videos: list[dict]) -> str:
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    urls = [
        {"loc": f"{SITE_URL}/", "lastmod": today, "changefreq": "daily", "priority": "1.0"},
        {"loc": f"{SITE_URL}/videos", "lastmod": today, "changefreq": "daily", "priority": "0.9"},
        {"loc": f"{SITE_URL}/contact", "lastmod": today, "changefreq": "monthly", "priority": "0.7"},
        {"loc": f"{SITE_URL}/kids-safety", "lastmod": today, "changefreq": "monthly", "priority": "0.7"},
        {"loc": f"{SITE_URL}/privacy", "lastmod": today, "changefreq": "monthly", "priority": "0.5"},
        {"loc": f"{SITE_URL}/terms", "lastmod": today, "changefreq": "monthly", "priority": "0.5"},
    ]
    for v in enriched_videos:
        urls.append({
            "loc": v["page_url"],
            "lastmod": v.get("upload_date_iso") or today,
            "changefreq": "weekly",
            "priority": "0.85",
            "thumbnail": v.get("thumbnail") or "",
            "title": v.get("title") or "",
            "description": v.get("seo_description") or v.get("title") or "",
            "embed_url": v.get("embed_url") or "",
        })

    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"',
        '        xmlns:video="http://www.google.com/schemas/sitemap-video/1.1">',
    ]
    for u in urls:
        lines.append("  <url>")
        lines.append(f"    <loc>{xml_escape(u['loc'])}</loc>")
        lines.append(f"    <lastmod>{xml_escape(u['lastmod'])}</lastmod>")
        lines.append(f"    <changefreq>{u['changefreq']}</changefreq>")
        lines.append(f"    <priority>{u['priority']}</priority>")
        if u.get("thumbnail") and u.get("embed_url"):
            lines.append("    <video:video>")
            lines.append(f"      <video:thumbnail_loc>{xml_escape(u['thumbnail'])}</video:thumbnail_loc>")
            lines.append(f"      <video:title>{xml_escape(u['title'])}</video:title>")
            lines.append(f"      <video:description>{xml_escape(u['description'][:2000])}</video:description>")
            lines.append(f"      <video:player_loc>{xml_escape(u['embed_url'])}</video:player_loc>")
            lines.append("    </video:video>")
        lines.append("  </url>")
    lines.append("</urlset>")
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--sync", action="store_true", help="Refresh cache.json from YouTube before rendering")
    args = parser.parse_args()

    cache_data = load_cache()
    if args.sync:
        cache_data = sync_cache_from_youtube(cache_data)

    channel = cache_data.get("channel") or {}
    enriched = enrich_videos_for_web(cache_data.get("videos") or [])
    slim_videos = slim_videos_for_json(enriched)
    shorts = cache_data.get("shorts") or []
    counts = cache_data.get("counts") or {
        "videos": len(enriched),
        "shorts": len(shorts),
        "total": len(enriched) + len(shorts),
    }
    payload = {
        "channel": channel,
        "videos": slim_videos,
        "shorts": shorts,
        "counts": counts,
        "is_updating": False,
    }
    initial_data = json.dumps(payload)

    org_id = f"{SITE_URL}/#organization"
    website_id = f"{SITE_URL}/#website"
    home_schema = {
        "@context": "https://schema.org",
        "@graph": [
            {
                "@type": "Organization",
                "@id": org_id,
                "name": "iKiz Studio",
                "url": f"{SITE_URL}/",
                "logo": {
                    "@type": "ImageObject",
                    "url": f"{SITE_URL}/static/images/logo.webp",
                },
                "email": "teamikizstudio@gmail.com",
                "sameAs": [CHANNEL_URL],
            },
            {
                "@type": "WebSite",
                "@id": website_id,
                "url": f"{SITE_URL}/",
                "name": "iKiz Studio",
                "description": "3D animated nursery rhymes, Hindi-English poems, phonics songs, and kids learning videos with Bobo & Zia.",
                "publisher": {"@id": org_id},
            },
            {
                "@type": "WebPage",
                "@id": f"{SITE_URL}/#webpage",
                "url": f"{SITE_URL}/",
                "name": "iKiz Studio | 3D Nursery Rhymes, Lyrics & Kids Learning Hub",
                "isPartOf": {"@id": website_id},
                "about": {"@id": org_id},
                "inLanguage": "en",
            },
            {
                "@type": "ItemList",
                "name": "Latest iKiz Studio Videos",
                "itemListElement": [
                    {
                        "@type": "ListItem",
                        "position": idx + 1,
                        "url": v["page_url"],
                        "name": v.get("title") or "",
                    }
                    for idx, v in enumerate(enriched[:12])
                ],
            },
        ],
    }
    home_schema_json = json.dumps(home_schema, ensure_ascii=False)

    videos_list_schema = {
        "@context": "https://schema.org",
        "@graph": [
            {
                "@type": "CollectionPage",
                "url": f"{SITE_URL}/videos",
                "name": "Kids Nursery Rhymes, Lyrics & Learning Videos | iKiz Studio",
                "isPartOf": {"@id": website_id},
                "inLanguage": "en",
            },
            {
                "@type": "BreadcrumbList",
                "itemListElement": [
                    {"@type": "ListItem", "position": 1, "name": "Home", "item": f"{SITE_URL}/"},
                    {"@type": "ListItem", "position": 2, "name": "Videos", "item": f"{SITE_URL}/videos"},
                ],
            },
            {
                "@type": "ItemList",
                "name": "All iKiz Studio Nursery Rhymes & Learning Videos",
                "numberOfItems": len(enriched),
                "itemListElement": [
                    {
                        "@type": "ListItem",
                        "position": idx + 1,
                        "url": v["page_url"],
                        "name": v.get("title") or "",
                    }
                    for idx, v in enumerate(enriched)
                ],
            },
        ],
    }
    videos_list_schema_json = json.dumps(videos_list_schema, ensure_ascii=False)

    with app.app_context():
        for modal, out_rel in [
            (None, "index.html"),
            ("contact", os.path.join("contact", "index.html")),
            ("privacy", os.path.join("privacy", "index.html")),
            ("terms", os.path.join("terms", "index.html")),
            ("kids-safety", os.path.join("kids-safety", "index.html")),
        ]:
            html_out = render_template(
                "index.html",
                initial_modal=modal,
                channel=channel,
                videos=slim_videos,
                shorts=shorts,
                counts=counts,
                initial_data=initial_data,
                site_url=SITE_URL,
                google_site_verification="",
                home_schema_json=home_schema_json,
            )
            write_text(out_rel, html_out)

        videos_list_html = render_template(
            "videos_list.html",
            videos=enriched,
            site_url=SITE_URL,
            google_site_verification="",
            videos_list_schema_json=videos_list_schema_json,
        )
        write_text(os.path.join("videos", "index.html"), videos_list_html)

        for v in enriched:
            page_path = v.get("page_path", "").strip("/")
            if not page_path:
                continue
            related = [item for item in enriched if item.get("id") != v.get("id")][:6]
            detail_html = render_template(
                "video_detail.html",
                video=v,
                related_videos=related,
                site_url=SITE_URL,
                google_site_verification="",
                home_schema_json=home_schema_json,
            )
            write_text(os.path.join(page_path.replace("/", os.sep), "index.html"), detail_html)

    write_text(os.path.join("data", "channel.json"), json.dumps(payload))
    write_text(
        "robots.txt",
        f"User-agent: *\nAllow: /\nDisallow: /api/\n\nSitemap: {SITE_URL}/sitemap.xml\n",
    )
    write_text("sitemap.xml", build_sitemap(enriched))
    compress_site_images()
    print(f"Built static site: {len(enriched)} video pages, {len(shorts)} shorts.")


if __name__ == "__main__":
    main()
