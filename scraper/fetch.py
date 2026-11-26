"""HTTP access to MNRE's CMS, with an optional replay mode for offline tests."""
import json
import time
from pathlib import Path
from urllib.parse import quote

import requests

from . import config


class FetchError(RuntimeError):
    pass


class Fetcher:
    """Fetches from the live site, or from a replay directory.

    Replay directory layout: an ``index.json`` mapping URL -> file name.
    """

    def __init__(self, replay_dir: str | None = None):
        self.replay_dir = Path(replay_dir) if replay_dir else None
        self.index = {}
        if self.replay_dir:
            self.index = json.loads((self.replay_dir / "index.json").read_text())
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": config.USER_AGENT, "Accept": "*/*"})

    def get_bytes(self, url: str, tries: int = 3) -> bytes:
        if self.replay_dir:
            name = self.index.get(url)
            if not name:
                raise FetchError(f"Replay: no file for {url}")
            return (self.replay_dir / name).read_bytes()
        last = None
        for attempt in range(1, tries + 1):
            try:
                r = self.session.get(url, timeout=60)
                if r.status_code == 200:
                    return r.content
                last = f"HTTP {r.status_code}"
            except requests.RequestException as e:  # network, DNS, TLS
                last = f"{type(e).__name__}: {e}"
            time.sleep(5 * attempt)
        raise FetchError(f"GET {url} failed after {tries} tries ({last})")

    def get_json(self, url: str):
        raw = self.get_bytes(url)
        try:
            return json.loads(raw), raw
        except json.JSONDecodeError as e:
            raise FetchError(f"{url} did not return JSON ({e}); first bytes: {raw[:120]!r}")


def post_url(post_id: int) -> str:
    return f"{config.CMS}/post-page/post?id={post_id}"


def page_lookup_url() -> str:
    return f"{config.CMS}/wp/v2/documents?slug={config.PAGE_SLUG}&_fields=id,slug"


def search_url() -> str:
    return f"{config.CMS}/wp/v2/search?search={quote(config.STATE_DOC_SEARCH)}&per_page=100&subtype=any"
