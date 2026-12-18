"""Read public release metadata from a validated ALCOMD extension archive."""

from dataclasses import dataclass
import hashlib
import io
import json
import re
import stat
import unicodedata
from urllib.parse import urlsplit
import zipfile


MAX_ARCHIVE_BYTES = 1024**3
MAX_ENTRY_BYTES = 1024**3
MAX_TOTAL_BYTES = 4 * 1024**3
MAX_EXPANSION_RATIO = 1000
MANIFEST = 'package.json'
LICENSE = 'LICENSE.md'
MAX_MANIFEST_BYTES = 128 * 1024
CATALOG = 'resources/catalog.json'
ROOTS = {'resources', 'bin', 'cli', 'mcp', 'ui'}
TARGETS = {'windows-x86_64', 'linux-x86_64', 'macos-aarch64'}
RESOURCE_KEY = re.compile(r'[a-z][a-z0-9-]{0,63}')
ID = re.compile(r'[a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)+')
VERSION = re.compile(
    r'(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)'
    r'(?:-([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?'
    r'(?:\+([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?'
)
LANGUAGE_TAG = re.compile(
    r'(?:[a-z]{2,3}(?:-[a-z]{3}){0,3}|[a-z]{4,8})'
    r'(?:-[a-z]{4})?-(?:[a-z]{2}|[0-9]{3})'
    r'(?P<variants>(?:-(?:[a-z0-9]{5,8}|[0-9][a-z0-9]{3}))*)'
    r'(?P<extensions>(?:-[0-9a-wy-z](?:-[a-z0-9]{2,8})+)*)'
    r'(?:-x(?:-[a-z0-9]{1,8})+)?',
    re.ASCII | re.IGNORECASE,
)
REQUIRED_MANIFEST = {
    'schema', 'id', 'displayName', 'version', 'api', 'author',
}
OPTIONAL_MANIFEST = {
    'license', 'licensesUrl', 'keywords', 'description', 'localizations', 'resources', 'installation_terms', 'backend', 'cli', 'mcp', 'ui',
}


@dataclass(frozen=True)
class Package:
    extension_id: str
    display_name: str
    author: dict[str, str]
    license: str | None
    licenses_url: str | None
    keywords: list[str]
    version: str
    api: int
    archive_sha256: str
    package_digest: str
    description: str | None
    localizations: dict[str, dict[str, str]]


def strict_json(raw):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f'duplicate JSON member {key!r}')
            result[key] = value
        return result

    def invalid_constant(value):
        raise ValueError(f'invalid JSON constant {value!r}')

    return json.loads(raw, object_pairs_hook=unique, parse_constant=invalid_constant)


def validate_id(value):
    if not isinstance(value, str) or len(value) > 255 or not ID.fullmatch(value):
        raise ValueError('invalid extension ID')
    return value


def display_name(value, label):
    if (not isinstance(value, str) or not value.strip() or len(value) > 120
            or any(unicodedata.category(char) == 'Cc' for char in value)):
        raise ValueError(f'{label} must contain 1 to 120 characters and no control characters')
    return value


def description_text(value, label):
    if not isinstance(value, str) or not value.strip() or len(value.encode()) > 2048 or '\0' in value:
        raise ValueError(f'{label} must be nonblank, contain at most 2048 UTF-8 bytes, and contain no NUL')
    return value


def valid_language_tag(tag):
    match = LANGUAGE_TAG.fullmatch(tag)
    if not match:
        return False
    variants = match['variants'].lower().split('-')[1:]
    extensions = re.findall(r'-(\w)(?=-)', match['extensions'].lower(), re.ASCII)
    return len(variants) == len(set(variants)) and len(extensions) == len(set(extensions))


