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
import re
import shutil
import sys
import urllib.request
from xml.sax.saxutils import escape as xml_escape

import requests

from flask import Flask, render_template

GEN_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(GEN_DIR)
CACHE_PATH = os.path.join(GEN_DIR, "cache.json")

sys.path.insert(0, GEN_DIR)
from compress_images import compress_directory  # noqa: E402
from scraper import CHANNEL_URL, fetch_channel_content  # noqa: E402
from seo_utils import (  # noqa: E402
    SEO_OVERRIDES_PATH,
    SITE_URL,
    clean_transcript_to_lyrics,
    enrich_videos_for_web,
    extract_lyrics_from_description,
)

app = Flask(__name__, template_folder=os.path.join(GEN_DIR, "templates"))

GALLERY_ITEMS = [
    {"slug": "grocery-shopping-adventure", "src": "/static/images/gallery/bobo-zia-supermarket.webp", "title": "Grocery Shopping Adventure", "desc": "Bobo pushes a shopping cart stocked with bananas, cereal, and juice while Zia excitedly points out colorful cereal boxes in the supermarket aisle."},
    {"slug": "bowling-alley-strike", "src": "/static/images/gallery/bobo-zia-bowling.webp", "title": "Bowling Alley Strike!", "desc": "Zia cheers with both hands in the air as a colorful bowling ball knocks down every pin for a big strike while Bobo smiles holding his bowling ball."},
    {"slug": "fire-station-visit", "src": "/static/images/gallery/bobo-zia-firestation.webp", "title": "Fire Station Visit", "desc": "Wearing bright yellow firefighter helmets, Bobo and Zia wave happily in front of a shiny red Engine Co. 1 fire truck alongside a friendly firefighter."},
    {"slug": "airplane-sky-adventure", "src": "/static/images/gallery/bobo-zia-airplane.webp", "title": "Airplane Sky Adventure", "desc": "Buckled in with cozy neck pillows, Bobo and Zia look out the airplane window in wonder at the fluffy clouds and green fields far below."},
    {"slug": "nighttime-stargazing", "src": "/static/images/gallery/bobo-zia-stargazing.webp", "title": "Nighttime Stargazing", "desc": "Sitting on a cozy plaid picnic blanket under a glowing full moon and starry night sky, Bobo points to the constellations while Zia peeks through a telescope."},
    {"slug": "3d-movie-night", "src": "/static/images/gallery/bobo-zia-movienight.webp", "title": "3D Movie Night", "desc": "Wearing retro 3D glasses on the living room couch, Bobo and Zia share a giant striped bucket of popcorn during a fun family movie night."},
    {"slug": "toy-shop-fun", "src": "/static/images/gallery/bobo-zia-toyshop.webp", "title": "Toy Shop Fun", "desc": "Inside a colorful toy store filled with teddy bears, trains, and building sets, Bobo and Zia proudly hold up a Space Builder rocket box and an Animal Park playset."},
    {"slug": "sweet-treats-bakery", "src": "/static/images/gallery/bobo-zia-bakery.webp", "title": "Sweet Treats Bakery", "desc": "At Sweet Treats Bakery, Bobo and Zia admire rows of frosted donuts, cupcakes, croissants, and fruit tarts behind the glass display case."},
    {"slug": "hot-air-balloon-meadow", "src": "/static/images/gallery/bobo-zia-balloons.webp", "title": "Hot Air Balloon Meadow", "desc": "Standing in a sunny flower-filled meadow, Bobo points up at giant rainbow hot air balloons floating across the blue sky with Zia."},
    {"slug": "scenic-train-ride", "src": "/static/images/gallery/bobo-zia-train.webp", "title": "Scenic Train Ride", "desc": "Kneeling on their train seats with backpacks, Bobo and Zia wave out the window at a passing passenger train winding beside a mountain river."},
    {"slug": "doctor-checkup-playtime", "src": "/static/images/gallery/bobo-zia-doctor.webp", "title": "Doctor Checkup Playtime", "desc": "Playing doctor in the living room, Bobo checks a teddy bear's heartbeat with a stethoscope while Zia puts a bandage on their toy puppy's paw."},
    {"slug": "cardboard-puppet-show", "src": "/static/images/gallery/bobo-zia-puppetshow.webp", "title": "Cardboard Puppet Show", "desc": "Behind a handmade cardboard theater with red curtains, Bobo and Zia put on a lively puppet show with a green dragon and a pink bunny puppet."},
    {"slug": "baking-soda-volcano-experiment", "src": "/static/images/gallery/bobo-zia-volcano.webp", "title": "Baking Soda Volcano Experiment", "desc": "Wearing safety goggles in their playroom lab, Bobo and Zia watch in amazement as their tabletop volcano erupts with fizzy orange foam."},
    {"slug": "backyard-bubble-fun", "src": "/static/images/gallery/bobo-zia-bubbles.webp", "title": "Backyard Bubble Fun", "desc": "Running across the sunny green backyard lawn, Bobo chases giant shimmering soap bubbles as Zia waves a rainbow bubble wand."},
    {"slug": "birthday-party-fun", "src": "/static/images/gallery/bobo-zia-birthday.webp", "title": "Birthday Party Fun with Bobo & Zia", "desc": "Bobo and Zia throw an unforgettable birthday bash surrounded by colorful balloons, party hats, twinkling fairy lights, confetti, and a rainbow birthday cake."},
    {"slug": "building-blocks-creative-play", "src": "/static/images/gallery/bobo-zia-blocks.webp", "title": "Building Blocks & Creative Play", "desc": "In their sunny playroom, Bobo and Zia team up to build towering castles out of bright blocks while discovering shapes, colors, and teamwork."},
    {"slug": "zoo-safari-adventure", "src": "/static/images/gallery/bobo-zia-zoo.webp", "title": "Zoo Safari Adventure", "desc": "Bobo snaps a happy selfie with Zia as tall spotted giraffes peek over the fence and friendly elephants wave their trunks along the safari trail."},
    {"slug": "water-park-splash-fun", "src": "/static/images/gallery/bobo-zia-waterpark.webp", "title": "Water Park Splash Fun", "desc": "Bobo and Zia race down giant twisting water slides, splash through crystal-clear pools, and giggle beneath playful tipping water buckets."},
]


