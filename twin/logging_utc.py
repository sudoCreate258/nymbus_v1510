# SPDX-License-Identifier: AGPL-3.0-or-later
"""Log helpers for the persistent web log (logs/web.log): UTC ISO timestamps (doctor.sh compares them as text),
and one line when the server stops cleanly, so a restart's reason survives the container."""
import atexit
import logging
import os
import sys
import time


class UTCFormatter(logging.Formatter):
    converter = time.gmtime

    def formatTime(self, record, datefmt=None):  # noqa: N802 (logging API)
        return time.strftime("%Y-%m-%dT%H:%M:%SZ", self.converter(record.created))


def log_clean_exit(argv=None, environ=None):
    """In runserver's outer (reloader) process only: write 'web stopping (clean exit)' when it exits. Docker stop,
    a compose recreate and a reboot send SIGTERM, which Django's reloader turns into a clean exit, so this line is
    there before every orderly stop; a start with no such line before it means the process was killed or crashed."""
    argv = sys.argv if argv is None else argv
    environ = os.environ if environ is None else environ
    if "runserver" not in argv or environ.get("RUN_MAIN") == "true":
        return False
    log = logging.getLogger("twin.lifecycle")
    atexit.register(lambda: log.info("web stopping (clean exit, pid %s)", os.getpid()))
    return True
