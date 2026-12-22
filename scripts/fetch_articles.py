"""Fetch published OECS articles from Underlay and write them to data/.

Underlay (underlay.org) is the published copy of the encyclopedia that the live
site is built from. Unlike the PubPub API, it can be read from GitHub Actions.

Outputs:
  data/articles/<slug>.json  full record (incl. plain_text, for summaries)
  data/index.json            lean list the poster reads

Run:  python scripts/fetch_articles.py
Env (.secrets):  UNDERLAY_TOKEN (read-only)
"""
import json
import os
import re
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests
from bs4 import BeautifulSoup
from dotenv import load_dotenv
from requests.adapters import HTTPAdapter
from urllib3.util import Retry

ROOT = Path(__file__).resolve().parents[1]
INDEX = ROOT / "data" / "index.json"
FIELDS = ("id", "slug", "title", "authors", "doi", "link", "abstract", "image_url")
ASSET_RE = re.compile(r"(?:ul:asset|sha256):([0-9a-f]{64})")
IMAGE_RE = re.compile(r"^https://assets\.pubpub\.org/.+\.(?:png|jpe?g|gif|webp)$", re.IGNORECASE)


def make_session(token):
    session = requests.Session()
    session.headers["Authorization"] = f"Bearer {token}"
    retry = Retry(total=5, backoff_factor=1, status_forcelist=(429, 500, 502, 503, 504))
    session.mount("https://", HTTPAdapter(max_retries=retry))
    return session


def get(session, url, **params):
    resp = session.get(url, params=params, timeout=60)
    resp.raise_for_status()
    return resp


def get_records(session, base, version, kind):
    """All records of one type, as {id: data}."""
    out, limit = {}, 500
    while True:
        page = get(session, f"{base}/versions/{version}/records", type=kind, limit=limit, offset=len(out)).json()["records"]
        out.update({r["id"]: r["data"] for r in page})
        if len(page) < limit:
            return out


def clean(text):
    return re.sub(r"\s+", " ", text).strip()


def parse_html(html, asset_urls):
    """(abstract, plain text, figure URL) of a rendered article. The abstract is
    the first non-empty paragraph; OECS articles have no formal abstract field."""
    soup = BeautifulSoup(html, "html.parser")
    for duplicate in soup.select(".katex-mathml"):  # hidden second copy of each formula
        duplicate.decompose()
    image_url = None
    for img in soup.find_all("img"):
        src = img.get("src") or ""
        asset = ASSET_RE.search(src)
        url = asset_urls.get(asset.group(1)) if asset else src
        if url and IMAGE_RE.match(url):
            image_url = url
            break
    abstract = next((t for p in soup.find_all("p") if (t := clean(p.get_text()))), "")
    return abstract, clean(soup.get_text(" ")), image_url


def check_against_previous(index):
    """Refuse to replace a good index with a truncated or mismatched one."""
    if not INDEX.exists():
        return
    old = {a["slug"]: a["id"] for a in json.loads(INDEX.read_text())}
    new = {a["slug"]: a["id"] for a in index}
    if len(new) < 0.9 * len(old):
        raise SystemExit(f"Only {len(new)} articles fetched, {len(old)} before. Nothing written.")
    changed = [s for s in old if s in new and old[s] != new[s]]
    if changed:  # ids key the post history and the summaries
        raise SystemExit(f"{len(changed)} article ids changed, e.g. {changed[0]}. Nothing written.")


def main():
    load_dotenv(ROOT / ".secrets")
    token = os.getenv("UNDERLAY_TOKEN")
    if not token:
        raise SystemExit("Missing UNDERLAY_TOKEN in .secrets")

    cfg = json.loads((ROOT / "config.json").read_text())["underlay"]
    base = f"{cfg['base_url']}/api/collections/{cfg['owner']}/{cfg['collection']}"
    session = make_session(token)
    version = get(session, f"{base}/versions/latest").json()["semver"]
    pubs, releases, users, attributions = (
        get_records(session, base, version, kind) for kind in ("Pub", "Release", "User", "PubAttribution")
    )

    releases_by_pub = defaultdict(list)
    for r in releases.values():
        releases_by_pub[r["pubId"]].append(r)
    attributions_by_pub = defaultdict(list)
    for a in attributions.values():
        attributions_by_pub[a["pubId"]].append(a)

    def latest_release(pub_id, pub):
        by_date = sorted(releases_by_pub[pub_id], key=lambda r: r.get("historyKey") or 0)
        return releases.get(pub.get("latestReleaseId")) or (by_date[-1] if by_date else None)

    def build(item):
        pub_id, pub = item
        release = latest_release(pub_id, pub)
        if not (release and release.get("contentFile")):
            return None  # not published
        content = ASSET_RE.search(release["contentFile"]["$asset"]).group(1)
        resp = get(session, f"{base}/assets/{content}")
        resp.encoding = "utf-8"
        asset_urls = {
            m.group(1): a.get("originalUrl")
            for a in release.get("assets") or []
            if (m := ASSET_RE.search(a.get("$asset") or ""))
        }
        abstract, plain_text, image_url = parse_html(resp.text, asset_urls)
        authors = sorted(
            (a for a in attributions_by_pub[pub_id] if a.get("isAuthor")), key=lambda a: a.get("order") or 0
        )
        names = [users.get(a.get("userId"), {}).get("name") or a.get("name") for a in authors]
        doi, slug = pub.get("doi"), pub["slug"]
        return {
            "id": pub_id,
            "slug": slug,
            "title": pub["title"],
            "authors": [n for n in names if n],
            "doi": doi,
            "link": f"https://doi.org/{doi}" if doi else f"https://oecs.mit.edu/pub/{slug}",
            "abstract": abstract,
            "image_url": image_url,
            "plain_text": plain_text,
        }

    with ThreadPoolExecutor(8) as pool:
        records = [r for r in pool.map(build, pubs.items()) if r]
    records.sort(key=lambda r: r["title"].lower())
    index = [{k: r[k] for k in FIELDS} for r in records]
    check_against_previous(index)

    articles_dir = ROOT / "data" / "articles"
    articles_dir.mkdir(parents=True, exist_ok=True)
    for r in records:
        (articles_dir / f"{r['slug']}.json").write_text(json.dumps(r, indent=2, ensure_ascii=False))
    INDEX.write_text(json.dumps(index, indent=2, ensure_ascii=False))
    print(f"Wrote {len(index)} articles to data/index.json (Underlay version {version})")


if __name__ == "__main__":
    main()
