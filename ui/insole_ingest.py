# SPDX-License-Identifier: AGPL-3.0-or-later
"""Insole ingest (K3): POST /api/twin/insole — one nymbus.insole_batch.v1 document from the tablet relay.

Reached only through lazarus's dtom server (https://<tailscale IP>:8443/api/insole forwards here); the app itself
stays on 127.0.0.1. Server to server: any request with an Origin header is refused (no browser may call it, no CORS).
- Auth: X-Nymbus-Token must equal DTOM_INGEST_TOKEN (the token dtom minutes use; constant-time compare). Unset = off
  (503). The token is never logged.
- Body at most 64 KB, application/json.
- 201 when a record was created, 200 when the batch was already stored (relay resend), 409 when different content
  is stored for the same device, foot and first receive time, 400 when invalid.
Stored as InsoleBatch records of TWIN_CONTRIBUTOR. Nothing here reads or writes minutes.
"""
import hmac
import json
import logging

from django.conf import settings
from django.core.exceptions import ValidationError
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt

from core.models import Contributor
from core.services.insole import store_batch
from twin_metrics.insole import InsoleError

log = logging.getLogger("dtom")
MAX_BYTES = 64 * 1024


def _reply(status, **body):
    resp = JsonResponse(body, status=status)
    resp["Cache-Control"] = "no-store"
    return resp


@csrf_exempt
def insole(request):
    if request.headers.get("Origin") is not None:
        return _reply(403, error="not for browsers")
    if request.method != "POST":
        return _reply(405, error="POST only")
    expected = getattr(settings, "DTOM_INGEST_TOKEN", "")
    if not expected:
        return _reply(503, error="ingest is off (DTOM_INGEST_TOKEN is not set)")
    if not hmac.compare_digest(request.headers.get("X-Nymbus-Token", "").encode(), expected.encode()):
        log.warning("insole ingest: bad token")
        return _reply(401, error="bad token")
    try:
        declared = int(request.META.get("CONTENT_LENGTH") or 0)
    except ValueError:
        declared = 0
    body = request.read(MAX_BYTES + 1) if declared <= MAX_BYTES else b""
    if declared > MAX_BYTES or len(body) > MAX_BYTES:
        return _reply(413, error=f"at most {MAX_BYTES} bytes")
    if request.content_type != "application/json":
        return _reply(415, error="Content-Type must be application/json")
    try:
        doc = json.loads(body)
    except ValueError:
        return _reply(400, error="not JSON")
    try:
        who = Contributor.objects.get(handle=settings.TWIN_CONTRIBUTOR)
    except Contributor.DoesNotExist:
        return _reply(503, error="the contributor of this instance does not exist")
    try:
        results = store_batch(doc, who)
    except InsoleError as exc:
        return _reply(400, error=str(exc))
    except ValidationError as exc:
        return _reply(400, error=" ".join(exc.messages))
    outcomes = [o for o, _ in results]
    cids = [c for _, c in results]
    if "conflict" in outcomes:
        return _reply(409, error="different insole data is already stored for this device, foot and time",
                      outcomes=outcomes, cids=cids)
    status = 201 if "created" in outcomes else 200
    return _reply(status, outcome="created" if status == 201 else "duplicate", outcomes=outcomes, cids=cids)
