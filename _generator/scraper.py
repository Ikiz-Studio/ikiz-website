"""
scraper.py - Direct YouTube channel video & shorts extractor (no yt-dlp, no YouTube Data API v3).
Uses YouTube's public RSS feed + ytInitialData JSON embedded in @IkizStudio/videos and /shorts.
"""
from datetime import datetime, timedelta, timezone
import json
import logging
import os
import re
import xml.etree.ElementTree as ET
import requests

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)

CHANNEL_URL = os.environ.get("CHANNEL_URL", "https://www.youtube.com/@IkizStudio").rstrip("/")
CHANNEL_ID = os.environ.get("CHANNEL_ID", "UCE0Vcx2GvRCMy3pWxZnwIrQ")
IST = timezone(timedelta(hours=5, minutes=30))

_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36",
    "Accept-Language": "en-US,en;q=0.9",
}
_COOKIES = {"CONSENT": "YES+cb.20210328-17-p0.en+FX+678"}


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
    matches = re.findall(r"(\d[\d,]*(?:\.\d+)?)\s*(thousand|million|billion|[kmb])?\s+views?\b", lower)
    if not matches:
        return None
    num_str, unit = matches[-1]
    try:
        val = float(num_str.replace(",", ""))
        mult = {"k": 1_000, "thousand": 1_000, "m": 1_000_000, "million": 1_000_000, "b": 1_000_000_000, "billion": 1_000_000_000}.get(unit or "", 1)
        return int(round(val * mult))
    except (ValueError, TypeError):
        return None


def _parse_duration_text(text: str) -> tuple[int | None, str]:
    """Parse '12:05' or '1:02:10' into (seconds, formatted)."""
    if not text:
        return None, ""
    parts = [p.strip() for p in text.strip().split(":")]
    try:
        nums = [int(p) for p in parts]
        if len(nums) == 2:
            sec = nums[0] * 60 + nums[1]
            return sec, f"{nums[0]:02d}:{nums[1]:02d}"
        if len(nums) == 3:
            sec = nums[0] * 3600 + nums[1] * 60 + nums[2]
            return sec, f"{nums[0]}:{nums[1]:02d}:{nums[2]:02d}"
    except ValueError:
        pass
    return None, text.strip()


def _text_from_runs(obj) -> str:
    if isinstance(obj, dict):
        if "simpleText" in obj:
            return str(obj["simpleText"])
        if "runs" in obj:
            return "".join(str(r.get("text", "")) for r in obj["runs"])
    return ""


def _fetch_rss_metadata(channel_id: str) -> dict[str, dict]:
    """Fetch latest 15 uploads from YouTube's official Atom RSS feed."""
    out: dict[str, dict] = {}
    try:
        resp = requests.get(f"https://www.youtube.com/feeds/videos.xml?channel_id={channel_id}", timeout=10)
        if resp.status_code != 200:
            return out
        root = ET.fromstring(resp.text)
        ns = {
            "atom": "http://www.w3.org/2005/Atom",
            "yt": "http://www.youtube.com/xml/schemas/2015",
            "media": "http://search.yahoo.com/mrss/",
        }
        for entry in root.findall("atom:entry", ns):
            vid_el = entry.find("yt:videoId", ns)
            if vid_el is None or not vid_el.text:
                continue
            vid = vid_el.text.strip()
            pub_el = entry.find("atom:published", ns)
            pub_iso = ""
            date_str = ""
            if pub_el is not None and pub_el.text:
                try:
                    dt = datetime.fromisoformat(pub_el.text.replace("Z", "+00:00")).astimezone(IST)
                    pub_iso = dt.isoformat()
                    date_str = dt.strftime("%b %d, %Y")
                except ValueError:
                    pub_iso = pub_el.text
            desc = ""
            group = entry.find("media:group", ns)
            views_raw = None
            if group is not None:
                desc_el = group.find("media:description", ns)
                if desc_el is not None and desc_el.text:
                    desc = desc_el.text.strip()
                comm = group.find("media:community", ns)
                if comm is not None:
                    stats = comm.find("media:statistics", ns)
                    if stats is not None and stats.attrib.get("views"):
                        try:
                            views_raw = int(stats.attrib["views"])
                        except ValueError:
                            pass
            out[vid] = {
                "title": (entry.findtext("atom:title", default="", namespaces=ns) or "").strip(),
                "upload_date": pub_iso,
                "date": date_str,
                "description": desc,
                "views_raw": views_raw,
            }
    except Exception as exc:
        logger.warning("RSS fetch warning: %s", exc)
    return out


