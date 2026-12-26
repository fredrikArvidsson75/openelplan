@echo off
chcp 65001 >nul
cd /d "%~dp0"
if not exist "requirements.txt" goto ejuppackad

set "VPY=.venv\Scripts\python.exe"
"%VPY%" -c "" >nul 2>&1 && goto paket

set "PY="
echo Söker efter Python ...
call py -3 -c "import sys; sys.exit(sys.version_info < (3, 12))" >nul 2>&1 && set "PY=py -3"
if defined PY goto skapa
call python -c "import sys; sys.exit(sys.version_info < (3, 12))" >nul 2>&1 && set "PY=python"
if not defined PY goto ingenpython

:skapa
echo Första starten: förbereder programmet. Det tar en stund.
call %PY% -m venv --clear --system-site-packages .venv
if errorlevel 1 goto fel

:paket
"%VPY%" -c "import pymupdf" >nul 2>&1 && goto starta
echo Hämtar det programmet behöver (kräver internet) ...
"%VPY%" -m pip install -r requirements.txt
if errorlevel 1 goto fel

:starta
"%VPY%" -X utf8 hamta_libredwg.py
echo.
echo OpenElplan öppnas i webbläsaren. Låt det här fönstret vara öppet så länge du arbetar.
"%VPY%" -X utf8 "elplan\elplan.py" %*
pause
exit /b

:ejuppackad
echo Filerna saknas bredvid starta.bat. Packa upp ZIP-filen först: högerklicka på den och välj "Extrahera alla".
pause
exit /b 1

:ingenpython
echo OpenElplan behöver Python 3.12 eller nyare, och det hittades inte på datorn.
echo.
echo På https://www.python.org/downloads/windows/ finns "Python install manager". Hämta den,
echo dubbelklicka på filen och välj Install. Starta sedan starta.bat igen.
echo.
set "SVAR=N"
set /p "SVAR=Vill du öppna sidan nu? (J/N) "
if /i "%SVAR%"=="J" start "" "https://www.python.org/downloads/windows/"
pause
exit /b 1

:fel
echo.
echo Något gick fel, se raderna ovanför. Kontrollera internetanslutningen och starta starta.bat igen.
pause
exit /b 1
