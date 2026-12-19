import argparse
import threading

from ..settings import Settings
from . import command


@command("fake-llm", "serve a fake OpenAI-compatible model (no model, no network) for running the worker locally")
def fake_llm(settings: Settings, args: list[str]) -> int:
    from ..fake_llm import FakeLLM

    parser = argparse.ArgumentParser(prog="llm_worker fake-llm")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=11434)
    ns = parser.parse_args(args)

    server = FakeLLM(host=ns.host, port=ns.port)
    print(f"fake-llm: {server.base_url}", flush=True)
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        pass
    finally:
        server.close()
    return 0
