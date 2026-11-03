"""VyDrill engine package entry point."""

import sys

from .ipc.server import main

if __name__ == "__main__":
    sys.exit(main())
