# QA-агент в GIGACODE

Общие инструкции координатора: @docs/COORDINATOR.md

Роли, skills и команда `/qa` находятся в `.gigacode/`. Настройки модели,
авторизацию и личные MCP-соединения задавай в своей установке GIGACODE.

При разработке самого QA-пакета соблюдай `AGENTS.md`, включая обязательное
повышение версии при коммите изменений поставки.

## Контур автотестов UI: аренда Playwright MCP

Перед первым действием с браузером получай аренду через
`manage_browser_pool.py`; используй только сервер из ответа. Конфиг ресурсов —
`<project>/.qa-agent-state/browser-pool.json`, отдельное состояние —
`<project>/.qa-agent-state/browser-pool-state.json`. Все вызывающие эти ресурсы,
включая другие рабочие копии, обязаны использовать **один общий абсолютный
--pool**. Существующее состояние не перезаписывай и не копируй на задачу.

Путь пакета и его версию проверяй до запуска: для проектной установки скрипт
находится в `<project>/.qa-agent/package/scripts/`, для установленного расширения —
в `$HOME/.gigacode/extensions/qa-agent/scripts/`. Не подменяй отсутствующую
установку догадкой о пути. В примере `PROJECT_ROOT` и `PACKAGE_ROOT` — проверенные
абсолютные корни проекта и пакета; остальные переменные — реальные ID назначения,
владельца и значения из ответов реестра.

```bash
POOL="$PROJECT_ROOT/.qa-agent-state/browser-pool-state.json"
CONFIG="$PROJECT_ROOT/.qa-agent-state/browser-pool.json"
MANAGER="$PACKAGE_ROOT/scripts/manage_browser_pool.py"
python3 "$MANAGER" --pool "$POOL" init --config "$CONFIG"
python3 "$MANAGER" --pool "$POOL" status
```

Конфиг имеет `schema_version: 1` и непустой `resources`: для каждого фактически
используемого MCP-сервера указывай `server` и `mode: isolated|persistent`.
Для persistent обязателен фактический абсолютный `user_data_dir`; один каталог
не может принадлежать двум серверам. Режим определяй по аргументам MCP и
подключённому `--config`, а не по имени сервера или отсутствию CLI-флага.
Пул не управляет внешними/общими браузерами и сам не блокирует вызовы MCP.

После `init` ресурс **quarantined**, а не free. Первичное принятие:
`begin-recovery` с доказательством остановки прежнего владельца и остальных
клиентов, затем фактическое освобождение выделенного контекста/сервера через MCP
и `finish-close` с новым доказательством. Формат и команды —
[docs/BROWSER_PROFILES.md](docs/BROWSER_PROFILES.md). Без подтверждения остановки
карантин не снимай. После принятия:

```bash
python3 "$MANAGER" --pool "$POOL" acquire --server "$SERVER" \
  --task-id "$TASK_ID" --request-id "$REQUEST_ID" \
  --owner-task-id "$OWNER_TASK_ID" --ttl 300
# LEASE_ID берётся из ответа acquire; TTL допускается в диапазоне 30..3600.
python3 "$MANAGER" --pool "$POOL" heartbeat \
  --server "$SERVER" --lease-id "$LEASE_ID"
```

Продлевай heartbeat при длинных шагах и после ожидания до новых UI-действий.
Когда браузер больше не нужен, освобождай его до отчёта или ожидания, в том числе
при ошибке/отмене: сначала `begin-close`, затем MCP-close всего выделенного
контекста/сервера, сохранение фактического результата и `finish-close`:

```bash
python3 "$MANAGER" --pool "$POOL" begin-close \
  --server "$SERVER" --lease-id "$LEASE_ID"
# Теперь MCP-close; CLOSE_ID и начало фазы берутся из ответа begin-close.
python3 "$MANAGER" --pool "$POOL" finish-close \
  --server "$SERVER" --lease-id "$LEASE_ID" --evidence "$CLOSE_EVIDENCE"
python3 "$MANAGER" --pool "$POOL" status
```

Доказательство содержит `server`, текущие `lease_id`/`close_id`, `scope` равный
`context` или `server`, `success: true`, `profile_released: true`, непустые
`method` и объект `result` без ошибки MCP, `observed_at` внутри текущей фазы.
Закрытия одной вкладки недостаточно. Успешный отпуск подтверждают `free`,
`lease: null` и заполненный `last_release`; повторную выдачу проверяй другим
`task-id` и заверши её тем же порядком закрытия.

Забытая аренда по TTL переходит в карантин при следующем обращении к реестру;
браузер автоматически не закрывается. Чужую аренду не перехватывай. При ошибке
MCP или отказе валидатора фиксируй blocked и сохраняй фактическую ошибку;
не объявляй профиль освобождённым. Профили и локи не удаляй.