def read_localizations(data, path, name_field):
    if not isinstance(data, dict):
        raise ValueError(f'{path} must be a JSON object')
    seen = set()
    for locale, fields in data.items():
        label = f'{path}.{locale}'
        if not valid_language_tag(locale):
            raise ValueError(f'{label} must have a valid language tag containing a region')
        if locale.lower() in seen:
            raise ValueError(f'{label} is a duplicate locale')
        seen.add(locale.lower())
        if not isinstance(fields, dict) or not fields or fields.keys() - {name_field, 'description'}:
            raise ValueError(f'{label} must provide {name_field} or description')
        if name_field in fields:
            display_name(fields[name_field], f'{label}.{name_field}')
        if 'description' in fields:
            description_text(fields['description'], f'{label}.description')
    return data


def semver_order(version):
    match = VERSION.fullmatch(version) if isinstance(version, str) and len(version) <= 128 else None
    if not match:
        raise ValueError('version must be strict SemVer')
    core = tuple(map(int, match.groups()[:3]))
    if any(part > 2**64 - 1 for part in core):
        raise ValueError('SemVer numeric core is too large')
    prerelease = match[4]
    parts = prerelease.split('.') if prerelease else []
    if any(part.isdigit() and len(part) > 1 and part.startswith('0') for part in parts):
        raise ValueError('numeric pre-release identifiers cannot start with zero')
    order = tuple((0, int(part)) if part.isdigit() else (1, part) for part in parts)
    return (*core, not prerelease, order, match[5] or '')


def path_name(raw):
    parts = raw.removesuffix('/').split('/')
    devices = {'CON', 'PRN', 'AUX', 'NUL', *(f'{stem}{n}' for stem in ('COM', 'LPT') for n in range(1, 10))}
    if len(parts) > 16 or any(
        part in {'', '.', '..'} or part.endswith(('.', ' ')) or '\\' in part or ':' in part
        or any(ord(char) < 32 or ord(char) == 127 for char in part)
        or part.split('.', 1)[0].upper() in devices
        for part in parts
    ):
        raise ValueError('invalid archive path')
    name = unicodedata.normalize('NFC', '/'.join(parts))
    if len(name.encode()) > 512:
        raise ValueError('archive path exceeds the length limit')
    return name


def read_document(archive, by_name, name, limit=65_536):
    entry = by_name.get(name)
    if entry is None or entry.file_size > limit:
        raise ValueError(f'missing or oversized declaration: {name}')
    value = strict_json(archive.read(entry).decode('utf-8'))
    if not isinstance(value, dict):
        raise ValueError(f'{name} must be a JSON object')
    return value


def require_object(value, keys, optional=()):
    if not isinstance(value, dict) or not keys <= value.keys() or value.keys() - keys - set(optional):
        raise ValueError(f'expected an object with fields {sorted(keys)}')


def entry_name(value):
    if not isinstance(value, str) or not re.fullmatch(r'[a-z][a-z0-9_]{0,31}', value):
        raise ValueError('invalid entry name')
    return value


def check_schema(schema, depth=0):
    allowed = {'type', 'description', 'title', 'properties', 'additionalProperties', 'required',
               'items', 'enum', 'maxItems', 'minItems', 'minLength', 'maxLength', 'minimum', 'maximum'}
    if depth > 12:
        raise ValueError('schema exceeds the nesting limit')
    require_object(schema, {'type'}, allowed)
    for field in ('maxItems', 'minItems', 'maxLength', 'minLength'):
        if field in schema and (type(schema[field]) is not int or not 0 <= schema[field] < 2**64):
            raise ValueError(f'invalid schema {field}')
    for field in ('minimum', 'maximum'):
        if field in schema and type(schema[field]) not in (int, float):
            raise ValueError(f'invalid schema {field}')
    if 'enum' in schema and (not isinstance(schema['enum'], list) or not schema['enum']):
        raise ValueError('invalid schema enum')
    if schema['type'] == 'object':
        props = schema.get('properties', {})
        required = schema.get('required', [])
        if (not isinstance(props, dict) or len(props) > 128 or not isinstance(required, list)
                or any(not isinstance(key, str) or key not in props for key in required)
                or type(schema.get('additionalProperties', True)) is not bool):
            raise ValueError('invalid object schema')
        for child in props.values():
            check_schema(child, depth + 1)
    elif schema['type'] == 'array':
        check_schema(schema.get('items'), depth + 1)
    elif schema['type'] not in ('string', 'integer', 'number', 'boolean', 'null'):
        raise ValueError('unsupported schema type')


