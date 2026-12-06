@echo off
rem
rem Start VyDrill on Windows.
rem
rem The only thing the user needs is Python. Everything else - the virtual
rem environment, the dependencies, the application itself - is set up by
rem launcher.py, which this script calls.
rem
rem   run.bat                 start VyDrill
rem   run.bat --no-window     start it without the interface
rem   run.bat --verbose       print the engine's log to the terminal

setlocal

rem Resolve this script's own directory, so the project may live anywhere.
set "HERE=%~dp0"

rem Find a Python 3: the launcher is started with the "py" launcher first,
rem then a plain "python", and finally a "python3" that some installations
rem put on the path.
set "PYTHON="

py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>&1
if %ERRORLEVEL%==0 set "PYTHON=py -3"

if not defined PYTHON (
    python -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>&1
    if %ERRORLEVEL%==0 set "PYTHON=python"
)

if not defined PYTHON (
    python3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>&1
    if %ERRORLEVEL%==0 set "PYTHON=python3"
)

if not defined PYTHON (
    echo VyDrill needs Python 3.11 or newer, and no Python was found.
    echo Install it from https://www.python.org/downloads/ and try again.
    echo When installing it, tick "Add python.exe to PATH".
    exit /b 1
)

%PYTHON% "%HERE%launcher.py" %*
exit /b %ERRORLEVEL%
