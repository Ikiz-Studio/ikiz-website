"""
scraper.py - YouTube channel video & shorts extractor using yt-dlp
Tailored for @IkizStudio.
"""
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
import json
import logging
import os
import re
import requests
import yt_dlp

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)

CHANNEL_URL = os.environ.get("CHANNEL_URL", "https://www.youtube.com/@IkizStudio")


def format_views(count):
    """Format numeric view count to human-readable string (e.g., 1.2M, 45K)."""
    if count is None:
        return "0"
    try:
        count = int(count)
    except (ValueError, TypeError):
        return str(count)

    if count >= 1_000_000_000:
        return f"{count / 1_000_000_000:.1f}B"
    if count >= 1_000_000:
        return f"{count / 1_000_000:.1f}M"
    if count >= 1_000:
        return f"{count / 1_000:.1f}K"
    return str(count)


def format_duration(seconds):
    """Format duration in seconds into MM:SS or HH:MM:SS."""
    if not seconds:
        return ""
    try:
        s = int(seconds)
    except (ValueError, TypeError):
        return ""
    m, s = divmod(s, 60)
    h, m = divmod(m, 60)
    if h > 0:
        return f"{h}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


def format_iso_duration(seconds):
    """Format duration in seconds into ISO 8601 duration (e.g., PT2M45S, PT1H13M12S)."""
    try:
        total = int(seconds or 0)
    except (ValueError, TypeError):
        total = 0
    if total <= 0:
        return "PT3M0S"
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    out = "PT"
    if h > 0:
        out += f"{h}H"
    if m > 0 or (h > 0 and s > 0):
        out += f"{m}M"
    if s > 0 or (h == 0 and m == 0):
        out += f"{s}S"
    return out


def get_best_thumbnail(thumbnails, video_id):
    """Find highest resolution thumbnail or fallback to standard YouTube URL."""
    if thumbnails and isinstance(thumbnails, list):
        for thumb in reversed(thumbnails):
            url = thumb.get("url")
            if url:
                return url
    return f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg"


def detect_category(title):
    """Classify video into categories matching user UI filters."""
    t = (title or "").lower()
    if any(w in t for w in ["rhyme", "song", "bus", "monkey", "macdonald", "music", "sing", "wheels", "bed"]):
        return "rhymes"
    if any(w in t for w in ["learn", "abc", "color", "number", "shape", "alphabet", "123", "kid", "preschool"]):
        return "learning"
    return "rhymes"


def _parse_view_count_text(text: str) -> int | None:
    """Parse view counts from YouTube strings like '219 views', '1.4 thousand views', '1.2M views'."""
    if not text:
        return None
    lower = text.lower()
    matches = re.findall(
        r"(\d[\d,]*(?:\.\d+)?)\s*(thousand|million|billion|[kmb])?\s+views?\b",
        lower,
    )
    if matches:
        num_str, unit = matches[-1]
        try:
            val = float(num_str.replace(",", ""))
            mult = {
                "k": 1_000,
                "thousand": 1_000,
                "m": 1_000_000,
                "million": 1_000_000,
                "b": 1_000_000_000,
                "billion": 1_000_000_000,
            }.get(unit or "", 1)
            return int(round(val * mult))
        except (ValueError, TypeError):
            return None
    if re.search(r"\bno views?\b", lower):
        return 0
    return None


def fetch_shorts_view_counts(base_url: str) -> dict[str, int]:
    """
    Fetch view counts for Shorts from YouTube's /shorts tab ytInitialData.
    Used as fallback when yt-dlp extract_flat omits view_count on shortsLockupViewModel.
    """
    counts: dict[str, int] = {}
    try:
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
            ),
            "Accept-Language": "en-US,en;q=0.9",
        }
        resp = requests.get(
            f"{base_url}/shorts",
            headers=headers,
            cookies={"CONSENT": "YES+1"},
            timeout=15,
        )
        if resp.status_code != 200:
            return counts
        m = re.search(r"var ytInitialData = (\{.*?\});</script>", resp.text)
        if not m:
            return counts
        data = json.loads(m.group(1))

        def walk(obj):
            if isinstance(obj, dict):
                if "shortsLockupViewModel" in obj:
                    item = obj["shortsLockupViewModel"]
                    vid = (
                        item.get("onTap", {})
                        .get("innertubeCommand", {})
                        .get("reelWatchEndpoint", {})
                        .get("videoId")
                    )
                    if not vid:
                        eid = item.get("entityId", "")
                        if eid.startswith("shorts-shelf-item-"):
                            vid = eid[len("shorts-shelf-item-"):]
                    if vid:
                        sec = (item.get("overlayMetadata", {}).get("secondaryText") or {}).get("content") or ""
                        parsed = _parse_view_count_text(sec)
                        if parsed is None:
                            parsed = _parse_view_count_text(item.get("accessibilityText") or "")
                        if parsed is not None:
                            counts[vid] = parsed
                for v in obj.values():
                    walk(v)
            elif isinstance(obj, list):
                for v in obj:
                    walk(v)

        walk(data)
        logger.info("Extracted view counts for %d shorts from ytInitialData", len(counts))
    except Exception as e:
        logger.warning("Fallback shorts view count fetch failed: %s", e)
    return counts


