@echo off
setlocal
cd /d "%~dp0"
if not defined CMAKE_GENERATOR set "CMAKE_GENERATOR=Visual Studio 18 2026"
if not exist build mkdir build
if not exist build\venv\Scripts\python.exe (
  python -m venv build\venv || goto fail
)
build\venv\Scripts\python.exe -m pip install -r player\requirements.txt || goto fail
cmake -S . -B build\msvc -A x64 -DBUILD_SHARED_LIBS=OFF || goto fail
cmake --build build\msvc --config Release || goto fail
cmake -S . -B build\dll -A x64 -DBUILD_SHARED_LIBS=ON || goto fail
cmake --build build\dll --config Release --target l2hc_native || goto fail
set "REV=9033e086dead171a1fa32ca688ec87823e36be7c"
if not exist build\bluecaster\.git (
  git init build\bluecaster || goto fail
  git -C build\bluecaster fetch --depth 1 https://github.com/SeiyaFunaokaJP/BlueCaster.git %REV% || goto fail
  git -C build\bluecaster checkout --detach FETCH_HEAD || goto fail
)
for /f %%i in ('git -C build\bluecaster rev-parse HEAD') do set "FOUND=%%i"
if not "%FOUND%"=="%REV%" goto fail
pushd build\bluecaster
cargo +stable build --locked --release -p bluecaster-driver
if errorlevel 1 (popd & goto fail)
popd
ctest --test-dir build\msvc -C Release --output-on-failure || goto fail
build\venv\Scripts\python.exe tests\test_player.py || goto fail
echo Ready. Start L2HC.cmd to play.
exit /b 0
:fail
echo Setup failed. See README.md for prerequisites.
exit /b 1