def declarations(document, field):
    require_object(document, {'version', field})
    entries = document[field]
    if (type(document['version']) is not int or document['version'] != 1
            or not isinstance(entries, list) or not 1 <= len(entries) <= 32):
        raise ValueError(f'invalid {field} catalog')
    names = set()
    for item in entries:
        if field == 'pages':
            require_object(item, {'id', 'title', 'components'})
            name = entry_name(item['id'])
            display_name(item['title'], 'page title')
            parts = item['components']
            if (not isinstance(parts, list) or not 1 <= len(parts) <= 64
                    or len({entry_name(part) for part in parts}) != len(parts)):
                raise ValueError('invalid component list')
        else:
            require_object(item, {'name', 'title', 'description', 'inputSchema', 'outputSchema'}, {'handler'})
            name = entry_name(item['name'])
            if item.get('handler') is not None:
                entry_name(item['handler'])
            title = metadata_text(item['title'], 'tool title')
            description = item['description']
            if (len(title.encode()) > 256 or not isinstance(description, str) or len(description.encode()) > 2048
                    or any(unicodedata.category(c) == 'Cc' for c in description)):
                raise ValueError('invalid tool metadata')
            for key in ('inputSchema', 'outputSchema'):
                schema = item[key]
                check_schema(schema)
                if schema['type'] != 'object':
                    raise ValueError('input and output must have object schemas')
            if 'idempotency_key' in item['inputSchema'].get('properties', {}):
                raise ValueError('reserved input field')
        if name in names:
            raise ValueError(f'duplicate {field} name')
        names.add(name)


def resources(catalog, expected):
    require_object(catalog, {'templates', 'repositories'})
    for group, field in (('templates', 'archive'), ('repositories', 'url')):
        entries = catalog[group]
        if not isinstance(entries, list) or len(entries) > 256:
            raise ValueError(f'invalid {group} list')
        keys = set()
        for item in entries:
            require_object(item, {'key', field})
            key = item['key']
            if not isinstance(key, str) or not RESOURCE_KEY.fullmatch(key) or key in keys:
                raise ValueError('duplicate or invalid resource key')
            keys.add(key)
            if field == 'url':
                url = metadata_url(item[field], 'repository URL')
                if not url.startswith('https://') or '#' in url or len(url.encode()) > 2048:
                    raise ValueError('invalid repository URL')
            else:
                path = item[field]
                if not isinstance(path, str) or not re.fullmatch(
                        rf'resources/templates/{RESOURCE_KEY.pattern}\.alcomdtemplate', path):
                    raise ValueError('invalid template archive path')
                expected.add(path)
    return bool(catalog['templates'] or catalog['repositories'])


def validate_layout(archive, by_name, manifest):
    expected = {MANIFEST}
    if LICENSE in by_name:
        expected.add(LICENSE)
    if 'installation_terms' in manifest:
        terms = manifest['installation_terms']
        require_object(terms, {'title', 'text'})
        text = terms['text']
        if (len(metadata_text(terms['title'], 'terms title')) > 128
                or not isinstance(text, str) or not text.strip() or len(text.encode()) > 16_384
                or any(unicodedata.category(c) == 'Cc' and c not in '\n\r\t' for c in text)):
            raise ValueError('invalid installation terms')
    has_resources = False
    if 'resources' in manifest:
        if manifest['resources'] != {'catalog': CATALOG}:
            raise ValueError('invalid resource declaration')
        expected.add(CATALOG)
        has_resources = resources(read_document(archive, by_name, CATALOG), expected)
    if 'backend' in manifest:
        backend = manifest['backend']
        require_object(backend, {'mode', 'targets'})
        targets = backend['targets']
        if (backend['mode'] not in ('on_demand', 'resident') or not isinstance(targets, dict)
                or not targets or targets.keys() - TARGETS):
            raise ValueError('invalid native backend')
        for target, entry in targets.items():
            prefix = f'bin/{target}/'
            if (not isinstance(entry, str) or not entry.startswith(prefix) or entry not in by_name
                    or (target.startswith('windows-') and not entry.lower().endswith('.exe'))):
                raise ValueError(f'missing or invalid entry for {target}')
            expected.update(name for name in by_name if name.startswith(prefix))
        for section, field in (('ui', 'pages'), ('cli', 'commands'), ('mcp', 'tools')):
            if section in manifest:
                path = f'{section}/{field}.json'
                if manifest[section] != {field: path}:
                    raise ValueError(f'invalid {section} declaration')
                declarations(read_document(archive, by_name, path), field)
                expected.add(path)
    elif not has_resources or manifest.keys() & {'ui', 'cli', 'mcp'}:
        raise ValueError('a resource-only extension needs resources and cannot declare executable entries')
    if expected != by_name.keys():
        raise ValueError('archive files do not match package declarations')


