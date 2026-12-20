"""Deep research: plan -> parallel sub-question workers -> reflect on gaps -> loop -> write report -> verify citations."""

from __future__ import annotations

import asyncio
import time

from ..budget import Budget
from ..llm.client import ChatMessage, complete_json
from ..llm.router import LLMUnavailable
from ..models import Answer
from . import prompts
from .planner import EFFORT, FOCI, Plan, SubQ, classify_effort, fallback_plan, plan
from .quick import is_time_sensitive, query_variants
from .quick import _evidence_budget, finalize, rank
from .worker import Findings, RunContext, research_subquestion
from .writer import write_answer


def deps_for(deps, profile: str | None):
    """Deps whose LLM router follows a protocol profile (cloud | hybrid | local | custom from config)."""
    import dataclasses

    name = profile or deps.settings.protocol.default_profile
    profiles = deps.settings.protocol.profiles.as_dict()
    if name not in profiles:
        raise ValueError(f"unknown profile {name!r}; available: {sorted(profiles)}")
    prof = profiles[name] or {}
    if not prof or not hasattr(deps.llm, "derive"):
        return deps
    return dataclasses.replace(deps, llm=deps.llm.derive(roles=prof.get("roles"), cloud_models=prof.get("models")))


def plan_to_dict(effort: str, the_plan, budget_pages: int, profile: str | None = None) -> dict:
    return {"effort": effort, "profile": profile, "time_sensitive": the_plan.time_sensitive, "outline": the_plan.outline,
            "degraded": the_plan.degraded,
            "sub_questions": [{"question": s.question, "queries": s.queries, "focus": s.focus}
                              for s in the_plan.sub_questions],
            "max_pages": budget_pages}


def plan_from_dict(data: list | dict, question: str) -> Plan:
    """Build a Plan from a user-approved/edited plan: a list of sub-question strings/dicts, or a plan_to_dict()."""
    items = data.get("sub_questions", []) if isinstance(data, dict) else data
    outline = [str(o) for o in (data.get("outline") or [])] if isinstance(data, dict) else []
    subs = []
    for it in items or []:
        q = str(it.get("question", "")).strip() if isinstance(it, dict) else str(it).strip()
        if not q:
            continue
        queries = [str(x) for x in it.get("queries", []) if str(x).strip()] if isinstance(it, dict) else []
        focus = str(it.get("focus") or "web") if isinstance(it, dict) else "web"
        subs.append(SubQ(q, queries or query_variants(q), focus if focus in FOCI else "web"))
    ts = bool(data.get("time_sensitive")) if isinstance(data, dict) else is_time_sensitive(question)
    return Plan(subs, outline, ts or is_time_sensitive(question)) if subs else fallback_plan(question)


async def make_plan(question: str, *, deps, depth: str = "auto", focus: str = "web", max_pages: int | None = None,
                    profile: str | None = None) -> dict:
    """Scope a research run WITHOUT running it (strong planner only): lets a user or master approve/edit the plan."""
    deps = deps_for(deps, profile)
    effort = classify_effort(question) if depth in ("auto", "", None) else depth
    if effort not in EFFORT:
        effort = "standard"
    try:
        planner = await deps.llm.get("planner")
    except LLMUnavailable:
        planner = None
    the_plan = await plan(question, effort, planner)
    if focus != "web":
        for sq in the_plan.sub_questions:
            sq.focus = focus
    pages = min(deps.settings.research.max_pages_cap, max_pages or EFFORT[effort]["pages"])
    return plan_to_dict(effort, the_plan, pages, profile or deps.settings.protocol.default_profile)


