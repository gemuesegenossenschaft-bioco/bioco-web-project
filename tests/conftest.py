"""Split the suite over several CI runners: `pytest tests --part=0/4` runs the first of four parts."""

import hashlib

import pytest

SUITE = pytest.StashKey()


def pytest_addoption(parser):
    # An option, not an environment variable: tests that start pytest themselves must not inherit it.
    parser.addoption("--part", metavar="INDEX/TOTAL", help="run only this part of the suite, counted from 0")


def pytest_collection_modifyitems(config, items):
    value = config.getoption("--part")
    if value is None:
        return
    index, _, total = value.partition("/")
    if not (index.isdecimal() and total.isdecimal() and int(index) < int(total)):
        raise pytest.UsageError(f"--part={value}: expected INDEX/TOTAL with INDEX below TOTAL")
    names = "\n".join(sorted(item.nodeid for item in items))
    config.stash[SUITE] = {"part": value, "collected": len(items),
                           "collection": hashlib.sha256(names.encode()).hexdigest()}
    # The test's own name decides, so every test belongs to exactly one part without a list to
    # maintain, and a new test never moves another one.
    parts = {True: [], False: []}
    for item in items:
        digest = int(hashlib.sha256(item.nodeid.encode()).hexdigest(), 16)
        parts[digest % int(total) == int(index)].append(item)
    config.hook.pytest_deselected(items=parts[False])
    items[:] = parts[True]


@pytest.fixture(scope="session", autouse=True)
def record_part(request, record_testsuite_property):
    """Tell check-test-parts.py, through the JUnit report, what this part collected before the split."""
    for name, value in request.config.stash.get(SUITE, {}).items():
        record_testsuite_property(name, value)
