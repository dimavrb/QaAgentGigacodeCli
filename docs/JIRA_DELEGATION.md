# Короткий маршрут Jira для оркестратора

Запрос на оформление дефекта автоматически передавай именованному
`qa-jira-defect-creator` с отдельным контекстом. Исходный текст сохрани в файле;
передай абсолютные project_root/package_root, пути, task/request и известную цель.
Полный workflow, refs, профиль, MCP-схемы и поисковые ответы читает субагент.
Не открывай их в основной сессии для выполнения работы за исполнителя.
Если делегирование недоступно, сообщи блокер. Подозрение на дефект проходит
прежнее расследование; публикация требует принятого state-backed defect_confirmed.

## Подготовка и вопросы

Получить короткую маршрутную квитанцию:

```text
python3 <package_root>/scripts/jira_delegation.py route --source <input.md> --task-id <ID> --request-id <prepare-id>
```

Создай обычное назначение реестра для указанной роли с `jira_phase=prepare`,
источниками, критериями и новым result_path. Jira scope на этой фазе не выдаётся;
managed gateway может содержать только read tools. Запусти субагента штатным
именованным механизмом/managed runner, передав полное подготовленное назначение
из файла. Полный текст skill в handoff сам не переписывай: сборщик добавляет его.
В managed/bare сборщик также передаёт точную карту хешей в jira_skill_files.
Интерактивно создай её через `jira_delegation.py snapshot --output <new.json>`
и передай файл в inputs; stdout содержит только путь/hash.

Вместо чтения большого result.json получи квитанцию:

```text
python3 <package_root>/scripts/jira_delegation.py relay --result <prepare-result.json> --questions-output <new-questions.json>
```

При needs_input зарегистрируй возвращённый questions_path, покажи форму по
QUESTIONS_UI.md, проверь и apply-answers. Вопросы, варианты и ответы не изменяй.
Отправь новое prepare-назначение с прежним результатом как context-зависимостью
и questionnaire_ids применённых ответов. Субагент продолжит сохранённую работу.
Каждый пакет/результат имеет новый путь; не обнуляй журнал и не запускай write.
Blocked-подготовку можно принять как контекст, но не как готовность публикации.

## Подтверждение и публикация

При awaiting_confirmation сформируй отдельную форму:

```text
python3 <package_root>/scripts/jira_delegation.py relay --result <prepare-result.json> --confirmation-output <new-confirmation.json>
```

Покажи именно этот пакет через QUESTIONS_UI: в нём полный читаемый дефект,
критичность/исполнитель, цель, точный вызов и SHA-256 черновика. По умолчанию
ничего не подтверждено. «Изменить», «Отмена», deferred и молчание не разрешают
публикацию. Правка требует нового prepare и нового подтверждения. Не заменяй
подтверждение собственным JSON/флагом; сохраняй реальный ответ пользователя.
Дополнительный текст ответа или общий комментарий требуют уточнения до записи:
выбранное «подтверждаю» не перекрывает оговорку пользователя.

После проверки/apply-answers и содержательного принятия prepare собери
независимый scope инструментом, не загружая схемы/аргументы в свою историю:

```text
python3 <package_root>/scripts/jira_delegation.py publish-scope --result <prepare-result.json> --state <task.json> --template <scope-template.json> --output <new-jira-assignment.json>
```

Шаблон координатора содержит фиксированную цель, принятый investigation ID/hash,
created_at и привязку gateway/policy/step/key pointer по JIRA_PUBLICATION.md.
Утилита сверяет цель и подтверждение, дополняет scope аргументами из черновика,
expected_fields и снимком навыка. Запись в Jira она не выполняет и разрешений
не выдаёт: обычная регистрация назначения проверяет расследование и gateway.

Отдельное назначение публикации: `jira_phase=publish`, `jira_assignment`,
`jira_prepare_request_id`, prepare в depends_on с dependency_modes=context,
принятое расследование как ready-зависимость и questionnaire_ids подтверждения.
Опубликовать может только Jira-субагент. Сохраняются поиск/чтение дублей,
один create/одна попытка и readback; unknown требует reconciliation.

Оркестратору достаточно квитанций, открытых вопросов, ссылок на показанные
артефакты и относящихся доказательств принятия. Итог пользователю — ссылка на
созданную задачу/дубль либо точный блокер. Проверки доказательств не отменяются
экономией контекста; независимый reviewer получает полный нужный материал.
