from sqlalchemy import DateTime, func, literal, null, select

from src.database.database import SessionDep
from src.models.model_meeting import Meeting
from src.models.model_tasks import Task
from src.models.model_team import TeamMember


class CalendarRepository:
    def __init__(self, session: SessionDep):
        self.session = session

    async def events(self, user_id, start, end, limit, offset, search, event_type):
        teams = select(TeamMember.team_id).where(TeamMember.user_id == user_id)
        # Keep the original calendar label based on the first description line.
        label = func.left(func.split_part(func.coalesce(Task.description, ""), "\n", 1), 50)
        tasks = select(
            Task.id,
            literal("task").label("type"),
            label.label("title"),
            Task.deadline.label("start"),
            null().cast(DateTime(timezone=True)).label("end"),
        ).where(
            Task.team_id.in_(teams), Task.deleted_at.is_(None), Task.deadline >= start, Task.deadline < end
        )
        meetings = select(
            Meeting.id,
            literal("meeting").label("type"),
            Meeting.title,
            Meeting.start_time.label("start"),
            Meeting.end_time.label("end"),
        ).where(Meeting.team_id.in_(teams), Meeting.start_time < end, Meeting.end_time > start)
        if search:
            tasks = tasks.where(
                Task.title.icontains(search, autoescape=True) | label.icontains(search, autoescape=True)
            )
            meetings = meetings.where(Meeting.title.icontains(search, autoescape=True))
        events = tasks.union_all(meetings).subquery()
        stmt = select(events)
        if event_type:
            stmt = stmt.where(events.c.type == event_type)
        stmt = stmt.order_by(events.c.start, events.c.type, events.c.id).limit(limit).offset(offset)
        return (await self.session.execute(stmt)).mappings().all()