def load_cache() -> dict:
    with open(CACHE_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def fetch_youtube_subscribers(channel_url: str) -> tuple[int | None, str | None]:
    """Fallback HTML scrape for subscriber count when yt-dlp returns None."""
    try:
        resp = requests.get(
            channel_url,
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36",
                "Accept-Language": "en-US,en;q=0.9",
            },
            cookies={"CONSENT": "YES+cb.20210328-17-p0.en+FX+678"},
            timeout=10,
        )
        m = re.search(r"([0-9.,]+[KMB]?)\s+subscribers", resp.text, re.I)
        if m:
            raw = m.group(1).strip()
            formatted = f"{raw} Subscribers"
            num = None
            try:
                num = int(raw.replace(",", ""))
            except ValueError:
                pass
            return num, formatted
    except Exception:
        pass
    return None, None


def _merge_by_id(fresh_items: list[dict], prev_items: list[dict]) -> list[dict]:
    """Merge fresh YouTube items with previous cache by id, preserving non-empty fields."""
    prev_by_id = {p.get("id"): p for p in (prev_items or []) if p.get("id")}
    merged: list[dict] = []
    seen: set[str] = set()
    for item in fresh_items or []:
        item_id = item.get("id")
        if item_id and item_id not in seen:
            seen.add(item_id)
            combined = dict(prev_by_id.get(item_id) or {})
            for k, val in item.items():
                if val not in (None, "", []):
                    combined[k] = val
            merged.append(combined)
    for item in prev_items or []:
        item_id = item.get("id")
        if item_id and item_id not in seen:
            seen.add(item_id)
            merged.append(item)
    return merged


