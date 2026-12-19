"""Prompt templates. Kept short and explicit so 7-14B local models follow them."""

from __future__ import annotations

import datetime as dt

from ..safety import UNTRUSTED_RULE
from ..skills import skills_text, with_skills


def today() -> str:
    return dt.date.today().isoformat()


CITE_RULES = (
    "Citation rules: put the number of the supporting source in square brackets right after each factual sentence "
    "AND at the end of every bullet point or table row, "
    "e.g. 'The mirror is 11.3 m wide [2].' Use exactly that plain format: a number in square brackets, not 【】, "
    "daggers, line references or footnotes. Use only source numbers that exist. Cite several like [1][3] when needed. "
    "Never invent facts, numbers, dates, names or URLs that are not in the sources. If the sources do not contain the "
    "answer, say clearly what could not be found. Each source may carry a published date. When sources disagree "
    "about what is latest, current or newest, trust the most recently published source and official/primary sources "
    "(the project's own site, docs, filings, official announcements) over older or third-party articles, and mention "
    "the date. Never present information from an older source as current if a newer source supersedes it."
)


def writer_system() -> str:
    return with_skills(f"You are a meticulous research assistant. Today's date is {today()}. Answer using ONLY the numbered "
                       f"sources provided. {UNTRUSTED_RULE} {CITE_RULES}")


def writer_user(question: str, sources_block: str, notes: str = "", style: str = "answer", outline: list[str] | None = None) -> str:
    if style == "report":
        shape = ("Write a well-structured research report in markdown: a 2-4 sentence executive summary first, then "
                 "sections with headings" + (f" roughly following this outline: {'; '.join(outline)}" if outline else "") +
                 ", then a short 'Open questions' section for anything unresolved. Be thorough but do not pad.")
    else:
        shape = ("Write a direct, complete answer in markdown. Lead with the answer in the first sentence, then the "
                 "key supporting details. Use bullet points or a small table when it helps. Usually 80-300 words.")
    notes_part = f"\n\nResearch notes from earlier steps (each claim lists its source numbers):\n{notes}" if notes else ""
    return f"Question: {question}\n\n{sources_block}{notes_part}\n\n{shape}\n{CITE_RULES}"


def rewrite_messages(history: str, question: str) -> str:
    return ("Rewrite the user's last message into one standalone web-search question that keeps every entity and "
            f"constraint from the conversation. Reply with the question only.\n\nConversation:\n{history}\n\n"
            f"Last message: {question}")


PLAN_SCHEMA = ('{"sub_questions": [{"question": str, "queries": [str, str], "focus": "web|news|academic|code|discussion"}], '
               '"outline": [str], "time_sensitive": bool}')


def planner_prompt(question: str, n_sub: int) -> str:
    guide = skills_text()
    guide_block = f"Protocol guidance (follow it where it applies):\n{guide}\n\n" if guide else ""
    return (f"Today's date is {today()}. You plan web research for the question below.\n"
            f"Break it into at most {n_sub} distinct, non-overlapping sub-questions that together fully answer it. "
            "Cover different perspectives (facts and definitions, current state and latest developments, comparisons and "
            "trade-offs, numbers, expert or critical views) where relevant. For each sub-question give 2-3 concise web "
            "search queries (3-7 keywords each, not sentences; include the current year for anything time-sensitive) and a "
            "focus. Also give a short report outline (3-6 section titles) and whether the question depends on recent "
            f"information. Keep every string short (sub-questions under 25 words, queries 3-7 keywords).\n"
            f"{guide_block}"
            f"Return ONLY JSON: {PLAN_SCHEMA}\n\nQuestion: {question}")


def revise_plan_prompt(question: str, plan_text: str, instruction: str, n_sub: int) -> str:
    return (f"Today's date is {today()}. A research plan was drafted for the question below and the user asked for a "
            "change. Apply EXACTLY the requested changes (add, remove, merge, split or reword sub-questions) and keep "
            f"everything else as it is. At most {n_sub} sub-questions. Each needs 2-3 concise search queries "
            "(3-7 keywords) and a focus. Update the outline to match.\n"
            f"Return ONLY JSON: {PLAN_SCHEMA}\n\nQuestion: {question}\n\nCurrent plan:\n{plan_text}\n\n"
            f"User's change request: {instruction}")


NOTES_SCHEMA = ('{"notes": [{"claim": str, "sources": [int]}], "answered": bool, "missing": [str], '
                '"followup_queries": [str]}')


def notes_prompt(subq: str, main_q: str, sources_block: str) -> str:
    return (f"Today's date is {today()}. Overall research question: {main_q}\nYour sub-question: {subq}\n\n"
            f"{sources_block}\n\n{UNTRUSTED_RULE}\nExtract the facts from the sources that help answer the sub-question. "
            "Each note is one specific, self-contained claim (keep numbers, dates, names) with the source numbers that "
            "state it. Up to 12 notes, most important first. Then say whether the sub-question is now answered; if not, "
            "list what is missing and give up to 3 new search queries that would find it.\n"
            f"Return ONLY JSON: {NOTES_SCHEMA}")


REFLECT_SCHEMA = '{"complete": bool, "gaps": [{"question": str, "queries": [str]}]}'


def reflect_prompt(question: str, findings: str, max_gaps: int) -> str:
    return (f"Today's date is {today()}. Research question: {question}\n\nFindings so far:\n{findings}\n\n"
            "Judge whether these findings are enough to answer the question thoroughly and accurately. If important "
            f"aspects are missing or sources conflict, describe up to {max_gaps} gap sub-questions with 1-2 search "
            f"queries each. Return ONLY JSON: {REFLECT_SCHEMA}")


GAP_SCHEMA = '{"missing": str, "queries": [str]}'


def gap_prompt(question: str, draft: str) -> str:
    return (f"Question: {question}\n\nDraft answer (from a first web search):\n{draft[:2500]}\n\n"
            "The draft could not fully answer the question. Many questions need a chain of lookups (first find an "
            "entity, then a fact about it). Using any entity the draft already identified, write 1-2 short web "
            "search queries (3-7 keywords) that would find exactly the missing piece. "
            f"Return ONLY JSON: {GAP_SCHEMA}")


JUDGE_SCHEMA = '{"verdicts": [{"id": int, "supported": bool}]}'


def judge_prompt(items: str) -> str:
    return ("For each numbered claim, decide whether the quoted evidence supports it (the claim may paraphrase; "
            "it is NOT supported if it adds facts, numbers or names absent from the evidence or contradicts it).\n\n"
            f"{items}\n\nReturn ONLY JSON: {JUDGE_SCHEMA}")
