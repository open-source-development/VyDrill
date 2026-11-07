"""VyDrill engine package entry point.

The import below is absolute on purpose. PyInstaller executes this file as a
top-level ``__main__`` script with no package context, so a relative import
(``from .ipc.server import main``) raises ``ImportError: attempted relative
import with no known parent package`` in the frozen build.
"""

import sys

from vydrill_engine.ipc.server import main

if __name__ == "__main__":
    sys.exit(main())
