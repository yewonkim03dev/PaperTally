@echo off
setlocal
pushd "%~dp0.."
if not exist ".venv-build\Scripts\python.exe" (
    python -m venv .venv-build || goto :failed
)
".venv-build\Scripts\python.exe" -m pip install -r requirements.txt "PyInstaller>=6.16,<7" || goto :failed
".venv-build\Scripts\python.exe" -m PyInstaller --noconfirm --clean --onedir --windowed --noupx ^
    --name QuestionnaireTabulator --collect-all pypdfium2_raw main.py || goto :failed
echo Windows app: dist\QuestionnaireTabulator\QuestionnaireTabulator.exe
popd
exit /b 0

:failed
popd
exit /b 1
