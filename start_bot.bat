@echo off
title Meeting Bot & Intelligence Dashboard
cd /d "%~dp0"
echo =======================================================
echo  Starting Meeting Bot ^& Intelligence Dashboard...
echo =======================================================
MeetingBot.exe
if %ERRORLEVEL% NEQ 0 (
    echo.
    echo [ERROR] MeetingBot.exe encountered an issue.
    pause
)
