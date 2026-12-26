from datetime import UTC, datetime
from hashlib import sha256

from src.database.config import settings
from src.database.team_config import WORKFLOW_NOTES, RETURN_REASON_REQUIRED, DEFAULT_FLAGS
from src.exceptions import exceptions as c_exp
from src.logger.logger import logger
from src.models.model_tasks import Task, TeamTaskStage
from src.repositories.activity_repository import ActivityRepository
from src.scheme.schemas_task import (
    TaskCreateSchema,
    TaskPlacement,
    UpdateTaskCommentSchema,
    UpdateTaskExecutorSchema,
    UpdateTaskSchema,
    UpdateTaskStageSchema,
    WorkflowNoteKind,
)
from src.scheme.schemas_task_stage import StageSchemaRead, StageType
from src.scheme.schemas_team import (
    TeamConfigRead,
    TeamRole,
)
from src.utils.utils import make_date_range, normalize_date_range
from src.utils.task_cursor import encode_cursor, decode_cursor


class TaskService:

    def __init__(self, repo, context=None):
        self.repo = repo
        self.ctx = context

    def _audit(self, task: Task, action: str, **details):
        ActivityRepository(self.ctx.session).record(
            self.ctx.current_user.id, task.team_id, action, task_id=task.id,
            recipient_id=task.executor_user_id, **details
        )

    @staticmethod
    def _current_stage(task: Task) -> TeamTaskStage:
        if task.stage is None or task.stage.deleted_at is not None:
            raise c_exp.StageNotFoundError()
        return task.stage

    async def validate_user_in_team(self, user_id: int, team_id: int):
        """
        Checks whether a user is a member of a given team.
        """
        if not await self.repo.validate_team(
                user_id=user_id,
                team_id=team_id
        ):
            raise c_exp.ExecutorNotFoundInTeamError()

    async def task_stmt(self, task_id: int, team_id: int) -> Task:
        """
        Fetch a task by ID within a specific team.

        Returns:
            Task object
        """

        task = await self.repo.get_task_id(task_id=task_id, team_id=team_id)
        if task is None:
            logger.warning(f"Task not found: task_id={task_id}, team_id={team_id}")
            raise c_exp.TaskNotFoundError()
        return task

    async def resolve_config(self, team_id: int, *, lock=False) -> TeamConfigRead:
        server = DEFAULT_FLAGS.copy()
        local = {}
        for scope, name, enabled in await self.repo.read_flags_task(team_id, lock=lock):
            target = server if scope is None else local
            target[name] = enabled
        flags = sorted(name for name, enabled in server.items() if enabled and local.get(name, True))
        return TeamConfigRead(team_id=team_id, flags=flags, comments_enabled=WORKFLOW_NOTES in flags)

    async def _record_notes(
            self, task: Task, *, returning=False, return_reason=None, latest_comment=None
    ):
        if not returning and return_reason is None and latest_comment is None:
            return
        config = await self.resolve_config(task.team_id, lock=True)
        if not config.comments_enabled:
            if return_reason is not None or latest_comment is not None:
                raise c_exp.WorkflowNotesDisabledError()
            return
        if (
                returning
                and RETURN_REASON_REQUIRED in config.flags
                and return_reason is None
        ):
            raise c_exp.TaskStatusError("Return reason is required")
        if not returning and return_reason is not None:
            raise c_exp.TaskStatusError("Return reason is only allowed on a return")
        entries = [
            (kind, value)
            for kind, value in (
                (WorkflowNoteKind.RETURN_REASON, return_reason),
                (WorkflowNoteKind.LATEST_COMMENT, latest_comment),
            )
            if value is not None
        ]
        self.repo.append_notes(task.id, self.ctx.current_user.id, entries)

    async def get_task_by_id(self):
        await self.ctx.require_admin_or_team_role_or_executor(
            team_role={TeamRole.manager, TeamRole.employee}
        )
        return await self.task_stmt(self.ctx.scope.task_id, self.ctx.scope.team_id)

    async def get_task_board(self, cursor: str | None):
        team_id = self.ctx.scope.team_id
        stage_id = self.ctx.scope.stage_id
        filters = self.ctx.filters
        page = self.ctx.pagination
        await self.repo.lock_team(team_id, read=True)
        await self.ctx.require_admin_or_team_role_or_executor(
            team_role={TeamRole.manager, TeamRole.employee},
        )
        if cursor is not None and stage_id is None:
            raise c_exp.InvalidTaskCursorError("A cursor requires stage_id")
        if filters.only_my and filters.executor_user_id is not None:
            raise c_exp.ConflictingFiltersError()
        executor_id = self.ctx.current_user.id if filters.only_my else filters.executor_user_id
        if executor_id is not None:
            await self.validate_user_in_team(executor_id, team_id)
        start_dt = end_dt = None
        if filters.start_date is not None or filters.end_date is not None:
            start, end = await normalize_date_range(filters.start_date, filters.end_date)
            start_dt, end_dt = await make_date_range(start, end)

        if stage_id is None:
            stages = (await self.repo.get_stages_for_task(team_id)).scalars().all()
            first_pages = await self.repo.first_pages(
                team_id, [stage.id for stage in stages], executor_user_id=executor_id,
                start_dt=start_dt, end_dt=end_dt, search=page.search, limit=page.limit,
            )
        else:
            stage = (await self.repo.get_stage_id_for_task(team_id, stage_id)).scalars().first()
            if stage is None:
                raise c_exp.StageNotFoundError()
            stages = [stage]

        columns = []
        for stage in stages:
            scope = {"team_id": team_id, "stage_id": stage.id,
                     "filters": filters.model_dump(mode="json"),
                     "executor_id": executor_id, "search": page.search}
            boundary = None
            if cursor is not None:
                boundary = decode_cursor(cursor, scope, stage.rank_version, secret=settings.jwt.secret_key)
            if stage_id is None:
                items, total = first_pages[stage.id]
                has_more = total > len(items)
            else:
                items, total, has_more = await self.repo.column_page(
                    team_id, stage.id, executor_user_id=executor_id, start_dt=start_dt,
                    end_dt=end_dt, search=page.search, limit=page.limit, boundary=boundary,
                )
            next_cursor = None
            if has_more:
                last = items[-1]
                next_cursor = encode_cursor(scope, stage.rank_version, last.relative_position, last.id,
                                            secret=settings.jwt.secret_key)
            columns.append(dict(stage_id=stage.id, items=items, total_count=total, next_cursor=next_cursor))
        return {"columns": columns}

    async def get_task_stage_transactions(self) -> list[dict]:
        """Return durable stage-change history from PostgreSQL."""
        team_id = self.ctx.scope.team_id
        task_id = self.ctx.scope.task_id
        page = self.ctx.pagination
        await self.ctx.require_admin_or_team_role_or_executor(
            team_role={TeamRole.manager, TeamRole.employee},
            check_executor=True,
        )
        await self.task_stmt(task_id=task_id, team_id=team_id)

        return await self.repo.get_stage_history(
            task_id=task_id, limit=page.limit, offset=page.offset, search=page.search
        )

    async def get_avg_grade_task_make_date_range(self):

        user_id = self.ctx.current_user.id
        team_id = self.ctx.scope.team_id
        start_date = self.ctx.filters.start_date
        end_date = self.ctx.filters.end_date

        await self.ctx.require_admin_or_team_role_or_executor(
            team_role={TeamRole.manager, TeamRole.employee}
        )

        start_date, end_date = await normalize_date_range(
            start_date=start_date, end_date=end_date
        )

        logger.debug(
            f"Calculating avg grade: user_id={user_id}, team_id={team_id}, "
            f"range=({start_date} -> {end_date})"
        )

        start_dt, end_dt = await make_date_range(start=start_date, end=end_date)

        return await self.repo.get_avg_grade(
            team_id=team_id,
            start_dt=start_dt,
            end_dt=end_dt,
            user_id=user_id
        )

    async def create_task(
            self, data: TaskCreateSchema
    ):
        """
        Author: NeroGeer
        GitHub: https://github.com/NeroGeer
        License: MIT

        Creates a new task in a team.

        Rules:
            - only admin or team manager can create
            - executor must belong to team (if provided)
        """

        user_id = self.ctx.current_user.id
        team_id = self.ctx.scope.team_id
        key = self.ctx.idmp_key

        logger.info(f"Creating task: user_id={user_id}, team_id={team_id}")

        await self.ctx.require_admin_or_team_role_or_executor()
        await self.repo.lock_team(team_id)

        if key:
            fingerprint = sha256(data.model_dump_json().encode()).hexdigest()
            previous = await self.repo.check_creation_task(team_id, user_id, key)
            if previous:
                if previous.fingerprint != fingerprint:
                    raise c_exp.CreationConflictError()
                return await self.task_stmt(previous.task_id, team_id)

        if data.executor_user_id is not None:
            await self.validate_user_in_team(
                user_id=data.executor_user_id,
                team_id=team_id
            )

        result = await self.repo.get_stages_for_task(team_id=team_id)
        stages = result.scalars().all()

        if not stages:
            raise c_exp.StageNotFoundError(
                f"Stages not found for team {team_id}"
            )

        open_stages = [
            stage
            for stage in stages
            if stage.stage_type == StageType.OPEN
        ]

        if len(open_stages) != 1:
            raise c_exp.InvalidWorkflowStructureError(
                "Workflow must contain exactly one OPEN stage"
            )

        new_task = Task(
            team_id=team_id,
            stage_id=open_stages[0].id,
            relative_position=await self.repo.allocate_position(
                team_id, open_stages[0].id, TaskPlacement(position="start"),
            ),
            change_stage_at=datetime.now(UTC),
            executor_user_id=data.executor_user_id,
            title=data.title,
            description=data.description,
            deadline=data.deadline,
        )

        await self.repo.create(new_task)
        if key:
            self.repo.remember_creation(new_task, user_id, key, fingerprint)
        self._audit(new_task, "task.created", stage_id=new_task.stage_id)
        await self._record_notes(new_task, latest_comment=data.latest_comment)
        return await self.repo.update(new_task)

    async def update_task(
            self,
            data: UpdateTaskSchema,
    ):
        """
        Updates task fields:
            - title
            - executor user
            - description
            - deadline
            - auto status recalculation

        Rules:
            - executor must belong to team
            - status is auto-derived from executor

        """

        current_user_id = self.ctx.current_user.id
        team_id = self.ctx.scope.team_id
        task_id = self.ctx.scope.task_id

        changes = data.model_dump(exclude_unset=True)
        if not changes or any(value is None for value in changes.values()):
            raise c_exp.EmptyDataError()

        logger.debug(f"Updating task: task_id={task_id}, user_id={current_user_id}")

        await self.ctx.require_admin_or_team_role_or_executor()
        await self.repo.lock_team(team_id)

        task = await self.task_stmt(task_id=task_id, team_id=team_id)

        if data.title is not None:
            task.title = data.title

        if data.description is not None:
            task.description = data.description

        if data.deadline is not None:
            task.deadline = data.deadline

        logger.info(f"Task updated: task_id={task.id}")
        self._audit(task, "task.updated", fields=sorted(changes))

        return await self.repo.update(task=task)

    async def update_task_comment(self, data: UpdateTaskCommentSchema):
        team_id = self.ctx.scope.team_id
        task_id = self.ctx.scope.task_id
        user_id = self.ctx.current_user.id
        await self.repo.lock_team(team_id)
        permission = await self.ctx.require_admin_or_team_role_or_executor(check_executor=True)
        task = await self.task_stmt(task_id=task_id, team_id=team_id)
        if not (permission.is_admin or permission.is_manager) and (
                task.executor_user_id != user_id or not await self.repo.validate_team(user_id, team_id)
        ):
            raise c_exp.PermissionDeniedError()

        await self._record_notes(task, latest_comment=data.latest_comment)
        return await self.repo.update(task=task)

    async def get_workflow_notes(self, kind: WorkflowNoteKind):
        page = self.ctx.pagination

        await self.ctx.require_admin_or_team_role_or_executor(
            team_role={TeamRole.manager, TeamRole.employee}
        )
        team_id, task_id = self.ctx.scope.team_id, self.ctx.scope.task_id
        if not await self.repo.active_task_exists(team_id, task_id):
            raise c_exp.TaskNotFoundError()
        config = await self.resolve_config(team_id=team_id)
        if not config.comments_enabled:
            return []

        return await self.repo.recent_notes(
            task_id=task_id, kind=kind, limit=min(page.limit or 3, 3),
            offset=page.offset, search=page.search,
        )

    async def update_task_stage(
            self,
            data: UpdateTaskStageSchema,
    ):
        """
        Author: NeroGeer
        GitHub: https://github.com/NeroGeer
        License: MIT

        Changes task stage according to team's workflow.

        Rules:
            - Only configured transitions are allowed.
            - Executor can perform configured transitions.
            - Executor cannot enter END or leave END.
            - Only admin/manager can enter END.
            - Entering END requires grade.
            - Leaving END clears grade and close_date.
            - Entering END sets close_date.
            - OPEN -> MIDDLE requires an assigned executor.
        """

        user_id = self.ctx.current_user.id
        team_id = self.ctx.scope.team_id
        task_id = self.ctx.scope.task_id

        if data.stage_id is None:
            raise c_exp.TaskStatusError()

        logger.debug(
            f"Updating task stage: task_id={task_id}, "
            f"user_id={user_id}, target_stage={data.stage_id}"
        )

        await self.repo.lock_team(team_id)
        result = await self.ctx.require_admin_or_team_role_or_executor(check_executor=True)
        task = await self.task_stmt(task_id=task_id, team_id=team_id)

        is_executor = task.executor_user_id == user_id
        is_privileged = result.is_admin or result.is_manager

        if not is_privileged and (
                not is_executor or not await self.repo.validate_team(user_id, team_id)
        ):
            raise c_exp.PermissionDeniedError()

        old_stage = self._current_stage(task)

        result = await self.repo.get_stage_id_for_task(team_id=team_id, stage_id=data.stage_id)
        new_stage = result.scalars().first()

        if new_stage is None:
            raise c_exp.StageNotFoundError(
                f"Stage {data.stage_id} not found in team {team_id}"
            )

        if old_stage.id == new_stage.id:
            raise c_exp.TaskStatusError("Task is already in this stage")

        leaving_end = old_stage.stage_type == StageType.END
        entering_end = new_stage.stage_type == StageType.END

        if (entering_end or leaving_end) and not is_privileged:
            raise c_exp.PermissionDeniedError()

        allowed = await self.repo.has_transition(
            team_id, old_stage.id, new_stage.id, is_privileged=is_privileged
        )

        if not allowed:
            raise c_exp.TaskStatusError(
                f"Transition {old_stage.id} -> {new_stage.id} is not allowed"
            )

        if not leaving_end and task.executor_user_id is None:
            raise c_exp.TaskStatusError("Assign an executor before changing stage")

        returning = new_stage.position < old_stage.position and not leaving_end

        # Resolve against the entire destination under the same team lock as
        # the transition, before mutating the task or flushing workflow notes.
        rank = await self.repo.allocate_position(team_id, new_stage.id, data, task.id)

        if entering_end:

            if data.grade is None:
                raise c_exp.GradeDataError()

            task.last_executor_user_id = task.executor_user_id
            task.executor_user_id = None
            task.grade = data.grade
            task.close_date = datetime.now(UTC)

            logger.info(
                f"Task closed: task_id={task.id}, grade={task.grade}"
            )

        elif leaving_end:
            if data.grade is not None:
                raise c_exp.GradeDataError(
                    "Grade can only be assigned when entering END"
                )
            previous = task.last_executor_user_id
            if previous is None:
                raise c_exp.TaskStatusError("Previous executor is unavailable")
            await self.validate_user_in_team(previous, team_id)
            task.executor_user_id = previous
            task.grade = None
            task.close_date = None

            logger.info(
                f"Task reopened: task_id={task.id}"
            )

        else:
            if data.grade is not None:
                raise c_exp.GradeDataError(
                    "Grade can only be assigned when entering END"
                )

        await self._record_notes(
            task,
            returning=returning,
            return_reason=data.return_reason,
            latest_comment=data.latest_comment,
        )

        task.change_stage_at = datetime.now(UTC)
        task.stage_id = new_stage.id
        task.relative_position = rank
        self._audit(task, "task.stage", previous=old_stage.id, current=new_stage.id, grade=task.grade)

        logger.debug(
            f"Task stage updated: task_id={task.id}, "
            f"from={old_stage.id}, to={new_stage.id}"
        )

        event = {
            "from_stage_id": old_stage.id,
            "to_stage_id": new_stage.id,
            "from_stage": StageSchemaRead.model_validate(old_stage).model_dump(
                mode="json"
            ),
            "to_stage": StageSchemaRead.model_validate(new_stage).model_dump(
                mode="json"
            ),
            "user_id": user_id,
            "changed_at": task.change_stage_at.isoformat(),
        }
        return await self.repo.save_stage_change(task, event)

    async def update_task_position(self, data: TaskPlacement):
        team_id, task_id = self.ctx.scope.team_id, self.ctx.scope.task_id
        user_id = self.ctx.current_user.id
        await self.repo.lock_team(team_id)
        permission = await self.ctx.require_admin_or_team_role_or_executor(check_executor=True)
        task = await self.task_stmt(task_id, team_id)
        stage = self._current_stage(task)
        if not (permission.is_admin or permission.is_manager) and (
            stage.stage_type == StageType.END or task.executor_user_id != user_id
            or not await self.repo.validate_team(user_id, team_id)
        ):
            raise c_exp.PermissionDeniedError()
        rank = await self.repo.allocate_position(team_id, stage.id, data, task.id)
        return await self.repo.save_position(task, rank)

    async def update_task_executor(
            self,
            data: UpdateTaskExecutorSchema,
    ):
        """
        Author: NeroGeer
        GitHub: https://github.com/NeroGeer
        License: MIT

        Handles task Executor transitions.
        """

        user_id = self.ctx.current_user.id
        team_id = self.ctx.scope.team_id
        task_id = self.ctx.scope.task_id

        logger.debug(f"Updating task Executor: task_id={task_id}, user_id={user_id}")

        await self.repo.lock_team(team_id)
        permission = await self.ctx.require_admin_or_team_role_or_executor(
            team_role={TeamRole.manager, TeamRole.employee},
            check_executor=True
        )
        is_privileged = permission.is_admin or permission.is_manager
        task = await self.task_stmt(task_id=task_id, team_id=team_id)

        current_stage = self._current_stage(task)

        if current_stage.stage_type == StageType.END:
            raise c_exp.TaskStatusError("Closed tasks cannot have an executor")

        previous_executor = task.executor_user_id
        is_current_executor = data.executor_user_id == user_id
        returning = False

        if is_current_executor and not is_privileged:
            if current_stage.stage_type != StageType.OPEN or task.executor_user_id is not None:
                raise c_exp.PermissionDeniedError()

            await self.validate_user_in_team(user_id, team_id)
            task.executor_user_id = user_id

        elif (
                not is_privileged
                and data.executor_user_id is None
                and task.executor_user_id == user_id
                and current_stage.stage_type == StageType.OPEN
        ):

            returning = True
            task.last_executor_user_id = task.executor_user_id
            task.executor_user_id = None

        elif is_privileged:
            if current_stage.stage_type != StageType.OPEN and data.executor_user_id is None:
                raise c_exp.TaskStatusError("Executor can only be removed in OPEN")

            if data.executor_user_id is not None:

                await self.validate_user_in_team(
                    user_id=data.executor_user_id,
                    team_id=team_id,
                )

                if (current_stage.stage_type == StageType.MIDDLE
                        and task.executor_user_id == data.executor_user_id):
                    raise c_exp.TaskStatusError("Choose a different executor")
                task.executor_user_id = data.executor_user_id

            else:
                if task.executor_user_id is None:
                    raise c_exp.ExecutorDataError()

                returning = data.return_reason is not None
                task.last_executor_user_id = task.executor_user_id
                task.executor_user_id = None

        else:
            raise c_exp.PermissionDeniedError()

        await self._record_notes(
            task,
            returning=returning,
            return_reason=data.return_reason,
        )
        logger.debug(f"Task executor updated: task_id={task.id}, executor={task.executor_user_id}")

        self._audit(task, "task.executor", previous=previous_executor, current=task.executor_user_id)

        return await self.repo.update(task=task)

    async def delete_task(self):
        """
        Soft-deletes a task from a team.

        Rules:
            - only admin or team manager can delete tasks
            - task must belong to specified team

        Returns:
            dict: Confirmation message
        """

        user_id = self.ctx.current_user.id
        team_id = self.ctx.scope.team_id
        task_id = self.ctx.scope.task_id

        logger.debug(
            f"Deleting task: task_id={task_id}, team_id={team_id}, user_id={user_id}"
        )

        await self.ctx.require_admin_or_team_role_or_executor()
        await self.repo.lock_team(team_id)

        task = await self.task_stmt(task_id=task_id, team_id=team_id)

        current_stage = self._current_stage(task)

        if current_stage.stage_type not in (
                StageType.OPEN,
                StageType.END,
        ):
            raise c_exp.TaskStatusError(
                "Only tasks in OPEN or END can be deleted"
            )

        if task.executor_user_id is not None:
            raise c_exp.TaskStatusError("Assigned tasks cannot be deleted")

        self._audit(task, "task.deleted")
        await self.repo.delete(task=task)

        logger.debug(
            f"Task deleted: task_id={task_id}, team_id={team_id}"
        )

        return {"message": "Task deleted"}
