# Стиль двуязычных docstring и комментариев (EN / RU)

Правила утверждены в пункте 7.1 плана. Файл самодостаточный: его можно копировать в другие проекты.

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
