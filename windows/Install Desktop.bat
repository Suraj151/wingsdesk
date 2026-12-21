@echo off
setlocal EnableExtensions
cd /d "%~dp0.."
set "ROOT=%CD%"

rem 1) A Python 3.11+ launcher or interpreter with venv.
where py >nul 2>nul
if not errorlevel 1 (
    py -3 -c "import sys, venv, ensurepip; sys.exit(sys.version_info < (3,11))" >nul 2>nul
    if not errorlevel 1 ( py -3 install_desktop.py %* & goto :done )
)
where python >nul 2>nul
if not errorlevel 1 (
    python -c "import sys, venv, ensurepip; sys.exit(sys.version_info < (3,11))" >nul 2>nul
    if not errorlevel 1 ( python install_desktop.py %* & goto :done )
)

rem 2) uv, already installed or ours.
set "UV="
if exist "%ROOT%\.tools\uv\uv.exe" set "UV=%ROOT%\.tools\uv\uv.exe"
if not defined UV for /f "delims=" %%U in ('where uv 2^>nul') do if not defined UV set "UV=%%U"
if not defined UV if exist "%USERPROFILE%\.local\bin\uv.exe" set "UV=%USERPROFILE%\.local\bin\uv.exe"

rem 3) Neither: download uv (official installer, this folder only, PATH untouched).
if not defined UV (
    echo No Python 3.11+ found. Downloading uv to fetch a private Python 3.12 ^(this folder only^)...
    powershell -NoProfile -ExecutionPolicy Bypass -Command "$env:UV_INSTALL_DIR=(Join-Path $env:ROOT '.tools\uv'); $env:UV_NO_MODIFY_PATH='1'; $env:INSTALLER_NO_MODIFY_PATH='1'; irm https://astral.sh/uv/install.ps1 | iex" >nul
    if exist "%ROOT%\.tools\uv\uv.exe" set "UV=%ROOT%\.tools\uv\uv.exe"
)
if not defined UV (
    echo Could not set up Python automatically. Check the network connection and run this again.
    pause
    exit /b 1
)
"%UV%" run --no-project --python 3.12 install_desktop.py %*

:done
if errorlevel 1 (
    echo Setup did not finish. Check the messages above.
    pause
    exit /b 1
)
exit /b 0
