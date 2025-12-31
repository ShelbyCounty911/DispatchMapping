@echo off
setlocal enabledelayedexpansion

:: ======================================================================
:: SCRIPT: Dispatch Mapping Workflow - Locators Only
:: CLIENT: Shelby County 9-1-1 of TN
:: ======================================================================

title Dispatch Mapping: Rebuild and/or publish locators only

:: 1. Define Paths
set ARCPY_EXE="C:\Program Files\ArcGIS\Pro\bin\Python\envs\arcgispro-py3\python.exe"
set SCRIPT_PATH="C:\Automation\DispatchMapping\DispatchMapping\locators.py"
set LOG_FILE="C:\Automation\DispatchMapping\Logs\locator_build_history.log"

:: Ensure Log folder exists
if not exist "C:\Automation\DispatchMapping\Logs" mkdir "C:\Automation\DispatchMapping\Logs"

echo [PROCESS] Starting locator update at %DATE% %TIME%
echo [PROCESS] Starting locator update at %DATE% %TIME% >> %LOG_FILE%

:: 2. Execute Python Script
%ARCPY_EXE% %SCRIPT_PATH%

:: 3. Check for success and log result
if %ERRORLEVEL% EQU 0 (
    echo [SUCCESS] Completed at %TIME%
    echo [SUCCESS] Completed at %TIME% >> %LOG_FILE%
) else (
    echo [FAILURE] Script failed with error code %ERRORLEVEL% at %TIME%
    echo [FAILURE] Script failed with error code %ERRORLEVEL% at %TIME% >> %LOG_FILE%
)

echo.
echo Log updated at: %LOG_FILE%
echo.
pause