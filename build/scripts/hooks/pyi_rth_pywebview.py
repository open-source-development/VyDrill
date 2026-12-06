# PyInstaller runtime hook: verify the pywebview platform backends are frozen.
#
# pywebview loads its platform backend dynamically at runtime
# (``webview.guilib`` imports ``webview.platforms.<backend>``), so the
# backends must be collected by ``build/scripts/hooks/hook-webview.py``.
#
# The platform modules are stored inside the PyInstaller PYZ archive (they are
# Python modules, not data files), so this hook checks *importability* rather
# than looking for loose ``webview/platforms/*.py`` files on disk.
#
# ``importlib.util.find_spec`` resolves the spec without executing the target
# module, so this is safe to run during interpreter start-up.

import importlib.util
import sys


def _check_platforms() -> None:
    required = ("webview.platforms.edgechromium", "webview.platforms.winforms")
    missing = []
    for name in required:
        try:
            spec = importlib.util.find_spec(name)
        except Exception:  # pragma: no cover - defensive
            spec = None
        if spec is None:
            missing.append(name)

    if missing:
        print(
            "[pywebview] WARNING: platform backend(s) missing from bundle: "
            + ", ".join(missing),
            file=sys.stderr,
        )
        print(
            "[pywebview] Ensure build/scripts/hooks/hook-webview.py is present in "
            "the PyInstaller hookspath.",
            file=sys.stderr,
        )


if __name__ == "__main__":
    _check_platforms()
