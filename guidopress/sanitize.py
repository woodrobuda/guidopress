"""Input sanitisation helpers: HTML allow-listing, plain text, slugs, search escaping."""

from __future__ import annotations

import html
import re
import unicodedata

import nh3

ALLOWED_TAGS = {
    "p",
    "br",
    "h2",
    "h3",
    "h4",
    "ul",
    "ol",
    "li",
    "strong",
    "em",
    "b",
    "i",
    "u",
    "blockquote",
    "a",
    "table",
    "thead",
    "tbody",
    "tr",
    "th",
    "td",
    "abbr",
    "hr",
    "span",
}
ALLOWED_ATTRIBUTES = {"a": {"href", "title"}, "abbr": {"title"}, "th": {"scope"}}
ALLOWED_URL_SCHEMES = {"https", "mailto"}

_SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def clean_html(value: str) -> str:
    return nh3.clean(
        _CONTROL_RE.sub("", value),
        tags=ALLOWED_TAGS,
        attributes=ALLOWED_ATTRIBUTES,
        url_schemes=ALLOWED_URL_SCHEMES,
        link_rel="noopener noreferrer nofollow",
        strip_comments=True,
    ).strip()


def plain_text(value: str) -> str:
    """Strip all markup and control characters; collapse whitespace."""
    text = nh3.clean(_CONTROL_RE.sub("", value), tags=set(), attributes={})
    # Decode entities once, then drop angle brackets so the value can never form markup
    # even if a consumer forgets to escape it. Consumers must still output-encode.
    text = html.unescape(text).replace("<", "").replace(">", "")
    return " ".join(text.split())


def slugify(value: str, max_length: int = 180) -> str:
    norm = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode("ascii").lower()
    slug = re.sub(r"[^a-z0-9]+", "-", norm).strip("-")
    slug = re.sub(r"-{2,}", "-", slug)[:max_length].strip("-")
    return slug


def is_valid_slug(value: str) -> bool:
    return 2 <= len(value) <= 180 and bool(_SLUG_RE.fullmatch(value))


def escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
