"""Build and validate merged geosite.dat, geoip.dat, and manifest.json."""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

import geodat

logger = logging.getLogger(__name__)

ROSCOMVPN_GEOSITE = "https://github.com/hydraponique/roscomvpn-geosite/releases/latest/download/geosite.dat"
ROSCOMVPN_GEOIP = "https://github.com/hydraponique/roscomvpn-geoip/releases/latest/download/geoip.dat"
RUNETFREEDOM_GEOSITE = "https://github.com/runetfreedom/russia-v2ray-rules-dat/releases/latest/download/geosite.dat"

BLOCKED_TAG = "ru-blocked"

DIRECT_SITES = (
    "private",
    "category-ru",
    "ru-available-only-inside",
    "ru-whitelist",
    "apple",
    "microsoft",
    "steam",
    "epicgames",
    "riot",
    "faceit",
    "escapefromtarkov",
    "twitch",
    "pinterest",
)

PROXY_SITES = (
    BLOCKED_TAG,
    "youtube",
    "google-play",
    "telegram",
    "meta",
    "discord",
    "twitter",
)

BLOCK_SITES = (
    "win-spy",
    "torrent",
)

DIRECT_IPS = ("private", "direct")

GEOSITE_SOURCES: dict[str, tuple[tuple[str, str], ...]] = {
    "private": ((ROSCOMVPN_GEOSITE, "private"),),
    "category-ru": ((RUNETFREEDOM_GEOSITE, "category-ru"),),
    "ru-available-only-inside": ((RUNETFREEDOM_GEOSITE, "ru-available-only-inside"),),
    "ru-whitelist": ((ROSCOMVPN_GEOSITE, "whitelist"), (ROSCOMVPN_GEOSITE, "category-ru")),
    "apple": ((ROSCOMVPN_GEOSITE, "apple"),),
    "microsoft": ((ROSCOMVPN_GEOSITE, "microsoft"),),
    "steam": ((ROSCOMVPN_GEOSITE, "steam"),),
    "epicgames": ((ROSCOMVPN_GEOSITE, "epicgames"),),
    "riot": ((ROSCOMVPN_GEOSITE, "riot"),),
    "faceit": ((ROSCOMVPN_GEOSITE, "faceit"),),
    "escapefromtarkov": ((ROSCOMVPN_GEOSITE, "escapefromtarkov"),),
    "twitch": ((ROSCOMVPN_GEOSITE, "twitch"),),
    "pinterest": ((ROSCOMVPN_GEOSITE, "pinterest"),),
    "youtube": ((ROSCOMVPN_GEOSITE, "youtube"),),
    "google-play": ((ROSCOMVPN_GEOSITE, "google-play"),),
    "telegram": ((ROSCOMVPN_GEOSITE, "telegram"),),
    "meta": ((RUNETFREEDOM_GEOSITE, "meta"),),
    "discord": ((RUNETFREEDOM_GEOSITE, "discord"),),
    "twitter": ((RUNETFREEDOM_GEOSITE, "twitter"),),
    "win-spy": ((ROSCOMVPN_GEOSITE, "win-spy"),),
    "torrent": ((ROSCOMVPN_GEOSITE, "torrent"),),
}
BLOCKED_SOURCE = (RUNETFREEDOM_GEOSITE, "ru-blocked")
GEOIP_SOURCES: dict[str, tuple[str, str]] = {
    "private": (ROSCOMVPN_GEOIP, "private"),
    "direct": (ROSCOMVPN_GEOIP, "direct"),
}

_VERSION_LENGTH = 16
_DOWNLOAD_TIMEOUT = 120.0
_DOWNLOAD_RETRIES = 3


class GeodataBuildError(RuntimeError):
    """The upstream lists cannot produce valid geo files."""


@dataclass(frozen=True)
class GeodataBuild:
    version: str
    geosite: bytes
    geoip: bytes
    tags: dict[str, list[str]]
    sources: dict[str, str]


def required_geosite_tags() -> set[str]:
    return set(DIRECT_SITES) | set(PROXY_SITES) | set(BLOCK_SITES)


def required_geoip_tags() -> set[str]:
    return set(DIRECT_IPS)


def download(url: str) -> bytes:
    last_error: Exception | None = None
    for attempt in range(1, _DOWNLOAD_RETRIES + 1):
        req = urllib.request.Request(url, headers={"User-Agent": "ru-geodata-builder/1.0"})
        try:
            with urllib.request.urlopen(req, timeout=_DOWNLOAD_TIMEOUT) as resp:
                return resp.read()
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last_error = exc
            if attempt < _DOWNLOAD_RETRIES:
                time.sleep(2 ** attempt)
    raise GeodataBuildError(f"{url}: {last_error}") from last_error


