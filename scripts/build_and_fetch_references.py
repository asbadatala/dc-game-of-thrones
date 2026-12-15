#!/usr/bin/env python3
"""Pick licensed Wikimedia files by category/search, download, write CREDITS/README."""
from __future__ import annotations

import json
import re
import time
from collections import defaultdict
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path

import requests
from PIL import Image

API = "https://commons.wikimedia.org/w/api.php"
ROOT = Path(__file__).resolve().parents[1] / "reference"
MANIFEST = ROOT / "manifest.json"
MAX_EDGE = 2000
JPEG_QUALITY = 85
MAX_BYTES = 1_100_000
DOWNLOAD_DELAY = 4.0
SESSION = requests.Session()
SESSION.headers["User-Agent"] = "dc-game-of-thrones-reference/1.0 (ankitbadatala2019@gmail.com)"


@dataclass
class LM:
    slug: str
    features: str
    categories: list[str]
    searches: list[str]
    seeds: list[tuple[str, str]]  # stem, commons filename


LANDMARKS: list[LM] = [
    LM(
        "capitol",
        "Wings, drum/dome, Statue of Freedom, east front",
        ["Category:Exterior_of_the_United_States_Capitol", "Category:United_States_Capitol"],
        ["United States Capitol east front", "United States Capitol dome Statue of Freedom"],
        [("capitol-east-side", "US Capitol east side.JPG"), ("capitol-full-view", "Capitol Building Full View.jpg")],
    ),
    LM(
        "washington-monument",
        "Shaft, pyramidion, stone color change mid-shaft",
        ["Category:Washington_Monument"],
        ["Washington Monument obelisk exterior", "Washington Monument at night"],
        [("monument-from-lincoln-memorial", "Washington Monument from Lincoln Memorial.jpg"), ("monument-dusky", "Dusky Washington Monument.jpg")],
    ),
    LM(
        "lincoln-memorial",
        "Colonnade/column count, attic, steps, Reflecting Pool view",
        ["Category:Lincoln_Memorial"],
        ["Lincoln Memorial exterior columns", "Lincoln Memorial Reflecting Pool"],
        [("lincoln-reflecting-pool-crowd", "15 Lincoln Memorial with crowd along Reflecting Pool. (03949973-fcdf-4df6-bd33-f2a87baf7bf5).jpg")],
    ),
    LM(
        "white-house",
        "North portico, south portico, wings",
        ["Category:White_House", "Category:Exterior_of_the_White_House"],
        ["White House north portico", "White House south lawn"],
        [("white-house-north-portico", "The White House North Portico in Washington, D.C.jpg"), ("white-house-aerial", "Aerial view of the White House.jpg")],
    ),
    LM(
        "jefferson-memorial",
        "Dome, portico, Tidal Basin cherry blossoms",
        ["Category:Jefferson_Memorial"],
        ["Jefferson Memorial exterior", "Jefferson Memorial cherry blossoms"],
        [("jefferson-exterior", "Jefferson Memorial Exterior.jpg"), ("jefferson-at-dusk", "Jefferson Memorial At Dusk 2.jpg")],
    ),
    LM(
        "mlk-memorial",
        "Mountain of Despair, Stone of Hope; sculpture may be copyrighted",
        ["Category:Martin_Luther_King,_Jr._National_Memorial"],
        ["Martin Luther King Jr Memorial Stone of Hope", "MLK Memorial Washington exterior"],
        [],
    ),
    LM(
        "arlington-memorial-bridge",
        "Arches, deck, bascule span",
        ["Category:Arlington_Memorial_Bridge"],
        ["Arlington Memorial Bridge arches Potomac"],
        [("memorial-bridge", "Arlington Memorial Bridge.jpg"), ("memorial-bridge-dey", "'Arlington Memorial Bridge on the Potomac River' by Tania Dey.JPG")],
    ),
    LM(
        "pentagon",
        "Aerial five rings + facade",
        ["Category:The_Pentagon", "Category:Aerial_photographs_of_the_Pentagon"],
        ["Pentagon aerial view Arlington", "The Pentagon exterior"],
        [("pentagon-dod", "The Pentagon US Department of Defense building.jpg")],
    ),
    LM(
        "rosslyn-skyline",
        "Towers from river/Georgetown vantage",
        ["Category:Rosslyn,_Virginia", "Category:Skyline_of_Arlington_County,_Virginia"],
        ["Rosslyn skyline Potomac", "Rosslyn skyline Georgetown waterfront"],
        [],
    ),
    LM(
        "union-station",
        "Arched facade, Columbus fountain, main hall vault",
        ["Category:Union_Station_(Washington,_D.C.)", "Category:Interior_of_Union_Station_(Washington,_D.C.)"],
        ["Washington Union Station facade", "Columbus Fountain Washington Union Station"],
        [("union-station-photo", "Union Station Washington DC.jpg")],
    ),
    LM(
        "metro-station",
        "Coffered vault (prefer Metro Center), train on platform if possible",
        ["Category:Washington_Metro", "Category:Washington_Metro_stations"],
        ["Metro Center station Washington", "WMATA train platform coffered ceiling"],
        [("metro-center-train", "Metro Center from Shady Grove side with train.jpg"), ("metro-smithsonian", "DC Metro-Smithsonian.jpg")],
    ),
    LM(
        "national-cathedral",
        "West front towers, central tower, side elevation",
        ["Category:Washington_National_Cathedral", "Category:Exterior_of_Washington_National_Cathedral"],
        ["Washington National Cathedral exterior west front", "Washington National Cathedral towers"],
        [],
    ),
]


