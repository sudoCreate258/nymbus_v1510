# SPDX-License-Identifier: AGPL-3.0-or-later
"""Owner erasure of dtom records (031 Part A): the single, explicit exception to immutability.

Only the dtom kinds, only one contributor, only a time window [since, until). Without confirm=True it
is a dry run and changes nothing. A real run deletes the rows inside one transaction that sets the
transaction-local flag the dtom tables' triggers accept (every other table refuses any DELETE), and
writes one Erasure event per kind: who, when, kind, window, count; no content and no CIDs.
"""
from django.db import connection, transaction

from ..models import Contributor, Erasure, GroundTruthEvent, PostureSample, TwinCapture, TwinMinute

# kind -> (model, the field the window applies to)
ERASABLE = {"twin_minute": (TwinMinute, "t_start"), "posture_sample": (PostureSample, "at"),
            "twin_capture": (TwinCapture, "exported_at"), "ground_truth_event": (GroundTruthEvent, "at")}


class ErasureError(ValueError):
    pass


def _matches(contributor, kind, since, until):
    model, field = ERASABLE[kind]
    return model.objects.filter(contributor=contributor, **{f"{field}__gte": since, f"{field}__lt": until})


def erase(contributor, since, until, kinds=tuple(ERASABLE), confirm=False):
    """{kind: count}. confirm=False: counts only. confirm=True: deletes and logs Erasure events."""
    unknown = [k for k in kinds if k not in ERASABLE]
    if unknown:
        raise ErasureError(f"not erasable: {', '.join(unknown)} (only {', '.join(ERASABLE)})")
    if since.tzinfo is None or until.tzinfo is None:
        raise ErasureError("since and until need a time zone")
    if until <= since:
        raise ErasureError("until must be after since")
    with transaction.atomic():
        Contributor.objects.select_for_update().get(pk=contributor.pk)  # no record is added mid-erasure
        counts = {k: _matches(contributor, k, since, until).count() for k in kinds}
        if not confirm:
            return counts
        with connection.cursor() as cur:
            cur.execute("SET LOCAL nymbus.erasure = 'on'")
            for kind in kinds:
                model, field = ERASABLE[kind]
                ids = list(_matches(contributor, kind, since, until).values_list("pk", flat=True))
                if ids:
                    cur.execute(f'DELETE FROM "{model._meta.db_table}" WHERE id = ANY(%s)', [ids])
            cur.execute("SET LOCAL nymbus.erasure = 'off'")
        for kind in kinds:
            Erasure.objects.create(contributor=contributor, kind=kind, since=since, until=until, count=counts[kind])
    return counts
