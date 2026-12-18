import pytest

from research_engine.textutil import domain_of, near_duplicate, normalize_url, tokenize, truncate_tokens

pytestmark = pytest.mark.unit


def test_normalize_url_strips_tracking_and_fragment():
    assert normalize_url("https://Ex.com/a/?utm_source=x&b=1#f") == "https://ex.com/a?b=1"
    assert normalize_url("https://ex.com/a?fbclid=1&gclid=2") == "https://ex.com/a"
    assert normalize_url("http://ex.com:80/x/") == "http://ex.com/x"


def test_domain_of():
    assert domain_of("https://www.Python.org/downloads/") == "python.org"


def test_tokenize_drops_stopwords():
    assert tokenize("What is the latest Python 3.13 release?") == ["latest", "python", "3.13", "release"]


def test_near_duplicate():
    a = "The quick brown fox jumps over the lazy dog near the river bank in the morning light today."
    b = "The quick brown fox jumps over the lazy dog near the river bank in the morning light today!"
    c = "Completely different text about quantum computing hardware and error correction codes."
    assert near_duplicate(a, b)
    assert not near_duplicate(a, c)


def test_truncate_tokens():
    text = "Sentence one. " * 200
    out = truncate_tokens(text, 50)
    assert len(out) <= 50 * 4 + 2
