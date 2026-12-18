import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import call, patch
from zipfile import ZipFile


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import publish_release as publisher


REPOSITORY = "example/extension"
TAG = "v1.2.3"
REVISION = "1" * 40
RELEASE = f"repos/{REPOSITORY}/releases/42"
RELEASES = f"repos/{REPOSITORY}/releases?per_page=100"
REF = f"repos/{REPOSITORY}/git/ref/tags/{TAG}"


class PublishReleaseTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.manifest = self.directory / "extension-1.2.3.package.json"
        self.archive = self.directory / "extension-1.2.3.alcomdextension"
        self.manifest.write_bytes(json.dumps({
            "schema": 1, "api": 1, "id": "dev.example.extension",
            "displayName": "Demo", "version": "1.2.3", "license": "MIT",
            "author": {"name": "Example", "email": "author@example.test"},
            "resources": {"catalog": "resources/catalog.json"},
        }).encode("utf-8"))
        with ZipFile(self.archive, "w") as archive:
            archive.writestr("package.json", self.manifest.read_bytes())
            archive.writestr("resources/catalog.json", json.dumps({
                "repositories": [{"key": "example", "url": "https://example.test/repo.json"}],
                "templates": [],
            }))
        self.checksums = self.directory / "SHA256SUMS.txt"
        self.write_checksums()
        self.assets = [
            {"name": path.name, "size": path.stat().st_size, "state": "uploaded",
             "digest": "sha256:" + publisher.sha256(path)}
            for path in self.directory.iterdir()
        ]
        self.release = {
            "id": 42, "tag_name": TAG, "draft": False, "prerelease": False,
            "author": {"login": "github-actions[bot]"}, "assets": self.assets,
            "html_url": f"https://github.com/{REPOSITORY}/releases/tag/{TAG}",
        }
        self.env = {
            "GITHUB_EVENT_NAME": "push", "GITHUB_REF": f"refs/tags/{TAG}",
            "GITHUB_SHA": REVISION, "GITHUB_REPOSITORY": REPOSITORY,
        }

    def write_checksums(self):
        self.checksums.write_text(
            "".join(f"{publisher.sha256(path)}  {path.name}\n" for path in (self.archive, self.manifest)),
            encoding="ascii",
        )

    def fake_github(self, responses):
        def reply(*args):
            if args[0] != "api":
                return ""
            values = responses[args[1]]
            return json.dumps(values.pop(0))
        return patch.object(publisher, "gh", side_effect=reply)

    def publish(self, revision=REVISION):
        with contextlib.redirect_stdout(io.StringIO()):
            with patch.object(publisher, "release_notes", return_value="Changes"):
                publisher.publish(TAG, self.directory.resolve(), revision)

    def test_preview_only_checks_package_and_checksums(self):
        with patch.object(publisher, "gh") as github, patch.object(sys, "argv", [
            "publish_release.py", "verify", "--tag", TAG, "--assets", str(self.directory),
        ]), contextlib.redirect_stdout(io.StringIO()):
            publisher.main()
        github.assert_not_called()

    def test_rejects_version_mismatch_and_noncanonical_tag(self):
        data = self.manifest.read_bytes()
        for tag in ("1.2.3", "v01.2.3", "v1.2.3-beta", "v1.2.4"):
            with self.subTest(tag=tag), self.assertRaises(ValueError):
                publisher.manifest_for(tag, data)

    def test_rejects_bad_hash_and_a_different_package_manifest(self):
        self.manifest.write_bytes(self.manifest.read_bytes() + b" ")
        with self.assertRaisesRegex(ValueError, "SHA256SUMS"):
            publisher.verify_assets(TAG, self.directory)
        self.write_checksums()
        with self.assertRaisesRegex(ValueError, "same root package.json"):
            publisher.verify_assets(TAG, self.directory)

    def test_never_publishes_from_a_preview_or_branch(self):
        for changed in ({"GITHUB_EVENT_NAME": "workflow_dispatch"}, {"GITHUB_REF": "refs/heads/main"}):
            with self.subTest(changed=changed), patch.dict(os.environ, self.env | changed, clear=True):
                with patch.object(publisher, "gh") as github, self.assertRaisesRegex(ValueError, "tag-push"):
                    self.publish()
                github.assert_not_called()

    def test_creates_draft_and_verifies_assets_before_publishing_and_dispatching(self):
        draft = self.release | {"draft": True}
        ref = {"object": {"type": "commit", "sha": REVISION}}
        responses = {
            REF: [ref, ref], f"repos/{REPOSITORY}": [{"default_branch": "trunk"}],
            RELEASES: [[[]], [[draft]]], RELEASE: [draft, self.release],
        }
        with patch.dict(os.environ, self.env, clear=True), self.fake_github(responses) as github:
            self.publish()
        writes = [entry for entry in github.call_args_list
                  if entry.args[0] != "api" or "--method" in entry.args]
        self.assertEqual(writes, [
            call("release", "create", TAG, "--repo", REPOSITORY, "--verify-tag", "--target", REVISION,
                 "--draft", "--notes", "Changes", "--title", f"Demo {TAG}",
                 *map(str, sorted(self.directory.resolve().iterdir()))),
            call("api", RELEASE, "--method", "PATCH", "-F", "draft=false"),
            call("workflow", "run", "build-listing.yml", "--repo", REPOSITORY, "--ref", "trunk"),
        ])

    def test_reuses_identical_public_release_and_refreshes_pages(self):
        responses = {
            REF: [{"object": {"type": "commit", "sha": REVISION}}],
            f"repos/{REPOSITORY}": [{"default_branch": "main"}],
            RELEASES: [[[self.release]]],
        }
        with patch.dict(os.environ, self.env, clear=True), self.fake_github(responses) as github:
            self.publish()
        self.assertEqual([entry for entry in github.call_args_list if entry.args[0] != "api"], [
            call("workflow", "run", "build-listing.yml", "--repo", REPOSITORY, "--ref", "main"),
        ])

    def test_resumes_the_actions_draft_without_overwriting_existing_assets(self):
        missing = self.assets[0]["name"]
        draft = self.release | {"draft": True}
        incomplete = draft | {"assets": self.assets[1:]}
        ref = {"object": {"type": "commit", "sha": REVISION}}
        responses = {
            REF: [ref, ref], f"repos/{REPOSITORY}": [{"default_branch": "main"}],
            RELEASES: [[[incomplete]]], RELEASE: [draft, self.release],
        }
        with patch.dict(os.environ, self.env, clear=True), self.fake_github(responses) as github:
            self.publish()
        self.assertIn(call("release", "upload", TAG, "--repo", REPOSITORY,
                           str(self.directory.resolve() / missing)), github.call_args_list)

    def test_refuses_existing_conflict_or_manual_draft(self):
        bad_asset = self.assets[0] | {"digest": "sha256:" + "0" * 64}
        for release in (
            self.release | {"assets": [bad_asset, *self.assets[1:]]},
            self.release | {"draft": True, "author": {"login": "maintainer"}},
        ):
            responses = {
                REF: [{"object": {"type": "commit", "sha": REVISION}}],
                f"repos/{REPOSITORY}": [{"default_branch": "main"}],
                RELEASES: [[[release]]],
            }
            with patch.dict(os.environ, self.env, clear=True), self.fake_github(responses) as github:
                with self.assertRaises(ValueError):
                    self.publish()
            self.assertTrue(all(entry.args[0] == "api" for entry in github.call_args_list))

    def test_checks_the_commit_behind_an_annotated_tag(self):
        annotation = "2" * 40
        responses = {
            REF: [{"object": {"type": "tag", "sha": annotation}}] * 3,
            f"repos/{REPOSITORY}/git/tags/{annotation}": [
                {"object": {"type": "commit", "sha": REVISION}}] * 3,
        }
        with self.fake_github(responses):
            self.assertEqual(publisher.require_tag_revision(REPOSITORY, TAG, annotation), REVISION)
            self.assertEqual(publisher.require_tag_revision(REPOSITORY, TAG, REVISION), REVISION)
            with self.assertRaisesRegex(ValueError, "does not point"):
                publisher.require_tag_revision(REPOSITORY, TAG, "0" * 40)


if __name__ == "__main__":
    unittest.main()
