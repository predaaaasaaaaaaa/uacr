"""Adapter host: discovers, loads, and supervises adapters/<id>/ plugins.

Contract: each adapter directory holds manifest.yaml + adapter.py exposing a
module-level ``Adapter`` class implementing uacr.adapter_api.AgentAdapter.
A broken adapter never takes the daemon down (rule A3).
"""

from __future__ import annotations

import asyncio
import importlib.util
import logging
import time
from pathlib import Path
from typing import Dict, Optional

import yaml

from uacr.adapter_api import AdapterConfig, AdapterInitError, AdapterStatus, AgentAdapter
from uacr.events import make_event

logger = logging.getLogger("uacr.adapters")

PROBE_INTERVAL_S = 30
RETRY_BASE_S = 2
RETRY_CAP_S = 60


class LoadedAdapter:
    def __init__(self, adapter_id: str, manifest: dict, adapter: AgentAdapter):
        self.id = adapter_id
        self.manifest = manifest
        self.adapter = adapter
        self.state = "loading"  # loading | ok | degraded | unavailable
        self.detail = ""
        self.remedy = ""


class AdapterHost:
    def __init__(self, home: Path, cfg: dict, publish):
        self.home = home
        self.cfg = cfg
        self.publish = publish  # async fn(evt)
        self.adapters: Dict[str, LoadedAdapter] = {}
        self._tasks: list[asyncio.Task] = []

    def _load_module(self, adapter_dir: Path):
        spec = importlib.util.spec_from_file_location(
            f"uacr_adapter_{adapter_dir.name}", adapter_dir / "adapter.py"
        )
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)  # type: ignore[union-attr]
        return module

    async def load_all(self) -> None:
        adapters_dir = self.home / "adapters"
        agent_cfg = self.cfg.get("agents", {})
        for adapter_dir in sorted(p for p in adapters_dir.iterdir() if p.is_dir()):
            manifest_path = adapter_dir / "manifest.yaml"
            if not manifest_path.exists():
                continue
            manifest = yaml.safe_load(manifest_path.read_text())
            adapter_id = manifest["id"]
            settings = agent_cfg.get(adapter_id, {})
            if not settings.get("enabled", True):
                logger.info("adapter %s disabled in config", adapter_id)
                continue
            try:
                module = self._load_module(adapter_dir)
                adapter: AgentAdapter = module.Adapter()
            except Exception as exc:  # noqa: BLE001
                logger.exception("failed to load adapter %s", adapter_id)
                await self.publish(make_event(
                    adapter_id, "adapter.error",
                    {"state": "unavailable", "detail": f"load error: {exc}"},
                ))
                continue
            loaded = LoadedAdapter(adapter_id, manifest, adapter)
            self.adapters[adapter_id] = loaded
            data_dir = self.home / "state" / "adapters" / adapter_id
            data_dir.mkdir(parents=True, exist_ok=True)
            config = AdapterConfig(
                id=adapter_id, manifest=manifest, settings=settings, data_dir=str(data_dir)
            )
            self._tasks.append(asyncio.create_task(
                self._supervise(loaded, config), name=f"adapter-{adapter_id}"
            ))

    async def _supervise(self, loaded: LoadedAdapter, config: AdapterConfig) -> None:
        backoff = RETRY_BASE_S
        announced_unavailable = False
        while True:
            try:
                await loaded.adapter.initialize(config, self.publish)
                loaded.state, loaded.detail = "ok", ""
                backoff = RETRY_BASE_S
                announced_unavailable = False
                await self.publish(make_event(
                    loaded.id, "adapter.status", {"state": "ok", "detail": "initialized"}
                ))
                await self._probe_loop(loaded)
            except AdapterInitError as exc:
                loaded.state, loaded.detail, loaded.remedy = "unavailable", str(exc), exc.remedy
                await self.publish(make_event(
                    loaded.id, "adapter.status",
                    {"state": "unavailable", "detail": f"{exc} — {exc.remedy}",
                     "announce": not announced_unavailable},
                ))
                announced_unavailable = True
            except Exception as exc:  # noqa: BLE001
                loaded.state, loaded.detail = "degraded", str(exc)
                logger.exception("adapter %s crashed; retrying in %ss", loaded.id, backoff)
                await self.publish(make_event(
                    loaded.id, "adapter.error", {"state": "degraded", "detail": str(exc)}
                ))
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, RETRY_CAP_S)

    async def _probe_loop(self, loaded: LoadedAdapter) -> None:
        """Poll get_status until it reports unavailable, then fall out to re-init."""
        while True:
            await asyncio.sleep(PROBE_INTERVAL_S)
            t0 = time.monotonic()
            try:
                status: AdapterStatus = await asyncio.wait_for(
                    loaded.adapter.get_status(), timeout=10
                )
            except Exception as exc:  # noqa: BLE001
                raise RuntimeError(f"status probe failed: {exc}") from exc
            status.latency_ms = round((time.monotonic() - t0) * 1000, 1)
            if status.state != loaded.state:
                loaded.state, loaded.detail = status.state, status.detail
                await self.publish(make_event(
                    loaded.id, "adapter.status",
                    {"state": status.state, "detail": status.detail,
                     "latency_ms": status.latency_ms},
                ))
            if status.state == "unavailable":
                raise RuntimeError(f"adapter reported unavailable: {status.detail}")

    def get(self, adapter_id: str) -> Optional[LoadedAdapter]:
        return self.adapters.get(adapter_id)

    def health(self) -> dict:
        return {
            aid: {"state": a.state, "detail": a.detail} for aid, a in self.adapters.items()
        }

    async def shutdown(self) -> None:
        for task in self._tasks:
            task.cancel()
        for loaded in self.adapters.values():
            try:
                await asyncio.wait_for(loaded.adapter.shutdown(), timeout=5)
            except Exception:  # noqa: BLE001
                pass
