import base64
from copy import deepcopy
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from urllib.parse import parse_qs, urlsplit
import unittest
from unittest.mock import Mock, patch
import zipfile


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
from build_listing import main, build_source, catalog_assets, load_config, local_assets, make_directory, render_page, write_output
from github_releases import github_assets
from release_package import (
    LICENSE, MANIFEST, MAX_ARCHIVE_BYTES, MAX_ENTRY_BYTES, MAX_EXPANSION_RATIO, MAX_TOTAL_BYTES, verify,
)


SETTINGS = {
    'name': 'Example & directory',
    'description': 'Browse <extensions>',
    'author': {'name': 'Example Publisher', 'url': 'https://example.invalid/'},
    'siteUrl': 'https://example.invalid/listing/',
    'githubRepos': [
        {'id': 'test.example.one'},
        {'id': 'test.example.two'},
    ],
}


def archive(extension_id, version, api=1, publisher='Example', extra_path=None,
            manifest_path=MANIFEST, manifest_bytes=None, display=None, omit_license=False):
    manifest = {
        'schema': 1,
        'id': extension_id,
        'displayName': extension_id,
        'version': version,
        'api': api,
        'author': {'name': publisher, 'email': 'author@example.test'},
        'license': 'MIT OR Apache-2.0',
        'backend': {'mode': 'on_demand', 'targets': {'linux-x86_64': 'bin/linux-x86_64/entry'}},
        **(display or {}),
    }
    if omit_license:
        del manifest['license']
    if manifest_bytes is None:
        manifest_bytes = json.dumps(manifest).encode('utf-8')
    files = {manifest_path: manifest_bytes, 'bin/linux-x86_64/entry': b'fixture'}
    if extra_path is not None:
        files[extra_path] = b'supplementary file'
    output = io.BytesIO()
    with zipfile.ZipFile(output, 'w') as package:
        for path, raw in files.items():
            package.writestr(path, raw)
    return output.getvalue()


class DirectoryTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.config = self.root / 'source.json'
        self.settings = deepcopy(SETTINGS)
        self.write_config()

    def write_config(self):
        self.config.write_text(json.dumps(self.settings), encoding='utf-8')

    def test_directory_keeps_each_extension_source_independent(self):
        listing, entries = load_config(self.config)
        records = [
            (entries[0].id, '1.0.0', 1, 'First publisher'),
            (entries[0].id, '2.0.0-beta.2', 1, 'Updated publisher'),
            (entries[0].id, '3.0.0', 1, 'Updated publisher'),
            (entries[1].id, '1.0.0', 1, 'Second publisher'),
        ]
        catalog = []
        for extension_id, version, api, publisher in records:
            name = f'{extension_id}-{version}.alcomdextension'
            (self.root / name).write_bytes(archive(extension_id, version, api, publisher))
            catalog.append({
                'extension_id': extension_id, 'path': name, 'tag': 'v' + version,
                'url': f'https://example.invalid/packages/{name}',
            })
        catalog_file = self.root / 'assets.json'
        catalog_file.write_text(json.dumps(catalog), encoding='utf-8')
        by_id = catalog_assets(catalog_file, entries)
        page_data, sources = make_directory(listing, entries, lambda entry: local_assets(by_id[entry.id]))
        self.assertEqual([row['id'] for row in page_data['extensions']], [entry.id for entry in entries])
        self.assertEqual(len(sources), 2)
        self.assertEqual(set(sources), {f'{entry.id}/index.json' for entry in entries})
        first, second = page_data['extensions']
        self.assertEqual(first['version'], '3.0.0')
        self.assertEqual(first['downloadUrl'], catalog[2]['url'])
        self.assertEqual(first['author']['name'], 'Updated publisher')
        self.assertEqual(second['author']['name'], 'Second publisher')
        for entry, row in zip(entries, page_data['extensions'], strict=True):
            index = sources[entry.source_path]
            self.assertEqual(index['format'], 'alcomd-extension-source-v1')
            self.assertEqual(set(index['packages']), {entry.id})
            package = index['packages'][entry.id]
            self.assertEqual(set(package), {'versions'})
            for version, metadata in package['versions'].items():
                blob = (self.root / f'{entry.id}-{version}.alcomdextension').read_bytes()
                self.assertEqual(metadata['zipSHA256'], hashlib.sha256(blob).hexdigest())
                self.assertEqual(metadata['displayName'], entry.id)
            self.assertEqual(row['sourceUrl'], listing.site_url + entry.source_path)
            self.assertEqual(parse_qs(urlsplit(row['installUrl']).query), {'url': [row['sourceUrl']]})
        self.assertEqual(list(sources[entries[0].source_path]['packages'][entries[0].id]['versions']), ['3.0.0', '2.0.0-beta.2', '1.0.0'])
        site = self.root / 'site'
        site.mkdir()
        (site / 'listing.js').write_text('console.log(listing.name);\n', encoding='utf-8')
        (site / 'index.html').write_text(
            '<title>$listing_name</title><script type="module" src="app.js"></script>'
            '$asset_banner $listing_description $publisher <noscript><ul>$noscript_install_links</ul></noscript>',
            encoding='utf-8',
        )
        view = self.root / 'output'
        write_output(view, listing, page_data, sources, site)
        rendered = (view / 'index.html').read_text(encoding='utf-8')
        self.assertIn('Example &amp; directory', rendered)
        self.assertIn('Browse &lt;extensions&gt;', rendered)
        for row in (first, second):
            self.assertIn(f'<li><a href="{row["installUrl"]}">', rendered)
            self.assertIn(f'<a href="{row["downloadUrl"]}">Download extension</a>', rendered)
        self.assertEqual(json.loads((view / 'index.json').read_bytes()), page_data)
        self.assertIn('<script type="module" src="app.js">', rendered)
        self.assertFalse((view / 'listing.js').exists())
        self.assertFalse((view / 'listing-data.js').exists())
        header, interaction = (view / 'app.js').read_text(encoding='utf-8').split('\n\n', 1)
        serialized = header.removeprefix('const listing = JSON.parse(').removesuffix(');')
        self.assertEqual(json.loads(json.loads(serialized)), page_data)
        self.assertEqual(interaction, 'console.log(listing.name);\n')
        for path, index in sources.items():
            self.assertEqual(json.loads((view / path).read_text(encoding='utf-8')), index)
        with self.assertRaisesRegex(ValueError, 'already exists'):
            write_output(view, listing, page_data, sources, site)

    def test_listing_author_email_and_http_homepage_use_the_vpm_display_rules(self):
        email = 'listing@example.org'
        url = 'http://example.org/author?a=1&b=2#contact'
        for author_url in (url, None):
            with self.subTest(url=author_url):
                author = {'name': 'Example Publisher', 'email': email}
                if author_url:
                    author['url'] = author_url
                self.settings['author'] = author
                self.write_config()
                listing, entries = load_config(self.config)
                directory, sources = make_directory(listing, entries, lambda entry: [
                    ('v1.0.0', f'https://example.org/{entry.id}.zip', archive(entry.id, '1.0.0')),
                ])
                self.assertEqual(directory['publisherEmail'], email)
                self.assertEqual(directory['publisherUrl'], author_url)
                page = render_page(directory, '$publisher')
                if author_url:
                    self.assertEqual(
                        page,
                        f'<a href="http://example.org/author?a=1&amp;b=2#contact" title="{email}">Example Publisher</a>',
                    )
                else:
                    self.assertEqual(page, f'<span title="{email}">Example Publisher</span>')
                for source in sources.values():
                    self.assertNotIn('publisherEmail', source)

    def test_extension_install_source_rejects_invalid_and_conflicting_directories(self):
        self.settings['githubRepos'] = [{'id': 'con.example'}]
        self.write_config()
        with self.assertRaisesRegex(ValueError, "Extension ID 'con.example' cannot be used as a directory name"):
            load_config(self.config)

        for extension_id in ('app.js', 'material.js', 'index.json'):
            with self.subTest(extension_id=extension_id):
                self.settings['githubRepos'] = [{'id': extension_id}]
                self.write_config()
                listing, entries = load_config(self.config)
                data, sources = make_directory(listing, entries, lambda entry: [
                    ('v1.0.0', 'https://example.invalid/release', archive(entry.id, '1.0.0')),
                ])
                output = self.root / 'output'
                with self.assertRaises(ValueError) as failure:
                    write_output(output, listing, data, sources)
                self.assertEqual(
                    str(failure.exception), f'Extension ID {extension_id!r} conflicts with site path {extension_id!r}',
                )
                self.assertFalse(output.exists())

        extension_id = 'example.' + 'a' * 130
        self.settings['githubRepos'] = [{'id': extension_id}]
        self.write_config()
        _, entries = load_config(self.config)
        self.assertEqual(entries[0].source_path, f'{extension_id}/index.json')

    def test_localizations_follow_the_selected_archive_version(self):
        self.settings['localizations'] = {
            'zh-CN': {'name': '示例目录'},
            'ja-JP': {'description': '拡張機能を探す'},
        }
        display = {
            'description': 'The first extension',
            'localizations': {
                'zh-CN': {'displayName': 'Example Name', 'description': '示例扩展'},
                'en-GB': {'displayName': 'Example Name preview'},
            },
        }
        self.write_config()
        listing, entries = load_config(self.config)
        assets = {
            entry.id: [('v1.0.0', 'https://example.invalid/' + entry.id, archive(
                entry.id, '1.0.0', display=display if entry == entries[0] else None,
            ))]
            for entry in entries
        }
        assets[entries[0].id].append(('v2.0.0-beta', 'https://example.invalid/pre', archive(
            entries[0].id, '2.0.0-beta', display={'description': 'Prerelease description'},
        )))
        localized, sources = make_directory(listing, entries, lambda entry: assets[entry.id])
        self.assertEqual(localized['localizations'], self.settings['localizations'])
        first, second = localized['extensions']
        self.assertEqual({key: first[key] for key in display}, display)
        self.assertNotIn('localizations', second)
        versions = sources[entries[0].source_path]['packages'][entries[0].id]['versions']
        self.assertEqual({key: versions['1.0.0'][key] for key in display}, display)
        self.assertEqual(versions['2.0.0-beta']['description'], 'Prerelease description')
        self.assertNotIn('localizations', versions['2.0.0-beta'])

    def test_localization_validation(self):
        invalid = (
            ({'fr': {'displayName': 'Example'}}, 'containing a region'),
            ({'zh-CN': {'name': 'Example'}}, 'must provide displayName or description'),
            ({'zh-CN': {'displayName': ' '}}, '120 characters'),
            ({'zh-CN': {'description': 50}}, '2048 UTF-8 bytes'),
            ({'ja-JP': {'description': '拡' * 683}}, '2048 UTF-8 bytes'),
            ({'en-US': {'description': 'one'}, 'en-us': {'displayName': 'two'}}, 'duplicate locale'),
        )
        _, entries = load_config(self.config)
        for localizations, error in invalid:
            with self.subTest(error=error):
                with self.assertRaisesRegex(ValueError, error):
                    build_source(entries[0], [('v1.0.0', 'https://example.invalid/archive', archive(
                        entries[0].id, '1.0.0', display={'localizations': localizations},
                    ))])

    def test_theme_images_are_published_as_web_assets(self):
        self.settings.update({
            'bannerUrl': 'banner.gif',
            'bannerDarkUrl': 'https://example.invalid/banner.webp',
            'faviconUrl': 'icon.png',
            'faviconDarkUrl': 'icon.png',
        })
        self.write_config()
        gif = base64.b64decode('R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7')
        image = base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+a9xsAAAAASUVORK5CYII=')
        (self.root / 'banner.gif').write_bytes(gif)
        (self.root / 'icon.png').write_bytes(image)
        listing, entries = load_config(self.config)
        by_id = {
            entry.id: [('v1.0.0', 'https://example.invalid/' + entry.id, archive(entry.id, '1.0.0'))]
            for entry in entries
        }
        page_data, indexes = make_directory(listing, entries, lambda entry: by_id[entry.id])
        site = self.root / 'site'
        site.mkdir()
        (site / 'listing.js').write_text('console.log(listing.name);\n', encoding='utf-8')
        (site / 'index.html').write_text('$asset_favicon $asset_banner', encoding='utf-8')
        output = self.root / 'output'
        write_output(output, listing, page_data, indexes, site)
        self.assertEqual((output / 'assets/banner.gif').read_bytes(), gif)
        self.assertEqual((output / 'assets/favicon.png').read_bytes(), image)
        self.assertEqual((output / 'assets/favicon-dark.png').read_bytes(), image)
        page = (output / 'index.html').read_text(encoding='utf-8')
        self.assertIn('--listing-banner: url(&quot;assets/banner.gif&quot;)', page)
        self.assertIn('--listing-banner-dark: url(&quot;https://example.invalid/banner.webp&quot;)', page)
        self.assertIn('data-light-href="assets/favicon.png" data-dark-href="assets/favicon-dark.png"', page)
        del self.settings['faviconUrl']
        self.write_config()
        with self.assertRaisesRegex(ValueError, 'faviconDarkUrl requires faviconUrl'):
            load_config(self.config)

    def test_wrong_id_or_version_and_duplicate_version_are_rejected(self):
        _, entries = load_config(self.config)
        one, two = entries
        for archive_id, version in [(two.id, '1.0.0'), (one.id, '2.0.0')]:
            with self.subTest(archive_id=archive_id, version=version):
                with self.assertRaisesRegex(ValueError, 'extension ID or version'):
                    build_source(one, [('v1.0.0', 'https://example.invalid/archive', archive(archive_id, version))])
        versions = [
            ('v1.0.0', 'https://example.invalid/one', archive(one.id, '1.0.0')),
            ('v1.0.0', 'https://example.invalid/two', archive(one.id, '1.0.0', publisher='Updated publisher')),
        ]
        with self.assertRaisesRegex(ValueError, 'duplicate release version'):
            build_source(one, versions)

    def test_extension_release_rejects_entries_outside_the_package_roots(self):
        _, entries = load_config(self.config)
        entry = entries[0]
        raw = archive(entry.id, '1.0.0', extra_path='metadata/extra.json')
        with self.assertRaisesRegex(ValueError, 'unexpected archive root'):
            build_source(entry, [('v1.0.0', 'https://example.invalid/archive', raw)])

    def test_extension_release_requires_declared_platform_and_current_api(self):
        _, entries = load_config(self.config)
        entry = entries[0]
        for change in (
            {'api': 2},
            {'other': []},
            {'backend': {}},
            {'backend': {'mode': 'resident', 'targets': {'linux-x86_64': 'bin/linux-x86_64/missing'}}},
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                raw = archive(entry.id, '1.0.0', display=change)
                build_source(entry, [('v1.0.0', 'https://example.invalid/archive', raw)])

    def test_release_manifest_requires_strict_json_at_the_package_root(self):
        _, entries = load_config(self.config)
        entry = entries[0]
        cases = [
            (MANIFEST, b'{"schema":1,"schema":1}', 'duplicate JSON member'),
            (MANIFEST, b'{"backend":{"targets":{},"targets":{}}}', 'duplicate JSON member'),
            (MANIFEST, b'[]', 'must be a JSON object'),
            (MANIFEST, b'\xef\xbb\xbf{}', 'Unexpected UTF-8 BOM'),
            (MANIFEST, b'\xff', 'invalid start byte'),
            (MANIFEST, b'{"api":NaN}', 'invalid JSON constant'),
            ('unknown.json', b'{}', 'unexpected archive root'),
        ]
        for path, manifest, error in cases:
            with self.subTest(path=path, manifest=manifest, error=error):
                raw = archive(entry.id, '1.0.0', manifest_path=path, manifest_bytes=manifest)
                with self.assertRaisesRegex(ValueError, error):
                    build_source(entry, [('v1.0.0', 'https://example.invalid/archive', raw)])

    def test_demo_release_assets_and_catalog_match(self):
        demo = self.root / 'demo'
        subprocess.run([sys.executable, '-B', ROOT / 'demos/build.py', demo], check=True)
        release = demo / 'release'
        checksums = {}
        for line in (release / 'SHA256SUMS.txt').read_text(encoding='ascii').splitlines():
            digest, filename = line.split('  ', 1)
            self.assertNotIn(filename, checksums)
            checksums[filename] = digest
        self.assertEqual(len(checksums), 4)
        self.assertEqual({path.name for path in release.iterdir()}, {*checksums, 'SHA256SUMS.txt'})
        for filename, digest in checksums.items():
            self.assertEqual(hashlib.sha256((release / filename).read_bytes()).hexdigest(), digest)

        listing, entries = load_config(demo / 'source.json')
        catalog_file = demo / 'assets.json'
        catalog = catalog_assets(catalog_file, entries)
        _, sources = make_directory(listing, entries, lambda entry: local_assets(catalog[entry.id]))
        self.assertEqual(len(entries), 2)
        for entry in entries:
            package = sources[entry.source_path]['packages'][entry.id]
            versions = package['versions']
            self.assertEqual(set(versions), {'1.0.0'})
            filename = f'{entry.id}-1.0.0.alcomdextension'
            self.assertEqual(versions['1.0.0']['url'],
                             f'https://example.invalid/releases/v1.0.0/{filename}')
            self.assertEqual(versions['1.0.0']['zipSHA256'], checksums[filename])
            with zipfile.ZipFile(release / filename) as demo_archive:
                manifest = demo_archive.read('package.json')
                self.assertEqual(json.loads(manifest)['license'], 'MIT OR Apache-2.0')
                notice = demo_archive.read('LICENSE.md').decode()
                for license_file in ('LICENSE-MIT', 'LICENSE-APACHE'):
                    self.assertIn((ROOT / license_file).read_text(encoding='utf-8').strip(), notice)
            self.assertEqual(manifest, (release / f'{entry.id}-1.0.0.package.json').read_bytes())
            original = json.loads(manifest)
            self.assertTrue(all(display['displayName'] == original['displayName']
                                for display in versions['1.0.0']['localizations'].values()))

    def test_distinct_packages_cannot_share_one_download_url(self):
        listing, entries = load_config(self.config)

        def package_with_shared_url(entry):
            return [('v1.0.0', 'https://example.invalid/shared', archive(entry.id, '1.0.0'))]

        with self.assertRaisesRegex(ValueError, 'shares a release download URL'):
            make_directory(listing, entries, package_with_shared_url)

    def test_configuration_rejects_unsafe_inputs(self):
        self.settings['bannerUrl'] = '../outside.png'
        self.write_config()
        with self.assertRaisesRegex(ValueError, 'configuration directory'):
            load_config(self.config)
        del self.settings['bannerUrl']
        self.settings['githubRepos'][1]['id'] = self.settings['githubRepos'][0]['id']
        self.write_config()
        with self.assertRaisesRegex(ValueError, 'duplicate configured source'):
            load_config(self.config)

    def test_optional_info_link_uses_the_configured_label_and_domain_icon(self):
        for url, icon in [
            ('https://github.com/example/listing', 'github'),
            ('https://gist.github.com/example/listing', 'github'),
            ('http://github.com.example.invalid/manual#intro', 'website'),
        ]:
            with self.subTest(url=url):
                self.settings['infoLink'] = {'url': url, 'text': 'Read the <manual>'}
                self.write_config()
                listing, _ = load_config(self.config)
                html = render_page({
                    'publisher': listing.publisher, 'publisherUrl': listing.publisher_url,
                    'name': listing.name, 'description': listing.description,
                    'infoLink': listing.info_link, 'extensions': [],
                }, '$information_url | $information_text | $information_icon')
                self.assertEqual(html, f'{url} | Read the &lt;manual&gt; | {icon}')
        for info, error in [
            ({'url': 'https://example.invalid/'}, 'infoLink has missing or unknown fields'),
            ({'url': 'javascript:alert(1)', 'text': 'Unsafe'}, 'valid anonymous web URL'),
        ]:
            with self.subTest(info=info):
                self.settings['infoLink'] = info
                self.write_config()
                with self.assertRaisesRegex(ValueError, error):
                    load_config(self.config)

    def test_stable_version_is_preferred_over_higher_prerelease(self):
        _, entries = load_config(self.config)
        entry = entries[0]
        releases = [
            (f'v{version}', f'https://example.org/{version}.zip', archive(entry.id, version))
            for version in ('1.0.0', '2.0.0', '3.0.0-beta.1')
        ]
        _, featured, _ = build_source(entry, releases)
        self.assertEqual(featured.version, '2.0.0')

    def test_prerelease_only_uses_latest_version_and_its_display_metadata(self):
        listing, entries = load_config(self.config)
        entry = entries[0]
        author = {'name': 'Example', 'url': 'https://example.org/author', 'email': 'author@example.org'}
        fields = {'author': author, 'licensesUrl': 'http://example.org/license', 'keywords': ['examples', 'tools']}
        versions = ('2.0.0-beta.2', '2.0.0-beta.10')
        assets = [
            (f'v{version}', f'https://example.org/{version}.zip',
             archive(entry.id, version, display=fields if version.endswith('.10') else None))
            for version in versions
        ]
        data, sources = make_directory(listing, [entry], lambda _: assets)
        row, = data['extensions']
        self.assertEqual(row['version'], '2.0.0-beta.10')
        for field, value in fields.items():
            self.assertEqual(row[field], value)
        install_version = sources[entry.source_path]['packages'][entry.id]['versions'][row['version']]
        self.assertTrue(fields.keys().isdisjoint(install_version))

    def test_root_license_file_can_replace_the_manifest_license(self):
        listing, entries = load_config(self.config)
        entry = entries[0]
        license_url = 'https://example.invalid/license'
        packaged = archive(entry.id, '1.0.0', extra_path=LICENSE, omit_license=True,
                           display={'licensesUrl': license_url})
        verified = verify(packaged)
        self.assertIsNone(verified.license)
        self.assertEqual(verified.licenses_url, license_url)
        data, _ = make_directory(listing, [entry], lambda _: [
            ('v1.0.0', 'https://example.invalid/archive', packaged),
        ])
        self.assertNotIn('license', data['extensions'][0])
        self.assertEqual(data['extensions'][0]['licensesUrl'], license_url)

        for extra_path, error in (
            (None, 'include package.json.license or a root LICENSE.md file'),
            ('bin/linux-x86_64/LICENSE.md', 'include package.json.license or a root LICENSE.md file'),
            ('license.md', 'unexpected archive root'),
            ('LICENSE.md/', 'invalid archive directory'),
        ):
            with self.subTest(path=extra_path), self.assertRaisesRegex(ValueError, error):
                verify(archive(entry.id, '1.0.0', extra_path=extra_path, omit_license=True,
                               display={'licensesUrl': license_url}))

        with self.assertRaisesRegex(ValueError, 'package.json.license'):
            verify(archive(entry.id, '1.0.0', extra_path=LICENSE, display={'license': None}))

    def test_starter_release_includes_a_license_file_beside_the_manifest(self):
        extension_id = 'test.example.one'
        with zipfile.ZipFile(io.BytesIO(archive(extension_id, '1.0.0', omit_license=True))) as source:
            manifest = source.read(MANIFEST)
        manifest_path = self.root / MANIFEST
        manifest_path.write_bytes(manifest)
        entry = self.root / 'bin/linux-x86_64/entry'
        entry.parent.mkdir(parents=True)
        entry.write_bytes(b'fixture')
        license_bytes = b'Example license terms.\n'
        (self.root / LICENSE).write_bytes(license_bytes)
        output = self.root / 'release'
        subprocess.run(
            [sys.executable, '-B', '-m', 'tools.build_release', '--tag', 'v1.0.0',
             '--manifest', manifest_path, '--assets', output],
            cwd=ROOT, check=True, capture_output=True,
        )
        with zipfile.ZipFile(output / f'{extension_id}-1.0.0.alcomdextension') as package:
            self.assertEqual(package.read(MANIFEST), manifest)
            self.assertEqual(package.read(LICENSE), license_bytes)

    def test_starter_release_accepts_manifest_above_64_kib_within_package_budget(self):
        extension_id = 'test.example.one'
        license_text = ' '.join(f'Example license term {number}' for number in range(4000))
        source_bytes = archive(extension_id, '1.0.0', display={'license': license_text})
        with zipfile.ZipFile(io.BytesIO(source_bytes)) as source:
            manifest = source.read(MANIFEST)
        self.assertGreater(len(manifest), 64 * 1024)
        self.assertEqual(verify(source_bytes).license, license_text)
        with patch('release_package.MAX_TOTAL_BYTES', len(manifest)):
            with self.assertRaisesRegex(ValueError, 'archive decompressed size exceeds'):
                verify(source_bytes)

        manifest_path = self.root / MANIFEST
        manifest_path.write_bytes(manifest)
        entry = self.root / 'bin/linux-x86_64/entry'
        entry.parent.mkdir(parents=True)
        entry.write_bytes(b'fixture')
        output = self.root / 'large-manifest-release'
        subprocess.run(
            [sys.executable, '-B', '-m', 'tools.build_release', '--tag', 'v1.0.0',
             '--manifest', manifest_path, '--assets', output],
            cwd=ROOT, check=True, capture_output=True,
        )
        with zipfile.ZipFile(output / f'{extension_id}-1.0.0.alcomdextension') as package:
            self.assertEqual(package.read(MANIFEST), manifest)

    def test_local_package_accepts_an_archive_above_64_mib_within_package_budget(self):
        _, entries = load_config(self.config)
        entry = entries[0]
        path = self.root / 'large.alcomdextension'
        path.write_bytes(archive(entry.id, '1.0.0'))
        chunk = bytes(1024**2)
        with zipfile.ZipFile(path, 'a') as package, package.open('bin/linux-x86_64/payload.bin', 'w') as stream:
            for _ in range(65):
                stream.write(chunk)
        self.assertGreater(path.stat().st_size, 64 * 1024**2)
        index, _, _ = build_source(entry, local_assets([('v1.0.0', 'https://example.invalid/archive', path)]))
        with path.open('rb') as source:
            expected = hashlib.file_digest(source, 'sha256').hexdigest()
        self.assertEqual(index['packages'][entry.id]['versions']['1.0.0']['zipSHA256'], expected)

    def test_archive_uses_vpm_emergency_limits(self):
        self.assertEqual(MAX_ARCHIVE_BYTES, 1024**3)
        self.assertEqual(MAX_ENTRY_BYTES, 1024**3)
        self.assertEqual(MAX_TOTAL_BYTES, 4 * 1024**3)
        self.assertEqual(MAX_EXPANSION_RATIO, 1000)

        extension_id = 'test.example.one'
        path = self.root / 'release.alcomdextension'
        path.write_bytes(archive(extension_id, '1.0.0'))
        payload = bytes(128 * 1024)
        with zipfile.ZipFile(path, 'a') as package:
            package.writestr('bin/linux-x86_64/payload.bin', payload, compress_type=zipfile.ZIP_DEFLATED)
            compressed_size = package.getinfo('bin/linux-x86_64/payload.bin').compress_size
        self.assertGreater(len(payload), compressed_size * 100)
        with path.open('rb') as source:
            self.assertEqual(verify(source).archive_sha256, hashlib.sha256(path.read_bytes()).hexdigest())
            for key, cap, error in (
                ('MAX_ARCHIVE_BYTES', path.stat().st_size - 1, 'compressed size limit'),
                ('MAX_ENTRY_BYTES', len(payload) - 1, 'decompressed size exceeds'),
                ('MAX_EXPANSION_RATIO', 100, 'expansion limit'),
            ):
                with self.subTest(limit=key), patch(f'release_package.{key}', cap), self.assertRaisesRegex(ValueError, error):
                    verify(source)

    def test_license_can_exceed_128_characters(self):
        license_name = 'MIT OR Apache-2.0 OR ' * 8 + 'BSD-3-Clause'
        package = verify(archive('test.example.one', '1.0.0', display={'license': license_name}))
        self.assertEqual(package.license, license_name)

    def test_invalid_package_display_metadata_is_rejected(self):
        for field, value in (
            ('author', {'url': 'https://example.org'}),
            ('author', {'name': 'Example'}),
            ('author', {'name': 'Example', 'email': 'author@example.test', 'url': 'javascript:alert(1)'}),
            ('author', {'name': 'Example', 'email': None}),
            ('licensesUrl', 'https://user@example.org'),
            ('license', ' '),
            ('license', 'MIT\nApache-2.0'),
            ('keywords', [' ']),
        ):
            with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                verify(archive('test.example.one', '1.0.0', display={field: value}))

    def test_custom_theme_requires_color(self):
        for theme in ({}, {'color': '#5F8A62'}):
            with self.subTest(theme=theme):
                self.settings['theme'] = theme
                self.write_config()
                listing, _ = load_config(self.config)
                self.assertEqual(listing.theme, theme)

        self.settings['theme'] = {'variant': 'neutral'}
        self.write_config()
        with self.assertRaisesRegex(ValueError, r'theme\.color is required'):
            load_config(self.config)

    def test_theme_is_carried_to_the_web_build_only(self):
        def package(entry):
            return [('v1.0.0', f'https://example.invalid/{entry.id}.alcomdextension', archive(entry.id, '1.0.0'))]

        listing, entries = load_config(self.config)
        default_page, default_sources = make_directory(listing, entries, package)
        self.assertNotIn('theme', default_page)

        theme = {'color': '#5F8A62', 'variant': 'tonal-spot'}
        self.settings['theme'] = theme
        self.write_config()
        listing, entries = load_config(self.config)
        page, sources = make_directory(listing, entries, package)
        self.assertEqual(page['theme'], theme)
        output = self.root / 'themed'
        write_output(output, listing, page, sources)
        self.assertEqual(json.loads((output / 'index.json').read_bytes())['theme'], theme)
        self.assertNotIn('listing-settings', (output / 'index.html').read_text(encoding='utf-8'))
        self.assertEqual(sources, default_sources)

    def test_configuration_requires_strict_json(self):
        cases = (
            ('{"author": {"name": "One", "name": "Two"}}', 'duplicate JSON member'),
            ('{"description": NaN}', 'invalid JSON constant'),
            ('[]', 'source.json has missing or unknown fields'),
        )
        for config, error in cases:
            with self.subTest(error=error):
                self.config.write_text(config, encoding='utf-8')
                with self.assertRaisesRegex(ValueError, error):
                    load_config(self.config)

    def test_first_release_waits_only_for_the_single_current_repository(self):
        output = self.root / 'site'
        args = ['build_listing.py', '--config', str(self.config), '--output', str(output),
                '--github-repository', 'example/extension']
        with (
            patch.object(sys, 'argv', args),
            patch('sys.stdout', new_callable=io.StringIO) as notice,
            patch('sys.stderr', new_callable=io.StringIO) as errors,
            patch('github_releases.fetch') as fetch,
        ):
            fetch.return_value = b'[]'
            with self.assertRaises(SystemExit):
                main()
            self.settings['githubRepos'].pop()
            self.write_config()
            main()
            fetch.return_value = b'[{"draft":true}]'
            main()
            self.settings['githubRepos'][0]['repository'] = 'elsewhere/example'
            self.write_config()
            with self.assertRaises(SystemExit):
                main()
            del self.settings['githubRepos'][0]['repository']
            self.write_config()
            fetch.return_value = b'[{"draft":false,"published_at":"2026-01-01","assets":[]}]'
            with self.assertRaises(SystemExit):
                main()
            self.assertEqual(notice.getvalue().count('Waiting for the first release'), 2)
            self.assertIn('no published releases in elsewhere/example', errors.getvalue())
            self.assertIn('no published extension archives', errors.getvalue())
            self.assertFalse(output.exists())

    def test_github_asset_download_is_anonymous(self):
        _, entries = load_config(self.config)
        raw = archive(entries[0].id, '1.0.0')
        url = 'https://github.com/example/extension/releases/download/v1.0.0/example.alcomdextension'
        attachment = {
            'name': 'example.alcomdextension', 'state': 'uploaded', 'browser_download_url': url,
            'size': len(raw), 'digest': 'sha256:' + hashlib.sha256(raw).hexdigest(),
        }
        releases = [
            {'draft': True, 'published_at': None, 'tag_name': 'v2.0.0', 'assets': [attachment]},
            {'draft': False, 'published_at': '2026-12-01', 'tag_name': 'v1.0.0', 'assets': [attachment]},
        ]
        with zipfile.ZipFile(io.BytesIO(raw)) as package:
            standalone = package.read('package.json')
        sums = (hashlib.sha256(raw).hexdigest() + '  example.alcomdextension\n'
                + hashlib.sha256(standalone).hexdigest() + '  example.package.json\n').encode()
        for name, body in [('example.package.json', standalone), ('SHA256SUMS.txt', sums)]:
            releases[1]['assets'].append({'name': name, 'state': 'uploaded', 'size': len(body),
                                          'browser_download_url': url.rsplit('/', 1)[0] + '/' + name})
        api, download = Mock(), Mock()
        api.open.return_value = io.BytesIO(json.dumps(releases).encode())
        download.open.side_effect = [io.BytesIO(data) for data in (raw, standalone, sums)]
        with patch('github_releases.build_opener', side_effect=[api, download]):
            _, featured, featured_url = build_source(entries[0], github_assets('example/extension', 256, 'fixture'))
        self.assertEqual(featured.version, '1.0.0')
        self.assertEqual(featured_url, url)
        self.assertEqual(api.open.call_args.args[0].get_header('Authorization'), 'Bearer fixture')
        self.assertIsNone(download.open.call_args.args[0].get_header('Authorization'))

if __name__ == '__main__':
    unittest.main()
