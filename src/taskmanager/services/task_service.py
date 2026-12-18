"""Сервис управления задачами (бизнес-логика и доступ к данным).

Содержит операции создания, поиска, фильтрации по календарю, обновления статусов,
удаления задач и выполнения безопасных пользовательских SQL-запросов.
"""

from calendar import monthrange
from collections.abc import Sequence
from datetime import UTC, date, datetime, time
from typing import Any
from uuid import uuid4

from sqlalchemy import and_, or_, select, text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from taskmanager.core.exceptions import EntityNotFoundError, SqlSecurityError, TagNotFoundError, TaskNotFoundError
from taskmanager.models import Task, TaskPriority, TaskRepeatSeries, TaskTag, TaskTemplate, User
from taskmanager.models.enums import TaskStatusEnum
from taskmanager.schemas import TaskCreate, TaskTemplateWrite, TaskUpdate
from taskmanager.services.sql_guard import validate_and_clean_sql


class TaskService:
    """Сервисный класс для работы с задачами.

    Args:
        session: Асинхронная сессия SQLAlchemy.
    """

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    repeats_enabled = False

    async def list_templates(self, user_id: int) -> Sequence[TaskTemplate]:
        return (
            await self.session.scalars(
                select(TaskTemplate)
                .where(TaskTemplate.user_id == user_id)
                .order_by(TaskTemplate.title, TaskTemplate.template_id)
            )
        ).all()

    async def _get_template(self, template_id: int, user_id: int) -> TaskTemplate:
        template = await self.session.scalar(
            select(TaskTemplate).where(TaskTemplate.template_id == template_id, TaskTemplate.user_id == user_id)
        )
        if template is None:
            raise EntityNotFoundError("Шаблон задачи", template_id)
        return template

    async def save_template(self, dto: TaskTemplateWrite, user_id: int, template_id: int | None = None) -> TaskTemplate:
        await self._find_tags(dto.tag_ids, user_id)
        if dto.task_priority_id is not None and not await self.session.scalar(
            select(TaskPriority.priority_id).where(
                TaskPriority.priority_id == dto.task_priority_id, TaskPriority.user_id == user_id
            )
        ):
            raise EntityNotFoundError("Приоритет", dto.task_priority_id)
        values = dto.model_dump()
        values["tag_ids"] = list(dict.fromkeys(dto.tag_ids))
        if template_id is None:
            template = TaskTemplate(user_id=user_id, **values)
            self.session.add(template)
        else:
            template = await self._get_template(template_id, user_id)
            for name, value in values.items():
                setattr(template, name, value)
        await self.session.flush()
        await self.session.refresh(template)
        return template

    async def delete_template(self, template_id: int, user_id: int) -> None:
        await self.session.delete(await self._get_template(template_id, user_id))
        await self.session.flush()

    def _check_repeat_input(self, data: dict[str, Any]) -> None:
        if not self.repeats_enabled:
            if data.pop("repeat_interval", None) is not None:
                raise ValueError("Повторяющиеся задачи отключены")

    @staticmethod
    def _parse_date(val: date | str | None) -> date | None:
        """Безопасно преобразует строку или объект даты в date.

        Args:
            val: Исходное значение даты.

        Returns:
            Объект date или None.

        Raises:
            ValueError: Если формат строки не соответствует YYYY-MM-DD.
        """
        if val is None or isinstance(val, date):
            return val
        return date.fromisoformat(val[:10])

    @staticmethod
    def _parse_datetime(val: datetime | str | None) -> datetime | None:
        """Безопасно преобразует строку или объект datetime в datetime.

        Args:
            val: Исходное значение даты и времени.

        Returns:
            Объект datetime или None.

        Raises:
            ValueError: Если формат строки не удается распарсить.
        """
        if val is None or isinstance(val, datetime):
            return val
        clean = val.replace("T", " ")
        if len(clean) > 19:
            clean = clean[:19]
        return datetime.fromisoformat(clean)

    async def list_tasks(
        self,
        user_id: int,
        date_from: date | str | None = None,
        date_to: date | str | None = None,
        no_date: bool = False,
    ) -> Sequence[Task]:
        """Возвращает список задач пользователя, опционально отфильтрованный по диапазону дат.

        Сортировка производится по дате срока выполнения (nulls last)
        и идентификатору задачи.

        Args:
            user_id: Идентификатор владельца задач.
            date_from: Начальная дата диапазона (включительно).
            date_to: Конечная дата диапазона (включительно).
            no_date: Если True, возвращаются только задачи без даты (due_date is NULL).

        Returns:
            Последовательность найденных сущностей Task.
        """
        stmt = (
            select(Task).where(Task.user_id == user_id).order_by(Task.due_date.asc().nulls_last(), Task.task_id.asc())
        )

        if no_date:
            stmt = stmt.where(Task.due_date.is_(None))
        else:
            if date_from and date_to:
                d_from = self._parse_date(date_from)
                d_to = self._parse_date(date_to)
                dt_from = datetime.combine(d_from, time.min)
                dt_to = datetime.combine(d_to, time.max)
                range_cond = or_(
                    and_(Task.due_date >= d_from, Task.due_date <= d_to),
                    and_(Task.closed_dttm >= dt_from, Task.closed_dttm <= dt_to),
                )
                today = date.today()
                if d_from <= today <= d_to:
                    range_cond = or_(
                        range_cond,
                        and_(Task.task_status == TaskStatusEnum.ACTIVE.value, Task.due_date < d_from),
                    )
                stmt = stmt.where(range_cond)
            elif date_from:
                d_from = self._parse_date(date_from)
                stmt = stmt.where(Task.due_date >= d_from)
            elif date_to:
                d_to = self._parse_date(date_to)
                stmt = stmt.where(Task.due_date <= d_to)

        result = await self.session.execute(stmt)
        return result.scalars().all()

    async def get_by_id(self, task_id: int, user_id: int) -> Task | None:
        """Ищет задачу по её уникальному идентификатору и владельцу.

        Args:
            task_id: ID задачи.
            user_id: ID владельца задачи.

        Returns:
            Сущность Task или None, если задача не найдена или принадлежит другому пользователю.
        """
        stmt = select(Task).where(Task.task_id == task_id, Task.user_id == user_id)
        result = await self.session.execute(stmt)
        return result.scalars().first()

    async def create(self, dto: TaskCreate, user_id: int) -> Task:
        """Создает новую задачу для указанного пользователя.

        Args:
            dto: Схема с данными новой задачи.
            user_id: Идентификатор пользователя-создателя.

        Returns:
            Созданная сущность Task с присвоенным ID.
        """
        data = dto.model_dump(exclude_unset=True)
        self._check_repeat_input(data)
        added = data.pop("add_tag_ids", [])
        self._apply_completion(data)
        task = Task(**data, user_id=user_id)
        task.tags = await self._find_tags(added, user_id)
        self.session.add(task)
        if self.repeats_enabled and task.repeat_interval:
            self._start_series(task)
        await self.session.flush()
        await self.session.refresh(task)
        return task

    async def update(self, task: Task, dto: TaskUpdate) -> Task:
        """Обновляет поля задачи с соблюдением бизнес-логики статусов.

        Бизнес-правила:
        - Если передана дата закрытия `closed_dttm`, статус автоматически
          становится COMPLETED (2).
        - Если статус изменен на ACTIVE (1), дата `closed_dttm` сбрасывается в None.
        - Если статус изменен на COMPLETED (2), дата `closed_dttm` выставляется в текущее
          время (если ранее не была задана).

        Args:
            task: Существующая сущность Task из БД.
            dto: Схема с обновляемыми полями.

        Returns:
            Обновленная сущность Task.
        """
        data = dto.model_dump(exclude_unset=True)
        self._check_repeat_input(data)
        added = data.pop("add_tag_ids", [])
        removed = set(data.pop("remove_tag_ids", []))
        series = (
            await self._get_series(task.repeat_series_id, task.user_id, lock=True)
            if self.repeats_enabled and task.repeat_series_id
            else None
        )
        await self.session.refresh(task, with_for_update=True)
        if self.repeats_enabled and task.repeat_series_id and series is None:
            series = await self._get_series(task.repeat_series_id, task.user_id, lock=True)
        self._apply_completion(data, task.closed_dttm)
        if added or removed or (not series and data.get("repeat_interval")):
            await self.session.refresh(task, attribute_names=["tags"])

        for key, value in data.items():
            setattr(task, key, value)

        if added or removed:
            tags = {tag.task_tag_id: tag for tag in task.tags if tag.task_tag_id not in removed}
            for tag in await self._find_tags(added, task.user_id):
                tags[tag.task_tag_id] = tag
            task.tags = list(tags.values())
        if series:
            if "repeat_interval" in data and data["repeat_interval"] != series.repeat_interval:
                if data["repeat_interval"] and not task.due_date:
                    raise ValueError("Укажите срок для повторяющейся задачи")
                if data["repeat_interval"]:
                    series.anchor_date = task.due_date
                    series.anchor_day = task.due_date.day
                series.repeat_interval = data["repeat_interval"]
            if "task_priority_id" in data:
                series.task_priority_id = task.task_priority_id
            if added or removed:
                series.tag_ids = sorted((set(series.tag_ids) - removed) | set(added))
            if "repeat_interval" in data or "task_priority_id" in data or added or removed:
                await self._sync_series(series)
        elif self.repeats_enabled and task.repeat_interval:
            self._start_series(task)

        await self.session.flush()
        await self.session.refresh(task)
        return task

    async def _find_tags(self, ids: list[int], user_id: int) -> list[TaskTag]:
        if not ids:
            return []
        result = await self.session.scalars(
            select(TaskTag).where(TaskTag.user_id == user_id, TaskTag.task_tag_id.in_(ids))
        )
        tags = {tag.task_tag_id: tag for tag in result}
        for tag_id in ids:
            if tag_id not in tags:
                raise TagNotFoundError(tag_id)
        return list(tags.values())

    def _start_series(self, task: Task) -> None:
        if not task.due_date:
            raise ValueError("Укажите срок для повторяющейся задачи")
        series = TaskRepeatSeries(
            series_id=str(uuid4()),
            user_id=task.user_id,
            anchor_date=task.due_date,
            anchor_day=task.due_date.day,
            repeat_interval=task.repeat_interval,
            title=task.title,
            description=task.description,
            link_to_taskmanager=task.link_to_taskmanager,
            task_priority_id=task.task_priority_id,
            tag_ids=[tag.task_tag_id for tag in task.tags],
            skipped_dates=[],
        )
        self.session.add(series)
        task.repeat_series = series
        task.repeat_occurrence_date = task.due_date

    async def _get_series(self, series_id: str, user_id: int, lock: bool = False) -> TaskRepeatSeries | None:
        stmt = select(TaskRepeatSeries).where(
            TaskRepeatSeries.series_id == series_id, TaskRepeatSeries.user_id == user_id
        )
        if lock:
            stmt = stmt.with_for_update()
        return await self.session.scalar(stmt)

    async def list_series(self, user_id: int) -> Sequence[TaskRepeatSeries]:
        if not self.repeats_enabled:
            return []
        return (
            await self.session.scalars(
                select(TaskRepeatSeries).where(
                    TaskRepeatSeries.user_id == user_id, TaskRepeatSeries.repeat_interval.is_not(None)
                )
            )
        ).all()

    async def _series_tags(self, series: TaskRepeatSeries) -> list[TaskTag]:
        return list(
            await self.session.scalars(
                select(TaskTag).where(TaskTag.user_id == series.user_id, TaskTag.task_tag_id.in_(series.tag_ids))
            )
        )

    async def _sync_series(self, series: TaskRepeatSeries) -> None:
        tags = await self._series_tags(series)
        members = await self.session.scalars(
            select(Task)
            .where(Task.repeat_series_id == series.series_id, Task.user_id == series.user_id)
            .options(selectinload(Task.tags))
        )
        for member in members:
            member.repeat_interval = series.repeat_interval
            member.task_priority_id = series.task_priority_id
            member.tags = list(tags)

    @staticmethod
    def _matches_date(series: TaskRepeatSeries, day: date) -> bool:
        if day < series.anchor_date or not series.repeat_interval:
            return False
        if series.repeat_interval == "monthly":
            return day.day == min(series.anchor_day, monthrange(day.year, day.month)[1])
        return series.repeat_interval == "daily" or (day - series.anchor_date).days % 7 == 0

    async def materialize(self, series_id: str, day: date, user_id: int) -> Task:
        if not self.repeats_enabled:
            raise ValueError("Повторяющиеся задачи отключены")
        series = await self._get_series(series_id, user_id, lock=True)
        if series is None:
            raise ValueError("Серия повторений недоступна")
        stmt = select(Task).where(
            Task.repeat_series_id == series_id, Task.repeat_occurrence_date == day, Task.user_id == user_id
        )
        existing = await self.session.scalar(stmt)
        if existing:
            return existing
        if not self._matches_date(series, day) or day.isoformat() in series.skipped_dates:
            raise ValueError("Эта дата больше не входит в серию повторений")
        task = Task(
            user_id=user_id,
            title=series.title,
            description=series.description,
            link_to_taskmanager=series.link_to_taskmanager,
            due_date=day,
            repeat_interval=series.repeat_interval,
            repeat_series_id=series_id,
            repeat_occurrence_date=day,
            task_priority_id=series.task_priority_id,
        )
        tags = await self._series_tags(series)
        try:
            async with self.session.begin_nested():
                self.session.add(task)
                task.tags = tags
                await self.session.flush()
        except IntegrityError:
            existing = await self.session.scalar(stmt)
            if existing is None:
                raise
            return existing
        await self.session.refresh(task)
        return task

    @staticmethod
    def _apply_completion(data: dict[str, Any], previous: datetime | None = None) -> None:
        closed = data.get("closed_dttm")
        if closed is not None:
            data["closed_dttm"] = closed.astimezone(UTC).replace(tzinfo=None) if closed.tzinfo else closed
            data["task_status"] = TaskStatusEnum.COMPLETED.value
        elif data.get("task_status") == TaskStatusEnum.ACTIVE.value:
            data["closed_dttm"] = None
        elif data.get("task_status") == TaskStatusEnum.COMPLETED.value:
            data["closed_dttm"] = previous or datetime.now(UTC).replace(tzinfo=None)

    async def duplicate(self, task_id: int, user_id: int) -> Task:
        """Копирует поля и теги задачи текущего пользователя."""
        source = await self.get_by_id(task_id, user_id)
        if source is None:
            raise TaskNotFoundError(task_id)
        await self.session.refresh(source, attribute_names=["tags"])
        duplicate = Task(
            user_id=user_id,
            title=source.title,
            description=source.description,
            link_to_taskmanager=source.link_to_taskmanager,
            due_date=source.due_date,
            closed_dttm=source.closed_dttm,
            task_status=source.task_status,
            task_priority_id=source.task_priority_id,
            tags=list(source.tags),
        )
        self.session.add(duplicate)
        await self.session.flush()
        await self.session.refresh(duplicate)
        return duplicate

    async def delete(self, task: Task) -> None:
        """Удаляет задачу и связанные с ней комментарии (каскадно).

        Args:
            task: Сущность Task для удаления.
        """
        if self.repeats_enabled and task.repeat_series_id and task.repeat_occurrence_date:
            series = await self._get_series(task.repeat_series_id, task.user_id, lock=True)
            if series:
                series.skipped_dates = sorted(set(series.skipped_dates) | {task.repeat_occurrence_date.isoformat()})
        await self.session.delete(task)
        await self.session.flush()

    async def execute_query(
        self,
        query: str,
        user: User,
        limit: int = 1000,
    ) -> tuple[list[str], list[dict[str, Any]], int, bool, bool]:
        """Выполняет безопасный пользовательский SQL-запрос только для чтения.

        Запрос предварительно проверяется на отсутствие запрещенных конструкций,
        комментариев и множественных инструкций. Выполнение происходит в контексте
        READ ONLY на уровне транзакции / подключения.

        Для администраторов запрос выполняется по всей базе данных без ограничений.
        Для обычных пользователей запрос изолируется через безопасную CTE-обертку,
        ограничивающую выборку только строками текущего пользователя.

        Args:
            query: Текст SQL-запроса от пользователя.
            user: Текущий аутентифицированный пользователь.
            limit: Максимальное количество строк для выборки (по умолчанию 1000).

        Returns:
            Кортеж (columns, rows, count, has_more, is_isolated).

        Raises:
            SqlSecurityError: Если запрос нарушает правила безопасности или произошла ошибка выполнения SQL.
        """
        clean_sql = validate_and_clean_sql(query)

        conn = await self.session.connection()
        dialect_name = conn.dialect.name
        is_sqlite = dialect_name == "sqlite"
        is_postgres = dialect_name == "postgresql"

        is_admin = user.role == "admin"
        is_isolated = not is_admin

        params: dict[str, Any] = {}
        target_sql = clean_sql

        if is_isolated:
            params["current_user_id"] = user.user_id
            schema_p = "main." if is_sqlite else "public."
            cte_prefix = (
                f"WITH task AS (SELECT * FROM {schema_p}task WHERE user_id = :current_user_id),\n"
                f"     task_priority AS (SELECT * FROM {schema_p}task_priority WHERE user_id = :current_user_id),\n"
                f"     task_tag AS (SELECT * FROM {schema_p}task_tag WHERE user_id = :current_user_id),\n"
                f"     task_comment AS (\n"
                f"         SELECT tc.* FROM {schema_p}task_comment tc\n"
                f"         JOIN {schema_p}task t ON tc.task_id = t.task_id\n"
                f"         WHERE t.user_id = :current_user_id\n"
                f"     ),\n"
                f"     task_tag_x_task AS (\n"
                f"         SELECT xt.* FROM {schema_p}task_tag_x_task xt\n"
                f"         JOIN {schema_p}task t ON xt.task_id = t.task_id\n"
                f"         WHERE t.user_id = :current_user_id\n"
                f"     ),\n"
                f"     users AS (\n"
                f"         SELECT user_id, username, email, role, created_at\n"
                f"         FROM {schema_p}users WHERE user_id = :current_user_id\n"
                f"     )\n"
            )
            trimmed = clean_sql.lstrip()
            if trimmed.upper().startswith("WITH"):
                # Объединяем существующий WITH с нашими CTE
                rest_of_query = trimmed[4:].lstrip()
                target_sql = f"{cte_prefix}, {rest_of_query}"
            else:
                target_sql = f"{cte_prefix} {clean_sql}"

        try:
            if is_sqlite:
                await self.session.execute(text("PRAGMA query_only = ON"))
            elif is_postgres:
                await self.session.execute(text("SET TRANSACTION READ ONLY"))

            stmt = text(target_sql)
            result = await self.session.execute(stmt, params)
            columns = list(result.keys())
            raw_rows = result.mappings().fetchmany(limit + 1)
            has_more = len(raw_rows) > limit
            if has_more:
                raw_rows = raw_rows[:limit]
            rows = [dict(r) for r in raw_rows]
            return columns, rows, len(rows), has_more, is_isolated
        except SQLAlchemyError as err:
            orig_msg = str(getattr(err, "orig", err))
            raise SqlSecurityError(f"Ошибка выполнения SQL-запроса: {orig_msg}") from err
        finally:
            if is_sqlite:
                try:
                    await self.session.execute(text("PRAGMA query_only = OFF"))
                except Exception:
                    pass
