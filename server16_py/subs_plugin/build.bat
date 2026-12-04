@echo off
setlocal EnableDelayedExpansion
REM Builds bin\SERVER16_Subs.asi (FIFA Plugin Loader plugin, x64) after its selftest (stub bytes
REM identical to dinput8 L9.120's L9-39). build_exe.bat calls this too, from an environment where
REM vcvarsall x64 already ran; standalone it sets the environment up.

where cl >nul 2>&1
if not errorlevel 1 goto compile

set "VSWHERE=%ProgramFiles(x86)%\Microsoft Visual Studio\Installer\vswhere.exe"
if not exist "%VSWHERE%" (
  echo ERROR: vswhere.exe not found. Install Visual Studio with "Desktop development with C++".
  exit /b 1
)
set "VSINSTALL="
for /f "usebackq delims=" %%i in (`call "%VSWHERE%" -latest -property installationPath`) do set "VSINSTALL=%%i"
if not defined VSINSTALL (
  echo ERROR: No Visual Studio installation found.
  exit /b 1
)
call "%VSINSTALL%\VC\Auxiliary\Build\vcvarsall.bat" x64 >nul
if errorlevel 1 (
  echo ERROR: vcvarsall.bat x64 failed.
  exit /b 1
)

:compile
set "SRCDIR=%~dp0"
set "BINDIR=%~dp0..\..\bin"
set "OBJDIR=%~dp0..\..\build\subs_plugin"
if not exist "%BINDIR%" mkdir "%BINDIR%"
if not exist "%OBJDIR%" mkdir "%OBJDIR%"

cl /nologo /O2 /W4 /EHsc /std:c++17 /MT "%SRCDIR%selftest.cpp" ^
  /Fo:"%OBJDIR%\\" /Fe:"%OBJDIR%\selftest.exe" >nul
if errorlevel 1 (
  echo BUILD FAILED: SERVER16_Subs selftest
  exit /b 1
)
"%OBJDIR%\selftest.exe"
if errorlevel 1 (
  echo BUILD FAILED: SERVER16_Subs selftest - stub bytes differ from L9-39
  exit /b 1
)

cl /nologo /O2 /W4 /EHsc /std:c++17 /MT /LD ^
  "%SRCDIR%SERVER16_Subs.cpp" ^
  /Fo:"%OBJDIR%\\" /Fd:"%OBJDIR%\SERVER16_Subs.pdb" ^
  /link /DLL /OUT:"%BINDIR%\SERVER16_Subs.asi" /IMPLIB:"%OBJDIR%\SERVER16_Subs.lib" kernel32.lib
if errorlevel 1 (
  echo BUILD FAILED: SERVER16_Subs.asi
  exit /b 1
)
echo BUILD OK: %BINDIR%\SERVER16_Subs.asi
exit /b 0
