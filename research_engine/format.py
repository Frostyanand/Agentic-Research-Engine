"""Compact markdown renderings for MCP / CLI output (agents read these)."""

from __future__ import annotations


def fmt_sources(sources: list[dict]) -> str:
    lines = []
    for s in sources:
        date = f" ({s['published'][:10]})" if s.get("published") else ""
        lines.append(f"[{s['n']}] {s.get('title') or s['url']}{date} - {s['url']}")
    return "\n".join(lines)


def fmt_answer(a: dict) -> str:
    rep = a.get("citation_report") or {}
    out = [a.get("answer", "").strip(), "", "Sources:", fmt_sources(a.get("sources", []))]
    meta = (f"mode={a.get('mode')} pages={a.get('stats', {}).get('pages_fetched')} "
            f"citations_supported={rep.get('supported', 0)}/{rep.get('claims', 0)} "
            f"elapsed={a.get('stats', {}).get('elapsed_s')}s")
    out += ["", f"_({meta})_"]
    if a.get("warnings"):
        out.append("Warnings: " + "; ".join(a["warnings"]))
    return "\n".join(out)


def fmt_search(r: dict) -> str:
    lines = [f"Search: {r['query']} (providers: {', '.join(r.get('providers_used', []))})"]
    for i, h in enumerate(r.get("hits", []), 1):
        date = f" [{h['published'][:10]}]" if h.get("published") else ""
        lines.append(f"{i}. {h.get('title') or h['url']}{date}\n   {h['url']}\n   {h.get('snippet', '')[:300]}")
    if r.get("errors"):
        lines.append("Provider errors: " + "; ".join(f"{k}: {v}" for k, v in r["errors"].items()))
    return "\n".join(lines)


def fmt_fetch(r: dict) -> str:
    if not r.get("ok"):
        return f"FAILED to read {r['url']}: {r.get('error')} (status {r.get('status')})"
    date = f"\nPublished: {r['published']}" if r.get("published") else ""
    return f"# {r.get('title') or r['url']}\nURL: {r.get('final_url') or r['url']} (via {r.get('via')}){date}\n\n{r['text']}"


def fmt_context(p: dict) -> str:
    lines = [f"Evidence for: {p['question']}", ""]
    num = {s["url"]: s["n"] for s in p.get("sources", [])}
    for c in p.get("chunks", []):
        lines.append(f"[{num.get(c['url'], '?')}] {c['text']}\n")
    lines += ["Sources:", fmt_sources(p.get("sources", []))]
    return "\n".join(lines)
