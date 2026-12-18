"""Single-worker local SIM API. Each application instance starts a new stream."""

import json
import math
import sqlite3
import time
from contextlib import asynccontextmanager, contextmanager
from copy import deepcopy
from pathlib import Path
from threading import Lock
from uuid import uuid4

import pandas as pd
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from threadpoolctl import ThreadpoolController, threadpool_limits

from forge.decision.policy import DecisionRecord, decide
from forge.decision.runs import ForgePolicy
from forge.registry import Bundle, current_bundle
from forge.serving.replay import ReplayStream
from forge.serving.schema import Acknowledgement, Cycle, Event, Measurement
from forge.sim.line import CycleOutput


class Prediction(BaseModel):
    decision_id: str
    bundle_id: str
    decision: DecisionRecord
    features: dict[str, float | None]
    latency_ms: float


class Audit:
    def __init__(self, path, bundle_id):
        self.path = Path(path)
        self.bundle_id = bundle_id
        self.session = uuid4().hex
        self.lock = Lock()
        self.db = None

    def connect(self):
        if self.db is None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            db = sqlite3.connect(self.path, check_same_thread=False)
            try:
                # Two local simulations can open a fresh SQLite file concurrently.
                for attempt in range(6):
                    try:
                        db.execute("PRAGMA journal_mode=WAL").fetchone()
                        break
                    except sqlite3.OperationalError as error:
                        if error.sqlite_errorcode != sqlite3.SQLITE_BUSY or attempt == 5:
                            raise
                        time.sleep(0.01 * 2**attempt)
                db.executescript("""
                CREATE TABLE IF NOT EXISTS audit (
                    id INTEGER PRIMARY KEY, ts TEXT DEFAULT CURRENT_TIMESTAMP,
                    session TEXT NOT NULL, bundle_id TEXT, method TEXT, path TEXT,
                    status INTEGER, body TEXT, response TEXT
                );
                CREATE INDEX IF NOT EXISTS audit_path ON audit(path);
                CREATE TABLE IF NOT EXISTS replay (
                    run_id TEXT, seq INTEGER, entry INTEGER REFERENCES audit(id), PRIMARY KEY(run_id,seq)
                );
                CREATE TRIGGER IF NOT EXISTS immutable_update BEFORE UPDATE ON audit
                BEGIN SELECT RAISE(ABORT, 'append only'); END;
                CREATE TRIGGER IF NOT EXISTS immutable_delete BEFORE DELETE ON audit
                BEGIN SELECT RAISE(ABORT, 'append only'); END;
            """)
            except Exception:
                db.close()
                raise
            self.db = db

    def history(self, run_id):
        with self.lock:
            self.connect()
            cursor = self.db.execute(
                """
                SELECT seq,bundle_id,path,body,response FROM replay JOIN audit ON audit.id=replay.entry
                WHERE run_id=? ORDER BY seq""",
                (run_id,),
            )
        yield from cursor

    def acknowledgements(self, run_id):
        with self.lock:
            self.connect()
            rows = self.db.execute(
                """
                SELECT a.response FROM audit a JOIN audit c
                ON a.path='/v1/decisions/' || json_extract(c.response,'$.decision_id') || '/ack'
                JOIN replay r ON r.entry=c.id
                WHERE r.run_id=? AND a.method='POST' AND a.status=200""",
                (run_id,),
            )
            return [json.loads(row[0]) for row in rows]

    def lookup(self, run_id, position):
        with self.lock:
            return self.db.execute(
                """
                SELECT path,body,response FROM replay JOIN audit ON audit.id=replay.entry
                WHERE run_id=? AND seq=?""",
                (run_id, position),
            ).fetchone()

    def append(self, request, status, result):
        with self.lock:
            self.connect()
            with self.db:
                cursor = self.db.execute(
                    "INSERT INTO audit(session,bundle_id,method,path,status,body,response) VALUES(?,?,?,?,?,?,?)",
                    (
                        self.session,
                        self.bundle_id,
                        request.method,
                        request.url.path,
                        status,
                        request.state.body,
                        json.dumps(result, allow_nan=False),
                    ),
                )

                if status == 200 and result is not None and hasattr(request.state, "replay"):
                    self.db.execute(
                        "INSERT INTO replay VALUES(?,?,?)",
                        (*request.state.replay, cursor.lastrowid),
                    )

    def close(self):
        if self.db:
            self.db.close()
            self.db = None


