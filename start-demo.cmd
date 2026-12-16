@echo off
rem Jinsang-stop: start all services in demo mode and open the browser when ready.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\start-all.ps1" -Demo %*
pause
