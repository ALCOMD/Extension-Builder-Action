from io import BytesIO
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo


def write_archive(path, files, *, max_archive_bytes=None):
    """Write bytes or copy a (path, expected size) pair into an archive entry."""
    with path.open('xb') as output:
        with ZipFile(output, 'w', allowZip64=False) as archive:
            for name, data in sorted(files.items()):
                if isinstance(data, bytes):
                    source, size = BytesIO(data), len(data)
                else:
                    source_path, size = data
                    source = source_path.open('rb')
                entry = ZipInfo(name)
                entry.create_system = 3
                entry.external_attr = (0o100755 if name.startswith('bin/') else 0o100644) << 16
                entry.compress_type = ZIP_DEFLATED
                entry.file_size = size
                remaining = size
                with source, archive.open(entry, 'w') as member:
                    while chunk := source.read(min(1024**2, remaining + 1)):
                        remaining -= len(chunk)
                        if remaining < 0:
                            raise ValueError(f'{name} changed size during packaging')
                        member.write(chunk)
                        if max_archive_bytes is not None and output.tell() > max_archive_bytes:
                            raise ValueError('archive exceeds the compressed size limit')
                    if remaining:
                        raise ValueError(f'{name} changed size during packaging')
        if max_archive_bytes is not None and output.tell() > max_archive_bytes:
            raise ValueError('archive exceeds the compressed size limit')
