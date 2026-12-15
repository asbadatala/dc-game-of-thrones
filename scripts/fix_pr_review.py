#!/usr/bin/env python3
"""PR #1 review fixes: Smithsonian metro folder, CREDITS HTML strip, pentagon cleanup."""
from __future__ import annotations

import json
import re
import time
from io import BytesIO
from pathlib import Path

import requests
from PIL import Image

# Reuse helpers from build script via exec
ROOT = Path(__file__).resolve().parents[1] / "reference"
MANIFEST_PATH = ROOT / "manifest.json"
API = "https://commons.wikimedia.org/w/api.php"
MAX_EDGE = 2000
MAX_BYTES = 1_000_000
SESSION = requests.Session()
SESSION.headers["User-Agent"] = "dc-game-of-thrones-reference/1.0 (ankitbadatala2019@gmail.com)"

METRO_SLUG = "metro-smithsonian"
METRO_FEATURES = (
    "Smithsonian station (Dec 15 decision): Mall entrance, escalators, platform coffered vault, "
    "train on platform; generic WMATA waffle-vault interiors only if Smithsonian-specific are thin."
)

SMITHSONIAN_CURATED: list[tuple[str, str]] = [
    ("smithsonian-mall-entrance", "Smithsonian (WMATA station).JPG"),
    ("smithsonian-station-wide", "Smithsonian Station.jpg"),
    ("smithsonian-dc-metro", "DC Metro-Smithsonian.jpg"),
    ("smithsonian-platform-lines", "Smithsonian Station, Washington, DC, Blue, Silver, and Orange Line Platform.jpg"),
    ("smithsonian-train-orange-line", "Orange Line Train in Smithsonian Station.jpg"),
    ("smithsonian-vault-roof-detail", "Detail of Roof at Smithsonian Metro Station - Washington - DC - USA (46851671975).jpg"),
    ("smithsonian-mall-pylon", "Smithsonian Metro pylon.jpg"),
    ("smithsonian-station-sign", "Smithsonian Station Sign, Washington, DC.jpg"),
]

DROP_FILES = {
    ROOT / "pentagon" / "an-aerial-view-of-the-pentagon-dpla-2bad8af34014.jpg",
}
REENCODE_FILES = [ROOT / "pentagon" / "148th-fw-over-the-pentagon-jpg.jpg"]


