---
name: native-python-probe
description: Диагностическая проверка запуска Python из native extension по абсолютному пути, импорта соседнего модуля и записи квитанции в проект. Применяй только для явной пробы установки.
---

# Внешний Python с cwd проекта

1. Получи абсолютный project_root и новый run_id из задания. Для run_id допустимы
   1–64 символа: первая буква/цифра, затем буквы/цифры/точка/дефис/подчёркивание.
2. Разреши `scripts/probe.py` относительно фактического base directory этого
   skill, переданного клиентом. Если base directory не передан, используй
   подтверждённый путь SKILL.md из каталога клиента. Не угадывай HOME/registry
   и не считай `${extensionPath}` или `${CLAUDE_PLUGIN_ROOT}` shell-переменными.
   Если путь подтвердить невозможно, верни blocked.
3. Проверь, что расширение находится вне project_root. Оставь cwd равным
   project_root и выполни через run_shell_command следующую команду, подставив
   подтверждённые абсолютные пути и run_id (кавычки обязательны для путей):

   ```text
   python3 -B "/ABS/EXTENSION/skills/native-python-probe/scripts/probe.py" --project-root "/ABS/PROJECT" --run-id "native-check-001"
   ```

   `directory` shell-tool, если поддерживается, должен быть project_root.
   Команда импортирует соседний probe_support.py и создаёт только
   `.qa-native-probe/<run_id>.json` в проекте. Новый run_id требуется для каждого
   запуска; существующая квитанция не перезаписывается. Скрипт не устанавливает
   зависимости и не вызывает модель, Git, сеть или внешние системы.
4. При ненулевом exit code покажи stderr/причину и останови этот маршрут.
   Не создавай квитанцию вручную, не копируй скрипт и не расширяй permissions.
5. После exit code 0 прочитай result_path из stdout, затем перечитай сам JSON
   через read_file. Сверь run_id, status=python_completed, cwd=project_root,
   script/helper.path вне проекта, helper.challenge_sha256 и sha256 исходников.
   Верни result_path и наблюдаемые значения. Если readback недоступен, обозначь
   его blocked независимо от успешного Python.

Эта квитанция не удостоверяет native discovery, вызов роли, вызов skill или
версию GIGACODE. Эти факты подтверждаются каталогами и историей реальной сессии.
Запуск той же команды из обычного терминала — локальная проверка Python,
не приёмка native extension.
