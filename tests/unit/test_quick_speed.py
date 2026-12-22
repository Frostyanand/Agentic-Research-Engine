from research_engine.research.quick import needs_rewrite


def test_self_contained_question_skips_rewrite_even_with_history():
    hist = [{"role": "user", "content": "hi"}, {"role": "assistant", "content": "hello"}]
    assert needs_rewrite("What is the latest stable version of Node.js?", hist) is False


def test_no_earlier_turns_skips_rewrite():
    assert needs_rewrite("What about it?", None) is False
    assert needs_rewrite("What about it?", [{"role": "user", "content": "What about it?"}]) is False


def test_follow_up_with_anaphora_or_very_short_gets_rewritten():
    hist = [{"role": "user", "content": "Who is the CEO of OpenAI?"}, {"role": "assistant", "content": "Sam Altman."}]
    assert needs_rewrite("And how old is he?", hist) is True
    assert needs_rewrite("Anthropic?", hist) is True