IST_TZ = timezone(timedelta(hours=5, minutes=30))


def _normalize_iso_ist(raw_date: str | None) -> tuple[str | None, str | None]:
    """Convert ISO timestamp to +05:30 IST ISO string and a readable short date."""
    if not raw_date:
        return None, None
    try:
        clean = raw_date.strip()
        if clean.endswith("Z"):
            clean = clean[:-1] + "+00:00"
        dt = datetime.fromisoformat(clean)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=IST_TZ)
        else:
            dt = dt.astimezone(IST_TZ)
        return dt.isoformat(timespec="seconds"), dt.strftime("%b %d, %Y")
    except Exception:
        return None, None


def fetch_video_watch_metadata(video_id: str) -> dict:
    """Fetch uploadDate and full YouTube description for a single watch page."""
    meta = {"upload_date": None, "date_display": None, "description": ""}
    try:
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
            ),
            "Accept-Language": "en-US,en;q=0.9",
        }
        resp = requests.get(
            f"https://www.youtube.com/watch?v={video_id}",
            headers=headers,
            cookies={"CONSENT": "YES+1"},
            timeout=12,
        )
        if resp.status_code != 200:
            return meta
        html_text = resp.text

        m_date = (
            re.search(r'<meta itemprop="uploadDate" content="([^"]+)"', html_text)
            or re.search(r'"uploadDate":"([^"]+)"', html_text)
            or re.search(r'"publishDate":"([^"]+)"', html_text)
        )
        if m_date:
            iso_ist, readable = _normalize_iso_ist(m_date.group(1))
            meta["upload_date"] = iso_ist
            meta["date_display"] = readable

        m_desc = re.search(r'"shortDescription":"((?:[^"\\]|\\.)*)"', html_text)
        if m_desc:
            try:
                meta["description"] = json.loads(f'"{m_desc.group(1)}"').strip()
            except Exception:
                pass
    except Exception as e:
        logger.debug("Watch metadata fetch failed for %s: %s", video_id, e)
    return meta


def enrich_videos_metadata(videos: list[dict], known_by_id: dict | None = None) -> list[dict]:
    """
    Populate upload_date and description for videos using cached values first,
    fetching watch pages in parallel only for newly discovered/missing videos.
    """
    known = known_by_id or {}
    to_fetch = []
    for v in videos:
        vid = v.get("id")
        prev = known.get(vid) if vid else None
        if prev and prev.get("upload_date") and prev.get("description"):
            v["upload_date"] = prev["upload_date"]
            v["date"] = prev.get("date") or v.get("date", "Recent release")
            v["description"] = prev["description"]
        elif vid:
            to_fetch.append(v)

    if to_fetch:
        logger.info("Fetching watch metadata (uploadDate & description) for %d video(s)", len(to_fetch))
        with ThreadPoolExecutor(max_workers=6) as pool:
            futures = {pool.submit(fetch_video_watch_metadata, v["id"]): v for v in to_fetch}
            for fut in as_completed(futures):
                v = futures[fut]
                try:
                    info = fut.result()
                    if info.get("upload_date"):
                        v["upload_date"] = info["upload_date"]
                    if info.get("date_display"):
                        v["date"] = info["date_display"]
                    if info.get("description"):
                        v["description"] = info["description"]
                except Exception:
                    pass
    return videos