def blocked_overlap(blocked: geodat.Entry, direct: list[geodat.Entry]) -> list[bytes]:
    suffixes: set[str] = set()
    full: set[str] = set()
    keywords: list[str] = []
    patterns: list[re.Pattern[str]] = []
    for entry in direct:
        for record in entry.records:
            kind, value = geodat.domain(record)
            if kind == "domain":
                suffixes.add(value)
            elif kind == "full":
                full.add(value)
            elif kind == "keyword":
                keywords.append(value)
            elif kind == "regexp":
                try:
                    patterns.append(re.compile(value))
                except re.error:
                    logger.warning("Skipping uncompilable direct regexp: %r", value)

    def matched(name: str) -> bool:
        labels = name.split(".")
        return (
            any(".".join(labels[i:]) in suffixes for i in range(len(labels)))
            or name in full
            or any(keyword in name for keyword in keywords)
            or any(pattern.search(name) for pattern in patterns)
        )

    kept = []
    for record in blocked.records:
        kind, value = geodat.domain(record)
        if kind not in ("domain", "full") or matched(value):
            kept.append(record)
    return kept


def build(fetch: Callable[[str], bytes] = download) -> GeodataBuild:
    wanted: dict[str, set[str]] = {}
    for parts in GEOSITE_SOURCES.values():
        for url, tag in parts:
            wanted.setdefault(url, set()).add(tag)
    wanted.setdefault(BLOCKED_SOURCE[0], set()).add(BLOCKED_SOURCE[1])
    for url, tag in GEOIP_SOURCES.values():
        wanted.setdefault(url, set()).add(tag)

    sources: dict[str, str] = {}
    tables: dict[str, dict[str, geodat.Entry]] = {}
    for url, tags in wanted.items():
        try:
            data = fetch(url)
            tables[url] = geodat.read_entries(data, tags)
        except (GeodataBuildError, geodat.GeoFileError) as exc:
            raise GeodataBuildError(f"{url}: {exc}") from exc
        sources[url] = hashlib.sha256(data).hexdigest()

    def pick(url: str, tag: str) -> geodat.Entry:
        entry = tables[url].get(tag)
        if entry is None or not entry.records:
            raise GeodataBuildError(f"{url}: tag {tag!r} is missing or empty")
        return entry

    site: dict[str, list[geodat.Entry]] = {
        tag: [pick(url, source_tag) for url, source_tag in parts] for tag, parts in GEOSITE_SOURCES.items()
    }
    unsourced = required_geosite_tags() - set(site) - {BLOCKED_TAG}
    if unsourced:
        raise GeodataBuildError(f"no source for geosite tags {sorted(unsourced)}")
    direct = [entry for tag in DIRECT_SITES for entry in site[tag]]
    blocked = blocked_overlap(pick(*BLOCKED_SOURCE), direct)
    if not blocked:
        raise GeodataBuildError("the blocked list catches nothing the direct lists do")

    site_entries = [
        (tag, list(dict.fromkeys(record for entry in entries for record in entry.records)), b"")
        for tag, entries in site.items()
    ]
    site_entries.append((BLOCKED_TAG, blocked, b""))

    ip_entries = []
    for tag, (url, source_tag) in GEOIP_SOURCES.items():
        entry = pick(url, source_tag)
        ip_entries.append((tag, entry.records, entry.extra))

    geosite = geodat.write(site_entries)
    geoip = geodat.write(ip_entries)

    # Round-trip verification of serialized output before publishing.
    read_site = geodat.read_entries(geosite, required_geosite_tags())
    missing_site = [t for t in sorted(required_geosite_tags()) if t not in read_site or not read_site[t].records]
    if missing_site:
        raise GeodataBuildError(f"serialized geosite.dat missing/empty tags: {missing_site}")
    read_ip = geodat.read_entries(geoip, required_geoip_tags())
    missing_ip = [t for t in sorted(required_geoip_tags()) if t not in read_ip or not read_ip[t].records]
    if missing_ip:
        raise GeodataBuildError(f"serialized geoip.dat missing/empty tags: {missing_ip}")

    version = hashlib.sha256(geosite + b"\0" + geoip).hexdigest()[:_VERSION_LENGTH]
    return GeodataBuild(
        version=version,
        geosite=geosite,
        geoip=geoip,
        tags={"geosite": sorted(tag for tag, _, _ in site_entries), "geoip": sorted(GEOIP_SOURCES)},
        sources=sources,
    )


def write_dist(built: GeodataBuild, out_dir: Path, *, built_at: datetime | None = None) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    ts = (built_at or datetime.now(timezone.utc)).replace(microsecond=0).isoformat().replace("+00:00", "Z")

    (out_dir / "geosite.dat").write_bytes(built.geosite)
    (out_dir / "geoip.dat").write_bytes(built.geoip)

    manifest = {
        "version": built.version,
        "built_at": ts,
        "tags": built.tags,
        "files": {
            "geosite.dat": {
                "bytes": len(built.geosite),
                "sha256": hashlib.sha256(built.geosite).hexdigest(),
            },
            "geoip.dat": {
                "bytes": len(built.geoip),
                "sha256": hashlib.sha256(built.geoip).hexdigest(),
            },
        },
        "sources": built.sources,
    }
    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description="Build and validate geosite.dat and geoip.dat")
    parser.add_argument("--out", type=Path, default=Path("dist"), help="Output directory")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    built = build()
    manifest = write_dist(built, args.out)
    logger.info(
        "Built version=%s geosite=%dB geoip=%dB",
        manifest["version"],
        manifest["files"]["geosite.dat"]["bytes"],
        manifest["files"]["geoip.dat"]["bytes"],
    )


if __name__ == "__main__":
    main()
