"""Evaluation harness: retrieval hit-rate (context), answer accuracy + citation support (quick/deep), latency.

Run: RESEARCH.bat eval --mode context|quick|deep [--limit N]. Writes <workspace>/evals/<ts>-<mode>.json."""

from __future__ import annotations

import json
import statistics
import time
import unicodedata
from importlib import resources

from . import paths

GATES = {"context": {"hit_rate": 0.85}, "quick": {"accuracy": 0.75, "support_rate": 0.8},
         "deep": {"accuracy": 0.75, "support_rate": 0.8}}


def load_questions() -> list[dict]:
    text = resources.files("research_engine").joinpath("eval_questions.jsonl").read_text(encoding="utf-8")
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def norm(text: str) -> str:
    text = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode().lower()
    return " ".join(text.replace("\u2019", "'").split())


def matches(text: str, aliases: list[str]) -> bool:
    t = norm(text)
    return any(norm(a) in t for a in aliases)


async def run(mode: str = "quick", limit: int = 0, deps=None) -> int:
    from .deps import Deps
    from .research.orchestrator import deep_research
    from .research.quick import build_context, quick_answer

    own = deps is None
    deps = deps or Deps.create()
    qs = load_questions()[: limit or None]
    rows = []
    try:
        for item in qs:
            t0 = time.monotonic()
            row = {"id": item["id"], "kind": item["kind"], "q": item["q"]}
            try:
                if mode == "context":
                    pack = await build_context(item["q"], deps=deps)
                    row["correct"] = matches(" ".join(c.text for c in pack.chunks), item["aliases"])
                    row["sources"] = len(pack.sources)
                else:
                    fn = quick_answer if mode == "quick" else deep_research
                    kw = {} if mode == "quick" else {"depth": "standard"}
                    ans = await fn(item["q"], deps=deps, **kw)
                    row["correct"] = matches(ans.answer, item["aliases"])
                    row["support_rate"] = ans.citation_report.get("support_rate", 0.0)
                    row["claims"] = ans.citation_report.get("claims", 0)
                    row["sources"] = len(ans.sources)
                    row["answer"] = ans.answer[:600]
            except Exception as exc:
                row["correct"] = False
                row["error"] = f"{type(exc).__name__}: {exc}"[:300]
            row["latency_s"] = round(time.monotonic() - t0, 1)
            rows.append(row)
            print(f"{'PASS' if row['correct'] else 'FAIL'} {row['latency_s']:6.1f}s {item['id']}"
                  + (f"  ({row.get('error')})" if row.get("error") else ""), flush=True)
    finally:
        if own:
            await deps.close()
    lat = [r["latency_s"] for r in rows]
    summary = {"mode": mode, "n": len(rows), "accuracy": round(sum(r["correct"] for r in rows) / max(1, len(rows)), 3),
               "latency_p50": statistics.median(lat) if lat else 0,
               "latency_p90": sorted(lat)[int(0.9 * (len(lat) - 1))] if lat else 0,
               "by_kind": {k: round(sum(r["correct"] for r in rows if r["kind"] == k) /
                                    max(1, sum(r["kind"] == k for r in rows)), 3) for k in {r["kind"] for r in rows}}}
    if mode == "context":
        # The context pack is LLM-free and single-round, so it cannot chain lookups (multi-hop needs the follow-up
        # round of quick/deep mode). Gate on single-hop questions; multi-hop is still reported in by_kind.
        single = [r for r in rows if r["kind"] != "multihop"]
        summary["hit_rate"] = round(sum(r["correct"] for r in single) / max(1, len(single)), 3)
    else:
        rates = [r["support_rate"] for r in rows if r.get("claims")]
        summary["support_rate"] = round(statistics.mean(rates), 3) if rates else 0.0
    gates = GATES[mode]
    summary["gates"] = {k: {"min": v, "actual": summary.get(k), "pass": (summary.get(k) or 0) >= v} for k, v in gates.items()}
    out = paths.workspace() / "evals"
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"{time.strftime('%Y%m%d-%H%M%S')}-{mode}.json"
    path.write_text(json.dumps({"summary": summary, "rows": rows}, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))
    print(f"report: {path}")
    return 0 if all(g["pass"] for g in summary["gates"].values()) else 1
