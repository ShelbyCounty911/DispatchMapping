@echo off

:: ======================================================================
:: SCRIPT: Dispatch Mapping Workflow - Vector Tile Packages Only
:: CLIENT: Shelby County 9-1-1 of TN
:: PURPOSE: Executes locator building and sharing logic
:: ======================================================================

:: Set title of cmd window for easier identification
title Dispatch Mapping: Rebuild and/or publish vector tile packages only

:: 1. Define the path to the ArcGIS Pro python interpreter (or equivalent)
set ARCPY_EXE="C:\Program Files\ArcGIS\Pro\bin\Python\envs\arcgispro-py3\python.exe"
echo Using interpreter: "C:\Program Files\ArcGIS\Pro\bin\Python\envs\arcgispro-py3\python.exe"
echo.

:: 2. Define the path to the Python script that contains locator logic
set SCRIPT_PATH="C:\Automation\DispatchMapping\DispatchMapping\vectortilepackages.py"
echo Location of script: "C:\Automation\DispatchMapping\DispatchMapping\vectortilepackages.py"
echo.

echo Initializing locator build and share process...
:: 3. %ARCPY_EXE% %SCRIPT_PATH%
echo.

:: 4. Check for success
if %ERRORLEVEL% EQU 0 (
    echo [SUCCESS] Mapping workflow completed at %TIME%
) else (
    echo [FAILURE] Script failed with error code %ERRORLEVEL%
)

pause