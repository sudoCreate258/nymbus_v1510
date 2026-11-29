# SPDX-License-Identifier: AGPL-3.0-or-later
from django.apps import AppConfig


class ChessModuleConfig(AppConfig):
    """UI module 'chess' (manifest: module.json next to this file)."""

    name = "modules.chess"
    label = "module_chess"
