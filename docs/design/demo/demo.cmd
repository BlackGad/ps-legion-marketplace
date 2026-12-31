@echo off
rem Restores the dependencies on the first run, then starts the demo.
where uv >nul 2>nul || (echo Install uv first: https://docs.astral.sh/uv/ & exit /b 1)
set PYTHONDONTWRITEBYTECODE=1
uv run --quiet --no-project --python 3.12 --with-requirements "%~dp0requirements.txt" python "%~dp0legion.py" %*
