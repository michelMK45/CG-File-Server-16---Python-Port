@echo off
rem Drop a .rx3 on this file, or run it to get an empty viewer (O = open).
python "%~dp0viewer.py" %*
if errorlevel 1 pause
