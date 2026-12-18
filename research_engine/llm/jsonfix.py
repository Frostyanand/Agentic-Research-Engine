"""Pull JSON out of chatty / thinking-model output and repair common breakages."""

from __future__ import annotations

import json
import re

_THINK = re.compile(r"<think>.*?</think>", re.S | re.I)
_FENCE = re.compile(r"```(?:json)?\s*(.*?)```", re.S | re.I)


def strip_thinking(text: str) -> str:
    text = _THINK.sub("", text or "")
    if "</think>" in text:  # unterminated open tag at the start
        text = text.split("</think>", 1)[1]
    return text.strip()


def _balanced(text: str) -> str | None:
    starts = [i for i in (text.find("{"), text.find("[")) if i >= 0]
    if not starts:
        return None
    start = min(starts)
    stack, in_str, esc = [], False, False
    for i in range(start, len(text)):
        ch = text[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch in "{[":
            stack.append("}" if ch == "{" else "]")
        elif ch in "}]":
            if not stack:
                break
            stack.pop()
            if not stack:
                return text[start : i + 1]
    if stack:  # truncated output: close an open string, drop a dangling key/comma, close what is open
        tail = text[start:] + ('"' if in_str else "")
        tail = re.sub(r',\s*"[^"]*"\s*:?\s*$', "", tail) if not in_str else tail
        tail = re.sub(r"[,:]\s*$", "", tail)
        return tail + "".join(reversed(stack))
    return None


def _repair(s: str) -> str:
    s = re.sub(r",\s*([}\]])", r"\1", s)
    s = re.sub(r"(?<=[{,\s])'([^'\n]+?)'\s*:", r'"\1":', s)
    s = re.sub(r":\s*'([^'\n]*?)'(?=\s*[,}\]])", r': "\1"', s)
    s = s.replace("\u201c", '"').replace("\u201d", '"')
    s = re.sub(r"\bTrue\b", "true", re.sub(r"\bFalse\b", "false", re.sub(r"\bNone\b", "null", s)))
    return s


def extract_json(text: str):
    text = strip_thinking(text)
    candidates = [m.group(1) for m in _FENCE.finditer(text)] + [text]
    for cand in candidates:
        cand = cand.strip()
        for attempt in (cand, _balanced(cand)):
            if not attempt:
                continue
            for variant in (attempt, _repair(attempt)):
                try:
                    return json.loads(variant)
                except (json.JSONDecodeError, ValueError):
                    continue
    raise ValueError("no JSON found in model output")
