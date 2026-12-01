@echo off
setlocal EnableExtensions
set "REPO_ROOT=%~dp0.."
pushd "%REPO_ROOT%" >nul
if errorlevel 1 goto :fail

where git >nul 2>&1
if errorlevel 1 (
  echo Git is not installed or not available in PATH.
  goto :fail
)
where py >nul 2>&1
if errorlevel 1 (
  echo Python Launcher "py" is not available in PATH.
  goto :fail
)

set "ORIGIN="
for /f "delims=" %%R in ('git remote get-url origin 2^>nul') do set "ORIGIN=%%R"
set "ORIGIN_OK="
echo(%ORIGIN%| findstr /i /r /c:"^https://github[.]com/angelitous/Oncoprecision[.]git$" /c:"^https://github[.]com/angelitous/Oncoprecision$" /c:"^git@github[.]com:angelitous/Oncoprecision[.]git$" >nul
if not errorlevel 1 set "ORIGIN_OK=1"
if not defined ORIGIN_OK (
  echo origin does not point to angelitous/Oncoprecision. Stopping.
  goto :fail
)

rem A previous Avast quarantine may have removed only this retired PowerShell
rem launcher. Permit that one expected deletion so the next pull can remove it
rem from Git; reject every other local modification or untracked file.
set "DIRTY_OTHER="
for /f "delims=" %%P in ('git diff --name-only') do (
  if /i not "%%P"=="scripts/Close-G0.ps1" set "DIRTY_OTHER=1"
)
for /f "delims=" %%P in ('git diff --cached --name-only') do set "DIRTY_OTHER=1"
for /f "delims=" %%P in ('git ls-files --others --exclude-standard') do set "DIRTY_OTHER=1"
if defined DIRTY_OTHER (
  echo The checkout has local changes other than the quarantined legacy launcher.
  echo Save or resolve them before continuing. Nothing was overwritten.
  goto :fail
)

echo Updating sprint/S0 from origin...
git fetch --prune origin sprint/S0
if errorlevel 1 goto :fail

for /f "delims=" %%B in ('git branch --show-current') do set "CURRENT_BRANCH=%%B"
if /i not "%CURRENT_BRANCH%"=="sprint/S0" (
  git show-ref --verify --quiet refs/heads/sprint/S0
  if errorlevel 1 (
    git switch --track -c sprint/S0 origin/sprint/S0
  ) else (
    git switch sprint/S0
  )
  if errorlevel 1 goto :fail
)

git pull --ff-only origin sprint/S0
if errorlevel 1 goto :fail

if exist "scripts\Close-G0.ps1" (
  echo Retired PowerShell launcher is still present; refusing to run it.
  goto :fail
)

rem Restore the hash-sealed notebook as raw Git blob bytes; do not invoke PowerShell.
git -c core.autocrlf=false -c core.eol=lf checkout-index --force -- oncoprecision_arp_aime_colab_v0_2.py
if errorlevel 1 goto :fail

echo Python:
py -3 --version
if errorlevel 1 goto :fail

set "BACKUP_ROOT="
set /p "BACKUP_ROOT=External backup drive path (example E:\OncoPrecisionBackups). Press Enter to skip: "

echo Running static G0 sealing. Legacy modules will not be executed; no research data will be downloaded.
if defined BACKUP_ROOT (
  py -3 "%~dp0close_g0.py" --backup-root "%BACKUP_ROOT%"
) else (
  py -3 "%~dp0close_g0.py"
)
set "EXIT_CODE=%ERRORLEVEL%"
echo.
if not "%EXIT_CODE%"=="0" (
  echo G0 local automation did not complete. Read the error above.
) else (
  echo Static extraction completed. G0 remains INCOMPLETE until backup and sandbox controls pass.
)
popd
pause
exit /b %EXIT_CODE%

:fail
set "EXIT_CODE=1"
popd
echo G0 local automation did not complete. Read the error above.
pause
exit /b %EXIT_CODE%
