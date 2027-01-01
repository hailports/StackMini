@echo off
title hailports
if not exist "%~dp0files\start.ps1" (
  echo Some hailports files are missing.
  echo Right-click the downloaded zip, choose Extract All, then open this file from the new folder.
  pause
  exit /b 1
)
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0files\start.ps1" %*
if errorlevel 1 (
  if not defined HAILPORTS_NO_PAUSE pause
  exit /b 1
)
