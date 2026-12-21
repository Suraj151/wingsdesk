@echo off
setlocal EnableExtensions DisableDelayedExpansion
cd /d "%~dp0.."
rem Prefer a system interpreter so Windows can release the installed files.
py -3 -c "import sys; sys.exit(sys.version_info < (3,11))" >nul 2>nul
if not errorlevel 1 (
    py -3 uninstall_desktop.py
    goto :done
)
python -c "import sys; sys.exit(sys.version_info < (3,11))" >nul 2>nul
if not errorlevel 1 (
    python uninstall_desktop.py
    goto :done
)
if not defined WINGSDESK_HOME set "WINGSDESK_HOME=%USERPROFILE%\.wingsdesk"
set "PY=%WINGSDESK_HOME%\app\.tools\desktop-qt\Scripts\python.exe"
"%PY%" -c "import sys; sys.exit(sys.version_info < (3,11))" >nul 2>nul
if errorlevel 1 (
    echo Could not find Python 3.11 or newer. Install it and retry.
    pause
    exit /b 1
)
"%PY%" uninstall_desktop.py
:done
set "RESULT=%errorlevel%"
pause
exit /b %RESULT%
