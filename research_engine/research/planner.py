"""Effort classification (Anthropic scaling rules) and the research plan (sub-questions + outline)."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from ..llm.client import ChatMessage, complete_json
from . import prompts
from .quick import is_time_sensitive, query_variants

FOCI = {"web", "news", "academic", "code", "discussion"}
EFFORT = {
    #          sub-questions, rounds, pages, seconds, llm calls
    "quick": dict(sub=0, rounds=1, pages=8, seconds=90, llm=6),
    "standard": dict(sub=3, rounds=2, pages=36, seconds=300, llm=40),
    "deep": dict(sub=6, rounds=3, pages=120, seconds=900, llm=120),
}
_COMPLEX = re.compile(r"\b(compare|comparison|versus|vs\.?|pros and cons|trade-?offs?|analy[sz]e|analysis|report|"
                      r"comprehensive|in[- ]depth|deep dive|research|overview of|landscape|state of|survey|"
                      r"history of|strategy|market|evaluate|best .* for|which .* should)\b", re.I)


def classify_effort(question: str) -> str:
    q = question.strip()
    score = 0
    score += 2 if _COMPLEX.search(q) else 0
    score += 1 if len(q.split()) > 18 else 0
    score += 1 if q.count(",") + q.count(" and ") >= 2 else 0
    score += 1 if len(re.findall(r"\b[A-Z][a-zA-Z0-9]+\b", q)) >= 4 else 0
    if score >= 4:
        return "deep"
    if score >= 2:
        return "standard"
    return "quick"


@dataclass
class SubQ:
    question: str
    queries: list[str]
    focus: str = "web"


@dataclass
class Plan:
    sub_questions: list[SubQ]
    outline: list[str] = field(default_factory=list)
    time_sensitive: bool = False
    degraded: bool = False  # the planner model failed; this is the one-step fallback plan


def fallback_plan(question: str) -> Plan:
    return Plan([SubQ(question, query_variants(question))], [], is_time_sensitive(question))


async def plan(question: str, effort: str, llm) -> Plan:
    n_sub = EFFORT[effort]["sub"]
    if n_sub == 0 or llm is None:
        return fallback_plan(question)
    data = None
    for attempt in range(2):  # reasoning models can spend a small cap thinking and return nothing: retry with room
        try:
            data = await complete_json(llm, [ChatMessage("user", prompts.planner_prompt(question, n_sub))],
                                       prompts.PLAN_SCHEMA, max_tokens=4000 if attempt else 3000)
            if isinstance(data, dict) and data.get("sub_questions"):
                break
        except Exception:
            data = None
    if not (isinstance(data, dict) and data.get("sub_questions")):
        fb = fallback_plan(question)
        fb.degraded = True
        return fb
    subs = []
    for item in (data.get("sub_questions") or [])[:n_sub] if isinstance(data, dict) else []:
        if not isinstance(item, dict) or not str(item.get("question", "")).strip():
            continue
        queries = [str(q).strip() for q in (item.get("queries") or []) if str(q).strip()][:3]
        focus = str(item.get("focus") or "web").lower()
        subs.append(SubQ(str(item["question"]).strip(), queries or [str(item["question"]).strip()],
                         focus if focus in FOCI else "web"))
    if not subs:
        return fallback_plan(question)
    outline = [str(o) for o in (data.get("outline") or []) if str(o).strip()][:8]
    ts = bool(data.get("time_sensitive")) or is_time_sensitive(question)
    return Plan(subs, outline, ts)
