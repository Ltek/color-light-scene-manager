"""Loaded before the other pytest plugins (pytest.ini: -p tests.ha_first).

Home Assistant 2026.12 swaps httpx for httpx2 when it's first imported, and refuses if httpx is already in;
respx's plugin imports httpx. Importing Home Assistant first keeps that order.
"""

import homeassistant  # noqa: F401
