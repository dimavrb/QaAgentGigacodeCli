# Native extension GIGACODE

Основная установка QA-пакета 2.3.33 — [INSTALL.md](INSTALL.md).
Расширение содержит 14 ролей, 7 skills, пять команд (/qa, /qa:init, /qa:doctor,
/qa:tasks, /qa:resume), Python-утилиты и общие контракты без QA MCP-сервера.

## Native discovery

Манифест gigacode-extension.json указывает корневые agents/, skills/, commands/.
В контекст клиента выбран GIGACODE_EXTENSION.md, а не AGENTS.md с правилами
разработки самого репозитория. .gigacode/agents, skills и commands остаются
каноническими исходниками; после их правки регенерируйте exports:

```bash
python3 scripts/extension_resources.py --apply
python3 scripts/extension_resources.py
```

Сборка, package_info и preflight отклоняют различия, включая вложенные Python
и references. С 2.3.29 проверяется также helper qa-check-quality/scripts/qa_runtime.py.
Он определяет package_root от фактического base directory skill, работает с cwd
приложения и позволяет вызвать info/init/doctor без угадывания глобального пути.

Установка extension и доступ инструментов к его каталогу — разные проверки.
Пользовательская минимальная проба работает с --include-directories. Для полного
пакета явно подключайте только фактический каталог установленной копии; сохранение
настройки между сессиями и полная живая совместимость пока не подтверждены.

## Конфликты проектного профиля

В native-проекте роли и skills должны появиться из активного extension.
Не исправляйте discovery копированием в .gigacode приложения. Doctor сообщает
об одинаковых и изменённых проектных QA-копиях, которые могут перекрыть extension.
Сохраните адаптации и разберите их явно; настройки приложения и чужие ресурсы
не удаляются. /agents manage, /skills и /memory проверяют фактический источник
ресурсов, в том числе пользовательские overrides, которые локальный doctor не видит.

## Ручная переустановка если update требует uninstall

Сначала получите и проверьте новый выпуск, сохраните прежний пакет/настройки,
закройте все GIGACODE-сессии и завершите активные назначения. Затем попробуйте
`gigacode extensions update qa-agent`. В ранее проверенной пользовательской
сборке CLI требовал uninstall; не считайте это исправленным без новой проверки.

При таком ответе выполните штатные uninstall/install вручную по UPDATE.md,
сверьте новый путь установленной копии и вновь подключите его через
--include-directories. Не правьте внутренний registry. При ошибке install
восстановите прежний проверенный источник и установку штатным менеджером.
Контекст приложения, задачи, секреты и evidence заранее хранятся вне extension.

## Область и версии

Не переносите флаги Qwen в GIGACODE без проверки help целевой сборки. Включение
extension для workspace не обещает отдельную копию/версию пакета на каждый проект.
Обновление общего extension может затронуть все использующие его проекты.
Для воспроизводимого продолжения frozen-задачи сохраняйте её прежний выпуск
или согласуйте новый план; hashes старых назначений не пересчитывайте.

Источники: [GIGACODE agents](https://gitverse.ru/docs/ai/ai-assistant-gigacode/gigacode-cli/subagents),
[GIGACODE skills](https://gitverse.ru/docs/ai/ai-assistant-gigacode/gigacode-cli/skills).
Минимальная диагностическая проба — [native-extension-probe](../examples/native-extension-probe/README.md).
