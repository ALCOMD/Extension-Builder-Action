"""Generate an extension directory and a release source for each entry."""

import argparse
from dataclasses import dataclass
from html import escape
import json
import os
from pathlib import Path
import re
import shutil
from string import Template
import subprocess
import tempfile
from urllib.parse import quote, urlencode, urlsplit
import zipfile

from github_releases import NoPublishedReleases, fetch, github_assets, SourceRedirect, build_opener
from release_package import display_name, description_text
from release_package import metadata_text, path_name, read_localizations, semver_order, strict_json, validate_id, verify
from site_images import IMAGE_FIELDS, image_markup, publish_site_images, read_site_images


ROOT = Path(__file__).resolve().parent.parent
MAX_EXTENSIONS = 32
MAX_VERSIONS = 256
MAX_INDEX_BYTES = 1024**2
REPOSITORY = re.compile(r'[A-Za-z0-9-]+/[A-Za-z0-9_.-]+')


@dataclass(frozen=True)
class Listing:
    name: str
    description: str
    publisher: str
    publisher_url: str | None
    publisher_email: str | None
    site_url: str
    info_link: dict[str, str] | None
    images: dict[str, str | Path]
    localizations: dict[str, dict[str, str]]
    theme: dict[str, object] | None


@dataclass(frozen=True)
class Entry:
    id: str
    release_repository: str | None
    source: str | None = None
    stable_only: bool = False

    @property
    def source_path(self):
        return f'{self.id}/index.json'


def read_bounded(path, limit):
    with path.open('rb') as source:
        data = source.read(limit + 1)
    if len(data) > limit:
        raise ValueError(f'{path.name} exceeds its size limit')
    return data


def web_url(value, schemes, *, allow_fragment=False):
    if (
        not isinstance(value, str) or len(value.encode()) > 8192 or '\\' in value
        or any(char.isspace() or ord(char) < 32 or ord(char) == 127 for char in value)
    ):
        raise ValueError('expected a valid anonymous web URL')
    parts = urlsplit(value)
    if (
        parts.scheme not in schemes or not parts.hostname or parts.username is not None
        or (parts.port is not None and parts.port <= 0) or (not allow_fragment and '#' in value)
    ):
        raise ValueError('expected a valid anonymous web URL')
    return parts


def https_url(value):
    return web_url(value, {'https'})


def validate_repository(value):
    if not isinstance(value, str) or not REPOSITORY.fullmatch(value) or value.split('/')[1] in {'.', '..'}:
        raise ValueError('release repository must be a GitHub owner/name')
    return value


def fields(record, name, required, optional):
    if not isinstance(record, dict) or not required <= record.keys() or record.keys() - required - optional:
        raise ValueError(f'{name} has missing or unknown fields')


def text(value, name, limit, optional=False):
    if not isinstance(value, str) or len(value) > limit or (not optional and not value.strip()):
        raise ValueError(f'{name} must contain {"at most" if optional else "1 to"} {limit} characters')
    return value


def load_config(path):
    data = strict_json(read_bounded(path, 256 * 1024).decode('utf-8'))
    fields(data, 'source.json',
           {'name', 'description', 'author', 'siteUrl'},
           {'extensionRepos', 'githubRepos', 'infoLink', 'theme', 'localizations', *IMAGE_FIELDS})
    author = data['author']
    fields(author, 'author', {'name'}, {'url', 'email'})
    if 'url' in author:
        web_url(author['url'], {'http', 'https'}, allow_fragment=True)
    publisher_email = metadata_text(author['email'], 'author.email').strip() if 'email' in author else None
    site = https_url(data['siteUrl'])
    if '?' in data['siteUrl'] or not site.path.endswith('/'):
        raise ValueError('siteUrl must be the HTTPS site root ending in / with no query')
    info_link = data.get('infoLink')
    if 'infoLink' in data:
        fields(info_link, 'infoLink', {'url', 'text'}, set())
        web_url(info_link['url'], {'http', 'https'}, allow_fragment=True)
        text(info_link['text'], 'infoLink.text', 120)
    theme = data.get('theme')
    if 'theme' in data:
        fields(theme, 'theme', set(), {'color', 'variant'})
        if 'variant' in theme and 'color' not in theme:
            raise ValueError('theme.color is required when theme.variant is set')
    images = read_site_images(data, path.parent)
    settings = Listing(
        text(data['name'], 'name', 120),
        text(data['description'], 'description', 2048, optional=True),
        text(author['name'], 'author.name', 120),
        author.get('url'), publisher_email, data['siteUrl'], info_link, images,
        read_localizations(data.get('localizations', {}), 'source.json.localizations', 'name'), theme,
    )
    entries = []
    for kind in ('githubRepos', 'extensionRepos'):
        records = data.get(kind, [])
        if not isinstance(records, list):
            raise ValueError(f'{kind} must be an array')
        for record in records:
            if kind == 'githubRepos':
                fields(record, kind, {'id'}, {'repository', 'stableOnly'})
                repo = validate_repository(record['repository']) if 'repository' in record else None
                url = None
            else:
                fields(record, kind, {'id', 'url'}, {'stableOnly'})
                repo = None
                url = record['url']
                https_url(url)
            identifier = validate_id(record['id'])
            try:
                path_name(identifier)
            except ValueError as error:
                raise ValueError(f'Extension ID {identifier!r} cannot be used as a directory name') from error
            stable = record.get('stableOnly', False)
            if type(stable) is not bool:
                raise ValueError('stableOnly must be boolean')
            entry = Entry(identifier, repo, url, stable)
            if entry in entries:
                raise ValueError(f'duplicate configured source {identifier}')
            entries.append(entry)
    if not 1 <= len(entries) <= MAX_EXTENSIONS:
        raise ValueError(f'configure between 1 and {MAX_EXTENSIONS} sources')
    return settings, entries


