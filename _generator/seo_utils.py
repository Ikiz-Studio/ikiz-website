"""
seo_utils.py - SEO metadata, slug routing, VideoObject JSON-LD & sitemap helpers for iKiz Studio.
No external AI API required; combines video_seo.json overrides with live SQLite/YouTube metadata.
"""
import json
import os
import re
from scraper import format_iso_duration

BASE_DIR = os.path.dirname(__file__)
SEO_OVERRIDES_PATH = os.path.join(BASE_DIR, "data", "video_seo.json")
SITE_URL = os.environ.get("SITE_URL", "https://ikiz.in").rstrip("/")

_overrides_cache = {"mtime": 0.0, "data": {}}


_INTRO_OUTRO_PATTERNS = [
    r"^\s*(?:t\s+is\s+fun|ikiz\s+(?:is\s+)?fun)[.!,\s]*$",
    r"^\s*(?:hello|hi|hey)\s+(?:kids|friends|everyone|little ones)[!.,\s]*",
    r"\b(?:welcome to ikiz studio|ikiz studio)\b",
    r"\b(?:if you loved our videos|please share it with all your friends|like,?\s*share,?\s*(?:and|&)\s*subscribe|don'?t forget to (?:subscribe|press the bell)|subscribe to our channel|press the bell icon|hit the bell icon|never miss a new video|thanks for watching|thank you for watching|see you in the next video|see you next time|bye-bye)\b",
]


def _is_intro_or_outro(text: str) -> bool:
    low = text.lower().strip()
    return any(re.search(pat, low, re.I) for pat in _INTRO_OUTRO_PATTERNS)


def clean_transcript_to_lyrics(raw_lines: list[str]) -> str:
    """Clean raw YouTube transcript segments: strip [tags], intro/outro chatter, and format stanzas."""
    filtered_segs: list[str] = []
    for seg in raw_lines or []:
        text = re.sub(r"\[[^\]]*\]", " ", str(seg))  # strip [Music], [Applause], [ __ ], etc.
        text = re.sub(r"\((?:music|singing|applause|laughter|cheering|kids)[^)]*\)", " ", text, flags=re.I)
        text = re.sub(r"\s+", " ", text).strip()
        if text:
            filtered_segs.append(text)

    # Trim spoken intro / outro segments from start and end
    while filtered_segs and _is_intro_or_outro(filtered_segs[0]):
        filtered_segs.pop(0)
    while filtered_segs and _is_intro_or_outro(filtered_segs[-1]):
        filtered_segs.pop()

    cleaned_words: list[str] = []
    for text in filtered_segs:
        for w in text.split(" "):
            cleaned_words.append(w)

    if not cleaned_words:
        return ""

    joined = " ".join(cleaned_words)
    # Split into lines at punctuation or every ~8 words
    raw_clauses = re.split(r"(?<=[.!?])\s+", joined)
    lines: list[str] = []
    for clause in raw_clauses:
        words = clause.split()
        while len(words) > 9:
            lines.append(" ".join(words[:8]))
            words = words[8:]
        if words:
            line = " ".join(words)
            lines.append(line[0].upper() + line[1:] if line else line)

    # Group into 4-line stanzas
    stanzas = ["\n".join(lines[i : i + 4]) for i in range(0, len(lines), 4)]
    return "\n\n".join(stanzas).strip()


def extract_lyrics_from_description(description: str) -> str:
    """Extract a 'Lyrics:' block if present in a YouTube video description."""
    if not description:
        return ""
    m = re.search(
        r"(?:^|\n)\s*[^\w\n]*\**\s*(?:sing[- ]?along\s+)?lyrics\s*[:\-]\s*\**\s*\n+(.*?)(?:\n\s*(?:#|\*|❤️|👍|subscribe|like,|follow|watch more)|\Z)",
        description,
        re.I | re.S,
    )
    return m.group(1).strip() if m else ""


def load_video_seo_overrides() -> dict:
    """Load custom lyrics, parent notes, and SEO metadata from data/video_seo.json."""
    try:
        if not os.path.exists(SEO_OVERRIDES_PATH):
            return {}
        mtime = os.path.getmtime(SEO_OVERRIDES_PATH)
        if mtime != _overrides_cache["mtime"]:
            with open(SEO_OVERRIDES_PATH, "r", encoding="utf-8") as f:
                _overrides_cache["data"] = json.load(f)
            _overrides_cache["mtime"] = mtime
        return _overrides_cache["data"]
    except Exception:
        return {}


def slugify_title(title: str) -> str:
    """Convert video title into a clean ASCII kebab-case URL slug."""
    # Take primary title segment before '|' if reasonably descriptive
    primary = (title or "").split("|")[0].strip()
    if len(primary) < 6:
        primary = title or "ikiz-video"
    ascii_only = primary.encode("ascii", "ignore").decode("ascii").lower()
    clean = re.sub(r"[^a-z0-9]+", "-", ascii_only).strip("-")
    if not clean:
        clean = "ikiz-studio-video"
    if len(clean) > 64:
        clean = clean[:64].rsplit("-", 1)[0] or clean[:64]
    return clean


def truncate_text(text: str, limit: int) -> str:
    """Truncate text cleanly at a word boundary within limit characters."""
    text = re.sub(r"\s+", " ", (text or "").strip())
    if len(text) <= limit:
        return text
    cut = text[: max(10, limit - 1)].rsplit(" ", 1)[0]
    return (cut or text[: limit - 1]).rstrip(" ,.;:-|") + "…"


