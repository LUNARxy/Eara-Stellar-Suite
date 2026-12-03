"""Allowlisted HTML for CMS content and plain text for everything else.

OpenSpec `security-hardening` 11.3, requirement "CMS content is allowlisted and
sanitized". Two rules, applied in both directions:

* **CMS content** (`invest.summary`, `description`, `proposal_to_investors`,
  news summaries, document/team/media descriptions, investor questions, phase
  status descriptions) may keep a small formatting allowlist. Anything else is
  removed when the request is written *and* again when the row is served, so a
  row that was stored before this module existed, or written by a future path
  that forgets to sanitize, still cannot execute in the administrator origin.
* **KYC text** (`kyc_no_valid_reason`, bank rejection reasons, free-text profile
  descriptions) is plain text. Markup is reduced to its text, never preserved.

Why a hand-written allowlist on top of `lxml` instead of a library: `bleach` is
deprecated, `nh3` would add a Rust-built wheel to a lockfile this repository
deliberately keeps frozen (see the `constraint-dependencies` note in
`pyproject.toml`), and `lxml` is already a dependency. The tree walk below is
small enough to audit and is covered by `tests/test_html_sanitizer.py`.

Design notes:

* Parsing is `lxml.html.fragment_fromstring` with a wrapper element, so a
  fragment (`<p>a</p><p>b</p>`) and a bare string both work.
* Disallowed *containers* are unwrapped (text survives: `<oops>text</oops>` ->
  `text`). Disallowed *active* elements (`script`, `style`, `iframe`, `svg`,
  `object`, form controls) are dropped with their content.
* No attribute outside the per-tag allowlist survives: no `style`, no `class`,
  no `id`, no `on*`, no `srcset`, no `formaction`. Attribute names are matched
  case-insensitively by the parser, and values are re-parsed by `lxml`, so
  `&#106;avascript:` is already decoded by the time it is inspected.
* Links accept only `http`, `https`, `mailto`, `tel` and relative paths. Protocol
  relative (`//host`) is refused.
* Input is length-capped before parsing to keep a pathological payload from
  costing more than the column it is destined for.
"""

from __future__ import annotations

import re
from typing import Iterable, Optional

import lxml.html
from lxml import etree

#: Tags kept in CMS content. Everything else is unwrapped (text kept) unless it
#: is listed in :data:`DROP_WITH_CONTENT`.
ALLOWED_TAGS = frozenset(
    {
        "a",
        "b",
        "blockquote",
        "br",
        "caption",
        "code",
        "dd",
        "del",
        "div",
        "dl",
        "dt",
        "em",
        "figcaption",
        "figure",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "hr",
        "i",
        "img",
        "ins",
        "li",
        "ol",
        "p",
        "pre",
        "s",
        "small",
        "span",
        "strong",
        "sub",
        "sup",
        "table",
        "tbody",
        "td",
        "tfoot",
        "th",
        "thead",
        "tr",
        "u",
        "ul",
    }
)

#: Active or document-level elements removed together with their content.
#: `svg` and `math` are dropped whole so their foreign-content children (which
#: `lxml.html` treats as ordinary elements) cannot sneak through.
DROP_WITH_CONTENT = frozenset(
    {
        "applet",
        "audio",
        "base",
        "basefont",
        "blink",
        "button",
        "canvas",
        "embed",
        "fieldset",
        "form",
        "frame",
        "frameset",
        "head",
        "html",
        "iframe",
        "input",
        "isindex",
        "keygen",
        "link",
        "listing",
        "map",
        "marquee",
        "math",
        "meta",
        "noembed",
        "noframes",
        "noscript",
        "object",
        "optgroup",
        "option",
        "output",
        "param",
        "plaintext",
        "portal",
        "script",
        "select",
        "source",
        "style",
        "svg",
        "template",
        "textarea",
        "title",
        "track",
        "video",
        "xmp",
    }
)

#: Per-tag attribute allowlist. There is no global attribute.
ALLOWED_ATTRIBUTES = {
    "a": frozenset({"href", "title"}),
    "img": frozenset({"src", "alt", "title", "width", "height"}),
    "td": frozenset({"colspan", "rowspan"}),
    "th": frozenset({"colspan", "rowspan", "scope"}),
    "ol": frozenset({"start"}),
}

