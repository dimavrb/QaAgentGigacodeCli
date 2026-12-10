# Проверка гипотез и библиотека уроков

Продолжение SELF_REFLECTION: зафиксировать гипотезу до исполнения, выполнить
парное сравнение, пересчитать evidence, получить отдельное содержательное ревью,
сохранить условный урок. Модель не переписывает инструкции или свою память сама.

Текущий адаптер — **reasoning_only benchmark**, для всех ролей и координатора.
Он использует существующие terminal capture, изолированное оценивание,
приёмку файла с цитатами, сопоставимость runtime и измеренный разброс оценщика.
Продуктовые действия, MCP и полное время QA-маршрута этим экспериментом не
проверяются. Сохранённый verified относится только к указанным условиям и набору.
Живой пилот и автоматическое применение опыта остаются отдельной работой.

## 1. Зарегистрировать эксперимент

Сначала получи reflection pack/report с assessment, содержащим proposed_change
и verification. Prepare проверяет reflection check и замораживает копии, включая
первичные sources. Сохранённая гипотеза не становится подтверждённой причиной.

Подготовь proposal.json. Пути CLI берутся от каталога proposal; Python API — от
project root. Пример структуры, значения runtime должны быть реально известны:

```json
{
  "pack": "reflection/pack.json",
  "report": "reflection/reports/REPORT/report.json",
  "finding_id": "A-1",
  "rule": "candidate.md",
  "suite": "evaluation/suite.json",
  "role": "qa-analyst",
  "repeats": 3,
  "conditions": {
    "agent_version": "2.3.24",
    "backend": "gigacode",
    "cli_version": "ТОЧНЫЙ_ВЫВОД_VERSION",
    "cli_executable_sha256": "SHA256_ФАКТИЧЕСКОГО_EXECUTABLE",
    "model": "ФАКТИЧЕСКАЯ_МОДЕЛЬ"
  },
  "applicability": {
    "when": "При анализе требований с известными границами значений.",
    "unless": "Исходное ожидание неизвестно или правило противоречит назначению.",
    "context": {"task_kind": "requirements_analysis"}
  },
  "objective": {"metric": "quality", "min_gain": 2},
  "heldout_case_ids": ["new-boundary-a", "new-boundary-b"],
  "counterexample_case_ids": ["unknown-expectation"],
  "control_case_ids": ["other-role-control"]
}
```

Suite — прежний benchmark schema_version=1 с prompt_file и независимыми checks.
Три группы непусты, не пересекаются и покрывают весь suite. Нужно минимум два
heldout задания целевой роли; counterexample той же роли проверяет неправильное
применение правила. Control относится к другим ролям. Тексты prompts различны.
Новые задания и рубрику готовят независимо от настройки кандидата; одного
объявления heldout недостаточно, независимый reviewer проверяет происхождение.
Рубрика не передаётся исполнителю. Не используй прежний holdout после настройки
на его ответах как доказательство переноса на новые задания.

Objective: quality — абсолютный прирост pass на heldout; capture_seconds — средняя
разница длительности захвата ответа; input_tokens/output_tokens — средняя разница
соответствующих токенов.
min_gain положителен; для quality/tokens целый. Это не wall time до приёмки.
Повторы: 2..20. Протокол фиксирует self_review/check_quality=on, profile_skills=off,
max_wall_time=5m и отключённые tools/memory прежнего reasoning benchmark.

```bash
python3 -I -B /absolute/package/scripts/qa.py --project-root /absolute/project \
  experiment prepare --input /absolute/project/.qa-agent/artifacts/proposal.json
```

Результат — plan_path, suite_path и два новых пути baseline_path/candidate_path.
Хранилище: `.qa-agent/artifacts/experiments/<experiment-id>/`. Plan фиксирует
пороги, группы, runtime, контекст, гипотезу, rule/suite и хеши всех копий.
В rule.md включаются when/unless/context: проверяется именно эта полная версия.
План и пороги публикуются до запусков. Повтор той же регистрации возвращает
прежний план; другой кандидат или порог даёт другой experiment-id.
При отсутствии plan и уже имеющихся arm-каталогах регистрация запрещена.
Зарегистрированные файлы не перезаписываются, изменённый snapshot отклоняется.

