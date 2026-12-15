"""The package imports and carries a version."""

import re

import jobgate


def test_version() -> None:
    assert re.fullmatch(r"\d+\.\d+\.\d+", jobgate.__version__)
