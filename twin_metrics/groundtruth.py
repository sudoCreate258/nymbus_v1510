# SPDX-License-Identifier: AGPL-3.0-or-later
"""Sit/stand ground truth (bug 12): the owner's own taps on the dtom page, used to validate dtom's sit/stand
detection. Plain Python, no Django.

One tap is one nymbus.ground_truth.v1 document: {"schema", "source": "dtom", "label", "at"}.
- label "sit" or "stand": from `at` on, the owner is in that position;
- label "off": the owner stopped labelling (nothing after it counts as truth until the next sit/stand tap).
Taps are their own record type (ground_truth_event), never minute fields: they never change what a minute means.
"""
import datetime

SCHEMA = "nymbus.ground_truth.v1"
SOURCES = ("dtom",)
LABELS = ("sit", "stand", "off")
KEYS = {"schema", "source", "label", "at"}
EARLIEST = datetime.datetime(2026, 1, 1, tzinfo=datetime.timezone.utc)
MAX_AHEAD = datetime.timedelta(minutes=5)  # a tap from a browser clock a little ahead of the server is fine


class GroundTruthError(ValueError):
    pass


def parse_at(value):
    if not isinstance(value, str) or len(value) > 40:
        raise GroundTruthError("at: an ISO 8601 time with a time zone")
    try:
        t = datetime.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise GroundTruthError("at: an ISO 8601 time with a time zone") from None
    if t.tzinfo is None:
        raise GroundTruthError("at: needs a time zone")
    return t


def check_event(doc, now=None):
    """(label, at) of a valid tap document; raises GroundTruthError otherwise."""
    if not isinstance(doc, dict):
        raise GroundTruthError("a JSON object")
    extra = set(doc) - KEYS
    if extra:
        raise GroundTruthError(f"unknown keys: {', '.join(sorted(extra))}")
    if doc.get("schema") != SCHEMA:
        raise GroundTruthError(f"schema must be {SCHEMA}")
    if doc.get("source") not in SOURCES:
        raise GroundTruthError(f"source must be one of {', '.join(SOURCES)}")
    if doc.get("label") not in LABELS:
        raise GroundTruthError(f"label must be one of {', '.join(LABELS)}")
    at = parse_at(doc.get("at"))
    now = now or datetime.datetime.now(datetime.timezone.utc)
    if not EARLIEST <= at <= now + MAX_AHEAD:
        raise GroundTruthError("at: outside 2026-01-01 .. now")
    return doc["label"], at
