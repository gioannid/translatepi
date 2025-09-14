@echo off
if "%1"=="" (
    echo Usage: client.bat ^<subtitles^|html^|epub^> ^<search_directory^> [^<search_directory^>...] [upload=^<upload_directory^>] [^<server_url^>] [testing]
    exit /b 1
)
cd ..\src\client
streamlit run translate_client.py %*