def fetch_channel_content(channel_url=CHANNEL_URL, known_videos_by_id: dict | None = None):
    """
    Extracts full metadata, regular videos, and shorts using yt-dlp.
    """
    ydl_opts = {
        "extract_flat": True,
        "skip_download": True,
        "quiet": True,
        "no_warnings": True,
        "ignoreerrors": True,
        "socket_timeout": 15,
    }

    base_url = channel_url.rstrip("/")

    logger.info("Extracting channel details from: %s", base_url)
    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        chan_info = ydl.extract_info(base_url, download=False) or {}
        vids_info = ydl.extract_info(f"{base_url}/videos", download=False) or {}
        shorts_info = ydl.extract_info(f"{base_url}/shorts", download=False) or {}

    avatar = None
    banner = None
    for t in chan_info.get("thumbnails", []):
        thumb_id = str(t.get("id", ""))
        thumb_url = t.get("url")
        if "avatar" in thumb_id or thumb_id == "avatar_uncropped":
            avatar = thumb_url
        elif "banner" in thumb_id or thumb_id == "banner_uncropped":
            banner = thumb_url

    if not avatar and chan_info.get("thumbnails"):
        avatar = chan_info["thumbnails"][-1].get("url")

    raw_followers = (
        chan_info.get("channel_follower_count")
        or vids_info.get("channel_follower_count")
        or shorts_info.get("channel_follower_count")
    )
    followers = None
    followers_formatted = None
    if raw_followers is not None:
        try:
            parsed_followers = int(raw_followers)
            if parsed_followers > 0:
                followers = parsed_followers
                followers_formatted = format_views(parsed_followers) + " Subscribers"
        except (ValueError, TypeError):
            followers = None
            followers_formatted = None

    channel_meta = {
        "id": chan_info.get("channel_id") or chan_info.get("id"),
        "title": chan_info.get("title") or chan_info.get("channel") or "Ikiz Studio",
        "url": chan_info.get("webpage_url") or base_url,
        "handle": "@" + base_url.split("/@")[-1] if "/@" in base_url else "@IkizStudio",
        "description": chan_info.get("description", "").strip(),
        "avatar": avatar or "https://yt3.googleusercontent.com/gF0p7hHKbQW9Ib7eDaqrIyDaqNHd4uxaNG6RCjX6enzX1MYNYyljud7XURcjH5q6-GtCJW6W=s0",
        "banner": banner,
        "followers": followers,
        "followers_formatted": followers_formatted,
    }

    # Process Regular Videos
    raw_videos = vids_info.get("entries") or []
    videos = []
    for entry in raw_videos:
        if not entry or not entry.get("id"):
            continue
        v_id = entry.get("id")
        dur = entry.get("duration")
        views = entry.get("view_count")
        title = entry.get("title", "Untitled Video")
        videos.append({
            "id": v_id,
            "type": "video",
            "title": title,
            "category": detect_category(title),
            "url": f"https://www.youtube.com/watch?v={v_id}",
            "embed_url": f"https://www.youtube.com/embed/{v_id}?autoplay=1",
            "thumbnail": get_best_thumbnail(entry.get("thumbnails"), v_id),
            "duration_seconds": dur,
            "duration": format_duration(dur) or "05:00",
            "views_raw": views or 0,
            "views": format_views(views) + " views",
            "date": "Recent release",
            "upload_date": None,
            "description": "",
        })

    enrich_videos_metadata(videos, known_by_id=known_videos_by_id)

    # Process Shorts
    raw_shorts = shorts_info.get("entries") or []
    needs_short_views = any(
        e and e.get("id") and e.get("view_count") is None for e in raw_shorts
    )
    shorts_view_map = fetch_shorts_view_counts(base_url) if needs_short_views else {}

    shorts = []
    for entry in raw_shorts:
        if not entry or not entry.get("id"):
            continue
        s_id = entry.get("id")
        dur = entry.get("duration")
        views = entry.get("view_count")
        if views is None:
            views = shorts_view_map.get(s_id)
        shorts.append({
            "id": s_id,
            "type": "short",
            "title": entry.get("title", "Untitled Short"),
            "url": f"https://www.youtube.com/shorts/{s_id}",
            "embed_url": f"https://www.youtube.com/embed/{s_id}?autoplay=1",
            "thumbnail": get_best_thumbnail(entry.get("thumbnails"), s_id),
            "duration_seconds": dur,
            "duration": format_duration(dur) or "0:30",
            "views_raw": views or 0,
            "views": format_views(views) + " views",
        })

    logger.info("Fetched %d videos and %d shorts for %s", len(videos), len(shorts), channel_meta["title"])

    return {
        "channel": channel_meta,
        "videos": videos,
        "shorts": shorts,
        "counts": {
            "videos": len(videos),
            "shorts": len(shorts),
            "total": len(videos) + len(shorts)
        }
    }
