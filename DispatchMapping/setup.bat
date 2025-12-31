@echo off
setlocal enabledelayedexpansion

:: ======================================================================
:: SCRIPT: Dispatch Mapping Workflow - Setup Only
:: CLIENT: Shelby County 9-1-1 of TN
:: ======================================================================

title Dispatch Mapping: Setup Only

:: 1. Define Paths (No quotes here)
:: FIX: Changed 'setup.exe' to 'python.exe'
set ARCPY_EXE=C:\Program Files\ArcGIS\Pro\bin\Python\envs\arcgispro-py3\python.exe
set SCRIPT_PATH=C:\Automation\DispatchMapping\DispatchMapping\setup.py
set LOG_FILE=C:\Automation\DispatchMapping\Logs\setup_build_history.log

:: Ensure Log folder exists
if not exist "C:\Automation\DispatchMapping\Logs" mkdir "C:\Automation\DispatchMapping\Logs"

:: PRE-FLIGHT CHECK: Ensure the Python Interpreter actually exists
if not exist "%ARCPY_EXE%" (
    echo [ERROR] ArcGIS Python not found at: "%ARCPY_EXE%"
    echo Please verify your ArcGIS Pro installation path.
    pause
    exit /b 1
)

echo [PROCESS] Starting setup at %DATE% %TIME%
echo [PROCESS] Starting setup at %DATE% %TIME% >> %LOG_FILE%

:: 2. Execute Python Script (Quotes added here to handle spaces in Program Files)
"%ARCPY_EXE%" "%SCRIPT_PATH%"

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