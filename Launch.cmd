@echo off
cd /d "%~dp0"
if exist "dist\Windfall\Windfall.exe" (
    start "" "dist\Windfall\Windfall.exe"
    exit /b
)
if not exist ".venv\Scripts\pythonw.exe" (
    py -3.12 -m venv .venv || goto :fail
)
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -q -r requirements.txt || goto :fail
start "" ".venv\Scripts\pythonw.exe" start.py
exit /b
:fail
echo Install Python 3.12 with the Windows py launcher and check your connection.
pause
