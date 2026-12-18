"""Build the release assets for an extension."""

import argparse
import re
import stat
from pathlib import Path
from tempfile import TemporaryDirectory

from tools.archive import write_archive
from tools.publish_release import CHECKSUMS, sha256, version_for
from tools.release_package import (
    LICENSE, MANIFEST, MAX_ARCHIVE_BYTES, MAX_ENTRY_BYTES, MAX_MANIFEST_BYTES, MAX_TOTAL_BYTES,
    ROOTS, semver_order, strict_json, validate_id, verify,
)


def entry_size(path):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode):
        raise ValueError(f'{path} must be a regular file')
    size = info.st_size
    if size > MAX_ENTRY_BYTES:
        raise ValueError(f'{path.name} exceeds the package entry size limit')
    return size


def source_files(directory, prefix):
    for path in sorted(directory.iterdir()):
        mode = path.lstat()
        if stat.S_ISLNK(mode.st_mode) or getattr(mode, 'st_file_attributes', 0) & 0x400:
            raise ValueError(f'links are not allowed in package content: {path}')
        if stat.S_ISDIR(mode.st_mode):
            yield from source_files(path, f'{prefix}/{path.name}')
        else:
            yield f'{prefix}/{path.name}', (path, entry_size(path))


def build_release(tag, output, manifest_path, stem=None):
    version = version_for(tag)
    semver_order(version)
    manifest_size = entry_size(manifest_path)
    if manifest_size > MAX_MANIFEST_BYTES:
        raise ValueError('package.json exceeds 128 KiB')
    with manifest_path.open('rb') as stream:
        manifest = stream.read(manifest_size + 1)
    if len(manifest) != manifest_size:
        raise ValueError('package.json changed size during packaging')
    metadata = strict_json(manifest.decode('utf-8'))
    if not isinstance(metadata, dict) or metadata.get('version') != version:
        raise ValueError('the package.json version must match the release tag')
    extension_id = validate_id(metadata.get('id'))
    if stem is not None and not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]*', stem):
        raise ValueError('invalid release filename stem')
    files = {}
    license_path = manifest_path.with_name(LICENSE)
    if license_path.exists() or license_path.is_symlink():
        files[LICENSE] = (license_path, entry_size(license_path))
    for root in sorted(ROOTS):
        directory = manifest_path.with_name(root)
        if not directory.exists() and not directory.is_symlink():
            continue
        info = directory.lstat()
        if not stat.S_ISDIR(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400:
            raise ValueError(f'{directory} must be a directory without links')
        files.update(source_files(directory, root))
    if len(files) >= 1024 or manifest_size + sum(size for _, size in files.values()) > MAX_TOTAL_BYTES:
        raise ValueError('archive decompressed size or file count exceeds the package limits')
    files[MANIFEST] = manifest
    if output.exists() or output.is_symlink():
        raise ValueError('release asset directory already exists')

    output.parent.mkdir(parents=True, exist_ok=True)
    stem = f'{stem or extension_id}-{version}'
    with TemporaryDirectory(prefix='.extension-release-', dir=output.parent) as staging:
        release = Path(staging) / 'release'
        release.mkdir()
        archive = release / f'{stem}.alcomdextension'
        write_archive(archive, files, max_archive_bytes=MAX_ARCHIVE_BYTES)
        manifest_asset = release / f'{stem}.package.json'
        manifest_asset.write_bytes(manifest)
        del manifest
        with archive.open('rb') as source:
            verify(source)
        checksums = ''.join(
            f'{sha256(asset)}  {asset.name}\n'
            for asset in (archive, manifest_asset)
        )
        (release / CHECKSUMS).write_bytes(checksums.encode('ascii'))
        release.rename(output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--tag', required=True)
    parser.add_argument('--assets', type=Path, required=True, help='new output directory')
    parser.add_argument('--manifest', type=Path, default=Path('extension/package.json'))
    parser.add_argument('--stem', help='release asset basename before the version (default: extension ID)')
    args = parser.parse_args()
    try:
        build_release(args.tag, args.assets, args.manifest, args.stem)
    except (OSError, ValueError) as error:
        parser.exit(1, f'Release build failed: {error}\n')
    print(f'Built release assets in {args.assets}')


if __name__ == '__main__':
    main()
