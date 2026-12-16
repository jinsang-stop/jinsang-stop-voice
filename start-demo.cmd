@echo off
rem Jinsang-stop: start all services in demo mode (Docker Desktop must be running).
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\start-all.ps1" -Demo %*
pause