def strip_html(text: str) -> str:
    text = re.sub(r"<[^>]+>", " ", text or "")
    text = re.sub(r"&nbsp;|&amp;|&lt;|&gt;|&quot;", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def api_get(params: dict, retries: int = 10) -> dict:
    for attempt in range(retries):
        try:
            r = SESSION.get(API, params={**params, "format": "json"}, timeout=90)
            r.raise_for_status()
            data = r.json()
        except Exception:
            time.sleep(min(2**attempt, 30))
            continue
        if "error" in data:
            code = data["error"].get("code", "")
            if code in ("maxlag", "ratelimited", "cirrussearch-too-busy-error"):
                time.sleep(min(2**attempt, 45))
                continue
            raise RuntimeError(data["error"])
        return data
    raise RuntimeError("API failed")


def allowed(meta: dict) -> tuple[bool, str, str]:
    def gv(k: str) -> str:
        return meta.get(k, {}).get("value", "") or ""

    short, url, usage = gv("LicenseShortName"), gv("LicenseUrl"), gv("UsageTerms")
    c = f"{short} {url} {usage}".lower()
    for bad in (
        "non-commercial",
        "-nc",
        "-nd",
        "no derivative",
        "fair use",
        "gfdl",
        "with permission",
        "all rights reserved",
    ):
        if bad in c:
            return False, short, url
    for good in (
        "public domain",
        "cc0",
        "cc-by-sa",
        "cc by-sa",
        "cc-by",
        "cc by ",
        "u.s. government",
        "us government",
    ):
        if good in c:
            return True, short, url
    if "cc" in c and "by" in c:
        return True, short, url
    return False, short, url


def batch_meta(titles: list[str]) -> dict[str, dict]:
    res: dict[str, dict] = {}
    for i in range(0, len(titles), 35):
        chunk = titles[i : i + 35]
        d = api_get(
            {
                "action": "query",
                "titles": "|".join(f"File:{t}" for t in chunk),
                "prop": "imageinfo",
                "iiprop": "url|extmetadata|mime",
            }
        )
        for page in d["query"]["pages"].values():
            if "missing" in page or "imageinfo" not in page:
                continue
            ii = page["imageinfo"][0]
            if not ii.get("mime", "").startswith("image/"):
                continue
            meta = ii.get("extmetadata", {})
            ok, lic_s, lic_u = allowed(meta)
            if not ok:
                continue

            def gv(k: str) -> str:
                return meta.get(k, {}).get("value", "") or ""

            name = page["title"].replace("File:", "")
            res[name] = {
                "url": ii["url"],
                "license_short": strip_html(lic_s),
                "license_url": lic_u,
                "artist": strip_html(gv("Artist")) or "See Wikimedia file page",
                "object_name": strip_html(gv("ObjectName")) or name,
                "source_url": ii.get("descriptionurl", f"https://commons.wikimedia.org/wiki/File:{name.replace(' ', '_')}"),
            }
        time.sleep(0.3)
    return res


def save_jpeg(url: str, dest: Path) -> tuple[int, str]:
    for attempt in range(8):
        r = SESSION.get(url, timeout=180)
        if r.status_code == 429:
            time.sleep(12 * (attempt + 1))
            continue
        r.raise_for_status()
        break
    else:
        raise RuntimeError("download failed")
    img = Image.open(BytesIO(r.content))
    if img.mode != "RGB":
        if img.mode in ("RGBA", "P", "LA"):
            bg = Image.new("RGB", img.size, (255, 255, 255))
            if img.mode == "P":
                img = img.convert("RGBA")
            bg.paste(img, mask=img.split()[-1] if img.mode in ("RGBA", "LA") else None)
            img = bg
        else:
            img = img.convert("RGB")
    w, h = img.size
    le = max(w, h)
    if le > MAX_EDGE:
        sc = MAX_EDGE / le
        img = img.resize((int(w * sc), int(h * sc)), Image.Resampling.LANCZOS)
    q = 85
    while q >= 55:
        buf = BytesIO()
        img.save(buf, format="JPEG", quality=q, optimize=True)
        if buf.tell() <= MAX_BYTES or q <= 58:
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(buf.getvalue())
            return buf.tell(), f"Resized to max {MAX_EDGE}px long edge; JPEG quality {q}"
        q -= 5
    dest.write_bytes(buf.getvalue())
    return dest.stat().st_size, f"Resized to max {MAX_EDGE}px long edge; JPEG quality {q}"


def reencode_local(path: Path) -> tuple[int, str]:
    img = Image.open(path)
    if img.mode != "RGB":
        img = img.convert("RGB")
    q = 80
    while q >= 55:
        buf = BytesIO()
        img.save(buf, format="JPEG", quality=q, optimize=True)
        if buf.tell() <= MAX_BYTES:
            path.write_bytes(buf.getvalue())
            return buf.tell(), f"Re-encoded locally to JPEG quality {q} (under 1 MB target)"
        q -= 3
    path.write_bytes(buf.getvalue())
    return path.stat().st_size, f"Re-encoded locally to JPEG quality {q}"


def fetch_smithsonian() -> list[dict]:
    old = ROOT / "metro-station"
    if old.exists():
        for p in old.glob("*.jpg"):
            p.unlink()
        old.rmdir()

    out_dir = ROOT / METRO_SLUG
    out_dir.mkdir(parents=True, exist_ok=True)
    meta_map = batch_meta([c for _, c in SMITHSONIAN_CURATED])
    records: list[dict] = []
    for stem, commons in SMITHSONIAN_CURATED:
        if commons not in meta_map:
            print(f"SKIP missing/bad license: {commons}")
            continue
        meta = meta_map[commons]
        dest = out_dir / f"{stem}.jpg"
        size, changes = save_jpeg(meta["url"], dest)
        lic = meta["license_short"]
        if meta["license_url"]:
            lic = f"[{lic}]({meta['license_url']})"
        records.append(
            {
                "path": f"reference/{METRO_SLUG}/{stem}.jpg",
                "commons_title": commons,
                "title": meta["object_name"],
                "author": meta["artist"],
                "license": lic,
                "source_url": meta["source_url"],
                "changes": changes,
                "bytes": size,
            }
        )
        print(f"  + {stem}.jpg")
        time.sleep(4)
    return records


def update_manifest(metro_records: list[dict]) -> list[dict]:
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    manifest = [r for r in manifest if not r["path"].startswith("reference/metro-station/")]
    manifest = [r for r in manifest if r["path"] != "reference/pentagon/an-aerial-view-of-the-pentagon-dpla-2bad8af34014.jpg"]
    manifest.extend(metro_records)
    MANIFEST_PATH.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest


def refresh_metadata(manifest: list[dict]) -> list[dict]:
    titles = [r["commons_title"] for r in manifest]
    meta_map = batch_meta(titles)
    refreshed: list[dict] = []
    for r in manifest:
        t = r["commons_title"]
        if t not in meta_map:
            print(f"WARN: dropping manifest row, license/meta failed: {t}")
            p = ROOT.parent / r["path"] if False else Path(__file__).resolve().parents[1] / r["path"]
            if p.exists():
                p.unlink()
            continue
        m = meta_map[t]
        lic = m["license_short"]
        if m["license_url"]:
            lic = f"[{lic}]({m['license_url']})"
        refreshed.append(
            {
                **r,
                "title": m["object_name"],
                "author": m["artist"],
                "license": lic,
                "source_url": m["source_url"],
            }
        )
    return refreshed


def write_credits(manifest: list[dict]) -> None:
    lines = [
        "# Reference image credits",
        "",
        "All photographs are from [Wikimedia Commons](https://commons.wikimedia.org/) and were resized for this repository.",
        "",
        "© [OpenStreetMap](https://www.openstreetmap.org/copyright) contributors are credited separately for map data used in the project (not part of this reference pack).",
        "",
        "**MLK Memorial:** The *Stone of Hope* sculpture and related artwork at the Martin Luther King, Jr. Memorial may be subject to separate copyright; only images whose Wikimedia Commons metadata indicated redistribution-allowed licenses (public domain, CC0, CC BY, or CC BY-SA) were included. Verify compliance before commercial use of sculpture-centric angles.",
        "",
        "| Path | Title | Author | License | Source | Changes |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for r in sorted(manifest, key=lambda x: x["path"]):
        title = strip_html(r["title"]).replace("|", "\\|")
        author = strip_html(r["author"]).replace("|", "\\|")
        lic = r.get("license", "").strip()
        if not lic:
            continue
        lines.append(
            f"| `{r['path']}` | {title} | {author} | {lic} | {r['source_url']} | {r['changes']} |"
        )
    (ROOT / "CREDITS.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def patch_readme_metro(count: int) -> None:
    path = ROOT / "README.md"
    text = path.read_text(encoding="utf-8")
    # Remove old metro-station section
    text = re.sub(
        r"## `metro-station/`.*?(?=\n## `|\Z)",
        "",
        text,
        flags=re.DOTALL,
    )
    block = f"""## `{METRO_SLUG}/` ({count} photos)

**Match:** {METRO_FEATURES}

**Files:**
"""
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    for r in sorted(manifest, key=lambda x: x["path"]):
        if r["path"].startswith(f"reference/{METRO_SLUG}/"):
            block += f"- `{Path(r['path']).name}`\n"
    block += "\n**Gaps:** None noted.\n\n"
    # Insert before national-cathedral
    if f"## `{METRO_SLUG}/`" in text:
        text = re.sub(r"## `metro-smithsonian/`.*?(?=\n## `|\Z)", block, text, flags=re.DOTALL)
    else:
        text = text.replace("## `national-cathedral/`", block + "## `national-cathedral/`")
    path.write_text(text, encoding="utf-8")


def self_check(manifest: list[dict]) -> None:
    jpgs = list(ROOT.rglob("*.jpg"))
    credit_text = (ROOT / "CREDITS.md").read_text()
    missing = []
    for p in jpgs:
        rel = f"reference/{p.relative_to(ROOT).as_posix()}"
        if rel not in credit_text:
            missing.append(rel)
    big = [p for p in jpgs if p.stat().st_size > 1_000_000]
    if missing:
        raise SystemExit(f"CREDITS missing: {missing}")
    if big:
        raise SystemExit(f"Files over 1MB: {big}")
    for r in manifest:
        if not r.get("license"):
            raise SystemExit(f"No license: {r['path']}")
    if "<div" in credit_text.lower():
        raise SystemExit("CREDITS still contains HTML")
    print(f"Self-check OK: {len(jpgs)} images")


def main() -> None:
    for f in DROP_FILES:
        if f.exists():
            f.unlink()
            print("Removed", f)

    for f in REENCODE_FILES:
        if f.exists():
            size, note = reencode_local(f)
            print(f"Re-encoded {f.name} -> {size//1024} KB")
            # update manifest changes for this file
            manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
            for r in manifest:
                if r["path"].endswith(f.name):
                    r["changes"] = note
                    r["bytes"] = size
            MANIFEST_PATH.write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    print("Fetching Smithsonian metro images...")
    metro_records = fetch_smithsonian()
    manifest = update_manifest(metro_records)

    # refresh all metadata for clean CREDITS
    manifest = refresh_metadata(manifest)
    MANIFEST_PATH.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    write_credits(manifest)
    patch_readme_metro(len(metro_records))
    self_check(manifest)

    total = sum(p.stat().st_size for p in ROOT.rglob("*.jpg"))
    print(f"Total size: {total/1_048_576:.2f} MiB")


if __name__ == "__main__":
    main()