async def revise_plan(question: str, plan: dict | list, instruction: str, *, deps, profile: str | None = None) -> dict:
    """Apply the user's natural-language change request to a plan with the strong planner (the master only relays
    the user's words, so a small master model never has to rewrite the list itself)."""
    deps = deps_for(deps, profile)
    current = plan_from_dict(plan, question)
    effort = plan.get("effort", "deep") if isinstance(plan, dict) else "deep"
    n_sub = max(EFFORT.get(effort, EFFORT["deep"])["sub"], len(current.sub_questions) + 2)
    text = "\n".join(f"{i + 1}. {s.question}  [queries: {'; '.join(s.queries)}]" for i, s in enumerate(current.sub_questions))
    planner = await deps.llm.get("planner")
    data = None
    for attempt in range(2):
        try:
            data = await complete_json(planner, [ChatMessage("user", prompts.revise_plan_prompt(
                question, text, instruction, n_sub))], prompts.PLAN_SCHEMA, max_tokens=4000 if attempt else 3000)
            if isinstance(data, dict) and data.get("sub_questions"):
                break
        except Exception:
            data = None
    if not (isinstance(data, dict) and data.get("sub_questions")):
        raise LLMUnavailable("the planner could not apply that change")
    revised = plan_from_dict({"sub_questions": data["sub_questions"], "outline": data.get("outline") or current.outline,
                              "time_sensitive": current.time_sensitive}, question)
    pages = plan.get("max_pages") if isinstance(plan, dict) else None
    return plan_to_dict(effort, revised, pages or EFFORT[effort]["pages"], profile or deps.settings.protocol.default_profile)


def _report_tokens(deps, writer) -> int:
    """Cloud writers (incl. reasoning models that think before answering) get a roomy cap; local ones stay under ctx."""
    if str(getattr(writer, "name", "")).startswith("cloud"):
        return int(deps.settings.protocol.get("writer_tokens_deep", 8000))
    return min(2400, int(deps.settings.llm.local_num_ctx * 0.3))


def _findings_text(findings: list[Findings], url_num: dict[str, int] | None = None, limit_chars: int = 7000) -> str:
    lines = []
    for f in findings:
        lines.append(f"## {f.subq.question} ({'answered' if f.answered else 'partial'})")
        for n in f.notes:
            refs = "".join(f"[{url_num[u]}]" for u in n.urls if url_num and u in url_num) if url_num else ""
            lines.append(f"- {n.claim} {refs}".rstrip())
        if f.missing:
            lines.append(f"  missing: {'; '.join(f.missing)}")
    text = "\n".join(lines)
    return text[:limit_chars]