def api_get(params: dict, retries: int = 10) -> dict:
    for attempt in range(retries):
        try:
            r = SESSION.get(API, params={**params, "format": "json"}, timeout=90)
            r.raise_for_status()
            data = r.json()
        except Exception:
            time.sleep(min(2**attempt, 40))
            continue
        if "error" in data:
            code = data["error"].get("code", "")
            if code in ("maxlag", "ratelimited", "cirrussearch-too-busy-error"):
                time.sleep(min(2**attempt, 60))
                continue
            raise RuntimeError(data["error"])
        return data
    raise RuntimeError("API exhausted")


def allowed(meta: dict) -> tuple[bool, str, str]:
    def gv(k: str) -> str:
        return meta.get(k, {}).get("value", "") or ""

    short, url, usage = gv("LicenseShortName"), gv("LicenseUrl"), gv("UsageTerms")
    c = f"{short} {url} {usage}".lower()
    for bad in (
        "non-commercial",
        "non commercial",
        "-nc",
        "-nd",
        "no derivative",
        "fair use",
        "all rights reserved",
        "gfdl",
        "fal",
        "gpl",
        "with permission",
        "copyrighted free use",
    ):
        if bad in c:
            return False, short, url
    goods = (
        "public domain",
        "pd-us",
        "pd-",
        "cc0",
        "cc-zero",
        "cc-by-sa",
        "cc by-sa",
        "cc-by",
        "cc by ",
        "cc-by 2",
        "cc by 2",
        "cc-by 3",
        "cc by 3",
        "cc-by 4",
        "cc by 4",
        "u.s. government",
        "us government",
        "united states government",
    )
    for g in goods:
        if g in c:
            return True, short, url
    if "cc" in c and "by" in c:
        return True, short, url
    if short.strip().lower() in {"pd", "public domain"}:
        return True, short, url
    return False, short, url


def category_files(cat: str, limit: int = 60) -> list[str]:
    out: list[str] = []
    cont = None
    while len(out) < limit:
        p = {"action": "query", "list": "categorymembers", "cmtitle": cat, "cmtype": "file", "cmlimit": min(50, limit - len(out))}
        if cont:
            p["cmcontinue"] = cont
        d = api_get(p)
        batch = d["query"]["categorymembers"]
        if not batch:
            break
        out.extend(m["title"][5:] for m in batch if m["title"].startswith("File:"))
        cont = d.get("continue", {}).get("cmcontinue")
        if not cont:
            break
        time.sleep(0.25)
    return out


