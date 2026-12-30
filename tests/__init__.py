"""The tests never contact the cards (finding F3 of 2026-12-30): tests/stubs comes first on PATH, for the tests and
every program they start, so the page's link check runs the stand-in ping there, which notes each call in
XIAOLAB_DAQ_TEST_PING_LOG (default: ping_calls.log in the tests' folder for their files)."""

import os

STUBS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "stubs")
if os.environ.get("PATH", "").split(os.pathsep)[0] != STUBS:
    os.environ["PATH"] = STUBS + os.pathsep + os.environ.get("PATH", "")
os.environ.setdefault("XIAOLAB_DAQ_TEST_PING_LOG", os.path.join(
    os.environ.get("XIAOLAB_DAQ_TEST_TMP", os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".test_tmp")),
    "ping_calls.log"))