def catalog_assets(path, entries):
    records = strict_json(read_bounded(path, MAX_INDEX_BYTES).decode())
    if not isinstance(records, list):
        raise ValueError('asset catalog must be a JSON array')
    by_id = {entry.id: [] for entry in entries}
    for record in records:
        fields(record, 'asset catalog entry', {'extension_id', 'path', 'tag', 'url'}, set())
        if not all(isinstance(value, str) for value in record.values()):
            raise ValueError('asset catalog fields must be strings')
        extension_id = record['extension_id']
        if extension_id not in by_id:
            raise ValueError(f'asset catalog references unconfigured extension {extension_id!r}')
        archive = path.parent / record['path']
        if archive.suffix != '.alcomdextension':
            raise ValueError('catalog archive path must end in .alcomdextension')
        if len(by_id[extension_id]) == MAX_VERSIONS:
            raise ValueError(f'{extension_id} exceeds the {MAX_VERSIONS}-version limit')
        by_id[extension_id].append((record['tag'], record['url'], archive))
    return by_id


def local_assets(records):
    for tag, url, archive in records:
        with archive.open('rb') as source:
            original = os.fstat(source.fileno())
            yield tag, url, source
            current = os.fstat(source.fileno())
            if (current.st_size, current.st_mtime_ns) != (original.st_size, original.st_mtime_ns):
                raise ValueError(f'{archive.name} changed during verification')


def display_metadata(package):
    data = {'displayName': package.display_name}
    if package.description is not None:
        data['description'] = package.description
    if package.localizations:
        data['localizations'] = package.localizations
    return data


def build_source(entry, assets):
    versions = {}
    urls = set()
    for tag, url, source in assets:
        try:
            https_url(url)
            package = verify(source)
            if package.extension_id != entry.id or (tag is not None and package.version != tag.removeprefix('v')):
                raise ValueError('extension ID or version does not match the configured entry and tag')
            if versions.get(package.version) == (package, url):
                continue
            if package.version in versions or url in urls:
                raise ValueError('duplicate release version or download URL')
        except (ValueError, zipfile.BadZipFile) as error:
            raise ValueError(f'{entry.id} release {tag!r}: {error}') from error
        versions[package.version] = package, url
        urls.add(url)
    if not versions:
        raise ValueError(f'no published extension archives found for {entry.id}')
    ordered = [versions[key] for key in sorted(versions, key=semver_order, reverse=True)]
    featured, download_url = next(
        (candidate for candidate in ordered if semver_order(candidate[0].version)[3]), ordered[0],
    )
    item = {
        'versions': {
            package.version: {
                'apiMajor': package.api, 'url': url, 'zipSHA256': package.archive_sha256,
                **display_metadata(package),
            }
            for package, url in ordered
        },
    }
    return {'format': 'alcomd-extension-source-v1', 'packages': {entry.id: item}}, featured, download_url


