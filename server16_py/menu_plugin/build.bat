@echo off
setlocal EnableDelayedExpansion
REM Builds bin\SERVER16_Menu.asi (x64 FIFA Plugin Loader plugin, the in-game menu). build_exe.bat runs it, Set Up
REM installs the result (ingame_menu_install.py).
REM Needs the overlay's RmlUi/FreeType libs (run scripts\setup_rmlui_thirdparty.bat once if they are missing).
REM   build.bat        -> build the .asi only
REM   build.bat test   -> build and run bridge_core_test.exe first; a failed test aborts the build

set "RUN_TESTS=0"
if /i "%~1"=="test" set "RUN_TESTS=1"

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
set "OUTDIR=%~dp0..\..\build\menu_plugin"
set "BINDIR=%~dp0..\..\bin"
if not exist "%OUTDIR%" mkdir "%OUTDIR%"

if "%RUN_TESTS%"=="1" (
  cl /nologo /O2 /W4 /EHa /std:c++17 /utf-8 /MT ^
    "%SRCDIR%bridge_core_test.cpp" ^
    /Fo:"%OUTDIR%\\" /Fd:"%OUTDIR%\bridge_core_test.pdb" ^
    /link /OUT:"%OUTDIR%\bridge_core_test.exe"
  if errorlevel 1 (
    echo BUILD FAILED: bridge_core_test.exe
    exit /b 1
  )
  "%OUTDIR%\bridge_core_test.exe"
  if errorlevel 1 (
    echo TESTS FAILED: bridge_core_test.exe
    exit /b 1
  )
)

REM Rich panel renderer: RmlUi + FreeType are the overlay's static /MT libs (scripts\setup_rmlui_thirdparty.bat
REM builds them). The D3D DLLs are delay-loaded, so a missing one only disables the renderer (SEH in rich::Install),
REM never the bridge.
set "THIRDPARTY=%SRCDIR%..\d3d_overlay\thirdparty"
cl /nologo /O2 /W4 /EHa /std:c++17 /utf-8 /MT /LD ^
  "%SRCDIR%SERVER16_Menu.cpp" "%SRCDIR%rich_render.cpp" "%SRCDIR%rich_rml_dx11.cpp" "%SRCDIR%rich_typing.cpp" "%SRCDIR%rich_keyblock.cpp" "%SRCDIR%rich_mouse.cpp" ^
  /I "%THIRDPARTY%\RmlUi\Include" /I "%SRCDIR%..\d3d_overlay" ^
  /Fo:"%OUTDIR%\\" /Fd:"%OUTDIR%\SERVER16_Menu.pdb" ^
  /link /DLL /OUT:"%BINDIR%\SERVER16_Menu.asi" /IMPLIB:"%OUTDIR%\SERVER16_Menu.lib" kernel32.lib user32.lib ^
  d3d11.lib dxgi.lib d3dcompiler.lib ole32.lib windowscodecs.lib ^
  /LIBPATH:"%THIRDPARTY%\build\RmlUi" rmlui.lib ^
  /LIBPATH:"%THIRDPARTY%\install\freetype\lib" freetype.lib ^
  delayimp.lib /DELAYLOAD:d3d11.dll /DELAYLOAD:d3dcompiler_47.dll
if errorlevel 1 (
  echo BUILD FAILED: SERVER16_Menu.asi
  exit /b 1
)
echo BUILD OK: %BINDIR%\SERVER16_Menu.asi
exit /b 0