_URL_ATTRIBUTES = frozenset({"href", "src"})
_SAFE_SCHEMES = ("http", "https", "mailto", "tel")
_NUMERIC_ATTRIBUTES = frozenset({"colspan", "rowspan", "start", "width", "height"})
#: `scope` on `th` is an enumerated token, not free text.
_SCOPE_VALUES = frozenset({"row", "col", "rowgroup", "colgroup"})

#: Hard ceiling on the input handed to the parser. Every CMS column in the
#: schema is far below this; a longer value is a payload, not content.
MAX_INPUT_LENGTH = 200_000

_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def _strip_control(value: str) -> str:
    return _CONTROL_CHARS.sub("", value)


def _normalize_scheme_probe(value: str) -> str:
    """Lowercase, control-free, whitespace-free form used to detect a scheme.

    `java\\tscript:` and `\\u0001JAVASCRIPT:` both collapse to `javascript:`,
    which is the point: the browser ignores those characters too.
    """
    return "".join(char for char in value if ord(char) > 0x20).lower()


def _is_safe_url(value: str) -> bool:
    if not value:
        return False
    probe = _normalize_scheme_probe(value)
    if not probe:
        return False
    # Refuse protocol-relative URLs: they are an off-site load with no scheme.
    if probe.startswith("//"):
        return False
    # A scheme is everything before the first `:` if no `/`, `?` or `#` comes
    # first. Relative paths (`page`, `./x`, `/x`, `#anchor`) have no scheme.
    head = re.split(r"[/?#]", probe, maxsplit=1)[0]
    if ":" not in head:
        return True
    return head.split(":", 1)[0] in _SAFE_SCHEMES


def _clean_attributes(element) -> None:
    tag = element.tag
    allowed = ALLOWED_ATTRIBUTES.get(tag, frozenset())
    for name in list(element.attrib):
        if name not in allowed:
            del element.attrib[name]
            continue
        value = element.attrib[name]
        if name in _URL_ATTRIBUTES:
            if _is_safe_url(value):
                element.attrib[name] = value.strip()
            else:
                del element.attrib[name]
        elif name in _NUMERIC_ATTRIBUTES:
            digits = re.sub(r"[^0-9]", "", value)
            if digits:
                element.attrib[name] = digits
            else:
                del element.attrib[name]
        elif name == "scope":
            if value.strip().lower() in _SCOPE_VALUES:
                element.attrib[name] = value.strip().lower()
            else:
                del element.attrib[name]
        else:
            element.attrib[name] = _strip_control(value)


def _drop(element) -> None:
    parent = element.getparent()
    if parent is None:
        return
    # Keep the tail text of a dropped node: it belongs to the parent.
    element.drop_tree()


def _unwrap(element) -> None:
    parent = element.getparent()
    if parent is None:
        return
    element.drop_tag()


def _parse_fragment(value: str):
    """Parse into a wrapper element, or return None when there is nothing."""
    if not value:
        return None
    if len(value) > MAX_INPUT_LENGTH:
        value = value[:MAX_INPUT_LENGTH]
    # `fragment_fromstring` raises on inputs it cannot make sense of; a value
    # that cannot be parsed is treated as text by the caller, never trusted.
    try:
        return lxml.html.fragment_fromstring(value, create_parent="div")
    except (etree.ParserError, ValueError):
        return None


def _serialize(wrapper) -> str:
    parts = []
    if wrapper.text:
        parts.append(_escape_text(wrapper.text))
    for child in wrapper:
        parts.append(etree.tostring(child, encoding="unicode", method="html"))
    return "".join(parts)


def _escape_text(text: str) -> str:
    return (
        text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    )


def _walk(wrapper, *, keep_content: bool) -> None:
    # A static list: dropping a subtree detaches its descendants, which are then
    # skipped by the `getparent() is None` check.
    for element in list(wrapper.iter()):
        if element is wrapper:
            continue
        if element.getparent() is None:
            continue
        if isinstance(element, (etree._Comment, etree._ProcessingInstruction)):
            _drop(element)
            continue
        tag = element.tag
        if not isinstance(tag, str):
            _drop(element)
            continue
        tag = tag.lower()
        if tag in DROP_WITH_CONTENT:
            _drop(element)
        elif tag not in ALLOWED_TAGS:
            if keep_content:
                _unwrap(element)
            else:
                _drop(element)
        else:
            _clean_attributes(element)


