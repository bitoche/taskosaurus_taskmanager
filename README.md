# Taskosaurus API

FastAPI-сервис для календаря задач, комментариев, тегов и приоритетов. Данные хранятся в PostgreSQL 17. Интерфейс находится в отдельном репозитории [taskosaurus_webui](https://github.com/bitoche/taskosaurus_webui).

## Быстрый старт

Из корня API-репозитория запустите PostgreSQL и API через Docker Compose. Для первого запуска на пустой БД выполните миграции до старта приложения.

```sh
docker compose up -d --wait db
docker compose run --rm taskservice alembic upgrade head
docker compose run --rm --no-deps taskservice taskmanager-cli create-admin --username admin --password '<локальный-пароль>'
docker compose up -d taskservice
curl http://127.0.0.1:8000/api/health
```

Замените `<локальный-пароль>` своим паролем. В PowerShell здоровье API можно проверить командой `Invoke-RestMethod http://127.0.0.1:8000/api/health`. Затем запустите WebUI по его инструкции и войдите под созданной учётной записью.

Для переопределения настроек скопируйте [`.env.example`](.env.example) в `.env` и отредактируйте значения. Включите `APP_DEBUG=true` в локальном окружении и перезапустите API, чтобы открыть Swagger по адресу [127.0.0.1:8000/docs](http://127.0.0.1:8000/docs). Для развёртывания полного стека см. [DEPLOY.md](DEPLOY.md).

### Разработка с uv

Для локального API нужны Python 3.13 и uv. Оставьте контейнер PostgreSQL запущенным. Если API уже запущен в Docker, освободите порт командой `docker compose stop taskservice`.

В локальном `.env` укажите `APP_DB_HOST=127.0.0.1` и опубликованный порт в `APP_DB_PORT`. Значения `APP_DB_USER`, `APP_DB_PASSWORD` и `APP_DB_NAME` должны совпадать с параметрами `POSTGRES_*`, с которыми инициализировали контейнер. При использовании значений Compose по умолчанию логин, пароль и имя БД равны `taskmanager`. Заданная `APP_DATABASE_URL` имеет приоритет.

```sh
uv sync --locked
uv run alembic upgrade head
uv run uvicorn taskmanager.main:app --reload --host 127.0.0.1 --port 8000
```

Локальный эквивалент команды создания администратора — `uv run taskmanager-cli create-admin --username admin --password '<локальный-пароль>'`. CLI также поддерживает `list-users`, `create-invite` и `delete-invite`.

## Где вносить изменения

| Задача | Файлы |
|---|---|
| Точка входа, запуск и ошибки HTTP | [main.py](src/taskmanager/main.py) |
| Маршруты и зависимости | [api/router.py](src/taskmanager/api/router.py), [api/routes/](src/taskmanager/api/routes/), [api/dependencies.py](src/taskmanager/api/dependencies.py) |
| Контракт API, модели и миграции | [schemas/](src/taskmanager/schemas/), [models/](src/taskmanager/models/), [alembic/versions/](alembic/versions/) |
| Выборка, изменение и статусы задач | [task_service.py](src/taskmanager/services/task_service.py), [enums.py](src/taskmanager/models/enums.py) |
| Аутентификация и перенос данных | [auth_service.py](src/taskmanager/services/auth_service.py), [data_transfer_service.py](src/taskmanager/services/data_transfer_service.py) |
| Настройки и версия пакета | [config.py](src/taskmanager/core/config.py), [pyproject.toml](pyproject.toml) |

## Контракт с WebUI

- `GET /api/health` и `GET /api/version` доступны до входа. Для операций с задачами WebUI использует сессионную cookie, выданную `POST /api/auth/login`.
- `GET /api/tasks?date_from=YYYY-MM-DD&date_to=YYYY-MM-DD` возвращает задачи владельца со сроком или временем закрытия внутри диапазона. Если диапазон включает сегодняшнюю дату сервера, ответ также содержит активные задачи со сроком раньше начала диапазона. `GET /api/tasks?no_date=true` возвращает задачи без срока.
- При изменении полей, форматов дат или маршрутов сверяйте [HTTP-клиент и типы WebUI](https://github.com/bitoche/taskosaurus_webui/tree/master/src) со схемами API. `due_date` — календарная дата, `closed_dttm` хранится как UTC без смещения.

## Проверки

```sh
uv run pytest -v
uv run ruff check .
uv run ruff format --check .
```

Тесты [API](tests/test_api.py) и [сервисов](tests/test_services.py) используют SQLite в памяти. Правила разработки и версионирования описаны в [ARCHITECTURE.md](ARCHITECTURE.md) и [AGENTS.md](AGENTS.md).

## Лицензия

Лицензия [Taskosaurus Noncommercial License](LICENSE) распространяется на приложение Taskosaurus целиком, включая веб-интерфейс и серверный API. Она разрешает использовать, изменять и распространять приложение в некоммерческих целях. Для коммерческого использования нужно предварительное письменное разрешение правообладателя. Запрос можно направить владельцу проекта [bitoche на GitHub](https://github.com/bitoche).
