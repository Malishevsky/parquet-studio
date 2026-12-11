# Первичная проверка сборки исходников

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
- Реальный SSH-сервер на этапе первичной проверки не использовался. В текущей реализации файлы передаются по SFTP и обрабатываются локальным DuckDB.
- В произвольном бинарном NPY без отдельной колонки shape форма до Show неизвестна. Отображение больших массивов ограничено превью.
