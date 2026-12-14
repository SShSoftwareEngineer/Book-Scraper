# Стиль двуязычных docstring и комментариев (EN / RU)

Правила утверждены в пунктах 7.1 и 7.2 этапа 7 (`docs/archive/stage-7-docstrings.md`). Файл самодостаточный: его можно копировать в другие проекты.

## Docstring

- Стиль Google. Открывающие `"""` всегда на отдельной строке, в том числе у коротких docstring.
- Сначала описание по-английски, сразу под ним (без пустой строки) то же по-русски.
- Затем одна пустая строка и секции Google: `Args:`, `Returns:`, `Yields:`, `Raises:`, `Attributes:`. Между секциями
  пустых строк нет.
- Секции пишутся один раз и только по-английски (не переводятся). Пишутся тогда, когда есть что писать; в приватные
  хелперы и dunder-методы добавляются, если смысл неочевиден.
- У классов `pydantic-settings` секцию `Attributes:` не пишем: поля уже описаны в `Field(description=...)`.
- Docstring модуля - только пара EN + RU, без перечня функций (он быстро устаревает).
- Тесты оформляются так же: у `test_*` пара EN + RU, секции не нужны.
- Длина строки 120.

## Комментарии `#`

- Помещается в одну строку (до 120 символов) - `# EN / RU`.
- Не помещается - две строки: `# EN`, под ней `# RU`.
- Короткие двустрочные пары склеиваются в одну строку всегда и везде.
- Хвостовой комментарий: `код  # EN / RU`, если вся строка умещается в 120 символов; иначе комментарий переносится
  над строкой кода (одной строкой или парой строк по правилам выше).
- Служебные пометки (`# pylint: ...`, `# type: ...`, `# noqa`) не переводятся и не трогаются.

## Alembic

- `alembic.ini` содержит только ASCII (комментарии по-английски): Alembic читает его в кодировке системной локали
  (cp1251 на русской Windows) и падает с `UnicodeDecodeError` на UTF-8. Русская копия комментариев живёт в docstring
  `migrations/env.py` (это исключение из правила «docstring модуля - только пара EN + RU»).
- Docstring ревизии: первый абзац - только сообщение ревизии по-английски (оно попадает в `alembic history` и в логи
  `upgrade`, поэтому без кириллицы); русский перевод - во втором абзаце, после пустой строки.
- Шаблон `migrations/script.py.mako` создаёт новые ревизии уже в этом формате (перевод отмечен `TODO`).

## Аннотации типов

- Аннотации ставятся у всех пользовательских функций и методов (параметры и возвращаемое значение), в том числе в
  тестах: `-> None` у `test_*`, типы у фикстур и хелперов; фейки - через `Any` или `Protocol`.
- Для кода приложения `mypy` настроен строго (`disallow_untyped_defs = true` в `[[tool.mypy.overrides]]` для пакетов
  `book_scraper` и `launcher` в `pyproject.toml`), для тестов это правило не включается.
- Ошибки `mypy` в размеченном коде считаем ошибками по делу: исправляем код или аннотацию, а не прячем в `Any`.

## Проверка стиля

- `pylint.extensions.docparams` в режиме «только согласованность»: секция `Args` / `Returns` / `Raises`, если она
  есть, должна соответствовать сигнатуре; отсутствие секции ошибкой не считается (`accept-no-param-doc`,
  `accept-no-return-doc`, `accept-no-raise-doc` = `yes`).
- Расширение подключается в `[tool.pylint.main]` (`load-plugins`), параметры - в `[tool.pylint.parameter_documentation]`.
- Тест `tests/unit/test_docstring_style.py`: у каждого модуля, класса и функции кода приложения есть docstring с
  русской частью и аннотации типов. Он не даёт стилю разъехаться со временем.

## Образец

```python
"""
Database access: a connection per unit of work
Доступ к базе данных: соединение на каждую единицу работы
"""

# Seconds to wait for a connection / Секунды ожидания соединения
CONNECT_TIMEOUT = 10


def bulk_save_to_db(task_ids: list[str]) -> dict:
    """
    Validate cached books and upsert them into the database
    Проверяет книги из кэша и записывает их в базу (upsert)

    Args:
        task_ids: Celery task ids whose `book:<id>` cache keys are saved

    Returns:
        Number of saved books and the skipped ones

    Raises:
        DatabaseError: If the write fails (the books stay in the cache)
    """
    # A broken connection may fail to roll back too; the original error is the one to report
    # Сломанное соединение может не выполнить и rollback; сообщать нужно исходную ошибку
    ...
```
