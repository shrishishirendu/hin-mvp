@echo off
cd /d "%~dp0"
where docker >nul 2>nul || (echo Docker Desktop is not installed. Install it from https://www.docker.com/products/docker-desktop/ then run this again. & pause & exit /b 1)
docker info >nul 2>nul || (echo Docker Desktop is not running. Start it, wait for Engine running, then run this again. & pause & exit /b 1)
docker compose down >nul 2>nul
powershell -NoProfile -ExecutionPolicy Bypass -File make-env.ps1 || (echo Could not prepare .env & pause & exit /b 1)
set HIN_PORT=8080
for /f "tokens=1,* delims==" %%a in (.env) do if /i "%%a"=="HIN_PORT" set HIN_PORT=%%b
echo Building and starting HIN on port %HIN_PORT%. The first time takes 10-20 minutes.
docker compose up --build -d || (echo Start failed. See the messages above. If the port is in use, change HIN_PORT in .env and run this again. & pause & exit /b 1)
echo.
echo HIN is running at http://localhost:%HIN_PORT%
echo Sign in as clinician@hin.test, reviewer@hin.test or admin@hin.test with password synthetic-demo-only
start http://localhost:%HIN_PORT%
pause
