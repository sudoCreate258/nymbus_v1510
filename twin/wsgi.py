import logging
import os

from django.core.wsgi import get_wsgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "twin.settings")
application = get_wsgi_application()
# one line per start, so the persistent web log shows every restart (doctor.sh reads Docker for the reason)
logging.getLogger("twin.lifecycle").info("web started (pid %s)", os.getpid())
