"""Unit tests for ru-geodata builder."""

from __future__ import annotations

import ipaddress
import json
import tempfile
import unittest
from pathlib import Path

import build as builder
import geodat


def _geosite(tags: dict[str, list[tuple[str, str]]]) -> bytes:
    return geodat.write(
        (tag, [geodat.domain_record(kind, value) for kind, value in names], b"")
        for tag, names in tags.items()
    )


def _cidr(network: str) -> bytes:
    net = ipaddress.ip_network(network)
    return geodat._length_delimited(1, net.network_address.packed) + bytes([2 << 3]) + geodat._encode_varint(net.prefixlen)


def _upstream(overrides: dict | None = None) -> dict[str, bytes]:
    site: dict[str, dict[str, list[tuple[str, str]]]] = {}
    for parts in builder.GEOSITE_SOURCES.values():
        for url, tag in parts:
            site.setdefault(url, {})[tag] = [("domain", f"{tag}.example")]
    site[builder.RUNETFREEDOM_GEOSITE]["category-ru"] = [("domain", "ru"), ("domain", "vk.com")]
    site[builder.ROSCOMVPN_GEOSITE]["apple"] = [("domain", "gs.apple.com")]
    site[builder.RUNETFREEDOM_GEOSITE]["ru-blocked"] = [
        ("domain", "tvrain.ru"),
        ("full", "x.vk.com"),
        ("domain", "instagram.com"),
        ("domain", "apple.com"),
        ("keyword", "casino"),
    ]
    for (url, tag), names in (overrides or {}).items():
        site[url][tag] = names
    files = {url: _geosite(tags) for url, tags in site.items()}
    files[builder.ROSCOMVPN_GEOIP] = geodat.write(
        [
            ("private", [_cidr("10.0.0.0/8")], b""),
            ("direct", [_cidr("77.88.0.0/18"), _cidr("5.255.255.0/24")], b""),
        ]
    )
    return files


class BuildTests(unittest.TestCase):
    def test_covers_all_required_tags_and_is_deterministic(self):
        files = _upstream()
        built = builder.build(lambda url: files[url])
        self.assertEqual(set(built.tags["geosite"]), builder.required_geosite_tags())
        self.assertEqual(set(built.tags["geoip"]), builder.required_geoip_tags())
        self.assertEqual(built.version, builder.build(lambda url: files[url]).version)

    def test_blocked_overlap_filters_non_direct_domains(self):
        files = _upstream()
        built = builder.build(lambda url: files[url])
        blocked = geodat.read_entries(built.geosite, [builder.BLOCKED_TAG])[builder.BLOCKED_TAG]
        names = [geodat.domain(record) for record in blocked.records]
        self.assertEqual(names, [("domain", "tvrain.ru"), ("full", "x.vk.com"), ("keyword", "casino")])

    def test_deduplicates_merged_tags(self):
        files = _upstream(
            {
                (builder.ROSCOMVPN_GEOSITE, "whitelist"): [("domain", "sber.ru"), ("domain", "2ip.ru")],
                (builder.ROSCOMVPN_GEOSITE, "category-ru"): [("domain", "2ip.ru"), ("domain", "ipify.org")],
            }
        )
        built = builder.build(lambda url: files[url])
        entry = geodat.read_entries(built.geosite, ["ru-whitelist"])["ru-whitelist"]
        self.assertEqual([geodat.domain(r)[1] for r in entry.records], ["sber.ru", "2ip.ru", "ipify.org"])

    def test_refuses_missing_or_empty_tags(self):
        for broken in (
            {(builder.ROSCOMVPN_GEOSITE, "whitelist"): []},
            {(builder.RUNETFREEDOM_GEOSITE, "ru-blocked"): [("domain", "instagram.com")]},
        ):
            files = _upstream(broken)
            with self.assertRaises(builder.GeodataBuildError):
                builder.build(lambda url: files[url])

    def test_write_dist_emits_manifest_and_files(self):
        files = _upstream()
        built = builder.build(lambda url: files[url])
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            manifest = builder.write_dist(built, out)
            parsed = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(parsed, manifest)
            self.assertEqual((out / "geosite.dat").read_bytes(), built.geosite)
            self.assertEqual((out / "geoip.dat").read_bytes(), built.geoip)
            self.assertEqual(parsed["version"], built.version)
            self.assertEqual(parsed["files"]["geosite.dat"]["bytes"], len(built.geosite))
            self.assertEqual(parsed["files"]["geoip.dat"]["bytes"], len(built.geoip))


if __name__ == "__main__":
    unittest.main()
