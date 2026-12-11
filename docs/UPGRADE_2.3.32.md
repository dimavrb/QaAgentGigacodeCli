# Обновление до 2.3.32

Обновите native-установку по [UPDATE.md](UPDATE.md), начните новую сессию и
выполните /qa:doctor. Для проектной копии используйте
[PROJECT_INSTALLATION.md](PROJECT_INSTALLATION.md), сохраняя локальные адаптации.
Ожидаются 14 ролей и 7 skills; qa-browser-repro содержит references/project-profile.md,
в scripts присутствует browser_project_profile.py.

При первом вызове qa-browser-repro проведёт опрос недостающих параметров стенда,
URL, ролей и расположения учётных данных. Сохранение JSON выполняется вне пакета
в $XDG_STATE_HOME/qa-agent/browser либо ~/.local/state/qa-agent/browser.
Сообщайте только ссылку/путь к источнику или выбирайте ручной вход, без секретов.
Подробнее — [профиль](../skills/qa-browser-repro/references/project-profile.md).

Существующий браузерный пул, серверы, persistent-профили и их cookies не меняются.
Настройки стенда не мигрируют storage и не выдают lease; неизвестный пул передаётся
координатору. При нескольких окружениях выбирается цель текущего запроса.
Пересоберите новые managed UI-планы, чтобы reference попал в frozen-контекст.
Старые планы, доказательства, результаты и хеши сохраняются без изменения.
