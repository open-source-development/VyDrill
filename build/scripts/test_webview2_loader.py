"""Minimal WebView2 smoke test.

Creates a CoreWebView2Environment against the bundled fixed-version runtime and
reports the HRESULT.  Used to verify that the native WebView2Loader.dll and the
bundled runtime are mutually compatible.
"""

import os
import sys
from pathlib import Path

import clr

clr.AddReference('System.Windows.Forms')
clr.AddReference('System.Collections')
clr.AddReference('System.Threading')


sys.path.insert(0, str(Path(__file__).resolve().parent))

from webview.util import interop_dll_path  # noqa: E402

loader_dir = interop_dll_path('win-x64')
print('loader dir:', loader_dir)
# Windows environment variables are case-insensitive, so 'PATH' addresses the
# same entry as the 'Path' that the shell sets.
os.environ['PATH'] = os.environ.get('PATH', '') + ';' + loader_dir

clr.AddReference(interop_dll_path('Microsoft.Web.WebView2.Core.dll'))
clr.AddReference(interop_dll_path('Microsoft.Web.WebView2.WinForms.dll'))

from Microsoft.Web.WebView2.Core import CoreWebView2Environment, CoreWebView2EnvironmentOptions  # noqa: E402

runtime = sys.argv[1]
user_data = sys.argv[2]

print('runtime:', runtime)
print('user data:', user_data)

opts = CoreWebView2EnvironmentOptions()
env = CoreWebView2Environment.CreateAsync(runtime, user_data, opts)
try:
    env.Wait(120000)
except Exception as exc:
    print('WAIT FAILED:', exc)
    sys.exit(2)

print('env =', env)
print('browser path =', env.BrowserExecutablePath)
print('SUCCESS')
