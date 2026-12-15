"""Ordered, retryable SIM streams backed by the existing append-only audit."""

import asyncio
import json
from types import SimpleNamespace
from uuid import UUID

from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from forge.serving.schema import Cycle, Event, Measurement


class ReplayStream:
    """One sequential producer per worker. A restart rebuilds state from committed inputs."""

    def __init__(self, audit, cycle, event, measurement, acknowledged):
        self.acknowledged = acknowledged
        self.audit = audit
        self.lock = asyncio.Lock()
        self.routes = {
            "/v1/cycles": (Cycle, cycle),
            "/v1/events": (Event, event),
            "/v1/measurements": (Measurement, measurement),
        }
        self.run_id = None
        self.position = 0
        self.failed = False

    def restore(self, run_id):
        rows = self.audit.history(run_id)
        for position, bundle, path, body, response in rows:
            if bundle != self.audit.bundle_id or position != self.position:
                raise ValueError("historique ou modèle incompatible")
            schema, handler = self.routes[path]
            saved = json.loads(response)
            state = SimpleNamespace(restoring=True, saved=saved)
            result = handler(schema.model_validate_json(body), SimpleNamespace(state=state))
            if (
                path == "/v1/cycles"
                and result.decision.model_dump(mode="json") != saved["decision"]
            ):
                raise ValueError("décision différente à la reprise")
            self.position += 1
        for ack in self.audit.acknowledgements(run_id):
            self.acknowledged[ack["decision_id"]] = ack

    async def dispatch(self, request, call_next):
        try:
            run_id = UUID(request.headers["x-forge-run"]).hex
            position = int(request.headers["x-forge-sequence"])
        except (ValueError, KeyError):
            return JSONResponse({"detail": "identifiants de rejeu invalides"}, 422)
        polling = (
            request.method == "GET"
            and request.url.path.startswith("/v1/decisions/")
            and request.url.path.endswith("/ack")
        )
        if not polling and (request.method != "POST" or request.url.path not in self.routes):
            return JSONResponse({"detail": "route de rejeu invalide"}, 422)
        async with self.lock:
            if self.failed or self.run_id not in (None, run_id):
                return JSONResponse({"detail": "utiliser une session neuve"}, 409)
            if self.run_id is None:
                self.run_id = run_id
                try:
                    await run_in_threadpool(self.restore, run_id)
                except ValueError as error:
                    self.failed = True
                    return JSONResponse({"detail": str(error)}, 409)
                except Exception:
                    self.failed = True
                    raise
            if polling:
                return await call_next(request)
            if position < self.position:
                previous = self.audit.lookup(run_id, position)
                if previous and previous[:2] == (request.url.path, request.state.body):
                    return JSONResponse(json.loads(previous[2]))
                return JSONResponse({"detail": "message de rejeu différent"}, 409)
            if position != self.position:
                return JSONResponse({"detail": "séquence de rejeu discontinue"}, 409)
            request.state.replay = (run_id, position)
            return await call_next(request)
