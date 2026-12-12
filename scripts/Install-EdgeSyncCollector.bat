@echo off
setlocal EnableExtensions DisableDelayedExpansion

rem Run from an elevated cmd.exe on a Mailbox server in the subscribed AD site.
rem Optional argument: SSH reader account (default: mail_status_reader).
set "READER_ACCOUNT=%~1"
if not defined READER_ACCOUNT set "READER_ACCOUNT=mail_status_reader"
set "TASK_NAME=ExchangeEdgeDashboard-EdgeSyncStatus"
set "INSTALL_DIR=%ProgramData%\ExchangeEdgeDashboardEdgeSync"
set "OUTPUT_DIR=%ProgramData%\ExchangeEdgeDashboardStatus"
set "OUTPUT_FILE=%OUTPUT_DIR%\edge-sync.json"
set "SOURCE_SCRIPT=%~dp0Collect-EdgeSyncStatus.ps1"
set "TARGET_SCRIPT=%INSTALL_DIR%\Collect-EdgeSyncStatus.ps1"
set "RUNNER=%INSTALL_DIR%\Run-EdgeSyncCollector.cmd"
set "POWERSHELL=%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe"

fltmc >nul 2>&1
if errorlevel 1 (
    echo ERROR: Run this installer as Administrator.
    exit /b 1
)
if not exist "%SOURCE_SCRIPT%" (
    echo ERROR: Collect-EdgeSyncStatus.ps1 must be next to this BAT file.
    exit /b 1
)
schtasks.exe /query /tn "%TASK_NAME%" >nul 2>&1
if not errorlevel 1 (
    echo ERROR: Task already exists. No files or task were changed.
    echo Inspect or remove that exact task before reinstalling.
    exit /b 1
)

if not exist "%INSTALL_DIR%\" mkdir "%INSTALL_DIR%"
if errorlevel 1 exit /b 1
if not exist "%OUTPUT_DIR%\" mkdir "%OUTPUT_DIR%"
if errorlevel 1 exit /b 1
rem Only Administrators and SYSTEM may change the script. The reader may only read the result.
icacls "%INSTALL_DIR%" /inheritance:r /grant:r "*S-1-5-32-544:(OI)(CI)F" "*S-1-5-18:(OI)(CI)F" >nul
if errorlevel 1 (
    echo ERROR: Could not restrict access to "%INSTALL_DIR%".
    exit /b 1
)
icacls "%OUTPUT_DIR%" /inheritance:r /grant:r "*S-1-5-32-544:(OI)(CI)F" "*S-1-5-18:(OI)(CI)F" "%READER_ACCOUNT%:(OI)(CI)RX" >nul
if errorlevel 1 (
    echo ERROR: Could not grant "%READER_ACCOUNT%" access to "%OUTPUT_DIR%". Create that account first.
    exit /b 1
)
copy /y "%SOURCE_SCRIPT%" "%TARGET_SCRIPT%" >nul
if errorlevel 1 exit /b 1

rem Prove the check works before a recurring task is installed.
echo Testing a single read-only check...
"%POWERSHELL%" -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "%TARGET_SCRIPT%" -OutputPath "%OUTPUT_FILE%"
if errorlevel 1 (
    echo ERROR: The check failed. No scheduled task was created.
    exit /b 1
)

> "%RUNNER%" echo @echo off
>> "%RUNNER%" echo "%POWERSHELL%" -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "%TARGET_SCRIPT%" -OutputPath "%OUTPUT_FILE%" ^> "%INSTALL_DIR%\collector-last-run.log" 2^>^&1
if errorlevel 1 exit /b 1

echo Creating task as %USERDOMAIN%\%USERNAME%.
echo Windows will ask for this administrator account's password.
echo Do not type a password into the command line or share it.
schtasks.exe /create /tn "%TASK_NAME%" /sc minute /mo 5 /tr "%RUNNER%" /ru "%USERDOMAIN%\%USERNAME%" /rp * /rl highest
if errorlevel 1 (
    echo ERROR: Task registration failed. Existing result and script were kept.
    exit /b 1
)
schtasks.exe /run /tn "%TASK_NAME%"
if errorlevel 1 exit /b 1
echo Task started. The result is refreshed every 5 minutes.
echo Result: "%OUTPUT_FILE%"
exit /b 0