def search_files(q: str, limit: int = 20) -> list[str]:
    d = api_get({"action": "query", "list": "search", "srsearch": q, "srnamespace": 6, "srlimit": limit})
    return [h["title"].replace("File:", "") for h in d.get("query", {}).get("search", [])]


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
            name = page["title"].replace("File:", "")

            def gv(k: str) -> str:
                return meta.get(k, {}).get("value", "") or ""

            artist = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", gv("Artist"))).strip()[:200]
            res[name] = {
                "url": ii["url"],
                "license_short": lic_s,
                "license_url": lic_u,
                "artist": artist or "See Wikimedia file page",
                "object_name": gv("ObjectName") or name,
                "source_url": ii.get("descriptionurl", f"https://commons.wikimedia.org/wiki/File:{name.replace(' ', '_')}"),
            }
        time.sleep(0.4)
    return res


def score(name: str, lm: LM) -> int:
    low = name.lower()
    s = 0
    if low.endswith((".jpg", ".jpeg")):
        s += 4
    elif low.endswith(".png"):
        s += 1
    for bad in ("lccn", "nara", ".tif", "atlas", "map", "diagram", "poster", "certificate", "interior floor plan"):
        if bad in low:
            s -= 8
    keys = {
        "capitol": ["capitol", "dome", "freedom", "east", "west"],
        "washington-monument": ["washington monument", "monument"],
        "lincoln-memorial": ["lincoln memorial", "lincoln"],
        "white-house": ["white house", "portico"],
        "jefferson-memorial": ["jefferson", "tidal", "cherry"],
        "mlk-memorial": ["king", "mlk", "martin luther", "stone of hope"],
        "arlington-memorial-bridge": ["memorial bridge", "arlington memorial"],
        "pentagon": ["pentagon"],
        "rosslyn-skyline": ["rosslyn", "skyline", "potomac", "georgetown", "arlington"],
        "union-station": ["union station", "columbus fountain"],
        "metro-station": ["metro", "wmata", "metro center", "station", "platform", "train"],
        "national-cathedral": ["national cathedral", "cathedral"],
    }
    for kw in keys.get(lm.slug, []):
        if kw in low:
            s += 2
    return s


def stem_from_name(name: str) -> str:
    stem = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:48]
    return stem or "photo"


def save_jpeg(url: str, dest: Path) -> tuple[int, str]:
    for attempt in range(8):
        r = SESSION.get(url, timeout=180)
        if r.status_code == 429:
            time.sleep(15 * (attempt + 1))
            continue
        r.raise_for_status()
        break
    else:
        raise RuntimeError("429/download failed")
    img = Image.open(BytesIO(r.content))
    if img.mode in ("RGBA", "P", "LA"):
        bg = Image.new("RGB", img.size, (255, 255, 255))
        if img.mode == "P":
            img = img.convert("RGBA")
        if img.mode in ("RGBA", "LA"):
            bg.paste(img, mask=img.split()[-1])
        img = bg
    elif img.mode != "RGB":
        img = img.convert("RGB")
    w, h = img.size
    le = max(w, h)
    if le > MAX_EDGE:
        sc = MAX_EDGE / le
        img = img.resize((int(w * sc), int(h * sc)), Image.Resampling.LANCZOS)
    q = JPEG_QUALITY
    while q >= 55:
        buf = BytesIO()
        img.save(buf, format="JPEG", quality=q, optimize=True)
        if buf.tell() <= MAX_BYTES or q <= 60:
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(buf.getvalue())
            return buf.tell(), f"Resized to max {MAX_EDGE}px long edge; JPEG quality {q}"
        q -= 5
    dest.write_bytes(buf.getvalue())
    return dest.stat().st_size, f"Resized to max {MAX_EDGE}px long edge; JPEG quality {q}"


def pick_for_landmark(lm: LM) -> list[tuple[str, str, dict]]:
    """Return list of (stem, commons_title, meta)."""
    candidates: list[str] = []
    seen: set[str] = set()

    def add(t: str) -> None:
        if t not in seen:
            seen.add(t)
            candidates.append(t)

    for _, wiki in lm.seeds:
        add(wiki)
    for cat in lm.categories:
        try:
            for t in category_files(cat, limit=50):
                add(t)
        except Exception:
            pass
        time.sleep(0.5)
    for q in lm.searches:
        try:
            for t in search_files(q, limit=18):
                add(t)
        except Exception:
            pass
        time.sleep(3)

    meta = batch_meta(candidates)
    ranked = sorted(meta.keys(), key=lambda t: score(t, lm), reverse=True)

    chosen: list[tuple[str, str, dict]] = []
    used_stems: set[str] = set()
    seed_map = {w: s for s, w in lm.seeds}

    for title in ranked:
        if len(chosen) >= 8:
            break
        stem = seed_map.get(title) or stem_from_name(title)
        if stem in used_stems:
            stem = f"{stem}-2"
        used_stems.add(stem)
        chosen.append((stem, title, meta[title]))
    return chosen


