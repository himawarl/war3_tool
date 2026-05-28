@echo off
setlocal

cd /d "%~dp0"

set "FLOW_NAME=kk_bsyzz"
set "RUNTIME_DIR=F:\kprun"
set "BIN_DIR=%RUNTIME_DIR%\bin"
set "FLOW_SRC=asserts\image_steps\%FLOW_NAME%"
set "FLOW_DST=%RUNTIME_DIR%\asserts\image_steps\%FLOW_NAME%"
set "SPEC_FILE=packaging\pyinstaller\war3_tool_runner.spec"
set "WORK_DIR=build\pyinstaller-runner"
if "%COPY_WORKFLOW%"=="" set "COPY_WORKFLOW=0"

if not exist "%SPEC_FILE%" (
  echo Missing spec file: %SPEC_FILE%
  exit /b 1
)

if not exist "%BIN_DIR%" mkdir "%BIN_DIR%"

echo Building runner exe...
uv run pyinstaller ^
  --noconfirm ^
  --clean ^
  --distpath "%BIN_DIR%" ^
  --workpath "%WORK_DIR%" ^
  "%SPEC_FILE%"
if errorlevel 1 exit /b %errorlevel%

if "%COPY_WORKFLOW%"=="1" (
  if not exist "%FLOW_SRC%\workflow.toml" (
    echo Missing workflow package: %FLOW_SRC%\workflow.toml
    exit /b 1
  )
  if not exist "%RUNTIME_DIR%\asserts\image_steps" mkdir "%RUNTIME_DIR%\asserts\image_steps"
  echo Copying workflow package...
  robocopy "%FLOW_SRC%" "%FLOW_DST%" /E /NFL /NDL /NJH /NJS /NP
  if %errorlevel% GEQ 8 exit /b %errorlevel%
)

echo.
echo Build complete:
echo   %BIN_DIR%\war3-tool-runner.exe
if "%COPY_WORKFLOW%"=="1" echo   %FLOW_DST%
echo.
echo Example:
echo   %BIN_DIR%\war3-tool-runner.exe --flow-dir "path\to\workflow-package"

exit /b 0
