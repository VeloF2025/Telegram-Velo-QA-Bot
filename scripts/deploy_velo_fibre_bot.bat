@echo off
REM Deploy Velo Fibre Bot to VPS
REM
REM This script:
REM 1. Builds the velo-fibre-bot Docker image
REM 2. Saves and transfers to VPS
REM 3. Loads on VPS
REM 4. Stops old boss-dr-qa-bot container
REM 5. Starts new velo-fibre-bot container
REM
REM Usage: deploy_velo_fibre_bot.bat

echo ========================================
echo Velo Fibre Bot Deployment
echo ========================================
echo.

REM Set variables
set VPS_HOST=root@72.61.197.178
set IMAGE_NAME=boss-velo-fibre-bot
set CONTAINER_NAME=velo-fibre-bot

echo [1/6] Building Docker image...
docker build -f infrastructure/Dockerfile.velo-fibre-bot -t %IMAGE_NAME%:latest .
if errorlevel 1 (
    echo ERROR: Docker build failed
    exit /b 1
)
echo ✅ Image built successfully

echo.
echo [2/6] Saving Docker image...
docker save %IMAGE_NAME%:latest -o %TEMP%\%IMAGE_NAME%.tar
if errorlevel 1 (
    echo ERROR: Failed to save image
    exit /b 1
)
echo ✅ Image saved to %TEMP%\%IMAGE_NAME%.tar

echo.
echo [3/6] Transferring to VPS...
ssh %VPS_HOST% "docker load" < %TEMP%\%IMAGE_NAME%.tar
if errorlevel 1 (
    echo ERROR: Failed to transfer image
    exit /b 1
)
echo ✅ Image loaded on VPS

echo.
echo [4/6] Stopping old boss-dr-qa-bot container...
ssh %VPS_HOST% "docker stop boss-dr-qa-bot 2>/dev/null || echo 'Container not running'"
ssh %VPS_HOST% "docker rm boss-dr-qa-bot 2>/dev/null || echo 'Container not found'"
echo ✅ Old container stopped

echo.
echo [5/6] Stopping old container if exists...
ssh %VPS_HOST% "docker stop %CONTAINER_NAME% 2>/dev/null || echo 'No container to stop'"
ssh %VPS_HOST% "docker rm %CONTAINER_NAME% 2>/dev/null || echo 'No container to remove'"
echo ✅ Old container cleaned up

echo.
echo [6/7] Starting new velo-fibre-bot container...
ssh %VPS_HOST% "docker run -d --name %CONTAINER_NAME% --network host --restart unless-stopped -v /root/boss_data/dr_sessions:/app/data/dr_sessions -v boss-vps_dr_photos:/app/data/dr_photos -v /root/boss_data/training:/app/data/training -e TELEGRAM_BOT_TOKEN='8506942640:AAH9HNcK5ZydiFDy6VWyB5c1TcxspLyY4lg' -e TELEGRAM_USER_ID='331729090' -e GEMINI_API_KEY='AIzaSyD9vKFCp8tG7j7SfPmtoFbItFFJb9GyKGc' -e PORT='8091' -e POSTGRES_DB='boss_vps' -e POSTGRES_HOST='localhost' -e POSTGRES_USER='boss_admin' -e POSTGRES_PASSWORD='BossVPS2025Secure' %IMAGE_NAME%:latest"
if errorlevel 1 (
    echo ERROR: Failed to start container
    exit /b 1
)
echo ✅ Container started

echo.
echo [7/7] Verifying deployment...
timeout /t 5 /nobreak > nul
ssh %VPS_HOST% "docker ps | grep %CONTAINER_NAME%"
if errorlevel 1 (
    echo ⚠️  WARNING: Container not visible in docker ps
    echo Checking logs...
    ssh %VPS_HOST% "docker logs %CONTAINER_NAME% --tail 20"
    exit /b 1
)

echo.
echo ========================================
echo ✅ Deployment Complete!
echo ========================================
echo.
echo Container: %CONTAINER_NAME%
echo Bot: @velo_fibre_bot
echo Port: 8091
echo Vision: Gemini 2.0 Flash (Experimental)
echo.
echo Check logs: ssh %VPS_HOST% "docker logs %CONTAINER_NAME% --tail 50"
echo Check status: ssh %VPS_HOST% "docker ps | grep %CONTAINER_NAME%"
echo.

REM Cleanup
del %TEMP%\%IMAGE_NAME%.tar

echo Showing recent logs...
ssh %VPS_HOST% "docker logs %CONTAINER_NAME% --tail 20"