def read_index(entry, raw):
    if len(raw) > MAX_INDEX_BYTES:
        raise ValueError('extension source exceeds 1 MiB')
    index = strict_json(raw.decode('utf-8'))
    fields(index, 'source', {'format', 'packages'}, set())
    if index['format'] != 'alcomd-extension-source-v1':
        raise ValueError('invalid extension source format')
    fields(index['packages'], 'packages', {entry.id}, set())
    package = index['packages'][entry.id]
    fields(package, entry.id, {'versions'}, set())
    versions = package['versions']
    if not isinstance(versions, dict) or not 1 <= len(versions) <= MAX_VERSIONS:
        raise ValueError(f'{entry.id}: invalid version count')
    for version, item in versions.items():
        semver_order(version)
        fields(item, version, {'displayName', 'apiMajor', 'url', 'zipSHA256'}, {'description', 'localizations'})
        display_name(item['displayName'], version)
        if 'description' in item:
            description_text(item['description'], version)
        if 'localizations' in item:
            read_localizations(item['localizations'], version, 'displayName')
        if type(item['apiMajor']) is not int or not 1 <= item['apiMajor'] <= 4294967295:
            raise ValueError(f'{version}: invalid API major')
        https_url(item['url'])
        if not isinstance(item['zipSHA256'], str) or not re.fullmatch('[0-9a-f]{64}', item['zipSHA256']):
            raise ValueError(f'{version}: invalid SHA-256')
    return versions


def download_index(entry):
    return fetch(build_opener(SourceRedirect()), entry.source, MAX_INDEX_BYTES)


def make_directory(listing, entries, assets_for, fetch_index=download_index):
    records, sources, groups, origins, details = [], {}, {}, {}, {}
    urls = set()
    direct = set()
    for entry in entries:
        identifier = entry.id
        versions = groups.setdefault(identifier, {})
        origin = entry.source or entry.release_repository or 'current repository'
        origins.setdefault(identifier, []).append(origin)
        if entry.source:
            incoming = read_index(entry, fetch_index(entry))
            if not entry.stable_only:
                direct.add(identifier)
        else:
            index, featured, _ = build_source(entry, assets_for(entry))
            incoming = index['packages'][identifier]['versions']
            details[identifier, featured.version] = featured
        if entry.stable_only:
            incoming = {key: item for key, item in incoming.items() if semver_order(key)[3]}
            if not incoming:
                raise ValueError(f'{identifier} has no stable releases')
        for version, item in incoming.items():
            if version in versions and versions[version] != item:
                raise ValueError(f'Conflicting manifests for {identifier}@{version}: {origins[identifier]}')
            versions[version] = item
        if len(versions) > MAX_VERSIONS:
            raise ValueError(f'{identifier} exceeds the {MAX_VERSIONS}-version limit')

    for identifier, versions in groups.items():
        version_urls = {item['url'] for item in versions.values()}
        if urls & version_urls:
            raise ValueError(f'{identifier} shares a release download URL with another extension')
        urls.update(version_urls)
        ordered = sorted(versions, key=semver_order, reverse=True)
        version = next((key for key in ordered if semver_order(key)[3]), ordered[0])
        item = versions[version]
        path = f'{identifier}/index.json'
        if len(origins[identifier]) == 1 and identifier in direct:
            source_url = origins[identifier][0]
        else:
            sources[path] = {'format': 'alcomd-extension-source-v1', 'packages': {
                identifier: {'versions': {key: versions[key] for key in ordered}}}}
            source_url = listing.site_url + path
        record = {
            'id': identifier, 'version': version,
            **{key: item[key] for key in ('displayName', 'description', 'localizations') if key in item},
            'sourceUrl': source_url,
            'installUrl': 'alcomd://extensions/add?' + urlencode({'url': source_url}, quote_via=quote),
            'downloadUrl': item['url'],
        }
        featured = details.get((identifier, version))
        if featured:
            record['author'] = featured.author
            if featured.license is not None:
                record['license'] = featured.license
            if featured.licenses_url is not None:
                record['licensesUrl'] = featured.licenses_url
            if featured.keywords:
                record['keywords'] = featured.keywords
        records.append(record)
    directory = {
        'name': listing.name,
        'description': listing.description,
        'publisher': listing.publisher,
        'publisherUrl': listing.publisher_url,
        'infoLink': listing.info_link,
        'extensions': records,
    }
    if listing.publisher_email is not None:
        directory['publisherEmail'] = listing.publisher_email
    if listing.localizations:
        directory['localizations'] = listing.localizations
    if listing.theme is not None:
        directory['theme'] = listing.theme
    return directory, sources


