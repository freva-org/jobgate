"""``python -m jobgate``: the ``jobgate`` command (``just dev`` runs ``serve``)."""

import sys

from .cli import main

if __name__ == "__main__":
    sys.exit(main())
