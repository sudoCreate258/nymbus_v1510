# SPDX-License-Identifier: AGPL-3.0-or-later
"""Insole records (K3): store relay batches, add calibrations, read forces. Insoles never touch minutes."""
from django.db import transaction

from core.models import Contributor, InsoleBatch, InsoleCalibration
from core.services.records import save_record
from twin_metrics.insole import SENSORS, check_batch, force_estimate, ms_to_dt


def store_batch(doc, contributor):
    """Store a nymbus.insole_batch.v1 document (raises InsoleError if invalid). One record per firmware version in
    it. Returns [(outcome, cid)], outcome "created", "duplicate" (same content already stored) or "conflict"
    (different content stored for this device, foot and t_first; nothing written)."""
    results = []
    with transaction.atomic():
        Contributor.objects.select_for_update().get(pk=contributor.pk)  # one writer per contributor
        for fw, packets in check_batch(doc):
            record = InsoleBatch(contributor=contributor, device=doc["device"], foot=doc["foot"], fw_version=fw,
                                 t_first=ms_to_dt(packets[0]["t_recv"]), t_last=ms_to_dt(packets[-1]["t_recv"]),
                                 packets=packets)
            existing = InsoleBatch.objects.filter(contributor=contributor, device=record.device, foot=record.foot,
                                                  t_first=record.t_first).first()
            if existing is not None:
                same = existing.cid == record.compute_cid()
                results.append(("duplicate" if same else "conflict", existing.cid))
                continue
            stored, _ = save_record(record)
            results.append(("created", stored.cid))
    return results


def current_calibrations(contributor, device, foot):
    """{sensor: InsoleCalibration} — the newest measurement per sensor."""
    out = {}
    for cal in InsoleCalibration.objects.filter(contributor=contributor, device=device, foot=foot).order_by(
            "-measured_at", "-created_seq"):
        out.setdefault(cal.sensor, cal)
    return out


def batch_forces(batch):
    """[{t_recv, seq, sensors: {heel: force_estimate(...), ball: ...}}] for one InsoleBatch. Every value is tagged
    estimate + device + fw_version; saturated/uncalibrated/out-of-range readings are None with a flag."""
    cals = current_calibrations(batch.contributor, batch.device, batch.foot)
    rows = []
    for p in batch.packets:
        sensors = {}
        for i, raw in enumerate(p["raw"]):
            name = SENSORS[i]
            cal = cals.get(name)
            sensors[name] = force_estimate(raw, cal.points if cal else None, batch.device, batch.fw_version,
                                           cal.cid if cal else None)
        rows.append({"t_recv": p["t_recv"], "seq": p["seq"], "sensors": sensors})
    return rows
