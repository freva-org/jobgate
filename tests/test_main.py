"""``python -m jobgate`` starts the service."""

import pytest

from jobgate.__main__ import main


def test_main(capsys: pytest.CaptureFixture[str]) -> None:
    main()
    assert "jobgate" in capsys.readouterr().out
