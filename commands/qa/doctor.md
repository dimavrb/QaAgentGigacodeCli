---
description: Проверить подключение QA extension и состояние проекта без изменения файлов
---

Определи абсолютный project_root и package_root активного qa-agent по
GIGACODE_EXTENSION.md: фактический base directory qa-check-quality →
`python3 -B "<skill_base>/scripts/qa_runtime.py" info`. Не угадывай путь установки.
Сохрани cwd проекта и выполни
`python3 -B "<package_root>/scripts/qa_project.py" doctor --project-root "<project_root>"`.
Код 1 означает needs_attention, код 2 — ошибку. Не исправляй файлы автоматически.

Покажи версию, installation_mode, launch_argv и failed-проверки. Отсутствующая или
устаревшая локальная привязка требует /qa:init; другой путь требует reviewed rebind.
Локальные QA-роли, skills и команды могут перекрывать native extension: сохрани
конфликты для явного разбора. Не удаляй их и не синхронизируй копии автоматически.
Для совместимой проектной установки проверь install.json/pending по
PROJECT_INSTALLATION.md; не переключай её на внешний пакет неявно.

Отдельно проверь /extensions, /agents manage, /skills, /help и /memory.
workspace_access_verified=false и live_extension_verified=false честно указывают,
что локальный Python не доказывает загрузку клиента или доступ всех его tools.
При отказе внешнего пути покажи пользователю команду запуска с
--include-directories фактического package_root. Не расширяй доступ сам.
Не запускай продуктовые проверки этой диагностической командой.
