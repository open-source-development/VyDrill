# PyInstaller hook for the ``webview`` (pywebview) package.
#
# pywebview loads its platform backend dynamically at runtime
# (``webview.guilib`` imports ``webview.platforms.<backend>``), so PyInstaller
# cannot see the dependency statically.  Without this hook the frozen bundle
# ships ``webview/js`` and ``webview/lib`` but no ``webview/platforms`` and the
# window never opens.
#
# The hook therefore:
#   * collects every platform backend as a hidden import, and
#   * collects the package's data files (``js/``, ``lib/``).

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

# Platform backends are imported dynamically at runtime.
hiddenimports = collect_submodules("webview.platforms")

# js/ (api.js, customize.js, ...) and lib/ (WebView2 interop assemblies and
# the native WebView2Loader.dll for every architecture).
datas = collect_data_files("webview")
