"""Local, transactional demo. Inserts use actual database IDs and the project models."""
import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from sqlalchemy import select

from src.core.security.hash_password import hash_password
from src.database.config import settings
from src.database.demo_tasks import seed_tasks
from src.models.model_activity import Activity
from src.models.model_meeting import Meeting, MeetingParticipant
from src.models.model_tasks import TeamStageTransition, TeamTaskStage
from src.models.model_team import Team, TeamMember
from src.models.model_user import User, user_roles


@dataclass(frozen=True)
class Project:
    code: str
    name: str
    stages: tuple[str, ...]
    counts: tuple[int, ...]
    topics: tuple[str, ...]
    meeting: str


PROJECTS = (
    Project("shop", "Маркет • Интернет-магазин",
            ("Бэклог", "Анализ", "Оценка", "Разработка", "Ревью", "Тесты",
             "Приёмка", "Релиз", "Мониторинг", "Готово"),
            (100,) * 10,
            ("поиск товаров", "корзина", "доставка", "промокоды", "оплата", "возврат заказа"),
            "Разбор конверсии корзины"),
    Project("mobile", "Орбита • Мобильный клиент",
            ("Идеи", "Требования", "Прототип", "Дизайн", "Реализация", "Проверка кода",
             "Эмулятор", "Устройства", "Бета", "Публикация", "Выпущено"),
            (100, 95, 90, 100, 100, 85, 90, 80, 90, 75, 95),
            ("вход по почте", "профиль", "геолокация", "уведомления", "офлайн-режим", "тёмная тема"),
            "План бета-теста на устройствах"),
    Project("data", "Спектр • Аналитика",
            ("Запросы", "Гипотезы", "Источники", "Выгрузка", "Очистка", "Сверка",
             "Расчёт", "Визуализация", "Экспертиза", "Согласование", "Рассылка", "Принято"),
            (95, 90, 85, 100, 80, 75, 90, 80, 85, 70, 60, 90),
            ("продажи", "когорты клиентов", "остатки", "затраты", "прогноз спроса", "витрина заказов"),
            "Сверка показателей отчёта"),
    Project("ops", "Маяк • Инфраструктура",
            ("Заявки", "Триаж", "Диагностика", "План", "Согласование", "Подготовка",
             "Стенд", "Нагрузочные тесты", "Резервирование", "Внедрение", "Проверка",
             "Наблюдение", "Закрыто"),
            (100, 90, 85, 80, 75, 100, 95, 85, 70, 80, 65, 10, 65),
            ("балансировщик", "репликация", "архивация", "метрики", "очередь событий", "журнал запросов"),
            "Окно обслуживания кластера"),
)


async def insert_ids(conn, model, records):
    table = model.__table__
    statement = table.insert().returning(table.c.id, sort_by_parameter_order=True)
    return (await conn.scalars(statement, records)).all()


async def add_members(conn, project, team, password):
    names = ["manager", "dev1", "dev2", "dev3", "dev4"]
    accounts = []
    for name in names:
        accounts.append(dict(email=f"{project.code}.{name}@example.com", is_active=True,
                             hashed_password=await asyncio.to_thread(hash_password, password)))
    ids = await insert_ids(conn, User, accounts)
    await conn.execute(user_roles.insert(), [
        dict(user_id=user, role_id=settings.app.default_role_id) for user in ids
    ])
    await conn.execute(TeamMember.__table__.insert(), [
        dict(team_id=team, user_id=user, role="manager" if i == 0 else "employee")
        for i, user in enumerate(ids)
    ])
    return ids


async def add_board(conn, project, team, now):
    last = len(project.stages) - 1
    rows = [dict(team_id=team, position=i, name=name,
                 stage_type="OPEN" if i == 0 else "END" if i == last else "MIDDLE",
                 created_at=now - timedelta(days=100))
            for i, name in enumerate(project.stages)]
    ids = await insert_ids(conn, TeamTaskStage, rows)
    # Adjacent moves, explicit returns and two shortcuts. END is always restricted.
    edges = {(i, i + 1): i + 1 == last for i in range(last)}
    edges.update({(i, i - 1): i == last for i in range(1, last + 1)})
    edges[0, 2] = False
    edges[1, last - 1] = True
    await conn.execute(TeamStageTransition.__table__.insert(), [
        dict(team_id=team, from_stage_id=ids[a], to_stage_id=ids[b],
             requires_privilege=privileged, created_at=rows[0]["created_at"])
        for (a, b), privileged in edges.items()
    ])
    return [dict(id=stage_id, position=i, name=row["name"], type=row["stage_type"])
            for i, (stage_id, row) in enumerate(zip(ids, rows, strict=True))]


async def add_meetings(conn, project, team, members, now):
    meetings = []
    for i, day in enumerate(range(-7, 17)):
        start = now.replace(hour=1 + i % 6, minute=0, second=0) + timedelta(days=day)
        topic = project.topics[i % len(project.topics)]
        meetings.append(dict(team_id=team, creator_id=members[0], title=f"{project.meeting} · {topic}",
                             description=f"Обсудить блокеры и план работ по теме «{topic}».",
                             start_time=start, end_time=start + timedelta(minutes=30 + 15 * (i % 3)),
                             created_at=now - timedelta(days=12)))
    ids = await insert_ids(conn, Meeting, meetings)
    await conn.execute(MeetingParticipant.__table__.insert(), [
        dict(meeting_id=meeting, user_id=members[1 + (i + j) % 4])
        for i, meeting in enumerate(ids) for j in range(1 + i % 4)
    ])


async def install_demo(conn, admin_id, password):
    marker = "demo.installed.v1"
    if await conn.scalar(select(Activity.id).where(Activity.action == marker).limit(1)):
        return "Demo already installed. User edits and credentials preserved."
    if (await conn.scalar(select(Team.id).limit(1)) is not None or
            await conn.scalar(select(User.id).where(User.id != admin_id).limit(1)) is not None):
        raise RuntimeError("Use a fresh local database. Only the bootstrap admin may already exist.")
    now = datetime.now(UTC).replace(microsecond=0)
    summary = []
    for project in PROJECTS:
        if (len(project.stages) != len(project.counts) or sum(project.counts) != 1000
                or not all(10 <= count <= 100 for count in project.counts)):
            raise ValueError(f"Invalid stage distribution for {project.code}")
        team, = await insert_ids(conn, Team, [dict(name=project.name, invite_code=str(uuid4()))])
        members = await add_members(conn, project, team, password)
        stages = await add_board(conn, project, team, now)
        await seed_tasks(conn, project, team, members, stages, now)
        await add_meetings(conn, project, team, members, now)
        summary.append(f"{project.name}: team_id={team}, manager={members[0]}, employees={members[1:]}")
        await conn.execute(Activity.__table__.insert().values(
            team_id=team, author_id=admin_id, recipient_id=members[0], action=marker,
            details={"tasks": 1000, "project": project.code}, created_at=now))
    return "\n".join(summary)
