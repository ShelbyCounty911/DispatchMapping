@echo off
setlocal enabledelayedexpansion

:: ======================================================================
:: SCRIPT: Dispatch Mapping Workflow - VTPK & Locators (Parallel)
:: CLIENT: Shelby County 9-1-1 of TN
:: ======================================================================

title Dispatch Mapping: Rebuild and/or publish VTPKs and Locators

:: ── Paths ──────────────────────────────────────────────────────────────
set ARCPY_EXE=C:\Program Files\ArcGIS\Pro\bin\Python\envs\arcgispro-py3\python.exe
set LOC_SCRIPT_PATH=C:\Automation\DispatchMapping\DispatchMapping\locators.py
set VTPK_SCRIPT_PATH=C:\Automation\DispatchMapping\DispatchMapping\vectortilepackages.py
set LOG_DIR=C:\Automation\DispatchMapping\Logs
set LOG_FILE=%LOG_DIR%\vtpk_build_history.log
set LOC_LOG=%LOG_DIR%\locators_run.log
set VTPK_LOG=%LOG_DIR%\vtpks_run.log
set LOC_EXIT=%LOG_DIR%\locators.exitcode
set VTPK_EXIT=%LOG_DIR%\vtpks.exitcode

if not exist "%LOG_DIR%" mkdir "%LOG_DIR%"

:: Clean up any stale exit-code sentinels from a previous run
if exist "%LOC_EXIT%"  del "%LOC_EXIT%"
if exist "%VTPK_EXIT%" del "%VTPK_EXIT%"

echo [PROCESS] Starting parallel update at %DATE% %TIME%
echo [PROCESS] Starting parallel update at %DATE% %TIME% >> "%LOG_FILE%"

:: ── Launch both scripts in parallel ────────────────────────────────────
:: Each runs in its own cmd window and writes its exit code to a sentinel
:: file when done. We poll for both sentinels below.
::
:: /MIN  keeps the sub-windows out of the way.
:: The trailing "& echo !ERRORLEVEL! > <sentinel>" pattern captures the
:: Python exit code even when the interpreter exits cleanly with 0.

start "Locators"      /MIN cmd /c ^
    ""%ARCPY_EXE%" "%LOC_SCRIPT_PATH%"  > "%LOC_LOG%"  2>&1  & echo !ERRORLEVEL! > "%LOC_EXIT%""

start "VectorTiles"   /MIN cmd /c ^
    ""%ARCPY_EXE%" "%VTPK_SCRIPT_PATH%" > "%VTPK_LOG%" 2>&1  & echo !ERRORLEVEL! > "%VTPK_EXIT%""

echo Both scripts launched. Waiting for completion...

:: ── Poll until both sentinel files appear ──────────────────────────────
:WAIT_LOOP
timeout /t 60 /nobreak >nul

set LOC_DONE=0
set VTPK_DONE=0

if exist "%LOC_EXIT%"  set LOC_DONE=1
if exist "%VTPK_EXIT%" set VTPK_DONE=1

if %LOC_DONE%==0  echo   [WAITING] Locators still running...
if %VTPK_DONE%==0 echo   [WAITING] Vector tile packages still running...

if %LOC_DONE%==0  goto WAIT_LOOP
if %VTPK_DONE%==0 goto WAIT_LOOP

:: ── Read exit codes from sentinel files ────────────────────────────────
set /p LOC_RC=  < "%LOC_EXIT%"
set /p VTPK_RC= < "%VTPK_EXIT%"

:: Trim any trailing whitespace/newline that cmd may have left in the file
for /f "tokens=1" %%A in ("%LOC_RC%")  do set LOC_RC=%%A
for /f "tokens=1" %%A in ("%VTPK_RC%") do set VTPK_RC=%%A

echo [RESULT] Locators   exit code: %LOC_RC%
echo [RESULT] Vector tiles exit code: %VTPK_RC%

:: ── Final reporting ────────────────────────────────────────────────────
set OVERALL_ERROR=0

if "%LOC_RC%" NEQ "0" (
    set OVERALL_ERROR=1
    echo [ERROR] Locators failed with exit code %LOC_RC% at %TIME%
    echo [ERROR] Locators failed with exit code %LOC_RC% at %TIME% >> "%LOG_FILE%"
)
if "%VTPK_RC%" NEQ "0" (
    set OVERALL_ERROR=1
    echo [ERROR] VTPKs failed with exit code %VTPK_RC% at %TIME%
    echo [ERROR] VTPKs failed with exit code %VTPK_RC% at %TIME% >> "%LOG_FILE%"
)

if %OVERALL_ERROR% EQU 0 (
    echo [SUCCESS] Full workflow completed at %TIME%
    echo [SUCCESS] Full workflow completed at %TIME% >> "%LOG_FILE%"
) else (
    echo [FAILURE] One or more steps failed. Check individual logs for details.
    echo [FAILURE] Workflow partial failure at %TIME% >> "%LOG_FILE%"
    echo   Locators log:     %LOC_LOG%
    echo   Vector tiles log: %VTPK_LOG%
)

echo.
echo Main log: %LOG_FILE%
pause