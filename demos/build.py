"""Generate sample releases and input files for the public demo listing."""

import argparse
import hashlib
import sys
import json
from pathlib import Path
import shutil
import tempfile
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.archive import write_archive


DEMO = Path(__file__).resolve().parent
TEMPLATE = DEMO.parent
SITE_URL = 'https://alcomd.github.io/Template-Extension-Listing/'
REPOSITORY_URL = 'https://github.com/ALCOMD/Template-Extension-Listing'
DEMO_VERSION = '1.0.0'
LISTING_LOCALIZATIONS = {
    'zh-CN': {
        'name': 'ALCOMD 扩展目录示例',
        'description': '这是一个 ALCOMD 扩展发布目录示例。',
    },
    'ja-JP': {
        'name': 'ALCOMD 拡張機能カタログのサンプル',
        'description': 'ALCOMD 拡張機能を掲載する配布カタログのサンプルです。',
    },
}
EXAMPLES = [
    {
        'id': 'com.vrclearn.alcomd.template-extension-listing.project',
        'displayName': 'Project Extension Sample',
        'repository': {'key': 'official', 'url': 'https://vrchat.github.io/packages/index.json'},
        'description': 'Adds the VRChat Official repository to ALCOMD.',
        'localizations': {
            'zh-CN': {
                'description': '在 ALCOMD 中添加 VRChat 官方仓库。',
            },
            'ja-JP': {
                'description': 'ALCOMD に VRChat 公式リポジトリを追加します。',
            },
        },
    },
    {
        'id': 'com.vrclearn.alcomd.template-extension-listing.workspace',
        'displayName': 'Workspace Extension Sample',
        'repository': {'key': 'curated', 'url': 'https://vrchat-community.github.io/vpm-listing-curated/index.json'},
        'description': 'Adds the VRChat Curated repository to ALCOMD.',
        'localizations': {
            'zh-CN': {
                'description': '在 ALCOMD 中添加 VRChat 精选仓库。',
            },
            'ja-JP': {
                'description': 'ALCOMD に VRChat 厳選リポジトリを追加します。',
            },
        },
    },
]


def listing_source():
    config = json.loads((TEMPLATE / 'source.json').read_text(encoding='utf-8'))
    branding = ('bannerUrl', 'bannerDarkUrl', 'faviconUrl', 'faviconDarkUrl')
    return {
        'name': 'ALCOMD Extension Catalog Example',
        'description': 'Example listing of ALCOMD extensions.',
        'author': {'name': 'ALCOMD', 'url': 'https://github.com/ALCOMD'},
        'siteUrl': SITE_URL,
        'infoLink': {'url': REPOSITORY_URL, 'text': 'View on GitHub'},
        **{field: config[field] for field in branding if field in config},
        'localizations': LISTING_LOCALIZATIONS,
        'githubRepos': [{'id': example['id']} for example in EXAMPLES],
    }


def write_fixture(output):
    release = output / 'release'
    release.mkdir(parents=True)
    tag = f'v{DEMO_VERSION}'
    catalog = []
    license_text = 'SPDX-License-Identifier: MIT OR Apache-2.0\n\n' + '\n\n'.join(
        (TEMPLATE / name).read_text(encoding='utf-8').strip()
        for name in ('LICENSE-MIT', 'LICENSE-APACHE')
    )
    for example in EXAMPLES:
        asset_stem = f'{example["id"]}-{DEMO_VERSION}'
        manifest = (json.dumps({
            'schema': 1,
            'id': example['id'],
            'displayName': example['displayName'],
            'description': example['description'],
            'localizations': {
                locale: {'displayName': example['displayName'], **fields}
                for locale, fields in example['localizations'].items()
            },
            'version': DEMO_VERSION,
            'api': 1,
            'author': {
                'name': 'VRCLearn',
                'email': 'noreply@vrclearn.com',
                'url': 'https://github.com/VRCLearn',
            },
            'licensesUrl': 'https://github.com/ALCOMD/Extension-Builder-Action/blob/main/LICENSE',
            'keywords': ['example'],
            'license': 'MIT OR Apache-2.0',
            'resources': {'catalog': 'resources/catalog.json'},
        }, indent=4, ensure_ascii=False) + '\n').encode('utf-8')
        archive = release / f'{asset_stem}.alcomdextension'
        resources = {'repositories': [example['repository']], 'templates': []}
        write_archive(archive, {
            'package.json': manifest,
            'LICENSE.md': (license_text + '\n').encode('utf-8'),
            'resources/catalog.json': json.dumps(resources, indent=4).encode('utf-8'),
        })
        (release / f'{asset_stem}.package.json').write_bytes(manifest)
        catalog.append({
            'extension_id': example['id'],
            'path': archive.relative_to(output).as_posix(),
            'tag': tag,
            'url': f'{REPOSITORY_URL}/releases/download/{tag}/{archive.name}',
        })
    checksums = ''.join(
        f'{hashlib.sha256(asset.read_bytes()).hexdigest()}  {asset.name}\n'
        for asset in sorted(release.iterdir())
    )
    (release / 'SHA256SUMS.txt').write_bytes(checksums.encode('ascii'))
    (output / 'source.json').write_text(json.dumps(listing_source(), ensure_ascii=False, indent=4) + '\n', encoding='utf-8')
    (output / 'assets.json').write_text(json.dumps(catalog, indent=4) + '\n', encoding='utf-8')
    shutil.copytree(TEMPLATE / 'assets', output / 'assets')
    (output / 'public').mkdir()
    shutil.copyfile(DEMO / 'SOURCE.md', output / 'public' / 'DEMO-SOURCE.md')


def generate(output):
    if output.exists() or output.is_symlink():
        raise ValueError('demo output directory already exists')
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.demo-', dir=output.parent) as staging:
        fixture = Path(staging) / 'fixture'
        write_fixture(fixture)
        fixture.rename(output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path, help='new directory for demo inputs and public release assets')
    args = parser.parse_args()
    try:
        generate(args.output)
    except (OSError, ValueError) as error:
        parser.exit(1, f'Demo build failed: {error}\n')


if __name__ == '__main__':
    main()
