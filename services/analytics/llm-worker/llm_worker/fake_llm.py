"""A tiny OpenAI-compatible chat server: LOTUS -> LiteLLM -> HTTP -> here. No model, no network.

Used by the tests and by `python -m llm_worker fake-llm` (docker-compose.yml), so the worker runs without Ollama.
`answer(messages)` decides the reply (it cites the first evidence ids it sees); `mode` simulates failures:
'ok' | 'garbage' (an unhelpful answer) | 'error' (HTTP 500).
"""

from __future__ import annotations

import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

IDS = re.compile(r"\b(?:[ds]\d+:[a-z_0-9]+|c:\d+)\b")
_AGG = "from multiple documents"  # LOTUS sem_agg prompt


def default_answer(messages: list[dict]) -> str:
    content = str(messages[-1].get("content", ""))
    data = content.rsplit("Instruction:", 1)[0]
    ids = list(dict.fromkeys(IDS.findall(data)))
    if _AGG in content:
        return "[fake model] Over these days the values move away from the baseline " + _cite(ids, 3) + "."
    return "[fake model] Differs from the baseline " + _cite(ids, 2) + "."


def _cite(ids: list[str], n: int) -> str:
    return " ".join(f"[{i}]" for i in ids[:n])


class _Server(ThreadingHTTPServer):
    request_queue_size = 64  # LOTUS sends a whole batch at once; the default backlog of 5 refuses some of it
    daemon_threads = True


class FakeLLM:
    def __init__(self, answer=default_answer, host: str = "127.0.0.1", port: int = 0) -> None:
        self.answer, self.mode, self.requests = answer, "ok", []
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _send(self, code: int, body: dict) -> None:
                data = json.dumps(body).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                self._send(200, {"object": "list", "data": [{"id": "fake", "object": "model"}]})

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                fake.requests.append(body)
                if fake.mode == "error":
                    return self._send(500, {"error": {"message": "upstream down", "type": "server_error"}})
                content = "maybe?" if fake.mode == "garbage" else fake.answer(body["messages"])
                self._send(
                    200,
                    {
                        "id": "fake",
                        "object": "chat.completion",
                        "created": 0,
                        "model": body["model"],
                        "choices": [
                            {"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": content}}
                        ],
                        "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
                    },
                )

        self.server = _Server((host, port), Handler)
        self.base_url = f"http://{host}:{self.server.server_address[1]}/v1"
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self._thread.start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
