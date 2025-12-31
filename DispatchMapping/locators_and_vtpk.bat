@echo off
setlocal enabledelayedexpansion

:: ======================================================================
:: SCRIPT: Dispatch Mapping Workflow - VTPK & Locators
:: CLIENT: Shelby County 9-1-1 of TN
:: ======================================================================

title Dispatch Mapping: Rebuild and/or publish VTPKs and Locators

:: 1. Define Paths
set ARCPY_EXE=C:\Program Files\ArcGIS\Pro\bin\Python\envs\arcgispro-py3\python.exe
set LOC_SCRIPT_PATH=C:\Automation\DispatchMapping\DispatchMapping\locators.py
set VTPK_SCRIPT_PATH=C:\Automation\DispatchMapping\DispatchMapping\vectortilepackages.py
set LOG_FILE=C:\Automation\DispatchMapping\Logs\vtpk_build_history.log

:: Track overall success (0 = Good, 1 = Something Failed)
set OVERALL_ERROR=0

if not exist "C:\Automation\DispatchMapping\Logs" mkdir "C:\Automation\DispatchMapping\Logs"

echo [PROCESS] Starting update at %DATE% %TIME% >> %LOG_FILE%

:: 2. Execute Locators
echo [STEP 1] Running Locators...
"%ARCPY_EXE%" "%LOC_SCRIPT_PATH%"
if %ERRORLEVEL% NEQ 0 (
    set OVERALL_ERROR=1
    echo [ERROR] Locators failed at %TIME% >> %LOG_FILE%
)

:: 3. Execute VTPKs
echo [STEP 2] Running Vector Tile Packages...
"%ARCPY_EXE%" "%VTPK_SCRIPT_PATH%"
if %ERRORLEVEL% NEQ 0 (
    set OVERALL_ERROR=1
    echo [ERROR] VTPK failed at %TIME% >> %LOG_FILE%
)

:: 4. Final Reporting
if %OVERALL_ERROR% EQU 0 (
    echo [SUCCESS] Full workflow completed at %TIME%
    echo [SUCCESS] Full workflow completed at %TIME% >> %LOG_FILE%
) else (
    echo [FAILURE] One or more steps failed. Check log for details.
    echo [FAILURE] Workflow partial failure at %TIME% >> %LOG_FILE%
)

echo.
echo Log updated at: %LOG_FILE%
pause