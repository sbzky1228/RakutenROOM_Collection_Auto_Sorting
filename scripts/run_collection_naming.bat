@echo off
rem Called from Windows Task Scheduler (every 2 weeks).
rem Keep this file ASCII only: cmd.exe may misread UTF-8 Japanese text.
cd /d "%~dp0.."
if not exist logs mkdir logs
rem Run Python in UTF-8 mode so Japanese log text is not garbled.
set PYTHONUTF8=1
if exist .venv\Scripts\activate.bat call .venv\Scripts\activate.bat
python -m cli.name_collections >> logs\collection_naming.log 2>&1
