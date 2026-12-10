# Проверка силы assert — синтетический пример

Источник учебного ожидания: в изолированном наборе есть ровно один подходящий заказ — собственный оплаченный заказ 11; выдача должна содержать его один раз и не должна содержать неоплаченные или чужие заказы. Ожидаемый ID задан независимо от проверяемого ответа. Это правило только данного примера. В общем стенде полный состав нельзя заимствовать из этой фикстуры без источника и изоляции. Продукт, API и рабочий CI не запускаются.

Профиль исходного состояния: unittest, текущий пользователь alice, данные создаются заново prepared_response при каждом запуске, внешнего доступа и очистки нет. Базовая выдача корректна; QA_EXAMPLE_FAULT задаёт подмену только на время отдельного процесса. Исходные файлы не меняются.

Из корня QA-пакета:

```bash
python3 -m unittest discover -s examples/autotest-quality -p 'test_*.py' -v
QA_EXAMPLE_FAULT=status python3 -m unittest discover -s examples/autotest-quality -p 'test_*.py' -v
QA_EXAMPLE_FAULT=owner python3 -m unittest discover -s examples/autotest-quality -p 'test_*.py' -v
QA_EXAMPLE_FAULT=missing python3 -m unittest discover -s examples/autotest-quality -p 'test_*.py' -v
QA_EXAMPLE_FAULT=empty python3 -m unittest discover -s examples/autotest-quality -p 'test_*.py' -v
QA_EXAMPLE_FAULT=duplicate python3 -m unittest discover -s examples/autotest-quality -p 'test_*.py' -v
python3 -m unittest discover -s examples/autotest-quality -p 'test_*.py' -v
```

Первый и последний запуск должны завершиться кодом 0. Подмена status должна дать код 1 и AssertionError с причиной unexpected order status; owner — код 1 и foreign order owner. Падение импорта или ValueError не являются обнаружением этих ошибок. unittest discovery показывает PaidFilterTest.test_paid_rows_belong_to_current_user: это обнаружение учебного теста, не подтверждение его включения в CI приложения.

| Подмена | Что пропускает слабая проверка | Целевое падение примера |
| --- | --- | --- |
| `missing`: вместо 11 возвращён свой оплаченный 14 | Прежнее количество и допустимые status/owner | `missing own paid order` |
| `empty`: пустая выдача | `all(...)` по статусу/владельцу успешно на пустом наборе | `missing own paid order` |
| `duplicate`: заказ 11 возвращён дважды | Наличие 11 и сравнение множества ID | `unexpected order ids or duplicates` |

Регрессия `tests/test_autotest_quality_example.py` запускает discovery в отдельных процессах: корректный ответ, каждую из пяти подмен и восстановление. Проверяет код завершения и конкретный AssertionError; неизвестная подмена учитывается как ошибка фикстуры. Проверки не измеряют качество живого автора или ревьюера.

Для других типов сценариев см. [PATTERNS.md](PATTERNS.md): это примеры рассуждения, а не готовые клиенты приложения.

Границы утилит и примеры сборки строк/JSON/query/путей — [CODE_STYLE.md](CODE_STYLE.md). Примеры не задают фреймворк целевого проекта.

Для артефакта качества сохрани добавленное покрытие, профиль, обнаруженный test ID, команды, коды и целевые причины падений, подтверждение возврата к корректному ответу и ограничения. Независимое ревью читает реальные результаты запусков. Не копируй учебное ожидаемое поведение или успех в рабочий отчёт.
