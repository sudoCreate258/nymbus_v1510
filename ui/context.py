# SPDX-License-Identifier: AGPL-3.0-or-later
from .modules import enabled_ids


def modules_on(request):
    """Template flag for nav entries of optional modules."""
    return {"chess_on": request.user.is_authenticated and "chess" in enabled_ids()}
