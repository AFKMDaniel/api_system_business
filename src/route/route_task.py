from typing import Annotated


from fastapi import APIRouter, Depends, Query, Response, UploadFile

from src.repositories.task_repository import TaskRepository
from src.services.task_service import TaskService
from src.services.attachment_service import AttachmentService
from src.repositories.attachment_repository import AttachmentRepository
from src.scheme.schemas_task import (
    OutAVGGradeTaskSchema,
    TaskCreateSchema,
    TaskSchema,
    TaskBoardSchema,
    TaskPlacement,
    UpdateTaskSchema,
    UpdateTaskCommentSchema,
    UpdateTaskStageSchema, UpdateTaskExecutorSchema,
    WorkflowNoteKind, WorkflowNoteRead,
    AttachmentRead
)
from src.core.context.base_context import (
    BaseContext,
    build_context_with_filters,
    TaskFilter,
    build_task_pagination,
    DateFilter,
    build_service)

route_task = APIRouter(prefix="/teams/{team_id}/tasks", tags=["Tasks"])


@route_task.get("", status_code=200, response_model=TaskBoardSchema,
                responses={409: {"description": "Column ranks were rebalanced; request the first page again"}})
async def get_all_task(
        ctx: Annotated[
                BaseContext[TaskFilter],
                Depends(build_context_with_filters(TaskFilter, pagination_dependency=build_task_pagination))
            ],
        cursor: Annotated[str | None, Query(min_length=1, max_length=4096)] = None,
):
    serv_fact = build_service(repository_cls=TaskRepository,
                              service_cls=TaskService,
                              session=ctx.session,
                              ctx=ctx)
    return await serv_fact.get_task_board(cursor)


@route_task.get("/avg_grade", status_code=200, response_model=OutAVGGradeTaskSchema)
async def get_avg_task_grade_by_user_id(
        ctx: Annotated[
            BaseContext[DateFilter],
            Depends(build_context_with_filters(DateFilter))
        ],
):
    serv_fact = build_service(repository_cls=TaskRepository,
                              service_cls=TaskService,
                              session=ctx.session,
                              ctx=ctx)
    return await serv_fact.get_avg_grade_task_make_date_range()


@route_task.get("/{task_id}/latest-comments", response_model=list[WorkflowNoteRead])
async def get_latest_comments(
        ctx: Annotated[
            BaseContext[DateFilter],
            Depends(build_context_with_filters())
        ],
):
    serv_fact = build_service(repository_cls=TaskRepository,
                              service_cls=TaskService,
                              session=ctx.session,
                              ctx=ctx)
    return await serv_fact.get_workflow_notes(WorkflowNoteKind.LATEST_COMMENT)


@route_task.get("/{task_id}/return-reasons", response_model=list[WorkflowNoteRead])
async def get_return_reasons(
        ctx: Annotated[
            BaseContext[DateFilter],
            Depends(build_context_with_filters())
        ],
):
    serv_fact = build_service(repository_cls=TaskRepository,
                              service_cls=TaskService,
                              session=ctx.session,
                              ctx=ctx)
    return await serv_fact.get_workflow_notes(WorkflowNoteKind.RETURN_REASON)


@route_task.get("/{task_id}/transactions", status_code=200, response_model=list[dict])
async def get_task_stage_transactions(
        ctx: Annotated[
            BaseContext,
            Depends(build_context_with_filters())
        ],
):
    serv_fact = build_service(
        repository_cls=TaskRepository,
        service_cls=TaskService,
        session=ctx.session,
        ctx=ctx,
    )
    return await serv_fact.get_task_stage_transactions()


@route_task.get("/{task_id}/attachments/", response_model=list[AttachmentRead])
async def attachments(
    ctx: Annotated[BaseContext,Depends(build_context_with_filters())],
):
    serv_fact = build_service(
        repository_cls=AttachmentRepository,
        service_cls=AttachmentService,
        session=ctx.session,
        ctx=ctx,
    )
    return await serv_fact.recent()