def sanitize_html(value: Optional[str], *, max_length: Optional[int] = None) -> Optional[str]:
    """Return `value` with only allowlisted markup, or `None`/`''` unchanged.

    `max_length` truncates the *result* at a tag boundary so a sanitized value
    still fits a `VARCHAR` column whose form field was validated against the
    pre-sanitization length.
    """
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        return value

    wrapper = _parse_fragment(value)
    if wrapper is None:
        return _escape_text(_strip_control(value))

    _walk(wrapper, keep_content=True)
    # `lxml` cannot always create a wrapper (e.g. an input that starts with a
    # doctype); fall back to escaped text rather than returning raw markup.
    result = _serialize(wrapper)
    result = _strip_control(result)
    if max_length is not None and len(result) > max_length:
        result = _truncate_html(result, max_length)
    return result


def _truncate_html(value: str, limit: int) -> str:
    cut = value[:limit]
    # Drop a trailing partial tag or entity so the stored value stays parseable.
    last_open = cut.rfind("<")
    last_close = cut.rfind(">")
    if last_open > last_close:
        cut = cut[:last_open]
    last_amp = cut.rfind("&")
    last_semicolon = cut.rfind(";")
    if last_amp > last_semicolon:
        cut = cut[:last_amp]
    return cut


def to_plain_text(value: Optional[str], *, max_length: Optional[int] = None) -> Optional[str]:
    """Normalize a value to plain text: markup is reduced to its text content.

    Used for KYC rejection reasons and free-text profile fields. The result
    contains no `<`, `>` or `&` from the payload's markup, so even a frontend
    that wrongly interpolates it as HTML shows characters, not elements. (Both
    frontends render it with `{{ }}`; this is the backend half of the pair.)
    """
    if value is None:
        return None
    if not isinstance(value, str):
        return value
    if not value.strip():
        return ""

    wrapper = _parse_fragment(value)
    if wrapper is None:
        text = value
    else:
        _walk(wrapper, keep_content=False)
        text = wrapper.text_content()

    text = _strip_control(text)
    # Collapse the runs of whitespace that markup removal leaves behind.
    text = re.sub(r"[ \t]{2,}", " ", text)
    text = text.strip()
    if max_length is not None and len(text) > max_length:
        text = text[:max_length]
    return text


def sanitize_fields(values: dict, fields: Iterable[str], *, max_lengths: Optional[dict] = None) -> dict:
    """Return a copy of `values` with `fields` run through :func:`sanitize_html`.

    `max_lengths` maps a field name to its column length so truncation happens
    on the sanitized value.
    """
    max_lengths = max_lengths or {}
    cleaned = dict(values)
    for field in fields:
        if field not in cleaned:
            continue
        cleaned[field] = sanitize_html(
            cleaned[field], max_length=max_lengths.get(field)
        )
    return cleaned


def plain_text_fields(values: dict, fields: Iterable[str], *, max_lengths: Optional[dict] = None) -> dict:
    max_lengths = max_lengths or {}
    cleaned = dict(values)
    for field in fields:
        if field not in cleaned:
            continue
        cleaned[field] = to_plain_text(
            cleaned[field], max_length=max_lengths.get(field)
        )
    return cleaned


def sanitize_loaded(record, fields: Iterable[str], *, max_lengths: Optional[dict] = None) -> None:
    """Sanitize attributes of an ORM instance **without marking it dirty**.

    The read paths of `invest`, news, documents, team, questions, media and
    status descriptions return ORM objects directly. Assigning to an attribute
    would schedule an `UPDATE` on the next flush, so the sanitized projection is
    written with `set_committed_value`, which changes what the JSON encoder sees
    and nothing else.
    """
    from sqlalchemy.orm.attributes import set_committed_value

    max_lengths = max_lengths or {}
    for field in fields:
        if not hasattr(record, field):
            continue
        current = getattr(record, field)
        if current is None:
            continue
        cleaned = sanitize_html(current, max_length=max_lengths.get(field))
        if cleaned != current:
            set_committed_value(record, field, cleaned)


def plain_text_loaded(record, fields: Iterable[str], *, max_lengths: Optional[dict] = None) -> None:
    from sqlalchemy.orm.attributes import set_committed_value

    max_lengths = max_lengths or {}
    for field in fields:
        if not hasattr(record, field):
            continue
        current = getattr(record, field)
        if current is None:
            continue
        cleaned = to_plain_text(current, max_length=max_lengths.get(field))
        if cleaned != current:
            set_committed_value(record, field, cleaned)
