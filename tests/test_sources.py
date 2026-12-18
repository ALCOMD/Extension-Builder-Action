"""Check single-source routing, cross-source merges and publication invariants."""

import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from build_listing import Entry, load_config, make_directory, read_index
from publish_release import release_notes
from site_fingerprint import prepare_site
from test_directory import archive, SETTINGS


class SourceTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        config = self.root / "source.json"
        config.write_text(json.dumps(SETTINGS), encoding="utf-8")
        self.listing, entries = load_config(config)
        self.repo = entries[0]
        self.direct = Entry(self.repo.id, None, "https://owner.example/index.json")
        self.assets = [("v1.0.0", "https://example.org/a", archive(self.repo.id, "1.0.0"))]
        _, indexes = make_directory(self.listing, [self.repo], lambda _: self.assets)
        self.index = indexes[self.repo.source_path]
        self.versions = self.index["packages"][self.repo.id]["versions"]

    def build(self, *entries):
        return make_directory(self.listing, entries, lambda _: self.assets,
                              lambda _: json.dumps(self.index).encode())

    def test_external_source_is_not_rehosted(self):
        data, indexes = self.build(self.direct)
        self.assertEqual(indexes, {})
        self.assertEqual(data["extensions"][0]["sourceUrl"], self.direct.source)

    def test_identical_version_is_coalesced(self):
        for entries in [(self.repo, self.direct), (self.direct, self.repo)]:
            data, indexes = self.build(*entries)
            self.assertEqual(indexes, {self.repo.source_path: self.index})
            self.assertEqual(len(data["extensions"]), 1)

    def test_merge_routes_to_local_index(self):
        self.versions["2.0.0"] = dict(self.versions["1.0.0"], url="https://example.org/b")
        data, indexes = self.build(self.direct, self.repo)
        row, = data["extensions"]
        self.assertEqual(row["version"], "2.0.0")
        self.assertEqual(row["sourceUrl"], self.listing.site_url + self.repo.source_path)
        self.assertEqual(indexes[self.repo.source_path], self.index)

    def test_repeated_identical_asset(self):
        self.assets *= 2
        _, indexes = self.build(self.repo)
        self.assertEqual(indexes[self.repo.source_path], self.index)

    def test_conflicts_are_fatal_in_either_order(self):
        for key, value in [("url", "https://different.org/a"), ("zipSHA256", "a" * 64),
                           ("displayName", "Different")]:
            with patch.dict(self.versions["1.0.0"], {key: value}):
                for order in [(self.direct, self.repo), (self.repo, self.direct)]:
                    with self.assertRaisesRegex(ValueError, "Conflicting manifests"):
                        self.build(*order)

    def test_filtered_external_source_is_hosted_locally(self):
        self.versions["2.0.0-rc.1"] = dict(self.versions["1.0.0"], url="https://example.org/b")
        filtered = Entry(self.repo.id, None, self.direct.source, stable_only=True)
        data, indexes = self.build(filtered)
        self.assertEqual(data["extensions"][0]["sourceUrl"], self.listing.site_url + self.repo.source_path)
        self.assertEqual(list(indexes[self.repo.source_path]["packages"][self.repo.id]["versions"]), ["1.0.0"])

    def test_strict_source(self):
        for key, value in [("url", "http://example.org/"), ("zipSHA256", "A" * 64),
                           ("apiMajor", True), ("extra", 0), ("description", "")]:
            with patch.dict(self.versions["1.0.0"], {key: value}), self.assertRaises(ValueError):
                self.build(self.direct)
        for raw in [b'{"packages":{},"packages":{}}', b' ' * (1024 ** 2 + 1)]:
            with self.assertRaises(ValueError):
                read_index(self.direct, raw)
        with patch.dict(self.index["packages"], {"extra": {}}), self.assertRaises(ValueError):
            self.build(self.direct)
        with patch.dict(self.versions, {f"0.0.{i}": self.versions["1.0.0"] for i in range(256)}):
            with self.assertRaises(ValueError):
                self.build(self.direct)

    def test_scheduled_refresh(self):
        site = self.root / "site"
        site.mkdir()
        self.assertTrue(prepare_site(site, False))
        with patch("site_fingerprint.fetch", return_value=(site / "site.sha256").read_bytes()):
            self.assertFalse(prepare_site(site, True))
            self.assertTrue(prepare_site(site, False))
            (site / "index.html").write_text("changed")
            self.assertTrue(prepare_site(site, True))

    def test_notes_are_scoped_to_tag(self):
        path = self.root / "CHANGELOG.md"
        path.write_text("## [1.2.3]\n\n### Added\n\n- One\n\n## [1.0.0]\n\n- Two\n\n[1.0.0]: https://example.org")
        self.assertEqual(release_notes("1.2.3", path), "### Added\n\n- One")
        self.assertEqual(release_notes("1.0.0", path), "- Two")
        with self.assertRaises(ValueError):
            release_notes("1.0.1", path)
