---
description: Настроить контекст приложения для установленного QA extension без скачивания пакета
---

Пользователь настраивает текущий проект. Установка extension уже выполнена
штатным менеджером GIGACODE; эта команда не устанавливает и не обновляет пакет.
Определи абсолютный project_root и оставь cwd равным project_root.

Получи фактический base directory qa-check-quality из каталога skills клиента
(возможен namespace qa-agent) или подтверждённого пути его SKILL.md. Выполни
`python3 -B "<skill_base>/scripts/qa_runtime.py" info` и возьми package_root
и версию из ответа. Не угадывай registry, не используй .qa-agent/package для native.
При отсутствии пути/tool/доступа покажи blocked и порядок из docs/INSTALL.md.
Для доступа к внешнему пакету пользователь запускает GIGACODE с
`--include-directories "<package_root>"`; не меняй workspace/permissions сам.

Выполни последовательно, подставляя подтверждённые абсолютные пути:

```text
python3 -B "<package_root>/scripts/qa_project.py" init --project-root "<project_root>"
python3 -B "<package_root>/scripts/qa_project.py" doctor --project-root "<project_root>"
```

Init создаёт только недостающий APP_CONTEXT, локальную привязку пути/версии и
правила игнорирования состояния. Настройки GIGACODE, профиль extension и файлы
приложения сохраняются. При наличии проектного install.json с другой установкой
остановись: нужен явный выбор режима по docs/UPGRADE_2.3.32.md, без переустановки.
При смене пути rebind требует показанного прежнего binding/digest; не обходи проверку.
Контекст продукта и старые frozen-планы не переписывай ради новой версии.

Покажи версию, changed_files и failed-проверки. Конфликтующие локальные QA-ресурсы
требуют рассмотрения, не копируй роли/skills из extension для исправления.
Проверь /extensions, /agents manage (Extension Agents), /skills, /help и /memory
в новой сессии. Локальный doctor не доказывает live-загрузку и внешние интеграции.
Не запускай продуктовую QA-работу без задания. Обычный запуск — gigacode с
подключённым каталогом extension; qa-start и bootstrap для native не нужны.
