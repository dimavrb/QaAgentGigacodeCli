# QA Agent — GIGACODE CLI · 2.3.31

Переносимый QA-пакет: координатор, 14 специализированных ролей, 7 skills,
проверяемые контракты результатов и Python-инструменты. Основной профиль —
**GIGACODE CLI от GitVerse**. Общая QA-логика отделена от среды исполнения;
для другого CLI нужны совместимый адаптер и его собственный профиль ролей.

Для отдельной проверки native-доставки на GIGACODE подготовлен
[минимальный extension qa-native-probe](examples/native-extension-probe/README.md):
одна роль, один skill, запуск внешнего Python и квитанция в проекте.
Живую загрузку CLI проверяют на целевой машине; основной способ установки ниже.

[Оформление Jira](docs/JIRA_DELEGATION.md) передаётся отдельному исполнителю:
полный навык остаётся у него, оркестратор передаёт вопросы и подтверждение
конкретного черновика. Подготовка выполняется только чтением.

## Быстрый старт

Основной способ — [native extension GIGACODE](docs/INSTALL.md). Получите проверенный
версию из Git-репозитория в стабильный каталог вне приложений и установите
полный пакет из clone:

```bash
git clone https://github.com/dimavrb/QaAgentGigacodeCli.git "/ABS/qa-agent-source"
gigacode extensions install "/ABS/qa-agent-source"
```

Определите фактический каталог **установленной копии**, затем из корня приложения:

```bash
gigacode --include-directories "/ABS/INSTALLED/qa-agent"
```

В новой сессии выполните /qa:init и /qa:doctor, проверьте /extensions,
/agents manage (Extension Agents), /skills, /help и /memory, затем `/qa <цель>`.
Init только настраивает контекст/локальную привязку; она не скачивает пакет
и не копирует роли/skills в проект. QA MCP-сервер не требуется.
Нужны Python 3.10+, стандартная библиотека, GIGACODE и macOS/Linux или WSL.

Пути восстанавливаются от base directory установленного qa-check-quality через
его scripts/qa_runtime.py info. Скрипты запускаются из extension по абсолютным
путям с cwd приложения. Задачи, APP_CONTEXT и результаты остаются в проекте.
Пользовательская минимальная проба требует --include-directories; сохранение
подключения между запусками и полная живая приёмка QA-пакета ещё не подтверждены.

Обновление — `git -C "/ABS/qa-agent-source" pull --ff-only`, затем
штатный `gigacode extensions update qa-agent` между сессиями,
при требовании uninstall — явная переустановка из проверенного выпуска.
[UPDATE.md](docs/UPDATE.md) описывает резервную копию, проверку пути и откат.
qa-start/qa_install.py остаются для [совместимых проектных установок](docs/PROJECT_INSTALLATION.md).
Переход существующего проекта требует отдельного разбора локальных копий по
[UPGRADE_2.3.31.md](docs/UPGRADE_2.3.31.md), без автоматического удаления истории.

Начните с задачи по требованиям, без внешних систем. Для реальных проверок
укажите стенд, сборку, данные, разрешённые действия и источники ожиданий.
Модель, авторизация, Jira/sbermock и другие MCP-подключения настраиваются отдельно
в вашей установке; секреты в Git не добавляются. Автоматического опроса Jira нет.

Для оформления дефектов включён универсальный
[jira-defect-creator](.gigacode/skills/jira-defect-creator/SKILL.md): поиск дублей,
обязательный выбор критичности и исполнителя, понятные шаги воспроизведения,
сводный чек-лист и проверка сохранённой задачи. При первом использовании
настройте профиль целевого проекта; идентификаторы и опции из других проектов
не переносятся. Профиль, черновики и журналы храните вне поставки.

Для запросов в PostgreSQL включён [postgres-query](.gigacode/skills/postgres-query/SKILL.md).
При первом вызове он настраивает libpq service, изучает таблицы, ключи и индексы,
сохраняет приватную карту БД вне поставки. Повторные вызовы используют эту карту.
Нужен `psql`: обычные SELECT выполняются без подтверждения в READ ONLY;
любые изменения требуют подтверждения точного SQL и целевой БД.
Пароли хранятся отдельно, в passfile или внешней авторизации.

Для REST/Kafka-заглушек включён [sbermock-stubs](.gigacode/skills/sbermock-stubs/SKILL.md).
Он настраивает и сохраняет профиль проекта, изучает реальные MCP-схемы sbermock,
формирует правила по контракту и перечитывает созданные конфигурации. По умолчанию
Kafka-сообщения не публикуются; поведенческие пробы задаются режимом `verify`.
Навык также используется qa-stub-builder; общие форматы и критерии — в docs/STUBS.md.
Настройки и артефакты хранятся вне поставки. QA-назначения сохраняют свои гейты.

## Как устроен пакет

