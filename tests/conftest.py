"""Run order only: the slowest tests start first, so under `-n auto --dist loadgroup` (one test handed out at a time)
each starts on its own worker at once and runs beside the rest instead of after it. Nothing here changes what a test
checks."""

SLOW_FIRST = (
    "tests/gen/test_profiles.py::test_T18_demo_world",
    "tests/test_closing.py::test_T41_",
    "tests/gen/test_profiles.py::test_T21_",
    "tests/test_prompt.py::test_C_on_a_plain_ponzi",
    "tests/gen/test_composed_world.py::",
    "tests/gen/test_foundation.py::test_S8_",
    "tests/test_funded_by.py::test_T5_",
    "tests/test_projection.py::test_8_T9_",
)


def pytest_collection_modifyitems(config, items):
    def rank(item):
        node = item.nodeid.replace("\\", "/")
        return next((n for n, p in enumerate(SLOW_FIRST) if node.startswith(p)), len(SLOW_FIRST))

    items.sort(key=rank)                                   # stable: the rest keep their order
