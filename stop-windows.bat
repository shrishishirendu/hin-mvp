@echo off
cd /d "%~dp0"
docker compose down
echo HIN stopped. Your demo data is kept for next time.
pause
