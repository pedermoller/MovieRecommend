#!/usr/bin/env python3
"""Build docs/data.json: Netflix + HBO Max titles available in Denmark, with ratings.

Sources
-------
* JustWatch GraphQL API  -> Danish catalogue, genres, IMDb score/votes, RT Tomatometer (critics)
* MDBList API (optional) -> Rotten Tomatoes audience score ("popcornmeter")
  Set the MDBLIST_API_KEY environment variable to enable it. Results are cached in
  data/rt_audience_cache.json so the free daily quota is spread over several runs.

Uses only the Python standard library.
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT_FILE = ROOT / "docs" / "data.json"
CACHE_FILE = ROOT / "data" / "rt_audience_cache.json"

JW_URL = "https://apis.justwatch.com/graphql"
COUNTRY = "DK"
PROVIDERS = {"nfx": "Netflix", "mxx": "HBO Max"}
PAGE_SIZE = 100
UA = "Mozilla/5.0 (compatible; MovieRecommend/1.0)"

# Re-check cached audience scores after this many days.
CACHE_TTL_DAYS = 60

JW_QUERY = """
query Titles($filter: TitleFilter, $after: String, $first: Int!) {
  popularTitles(country: DK, first: $first, after: $after, filter: $filter, sortBy: POPULAR) {
    totalCount
    pageInfo { endCursor hasNextPage }
    edges {
      node {
        id
        objectType
        content(country: DK, language: "en") {
          title
          originalReleaseYear
          shortDescription
          runtime
          fullPath
          posterUrl
          genres { shortName translation(language: "en") }
          externalIds { imdbId tmdbId }
          scoring { imdbScore imdbVotes tomatoMeter certifiedFresh }
        }
      }
    }
  }
}
"""


def http_json(url: str, payload: dict | None = None, retries: int = 4) -> dict:
    data = json.dumps(payload).encode() if payload is not None else None
    headers = {"User-Agent": UA, "Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, data=data, headers=headers)
            with urllib.request.urlopen(req, timeout=60) as resp:
                return json.loads(resp.read().decode())
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            if isinstance(exc, urllib.error.HTTPError) and exc.code in (401, 403, 404):
                raise
            if attempt == retries - 1:
                raise
            wait = 2 ** attempt * 3
            print(f"  request failed ({exc}); retrying in {wait}s", file=sys.stderr)
            time.sleep(wait)
    raise RuntimeError("unreachable")


RESULT_CAP = 1800  # JustWatch stops paginating at ~1900 results per query


def count_titles(flt: dict) -> int:
    q = "query($f: TitleFilter){ popularTitles(country: DK, first: 1, filter: $f){ totalCount } }"
    res = http_json(JW_URL, {"query": q, "variables": {"f": flt}})
    return res["data"]["popularTitles"]["totalCount"]


def fetch_query(flt: dict, label: str) -> list[dict]:
    nodes: list[dict] = []
    after = None
    while True:
        variables = {"first": PAGE_SIZE, "after": after, "filter": flt}
        res = http_json(JW_URL, {"query": JW_QUERY, "variables": variables})
        if res.get("errors"):
            raise RuntimeError(res["errors"])
        page = res["data"]["popularTitles"]
        nodes.extend(e["node"] for e in page["edges"])
        if not page["pageInfo"]["hasNextPage"] or not page["edges"]:
            break
        after = page["pageInfo"]["endCursor"]
        time.sleep(0.3)
    print(f"  {label}: {len(nodes)}")
    return nodes


def fetch_range(base: dict, lo: int, hi: int, label: str) -> list[dict]:
    """Fetch titles released in [lo, hi], splitting the range while it exceeds the cap."""
    flt = {**base, "releaseYear": {"min": lo, "max": hi}}
    n = count_titles(flt)
    if n == 0:
        return []
    if n > RESULT_CAP and hi > lo:
        mid = (lo + hi) // 2
        return fetch_range(base, lo, mid, label) + fetch_range(base, mid + 1, hi, label)
    return fetch_query(flt, f"{label} {lo}-{hi}")


def fetch_provider(short: str, object_type: str) -> list[dict]:
    """All titles of one type on one provider in Denmark."""
    base = {"packages": [short], "objectTypes": [object_type]}
    label = f"{PROVIDERS[short]} {object_type}"
    total = count_titles(base)
    if total <= RESULT_CAP:
        return fetch_query(base, label)
    this_year = datetime.now().year + 1
    return fetch_range(base, 1870, this_year, label)


def poster(url: str | None) -> str | None:
    if not url:
        return None
    # JustWatch template: /poster/123/{profile}/{slug}.{format}
    return "https://images.justwatch.com" + url.replace("{profile}", "s166").replace("{format}", "webp")


def build_catalogue() -> dict[str, dict]:
    titles: dict[str, dict] = {}
    for short, name in PROVIDERS.items():
        for object_type in ("MOVIE", "SHOW"):
            for node in fetch_provider(short, object_type):
                c = node["content"]
                t = titles.get(node["id"])
                if t is None:
                    s = c.get("scoring") or {}
                    ext = c.get("externalIds") or {}
                    t = {
                        "id": node["id"],
                        "type": "movie" if node["objectType"] == "MOVIE" else "series",
                        "title": c["title"],
                        "year": c.get("originalReleaseYear"),
                        "genres": [g["translation"] for g in c.get("genres") or []],
                        "desc": (c.get("shortDescription") or "")[:300],
                        "runtime": c.get("runtime"),
                        "poster": poster(c.get("posterUrl")),
                        "jw": "https://www.justwatch.com" + c["fullPath"] if c.get("fullPath") else None,
                        "imdbId": ext.get("imdbId"),
                        "imdb": s.get("imdbScore"),
                        "imdbVotes": s.get("imdbVotes"),
                        "rtCritics": s.get("tomatoMeter"),
                        "rtAudience": None,
                        "providers": [],
                    }
                    titles[node["id"]] = t
                if name not in t["providers"]:
                    t["providers"].append(name)
    return titles


# ---------------------------------------------------------------- RT audience

def load_cache() -> dict:
    if CACHE_FILE.exists():
        return json.loads(CACHE_FILE.read_text())
    return {}


def save_cache(cache: dict) -> None:
    CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
    CACHE_FILE.write_text(json.dumps(cache, indent=0, sort_keys=True))


MDB = "https://api.mdblist.com"
AUDIENCE_SOURCES = {"popcorn", "tomatoesaudience", "rtaudience", "audience"}
MAX_SINGLE_CALLS = 900  # stay under the free tier's 1000 requests/day


def item_imdb_id(item: dict) -> str | None:
    ids = item.get("ids") or {}
    return item.get("imdbid") or item.get("imdb_id") or ids.get("imdb") or ids.get("imdbid")


def popcorn_from_item(item: dict):
    for r in item.get("ratings") or []:
        if str(r.get("source", "")).lower() in AUDIENCE_SOURCES:
            v = r.get("value") if r.get("value") is not None else r.get("score")
            return round(v) if isinstance(v, (int, float)) else None
    return None


def mdblist_batch(api_key: str, media: str, ids: list[str]) -> list[dict]:
    res = http_json(f"{MDB}/imdb/{media}?apikey={api_key}", {"ids": ids}, retries=2)
    return res if isinstance(res, list) else res.get("items") or res.get("results") or []


def mdblist_single(api_key: str, media: str, iid: str) -> dict:
    return http_json(f"{MDB}/imdb/{media}/{iid}?apikey={api_key}", retries=2)


def enrich_rt_audience(titles: dict[str, dict]) -> None:
    cache = load_cache()
    api_key = os.environ.get("MDBLIST_API_KEY", "").strip()
    now = time.time()

    if api_key:
        todo: dict[str, list[str]] = {"movie": [], "show": []}
        for t in titles.values():
            iid = t["imdbId"]
            if not iid:
                continue
            hit = cache.get(iid)
            # Re-check missing scores sooner than known ones.
            ttl = CACHE_TTL_DAYS if hit and hit["v"] is not None else 14
            if hit and now - hit["t"] < ttl * 86400:
                continue
            todo["movie" if t["type"] == "movie" else "show"].append(iid)
        # Most-voted titles first, so the quota goes to titles people care about.
        votes = {t["imdbId"]: t["imdbVotes"] or 0 for t in titles.values() if t["imdbId"]}
        single_mode = False
        single_calls = 0
        for media, ids in todo.items():
            ids.sort(key=lambda i: -votes.get(i, 0))
            print(f"MDBList: {len(ids)} {media}s need RT audience scores")
            i = 0
            while i < len(ids):
                if single_mode:
                    if single_calls >= MAX_SINGLE_CALLS:
                        print("  daily request budget reached; continuing next run.")
                        break
                    iid = ids[i]
                    try:
                        item = mdblist_single(api_key, media, iid)
                        single_calls += 1
                        cache[iid] = {"v": popcorn_from_item(item), "t": now}
                    except urllib.error.HTTPError as exc:
                        if exc.code == 404:
                            cache[iid] = {"v": None, "t": now}
                        else:
                            print(f"  MDBList stopped (HTTP {exc.code}); continuing next run.")
                            break
                    except Exception as exc:  # noqa: BLE001
                        print(f"  MDBList error: {exc}; continuing next run.")
                        break
                    i += 1
                    if i % 50 == 0:
                        save_cache(cache)
                    time.sleep(0.35)
                    continue

                chunk = ids[i : i + 100]
                try:
                    items = mdblist_batch(api_key, media, chunk)
                except urllib.error.HTTPError as exc:
                    if exc.code in (400, 404, 405):
                        print(f"  batch endpoint unavailable (HTTP {exc.code}); using single lookups")
                        single_mode = True
                        continue
                    print(f"  MDBList stopped (HTTP {exc.code}); quota likely used up.")
                    break
                except Exception as exc:  # noqa: BLE001
                    print(f"  MDBList error: {exc}; continuing next run.")
                    break
                scores = {item_imdb_id(it): popcorn_from_item(it) for it in items if item_imdb_id(it)}
                if items and not any(v is not None for v in scores.values()):
                    # Response format not recognised: don't poison the cache.
                    print("  could not find an audience score in the response; sample item:")
                    print("  " + json.dumps(items[0])[:1500])
                    break
                for iid in chunk:
                    cache[iid] = {"v": scores.get(iid), "t": now}
                i += len(chunk)
                print(f"  {media}: {i}/{len(ids)}")
                save_cache(cache)
                time.sleep(0.5)
        save_cache(cache)
    else:
        print("MDBLIST_API_KEY not set: skipping RT audience fetch (using cache only).")

    for t in titles.values():
        hit = cache.get(t["imdbId"] or "")
        if hit:
            t["rtAudience"] = hit["v"]


def main() -> None:
    print("Fetching Danish catalogue from JustWatch …")
    titles = build_catalogue()
    enrich_rt_audience(titles)

    items = sorted(titles.values(), key=lambda t: -(t["imdbVotes"] or 0))
    genres = sorted({g for t in items for g in t["genres"]})
    out = {
        "updated": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "country": COUNTRY,
        "genres": genres,
        "titles": items,
    }
    OUT_FILE.parent.mkdir(parents=True, exist_ok=True)
    OUT_FILE.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")))

    n = len(items)
    def cnt(k):
        return sum(1 for t in items if t[k] is not None)
    print(f"Wrote {n} titles to {OUT_FILE.relative_to(ROOT)}")
    print(f"  with IMDb: {cnt('imdb')}, RT critics: {cnt('rtCritics')}, RT audience: {cnt('rtAudience')}")


if __name__ == "__main__":
    main()
