import socket
import threading
import time

import pytest
import uvicorn

from research_engine.service import create_app
from tests.fakes import FakeLLM
from tests.helpers import make_deps
from tests.integration.test_deep_fake_llm import llm as deep_llm


class ApiServer:
    def __init__(self, deps):
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        self.port = s.getsockname()[1]
        s.close()
        self.base = f"http://127.0.0.1:{self.port}"
        app = create_app(deps)
        self.server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=self.port, log_level="error"))
        app.state.server = self.server
        self.thread = threading.Thread(target=self.server.run, daemon=True)

    def __enter__(self):
        self.thread.start()
        for _ in range(200):
            if self.server.started:
                break
            time.sleep(0.05)
        return self

    def __exit__(self, *a):
        self.server.should_exit = True
        self.thread.join(timeout=10)


@pytest.fixture
def api(tmp_path, site):
    deps = make_deps(tmp_path, site.base, deep_llm())
    with ApiServer(deps) as srv:
        yield srv


@pytest.fixture
def api_no_llm(tmp_path, site):
    deps = make_deps(tmp_path, site.base, None)
    with ApiServer(deps) as srv:
        yield srv
