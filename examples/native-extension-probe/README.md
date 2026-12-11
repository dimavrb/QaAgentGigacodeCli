# Минимальный native extension GIGACODE

Отдельный `qa-native-probe` версии **0.1.0**: одна роль, один skill и два
Python-файла на стандартной библиотеке (Python 3.10+). Проверяет гипотезу:
native extension может запускать собственный Python вне проекта с cwd проекта.
Не требует основного qa-agent, /qa:init, проектной копии пакета или QA MCP.
Не меняет основной способ установки QA-пакета до живой проверки.

## Состав

```text
extension/
├── gigacode-extension.json
├── PROBE.md
├── agents/qa-native-probe-runner.md
└── skills/native-python-probe/
    ├── SKILL.md
    └── scripts/
        ├── probe.py
        └── probe_support.py
```

Ресурсы находятся в корневых agents/ и skills/: это проверяет native discovery,
не копирование в .gigacode приложения. В манифесте выбран только PROBE.md;
правила разработки репозитория не входят в контекст расширения.

## Установка на машине GIGACODE

1. Проверьте `gigacode --version`, `gigacode extensions --help` и
   `gigacode extensions install --help`. Сохраните версию CLI и режим sandbox.
   Не переносите флаги Qwen в GIGACODE без проверки его help.
2. Установите **только каталог extension**, используя его абсолютный путь:

   ```bash
   gigacode extensions install "/ABS/qa-agent/examples/native-extension-probe/extension"
   ```

   Если установка из каталога в вашей сборке недоступна, остановите этот этап
   и сохраните ошибку; ручное копирование ролей/skills не проверяет native install.
   Не устанавливайте весь репозиторий как qa-native-probe и не меняйте основной
   qa-agent. Согласие на установку обработает штатный менеджер расширений.
3. Создайте пустой проект **вне каталога расширения и исходного QA-репозитория**,
   например `/tmp/gigacode-native-project`. Запустите `gigacode` из него в новой
   сессии. Не используйте основной QA-проект с его guard-профилем для этой пробы.
   Для чистоты проверки используйте отдельную сессию/тестовый профиль с единственным
   активным extension qa-native-probe. Способ выбора расширений на уровне сессии
   проверьте в help вашей сборки; глобальную активацию основного агента сохраните.
4. В `/extensions` проверьте qa-native-probe 0.1.0; в `/agents manage` —
   qa-native-probe-runner именно в Extension Agents; в `/skills` —
   native-python-probe. Запишите фактическое имя skill, включая namespace,
   если клиент его добавил. Не создавайте недостающие ресурсы вручную.

## Доступ к внешнему каталогу

По сообщению пользователя с целевой машины проба работает при запуске GIGACODE
с `--include-directories`, а без него не работает. Точная версия, значение
аргумента, ошибка и история tools в репозиторий не передавались. Это наблюдение
пользователя, а не воспроизведённая здесь живая приёмка всех этапов.

Для повторной проверки подключите **фактический каталог установленного extension**
к workspace при старте (укажите подтверждённый путь вашей установки):

```bash
gigacode --include-directories "/ABS/INSTALLED/qa-native-probe"
```

Это рекомендуемый узкий каталог для проверки; точное рабочее значение аргумента
пользователя пока не зафиксировано. Не включайте весь HOME или общий каталог всех
расширений. Cwd остаётся проектом, скрипт — внутри внешнего extension; копировать
его в проект для этой пробы не требуется. Подключение расширения и включение его
каталога в workspace проверяются отдельно.

Альтернативный диагностический шаг для обычной сессии — штатная команда GIGACODE:

```text
/dir add /ABS/INSTALLED/qa-native-probe
```

После добавления повторите пробу с новым run_id. Успех именно этого способа и
сохранение каталога после перезапуска пока не подтверждены. В протоколе сравните
обычный запуск без добавленного каталога, запуск с флагом и отдельный запуск с
/dir add, сохраняя project_root и установку extension. Не называйте причиной
Python или sandbox, пока точный отказ не установлен.

В Qwen существует сохраняемая настройка `context.includeDirectories`; её перенос
в `.gigacode/settings.json` остаётся гипотезой, пока поддержка и сохранение не
проверены на GIGACODE. Extension не должен сам менять границы workspace.

## Живая проба

Отправьте в GIGACODE, подставив абсолютный путь проекта:

```text
Используй именно субагента qa-native-probe-runner из extension qa-native-probe.
Через его skill native-python-probe выполни диагностическую пробу.
project_root: /tmp/gigacode-native-project
run_id: native-check-001
Скрипт должен остаться в установленном extension вне проекта, cwd — project_root.
Вызови Python по абсолютному пути с -B. Не копируй скрипты в проект.
После запуска перечитай JSON-квитанцию и покажи наблюдаемые поля и ограничения.
Если роль, skill или tool недоступны, верни blocked с точной ошибкой.
```

Каждый повтор использует новый run_id: старые результаты не заменяются.
Скрипт создаёт только `<project_root>/.qa-native-probe/<run_id>.json`.
Для рабочего репозитория добавьте `/.qa-native-probe/` в локальные Git-исключения;
квитанции содержат абсолютные локальные пути, не включайте их в поставку.

Python-квитанция содержит run_id, UTC-время, cwd, project_root, extension_root,
абсолютный invoked_script, путь и версию Python, пути/SHA256 скрипта и helper,
а также `helper.challenge_sha256` = SHA256 UTF-8 строки `native-import:<run_id>`.
Значение вычисляет импортированный соседний модуль. Stdout содержит result_path
и SHA256 квитанции. Скрипт проверяет свой readback; отдельный read_file модели
проверяет доступ к новому результату через инструменты клиента.

## Что фиксировать при приёмке

| Этап | Нужное наблюдение |
| --- | --- |
| Native install | Версия CLI, команда install, qa-native-probe в /extensions |
| Workspace | Фактический подключённый каталог, --include-directories или /dir add; отдельно поведение без подключения |
| Роль | Extension Agents и фактический вызов qa-native-probe-runner в истории сессии |
| Skill | Каталог /skills и фактический skill tool call из этой роли |
| Python | Точная команда с абсолютным путём и exit code 0 |
| Импорт | Путь/SHA256 probe_support.py и challenge для текущего run_id |
| Запись и readback | Новый JSON в проекте, прочитанный через read_file; совпадают run_id и поля |

`status=python_completed` удостоверяет только Python-часть. Скрипт намеренно
не пишет утверждений о загрузке роли/skill, модели или версии CLI. Дополните
локальный протокол наблюдениями сессии; никакие учебные тесты их не заменяют.
Если координатор выполнил Python сам, этап роли остаётся непроверенным.

При ошибке разделяйте: discovery роли/skill, недоступный tool в роли, отсутствие
base directory, shell approval, доступ к внешнему файлу, наличие Python,
импорт, запись или readback. Сохраните точный текст, не отключайте sandbox
и не заменяйте поставляемый скрипт inline-кодом ради зелёного результата.

## Архив для переноса

Из корня QA-репозитория:

```bash
python3 examples/native-extension-probe/build_probe.py --output-dir dist/native-extension-probe
```

Получатся qa-native-probe-0.1.0.zip и .zip.sha256. Архив содержит только шесть
файлов extension с манифестом в корне. На целевой машине проверьте checksum,
распакуйте в отдельный каталог и установите этот каталог штатной командой выше.
Прямую установку ZIP используйте только если она заявлена в help вашей сборки.
Сборщик не заменяет существующий архив; для новой сборки задайте новую папку.

Удаление пробы: проверьте `gigacode extensions uninstall --help`, затем
`gigacode extensions uninstall qa-native-probe` и откройте новую сессию.
Локальные результаты в проекте сохраняются для диагностики.

## Локальная проверка без модели

```bash
python3 -m unittest discover -s tests -p 'test_native_extension_probe.py' -v
```

Тесты запускают точный скрипт из внешней копии с cwd временного проекта,
проверяют импорт/readback, сохранность extension и отказ при повторе,
неверном cwd/пути, пересечении каталогов и symlink результата. Они также
проверяют запуск из распакованного архива. Это не живая проверка GIGACODE.

Источники формата: [GIGACODE subagents](https://gitverse.ru/docs/ai/ai-assistant-gigacode/gigacode-cli/subagents),
[GIGACODE skills](https://gitverse.ru/docs/ai/ai-assistant-gigacode/gigacode-cli/skills),
[разрешение абсолютных путей в Qwen Skill tool](https://github.com/QwenLM/qwen-code/blob/main/packages/core/src/tools/skill.ts).
Последний источник объясняет гипотезу, но не подтверждает её для GIGACODE.
Дополнительные каталоги: [GIGACODE /dir add](https://gitverse.ru/docs/ai/ai-assistant-gigacode/gigacode-cli/commands),
[Qwen context.includeDirectories](https://qwenlm.github.io/qwen-code-docs/en/users/configuration/settings/).
