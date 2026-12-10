# Обновление до 2.3.24

Обновляйте весь проектный пакет по PROJECT_INSTALLATION/UPDATE после разбора
активных назначений. Сохраните локальные настройки, evidence и адаптации,
выполните `/qa:doctor`, откройте новую сессию.

Обязательны qa_agent/experiments.py, qa_agent/lessons.py и docs/SELF_IMPROVEMENT.md.
Обновляются общий API/CLI, runner и проверка комплектности. Старые реестры,
reflection snapshots, benchmark archives и hashes не мигрируют. Старые сравнения
без experiment metadata продолжают работать по прежнему маршруту.

Новые данные — .qa-agent/artifacts/experiments/ и lessons/ в проекте, вне поставки.
Для нового опыта нужен новый preregistered plan; старые прогоны нельзя задним
числом объявить экспериментом. Verified требует live evidence и отдельного review.
Для отката остановите процессы по UPDATE_SAFETY, сохраните историю и первичные
материалы. В предыдущем выпуске experiment/lesson команды недоступны; не меняйте
их schema/hash ради обхода отказа.
