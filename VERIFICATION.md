# Проверка сборки исходников

Среда выполнения: Linux, Python 3.13, uv, setuptools, pytest, NumPy.

Выполнено:
- Компиляция Python-файлов (compileall).
- Unit tests без отсутствующих библиотек: 12 passed, 2 skipped (модули DuckDB и Paramiko).
- Тест ленивого RPC на fake dataset: до явной команды Show/Download в JSON не появляются содержимое массивов и binary payload.
- NumPy NPY (shape/dtype, запрет object/pickle, raw dtype/shape), WAV, конфигурация/история.
- Сборка Python wheel и sdist через `uv build --offline --no-build-isolation` с уже доступным build backend.

Ограничения:
- PyPI недоступен из среды, поэтому PySide6, DuckDB, Paramiko, PyInstaller установить не удалось; полноценные SQL, SSH, GUI и frozen smoke tests не запускались. Добавлены соответствующие тесты в CI. Нет `uv.lock`, его нужно создать при доступном PyPI.
- Windows EXE и Inno Setup installer в Linux не собраны. Для них предусмотрен скрипт PowerShell и Windows runner GitHub Actions.
- Реальный SSH-сервер в этой среде не использовался. Выбрана архитектура server-side Python/DuckDB worker (требуется Python + DuckDB и SSH exec), а не staging Parquet по SFTP. Гарантия ленивости относится к передаче и выдаче payload, а не к физическому чтению сжатых страниц на сервере.
- В произвольном бинарном NPY без отдельной колонки shape форма до Show неизвестна. Отображение больших массивов ограничено превью.
