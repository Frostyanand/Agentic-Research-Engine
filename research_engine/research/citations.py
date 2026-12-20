"""Parse, renumber and verify [n] citations against the evidence they point to."""

from __future__ import annotations

import re

import numpy as np

from ..llm.client import ChatMessage, complete_json
from ..models import Chunk, Source
from ..textutil import tokenize
from . import prompts

CITE = re.compile(r"\[(\d{1,3}(?:\s*[,;]\s*\d{1,3})*)\]")
_SENT_SPLIT = re.compile(r"(?<=[.!?])(?:\s*\[\d[\d,;\s]*\])*\s+(?=[A-Z0-9*\-\"'(])")


_ALT_CITES = [
    (re.compile(r"【\s*(\d{1,3})(?:\s*†[^】]*)?\s*】"), r"[\1]"),        # gpt-oss: 【2†L1-L4】
    (re.compile(r"\[(\d{1,3})\s*†[^\]]*\]"), r"[\1]"),                 # [2†source]
    (re.compile(r"\[\^(\d{1,3})\]"), r"[\1]"),                          # footnote style [^2]
    (re.compile(r"\[(?:source|src|ref)\s*#?\s*(\d{1,3})\]", re.I), r"[\1]"),  # [source 2]
    (re.compile(r"\[(\d{1,3})\s*[-–]\s*(\d{1,3})\]"), lambda m: "".join(  # ranges [2-4]
        f"[{n}]" for n in range(int(m.group(1)), min(int(m.group(2)), int(m.group(1)) + 6) + 1))),
]


def normalize_citations(text: str) -> str:
    """Rewrite the citation styles different models use into plain [n] markers."""
    for pattern, repl in _ALT_CITES:
        text = pattern.sub(repl, text)
    return text


def cited_numbers(text: str) -> set[int]:
    return {int(n) for m in CITE.finditer(text) for n in re.split(r"[,;]\s*", m.group(1))}


def renumber(text: str, sources: list[Source]) -> tuple[str, list[Source]]:
    """Keep only cited sources, renumber them 1..k in order of first use, strip numbers that point nowhere."""
    text = normalize_citations(text)
    by_n = {s.n: s for s in sources}
    order: list[int] = []
    for m in CITE.finditer(text):
        for n in re.split(r"[,;]\s*", m.group(1)):
            n = int(n)
            if n in by_n and n not in order:
                order.append(n)
    mapping = {old: i + 1 for i, old in enumerate(order)}

    def sub(m):
        nums = []
        for n in re.split(r"[,;]\s*", m.group(1)):
            n = int(n)
            if n in mapping and mapping[n] not in nums:
                nums.append(mapping[n])
        return "".join(f"[{n}]" for n in nums)

    new_text = CITE.sub(sub, text)
    new_text = re.sub(r"[ \t]+([.,;:])", r"\1", new_text)
    new_sources = [by_n[old].model_copy(update={"n": mapping[old]}) for old in order]
    return new_text, new_sources


def split_claims(text: str) -> list[str]:
    claims = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or set(line) <= set("|-: "):
            continue
        claims.extend(s.strip() for s in _SENT_SPLIT.split(line) if s.strip())
    return claims


_NUM = re.compile(r"\d+(?:[.,]\d+)?")
_ENTITY = re.compile(r"(?<![.!?]\s)(?<!^)\b[A-Z][a-zA-Z\-]{2,}\b")


def _support(claim: str, evidence: str) -> float:
    """Lexical support 0..1: token recall, but every number and capitalised name in the claim must be in the evidence,
    and short claims need a higher recall to count."""
    body = CITE.sub("", claim)
    ct = set(tokenize(body))
    if not ct:
        return 1.0
    ev_lower = evidence.lower()
    for num in _NUM.findall(body):
        if num not in evidence and num.replace(",", "") not in evidence.replace(",", ""):
            return 0.0
    for ent in _ENTITY.findall(body):
        if ent.lower() not in ev_lower:
            return min(0.3, len(ct & set(tokenize(evidence))) / len(ct))
    recall = len(ct & set(tokenize(evidence))) / len(ct)
    if len(ct) <= 4:
        recall *= 0.7
    return recall


