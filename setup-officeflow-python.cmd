@echo off
setlocal EnableExtensions
chcp 65001 >nul
cd /d "%~dp0"
set "PYTHONUTF8=1"

echo [OfficeFlow] Python 실행 환경을 준비합니다.
echo OfficeFlow를 트레이까지 완전히 종료한 후 진행하세요.
echo.

set "RUNTIME_PYTHON="
if exist ".venv\Scripts\python.exe" for /f "delims=" %%P in ('.venv\Scripts\python.exe -c "import sys;print(sys._base_executable)" 2^>nul') do set "RUNTIME_PYTHON=%%P"
if defined RUNTIME_PYTHON goto :validate_python
for /f "delims=" %%P in ('py -3.12 -c "import sys;print(sys.executable)" 2^>nul') do set "RUNTIME_PYTHON=%%P"
if defined RUNTIME_PYTHON goto :validate_python
for /f "delims=" %%P in ('python -c "import sys;print(sys.executable)" 2^>nul') do set "RUNTIME_PYTHON=%%P"

:validate_python
if not defined RUNTIME_PYTHON goto :python_missing
"%RUNTIME_PYTHON%" -c "import sys,struct; raise SystemExit(0 if sys.version_info[:2] == (3,12) and struct.calcsize('P') == 8 else 1)" >nul 2>nul
if errorlevel 1 goto :python_missing

if exist "wheelhouse\*.whl" (
    "%RUNTIME_PYTHON%" "scripts\setup_python_runtime.py" --wheelhouse "wheelhouse"
) else (
    "%RUNTIME_PYTHON%" "scripts\setup_python_runtime.py"
)
if errorlevel 1 goto :failed

echo.
echo [완료] 이제 run-officeflow-python.cmd를 더블클릭하면 됩니다.
echo 실제 데이터 위치는 %%LOCALAPPDATA%%\OfficeFlow 입니다.
echo.
pause
exit /b 0

:python_missing
echo [오류] Python 3.12 64비트를 찾지 못했습니다.
echo 공식 Python 3.12 64비트를 설치한 뒤 다시 실행하세요.
goto :end_error

:failed
echo [오류] 실행 환경 준비 중 문제가 발생했습니다. 위의 안내를 확인하세요.
echo 이미 사용 중이었다면 OfficeFlow를 완전히 종료했는지 확인하세요.

:end_error
echo.
pause
exit /b 1
