import os
import sys

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

pytestmark = pytest.mark.e2e


async def test_mcp_tools_against_service(api, site):
    env = dict(os.environ, RESEARCH_URL=api.base, PYTHONUTF8="1")
    params = StdioServerParameters(command=sys.executable, args=["-m", "research_engine.mcp_server"], env=env)
    async with stdio_client(params) as (r, w):
        async with ClientSession(r, w) as s:
            await s.initialize()
            tools = {t.name for t in (await s.list_tools()).tools}
            assert tools == {"web_search", "web_fetch", "web_crawl", "web_context", "web_answer", "deep_research",
                             "research_status"}
            res = await s.call_tool("web_search", {"query": "zorblax"})
            assert "1. " in res.content[0].text and site.base in res.content[0].text
            res = await s.call_tool("web_fetch", {"url": site.base + "/article"})
            assert "11.3 metres" in res.content[0].text
            res = await s.call_tool("web_context", {"question": "Zorblax-7 mirror"})
            assert "Sources:" in res.content[0].text
            res = await s.call_tool("deep_research", {"question": "Compare the Zorblax-7 telescope and its consortium "
                                                                  "leadership", "depth": "standard", "wait_seconds": 120})
            text = res.content[0].text
            assert "[1]" in text and "Sources:" in text