async def deep_research(question: str, *, deps, depth: str = "auto", focus: str = "web", max_pages: int | None = None,
                        max_seconds: float | None = None, time_range: str | None = None, emit=None,
                        cancel: asyncio.Event | None = None, profile: str | None = None, plan_override=None,
                        reverify: bool | None = None) -> Answer:
    started = time.monotonic()
    deps = deps_for(deps, profile)
    emit = emit or (lambda *a, **k: None)
    effort = classify_effort(question) if depth in ("auto", "", None) else depth
    if effort not in EFFORT:
        effort = "standard"
    cfg = EFFORT[effort]
    cap = deps.settings.research.max_pages_cap
    budget = Budget(max_seconds=max_seconds or cfg["seconds"], max_pages=min(cap, max_pages or cfg["pages"]),
                    max_llm_calls=cfg["llm"])
    warnings: list[str] = []
    writer = await deps.llm.get("writer")  # fail fast with LLMUnavailable
    try:
        planner = await deps.llm.get("planner")
    except LLMUnavailable:
        planner = None
    emit("plan", f"planning ({effort})", {"effort": effort})
    budget.spend_llm()
    if plan_override:  # a user/master-approved plan: skip planning, run exactly this
        the_plan = plan_from_dict(plan_override, question)
    else:
        the_plan = await plan(question, effort, planner)
    if focus != "web":
        for s in the_plan.sub_questions:
            s.focus = focus
    emit("plan", f"{len(the_plan.sub_questions)} sub-questions",
         {"sub_questions": [s.question for s in the_plan.sub_questions], "outline": the_plan.outline,
          "time_sensitive": the_plan.time_sensitive})
    run = RunContext(question=question, deps=deps, budget=budget, emit=emit, time_sensitive=the_plan.time_sensitive,
                     rounds=cfg["rounds"], time_range=time_range,
                     pages_per_subq=max(4, min(10, budget.max_pages // max(1, len(the_plan.sub_questions) * cfg["rounds"]))))
    sem = asyncio.Semaphore(deps.settings.research.parallel_workers)

    async def run_one(sq: SubQ) -> Findings:
        async with sem:
            if cancel and cancel.is_set():
                return Findings(subq=sq)
            return await research_subquestion(sq, run)

    findings: list[Findings] = []
    pending = list(the_plan.sub_questions)
    supervisor_round = 0
    while pending:
        if cancel and cancel.is_set():
            raise asyncio.CancelledError()
        findings.extend(await asyncio.gather(*(run_one(s) for s in pending)))
        pending = []
        supervisor_round += 1
        if effort == "quick" or supervisor_round >= cfg["rounds"] or budget.exhausted or budget.remaining_fraction < 0.3:
            break
        try:
            reflector = await deps.llm.get("planner")
            budget.spend_llm()
            data = await complete_json(reflector, [ChatMessage("user", prompts.reflect_prompt(
                question, _findings_text(findings), 2))], prompts.REFLECT_SCHEMA, max_tokens=500)
        except Exception:
            break
        if not isinstance(data, dict) or data.get("complete"):
            emit("reflect", "findings judged complete")
            break
        for g in (data.get("gaps") or [])[:2]:
            if isinstance(g, dict) and str(g.get("question", "")).strip():
                qs = [str(q) for q in (g.get("queries") or []) if str(q).strip()][:2] or [str(g["question"])]
                pending.append(SubQ(str(g["question"]).strip(), qs, focus))
        emit("reflect", f"{len(pending)} gap(s) to research", {"gaps": [p.question for p in pending]})
    if budget.exhausted:
        warnings.append("budget_exhausted")
        emit("budget", "budget exhausted - writing with the evidence gathered so far (beast mode)", budget.as_dict())
    all_chunks = [c for f in findings for c in f.chunks]
    top = await asyncio.to_thread(rank, deps, question, all_chunks, deps.settings.research.writer_chunks)
    # make sure every sub-question contributes evidence to the writer
    have = {c.id for c in top}
    for f in findings:
        for c in f.chunks[:2]:
            if c.id not in have:
                top.append(c)
                have.add(c.id)
    emit("write", f"writing report from {len(top)} evidence chunks and {sum(len(f.notes) for f in findings)} notes")
    from .writer import number_sources

    sources, _ = number_sources(top)
    url_num = {s.url: s.n for s in sources}
    notes = _findings_text(findings, url_num, limit_chars=5000)
    style = "report" if effort != "quick" else "answer"
    text, sources = await write_answer(question, top, writer, notes=notes, style=style, outline=the_plan.outline,
                                       max_evidence_tokens=_evidence_budget(deps),
                                       max_tokens=_report_tokens(deps, writer) if style == "report" else 1200)
    emit("verify", "verifying citations")
    stats = {"mode": "deep", "effort": effort, "sub_questions": [f.subq.question for f in findings],
             "queries": sum(len(f.queries_run) for f in findings), "pages_fetched": budget.pages,
             "unique_domains": len({s.url.split('/')[2] for s in sources if '//' in s.url}),
             "llm_calls": budget.llm_calls, "elapsed_s": round(time.monotonic() - started, 1), "llm": writer.name,
             "profile": profile or deps.settings.protocol.default_profile, "budget": budget.as_dict()}
    answer = await finalize(question, text, sources, top, deps, mode="deep", stats=stats, warnings=warnings,
                            focus=focus, time_sensitive=the_plan.time_sensitive)
    if (deps.settings.protocol.reverify if reverify is None else reverify) and answer.citation_report.get("unsupported"):
        emit("verify", "re-checking unverified claims against fresh sources")
        from .reverify import reverify_claims

        try:
            answer = await reverify_claims(answer, deps=deps, budget=budget, cancel=cancel,
                                           focus=focus, time_sensitive=the_plan.time_sensitive)
        except Exception as exc:  # never lose a finished report to the extra pass
            answer.warnings.append(f"reverify_failed: {type(exc).__name__}")
    emit("done", "research complete", {"sources": len(answer.sources)})
    return answer
