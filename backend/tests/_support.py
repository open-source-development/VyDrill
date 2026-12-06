"""Small helpers shared by the engine's tests.

This lives in its own module rather than in ``conftest.py`` because there is
more than one ``conftest.py`` in the repository — one for the engine and one
for the desktop shell — and the name ``conftest`` is therefore ambiguous.
"""

from __future__ import annotations

from typing import Any


class DownloadRecorder(list):
    """Records the calls made by the stubbed download and verifier.

    The recorder *is* the list of downloaded job ids, so the assertions that
    compare it with a list of ids keep working; ``verify_calls`` holds the
    keyword arguments every verification was made with.
    """

    def __init__(self) -> None:
        super().__init__()
        self.verify_calls: list[dict[str, Any]] = []


__all__ = ["DownloadRecorder"]