def _refresh_from_authoritative(fresh_items: list[dict], prev_items: list[dict]) -> list[dict]:
    """Use fresh_items as the authoritative live list (so deleted items are removed), preserving non-empty cached fields."""
    prev_by_id = {p.get("id"): p for p in (prev_items or []) if p.get("id")}
    refreshed: list[dict] = []
    seen: set[str] = set()
    for item in fresh_items or []:
        item_id = item.get("id")
        if item_id and item_id not in seen:
            seen.add(item_id)
            combined = dict(prev_by_id.get(item_id) or {})
            for k, val in item.items():
                if val not in (None, "", []):
                    combined[k] = val
            refreshed.append(combined)
    return refreshed


def auto_populate_lyrics(videos: list[dict], target_ids: set[str] | None = None) -> None:
    """Automatically generate & save cleaned Sing-Along Lyrics ONLY for newly added videos."""
    if target_ids is not None and not target_ids:
        return
    try:
        with open(SEO_OVERRIDES_PATH, "r", encoding="utf-8") as f:
            overrides = json.load(f)
    except Exception:
        overrides = {}

    changed = False
    for v in videos:
        vid = v.get("id")
        if not vid:
            continue
        if target_ids is not None and vid not in target_ids:
            continue
        existing = overrides.get(vid) or {}
        if (existing.get("lyrics") or "").strip():
            continue

        # 1. Check YouTube description for an explicit Lyrics: section (never IP-blocked)
        lyrics = extract_lyrics_from_description(v.get("description") or "")

        # 2. Fallback to YouTube transcript API + automatic cleaning (uses Webshare rotating residential proxy if configured)
        if not lyrics:
            try:
                from youtube_transcript_api import YouTubeTranscriptApi
                proxy_user = os.environ.get("WEBSHARE_PROXY_USERNAME", "").strip()
                proxy_pass = os.environ.get("WEBSHARE_PROXY_PASSWORD", "").strip()
                if proxy_user and proxy_pass:
                    from youtube_transcript_api.proxies import WebshareProxyConfig
                    ytt_api = YouTubeTranscriptApi(
                        proxy_config=WebshareProxyConfig(
                            proxy_username=proxy_user,
                            proxy_password=proxy_pass,
                        )
                    )
                else:
                    ytt_api = YouTubeTranscriptApi()
                fetched = ytt_api.fetch(vid, languages=["en", "hi", "en-US", "en-IN"])
                segments = [seg.text for seg in fetched]
                lyrics = clean_transcript_to_lyrics(segments)
            except Exception:
                lyrics = ""

        if lyrics:
            entry = dict(existing)
            entry["lyrics"] = lyrics
            overrides[vid] = entry
            changed = True
            print(f"Auto-generated lyrics for {vid}")

    if changed:
        with open(SEO_OVERRIDES_PATH, "w", encoding="utf-8") as f:
            json.dump(overrides, f, indent=2, ensure_ascii=False)


