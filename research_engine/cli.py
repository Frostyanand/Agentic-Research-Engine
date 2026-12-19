"""CLI: research-engine serve|search|fetch|context|answer|research|doctor|eval"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys

from . import __version__


def _print(obj) -> None:
    sys.stdout.buffer.write((obj if isinstance(obj, str) else json.dumps(obj, indent=2, ensure_ascii=False)).encode() + b"\n")


def opt_out_of_power_throttling() -> bool:
    """Windows 11 EcoQoS throttles hidden background processes (like a service Core starts with no window) onto
    efficiency cores at low clock: CPU-bound ranking ran ~5x slower. Opt this process out (no-op elsewhere)."""
    if sys.platform != "win32":
        return False
    import ctypes
    from ctypes import wintypes

    class PROCESS_POWER_THROTTLING_STATE(ctypes.Structure):
        _fields_ = [("Version", wintypes.ULONG), ("ControlMask", wintypes.ULONG), ("StateMask", wintypes.ULONG)]

    execution_speed = 0x1
    ignore_timer_resolution = 0x4
    state = PROCESS_POWER_THROTTLING_STATE(1, execution_speed | ignore_timer_resolution, 0)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    kernel32.SetProcessInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    kernel32.SetProcessInformation.restype = wintypes.BOOL
    process_power_throttling = 4
    ok = kernel32.SetProcessInformation(kernel32.GetCurrentProcess(), process_power_throttling,
                                        ctypes.byref(state), ctypes.sizeof(state))
    return bool(ok)


def cmd_serve(args) -> int:
    import uvicorn

    if opt_out_of_power_throttling():
        logging.getLogger("research_engine").info("opted out of Windows power throttling (EcoQoS)")

    from .config import load_settings
    from .service import create_app

    s = load_settings()
    app = create_app()
    server = uvicorn.Server(uvicorn.Config(app, host=s.service.host, port=args.port or s.service.port,
                                           log_level="info", access_log=False))
    app.state.server = server
    server.run()
    return 0


async def _run(args) -> int:
    from .deps import Deps
    from .format import fmt_answer, fmt_context, fmt_fetch, fmt_search
    from .research.orchestrator import deep_research
    from .research.quick import build_context, quick_answer

    deps = Deps.create()
    try:
        if args.cmd == "search":
            r = await deps.search.search(args.query, max_results=args.n, focus=args.focus, time_range=args.time)
            _print(r.model_dump() if args.json else fmt_search(r.model_dump()))
        elif args.cmd == "fetch":
            r = await deps.fetcher.fetch(args.url, render=args.render)
            _print(r.model_dump() if args.json else fmt_fetch(r.model_dump()))
        elif args.cmd == "context":
            r = await build_context(args.question, deps=deps, focus=args.focus, time_range=args.time)
            _print(r.model_dump() if args.json else fmt_context(r.model_dump()))
        elif args.cmd == "answer":
            r = await quick_answer(args.question, deps=deps, focus=args.focus, time_range=args.time)
            _print(r.model_dump() if args.json else fmt_answer(r.model_dump()))
        elif args.cmd == "research":
            def emit(t, m="", d=None):
                print(f"  [{t}] {m}", file=sys.stderr, flush=True)
            r = await deep_research(args.question, deps=deps, depth=args.depth, focus=args.focus,
                                    max_pages=args.max_pages, emit=emit)
            _print(r.model_dump() if args.json else fmt_answer(r.model_dump()))
    finally:
        await deps.close()
    return 0


def cmd_doctor(args) -> int:
    from . import paths
    from .config import load_settings
    from .rank.models import Embedder, Reranker
    from .search.router import build_providers

    s = load_settings()
    ok = True
    print(f"research-engine {__version__}")
    print(f"  workspace : {paths.workspace()}")
    print(f"  fabric    : {paths.fabric_root() or '(standalone)'}")
    provs = build_providers(s)
    print("  search    : " + ", ".join(f"{n}{'' if p.available() else ' (off)'}" for n, p in provs.items()))
    import os
    bp = os.environ.get("PLAYWRIGHT_BROWSERS_PATH") or str(paths.MODULE_DIR / ".browsers")
    from pathlib import Path
    has_browser = any(Path(bp).glob("chromium*")) if Path(bp).exists() else False
    print(f"  browser   : {'chromium installed' if has_browser else 'MISSING (run SETUP.bat) - JS pages will fall back to HTTP'}")
    if args.warm:
        e, r = Embedder(s.rank.embed_model), Reranker(s.rank.rerank_model)
        print(f"  embedder  : {'ok' if e.available else 'FAILED'} ({s.rank.embed_model})")
        print(f"  reranker  : {'ok' if r.available else 'FAILED'} ({s.rank.rerank_model})")
        ok = ok and e.available and r.available
    import httpx
    try:
        core = httpx.get(f"{s.llm.core_url}/health", timeout=3).json().get("ok")
    except Exception:
        core = False
    print(f"  core      : {'reachable' if core else 'not reachable'} ({s.llm.core_url}) -> local LLM {s.llm.local_model}")
    try:
        cloud = httpx.get(f"{s.llm.cloud_url}/health", timeout=3).status_code < 500
    except Exception:
        cloud = False
    print(f"  cloud     : {'reachable' if cloud else 'not reachable'} ({s.llm.cloud_url})")
    return 0 if ok else 1


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    if sys.platform == "win32":
        try:
            sys.stdout.reconfigure(encoding="utf-8")
            sys.stderr.reconfigure(encoding="utf-8")
        except Exception:
            pass
    p = argparse.ArgumentParser(prog="research-engine")
    sub = p.add_subparsers(dest="cmd", required=True)
    sp = sub.add_parser("serve")
    sp.add_argument("--port", type=int, default=0)
    d = sub.add_parser("doctor")
    d.add_argument("--warm", action="store_true", help="download/load ranking models")
    for name, arg in (("search", "query"), ("context", "question"), ("answer", "question"), ("research", "question")):
        c = sub.add_parser(name)
        c.add_argument(arg)
        c.add_argument("--focus", default="web")
        c.add_argument("--time", default=None, choices=[None, "day", "week", "month", "year"])
        c.add_argument("--json", action="store_true")
        if name == "search":
            c.add_argument("-n", type=int, default=10)
        if name == "research":
            c.add_argument("--depth", default="auto", choices=["auto", "quick", "standard", "deep"])
            c.add_argument("--max-pages", type=int, default=None)
    f = sub.add_parser("fetch")
    f.add_argument("url")
    f.add_argument("--render", default="auto", choices=["auto", "never", "always"])
    f.add_argument("--json", action="store_true")
    bn = sub.add_parser("bench", help="depth benchmark against the running service")
    bn.add_argument("--url", default=None)
    bn.add_argument("--only", default="")
    bn.add_argument("--profile", default=None)
    bc = sub.add_parser("browsecomp", help="run a sample of OpenAI's BrowseComp against the running service")
    bc.add_argument("--csv", required=True)
    bc.add_argument("--n", type=int, default=20)
    bc.add_argument("--seed", type=int, default=1)
    bc.add_argument("--profile", default="cloud")
    bc.add_argument("--concurrency", type=int, default=2)
    bc.add_argument("--max-pages", type=int, default=120)
    bc.add_argument("--baseline", action="store_true", help="no search: judge model answers from memory")
    bc.add_argument("--judge", default="openai/gpt-oss-120b")
    bc.add_argument("--url", default=None)
    e = sub.add_parser("eval")
    e.add_argument("--mode", default="quick", choices=["context", "quick", "deep"])
    e.add_argument("--limit", type=int, default=0)
    args = p.parse_args(argv)
    if args.cmd == "serve":
        return cmd_serve(args)
    if args.cmd == "doctor":
        return cmd_doctor(args)
    if args.cmd == "bench":
        from .bench import main as bench_main
        from .config import load_settings
        url = args.url or f"http://127.0.0.1:{load_settings().service.port}"
        return bench_main(url, [x for x in args.only.split(",") if x] or None, profile=args.profile)
    if args.cmd == "browsecomp":
        from .browsecomp import main as bc_main
        from .config import load_settings
        args.url = args.url or f"http://127.0.0.1:{load_settings().service.port}"
        return bc_main(args)
    if args.cmd == "eval":
        from .evals import run as run_eval
        return asyncio.run(run_eval(mode=args.mode, limit=args.limit))
    return asyncio.run(_run(args))


if __name__ == "__main__":
    raise SystemExit(main())
