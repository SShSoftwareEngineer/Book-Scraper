# Архив: этап 0. Подготовка

Выполнен в ветке `docs/stage-0-roadmap`. Перенесено из `ROADMAP.md` как есть. Здесь схема названий веток для всех
этапов (0.1) и образцы двуязычного docstring (0.3), на которые ссылается `CLAUDE.md`.

## Этап 0

- [x] 0.1 Выбрать схему названий веток. Решение пользователя: ветка на каждый этап, каждый этап - отдельный чат,
  название `<type>/stage-<N>-<slug>`, где type - тип коммита (`feat`, `fix`, `refactor`, `test`, `docs`, `build`).
  Ветки: 0 `docs/stage-0-roadmap`, 1 `refactor/stage-1-package-layout`, 2 `refactor/stage-2-parser`,
  3 `fix/stage-3-celery-reliability`, 4 `feat/stage-4-alembic`, 5 `refactor/stage-5-run-modes`,
  6 `test/stage-6-tests`, 7 `docs/stage-7-docstrings`, 8 `build/stage-8-ci-cd`, 9 `docs/stage-9-readme`.
  Ветки создаются от свежей `main`. Результат: локальная `main` обновлена (`5830130`), ветка этапа 0 создаётся
  пользователем перед первым коммитом.

- [x] 0.2 Определить судьбу `non_celery_code.py`: в индексе git он числится добавленным, на диске его нет, копия лежит
  в `Notes/` (в `.gitignore`). Решение пользователя: оставить в истории, если нет отрицательных последствий.
  Результат проверки: файла нет ни в индексе, ни в истории git (`git ls-files`, `git log --all`), других упоминаний в
  коде, Dockerfile и CI нет. Решение пользователя: закрыть без действий; копия остаётся локально в `Notes/`.

- [x] 0.3 Получить образец двуязычного docstring (формат Google / NumPy / reST, порядок EN и RU) - можно к этапу 7.
  Решение пользователя: стиль Google, порядок EN затем RU. Финальный образец утверждается в 7.1.
  Образцы пользователя (уточняют решение: русская строка идёт сразу под английской, без пустой строки и без
  отдельных блоков; секции Google - `Attributes:`, `Args:` и т.п. - пишутся один раз, по-английски, после описания):

  ```python
  """
  The module contains classes and functions for working with Telegram (Telethon): dialogs, messages, files, filters.
  Модуль содержит классы и функции для работы с Telegram (Telethon): диалоги, сообщения, файлы, фильтры.
  """

  """
  Sets a filter by dialog name
  Устанавливает фильтр по названию диалогов
  Attributes:
      value (str): form data
  """

  # The date stays in UTC as Telegram gives it; the local time is only for display and file names (`to_local`)
  # Дата остается в UTC, как ее отдает Telegram; локальное время - только для показа и имен файлов (`to_local`)
  ```

  Комментарии `#`: та же схема, EN-строка, под ней RU-строка. Решение пользователя: описания внутри секций (`Args`,
  `Returns` и т.п.) не переводить, только EN.
