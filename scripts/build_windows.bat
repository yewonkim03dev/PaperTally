@echo off
setlocal
pushd "%~dp0.."
if not defined INNO_SETUP_ISCC if exist "%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" set "INNO_SETUP_ISCC=%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"
if not defined INNO_SETUP_ISCC if exist "%ProgramFiles%\Inno Setup 6\ISCC.exe" set "INNO_SETUP_ISCC=%ProgramFiles%\Inno Setup 6\ISCC.exe"
if not defined INNO_SETUP_ISCC for /f "delims=" %%I in ('where ISCC.exe 2^>nul') do if not defined INNO_SETUP_ISCC set "INNO_SETUP_ISCC=%%I"
if not exist "%INNO_SETUP_ISCC%" (
    echo Install Inno Setup 6 or set INNO_SETUP_ISCC to the full path of ISCC.exe.
    goto :failed
)
if not exist ".venv-build\Scripts\python.exe" (
    python -m venv .venv-build || goto :failed
)
".venv-build\Scripts\python.exe" -m pip install -r requirements.txt "PyInstaller>=6.16,<7" || goto :failed
".venv-build\Scripts\python.exe" -m PyInstaller --noconfirm --clean --onedir --windowed --noupx ^
    --name QuestionnaireTabulator --collect-all pypdfium2_raw ^
    --collect-binaries onnxruntime --collect-data onnxruntime --collect-data certifi ^
    --icon "assets\questionnaire.ico" --add-data "assets:assets" main.py || goto :failed
if not exist "release" mkdir "release"
"%INNO_SETUP_ISCC%" "installer\QuestionnaireTabulator.iss" || goto :failed
set "PAPERTALLY_INSTALLER="
for /f "delims=" %%I in ('.venv-build\Scripts\python.exe scripts\windows_release.py --installer-path') do set "PAPERTALLY_INSTALLER=%%I"
if not defined PAPERTALLY_INSTALLER goto :failed
if not exist "%PAPERTALLY_INSTALLER%" goto :failed
echo Windows app: dist\QuestionnaireTabulator\QuestionnaireTabulator.exe
echo Windows installer: %PAPERTALLY_INSTALLER%
popd
exit /b 0

:failed
popd
exit /b 1
