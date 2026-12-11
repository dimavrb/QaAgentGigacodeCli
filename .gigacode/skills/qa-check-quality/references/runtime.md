## Путь установленного runtime

Фактический base directory этого skill задаёт клиент. Для определения package_root
и начальной настройки из cwd приложения используй абсолютный путь
`<skill_base>/scripts/qa_runtime.py`: команды info, init и doctor совпадают с
qa_project.py. Вызывай `python3 -B`, не копируй скрипт в проект. Если role/guard
запрещает Python, передай путь координатору. Не угадывай глобальный registry;
недоступный каталог требует подключения пользователем через --include-directories.