def content_digest(archive, by_name):
    digest = hashlib.sha256(b'ALCOMD-EXT-CONTENT-SHA256-V1\0')
    for name, entry in sorted(by_name.items()):
        encoded = name.encode('utf-8')
        digest.update(len(encoded).to_bytes(4, 'little'))
        digest.update(encoded)
        digest.update(entry.file_size.to_bytes(8, 'little'))
        with archive.open(entry) as stream:
            while chunk := stream.read(1024**2):
                digest.update(chunk)
    return digest.hexdigest()


def read_zip(source, size):
    with zipfile.ZipFile(source) as archive:
        entries = archive.infolist()
        eocd_offset = size - len(archive.comment) - 22
        if eocd_offset < 0:
            raise ValueError('ZIP end record must end at the archive boundary')
        source.seek(eocd_offset)
        if source.read(4) != b'PK\x05\x06':
            raise ValueError('ZIP end record must end at the archive boundary')
        if eocd_offset >= 20:
            source.seek(eocd_offset - 20)
            if source.read(4) == b'PK\x06\x07':
                raise ValueError('ZIP64 archives are unsupported')
        if not 1 <= len(entries) <= 1024:
            raise ValueError('archive must contain 1 to 1024 entries')
        by_name = {}
        aliases = set()
        directories = set()
        total = 0
        for entry in entries:
            name = path_name(entry.orig_filename)
            alias = name.casefold()
            if alias in aliases:
                raise ValueError(f'colliding archive entries at {name!r}')
            aliases.add(alias)
            directory = entry.is_dir()
            mode = stat.S_IFMT(entry.external_attr >> 16)
            if mode not in {0, stat.S_IFDIR if directory else stat.S_IFREG} or entry.external_attr & 0x440:
                raise ValueError('archive contains a non-regular entry')
            if entry.flag_bits & 1 or entry.compress_type not in {zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED}:
                raise ValueError('archive entry has unsupported encryption or compression')
            if directory:
                if entry.file_size or name.split('/')[0] not in ROOTS:
                    raise ValueError('invalid archive directory')
                directories.add(alias)
                continue
            if name not in (LICENSE, MANIFEST) and name.rpartition('/')[0].split('/')[0] not in ROOTS:
                raise ValueError('unexpected archive root')
            total += entry.file_size
            if entry.file_size > MAX_ENTRY_BYTES or total > MAX_TOTAL_BYTES:
                raise ValueError('archive decompressed size exceeds the package limits')
            if entry.file_size and (not entry.compress_size
                                    or entry.file_size > entry.compress_size * MAX_EXPANSION_RATIO):
                raise ValueError('archive entry exceeds the expansion limit')
            by_name[name] = entry
        if MANIFEST not in by_name:
            raise ValueError('archive is missing required extension files')
        regular_names = aliases - directories
        for name in aliases:
            parent = name.rpartition('/')[0]
            while parent:
                if parent in regular_names:
                    raise ValueError('archive file conflicts with a directory')
                parent = parent.rpartition('/')[0]
        manifest = read_document(archive, by_name, MANIFEST, MAX_MANIFEST_BYTES)
        validate_layout(archive, by_name, manifest)
        return manifest, LICENSE in by_name, content_digest(archive, by_name)


