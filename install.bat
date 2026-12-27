@echo off
setlocal

echo.
echo  RAWMASTER -- Smash Daddy Audio Tools
echo  Strip it back. Own the stems.
echo.
echo Installing RAWMASTER...
echo.

rem Find a Python that the audio libraries support (3.10 to 3.13)
set "PY="
for %%V in (3.11 3.12 3.13 3.10) do (
    if not defined PY (
        py -%%V -c "import sys" >nul 2>&1 && set "PY=py -%%V"
    )
)
if not defined PY (
    python -c "import sys; sys.exit(not (3,10) <= sys.version_info[:2] <= (3,13))" >nul 2>&1 && set "PY=python"
)
if not defined PY (
    echo ERROR: RAWMASTER needs Python 3.10 to 3.13.
    echo        Install Python 3.11 from https://www.python.org/downloads/ and run this again.
    pause
    exit /b 1
)
%PY% --version

echo.
echo Installing Python dependencies (this may take a few minutes)...
%PY% -m venv --clear "%~dp0.venv" || goto :failed
set "VPY=%~dp0.venv\Scripts\python.exe"
"%VPY%" -m pip install --upgrade pip || goto :failed
"%VPY%" -m pip install --prefer-binary -r "%~dp0requirements.txt" || goto :failed
rem basic-pitch (MIDI) goes in without its dependencies, which would pull in TensorFlow
"%VPY%" -m pip install basic-pitch --no-deps || goto :failed
"%VPY%" -m pip install --prefer-binary mir-eval pretty-midi resampy onnxruntime || goto :failed

echo.
echo Dependencies installed.
echo.
echo To run RAWMASTER:
echo   "%VPY%" "%~dp0rawmaster.py" track.mp3 --stems --midi
echo.
echo First run will download the AI models. One time only.
echo.
pause
exit /b 0

:failed
echo.
echo ERROR: the install failed. Check the error above.
pause
exit /b 1
