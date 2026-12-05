"""Constants for the YourOwnWeigh integration."""

from __future__ import annotations

from datetime import timedelta
import logging
from typing import Final

DOMAIN: Final = "yourownweigh"
LOGGER = logging.getLogger(__package__)

MANUFACTURER: Final = "YourOwnWeigh"

CONF_USER_ID: Final = "user_id"
CONF_USER_NAME: Final = "user_name"
CONF_USERS: Final = "users"

SUBENTRY_TYPE_USER: Final = "user"

DEFAULT_SCAN_INTERVAL: Final = timedelta(minutes=5)

# The Sync API only accepts this fixed username for HTTP Basic authentication.
API_USERNAME: Final = "reader"
API_TIMEOUT: Final = 20

# Readings fetched per request during a regular refresh.
PAGE_SIZE: Final = 25
# Upper bound of pages requested in a single refresh while looking for the
# most recent value of a metric that is not part of the newest readings
# (e.g. body composition that only some weigh-ins provide).
MAX_PAGES: Final = 10