| Компонент | Назначение |
| --- | --- |
| `docs/COORDINATOR.md` | Общие правила QA-координатора |
| `GIGACODE.md` | Короткая точка входа GIGACODE с импортом координатора |
| `AGENTS.md` | Общие правила работы с репозиторием |
| `agents/`, `skills/`, `commands/` | Корневые ресурсы для native discovery расширения: 14 ролей, 7 навыков и 5 команд |
| `.gigacode/agents/` | 14 ролей: анализ, план, импакт-анализ, стенд, данные, заглушки, тестирование, расследование, Jira, автотесты, три направления ревью и отчёт |
| `.gigacode/skills/` | Кейсы, браузер, качество проверок, Jira, PostgreSQL, единый sbermock REST/Kafka и подготовка данных |
| `.gigacode/commands/qa.md` | Команда `/qa` |
| `.gigacode/settings.json` | Переносимый Playwright MCP-профиль без credentials |
| `qa-runtime.json` | Исполнитель по умолчанию и контракт headless-запуска |
| `gigacode-extension.json`, `GIGACODE_EXTENSION.md` | Манифест и контекст расширения |
| `scripts/qa_install.py`, `scripts/qa_project.py` | Проектная установка/обновление, переносимые метаданные, контекст и диагностика |
| `scripts/qa_tasks.py`, `docs/TASK_STORAGE.md` | Список/чтение задач, единые пути и восстановление по реестру |
| `qa_agent/reflection.py`, `docs/SELF_REFLECTION.md` | Снимки доказательств и ретроспектива по явному вызову; гипотезы требуют проверки |
| `qa_agent/experiments.py`, `qa_agent/lessons.py` | Проверка гипотез по benchmark evidence и библиотека условных уроков; [процедура](docs/SELF_IMPROVEMENT.md) |
| `scripts/qa_release.py`, `scripts/qa_recover.py`, `docs/UPDATE_SAFETY.md` | Проверка выпуска и независимый rollback вне checkout |
| `scripts/`, `tests/`, `examples/` | Валидаторы, управляемое исполнение, измерения и учебные сценарии |

Для расширения GIGACODE читает каталоги `agents/`, `skills/`, `commands/` в корне
пакета. `.gigacode/…` сохранены как исходники для проектного режима и совместимости
обновлений. После правки этих исходников выполните
`python3 scripts/extension_resources.py --apply`; сборка и preflight отклоняют
отсутствующие или отличающиеся корневые копии. Подробности — [EXTENSIONS.md](docs/EXTENSIONS.md).

Координатор выбирает нужные этапы, регистрирует назначения и проверяет первичные
доказательства. Самопроверка автора и независимое ревью предшествуют приёмке
критериев всей задачи. Подтверждённый дефект продукта может быть корректным итогом
QA-работы. Неизвестное и обязательные блокеры не превращаются в успешный результат.

## Проверки и headless-запуск

Начата реализация [промышленного плана](docs/QA_AGENT_PRODUCTION_PLAN.md).
Экспериментальный [общий API](docs/COMMAND_API.md) доступен через `scripts/qa.py`:
локальные операции задач и подготовка передачи с долговечными квитанциями.
Штатные команды пока используют прежний путь. Протокол живого P0 на машине
GIGACODE — [RUNTIME_ADMISSION.md](docs/RUNTIME_ADMISSION.md); новый API ещё не
получил промышленного допуска.

Дополнительный маршрут — [ретест дефекта после исправления](docs/DEFECT_RETEST.md):
подтверждённый target, исходные условия, повторные проверки, локальный регресс и
независимое ревью. Общий API проверяет frozen scope и вывод; Jira не меняется автоматически.

```bash
python3 -m unittest discover -s tests -v
python3 scripts/agent_runtime.py --mode automation
python3 scripts/agent_runtime.py --mode gateway
```

`agent_runtime.py` проверяет CLI без обращения к модели. Headless-режимы требуют
определённых флагов; несовместимый CLI останавливается до задания. Поддержка формата
проектных файлов GIGACODE не означает поддержку всех флагов вашей версией CLI.
Для реального допуска нужно проверить ограничения инструментов на своей сборке.

```bash
python3 scripts/run_test_automation.py \
  --repo /absolute/path/to/autotests \
  --task-file /absolute/path/to/task.md \
  --output /absolute/path/to/result.json
```

Исполнитель выбирается через `qa-runtime.json`, `--cli` и `--runtime-config`.
Задачу, состояние и доказательства храните вне заменяемых файлов пакета.
Для автотестов используйте отдельную рабочую копию целевого репозитория.
Правила кода, утилит, конкатенации и проверок — [AUTOTEST_QUALITY.md](docs/AUTOTEST_QUALITY.md),
примеры — [CODE_STYLE.md](examples/autotest-quality/CODE_STYLE.md).

## Документация

