from datetime import UTC, date, datetime

from sqlalchemy import and_, column, exists, func, select, table, or_
from sqlalchemy.orm import joinedload, raiseload

from src.database.database import SessionDep
from src.models.model_tasks import (
    Task,
    TaskCreation,
    TaskStageEvent,
    TaskWorkflowNote,
    TeamStageTransition,
    TeamTaskStage,
)
from src.models.model_team import Team, TeamMember, TeamConfig


class TaskRepository:
    def __init__(self, session: SessionDep):
        self.session = session

    async def lock_team(self, team_id: int) -> None:
        await self.session.execute(select(Team.id).where(Team.id == team_id).with_for_update())

    def append_notes(self, task_id, user_id, entries):
        self.session.add_all(
            TaskWorkflowNote(task_id=task_id, user_id=user_id, kind=kind, text=value)
            for kind, value in entries
        )

    async def recent_notes(self, task_id, kind, limit=3, offset=0, search=None):
        stmt = (
            select(TaskWorkflowNote)
            .where(TaskWorkflowNote.task_id == task_id, TaskWorkflowNote.kind == kind)
            .order_by(TaskWorkflowNote.created_at.desc(), TaskWorkflowNote.id.desc())
            .limit(limit).offset(offset)
        )
        if search:
            stmt = stmt.where(TaskWorkflowNote.text.icontains(search, autoescape=True))
        return list(await self.session.scalars(stmt))

    async def active_task_exists(self, team_id, task_id):
        return await self.session.scalar(
            select(
                exists().where(
                    Task.team_id == team_id, Task.id == task_id, Task.deleted_at.is_(None)
                )
            )
        )

    async def get_stage_history(self, task_id: int, limit=None, offset=0, search=None) -> list[dict]:
        stmt = (
            select(TaskStageEvent.payload)
            .where(TaskStageEvent.task_id == task_id)
            .order_by(TaskStageEvent.id).limit(limit).offset(offset)
        )
        if search:
            payload = TaskStageEvent.payload
            stmt = stmt.where(
                payload["from_stage"]["name"].astext.icontains(search, autoescape=True)
                | payload["to_stage"]["name"].astext.icontains(search, autoescape=True)
            )
        result = await self.session.scalars(stmt)
        return list(result)

    async def save_stage_change(self, task: Task, event: dict) -> Task:
        self.session.add(TaskStageEvent(task_id=task.id, payload=event))
        return await self._save(task)

    async def validate_team(
            self,
            user_id: int,
            team_id: int,
    ) -> bool:

        return await self.session.scalar(
            select(exists().where(TeamMember.user_id == user_id, TeamMember.team_id == team_id))
        )

    @staticmethod
    def _task_query():
        # TaskSchema needs neither the conversation nor the executor’s other relations.
        return select(Task).options(
            raiseload("*"),
            joinedload(Task.stage),
            joinedload(Task.executor),
        )

    async def board_tasks(self, team_id: int):
        board = table("board_task_ids", column("task_id"), column("team_id"))
        stmt = (
            self._task_query()
            .join(board, Task.id == board.c.task_id)
            .where(board.c.team_id == team_id, Task.team_id == team_id)
            .order_by(Task.change_stage_at.desc(), Task.id.desc())
        )
        result = await self.session.scalars(stmt)
        return result.all()

    async def get(
            self,
            team_id: int,
            executor_user_id: int | None = None,
            start_dt: date | None = None,
            end_dt: date | None = None,
            *, stage_id: int | None = None, limit: int | None = None, offset: int = 0, search: str | None = None,
    ):
        stmt = self._task_query().where(Task.team_id == team_id, Task.deleted_at.is_(None))

        if stage_id is not None:
            stmt = stmt.where(Task.stage_id == stage_id)

        if start_dt is not None and end_dt is not None:
            stmt = stmt.where(and_(Task.deadline >= start_dt, Task.deadline < end_dt))

        if executor_user_id is not None:
            stmt = stmt.where(Task.executor_user_id == executor_user_id)

        if search:
            stmt = stmt.where(Task.title.icontains(search, autoescape=True))
        stmt = stmt.order_by(Task.change_stage_at.desc(), Task.id.desc()).limit(limit).offset(offset)
        result = await self.session.execute(stmt)

        return result.scalars().all()

    async def get_task_id(self, task_id: int, team_id: int) -> Task | None:

        return await self.session.scalar(
            self._task_query()
            .execution_options(populate_existing=True)
            .where(
                Task.id == task_id,
                Task.team_id == team_id,
                Task.deleted_at.is_(None),
            )
        )

    async def get_avg_grade(self, team_id: int, user_id: int, start_dt: date, end_dt: date):

        avg_grade = await self.session.scalar(
            select(func.avg(Task.grade)).where(
                Task.team_id == team_id,
                func.coalesce(Task.last_executor_user_id, Task.executor_user_id) == user_id,
                Task.close_date >= start_dt,
                Task.close_date < end_dt,
                Task.deleted_at.is_(None),
            )
        )

        grade = avg_grade or 0.0
        return {"grade": round(grade, 1)}

    async def create(self, task: Task) -> None:
        self.session.add(task)
        await self.session.flush()

    async def update(
        self,
        task: Task,
    ):
        return await self._save(task)

    async def _save(self, task: Task) -> Task:
        await self.session.flush()
        loaded = await self.get_task_id(task_id=task.id, team_id=task.team_id)
        if loaded is None:
            raise RuntimeError("Saved task could not be reloaded")
        await self.session.commit()
        return loaded

    async def delete(self, task: Task) -> None:
        task.deleted_at = datetime.now(UTC)
        await self.session.commit()

    async def get_stage_id_for_task(self, team_id: int, stage_id: int):
        result = await self.session.execute(
            select(TeamTaskStage).where(
                TeamTaskStage.team_id == team_id,
                TeamTaskStage.id == stage_id,
                TeamTaskStage.deleted_at.is_(None),
            )
        )
        return result

    async def get_stages_for_task(self, team_id: int):
        result = await self.session.execute(
            select(TeamTaskStage)
            .where(TeamTaskStage.team_id == team_id, TeamTaskStage.deleted_at.is_(None))
            .order_by(TeamTaskStage.position.asc())
        )
        return result

    async def has_transition(
        self, team_id: int, from_stage_id: int, to_stage_id: int,
        *, is_privileged: bool,
    ) -> bool:
        conditions = [
            TeamStageTransition.team_id == team_id,
            TeamStageTransition.deleted_at.is_(None),
            TeamStageTransition.from_stage_id == from_stage_id,
            TeamStageTransition.to_stage_id == to_stage_id,
        ]
        if not is_privileged:
            conditions.append(TeamStageTransition.requires_privilege.is_(False))
        return bool(await self.session.scalar(select(exists().where(*conditions))))

    async def check_creation_task(self, team_id, author_id, key):
        return await self.session.get(TaskCreation, (team_id, author_id, key))

    def remember_creation(self, task, author_id, key, fingerprint):
        self.session.add(TaskCreation(team_id=task.team_id, author_id=author_id, key=key,
                                      fingerprint=fingerprint, task_id=task.id))

    async def read_flags_task(self, team_id: int, *, lock=False):
        stmt = (
            select(TeamConfig.team_id, TeamConfig.name, TeamConfig.enabled)
            .where(or_(TeamConfig.team_id.is_(None), TeamConfig.team_id == team_id))
            .order_by(TeamConfig.id)
        )
        if lock:
            stmt = stmt.with_for_update(read=True)
        result = await self.session.execute(stmt)
        return result.all()