class Machine:
    def __init__(self, bundle):
        self.lock = Lock()
        self.run = ForgePolicy(bundle.models, bundle.params).new_run(bundle.scenario)
        self.last = None
        self.seen = set()

    @contextmanager
    def transaction(self, machine_id, cycle_id=None):
        # Keep immutable reference arrays and growing cycle indexes out of the snapshot.
        run = self.run
        state = run.stream.state
        monitor = run.monitor.machines[machine_id]
        saved = deepcopy(
            (state.machine(machine_id), run.memory(machine_id), monitor),
            {id(monitor.reference): monitor.reference},
        )
        try:
            yield
        except Exception:
            (
                state.machines[machine_id],
                run.machines[machine_id],
                run.monitor.machines[machine_id],
            ) = saved
            if cycle_id is not None:
                run.produced_at.pop(cycle_id, None)
                state.produced.pop(cycle_id, None)
            raise

    def check(self, timestamp, kind, key):
        # At equal times: measurements, then the finished cycle, then operator events.
        if (kind, key) in self.seen or (self.last and (timestamp, kind) < self.last):
            raise HTTPException(409, "message déjà traité ou hors ordre")

    def commit(self, timestamp, kind, key):
        self.last = (timestamp, kind)
        self.seen.add((kind, key))


def create_app(bundle: Bundle | None, audit_path="artifacts/audit.sqlite") -> FastAPI:
    bundle_id = bundle.bundle_id if bundle else None
    audit = Audit(audit_path, bundle_id)
    machines = {name: Machine(bundle) for name in bundle.models.drift.machines} if bundle else {}
    # Concurrent one-row sklearn calls contend for the same CPU thread pool.
    inference_lock = Lock()
    libraries = ThreadpoolController()
    index_lock = Lock()
    cycles = {}
    parts = set()
    decisions = set()
    acknowledged = {}

    @asynccontextmanager
    async def lifespan(app):
        try:
            with threadpool_limits(limits=1):
                yield
        finally:
            audit.close()

    service = FastAPI(
        title="Forge · qualité prédictive SIM",
        version="1.0",
        lifespan=lifespan,
        responses={503: {"description": "Modèle indisponible"}},
    )

    @service.middleware("http")
    async def log_request(request: Request, call_next):
        request.state.body = (await request.body()).decode("utf-8", errors="replace")
        request.state.logged = False
        try:
            if "x-forge-run" in request.headers and bundle:
                response = await replay.dispatch(request, call_next)
            elif replay.run_id and request.method == "POST" and request.url.path in replay.routes:
                response = JSONResponse({"detail": "rejeu actif"}, 409)
            else:
                response = await call_next(request)
        except Exception:
            audit.append(request, 500, None)
            raise
        if not request.state.logged:
            audit.append(request, response.status_code, None)
        return response

    @service.exception_handler(RequestValidationError)
    async def invalid(request, error):
        # Exclude input values: a non-finite float cannot be encoded in JSON.
        return JSONResponse(
            status_code=422,
            content={
                "detail": [
                    {"loc": e["loc"], "msg": e["msg"], "type": e["type"]} for e in error.errors()
                ]
            },
        )

    def log_success(request, result):
        if getattr(request.state, "restoring", False):
            return
        audit.append(request, 200, result)
        if hasattr(request.state, "replay"):
            replay.position += 1
        request.state.logged = True

    def require_model():
        if bundle is None:
            raise HTTPException(503, "aucun paquet actif")

    def machine_for(name):
        require_model()
        if name not in machines:
            raise HTTPException(422, "machine absente de la référence")
        return machines[name]

    @service.get("/health")
    def health():
        require_model()
        return {"status": "ok", "bundle_id": bundle_id}

    @service.get("/v1/model")
    def model():
        require_model()
        return bundle.manifest

    @service.get("/v1/machines/{machine_id}/state")
    def state(machine_id: str):
        machine = machine_for(machine_id)
        with machine.lock:
            run = machine.run
            current = run.stream.state.machine(machine_id)
            drift = run.monitor.status(machine_id)
            return {
                "machine_id": machine_id,
                "bundle_id": bundle_id,
                "cycles": current.cycles_seen,
                "last_ts": machine.last[0] if machine.last else None,
                "parts_since_change": current.parts_since_change,
                "drift_state": drift.state,
                "drift_reasons": drift.reasons,
                "last_measurement_ts": current.recent[-1].measured_ts if current.recent else None,
            }

    conflict = {409: {"description": "Doublon, message hors ordre ou référence inconnue"}}

    @service.post("/v1/events", responses=conflict)
    def event(item: Event, request: Request):
        machine = machine_for(item.machine_id)
        with machine.lock:
            machine.check(item.ts, 2, item.event_id)
            with machine.transaction(item.machine_id):
                row = item.model_dump()
                machine.run.record_event(row)
                machine.run.stream.on_event(row)
                log_success(request, {"event_id": item.event_id, "bundle_id": bundle_id})
            machine.commit(item.ts, 2, item.event_id)
            return {"event_id": item.event_id, "bundle_id": bundle_id}

    @service.post("/v1/measurements", responses=conflict)
    def measurement(item: Measurement, request: Request):
        require_model()
        with index_lock:
            ref = cycles.get(item.cycle_id)
        if not ref or ref[1] != item.part_id:
            raise HTTPException(409, "cycle ou pièce inconnue")
        machine = machine_for(ref[0])
        with machine.lock:
            machine.check(item.measured_ts, 0, item.measurement_id)
            with machine.transaction(ref[0]):
                row = item.model_dump()
                machine.run.record_measurement(ref[0], row)
                machine.run.stream.on_measurement(row)
                log_success(
                    request, {"measurement_id": item.measurement_id, "bundle_id": bundle_id}
                )
            machine.commit(item.measured_ts, 0, item.measurement_id)
            return {"measurement_id": item.measurement_id, "bundle_id": bundle_id}

    @service.post("/v1/cycles", responses=conflict)
    def cycle(item: Cycle, request: Request) -> Prediction:
        started = time.perf_counter()
        machine = machine_for(item.machine_id)
        with machine.lock:
            machine.check(item.end_ts, 1, item.cycle_id)
            with index_lock:
                if item.cycle_id in cycles or item.part_id in parts:
                    raise HTTPException(409, "cycle ou pièce déjà traité")
                cycles[item.cycle_id] = (item.machine_id, item.part_id)
                parts.add(item.part_id)
            try:
                with machine.transaction(item.machine_id, item.cycle_id):
                    row = item.model_dump(exclude={"signals"})
                    row["end_ts"] = pd.Timestamp(item.end_ts)
                    signals = item.signals.model_dump(exclude_none=True) if item.signals else {}
                    output = CycleOutput(item.machine_id, row, signals, (), (), {})
                    run = machine.run
                    features = run.observe(output)
                    with inference_lock, libraries.limit(limits=1, user_api="openmp"):
                        inference = bundle.models.infer([features])[0]
                        context = run.context(output, features, inference)
                    record = DecisionRecord.build(
                        context, decide(context, bundle.params), bundle_id
                    )
                    saved = getattr(request.state, "saved", None)
                    decision_id = saved["decision_id"] if saved else uuid4().hex
                    result = Prediction(
                        decision_id=decision_id,
                        bundle_id=bundle_id,
                        decision=record,
                        features={
                            key: float(value) if math.isfinite(value) else None
                            for key, value in features.items()
                            if key not in ("cycle_id", "machine_id", "end_ts", "signal_status")
                        },
                        latency_ms=(time.perf_counter() - started) * 1000,
                    )
                    log_success(request, result.model_dump(mode="json"))
            except Exception:
                with index_lock:
                    del cycles[item.cycle_id]
                    parts.remove(item.part_id)
                raise
            machine.commit(item.end_ts, 1, item.cycle_id)
            with index_lock:
                decisions.add(decision_id)
            return result

    @service.post(
        "/v1/decisions/{decision_id}/ack",
        responses={**conflict, 404: {"description": "Décision inconnue"}},
    )
    def ack(decision_id: str, item: Acknowledgement, request: Request):
        require_model()
        with index_lock:
            if decision_id not in decisions:
                raise HTTPException(404, "décision inconnue")
            if decision_id in acknowledged:
                raise HTTPException(409, "décision déjà traitée")
            result = {
                "decision_id": decision_id,
                "bundle_id": bundle_id,
                **item.model_dump(),
            }
            log_success(request, result)
            acknowledged[decision_id] = result
            return result

    @service.get(
        "/v1/decisions/{decision_id}/ack", responses={404: {"description": "Décision inconnue"}}
    )
    def acknowledgement(decision_id: str):
        require_model()
        with index_lock:
            if decision_id not in decisions:
                raise HTTPException(404, "décision inconnue")
            return acknowledged.get(decision_id, {"decision_id": decision_id, "accepted": None})

    replay = ReplayStream(audit, cycle, event, measurement, acknowledged)
    return service


def _default_app():
    try:
        bundle = current_bundle()
    except (OSError, ValueError, KeyError):
        bundle = None
    return create_app(bundle)


app = _default_app()
