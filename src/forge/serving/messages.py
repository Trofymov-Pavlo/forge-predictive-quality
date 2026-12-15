"""Convert public simulator outputs into timestamp-ordered HTTP inputs."""

from datetime import datetime

from forge.serving.schema import Cycle, Event, Measurement


def _wire(row):
    return {k: v.isoformat() if isinstance(v, datetime) else v for k, v in row.items()}


def messages(output):
    pending = [
        (m["measured_ts"], 0, "measurements", Measurement(**_wire(m))) for m in output.measurements
    ]
    pending.extend((e["ts"], 2, "events", Event(**_wire(e))) for e in output.events)
    signals = {name: values.tolist() for name, values in output.signals.items()}
    cycle = Cycle(**_wire(output.cycle), signals=signals)
    pending.append((cycle.end_ts, 1, "cycles", cycle))
    for _, _, route, body in sorted(pending, key=lambda item: item[:2]):
        yield f"/v1/{route}", body.model_dump(mode="json")
