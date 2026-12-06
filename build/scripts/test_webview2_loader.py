"""Minimal WebView2 smoke test.

Creates a CoreWebView2Environment against the bundled fixed-version runtime and
reports the HRESULT.  Used to verify that the native WebView2Loader.dll and the
bundled runtime are mutually compatible.
"""

import os
import sys

import clr

clr.AddReference('System.Windows.Forms')
clr.AddReference('System.Collections')
clr.AddReference('System.Threading')

from System import Array, Object  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from webview.util import interop_dll_path  # noqa: E402

loader_dir = interop_dll_path('win-x64')
print('loader dir:', loader_dir)
os.environ['Path'] = os.environ.get('Path', '') + ';' + loader_dir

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
except Exception as exc:  # noqa: BLE001
    print('WAIT FAILED:', exc)
    sys.exit(2)

print('env =', env)
print('browser path =', env.BrowserExecutablePath)
print('SUCCESS')