def render_page(data, html, images=None):
    publisher = escape(data['publisher'])
    publisher_email = data.get('publisherEmail')
    publisher_tooltip = f' title="{escape(publisher_email)}"' if publisher_email else ''
    if data['publisherUrl']:
        publisher = f'<a href="{escape(data["publisherUrl"])}"{publisher_tooltip}>{publisher}</a>'
    elif publisher_tooltip:
        publisher = f'<span{publisher_tooltip}>{publisher}</span>'
    info_link = data['infoLink'] or {}
    information_url = info_link.get('url', '')
    information_host = urlsplit(information_url).hostname or ''
    information_icon = (
        'github' if information_host == 'github.com' or information_host.endswith('.github.com') else 'website'
    )
    install_links = ''.join(
        f'<li><a href="{escape(entry["installUrl"])}">{escape(entry["displayName"])}</a>'
        f' · <a href="{escape(entry["downloadUrl"])}">Download extension</a></li>'
        for entry in data['extensions']
    )
    return Template(html).substitute(
        listing_name=escape(data['name']),
        listing_description=escape(data['description']),
        publisher=publisher,
        information_url=escape(information_url),
        information_text=escape(info_link.get('text', '')),
        information_icon=information_icon,
        **image_markup(images or {}),
        noscript_install_links=install_links,
    )


def write_output(output, listing, data, sources, site=None):
    site = ROOT / 'site' if site is None else site
    output.parent.mkdir(parents=True, exist_ok=True)
    if output.exists() or output.is_symlink():
        raise ValueError('output directory already exists; choose a new directory')
    site_paths = {path.name for path in site.iterdir() if path.name != 'listing.js'} | {
        '.git', '.github', 'assets', 'releases', 'index.json', 'app.js', 'material.js',
        'desktop-list.css', 'material-theme.css', 'material-licenses.txt',
    }
    occupied = {name.casefold(): name for name in sorted(site_paths)}
    for source_path in sources:
        extension_id = Path(source_path).parent.name
        if extension_id in occupied:
            raise ValueError(f'Extension ID {extension_id!r} conflicts with site path {occupied[extension_id]!r}')
    with tempfile.TemporaryDirectory(prefix='.extension-listing-', dir=output.parent) as stage:
        staged = Path(stage) / 'site'
        shutil.copytree(site, staged, ignore=shutil.ignore_patterns('material.js', 'listing.js'))
        image_urls = publish_site_images(listing.images, staged)
        page = staged / 'index.html'
        page.write_text(render_page(data, page.read_text(encoding='utf-8'), image_urls), encoding='utf-8')
        listing_source = (site / 'listing.js').read_text(encoding='utf-8')
        listing_data = json.dumps(json.dumps(data, separators=(',', ':')))
        (staged / 'app.js').write_text(
            f'const listing = JSON.parse({listing_data});\n\n{listing_source}', encoding='utf-8', newline='\n',
        )
        (staged / 'index.json').write_text(
            json.dumps(data, ensure_ascii=False, separators=(',', ':')) + '\n', encoding='utf-8', newline='\n',
        )
        for path, index in sources.items():
            raw = (json.dumps(index, ensure_ascii=False, indent=2) + '\n').encode()
            if len(raw) > MAX_INDEX_BYTES:
                raise ValueError(f'{path} exceeds the 1 MiB source limit')
            destination = staged / path
            destination.parent.mkdir()
            destination.write_bytes(raw)
        staged.rename(output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, default=Path('source.json'))
    parser.add_argument('--output', type=Path, required=True)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--catalog', type=Path, help='local archives and their public URLs')
    source.add_argument('--github-repository', help='default GitHub Releases owner/name')
    args = parser.parse_args()
    try:
        if args.config.is_symlink():
            raise ValueError('configuration must be a regular file')
        if not args.config.exists():
            print('No configuration, skipping website')
            return
        listing, entries = load_config(args.config)
        if args.catalog:
            by_id = catalog_assets(args.catalog, entries)

            def assets_for(entry):
                return local_assets(by_id[entry.id])
        else:
            def assets_for(entry):
                repo = validate_repository(entry.release_repository or args.github_repository)
                return github_assets(repo, MAX_VERSIONS, os.environ.get('GITHUB_TOKEN'))
        try:
            data, sources = make_directory(listing, entries, assets_for)
        except NoPublishedReleases:
            if len(entries) != 1 or entries[0].release_repository or entries[0].source:
                raise
            print('Waiting for the first release of this extension, skipping website')
            return
        write_output(args.output, listing, data, sources)
    except (ValueError, OSError, KeyError, TypeError, zipfile.BadZipFile, subprocess.TimeoutExpired) as error:
        parser.exit(1, f'Listing build failed: {error}\n')
    print(f'Listed {len(data["extensions"])} extension(s) in {args.output}')


if __name__ == '__main__':
    main()
