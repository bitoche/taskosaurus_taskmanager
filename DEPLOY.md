# Развёртывание Taskosaurus

Для разработки используйте [локальный запуск](README.md#быстрый-старт). Эта инструкция описывает полный стек на Linux с Docker Compose, PostgreSQL и Nginx из репозитория WebUI.

## Подготовка

Разместите клоны рядом и скопируйте шаблон Compose в общий каталог. Контексты сборки в шаблоне рассчитаны на каталоги `taskmanager` и `webui`.

```sh
git clone --branch dev https://github.com/bitoche/taskosaurus_taskmanager.git taskmanager
git clone --branch master https://github.com/bitoche/taskosaurus_webui.git webui
cp taskmanager/docker-compose.full.yml compose.yml
cp taskmanager/.env.example .env
```

В общем `.env` настройте `POSTGRES_USER`, `POSTGRES_PASSWORD` и `POSTGRES_DB`. Задайте случайный `APP_SECRET_KEY`, например сгенерированный командой `openssl rand -hex 32`. Для публичного HTTPS выставьте `APP_AUTH_COOKIE_SECURE=true` и `APP_DEBUG=false`. По умолчанию API и PostgreSQL публикуются на loopback хоста.

[Конфигурация Nginx](https://github.com/bitoche/taskosaurus_webui/blob/master/nginx.conf) рассчитана на `taskosaurus.work.gd` и `www.taskosaurus.work.gd`. Для другого домена измените в ней `server_name` и пути к сертификату и ключу перед сборкой. Настройте DNS и подготовьте сертификат для используемых имён. Добавьте рядом с `compose.yml` файл `compose.override.yml`, который публикует HTTPS и монтирует сертификаты:

```yaml
services:
  webui:
    ports:
      - "443:443"
    volumes:
      - /etc/letsencrypt:/etc/letsencrypt:ro
```

Шаблон уже публикует HTTP через `FRONTEND_PORT` (по умолчанию 80). Nginx перенаправляет HTTP на HTTPS и проксирует `/api/` на `taskservice:8000`. Разрешите входящие подключения к 80 и 443 на хосте. Выполняйте дальнейшие команды из общего каталога.

## Первый запуск

На пустой БД примените Alembic до первого запуска API. При старте приложения также выполняется инициализация таблиц, из-за которой начальная миграция может столкнуться с уже существующей схемой.

```sh
docker compose config --services
docker compose build
docker compose up -d --wait db
docker compose run --rm taskservice alembic upgrade head
docker compose run --rm --no-deps taskservice taskmanager-cli create-admin --username admin --password '<пароль-администратора>'
docker compose up -d
docker compose ps
curl http://127.0.0.1:8000/api/health
```

Замените `<пароль-администратора>` своим паролем. Откройте домен по HTTPS и проверьте вход. Приглашения можно создать через панель администратора или командой `docker compose exec taskservice taskmanager-cli create-invite --admin admin --hours 48`. Для диагностики используйте `docker compose logs -f webui taskservice db`.

Для существующей БД сначала проверьте её ревизию (`alembic current`) и наличие резервной копии. Если таблицы уже есть, а ревизия Alembic отсутствует, сверяйте фактическую схему с миграциями перед обновлением.

## Обновление и резервная копия

Перед обновлением сделайте дамп PostgreSQL. Следующая команда использует имя БД и пользователя из окружения контейнера:

```sh
docker compose exec -T db sh -c 'pg_dump -Fc -U "$POSTGRES_USER" "$POSTGRES_DB"' > "taskosaurus-$(date +%Y%m%d-%H%M%S).dump"
```

Обновите оба клона быстрым слиянием, пересоберите образы и примените миграции в окно обслуживания:

```sh
git -C taskmanager pull --ff-only
git -C webui pull --ff-only
docker compose build
docker compose stop webui taskservice
docker compose run --rm taskservice alembic upgrade head
docker compose up -d
docker compose ps
```

Проверьте вход через HTTPS и доступность `/api/health`. Для восстановления проверяйте дамп через `pg_restore` в отдельной БД. Данные PostgreSQL находятся в томе `taskmanager_postgres_data`. Команда `docker compose down` сохраняет том, а `docker compose down -v` удаляет его.