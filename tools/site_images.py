"""Validate and publish the static listing's light and dark images."""

from html import escape
from pathlib import Path
from urllib.parse import urlsplit


BANNER_TYPES = {".avif", ".gif", ".jpeg", ".jpg", ".png", ".webp"}
FAVICON_TYPES = {".ico", ".png"}
MAX_IMAGE_BYTES = 8 * 1024**2
IMAGE_FIELDS = {
    "bannerUrl": ("banner", BANNER_TYPES),
    "bannerDarkUrl": ("banner-dark", BANNER_TYPES),
    "faviconUrl": ("favicon", FAVICON_TYPES),
    "faviconDarkUrl": ("favicon-dark", FAVICON_TYPES),
}


def read_site_images(config, directory):
    directory = directory.resolve()
    for default, dark in (("bannerUrl", "bannerDarkUrl"), ("faviconUrl", "faviconDarkUrl")):
        if dark in config and default not in config:
            raise ValueError(f"{dark} requires {default}")

    images = {}
    for field, (_, formats) in IMAGE_FIELDS.items():
        if field not in config:
            continue
        value = config[field]
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{field} must be a non-empty image URL or relative path")
        value = value.strip()
        url = urlsplit(value)
        if url.scheme or url.netloc:
            if (
                url.scheme not in {"http", "https"} or not url.hostname or url.username is not None
                or (url.port is not None and url.port <= 0)
                or any(char.isspace() or ord(char) < 32 or ord(char) == 127 or char == "\\" for char in value)
            ):
                raise ValueError(f"{field} must use an HTTP(S) URL without credentials")
            images[field] = value
            continue
        relative = Path(value)
        path = (directory / relative).resolve()
        if relative.anchor or not path.is_relative_to(directory):
            raise ValueError(f"{field} must identify a file within the listing configuration directory")
        if path.suffix.lower() not in formats:
            raise ValueError(f"{field} supports local images in these formats: {', '.join(sorted(formats))}")
        if not path.is_file():
            raise ValueError(f"{field} image does not exist: {relative}")
        images[field] = path
    return images


def matches_format(raw, suffix):
    if suffix == ".avif":
        limit = int.from_bytes(raw[:4], "big")
        brands = {b"avif", b"avis"}
        return raw[4:8] == b"ftyp" and 16 <= limit <= len(raw) and (
            raw[8:12] in brands or any(raw[offset:offset + 4] in brands for offset in range(16, limit, 4))
        )
    if suffix == ".webp":
        return raw.startswith(b"RIFF") and raw[8:12] == b"WEBP"
    signatures = {
        ".gif": (b"GIF87a", b"GIF89a"),
        ".ico": (b"\x00\x00\x01\x00",),
        ".jpeg": (b"\xff\xd8\xff",),
        ".jpg": (b"\xff\xd8\xff",),
        ".png": (b"\x89PNG\r\n\x1a\n",),
    }
    return raw.startswith(signatures[suffix])


def publish_site_images(images, staged):
    urls = {}
    for field, source in images.items():
        if isinstance(source, str):
            urls[field] = source
            continue
        suffix = source.suffix.lower()
        with source.open("rb") as image:
            raw = image.read(MAX_IMAGE_BYTES + 1)
        if len(raw) > MAX_IMAGE_BYTES:
            raise ValueError(f"{field} image exceeds 8 MiB")
        if not matches_format(raw, suffix):
            raise ValueError(f"{field} image bytes do not match the declared image format")
        path = staged / "assets" / (IMAGE_FIELDS[field][0] + suffix)
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(raw)
        urls[field] = path.relative_to(staged).as_posix()
    return urls


def image_markup(urls):
    banner = ""
    if "bannerUrl" in urls:
        styles = []
        for field, name in (("bannerUrl", "--listing-banner"), ("bannerDarkUrl", "--listing-banner-dark")):
            if field in urls:
                # Escape the URL as a CSS string, then escape the HTML attribute separately.
                url = urls[field].replace("\\", "\\\\").replace('"', '\\"')
                styles.append(f'{name}: url("{url}")')
        banner = f'<div class="listing-banner" aria-hidden="true" style="{escape("; ".join(styles))}"></div>'

    favicon = f'<link rel="icon" href="{escape(urls.get("faviconUrl", "data:,"))}">'
    if "faviconDarkUrl" in urls:
        light = escape(urls["faviconUrl"])
        dark = escape(urls["faviconDarkUrl"])
        favicon = (
            f'<link rel="icon" data-light-href="{light}" data-dark-href="{dark}">\n'
            f'    <noscript><link rel="icon" href="{light}">'
            f'<link rel="icon" href="{dark}" media="(prefers-color-scheme: dark)"></noscript>'
        )
    return {"asset_banner": banner, "asset_favicon": favicon}