def _extract_yt_initial_data(html_text: str) -> dict | None:
    """Extract ytInitialData JSON object reliably using raw_decode."""
    m = re.search(r"(?:var\s+ytInitialData|window\[['\"]ytInitialData['\"]\])\s*=\s*", html_text)
    if not m:
        return None
    try:
        obj, _ = json.JSONDecoder().raw_decode(html_text, m.end())
        return obj if isinstance(obj, dict) else None
    except Exception:
        return None


def _fetch_tab_items(tab_url: str) -> tuple[list[dict], str | None]:
    """Fetch ytInitialData grid items and raw HTML from a YouTube channel tab."""
    for _ in range(2):
        resp = requests.get(tab_url, headers=_HEADERS, cookies=_COOKIES, timeout=12)
        if resp.status_code != 200:
            continue
        data = _extract_yt_initial_data(resp.text)
        if not data:
            continue
        tabs = data.get("contents", {}).get("twoColumnBrowseResultsRenderer", {}).get("tabs", [])
        for t in tabs:
            tr = t.get("tabRenderer") or {}
            if tr.get("selected"):
                grid = tr.get("content", {}).get("richGridRenderer", {})
                items = [c for c in grid.get("contents", []) if "richItemRenderer" in c]
                if items:
                    return items, resp.text
        return [], resp.text
    return [], None


def _extract_subscriber_count(html_text: str | None) -> tuple[int | None, str | None]:
    if not html_text:
        return None, None
    m = re.search(r"([0-9.,]+[KMB]?)\s+subscribers", html_text, re.I)
    if not m:
        return None, None
    raw = m.group(1).strip()
    num = None
    try:
        num = int(raw.replace(",", ""))
    except ValueError:
        pass
    return num, f"{raw} Subscribers"


def _parse_video_item(item: dict) -> tuple[str | None, str, str, str]:
    """Extract (video_id, title, duration_text, views_text) from videoRenderer or lockupViewModel."""
    content = item.get("richItemRenderer", {}).get("content", {})
    vr = content.get("videoRenderer") or {}
    if vr:
        return (
            vr.get("videoId"),
            _text_from_runs(vr.get("title")),
            _text_from_runs(vr.get("lengthText")),
            _text_from_runs(vr.get("viewCountText")),
        )

    lvm = content.get("lockupViewModel") or {}
    if not lvm:
        return None, "", "", ""

    vid = lvm.get("contentId")
    lmd = lvm.get("metadata", {}).get("lockupMetadataViewModel", {})
    title = (lmd.get("title") or {}).get("content", "")

    dur_text = ""
    for ov in lvm.get("contentImage", {}).get("thumbnailViewModel", {}).get("overlays", []):
        badges = ov.get("thumbnailBottomOverlayViewModel", {}).get("badges", [])
        if badges:
            dur_text = (badges[0].get("thumbnailBadgeViewModel") or {}).get("text", "")
            if dur_text:
                break

    views_text = ""
    rows = lmd.get("metadata", {}).get("contentMetadataViewModel", {}).get("metadataRows", [])
    for row in rows:
        for part in row.get("metadataParts", []):
            label = part.get("accessibilityLabel") or (part.get("text") or {}).get("content", "")
            if label and "view" in label.lower():
                views_text = label
                break
        if views_text:
            break

    return vid, title, dur_text, views_text


