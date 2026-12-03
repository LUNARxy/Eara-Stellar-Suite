"""CMS allowlist and KYC plain text (OpenSpec `security-hardening` 11.3).

The scenarios the spec names are script tags, `on*` attributes, `javascript:`
URLs, iframes, `style` payloads and SVG. Each is asserted twice: against
`sanitize_html` (what a CMS field is stored as) and against `to_plain_text`
(what a KYC reason is stored as), because the two fields have different rules.

`api.v1.services.html_sanitizer` is pure and does not import `config`, so this
module does not need the app or a database.
"""

from __future__ import annotations

import pytest

from api.v1.services import html_sanitizer

SANITIZE_CASES = [
    # (payload, must_not_contain, must_contain)
    ('<script>alert(1)</script>', ["<script", "alert(1)"], []),
    ('<SCRIPT SRC="//evil.example/x.js"></SCRIPT>', ["<script", "evil"], []),
    ('<div onclick="alert(1)">hola</div>', ["onclick", "alert(1)"], ["hola"]),
    ('<img src=x onerror="alert(1)">', ["onerror", "alert(1)"], ["<img"]),
    ('<a href="javascript:alert(1)">link</a>', ["javascript:", "alert(1)"], ["<a", "link"]),
    ('<a href="JaVaScRiPt:alert(1)">link</a>', ["javascript:", "JaVaScRiPt"], ["link"]),
    ('<a href="java\tscript:alert(1)">link</a>', ["javascript:", "script:"], ["link"]),
    ('<a href="//evil.example/x">link</a>', ["//evil.example"], ["link"]),
    ('<iframe src="https://evil.example"></iframe>', ["<iframe", "evil"], []),
    ('<iframe srcdoc="<script>alert(1)</script>"></iframe>', ["iframe", "script"], []),
    ('<style>body{background:url(javascript:alert(1))}</style><p>ok</p>', ["<style", "background"], ["<p>ok</p>"]),
    ('<p style="position:fixed;top:0">ok</p>', ["style=", "position"], ["<p>ok</p>"]),
    ('<svg onload="alert(1)"><circle r="1"/></svg>', ["<svg", "onload", "circle"], []),
    ('<svg><script>alert(1)</script></svg>', ["<svg", "script", "alert"], []),
    ('<math><mtext><script>alert(1)</script></mtext></math>', ["<math", "mtext", "script"], []),
    ('<object data="x"></object><embed src="x">', ["<object", "<embed"], []),
    ('<form action="//evil"><input name="x"></form>', ["<form", "<input"], []),
    ('<marquee>hola</marquee>', ["<marquee", "hola"], []),
    ('<div data-x="1" class="c" id="i">hola</div>', ["data-x", "class=", "id="], ["hola"]),
    ('<!-- comentario --><p>hola</p>', ["comentario"], ["<p>hola</p>"]),
    ('<template><script>alert(1)</script></template>', ["template", "script"], []),
]

ALLOWED_CASES = [
    ("<p>Texto <strong>negrita</strong> y <em>cursiva</em></p>", ["<p>", "<strong>", "<em>"]),
    ("<ul><li>uno</li><li>dos</li></ul>", ["<ul>", "<li>uno</li>"]),
    ('<a href="https://example.com/x" title="t">link</a>', ["https://example.com/x", 'title="t"']),
    ('<a href="/relativo">rel</a>', ["/relativo"]),
    ('<a href="#ancla">ancla</a>', ["#ancla"]),
    ('<img src="https://cdn.example/x.png" alt="a">', ["https://cdn.example/x.png", 'alt="a"']),
    ("<h2>Título</h2><table><tr><td colspan=\"2\">x</td></tr></table>", ["<h2>", "colspan=\"2\""]),
]


@pytest.mark.parametrize("payload,forbidden,expected", SANITIZE_CASES)
def test_cms_payloads_are_stripped(payload, forbidden, expected):
    cleaned = html_sanitizer.sanitize_html(payload)

    for needle in forbidden:
        assert needle.lower() not in cleaned.lower(), (
            f"{needle!r} survived sanitization of {payload!r}: {cleaned!r}"
        )
    for needle in expected:
        assert needle.lower() in cleaned.lower(), (
            f"{needle!r} missing from sanitization of {payload!r}: {cleaned!r}"
        )


