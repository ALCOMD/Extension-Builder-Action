from copy import deepcopy
from io import BytesIO
import json
from pathlib import Path
import sys
import tempfile
import unittest
from zipfile import ZipFile, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools.build_release import build_release
from tools.release_package import CATALOG, MANIFEST, verify
from tools.publish_release import verify_assets


def package(files, reverse=False):
    buffer = BytesIO()
    with ZipFile(buffer, 'w', compression=ZIP_DEFLATED) as archive:
        for path, data in sorted(files.items(), reverse=reverse):
            archive.writestr(path, data if isinstance(data, bytes) else json.dumps(data).encode())
    return buffer.getvalue()


def resource_files():
    return {name: json.loads((ROOT / 'tests/fixture' / name).read_bytes()) for name in (MANIFEST, CATALOG)}


def native_files():
    manifest = resource_files()[MANIFEST]
    manifest.pop('resources')
    targets = {
        'windows-x86_64': 'bin/windows-x86_64/demo.exe',
        'linux-x86_64': 'bin/linux-x86_64/demo',
        'macos-aarch64': 'bin/macos-aarch64/demo',
    }
    manifest['backend'] = {'mode': 'resident', 'targets': targets}
    files = {MANIFEST: manifest, **{path: b'test binary' for path in targets.values()}}
    tool = {
        'name': 'preview', 'title': 'Preview', 'description': 'Read a local preview.',
        'inputSchema': {'type': 'object'}, 'outputSchema': {'type': 'object'}, 'handler': 'preview',
    }
    page = {'id': 'main', 'title': 'Main', 'components': ['text']}
    for section, field, item in (('cli', 'commands', tool), ('mcp', 'tools', tool), ('ui', 'pages', page)):
        path = f'{section}/{field}.json'
        manifest[section] = {field: path}
        files[path] = {'version': 1, field: [deepcopy(item)]}
    return files


class PackageTests(unittest.TestCase):
    def test_combined_package(self):
        files = native_files()
        resources = resource_files()
        files[MANIFEST]['resources'] = resources[MANIFEST]['resources']
        files[CATALOG] = resources[CATALOG]
        self.assertEqual(verify(package(files)).extension_id, files[MANIFEST]['id'])

    def test_repacking_changes_the_archive_digest_only(self):
        for files in (resource_files(), native_files()):
            first, second = verify(package(files)), verify(package(files, reverse=True))
            self.assertEqual(first.package_digest, second.package_digest)
            self.assertNotEqual(first.archive_sha256, second.archive_sha256)

    def test_interrupted_replacement_never_exposes_a_mixed_set(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / MANIFEST
            original, candidate = root / 'original', root / 'candidate'
            for path, data in resource_files().items():
                output = root / path
                output.parent.mkdir(parents=True, exist_ok=True)
                output.write_text(json.dumps(data), encoding='utf-8')
            build_release('v0.1.0', original, source)
            snapshot = {path.name: path.read_bytes() for path in original.iterdir()}
            manifest = json.loads(source.read_bytes())
            manifest['displayName'] = 'Replacement'
            source.write_text(json.dumps(manifest), encoding='utf-8')
            build_release('v0.1.0', candidate, source)
            for suffix in ('*.alcomdextension', '*.package.json'):
                item = next(candidate.glob(suffix))
                (original / item.name).write_bytes(item.read_bytes())
                with self.assertRaises(ValueError):
                    verify_assets('v0.1.0', original)
            for name, raw in snapshot.items():
                (original / name).write_bytes(raw)
            verify_assets('v0.1.0', original)
            self.assertEqual(verify_assets('v0.1.0', candidate)[0], 'Replacement')

    def test_native_build_and_verify(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for path, data in native_files().items():
                output = root / path
                output.parent.mkdir(parents=True, exist_ok=True)
                output.write_bytes(data if isinstance(data, bytes) else json.dumps(data).encode())
            assets = root / 'assets'
            build_release('v0.1.0', assets, root / MANIFEST, 'demo')
            _, paths, _ = verify_assets('v0.1.0', assets)
            self.assertIn('demo-0.1.0.alcomdextension', paths)

    def test_resource_layout_excludes_undeclared_payloads(self):
        files = resource_files()
        for extra in ({'bin/linux-x86_64/entry': b'entry'}, {'resources/extra': b'unlisted'}):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                verify(package(files | extra))
        for resources in (
            {'repositories': [], 'templates': []},
            {'repositories': files[CATALOG]['repositories'] * 2, 'templates': []},
            {'repositories': [{'key': 'repo', 'url': 'http://example.test'}], 'templates': []},
            {'repositories': [], 'templates': [{'key': 'asset', 'archive': 'resources/templates/a.alcomdtemplate'}]},
        ):
            with self.subTest(resources=resources), self.assertRaises(ValueError):
                verify(package(files | {CATALOG: resources}))
        files[MANIFEST]['ui'] = {'pages': 'ui/pages.json'}
        with self.assertRaises(ValueError):
            verify(package(files))

    def test_rejects_missing_targets_undeclared_platforms_and_invalid_catalogs(self):
        for change in (
            lambda f: f.pop('bin/macos-aarch64/demo'),
            lambda f: f.update({'bin/other/demo': b'unsupported'}),
            lambda f: f[MANIFEST]['backend'].update(mode='invalid'),
            lambda f: f[MANIFEST]['backend']['targets'].update({'windows-x86_64': 'bin/linux-x86_64/demo'}),
            lambda f: f['ui/pages.json']['pages'][0].update(components=['text', 'text']),
            lambda f: f['cli/commands.json']['commands'][0].update(inputSchema={'type': 'string'}),
            lambda f: f['mcp/tools.json']['tools'][0].update(name='Invalid!'),
            lambda f: f['mcp/tools.json']['tools'][0]['inputSchema'].update(properties={
                'idempotency_key': {'type': 'string'},
            }),
        ):
            files = native_files()
            change(files)
            with self.subTest(change=change), self.assertRaises(ValueError):
                verify(package(files))