def fetch_channel_content(channel_url=CHANNEL_URL, known_videos_by_id: dict | None = None):
    """Extract channel videos, shorts, and subscriber count directly from YouTube (no yt-dlp)."""
    base_url = (channel_url or CHANNEL_URL).rstrip("/")
    known = known_videos_by_id or {}
    rss_map = _fetch_rss_metadata(CHANNEL_ID)

    video_items, videos_html = _fetch_tab_items(f"{base_url}/videos")
    short_items, shorts_html = _fetch_tab_items(f"{base_url}/shorts")
    sub_num, sub_fmt = _extract_subscriber_count(videos_html or shorts_html)

    videos: list[dict] = []
    for item in video_items:
        vid, title, dur_text, views_text = _parse_video_item(item)
        if not vid:
            continue
        title = title or (rss_map.get(vid) or {}).get("title") or "Untitled Video"
        dur_sec, dur_fmt = _parse_duration_text(dur_text)
        views_raw = _parse_view_count_text(views_text) or (rss_map.get(vid) or {}).get("views_raw")
        views_fmt = f"{format_views(views_raw)} views" if views_raw is not None else (views_text or "")

        rss_info = rss_map.get(vid) or {}
        prev_info = known.get(vid) or {}
        videos.append({
            "id": vid,
            "type": "video",
            "title": title,
            "category": detect_category(title),
            "url": f"https://www.youtube.com/watch?v={vid}",
            "embed_url": f"https://www.youtube.com/embed/{vid}?autoplay=1",
            "thumbnail": f"https://i.ytimg.com/vi_webp/{vid}/sddefault.webp",
            "duration_seconds": dur_sec if dur_sec is not None else prev_info.get("duration_seconds"),
            "duration": dur_fmt or prev_info.get("duration") or "",
            "views_raw": views_raw if views_raw is not None else prev_info.get("views_raw"),
            "views": views_fmt,
            "date": rss_info.get("date") or prev_info.get("date") or "",
            "upload_date": rss_info.get("upload_date") or prev_info.get("upload_date") or "",
            "description": rss_info.get("description") or prev_info.get("description") or "",
        })

    shorts: list[dict] = []
    for item in short_items:
        content = item.get("richItemRenderer", {}).get("content", {})
        slm = content.get("shortsLockupViewModel") or {}
        vr = content.get("videoRenderer") or {}

        sid = None
        title = ""
        views_text = ""
        if slm:
            sid = (
                slm.get("onTap", {})
                .get("innertubeCommand", {})
                .get("reelWatchEndpoint", {})
                .get("videoId")
            )
            title = (slm.get("overlayMetadata", {}).get("primaryText", {}) or {}).get("content", "")
            views_text = (slm.get("overlayMetadata", {}).get("secondaryText", {}) or {}).get("content", "") or slm.get("accessibilityText", "")
        elif vr:
            sid = vr.get("videoId")
            title = _text_from_runs(vr.get("title"))
            views_text = _text_from_runs(vr.get("viewCountText"))

        if not sid:
            continue
        views_raw = _parse_view_count_text(views_text) or (rss_map.get(sid) or {}).get("views_raw")
        views_fmt = f"{format_views(views_raw)} views" if views_raw is not None else ""
        rss_info = rss_map.get(sid) or {}
        shorts.append({
            "id": sid,
            "type": "short",
            "title": title or rss_info.get("title") or "iKiz Short",
            "url": f"https://www.youtube.com/shorts/{sid}",
            "embed_url": f"https://www.youtube.com/embed/{sid}?autoplay=1",
            "thumbnail": f"https://i.ytimg.com/vi_webp/{sid}/sddefault.webp",
            "duration_seconds": None,
            "duration": "0:30",
            "views_raw": views_raw,
            "views": views_fmt,
            "upload_date": rss_info.get("upload_date") or "",
        })

    # RSS fallback: if YouTube changes HTML tab layout, still capture any new RSS uploads
    seen_video_ids = {v["id"] for v in videos}
    seen_short_ids = {s["id"] for s in shorts}
    for rid, rinfo in rss_map.items():
        if rid in seen_video_ids or rid in seen_short_ids:
            continue
        rtitle = rinfo.get("title") or "iKiz Studio"
        rdesc = rinfo.get("description") or ""
        rviews = rinfo.get("views_raw")
        rviews_fmt = f"{format_views(rviews)} views" if rviews is not None else ""
        if "#short" in rtitle.lower() or "#short" in rdesc.lower():
            shorts.append({
                "id": rid,
                "type": "short",
                "title": rtitle,
                "url": f"https://www.youtube.com/shorts/{rid}",
                "embed_url": f"https://www.youtube.com/embed/{rid}?autoplay=1",
                "thumbnail": f"https://i.ytimg.com/vi_webp/{rid}/sddefault.webp",
                "duration_seconds": None,
                "duration": "0:30",
                "views_raw": rviews,
                "views": rviews_fmt,
                "upload_date": rinfo.get("upload_date") or "",
            })
        else:
            prev_info = known.get(rid) or {}
            videos.append({
                "id": rid,
                "type": "video",
                "title": rtitle,
                "category": detect_category(rtitle),
                "url": f"https://www.youtube.com/watch?v={rid}",
                "embed_url": f"https://www.youtube.com/embed/{rid}?autoplay=1",
                "thumbnail": f"https://i.ytimg.com/vi_webp/{rid}/sddefault.webp",
                "duration_seconds": prev_info.get("duration_seconds"),
                "duration": prev_info.get("duration") or "",
                "views_raw": rviews if rviews is not None else prev_info.get("views_raw"),
                "views": rviews_fmt or prev_info.get("views") or "",
                "date": rinfo.get("date") or prev_info.get("date") or "",
                "upload_date": rinfo.get("upload_date") or prev_info.get("upload_date") or "",
                "description": rdesc or prev_info.get("description") or "",
            })

    channel = {
        "id": CHANNEL_ID,
        "title": "Ikiz Studio",
        "url": base_url,
        "handle": "@IkizStudio",
        "followers": sub_num,
        "followers_formatted": sub_fmt,
    }
    return {
        "channel": channel,
        "videos": videos,
        "shorts": shorts,
        "from_videos_tab": bool(video_items),
        "from_shorts_tab": bool(short_items),
        "counts": {"videos": len(videos), "shorts": len(shorts), "total": len(videos) + len(shorts)},
    }