@route_task.post("/{task_id}/attachments/", status_code=201, response_model=AttachmentRead)
async def upload(ctx: Annotated[BaseContext,Depends(build_context_with_filters())],
                 file: UploadFile):
    serv_fact = build_service(
        repository_cls=AttachmentRepository,
        service_cls=AttachmentService,
        session=ctx.session,
        ctx=ctx,
    )
    return await serv_fact.add(file)


@route_task.get("/{task_id}/attachments/{attachment_id}", response_class=Response)
async def download(ctx: Annotated[BaseContext,Depends(build_context_with_filters())],
                   attachment_id: int):
    serv_fact = build_service(
        repository_cls=AttachmentRepository,
        service_cls=AttachmentService,
        session=ctx.session,
        ctx=ctx,
    )
    return await serv_fact.get(attachment_id)


@route_task.get("/{task_id}", status_code=200, response_model=TaskSchema)
async def get_task_by_id(
        ctx: Annotated[
            BaseContext[TaskFilter],
            Depends(build_context_with_filters(TaskFilter))
        ],
):
    serv_fact = build_service(repository_cls=TaskRepository,
                              service_cls=TaskService,
                              session=ctx.session,
                              ctx=ctx)
    return await serv_fact.get_task_by_id()


@route_task.post("/create-task", status_code=201, response_model=TaskSchema)
async def create_new_task(
        ctx: Annotated[
            BaseContext,
            Depends(build_context_with_filters())
        ],
        data: TaskCreateSchema,
):
    serv_fact = build_service(repository_cls=TaskRepository,
                              service_cls=TaskService,
                              session=ctx.session,
                              ctx=ctx)
    return await serv_fact.create_task(data=data)


@route_task.patch("/update-task/{task_id}", status_code=200, response_model=TaskSchema)
async def update_task_by_id(
        ctx: Annotated[
            BaseContext,
            Depends(build_context_with_filters())
        ],
        data: UpdateTaskSchema,
):
    serv_fact = build_service(repository_cls=TaskRepository,
                              service_cls=TaskService,
                              session=ctx.session,
                              ctx=ctx)
    return await serv_fact.update_task(data=data)


@route_task.patch(
    "/update-task/{task_id}/latest-comment", status_code=200, response_model=TaskSchema
)
async def update_task_latest_comment(
        ctx: Annotated[BaseContext, Depends(build_context_with_filters())],
        data: UpdateTaskCommentSchema,
):
    serv_fact = build_service(repository_cls=TaskRepository,
                              service_cls=TaskService,
                              session=ctx.session,
                              ctx=ctx)
    return await serv_fact.update_task_comment(data=data)


@route_task.patch(
    "/update-task/{task_id}/position", status_code=200, response_model=TaskSchema
)
async def update_task_position(
        ctx: Annotated[BaseContext, Depends(build_context_with_filters())],
        data: TaskPlacement,
):
    service = build_service(TaskRepository, TaskService, ctx.session, ctx)
    return await service.update_task_position(data)


@route_task.patch(
    "/update-task/{task_id}/status", status_code=200, response_model=TaskSchema
)
async def update_task_by_id_status(
        ctx: Annotated[
            BaseContext,
            Depends(build_context_with_filters())
        ],
        data: UpdateTaskStageSchema,
):
    serv_fact = build_service(repository_cls=TaskRepository,
                              service_cls=TaskService,
                              session=ctx.session,
                              ctx=ctx)
    return await serv_fact.update_task_stage(data=data)


@route_task.patch(
    "/update-task/{task_id}/executor", status_code=200, response_model=TaskSchema
)
async def update_task_by_id_executor(
        ctx: Annotated[
            BaseContext,
            Depends(build_context_with_filters())
        ],
        data: UpdateTaskExecutorSchema,
):
    serv_fact = build_service(repository_cls=TaskRepository,
                              service_cls=TaskService,
                              session=ctx.session,
                              ctx=ctx)
    return await serv_fact.update_task_executor(data=data)


@route_task.delete("/delete-task/{task_id}", status_code=204)
async def delete_task_by_id(
        ctx: Annotated[
            BaseContext,
            Depends(build_context_with_filters())
        ],
):
    serv_fact = build_service(repository_cls=TaskRepository,
                              service_cls=TaskService,
                              session=ctx.session,
                              ctx=ctx)
    return await serv_fact.delete_task()
