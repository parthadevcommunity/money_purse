@echo off
REM Download and extract the money_purse data archive.
REM Usage: scripts\get_data.bat
cd /d "%~dp0.."
python scripts\download_data.py %*
