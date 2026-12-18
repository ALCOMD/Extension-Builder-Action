"""Discover public extension archives from GitHub.com Releases."""

from contextlib import contextmanager
import hashlib
from tempfile import TemporaryFile
from zipfile import ZipFile
from urllib.parse import unquote, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from release_package import MAX_ARCHIVE_BYTES, MAX_MANIFEST_BYTES, strict_json


class NoPublishedReleases(ValueError):
    """The repository has not published its first release yet."""


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, response, code, msg, headers, newurl):
        return None


class GitHubAssetRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, response, code, msg, headers, newurl):
        target = urlsplit(newurl)
        if (
            target.scheme != 'https' or not target.hostname
            or not target.hostname.endswith('.githubusercontent.com')
            or target.port is not None or target.username is not None or target.password is not None
        ):
            raise ValueError('GitHub release asset redirected outside its download hosts')
        return super().redirect_request(request, response, code, msg, headers, newurl)


def fetch(opener, url, limit, headers=None):
    with opener.open(Request(url, headers=headers or {}), timeout=45) as response:
        body = response.read(limit + 1)
    if len(body) > limit:
        raise ValueError('GitHub response exceeds its maximum size')
    return body


@contextmanager
def fetch_archive(opener, url):
    with TemporaryFile() as archive:
        size = 0
        digest = hashlib.sha256()
        with opener.open(Request(url), timeout=45) as response:
            while chunk := response.read(min(1024**2, MAX_ARCHIVE_BYTES - size + 1)):
                size += len(chunk)
                if size > MAX_ARCHIVE_BYTES:
                    raise ValueError('GitHub response exceeds its maximum size')
                digest.update(chunk)
                archive.write(chunk)
        archive.seek(0)
        yield archive, size, digest.hexdigest()


class SourceRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, response, code, msg, headers, newurl):
        target = urlsplit(newurl)
        if target.scheme != 'https' or not target.hostname or target.username is not None or '#' in newurl:
            raise ValueError('unsafe extension source redirect')
        return super().redirect_request(request, response, code, msg, headers, newurl)


def github_assets(repository, max_versions, token=None):
    api = build_opener(NoRedirect())
    download = build_opener(GitHubAssetRedirect())
    headers = {'Accept': 'application/vnd.github+json'}
    if token:
        headers['Authorization'] = f'Bearer {token}'
    count = 0
    published = False
    for page in range(1, 33):
        api_url = f'https://api.github.com/repos/{repository}/releases?per_page=100&page={page}'
        releases = strict_json(fetch(api, api_url, 16 * 1024**2, headers))
        if not isinstance(releases, list):
            raise ValueError('GitHub returned an invalid Releases response')
        for release in releases:
            # Drafts may be visible to the workflow token. Only published assets enter the index.
            if release['draft'] or not release['published_at']:
                continue
            published = True
            candidates = [asset for asset in release['assets'] if asset['name'].endswith('.alcomdextension')]
            if not candidates:
                continue
            tag = release['tag_name']
            if len(candidates) != 1:
                raise ValueError(f'release {tag!r} must expose exactly one .alcomdextension asset')
            asset = candidates[0]
            count += 1
            if count > max_versions or asset['state'] != 'uploaded' or not 0 < asset['size'] <= MAX_ARCHIVE_BYTES:
                raise ValueError(f'release {tag!r} exceeds the limits or has an incomplete asset')
            url = asset['browser_download_url']
            target = urlsplit(url)
            prefix = f'/{repository}/releases/download/'
            path = unquote(target.path, errors='strict')
            if (
                target.scheme != 'https' or target.netloc != 'github.com' or '?' in url or '#' in url
                or path[:len(prefix)].lower() != prefix.lower()
                or path[len(prefix):] != f'{tag}/{asset["name"]}'
            ):
                raise ValueError(f'release {tag!r} has an unexpected download URL')
            # The Release URL must work anonymously, just as it will when read by ALCOMD.
            reported = asset.get('digest')
            with fetch_archive(download, url) as (archive, size, digest):
                if size != asset['size'] or (reported and reported != 'sha256:' + digest):
                    raise ValueError(f'release {tag!r} bytes differ from the GitHub asset metadata')
                check_sidecars(download, release['assets'], asset, archive, digest)
                yield tag, url, archive
        if len(releases) < 100:
            if not published:
                raise NoPublishedReleases(f'no published releases in {repository}')
            return
    raise ValueError('too many GitHub Release pages to build this extension listing')


def check_sidecars(opener, assets, archive_asset, archive, digest):
    name = archive_asset['name']
    manifest_name = name.removesuffix('.alcomdextension') + '.package.json'
    prefix = archive_asset['browser_download_url'].rsplit('/', 1)[0] + '/'

    def attachment(filename, limit):
        matches = [asset for asset in assets if asset['name'] == filename]
        if len(matches) != 1 or matches[0]['state'] != 'uploaded':
            raise ValueError(f'expected one uploaded {filename}')
        asset = matches[0]
        if asset['browser_download_url'] != prefix + filename:
            raise ValueError(f'unexpected release URL for {filename}')
        raw = fetch(opener, prefix + filename, limit)
        if len(raw) != asset['size']:
            raise ValueError(f'incomplete attachment: {filename}')
        if asset.get('digest') and asset['digest'] != 'sha256:' + hashlib.sha256(raw).hexdigest():
            raise ValueError(f'attachment digest mismatch: {filename}')
        return raw

    manifest = attachment(manifest_name, MAX_MANIFEST_BYTES)
    sums = attachment('SHA256SUMS.txt', 4096).decode('ascii').splitlines()
    if sorted(sums) != sorted([f'{digest}  {name}', f'{hashlib.sha256(manifest).hexdigest()}  {manifest_name}']):
        raise ValueError(f'checksum mismatch for {name}')
    with ZipFile(archive) as package, package.open('package.json') as embedded:
        if embedded.read(MAX_MANIFEST_BYTES + 1) != manifest:
            raise ValueError(f'manifest mismatch for {name}')
    archive.seek(0)