def clean_description_text(raw_desc: str) -> list[str]:
    """Convert YouTube watch description into clean readable paragraphs for web display."""
    if not raw_desc:
        return []
    # Remove simple markdown bold asterisks YouTube creators paste
    cleaned = raw_desc.replace("**", "")
    # Stop before any Lyrics section (and anything after it)
    cleaned = re.split(
        r"(?:^|\n)\s*[^\w\n]*\**\s*(?:sing[- ]?along\s+)?lyrics\s*[:\-]",
        cleaned,
        maxsplit=1,
        flags=re.I,
    )[0]
    paragraphs = []
    for block in cleaned.split("\n\n"):
        lines = [ln.strip() for ln in block.splitlines() if ln.strip()]
        if not lines:
            continue
        joined = " ".join(lines)
        # Skip pure hashtag blocks at the bottom
        words = joined.split()
        if words and all(w.startswith("#") for w in words):
            continue
        paragraphs.append(joined)
    return paragraphs[:6]


def enrich_videos_for_web(videos: list[dict], site_url: str = SITE_URL) -> list[dict]:
    """Attach canonical slugs, SEO titles/descriptions, Parent Notes, and JSON-LD schema to each video."""
    overrides = load_video_seo_overrides()
    used_slugs: set[str] = set()
    enriched: list[dict] = []

    for v in videos or []:
        if not isinstance(v, dict) or not v.get("id"):
            continue
        item = dict(v)
        vid = item["id"]
        ov = overrides.get(vid, {})

        base_slug = ov.get("slug") or slugify_title(item.get("title", ""))
        slug = base_slug
        if slug in used_slugs:
            slug = f"{base_slug}-{vid.lower()}"
        used_slugs.add(slug)

        raw_title = item.get("title", "Kids Rhyme")
        short_title = re.sub(r"\s+", " ", raw_title.split("|")[0]).strip()
        short_title_ascii = re.sub(r"[^\x20-\x7E]+", "", short_title).strip() or short_title

        seo_title = ov.get("seo_title") or truncate_text(
            f"{short_title_ascii} – Rhyme & Lyrics | iKiz Studio", 60
        )

        desc_paragraphs = clean_description_text(item.get("description", ""))
        fallback_desc_src = (
            ov.get("parent_note")
            or (desc_paragraphs[0] if desc_paragraphs else "")
            or f"Watch {short_title_ascii} with Bobo & Zia! Safe, colorful 3D nursery rhymes and kids learning fun by iKiz Studio."
        )
        meta_description = ov.get("meta_description") or truncate_text(fallback_desc_src, 155)

        parent_note = ov.get("parent_note") or (
            f"Watch {short_title_ascii} with Bobo & Zia on iKiz Studio! Created for toddlers and preschoolers, "
            "this episode encourages joyful sing-along play, early language building, and family-friendly screen time."
        )

        age_group = ov.get("age_group") or ("Ages 1–6" if item.get("category") == "learning" else "Ages 1–5")
        skills = ov.get("skills") or (
            ["Early Learning", "Vocabulary", "Visual Memory"]
            if item.get("category") == "learning"
            else ["Rhythm & Rhyme", "Listening Skills", "Creative Play"]
        )
        bilingual_phrases = ov.get("bilingual_phrases") or []
        lyrics = (ov.get("lyrics") or "").strip()

        iso_duration = format_iso_duration(item.get("duration_seconds"))
        upload_date = item.get("upload_date") or "2026-11-01T12:00:00+05:30"
        page_path = f"/videos/{slug}/"
        page_url = f"{site_url}{page_path}"

        video_schema = {
            "@context": "https://schema.org",
            "@type": "VideoObject",
            "name": raw_title,
            "description": meta_description,
            "thumbnailUrl": [item.get("thumbnail") or f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg"],
            "uploadDate": upload_date,
            "duration": iso_duration,
            "contentUrl": item.get("url") or f"https://www.youtube.com/watch?v={vid}",
            "embedUrl": f"https://www.youtube.com/embed/{vid}",
            "isFamilyFriendly": True,
            "publisher": {
                "@type": "Organization",
                "name": "iKiz Studio",
                "url": site_url,
                "logo": {
                    "@type": "ImageObject",
                    "url": f"{site_url}/static/images/logo.png",
                },
            },
        }

        breadcrumb_schema = {
            "@context": "https://schema.org",
            "@type": "BreadcrumbList",
            "itemListElement": [
                {"@type": "ListItem", "position": 1, "name": "Home", "item": f"{site_url}/"},
                {"@type": "ListItem", "position": 2, "name": "Videos", "item": f"{site_url}/videos/"},
                {"@type": "ListItem", "position": 3, "name": short_title_ascii, "item": page_url},
            ],
        }

        item.update({
            "slug": slug,
            "page_path": page_path,
            "page_url": page_url,
            "short_title": short_title,
            "seo_title": seo_title,
            "meta_description": meta_description,
            "parent_note": parent_note,
            "age_group": age_group,
            "skills": skills,
            "bilingual_phrases": bilingual_phrases,
            "lyrics": lyrics,
            "description_paragraphs": desc_paragraphs,
            "iso_duration": iso_duration,
            "upload_date": upload_date,
            "video_schema_json": json.dumps(video_schema, ensure_ascii=False),
            "breadcrumb_schema_json": json.dumps(breadcrumb_schema, ensure_ascii=False),
        })
        enriched.append(item)

    return enriched


def find_video_by_slug(enriched_videos: list[dict], slug_or_id: str) -> tuple[dict | None, bool]:
    """Find a video by exact canonical slug or fallback video ID. Returns (video, is_canonical)."""
    target = (slug_or_id or "").strip()
    for v in enriched_videos:
        if v.get("slug") == target:
            return v, True
    for v in enriched_videos:
        vid = v.get("id", "")
        if target == vid or target.endswith(f"-{vid}"):
            return v, False
    return None, False