@pytest.mark.parametrize("payload,expected", ALLOWED_CASES)
def test_allowed_formatting_survives(payload, expected):
    cleaned = html_sanitizer.sanitize_html(payload)
    for needle in expected:
        assert needle in cleaned, f"{needle!r} missing from {cleaned!r}"


def test_sanitize_is_idempotent():
    payload = '<p>hola <strong>mundo</strong> <script>alert(1)</script></p>'
    once = html_sanitizer.sanitize_html(payload)
    twice = html_sanitizer.sanitize_html(once)
    assert once == twice


def test_sanitize_keeps_none_and_blank():
    assert html_sanitizer.sanitize_html(None) is None
    assert html_sanitizer.sanitize_html("") == ""


def test_unparseable_value_is_escaped_not_passed_through(monkeypatch):
    # A value the parser refuses must become text, never raw markup.
    monkeypatch.setattr(html_sanitizer, "_parse_fragment", lambda value: None)
    cleaned = html_sanitizer.sanitize_html("<script>alert(1)</script>")
    assert cleaned == "&lt;script&gt;alert(1)&lt;/script&gt;"


def test_truncation_keeps_result_parseable():
    payload = "<p>" + ("x" * 300) + "</p>"
    cleaned = html_sanitizer.sanitize_html(payload, max_length=120)
    assert len(cleaned) <= 120
    assert "<p>" in cleaned
    assert not cleaned.endswith("<")


def test_truncation_does_not_leave_half_an_entity():
    payload = "<p>" + ("a" * 100) + "&amp;" + ("b" * 100) + "</p>"
    cleaned = html_sanitizer.sanitize_html(payload, max_length=105)
    assert "&" not in cleaned.split("a")[-1][:1]
    assert not cleaned.endswith("&")


KYC_CASES = [
    "<script>alert(1)</script>",
    "<img src=x onerror=alert(1)>",
    "<b>Documento ilegible</b>",
    '<div style="position:fixed">Motivo</div>',
    '<a href="javascript:alert(1)">click</a>',
    "<iframe src=//evil></iframe>",
    "<svg onload=alert(1)></svg>",
]


@pytest.mark.parametrize("payload", KYC_CASES)
def test_kyc_text_never_keeps_markup(payload):
    cleaned = html_sanitizer.to_plain_text(payload)
    assert "<" not in cleaned
    assert ">" not in cleaned
    assert "javascript:" not in cleaned.lower()
    assert "onerror" not in cleaned.lower()
    assert "onload" not in cleaned.lower()


def test_kyc_text_keeps_the_words():
    assert html_sanitizer.to_plain_text("<b>Documento</b> ilegible") == "Documento ilegible"
    assert html_sanitizer.to_plain_text("El nombre no coincide") == "El nombre no coincide"


def test_kyc_text_drops_control_characters():
    assert html_sanitizer.to_plain_text("Motivo\x00 con\x07 control") == "Motivo con control"


def test_kyc_text_respects_max_length():
    assert len(html_sanitizer.to_plain_text("a" * 1500, max_length=1000)) == 1000


def test_sanitize_fields_only_touches_named_fields():
    cleaned = html_sanitizer.sanitize_fields(
        {"summary": "<script>x</script>ok", "name": "<b>nombre</b>"}, ["summary"]
    )
    assert cleaned["summary"] == "ok"
    # `name` is a plain-text column: it is not on the CMS list and is untouched
    # here because no endpoint hands it to the sanitizer.
    assert cleaned["name"] == "<b>nombre</b>"


def test_sanitize_loaded_does_not_mark_the_row_dirty():
    from sqlalchemy import Column, Integer, String, create_engine
    from sqlalchemy.orm import Session, declarative_base

    Base = declarative_base()

    class Row(Base):
        __tablename__ = "row"
        id = Column(Integer, primary_key=True)
        summary = Column(String(200))

    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        row = Row(summary="<script>x</script>hola")
        session.add(row)
        session.commit()

        html_sanitizer.sanitize_loaded(row, ["summary"])
        assert row.summary == "hola"
        assert not session.dirty, "sanitizing a served row must not schedule an UPDATE"
