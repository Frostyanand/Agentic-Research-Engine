import pytest

from research_engine.evals import load_questions, matches

pytestmark = pytest.mark.unit


def test_questions_load():
    qs = load_questions()
    assert len(qs) >= 20 and all(q["aliases"] for q in qs)
    assert len({q["id"] for q in qs}) == len(qs)


def test_matches_accents_and_case():
    assert matches("Written by Gabriel García Márquez in 1967", ["garcia marquez"])
    assert not matches("Written by someone else", ["garcia marquez"])
