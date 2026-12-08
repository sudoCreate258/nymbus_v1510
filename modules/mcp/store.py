# SPDX-License-Identifier: AGPL-3.0-or-later
"""Read-only access to a "my data" export (nymbus-jsonl v1, see core/services/export.py).

The MCP server never connects to a database. It reads one export file:

- scratch (default): data/mcp/scratch.jsonl, any export you choose to put there (e.g. the synthetic fixture);
- main: data/mcp/main.jsonl, a full export of the live twin. Only used when the owner sets NYMBUS_MCP_SOURCE=main.

NYMBUS_MCP_EXPORT=<path> overrides both (tests). The file is opened read-only and re-read when it changes.
Superseded records are dropped (a correction replaces what it supersedes); erased records are not in an export.
Plain Python, no Django imports.
"""
import datetime
import json
import os
import zoneinfo
from pathlib import Path

FORMAT, VERSION = "nymbus-jsonl", 1
SOURCES = {"scratch": "scratch.jsonl", "main": "main.jsonl"}
DEFAULT_TZ = "America/New_York"


class ExportError(ValueError):
    pass


class Export:
    def __init__(self, path, source, header, records):
        self.path = str(path)
        self.source = source
        self.header = header
        self.records = records  # {kind: [fields, ...]} current records only, in creation order
        try:
            self.tz = zoneinfo.ZoneInfo(header.get("timezone") or DEFAULT_TZ)
        except (zoneinfo.ZoneInfoNotFoundError, ValueError):
            self.tz = zoneinfo.ZoneInfo(DEFAULT_TZ)
        self.exported_at = parse_time(header.get("exported_at"))

    def kind(self, name):
        return self.records.get(name, [])

    def anchor_date(self):
        """'Today' for windowed tools: the export's own date (local), so results do not drift as the file ages."""
        return self.exported_at.astimezone(self.tz).date()

    def local_date(self, value):
        return parse_time(value).astimezone(self.tz).date()


def parse_time(value):
    t = datetime.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if t.tzinfo is None:
        raise ExportError(f"time without a time zone: {value!r}")
    return t


def parse_lines(lines, path="<lines>", source="scratch"):
    header, records, superseded = None, [], set()
    for number, line in enumerate(lines, 1):
        line = line.strip()
        if not line:
            continue
        try:
            item = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ExportError(f"{path} line {number}: not JSON ({exc.msg})") from None
        if number == 1 or header is None:
            if item.get("type") != "export" or item.get("format") != FORMAT or item.get("version") != VERSION:
                raise ExportError(f"{path}: not a {FORMAT} v{VERSION} export (line 1 must be its header)")
            header = item
        elif item.get("type") == "record":
            records.append(item)
        elif item.get("type") == "supersession":
            superseded.add(item.get("old_cid"))
    if header is None:
        raise ExportError(f"{path}: empty file")
    by_kind = {}
    for item in records:
        if item.get("cid") not in superseded:
            by_kind.setdefault(item.get("kind"), []).append(item.get("fields") or {})
    return Export(path, source, header, by_kind)


def resolve(root, env=None):
    """(source name, path) chosen by the environment. Raises ExportError for an unknown source."""
    env = os.environ if env is None else env
    if env.get("NYMBUS_MCP_EXPORT"):
        return "custom", Path(env["NYMBUS_MCP_EXPORT"])
    source = (env.get("NYMBUS_MCP_SOURCE") or "scratch").strip().lower()
    if source not in SOURCES:
        raise ExportError(f"NYMBUS_MCP_SOURCE must be one of {', '.join(SOURCES)}, not {source!r}")
    return source, Path(root) / "data" / "mcp" / SOURCES[source]


class Loader:
    """Loads the chosen export, re-reading it only when its size or mtime changes."""

    def __init__(self, root, env=None):
        self.root, self.env = Path(root), env
        self._key, self._export = None, None

    def get(self):
        """The Export, or None when the file does not exist yet."""
        source, path = resolve(self.root, self.env)
        try:
            st = path.stat()
        except FileNotFoundError:
            return None
        key = (str(path), st.st_mtime_ns, st.st_size)
        if key != self._key:
            with open(path, "r", encoding="utf-8") as fh:  # read-only, never written
                self._export = parse_lines(fh, str(path), source)
            self._key = key
        return self._export

    def describe(self):
        source, path = resolve(self.root, self.env)
        return source, path