def metadata_text(value, label):
    if (not isinstance(value, str) or not value.strip()
            or any(unicodedata.category(char) == 'Cc' for char in value)):
        raise ValueError(f'{label} must be nonblank text without control characters')
    return value


def metadata_url(value, label):
    message = f'{label} must be an absolute HTTP(S) URL without credentials'
    if (not isinstance(value, str) or '\\' in value
            or any(char.isspace() or unicodedata.category(char) == 'Cc' for char in value)):
        raise ValueError(message)
    try:
        url = urlsplit(value)
        host = url.hostname
        _ = url.port
    except ValueError as error:
        raise ValueError(message) from error
    if url.scheme not in {'http', 'https'} or not host or '@' in url.netloc:
        raise ValueError(message)
    return value


def read_author(value):
    if (not isinstance(value, dict) or not {'name', 'email'} <= value.keys()
            or value.keys() - {'name', 'url', 'email'}):
        raise ValueError('package.json.author must contain name and email, and may contain url')
    author = {
        'name': display_name(value['name'], 'package.json.author.name'),
        'email': metadata_text(value['email'], 'package.json.author.email'),
    }
    if 'url' in value:
        author['url'] = metadata_url(value['url'], 'package.json.author.url')
    return author


def verify(source):
    """Read a ZIP from bytes or a seekable binary stream."""
    if isinstance(source, bytes):
        source = io.BytesIO(source)
    source.seek(0, io.SEEK_END)
    size = source.tell()
    if not 0 < size <= MAX_ARCHIVE_BYTES:
        raise ValueError('archive is empty or exceeds the compressed size limit')
    manifest, has_license_file, package_digest = read_zip(source, size)
    missing = REQUIRED_MANIFEST - manifest.keys()
    if missing:
        raise ValueError(f'extension manifest is missing required fields: {", ".join(sorted(missing))}')
    if manifest.keys() - (REQUIRED_MANIFEST | OPTIONAL_MANIFEST):
        raise ValueError('invalid extension manifest fields')
    extension_id = validate_id(manifest.get('id'))
    version = manifest.get('version')
    semver_order(version)
    api = manifest.get('api')
    name = display_name(manifest['displayName'], 'package.json.displayName')
    description = description_text(manifest['description'], 'package.json.description') if 'description' in manifest else None
    localizations = read_localizations(manifest.get('localizations', {}), 'package.json.localizations', 'displayName')
    author = read_author(manifest['author'])
    licenses_url = metadata_url(manifest['licensesUrl'], 'package.json.licensesUrl') if 'licensesUrl' in manifest else None
    keywords = manifest.get('keywords', [])
    if not isinstance(keywords, list):
        raise ValueError('package.json.keywords must be an array')
    keywords = [metadata_text(keyword, 'package.json.keywords item') for keyword in keywords]
    license_name = metadata_text(manifest['license'], 'package.json.license') if 'license' in manifest else None
    if license_name is None and not has_license_file:
        raise ValueError('include package.json.license or a root LICENSE.md file')
    if type(manifest.get('schema')) is not int or manifest['schema'] != 1 or type(api) is not int or api != 1:
        raise ValueError('invalid extension manifest schema or API major')
    source.seek(0)
    digest = hashlib.sha256()
    remaining = size
    while remaining:
        chunk = source.read(min(remaining, 1024**2))
        if not chunk:
            raise ValueError('archive changed size during verification')
        digest.update(chunk)
        remaining -= len(chunk)
    if source.read(1):
        raise ValueError('archive changed size during verification')
    return Package(
        extension_id, name, author, license_name, licenses_url, keywords, version, api,
        digest.hexdigest(), package_digest, description, localizations,
    )