## 2. Выполнить и оценить обе ветки

Запускает координатор существующим runner; prepare/evaluate модель не вызывают.
Подставь возвращённые абсолютные пути и ту же подтверждённую модель:

```bash
python3 /absolute/package/scripts/run_agent_benchmark.py \
  --output-dir BASELINE_PATH --suite SUITE_PATH --repeats 3 --model MODEL \
  --experiment-plan PLAN_PATH --experiment-arm baseline
python3 /absolute/package/scripts/run_agent_benchmark.py \
  --output-dir CANDIDATE_PATH --suite SUITE_PATH --repeats 3 --model MODEL \
  --experiment-plan PLAN_PATH --experiment-arm candidate
```

Другой runtime, модель, suite, число повторов или flags не принимаются.
Preflight проверяет бинарник/CLI до обращения к модели. Baseline не получает
опыт; candidate получает только один замороженный rule для heldout/counterexample.
Другие инструкции и override должны совпадать, control получает прежний контекст.
План, пороги и оценочная рубрика не добавляются в prompt. Run фиксирует plan SHA,
arm и начало после регистрации. История неуспехов не удаляется ради сравнения.

По BENCHMARK_EVIDENCE_GATES/PROFILE_SKILL_MEASUREMENTS подготовь grading packs,
изолированные оценки всех trials, цитатный гейт, review-acceptance и calibration
разброса на тех же фиксированных ответах. Оценивающий не получает метку arm или
чужую оценку; само наличие нового текста в system может раскрывать вариант,
поэтому это не гарантия полного ослепления. Разногласия разбираются по источникам.

```bash
python3 -I -B /absolute/package/scripts/qa.py --project-root /absolute/project \
  experiment evaluate --plan PLAN_PATH --calibration CALIBRATION_PATH --session-id SESSION
python3 -I -B /absolute/package/scripts/qa.py --project-root /absolute/project \
  experiment check --plan PLAN_PATH --report EVALUATION_PATH
```

Существующий benchmark checker заново читает primary evidence; готовый свободный
verdict не является входом. Неполные/непринятые captures и чужая calibration
отклоняются, исходные результаты сохраняются. Report имеет идентичность по
содержимому и не перезаписывается. Check пересчитывает факты/пороги/все source SHA.

Условия eligible_for_review: live в обеих ветках, все candidate критерии passed,
нет новых регрессий, control passed в обеих ветках, выигрыш повторяется в каждом
trial и достиг min_gain. Для quality нужны улучшения минимум на двух heldout
заданиях и прирост heldout выше общего измеренного порога разброса оценщика.
Для затрат сравниваются все заранее закреплённые heldout пары; baseline также
должен полностью пройти quality. Неизвестный usage не ноль и даёт inconclusive.
Сумма/среднее не доказывают статистической значимости или переноса на весь продукт.

Статусы: eligible_for_review, rejected, inconclusive, fixture_only. Fixture может
проверять протокол, но не допускается к verified. Декларация live сама по себе
не удостоверяет реальную модель: независимый reviewer проверяет первичные квитанции.
Rejected означает отказ в допуске по этому протоколу, а не доказательство
бесполезности правила во всех условиях.

## 3. Принять или отклонить урок

```bash
python3 -I -B /absolute/package/scripts/qa.py --project-root /absolute/project \
  lesson propose --plan PLAN_PATH
```

Создаётся candidate в `.qa-agent/artifacts/lessons/<lesson-id>/history.json`.
Он содержит tested rule SHA, условия, исключения и origin/experiment refs.
Другой человек или независимый проверяющий готовит review.json:

```json
{
  "schema_version": 1,
  "experiment_id": "EXPERIMENT_ID",
  "evaluation_sha256": "SHA256_EVALUATION",
  "rule_sha256": "SHA256_FROZEN_RULE",
  "reviewer": "independent-reviewer",
  "decision": "accept",
  "reason": "Результаты и область применения проверены по первичным данным.",
  "checks": [
    {"id":"provenance","status":"passed","evidence":[{"path":"ABS_PRIMARY_PATH","sha256":"SHA"}]},
    {"id":"applicability","status":"passed","evidence":[{"path":"ABS_PRIMARY_PATH","sha256":"SHA"}]},
    {"id":"heldout","status":"passed","evidence":[{"path":"ABS_PRIMARY_PATH","sha256":"SHA"}]},
    {"id":"quality","status":"passed","evidence":[{"path":"ABS_PRIMARY_PATH","sha256":"SHA"}]},
    {"id":"gain","status":"passed","evidence":[{"path":"ABS_PRIMARY_PATH","sha256":"SHA"}]}
  ]
}
```

Ссылки берутся из evaluation.source_hashes и должны содержательно поддерживать
конкретный check; одна формально существующая ссылка не доказывает вывод.
Нужны ровно пять gates, каждый с evidence. accept требует всех passed и eligible
experiment. Для reject допустимы failed/limited с причиной. Имя reviewer должно
отличаться от автора гипотезы и qa-runner, но строка не удостоверяет личность или
независимость. Подтверждение reviewer — отдельное содержательное действие.

```bash
python3 -I -B /absolute/package/scripts/qa.py --project-root /absolute/project \
  lesson decide --lesson-id LESSON_ID --evaluation EVALUATION_PATH --review REVIEW_PATH \
  --command-id DECISION_ID --expected-revision 1
```

Результат — recorded_status verified/rejected. История сохраняет candidate и
решение, копию review, хеши и цепочку событий. Atomic publication сохраняет всю
историю либо прежнюю версию. Повтор command_id с теми же данными возвращает
историческую квитанцию до проверки актуальной ревизии; другой payload конфликтует.
Конкурирующие изменения используют expected_revision. После квитанции reread
lesson show/find: старый статус не является текущим допуском к применению.

## 4. Найти, отозвать или заменить

```bash
python3 -I -B /absolute/package/scripts/qa.py --project-root /absolute/project lesson list
python3 -I -B /absolute/package/scripts/qa.py --project-root /absolute/project \
  lesson show --lesson-id LESSON_ID
python3 -I -B /absolute/package/scripts/qa.py --project-root /absolute/project \
  lesson find --role qa-analyst --context /absolute/project/current-context.json --limit 3
```

Context содержит все conditions и applicability.context строками, включая
agent_version/backend/CLI/model и предметные tags. Unknown не подставляется:
отсутствие значения или несовпадение исключает урок. Find выбирает только
recorded verified, заново проверяет plan/evaluation/review/rule/primary SHA и
возвращает пути, условия, checked evidence и applicability_review_required=true.
Исчезнувшие/изменённые evidence исключают урок как unverifiable; история не
переписывается. List/show — метаданные с evidence_checked=false. Неправильная
цепочка ledger — ошибка, а не пустой поиск.

Для нового провала/устаревания подготовь notice с reason и evidence=[{path,sha256}].
Для замены добавь replacement_id уже проверенного урока той же роли:

```bash
python3 -I -B /absolute/package/scripts/qa.py --project-root /absolute/project \
  lesson retire --lesson-id LESSON_ID --input NOTICE_PATH \
  --command-id RETIREMENT_ID --expected-revision 2
```

Без replacement — stale, с допустимой заменой — replaced. Старый verified остаётся
в истории. Stale/rejected/replaced не возвращаются как применимый опыт; повторная
верификация требует нового эксперимента. Найденный урок не расширяет инструменты,
scope и полномочия текущего назначения. Автоматическая передача в production
prompt, применение и запись исходов каждого применения пока не подключены.

Храни primary artifacts по прежним путям или восстанавливай исходные байты, не
пересчитывай старые хеши ради устранения ограничений. Лимиты: 256 событий/4 MiB
на урок, 1000 уроков на библиотеку, find до 20 результатов. Файлы local 0600,
без symlink traversal, результаты вне поставки. Хеш-цепочка обнаруживает частичную
подмену, но без внешнего checkpoint не защищает от полной переписи/удаления истории.

Эксперименты/propose/list/show/find не принимают command_id/revision;
decide/retire требуют их. Все операции доступны через общий TaskAPI и CLI,
не меняют приёмку QA-задачи. API остаётся production_ready=false до живого допуска.