async def verify_citations(text: str, sources: list[Source], chunks: list[Chunk], llm=None, embedder=None,
                           strong_recall: float = 0.5, strong_cos: float = 0.72) -> tuple[str, dict]:
    """Check each cited claim against its sources' evidence. Unsupported (per LLM judge) citations are removed."""
    evidence: dict[int, str] = {}
    by_url: dict[str, list[str]] = {}
    for c in chunks:
        by_url.setdefault(c.url, []).append(c.text)
    for s in sources:
        evidence[s.n] = "\n".join(by_url.get(s.url, [])) or s.quote
    claims = [(c, sorted(cited_numbers(c))) for c in split_claims(text)]
    cited = [(c, ns) for c, ns in claims if ns]
    uncited = [c for c, ns in claims if not ns and len(tokenize(c)) >= 6 and not c.endswith(":")]
    report = {"claims": len(cited), "supported": 0, "unsupported": 0, "unverified": 0, "uncited_sentences": len(uncited),
              "unsupported_claims": []}
    if not cited:
        return text, report
    doubtful: list[tuple[int, str, list[int]]] = []
    cos_ok: dict[int, bool] = {}
    if embedder is not None:
        texts = [CITE.sub("", c) for c, _ in cited]
        ev_texts = ["\n".join(evidence.get(n, "") for n in ns if n in evidence)[:2000] for _, ns in cited]
        cv, ev = embedder.embed(texts), embedder.embed(ev_texts)
        if cv is not None and ev is not None:
            for i in range(len(cited)):
                cos_ok[i] = float(np.dot(cv[i], ev[i])) >= strong_cos
    for i, (claim, ns) in enumerate(cited):
        valid = [n for n in ns if n in evidence]
        best = max((_support(claim, evidence[n]) for n in valid), default=0.0)
        # Never let embedding cosine override a strict number/date mismatch (where _support returns 0.0)
        claim_nums = set(re.findall(r"\b\d+(?:[.,]\d+)?%?\b", CITE.sub("", claim)))
        has_num_ok = not claim_nums or any(all(num in evidence[n] for num in claim_nums) for n in valid)
        if best >= strong_recall or (cos_ok.get(i) and has_num_ok):
            report["supported"] += 1
        else:
            doubtful.append((i, claim, valid))
    if doubtful and llm is not None:
        for start in range(0, len(doubtful), 10):
            batch = doubtful[start : start + 10]
            items = "\n\n".join(
                f"Claim {k}: {CITE.sub('', claim).strip()}\nEvidence: "
                + " … ".join(evidence[n][:900] for n in ns[:2])
                for k, (_, claim, ns) in enumerate(batch))
            try:
                data = await complete_json(llm, [ChatMessage("user", prompts.judge_prompt(items))],
                                           prompts.JUDGE_SCHEMA, max_tokens=400)
                verdicts = {int(v.get("id")): bool(v.get("supported")) for v in data.get("verdicts", [])
                            if isinstance(v, dict) and str(v.get("id", "")).lstrip("-").isdigit()}
            except Exception:
                verdicts = {}
            for k, (_, claim, _ns) in enumerate(batch):
                if k not in verdicts:
                    report["unverified"] += 1
                elif verdicts[k]:
                    report["supported"] += 1
                else:
                    report["unsupported"] += 1
                    report["unsupported_claims"].append(CITE.sub("", claim).strip()[:200])
                    stripped = CITE.sub("", claim).rstrip()
                    text = text.replace(claim, stripped + " *(unverified)*", 1)
    else:
        report["unverified"] += len(doubtful)
    report["support_rate"] = round(report["supported"] / max(1, report["claims"]), 3)
    return text, report
