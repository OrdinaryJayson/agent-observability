"""Canonical BENCH records shared by the generator and the isolated loader."""

import hashlib
from uuid import NAMESPACE_URL, uuid5

from app.execution_v2.protocol import encoded

GENERATOR_VERSION = "2.0-engine-1"
SIZES = {"BENCH_100K": 200, "BENCH_1M": 2000}


def stable_id(seed, kind, index):
    return str(uuid5(NAMESPACE_URL, f"agent-observability-v2:{seed}:{kind}:{index}"))


def dataset_digest(seed, config):
    return hashlib.sha256(
        encoded(
            {
                "generator_version": GENERATOR_VERSION,
                "seed": seed,
                "config": config,
            }
        )
    )


def logical_bundle(bundle, agent_keys):
    return {
        "ordinal": bundle["ordinal"],
        "spans": [
            {
                key: value
                for key, value in span.items()
                if key not in {"agent_id", "start_time", "end_time"}
            }
            | {"agent_entity": agent_keys.get(span["agent_id"])}
            for span in bundle["spans"]
        ],
        "events": [
            {
                key: value
                for key, value in event.items()
                if key not in {"event_id", "occurred_at"}
            }
            for event in bundle["span_events"]
        ],
        "links": bundle["span_links"],
    }


def update_digest(digest, bundle, agent_keys):
    digest.update(encoded(logical_bundle(bundle, agent_keys)) + b"\n")
