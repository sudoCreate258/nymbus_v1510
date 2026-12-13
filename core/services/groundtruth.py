# SPDX-License-Identifier: AGPL-3.0-or-later
"""Sit/stand ground-truth taps (bug 12). Their own records: nothing here reads or writes minutes."""
from django.db import transaction

from core.models import Contributor, GroundTruthEvent
from core.services.records import save_record
from twin_metrics.groundtruth import check_event


def store_event(doc, contributor, now=None):
    """Store one nymbus.ground_truth.v1 tap (raises GroundTruthError if invalid). Returns (outcome, cid): "created",
    "duplicate" (same tap already stored) or "conflict" (a different label stored for this source and time)."""
    label, at = check_event(doc, now)
    with transaction.atomic():
        Contributor.objects.select_for_update().get(pk=contributor.pk)  # one writer per contributor
        record = GroundTruthEvent(contributor=contributor, source=doc["source"], label=label, at=at)
        existing = GroundTruthEvent.objects.filter(contributor=contributor, source=record.source, at=at).first()
        if existing is not None:
            return ("duplicate" if existing.cid == record.compute_cid() else "conflict"), existing.cid
        stored, _ = save_record(record)
    return "created", stored.cid
