"""
compress_images.py - Automatic high-quality image compression targeting <= 100 KB.
Preserves visual quality by trying lossless/high-quality WebP first, then binary-searching
the highest quality (and gentle dimension scaling only if needed) to stay under 100 KB.
"""
import io
import os
from PIL import Image

MAX_BYTES = 100 * 1024  # 100 KB


def _encode_webp(im: Image.Image, quality: int, lossless: bool = False) -> bytes:
    buf = io.BytesIO()
    im.save(buf, format="WEBP", quality=quality, lossless=lossless, method=6)
    return buf.getvalue()


def _compress_webp_bytes(im: Image.Image, max_bytes: int = MAX_BYTES) -> bytes:
    # 1. Try lossless WebP first
    lossless_data = _encode_webp(im, quality=100, lossless=True)
    if len(lossless_data) <= max_bytes:
        return lossless_data

    # 2. Try high-quality lossy WebP (95 -> 75) at full dimensions, then gentle downscale if needed
    working = im.copy()
    for _ in range(5):
        lo, hi = 75, 95
        best = None
        while lo <= hi:
            mid = (lo + hi) // 2
            candidate = _encode_webp(working, quality=mid, lossless=False)
            if len(candidate) <= max_bytes:
                best = candidate
                lo = mid + 1
            else:
                hi = mid - 1
        if best is not None:
            return best

        w, h = working.size
        if max(w, h) <= 480:
            break
        working = working.resize((int(w * 0.88), int(h * 0.88)), Image.Resampling.LANCZOS)

    # Final fallback within size budget
    for q in range(74, 40, -5):
        candidate = _encode_webp(working, quality=q, lossless=False)
        if len(candidate) <= max_bytes:
            return candidate
    return candidate


def compress_directory(images_dir: str, max_bytes: int = MAX_BYTES) -> list[str]:
    """Compress any image in images_dir larger than max_bytes. Returns list of updated paths."""
    updated = []
    if not os.path.isdir(images_dir):
        return updated

    for root, _, files in os.walk(images_dir):
        for fname in sorted(files):
            path = os.path.join(root, fname)
            ext = os.path.splitext(fname)[1].lower()
            if ext not in (".webp", ".png", ".jpg", ".jpeg"):
                continue

            orig_size = os.path.getsize(path)
            if orig_size <= max_bytes:
                continue

            with Image.open(path) as im:
                mode = "RGBA" if im.mode in ("RGBA", "LA", "P") else "RGB"
                im = im.convert(mode)

                if ext == ".webp":
                    data = _compress_webp_bytes(im, max_bytes=max_bytes)
                    if len(data) < orig_size:
                        with open(path, "wb") as f:
                            f.write(data)
                        updated.append(f"{fname}: {orig_size/1024:.1f}KB -> {len(data)/1024:.1f}KB")
                elif ext == ".png":
                    working = im.copy()
                    for _ in range(4):
                        q = working.quantize(colors=256, method=Image.Quantize.FASTOCTREE)
                        buf = io.BytesIO()
                        q.save(buf, format="PNG", optimize=True)
                        data = buf.getvalue()
                        if len(data) <= max_bytes:
                            break
                        w, h = working.size
                        working = working.resize((int(w * 0.85), int(h * 0.85)), Image.Resampling.LANCZOS)
                    if len(data) < orig_size:
                        with open(path, "wb") as f:
                            f.write(data)
                        updated.append(f"{fname}: {orig_size/1024:.1f}KB -> {len(data)/1024:.1f}KB")
                else:
                    # Convert oversized JPG/JPEG to WebP <= 100KB
                    webp_path = os.path.splitext(path)[0] + ".webp"
                    data = _compress_webp_bytes(im, max_bytes=max_bytes)
                    with open(webp_path, "wb") as f:
                        f.write(data)
                    os.remove(path)
                    updated.append(f"{fname} -> {os.path.basename(webp_path)}: {orig_size/1024:.1f}KB -> {len(data)/1024:.1f}KB")

    return updated


if __name__ == "__main__":
    root_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    img_dir = os.path.join(root_dir, "static", "images")
    changes = compress_directory(img_dir)
    for line in changes:
        print("Compressed:", line)
    if not changes:
        print("All images are already <= 100 KB.")
