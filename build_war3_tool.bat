@echo off
setlocal

cd /d "%~dp0"

set "BUILD_SCRIPT=scripts\build_pyinstaller.py"
if not exist "%BUILD_SCRIPT%" (
  echo Missing build script: %BUILD_SCRIPT%
  exit /b 1
)

echo Building War3 Tool desktop app...
uv run python "%BUILD_SCRIPT%" --dist-dir "F:\kprun" --name war3_tool %*
if errorlevel 1 exit /b %errorlevel%

echo.
echo Build complete.
echo.
echo Examples:
echo   %~nx0
echo   %~nx0 --console
echo   %~nx0 --tool image_finder
echo.
echo Output:
echo   F:\kprun\war3_tool.exe

exit /b 0