- [Установка](docs/INSTALL.md), [перенос в приложение](docs/IMPORT_INTO_APP.md), [обновление](docs/SETUP_AND_UPDATE.md).
- [Распространение как extension](docs/EXTENSIONS.md), [пути и состояние](docs/EXTENSION_RUNTIME.md).
- [Автообновление при запуске QA-сессии](docs/AUTO_UPDATE.md).
- [Среды исполнения и переносимость](docs/RUNTIMES.md), [миграция на GIGACODE](docs/UPGRADE_2.1.2.md).
- [Маршруты](docs/WORKFLOWS.md), [контракт](docs/CONTRACT.md), [приёмка](docs/TASK_ACCEPTANCE.md).
- [Управляемое исполнение](docs/MANAGED_EXECUTION.md), [MCP-шлюз](docs/ACTION_GATEWAY.md), [сборка контекста](docs/CONTEXT_ASSEMBLY.md).
- [Контекст координатора](docs/GIGACODE_OPTIMIZATION.md): выборочное чтение инструкций и handoff-файл вместо полного эха prepare.
- [Допуск и сдача QA-ролей](docs/COORDINATION_SAFETY.md): тяжёлый слот, snapshots, пути, доказательства, владелец и границы инструментов.
- [Качество и ревью](docs/CONTENT_REVIEW.md), [ревью выводов](docs/CONCLUSION_REVIEW.md), [ревью с исполнением](docs/REVIEW_EXECUTION.md).
- [Импакт-анализ](docs/IMPACT_ANALYSIS.md), [измерения](docs/QA_IMPROVEMENTS.md), [benchmark](examples/benchmark/README.md).
- [Тестовые данные](docs/TEST_DATA.md), [заглушки](docs/STUBS.md), [браузерный пул](docs/BROWSER_PROFILES.md), [HTML-вопросы](docs/QUESTIONS_UI.md).
- [Проверенная готовность данных](docs/DATA_READINESS.md): свойства, связи, видимость и передача доступного набора; [учебный протокол](examples/data-readiness/README.md).
- [Подтверждённая публикация Jira](docs/JIRA_PUBLICATION.md): принятый дефект, дубли, одна операция создания и чтение сохранённых полей; [синтетический пример](examples/jira-publication/README.md).
- [Ручные кейсы: JSON → вебхук GitVerse → Jenkins → ТестОпс](examples/testops-jenkins/README.md).
- [Отбор ручных сценариев](docs/TEST_CASE_SELECTION.md), [понятные шаги](docs/TEST_CASE_STYLE.md), [тестовая задача навыка](docs/TEST_CASE_PILOT.md).
- [Границы доказательства и контрольное чтение](docs/TEST_CASE_STYLE.md#наблюдение-и-предел-вывода): различающие данные, свежесть, корреляция и проверка отсутствия действий по применимому критерию.
- Кейсы «Шаг — Ожидаемый результат — Тест-дата»: [API](examples/test-cases/api/INDEX.md), [UI](examples/test-cases/ui/INDEX.md) и [Kafka](examples/test-cases/kafka/INDEX.md).
- [Передача примеров агентам и проверка каталога](docs/TEST_CASE_REVIEW.md): роли, замороженный контекст и независимое ревью.
- [HTML-план после итогового ревью](docs/TEST_PLAN_HTML.md): поиск кейсов и переходы к покрываемым требованиям.
- [Несколько авторов тест-кейсов](docs/TEST_PLAN_PARTITION.md): границы групп, отдельные контексты и проверка полного объединения.
- [Тесты пакета](tests/README.md), [регрессионные eval-задания](examples/benchmark/REGRESSION.md).
- [Подготовка тестовых данных через skill и субагента](docs/TEST_DATA_DELEGATION.md).
- [Поставка 2.3.31](docs/RELEASE_2.3.31.md), [история](CHANGELOG.md), [план развития](docs/ROADMAP_3.0.md).

## Сохранённые QA-задачи

Новый реестр создавайте локальным `scripts/qa_task_create.py --criteria <file>`.
Команда сохраняет существующую задачу при идентичном повторе; путь реестра стандартный.
Примеры — [TASK_STORAGE.md](docs/TASK_STORAGE.md).

`/qa:tasks` показывает незавершённые задания проекта, `/qa:resume QA-123`
восстанавливает выбранное по `.qa-agent-state/tasks/*/task.json`. Пустая `/qa`
предлагает выбрать задачу или задать новую цель. Локальный CLI читает состояние;
продолжение требует проверки владельца, доказательств и актуальных условий.
Планы и кейсы команды — в Git, локальные реестры и доказательства — вне поставки.
Единые пути и CLI fallback — [TASK_STORAGE.md](docs/TASK_STORAGE.md).

## Пределы проверки

Локальные тесты проверяют механику на фикстурах и собственных процессах. Качество
живого GIGACODE, продуктовые интеграции, экономия токенов и ускорение регресса
требуют отдельного пилота. Исторические архивы и протоколы не являются
подтверждением текущей интеграции. Профильные skills-кандидаты не включаются
по умолчанию в managed-контекст без измеренного основания.

## Лицензия

[MIT](LICENSE). Локальные настройки и рабочие артефакты исключены из публикации.
