"""Edge sometimes stops answering in the middle of a test. Then that test runs once more, with every fixture made new, so
with a fresh browser. One hang then fails neither this test nor the ones after it. A second hang is a failure."""
from __future__ import annotations

import pytest
from _pytest.runner import runtestprotocol

from tab import Hung

_hung = pytest.StashKey[bool]()
_again = pytest.StashKey[list]()


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(item, call):
    if call.excinfo and isinstance(call.excinfo.value, Hung):
        item.stash[_hung] = True
    return (yield)


@pytest.hookimpl(tryfirst=True)
def pytest_runtest_protocol(item, nextitem):
    item.ihook.pytest_runtest_logstart(nodeid=item.nodeid, location=item.location)
    reports = runtestprotocol(item, nextitem=nextitem, log=False)
    if item.stash.get(_hung, False):
        item.config.stash.setdefault(_again, []).append(item.nodeid)
        item.session._setupstate.teardown_exact(None)       # closes the silent browser, also one that many tests share
        item._initrequest()
        reports = runtestprotocol(item, nextitem=nextitem, log=False)
    for report in reports:
        item.ihook.pytest_runtest_logreport(report=report)
    item.ihook.pytest_runtest_logfinish(nodeid=item.nodeid, location=item.location)
    return True


def pytest_terminal_summary(terminalreporter, config):
    if again := config.stash.get(_again, []):
        terminalreporter.section("The browser stopped responding")
        for nodeid in again:
            terminalreporter.write_line(f"{nodeid}: ran again in a fresh browser")
