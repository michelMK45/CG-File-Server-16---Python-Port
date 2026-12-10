@echo off
REM WARP regression test for ui_pipeline_state.h. Builds into %TEMP% and runs it.
setlocal
set "VSWHERE=%ProgramFiles(x86)%\Microsoft Visual Studio\Installer\vswhere.exe"
for /f "usebackq delims=" %%i in (`"%VSWHERE%" -latest -property installationPath 2^>nul`) do set "VS=%%i"
if not defined VS (echo ERROR: Visual Studio not found & exit /b 1)
call "%VS%\VC\Auxiliary\Build\vcvarsall.bat" x64 >nul || exit /b 1
set "OUT=%TEMP%\cgfs16_test_ui_pipeline_state"
if not exist "%OUT%" mkdir "%OUT%"
cl /nologo /W3 /EHsc /std:c++17 "%~dp0test_ui_pipeline_state.cpp" /Fo:"%OUT%\\" /Fe:"%OUT%\test_ui_pipeline_state.exe" >"%OUT%\build.log" || (type "%OUT%\build.log" & exit /b 1)
"%OUT%\test_ui_pipeline_state.exe"