def sync_cache_from_youtube(cache_data: dict) -> dict:
    """Try refreshing cache.json from YouTube; preserve existing items if scrape is partial."""
    prev_videos = cache_data.get("videos") or []
    prev_shorts = cache_data.get("shorts") or []
    known = {v.get("id"): v for v in prev_videos if v.get("id")}
    prev_channel = cache_data.get("channel") or {}
    try:
        fresh = fetch_channel_content(CHANNEL_URL, known_videos_by_id=known)
        if fresh and (fresh.get("videos") or fresh.get("shorts")):
            ch = dict(prev_channel)
            for k, val in (fresh.get("channel") or {}).items():
                if val not in (None, ""):
                    ch[k] = val
            if not (fresh.get("channel") or {}).get("followers_formatted"):
                num, fmt = fetch_youtube_subscribers(CHANNEL_URL)
                if fmt:
                    ch["followers"] = num
                    ch["followers_formatted"] = fmt

            if fresh.get("from_videos_tab"):
                videos = _refresh_from_authoritative(fresh.get("videos") or [], prev_videos)
            else:
                videos = _merge_by_id(fresh.get("videos") or [], prev_videos)
            # Keep videos strictly ordered newest-first by upload_date (preserving order when None)
            videos.sort(key=lambda v: str(v.get("upload_date") or ""), reverse=True)

            if fresh.get("from_shorts_tab"):
                shorts = _refresh_from_authoritative(fresh.get("shorts") or [], prev_shorts)
            else:
                shorts = _merge_by_id(fresh.get("shorts") or [], prev_shorts)
            # Keep shorts ordered newest-first by upload_date when available
            shorts.sort(key=lambda s: (1 if s.get("upload_date") else 0, str(s.get("upload_date") or "")), reverse=True)
            updated = {
                "channel": ch,
                "videos": videos,
                "shorts": shorts,
                "counts": {
                    "videos": len(videos),
                    "shorts": len(shorts),
                    "total": len(videos) + len(shorts),
                },
                "last_updated": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            }
            with open(CACHE_PATH, "w", encoding="utf-8") as f:
                json.dump(updated, f, indent=2, ensure_ascii=False)
            print(f"Synced YouTube cache: {len(updated['videos'])} videos, {len(updated['shorts'])} shorts, subs={ch.get('followers_formatted')}")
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
        {"loc": f"{SITE_URL}/about", "lastmod": today, "changefreq": "monthly", "priority": "0.8"},
        {"loc": f"{SITE_URL}/videos", "lastmod": today, "changefreq": "daily", "priority": "0.9"},
        {"loc": f"{SITE_URL}/shorts", "lastmod": today, "changefreq": "daily", "priority": "0.9"},
        {"loc": f"{SITE_URL}/gallery", "lastmod": today, "changefreq": "weekly", "priority": "0.8"},
    ] + [{"loc": f"{SITE_URL}/gallery/{g['slug']}", "lastmod": today, "changefreq": "monthly", "priority": "0.7"} for g in GALLERY_ITEMS] + [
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


def pick_webp_thumbnail(yt_id: str) -> str:
    """Pick crispest YouTube WebP thumbnail <= 100 KB (sddefault 640x480, else hqdefault 480x360)."""
    for variant in ("sddefault.webp", "hqdefault.webp"):
        url = f"https://i.ytimg.com/vi_webp/{yt_id}/{variant}"
        try:
            req = urllib.request.Request(url, method="HEAD")
            with urllib.request.urlopen(req, timeout=4) as resp:
                size = int(resp.headers.get("Content-Length", 0))
                if size <= 100 * 1024:
                    return url
        except Exception:
            continue
    return f"https://i.ytimg.com/vi_webp/{yt_id}/hqdefault.webp"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--sync", action="store_true", help="Refresh cache.json from YouTube before rendering")
    args = parser.parse_args()

    compressed = compress_directory(os.path.join(ROOT_DIR, "static", "images"))
    for item in compressed:
        print("Auto-compressed:", item)

    cache_data = load_cache()
    if args.sync:
        prev_video_ids = {v.get("id") for v in (cache_data.get("videos") or []) if v.get("id")}
        cache_data = sync_cache_from_youtube(cache_data)
        new_video_ids = {
            v.get("id")
            for v in (cache_data.get("videos") or [])
            if v.get("id") and v.get("id") not in prev_video_ids
        }
        auto_populate_lyrics(cache_data.get("videos") or [], target_ids=new_video_ids)

    channel = cache_data.get("channel") or {}
    raw_videos = cache_data.get("videos") or []
    for v in raw_videos:
        vid = v.get("id")
        if vid:
            v["thumbnail"] = pick_webp_thumbnail(vid)

    enriched = enrich_videos_for_web(raw_videos)
    slim_videos = slim_videos_for_json(enriched)
    shorts = cache_data.get("shorts") or []
    for s in shorts:
        sid = s.get("id")
        if sid:
            s["thumbnail"] = pick_webp_thumbnail(sid)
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

        for kind, slug, title, desc in [
            ("privacy", "privacy", "Privacy Policy", "How iKiz Studio protects the privacy of children, parents, and families."),
            ("terms", "terms", "Terms of Service", "Terms and conditions for using the iKiz Studio website and media."),
            ("kids-safety", "kids-safety", "Kids Safety Standards", "Our 100% kid-safe promise and healthy screen time tips for parents."),
        ]:
            legal_html = render_template(
                "legal_page.html",
                page_kind=kind,
                page_slug=slug,
                page_title=title,
                page_description=desc,
                site_url=SITE_URL,
            )
            write_text(f"{slug}.html", legal_html)

        contact_html = render_template(
            "contact.html",
            site_url=SITE_URL,
        )
        write_text("contact.html", contact_html)

        about_html = render_template(
            "about.html",
            site_url=SITE_URL,
        )
        write_text("about.html", about_html)

        gallery_html = render_template(
            "gallery.html",
            gallery_items=GALLERY_ITEMS,
            site_url=SITE_URL,
        )
        write_text("gallery.html", gallery_html)
        write_text("gallary.html", gallery_html)

        for idx, g_item in enumerate(GALLERY_ITEMS):
            prev_item = GALLERY_ITEMS[(idx - 1) % len(GALLERY_ITEMS)]
            next_item = GALLERY_ITEMS[(idx + 1) % len(GALLERY_ITEMS)]
            related_items = [it for it in GALLERY_ITEMS if it["slug"] != g_item["slug"]][:6]
            g_detail_html = render_template(
                "gallery_detail.html",
                item=g_item,
                prev_item=prev_item,
                next_item=next_item,
                related_items=related_items,
                site_url=SITE_URL,
            )
            write_text(os.path.join("gallery", f"{g_item['slug']}.html"), g_detail_html)

        shorts_list_html = render_template(
            "shorts_list.html",
            shorts=shorts,
            site_url=SITE_URL,
        )
        write_text("shorts.html", shorts_list_html)

        for legacy_dir in ("about", "shorts", "contact", "privacy", "terms", "kids-safety", "videos", "gallary", "post"):
            legacy_path = os.path.join(ROOT_DIR, legacy_dir)
            if os.path.isdir(legacy_path):
                shutil.rmtree(legacy_path)

        # Clean up any legacy subdirectories or stale files inside gallery/
        gallery_root = os.path.join(ROOT_DIR, "gallery")
        if os.path.isdir(gallery_root):
            active_gallery_slugs = {g["slug"] for g in GALLERY_ITEMS}
            for entry in os.listdir(gallery_root):
                entry_path = os.path.join(gallery_root, entry)
                if os.path.isdir(entry_path):
                    shutil.rmtree(entry_path)
                elif entry.endswith(".html") and entry[:-5] not in active_gallery_slugs:
                    os.remove(entry_path)

        videos_list_html = render_template(
            "videos_list.html",
            videos=enriched,
            site_url=SITE_URL,
            google_site_verification="",
            videos_list_schema_json=videos_list_schema_json,
        )
        write_text("videos.html", videos_list_html)

        active_slugs: set[str] = set()
        for v in enriched:
            page_path = v.get("page_path", "").strip("/")
            if not page_path:
                continue
            active_slugs.add(v["slug"])
            related = [item for item in enriched if item.get("id") != v.get("id")][:6]
            detail_html = render_template(
                "video_detail.html",
                video=v,
                related_videos=related,
                site_url=SITE_URL,
                google_site_verification="",
                home_schema_json=home_schema_json,
            )
            write_text(f"{page_path.replace('/', os.sep)}.html", detail_html)

        # Delete stale video pages if a video was removed from YouTube
        video_root = os.path.join(ROOT_DIR, "video")
        if os.path.isdir(video_root):
            for entry in os.listdir(video_root):
                entry_path = os.path.join(video_root, entry)
                if os.path.isdir(entry_path):
                    shutil.rmtree(entry_path)
                elif entry.endswith(".html") and entry[:-5] not in active_slugs:
                    os.remove(entry_path)
                    print(f"Removed deleted video page: video/{entry}")

    write_text(os.path.join("data", "channel.json"), json.dumps(payload))
    write_text(
        "robots.txt",
        f"User-agent: *\nAllow: /\nDisallow: /api/\n\nSitemap: {SITE_URL}/sitemap.xml\n",
    )
    write_text("sitemap.xml", build_sitemap(enriched))
    print(f"Built static site: {len(enriched)} video pages, {len(shorts)} shorts.")


if __name__ == "__main__":
    main()
