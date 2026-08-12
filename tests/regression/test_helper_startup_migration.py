"""
Regression test for the settingsversion-8 keys.dat migration in
:mod:`helper_startup`.

Found by the Phase 1 adversarial review: the migration divided the user's
``maxacceptable*`` difficulty caps with py3 true division, storing strings
like ``'3125.0'`` that ``getint()`` cannot parse; the follow-up sanity check
then silently replaced both caps with the effectively-unlimited
``ridiculousDifficulty`` values.  Python 2 floored, preserving scaled caps.

Runs in a subprocess with its own BITMESSAGE_HOME so the crafted legacy
keys.dat cannot interact with the session-wide config singleton.
"""
import json
import os
import subprocess
import sys
import tempfile

import pytest

pytestmark = pytest.mark.crypto

REPO_SRC = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    "src")

LEGACY_KEYS_DAT = """[bitmessagesettings]
settingsversion = 8
port = 8444
apienabled = false
maxacceptablenoncetrialsperbyte = 1000
maxacceptablepayloadlengthextrabytes = 20000
"""

DRIVER = """
import json, os, sys
sys.path.insert(0, {src!r})
import helper_startup
from bmconfigparser import config
helper_startup.loadConfig()
print(json.dumps({{
    "ntpb": config.get("bitmessagesettings", "maxacceptablenoncetrialsperbyte"),
    "plex": config.get(
        "bitmessagesettings", "maxacceptablepayloadlengthextrabytes"),
    "ntpb_int": config.getint(
        "bitmessagesettings", "maxacceptablenoncetrialsperbyte"),
    "plex_int": config.getint(
        "bitmessagesettings", "maxacceptablepayloadlengthextrabytes"),
    "version": config.getint("bitmessagesettings", "settingsversion"),
}}))
"""


def test_v8_migration_preserves_scaled_difficulty_caps():
    home = tempfile.mkdtemp(prefix="bm-migration-test-")
    with open(os.path.join(home, "keys.dat"), "w") as f:
        f.write(LEGACY_KEYS_DAT)

    env = dict(os.environ, BITMESSAGE_HOME=home)
    out = subprocess.run(
        [sys.executable, "-c", DRIVER.format(src=REPO_SRC)],
        capture_output=True, text=True, env=env, timeout=60, check=True)
    result = json.loads(out.stdout.strip().splitlines()[-1])

    # Python 2 semantics: 1000 // 320 = 3 -> '3000'; 20000 // 14000 = 1
    # -> '1000'. The broken true division produced '3125.0' / '1428.57...',
    # getint() choked, and the sanity check rewrote both to 20_000_000_000.
    assert result["ntpb"] == "3000"
    assert result["plex"] == "1000"
    assert result["ntpb_int"] == 3000
    assert result["plex_int"] == 1000
    assert result["version"] >= 10