def write_docs(records: list[dict], missing_notes: dict[str, list[str]]) -> None:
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
    for r in sorted(records, key=lambda x: x["path"]):
        lines.append(
            f"| `{r['path']}` | {r['title'].replace('|','\\|')} | {r['author'].replace('|','\\|')} | {r['license']} | {r['source_url']} | {r['changes']} |"
        )
    (ROOT / "CREDITS.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    by_slug: dict[str, list[dict]] = defaultdict(list)
    for r in records:
        by_slug[r["path"].split("/")[1]].append(r)
    rlines = [
        "# Landmark reference photos",
        "",
        "Exterior reference images for 3D modeling (Wikimedia Commons). See [CREDITS.md](./CREDITS.md) for licensing.",
        "",
    ]
    for lm in LANDMARKS:
        items = by_slug.get(lm.slug, [])
        rlines.append(f"## `{lm.slug}/` ({len(items)} photos)")
        rlines.append("")
        rlines.append(f"**Match:** {lm.features}")
        rlines.append("")
        if items:
            rlines.append("**Files:**")
            for it in items:
                rlines.append(f"- `{Path(it['path']).name}`")
        rlines.append("")
        notes = missing_notes.get(lm.slug, [])
        if len(items) < 6 or notes:
            rlines.append("**Gaps:**")
            if len(items) < 6:
                rlines.append(f"- Only {len(items)} photos (target 6–10).")
            for n in notes:
                rlines.append(f"- {n}")
        else:
            rlines.append("**Gaps:** None noted.")
        rlines.append("")
    (ROOT / "README.md").write_text("\n".join(rlines) + "\n", encoding="utf-8")


def main() -> None:
    ROOT.mkdir(parents=True, exist_ok=True)
    records: list[dict] = []
    missing_notes: dict[str, list[str]] = {}

    for lm in LANDMARKS:
        print(f"\n=== {lm.slug} ===")
        picked = pick_for_landmark(lm)
        if len(picked) < 6:
            missing_notes[lm.slug] = [f"Only {len(picked)} licensed candidates after category/search filtering."]
        notes: list[str] = missing_notes.get(lm.slug, [])
        if not picked:
            continue
        for stem, title, meta in picked:
            dest = ROOT / lm.slug / f"{stem}.jpg"
            if dest.exists():
                print(f"  skip exists {dest.name}")
                continue
            try:
                size, changes = save_jpeg(meta["url"], dest)
            except Exception as e:
                notes.append(f"Download failed for `{title}`: {e}")
                print(f"  FAIL {title}: {e}")
                time.sleep(DOWNLOAD_DELAY)
                continue
            lic = meta["license_short"]
            if meta["license_url"]:
                lic = f"[{lic}]({meta['license_url']})"
            records.append(
                {
                    "path": f"reference/{lm.slug}/{stem}.jpg",
                    "commons_title": title,
                    "title": meta["object_name"],
                    "author": meta["artist"],
                    "license": lic,
                    "source_url": meta["source_url"],
                    "changes": changes,
                    "bytes": size,
                }
            )
            print(f"  + {stem}.jpg ({size//1024} KB)")
            time.sleep(DOWNLOAD_DELAY)
        missing_notes[lm.slug] = notes

    MANIFEST.write_text(json.dumps(records, indent=2), encoding="utf-8")
    write_docs(records, missing_notes)
    jpgs = list(ROOT.rglob("*.jpg"))
    total = sum(p.stat().st_size for p in jpgs)
    big = [p for p in jpgs if p.stat().st_size > MAX_BYTES]
    print(f"\n{len(jpgs)} files, {total/1_048_576:.1f} MiB, {len(big)} over limit")
    for lm in LANDMARKS:
        n = len(list((ROOT / lm.slug).glob("*.jpg"))) if (ROOT / lm.slug).exists() else 0
        print(f"  {lm.slug}: {n}")


if __name__ == "__main__":
    main()