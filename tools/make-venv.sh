#!/usr/bin/env bash
# The test venv: Home Assistant 2026.12.2 on Python 3.14 (~/.venvs/color-light-manager).
# pytest-homeassistant-custom-component lags Home Assistant (0.13.375 = HA 2026.10.4), so HA and the few pins it
# changes are overridden (tools/test-overrides.txt), and one import that moved in 2026.12 is patched in the venv.
# tests/ha_first.py (pytest.ini) loads HA before respx imports httpx. Run tests with:
#   ~/.venvs/color-light-manager/bin/python -m pytest -q
set -euo pipefail
cd "$(dirname "$0")"
V="${CLM_VENV:-$HOME/.venvs/color-light-manager}"
uv python install 3.14
uv venv -q -p 3.14 "$V"
uv pip install -q -p "$V/bin/python" --override test-overrides.txt pytest-homeassistant-custom-component==0.13.375
C=$("$V/bin/python" -c "import pytest_homeassistant_custom_component as p, os; print(os.path.dirname(p.__file__))")/common.py
python3 - "$C" <<'PY'
import sys
p = sys.argv[1]; s = open(p).read()
old = """from homeassistant.components.logger import (
    DOMAIN as LOGGER_DOMAIN,
    SERVICE_SET_LEVEL,
    _clear_logger_overwrites,
)"""
new = """from homeassistant.components.logger import DOMAIN as LOGGER_DOMAIN, SERVICE_SET_LEVEL
from homeassistant.components.logger.helpers import _clear_logger_overwrites  # moved in HA 2026.12 (local patch)"""
if old in s:
    open(p, "w").write(s.replace(old, new))
PY
"$V/bin/python" -c "import homeassistant.const as c, sys; print('HA', c.__version__, 'Python', sys.version.split()[0])"
