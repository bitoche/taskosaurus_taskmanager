"""Сервис экспорта и импорта данных пользователя в структурированном JSON-формате."""

from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from taskmanager.core.exceptions import EntityNotFoundError
from taskmanager.models import (
    Task,
    TaskComment,
    TaskPriority,
    TaskRepeatSeries,
    TaskTag,
    TaskTagXTask,
    TaskTemplate,
    User,
)
from taskmanager.schemas import (
    ExportComment,
    ExportPriority,
    ExportRepeatSeries,
    ExportTag,
    ExportTask,
    ExportTaskTemplate,
    ImportSummary,
    UserDataExport,
)


def _utc_now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def _to_naive_utc(dt: datetime | None) -> datetime | None:
    """Преобразует offset-aware datetime в naive UTC datetime для PostgreSQL."""
    if dt is None:
        return None
    if dt.tzinfo is not None:
        return dt.astimezone(UTC).replace(tzinfo=None)
    return dt


class DataTransferService:
    """Сервис для резервного копирования и восстановления данных пользователя."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def export_data(self, user_id: int) -> UserDataExport:
        """Экспортирует все задачи, комментарии, теги и приоритеты указанного пользователя."""
        user = await self.session.get(User, user_id)
        if not user:
            raise EntityNotFoundError("Пользователь", user_id)

        # 1. Приоритеты
        p_stmt = select(TaskPriority).where(TaskPriority.user_id == user_id)
        p_res = await self.session.execute(p_stmt)
        priorities = [
            ExportPriority(
                priority_name=p.priority_name,
                priority_color=p.priority_color,
                priority_sorting_weight=p.priority_sorting_weight,
            )
            for p in p_res.scalars().all()
        ]

        # 2. Теги
        t_stmt = select(TaskTag).where(TaskTag.user_id == user_id)
        t_res = await self.session.execute(t_stmt)
        tags = [
            ExportTag(
                tag_text=t.tag_text,
                tag_color=t.tag_color,
            )
            for t in t_res.scalars().all()
        ]

        # 3. Задачи со связями
        task_stmt = (
            select(Task)
            .where(Task.user_id == user_id)
            .options(
                selectinload(Task.priority),
                selectinload(Task.tags),
                selectinload(Task.comments),
            )
            .order_by(Task.task_id.asc())
        )
        task_res = await self.session.execute(task_stmt)
        tasks = []
        for task in task_res.scalars().all():
            exp_task = ExportTask(
                title=task.title,
                description=task.description,
                link_to_taskmanager=task.link_to_taskmanager,
                due_date=task.due_date,
                closed_dttm=task.closed_dttm,
                task_status=task.task_status,
                is_pinned=task.is_pinned,
                repeat_interval=task.repeat_interval,
                repeat_day=task.repeat_day,
                repeat_generated=task.repeat_generated,
                repeat_series_id=task.repeat_series_id,
                repeat_occurrence_date=task.repeat_occurrence_date,
                priority_name=task.priority.priority_name if task.priority else None,
                tags=[tag.tag_text for tag in task.tags],
                comments=[ExportComment(text=c.text, created_at=c.created_at) for c in task.comments],
            )
            tasks.append(exp_task)

        priorities_by_id = {
            item.priority_id: item.priority_name
            for item in (await self.session.scalars(select(TaskPriority).where(TaskPriority.user_id == user_id))).all()
        }
        tags_by_id = {
            item.task_tag_id: item.tag_text
            for item in (await self.session.scalars(select(TaskTag).where(TaskTag.user_id == user_id))).all()
        }
        series = await self.session.scalars(select(TaskRepeatSeries).where(TaskRepeatSeries.user_id == user_id))
        repeat_series = [
            ExportRepeatSeries(
                series_id=item.series_id,
                anchor_date=item.anchor_date,
                anchor_day=item.anchor_day,
                repeat_interval=item.repeat_interval,
                title=item.title,
                description=item.description,
                link_to_taskmanager=item.link_to_taskmanager,
                priority_name=priorities_by_id.get(item.task_priority_id),
                tags=[tags_by_id[id] for id in item.tag_ids if id in tags_by_id],
                skipped_dates=item.skipped_dates,
            )
            for item in series
        ]
        templates = await self.session.scalars(select(TaskTemplate).where(TaskTemplate.user_id == user_id))
        return UserDataExport(
            version="1.0",
            exported_at=_utc_now(),
            username=user.username,
            priorities=priorities,
            tags=tags,
            tasks=tasks,
            repeat_series=repeat_series,
            templates=[
                ExportTaskTemplate(
                    title=item.title,
                    description=item.description,
                    link_to_taskmanager=item.link_to_taskmanager,
                    priority_name=priorities_by_id.get(item.task_priority_id),
                    tags=[tags_by_id[id] for id in item.tag_ids if id in tags_by_id],
                )
                for item in templates
            ],
        )

    async def import_data(self, user_id: int, data: UserDataExport) -> ImportSummary:
        """Импортирует данные в аккаунт указанного пользователя с сохранением связей."""
        user = await self.session.get(User, user_id)
        if not user:
            raise EntityNotFoundError("Пользователь", user_id)

        summary = ImportSummary()

        # 1. Приоритеты: маппинг существующих и создание недостающих
        existing_p_stmt = select(TaskPriority).where(TaskPriority.user_id == user_id)
        existing_p = {p.priority_name: p for p in (await self.session.execute(existing_p_stmt)).scalars().all()}
        priority_map: dict[str, int] = {name: p.priority_id for name, p in existing_p.items()}

        for p_dto in data.priorities:
            if p_dto.priority_name not in priority_map:
                new_p = TaskPriority(
                    user_id=user_id,
                    priority_name=p_dto.priority_name,
                    priority_color=p_dto.priority_color,
                    priority_sorting_weight=p_dto.priority_sorting_weight,
                )
                self.session.add(new_p)
                await self.session.flush()
                priority_map[p_dto.priority_name] = new_p.priority_id
                summary.priorities_imported += 1

        # 2. Теги: маппинг существующих и создание недостающих
        existing_t_stmt = select(TaskTag).where(TaskTag.user_id == user_id)
        existing_t = {t.tag_text: t for t in (await self.session.execute(existing_t_stmt)).scalars().all()}
        tag_map: dict[str, int] = {text: t.task_tag_id for text, t in existing_t.items()}

        for t_dto in data.tags:
            if t_dto.tag_text not in tag_map:
                new_t = TaskTag(
                    user_id=user_id,
                    tag_text=t_dto.tag_text,
                    tag_color=t_dto.tag_color,
                )
                self.session.add(new_t)
                await self.session.flush()
                tag_map[t_dto.tag_text] = new_t.task_tag_id
                summary.tags_imported += 1

        for item in data.templates:
            self.session.add(
                TaskTemplate(
                    user_id=user_id,
                    title=item.title,
                    description=item.description,
                    link_to_taskmanager=item.link_to_taskmanager,
                    task_priority_id=priority_map.get(item.priority_name),
                    tag_ids=[tag_map[name] for name in item.tags if name in tag_map],
                )
            )
            summary.templates_imported += 1

        series_map = {}
        for item in data.repeat_series:
            series = TaskRepeatSeries(
                series_id=str(uuid4()),
                user_id=user_id,
                anchor_date=item.anchor_date,
                anchor_day=item.anchor_day,
                repeat_interval=item.repeat_interval,
                title=item.title,
                description=item.description,
                link_to_taskmanager=item.link_to_taskmanager,
                task_priority_id=priority_map.get(item.priority_name),
                tag_ids=[tag_map[name] for name in item.tags if name in tag_map],
                skipped_dates=item.skipped_dates,
            )
            self.session.add(series)
            series_map[item.series_id] = series
        # 3. Задачи, комментарии и теги
        for task_dto in data.tasks:
            p_id = priority_map.get(task_dto.priority_name) if task_dto.priority_name else None
            closed_dt = _to_naive_utc(task_dto.closed_dttm)
            series = series_map.get(task_dto.repeat_series_id)
            if series is None and task_dto.repeat_interval and task_dto.due_date:
                series = TaskRepeatSeries(
                    series_id=str(uuid4()),
                    user_id=user_id,
                    anchor_date=task_dto.due_date,
                    anchor_day=task_dto.repeat_day or task_dto.due_date.day,
                    repeat_interval=task_dto.repeat_interval,
                    title=task_dto.title,
                    description=task_dto.description,
                    link_to_taskmanager=task_dto.link_to_taskmanager,
                    task_priority_id=p_id,
                    tag_ids=[tag_map[name] for name in task_dto.tags if name in tag_map],
                    skipped_dates=[],
                )
                self.session.add(series)
            new_task = Task(
                user_id=user_id,
                title=task_dto.title,
                description=task_dto.description,
                link_to_taskmanager=task_dto.link_to_taskmanager,
                due_date=task_dto.due_date,
                closed_dttm=closed_dt,
                task_status=task_dto.task_status or (2 if closed_dt else 1),
                is_pinned=task_dto.is_pinned,
                repeat_interval=series.repeat_interval if series else None,
                repeat_series=series,
                repeat_occurrence_date=(task_dto.repeat_occurrence_date or task_dto.due_date) if series else None,
                repeat_day=task_dto.repeat_day,
                repeat_generated=task_dto.repeat_generated,
                task_priority_id=p_id,
            )
            self.session.add(new_task)
            await self.session.flush()
            summary.tasks_imported += 1

            # Привязка тегов
            for tag_name in task_dto.tags:
                tag_id = tag_map.get(tag_name)
                if tag_id:
                    self.session.add(TaskTagXTask(task_id=new_task.task_id, task_tag_id=tag_id))

            # Комментарии
            for c_dto in task_dto.comments:
                comment = TaskComment(
                    task_id=new_task.task_id,
                    text=c_dto.text,
                    created_at=_to_naive_utc(c_dto.created_at) or _utc_now(),
                )
                self.session.add(comment)
                summary.comments_imported += 1

        await self.session.flush()
        return summary
