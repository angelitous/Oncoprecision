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
echo(%ORIGIN%| findstr /i /r /c:"^https://github[.]com/angelitous/Oncoprecision[.]git$" /c:"^https://github[.]com/angelitous/Oncoprecision$" /c:"^git@github[.]com:angelitous/Oncoprecision[.]git$" /c:"^ssh://git@github[.]com:angelitous/Oncoprecision[.]git$" >nul
if not errorlevel 1 set "ORIGIN_OK=1"
if not defined ORIGIN_OK (
  echo origin does not point to angelitous/Oncoprecision.
  goto :fail
)

rem Permit only the retired launcher deletion already known to be quarantined.
set "DIRTY_OTHER="
for /f "delims=" %%P in ('git diff --name-only') do (
  if /i not "%%P"=="scripts/Close-G0.ps1" set "DIRTY_OTHER=1"
)
for /f "delims=" %%P in ('git diff --cached --name-only') do set "DIRTY_OTHER=1"
for /f "delims=" %%P in ('git ls-files --others --exclude-standard') do set "DIRTY_OTHER=1"
if defined DIRTY_OTHER (
  echo The checkout has local changes. Nothing will be overwritten.
  goto :fail
)

echo Updating sprint/S0 from origin using fast-forward only...
git fetch --prune origin refs/heads/sprint/S0:refs/remotes/origin/sprint/S0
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

echo.
echo ONCOPRECISION G0 AUTONOMOUS ENGINEERING SYSTEM
echo Python:
py -3 --version
if errorlevel 1 goto :fail
echo Starting resumable G0 orchestration...
py -3 "%~dp0g0_orchestrator.py" --repo-root "%CD%"
set "EXIT_CODE=%ERRORLEVEL%"
echo.
if "%EXIT_CODE%"=="0" (
  echo G0_GATE=PASS
  echo G0_TAG=PASS
) else if "%EXIT_CODE%"=="10" (
  echo G0_GATE=INCOMPLETE
  echo Resolve the single MANUAL_REQUIRED action shown above, then run this BAT again.
) else (
  echo G0_GATE=FAIL
  echo Inspect the local G0 evidence and log directory.
)
popd
pause
exit /b %EXIT_CODE%

:fail
set "EXIT_CODE=20"
popd
echo G0_GATE=FAIL
pause
exit /b %EXIT_CODE%
