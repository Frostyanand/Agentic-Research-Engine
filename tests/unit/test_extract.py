import pytest

from research_engine.extract.html import extract_html, needs_js
from research_engine.extract.pdf import extract_pdf
from tests.site import ARTICLE, JS_ONLY, PDF

pytestmark = pytest.mark.unit


def test_extract_article():
    ex = extract_html(ARTICLE, "https://ex.com/article")
    assert ex.title == "Orbital Kittens Report"
    assert "11.3 metres" in ex.text and "Login" not in ex.text
    assert ex.published and ex.published.startswith("2026-11-20")
    assert "https://ex.com/second" in ex.links


def test_needs_js():
    ex = extract_html(JS_ONLY, "https://ex.com/js")
    assert needs_js(JS_ONLY, ex.text)
    assert not needs_js(ARTICLE, extract_html(ARTICLE).text)


def test_extract_pdf():
    title, text = extract_pdf(PDF)
    assert "4096 actuators" in text


def test_empty_html():
    assert extract_html("").text == ""
