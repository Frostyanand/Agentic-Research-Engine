"""BrowseComp runner (OpenAI's hard-to-find-facts benchmark; 1,266 questions, answers are short and checkable).

    python -m research_engine.cli browsecomp --csv <browse_comp_test_set.csv> [--n 20] [--seed 1]
        [--profile cloud] [--concurrency 2] [--baseline] [--max-pages 120]

The CSV is OpenAI's public file (XOR-encrypted per row with its canary, to keep questions out of training sets): get
it from https://openaipublic.blob.core.windows.net/simple-evals/browse_comp_test_set.csv and keep it OUT of git.
Questions are decrypted in memory only; the report stores indices, our answer and the gold answer, never the question.
Grading is an LLM judge (the cloud router) comparing our final answer with the gold answer, as in OpenAI's simple-evals.
`--baseline` asks the same judge model the question with NO search, to show what retrieval adds."""

from __future__ import annotations

import base64
import csv
import hashlib
import json
import random
import re
import time
from concurrent.futures import ThreadPoolExecutor

import httpx

from . import paths

SUFFIX = ("\n\nThis is a hard-to-find fact. Search thoroughly, cross-check candidates against EVERY constraint in the "
          "question, then finish with one line exactly: 'Exact Answer: <the short answer>'.")


def _key(password: str, length: int) -> bytes:
    digest = hashlib.sha256(password.encode()).digest()
    return digest * (length // len(digest)) + digest[: length % len(digest)]


def decrypt(ciphertext_b64: str, password: str) -> str:
    raw = base64.b64decode(ciphertext_b64)
    return bytes(a ^ b for a, b in zip(raw, _key(password, len(raw)))).decode("utf-8", "replace")


def load_questions(path: str) -> list[dict]:
    csv.field_size_limit(10_000_000)
    rows = []
    with open(path, encoding="utf-8", newline="") as f:
        for i, r in enumerate(csv.DictReader(f)):
            rows.append({"idx": i, "q": decrypt(r["problem"], r["canary"]), "gold": decrypt(r["answer"], r["canary"]),
                         "topic": r.get("problem_topic", "")})
    return rows


GRADER = """Judge whether the response's final answer matches the correct answer.
[question]: {q}
[response]: {resp}
[correct_answer]: {gold}
Extract the final exact answer from the response ('Exact Answer:' line if present). It is correct only if it is
equivalent to correct_answer (same entity/number, allowing trivial formatting differences and tiny numeric rounding);
a hedged list of several candidates, a wrong or missing answer is incorrect.
Reply with ONLY a JSON object: {{"extracted": "<final answer>", "correct": true|false}}"""


def _chat(cloud: str, model: str, prompt: str, max_tokens: int = 600, timeout: float = 120) -> str:
    r = httpx.post(f"{cloud}/v1/chat/completions", timeout=timeout, json={
        "model": model, "max_tokens": max_tokens, "temperature": 0,
        "messages": [{"role": "user", "content": prompt}]})
    r.raise_for_status()
    return r.json()["choices"][0]["message"].get("content") or ""


def grade(cloud: str, model: str, q: str, resp: str, gold: str) -> tuple[bool, str]:
    out = _chat(cloud, model, GRADER.format(q=q, resp=resp[-6000:], gold=gold), max_tokens=1500)
    m = re.search(r"\{.*\}", out, re.S)
    try:
        d = json.loads(m.group(0)) if m else {}
    except json.JSONDecodeError:
        d = {}
    return bool(d.get("correct")), str(d.get("extracted", ""))[:200]


def run_one(base: str, row: dict, args, cloud: str, judge: str) -> dict:
    t = time.monotonic()
    rec = {"idx": row["idx"], "gold": row["gold"][:120]}
    try:
        if args.baseline:
            resp = _chat(cloud, judge, row["q"] + "\n\nFinish with one line: 'Exact Answer: <answer>'.", 3000, 240)
            rec.update(pages=0, sources=0)
        else:
            with httpx.Client(timeout=3600) as c:
                body = {"question": row["q"] + SUFFIX, "depth": "deep", "max_pages": args.max_pages,
                        "profile": args.profile}
                job = c.post(f"{base}/v1/research", json=body).json()["job_id"]
                misses = 0
                while True:
                    time.sleep(8)
                    try:
                        r = c.get(f"{base}/v1/jobs/{job}")
                    except httpx.TransportError:
                        misses += 1
                        if misses >= 6:  # engine evicted/restarted: its in-memory jobs are gone
                            return {**rec, "correct": False, "error": "engine unreachable (job lost)",
                                    "wall_s": round(time.monotonic() - t, 1)}
                        continue
                    if r.status_code == 404:
                        return {**rec, "correct": False, "error": "job lost (engine restarted)",
                                "wall_s": round(time.monotonic() - t, 1)}
                    misses, st = 0, r.json()
                    if st["state"] in ("done", "error", "cancelled"):
                        break
            if st["state"] != "done":
                return {**rec, "correct": False, "error": st.get("error") or st["state"],
                        "wall_s": round(time.monotonic() - t, 1)}
            res = st["result"]
            resp = res["answer"]
            rec.update(pages=(res.get("stats") or {}).get("pages_fetched"), sources=len(res.get("sources") or []))
        ok, extracted = grade(cloud, judge, row["q"], resp, row["gold"])
        rec.update(correct=ok, extracted=extracted)
    except Exception as exc:
        rec.update(correct=False, error=f"{type(exc).__name__}: {exc}"[:200])
    rec["wall_s"] = round(time.monotonic() - t, 1)
    return rec


def main(args) -> int:
    from .config import load_settings

    s = load_settings()
    cloud, judge = s.llm.cloud_url.rstrip("/"), args.judge
    try:  # the running service knows the real cloud-router address (auto-discovered from the fabric)
        cloud = httpx.get(f"{args.url}/v1/status", timeout=60).json()["llm_models"]["cloud_url"].rstrip("/")
    except Exception:
        pass
    rows = load_questions(args.csv)
    random.Random(args.seed).shuffle(rows)
    rows = rows[: args.n]
    base = args.url
    mode = "baseline(no search)" if args.baseline else f"engine profile={args.profile}"
    print(f"BrowseComp: {len(rows)} questions, {mode}, concurrency {args.concurrency}", flush=True)
    results = []
    with ThreadPoolExecutor(args.concurrency) as ex:
        for rec in ex.map(lambda r: run_one(base, r, args, cloud, judge), rows):
            results.append(rec)
            done = sum(1 for x in results if x.get("correct"))
            print(f"  [{len(results)}/{len(rows)}] idx={rec['idx']} {'OK ' if rec.get('correct') else 'no '} "
                  f"{rec.get('wall_s')}s pages={rec.get('pages')} {rec.get('error', '')}  running {done}/{len(results)}",
                  flush=True)
    correct = sum(1 for x in results if x.get("correct"))
    summary = {"mode": mode, "n": len(results), "correct": correct, "accuracy": round(correct / max(1, len(results)), 3),
               "median_wall_s": sorted(x["wall_s"] for x in results)[len(results) // 2] if results else None,
               "seed": args.seed, "judge": judge}
    out = paths.workspace() / "evals" / f"{time.strftime('%Y%m%d-%H%M%S')}-browsecomp-{'baseline' if args.baseline else args.profile}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"summary": summary, "results": results}, indent=2), encoding="utf-8")
    print(json.dumps(summary), "\nreport:", out)
    return 0
