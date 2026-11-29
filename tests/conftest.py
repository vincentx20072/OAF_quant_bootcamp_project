import copy

import pytest

from fts import io, synthetic


@pytest.fixture
def cfg():
    """Config with the synthetic source forced, whatever config.yaml says."""
    c = copy.deepcopy(io.load_config())
    c["data"]["source"] = "synthetic"
    return c


@pytest.fixture
def ds():
    return synthetic.make_dataset()


@pytest.fixture
def call():
    """Call a role's function; skip the test (not fail) while it is still a stub."""
    def _call(fn, *args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except NotImplementedError:
            pytest.skip(f"{fn.__module__}.{fn.__name__} not implemented yet")
    return _call
