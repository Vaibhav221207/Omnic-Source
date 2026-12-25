"""Allows `python -m omnic ...`."""

import sys

from omnic.cli import main

if __name__ == "__main__":
    sys.exit(main())
