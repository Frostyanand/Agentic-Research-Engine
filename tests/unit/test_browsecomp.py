import base64

import pytest

from research_engine.browsecomp import _key, decrypt

pytestmark = pytest.mark.unit


def _encrypt(plain: str, password: str) -> str:
    raw = plain.encode()
    return base64.b64encode(bytes(a ^ b for a, b in zip(raw, _key(password, len(raw))))).decode()


def test_decrypt_round_trip_and_key_length():
    secret = "The answer is 42 and the canary is long enough to wrap the sha256 key " * 3
    assert decrypt(_encrypt(secret, "canary-GUID"), "canary-GUID") == secret
    assert len(_key("x", 100)) == 100 and _key("x", 5) == _key("x", 100)[:5]
