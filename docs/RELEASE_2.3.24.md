# Подготовка поставки 2.3.24

Дата подготовки: 2026-12-10. Проверка гипотез саморефлексии и библиотека уроков.
Публикация и живой промышленный допуск этим документом не подтверждаются.

Добавлены experiment prepare/evaluate/check: замороженная гипотеза из reflection,
условия применения и исключения, runtime/model, неизменяемые rule/suite, отдельные
heldout/counterexample/control и пороги до исполнения. Runner поддерживает две
привязанные к plan SHA ветки; единственное изменение — scoped rule целевой роли.
Сравнение использует прежние grading packs, quote/acceptance/calibration gates.

Результат eligible_for_review требует повторяемой пользы без регрессий и live
данных; fixture/unknown/недостаточные условия не дают verified. Смысловую проверку
выполняет отдельный reviewer. Lessons поддерживают candidate/verified/rejected/
stale/replaced, chain history, атомарные переходы, command replay/revision,
контекстный поиск с перепроверкой evidence, отзыв и замену без удаления истории.

Scope — reasoning_only. Это не проверка MCP/продукта или полного времени QA.
Автоматический запуск модели, применение уроков и перепись инструкций не включены.
Наличие reviewer/model строк не удостоверяет личность или реальную модель.
Живая польза нового механизма пока не измерена; production_ready остаётся false.

Добавлены 10 предметных тестов с subTest-вариантами и существующий package smoke.
Один тест выполняет настоящий локальный fixture capture/grading/calibration;
положительные live-ветки unit-контракта используют эмуляцию метаданных и не
являются живой оценкой.

Проверки: `python3 -m unittest discover -s tests -v` — **1111 тестов, OK,
391.341 с** (macOS, Python 3.11). До полного набора отдельно прошли learning,
reflection, benchmark evidence, API, suite, profile skills и проектная поставка.
Предыдущий замер 2.3.23: 1101 тест, 388.619 с; это отдельные локальные прогоны,
а не подтверждение стабильной разницы производительности.

[Процедура](SELF_IMPROVEMENT.md) · [API](COMMAND_API.md) · [Обновление](UPGRADE_2.3.24.md).
