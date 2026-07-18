"""Mock agent speaking the same HTTP+SSE dialect as Hermes' api_server.

Used by tests/conformance.py to validate the Class-A (http-sse) adapter path
without touching the real Hermes. Behaviors:
  - input containing "UACR-PING-OK" → replies with exactly that marker
  - input containing "count slowly" → long run (many deltas), interruptible
  - anything else → short canned streamed answer
Run standalone:  python tests/mock_hermes.py [port]
"""

from __future__ import annotations

import asyncio
import json
import sys
import time
import uuid

from aiohttp import web

RUNS: dict[str, dict] = {}


def _sse(evt: dict) -> bytes:
    return f"data: {json.dumps(evt)}\n\n".encode()


async def post_runs(request: web.Request) -> web.Response:
    body = await request.json()
    text = body.get("input") or ""
    run_id = f"run_{uuid.uuid4().hex}"
    q: asyncio.Queue = asyncio.Queue()
    RUNS[run_id] = {"q": q, "cancelled": False, "status": "running"}

    async def produce():
        state = RUNS[run_id]
        try:
            if "count slowly" in text.lower():
                await q.put({"event": "tool.started", "run_id": run_id,
                             "tool": "counter", "preview": "1..1000"})
                for i in range(1, 1000):
                    if state["cancelled"]:
                        await q.put({"event": "run.cancelled", "run_id": run_id})
                        state["status"] = "cancelled"
                        return
                    await q.put({"event": "message.delta", "run_id": run_id,
                                 "delta": f"{i} "})
                    await asyncio.sleep(0.2)
            reply = "UACR-PING-OK" if "UACR-PING-OK" in text else \
                "This is the mock agent replying over the Hermes SSE dialect."
            for word in reply.split(" "):
                await q.put({"event": "message.delta", "run_id": run_id,
                             "delta": word + " "})
                await asyncio.sleep(0.03)
            await q.put({"event": "run.completed", "run_id": run_id,
                         "output": reply, "usage": {}})
            state["status"] = "completed"
            state["output"] = reply
        finally:
            await q.put(None)

    asyncio.create_task(produce())
    return web.json_response({"run_id": run_id, "status": "started"}, status=202)


async def get_events(request: web.Request) -> web.StreamResponse:
    run = RUNS.get(request.match_info["run_id"])
    if not run:
        return web.json_response({"error": "not found"}, status=404)
    resp = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
    await resp.prepare(request)
    while True:
        evt = await run["q"].get()
        if evt is None:
            break
        await resp.write(_sse(evt))
    return resp


async def post_stop(request: web.Request) -> web.Response:
    run = RUNS.get(request.match_info["run_id"])
    if not run:
        return web.json_response({"error": "not found"}, status=404)
    run["cancelled"] = True
    return web.json_response({"run_id": request.match_info["run_id"],
                              "status": "stopping"})


async def get_run(request: web.Request) -> web.Response:
    run = RUNS.get(request.match_info["run_id"])
    if not run:
        return web.json_response({"error": "not found"}, status=404)
    return web.json_response({"status": run["status"],
                              "output": run.get("output", "")})


async def health(_request: web.Request) -> web.Response:
    return web.json_response({"ok": True, "ts": time.time(), "mock": True})


def build_app() -> web.Application:
    app = web.Application()
    app.router.add_get("/health", health)
    app.router.add_post("/v1/runs", post_runs)
    app.router.add_get("/v1/runs/{run_id}", get_run)
    app.router.add_get("/v1/runs/{run_id}/events", get_events)
    app.router.add_post("/v1/runs/{run_id}/stop", post_stop)
    return app


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8899
    web.run_app(build_app(), host="127.0.0.1", port=port)
