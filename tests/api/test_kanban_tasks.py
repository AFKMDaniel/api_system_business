import asyncio

import pytest
from sqlalchemy import text

from tests.api.workflow_helpers import new_task, ok, stage


async def column(w, stage_id, headers=None, **params):
    response = await w.client.get(w.base + "/tasks", headers=headers or w.manager,
                                  params={"stage_id": stage_id, **params})
    return ok(response)["columns"][0]


async def reorder(w, task_id, headers=None, **placement):
    return await w.client.patch(f"{w.base}/tasks/update-task/{task_id}/position",
                                headers=headers or w.manager, json=placement)


def ids(page):
    return [task["id"] for task in page["items"]]


async def test_filter_before_pagination_and_cursor_scope(workflow, database):
    w = workflow
    open_id, work_id = [s["id"] for s in w.stages[:2]]
    _, engine = database
    async with engine.begin() as conn:
        await conn.execute(text("""
            INSERT INTO tasks(team_id,stage_id,title,description,deadline,executor_user_id,relative_position)
            SELECT :team, :stage, 'Card ' || n, 'test',
                CASE WHEN n <= 24 THEN '2030-01-01T23:59:59Z'::timestamptz ELSE '2030-01-02Z'::timestamptz END,
                CASE WHEN n % 2 = 0 THEN :employee ELSE :other END, n * 1000
            FROM generate_series(1,30) n
        """), {"team": w.ids.team, "stage": open_id, "employee": w.ids.employee, "other": w.ids.other})
    filters = {"only_my": True, "start_date": "2030-01-01", "end_date": "2030-01-01"}
    board = ok(await w.client.get(w.base + "/tasks", headers=w.employee, params=filters))["columns"]
    first = board[0]
    assert first["total_count"] == 12 and len(first["items"]) == 10
    assert all(c["total_count"] == 0 for c in board[1:])
    next_page = await column(w, open_id, w.employee, **filters, cursor=first["next_cursor"])
    assert [t["title"] for t in next_page["items"]] == ["Card 22", "Card 24"]
    assert next_page["next_cursor"] is None and next_page["total_count"] == 12
    for changed in ({"stage_id": work_id}, {"end_date": "2030-01-02"}, {"only_my": False}):
        params = {"stage_id": open_id, **filters, "cursor": first["next_cursor"], **changed}
        assert (await w.client.get(w.base + "/tasks", headers=w.employee, params=params)).status_code == 422
    params = {"stage_id": open_id, **filters, "cursor": first["next_cursor"]}
    assert (await w.client.get(w.base + "/tasks", headers=w.other, params=params)).status_code == 422
    token = first["next_cursor"]
    params["cursor"] = ("A" if token[0] != "A" else "B") + token[1:]
    assert (await w.client.get(w.base + "/tasks", headers=w.employee, params=params)).status_code == 422
    explicit = await column(w, open_id, executor_user_id=w.ids.other, limit=3)
    assert explicit["total_count"] == 15 and len(explicit["items"]) == 3


async def test_reorder_and_cross_stage_use_absolute_neighbors(workflow):
    w = workflow
    open_id, work_id = [s["id"] for s in w.stages[:2]]
    a, b, hidden, c = [await new_task(w) for _ in range(4)]
    ok(await w.client.patch(f"{w.base}/tasks/update-task/{hidden['id']}/executor",
                           headers=w.manager, json={"executor_user_id": w.ids.other}))
    assert ids(await column(w, open_id)) == [c["id"], hidden["id"], b["id"], a["id"]]
    moved = ok(await reorder(w, a["id"], headers=w.employee, after_task_id=c["id"]))
    assert moved["change_stage_at"] == a["change_stage_at"]
    assert isinstance(moved["relative_position"], str)
    assert ids(await column(w, open_id)) == [c["id"], a["id"], hidden["id"], b["id"]]
    assert ok(await w.client.get(f"{w.base}/tasks/{a['id']}/transactions", headers=w.manager)) == []
    ok(await reorder(w, c["id"], position="end"))
    ok(await reorder(w, b["id"], position="start"))
    assert ids(await column(w, open_id)) == [b["id"], a["id"], hidden["id"], c["id"]]
    moved = ok(await stage(w, a["id"], work_id, position="end"))
    assert ids(await column(w, work_id)) == [a["id"]]
    assert moved["change_stage_at"] != a["change_stage_at"]
    ok(await stage(w, b["id"], work_id, before_task_id=a["id"]))
    ok(await stage(w, c["id"], work_id, after_task_id=a["id"]))
    assert ids(await column(w, work_id)) == [b["id"], a["id"], c["id"]]
    assert ids(await column(w, open_id)) == [hidden["id"]]
    closed = ok(await stage(w, a["id"], w.stages[-1]["id"], headers_=w.manager, grade=5, position="start"))
    assert closed["grade"] == 5 and closed["executor_user_id"] is None and closed["close_date"]


async def test_cursor_survives_moving_and_deleting_page_boundary(workflow):
    w = workflow
    open_id, work_id = [s["id"] for s in w.stages[:2]]
    tasks = [await new_task(w) for _ in range(5)]
    first = await column(w, open_id, limit=2)
    boundary = first["items"][-1]
    ok(await stage(w, boundary["id"], work_id, position="start"))
    second = await column(w, open_id, cursor=first["next_cursor"], limit=2)
    assert ids(second) == [tasks[2]["id"], tasks[1]["id"]]
    assert second["total_count"] == 4
    unassigned = await new_task(w, assigned=False)
    first = await column(w, open_id, limit=1)
    assert ids(first) == [unassigned["id"]]
    assert (await w.client.delete(f"{w.base}/tasks/delete-task/{unassigned['id']}", headers=w.manager)).status_code == 204
    assert ids(await column(w, open_id, cursor=first["next_cursor"], limit=1)) == [tasks[4]["id"]]
    first = await column(w, open_id, limit=1)
    ok(await reorder(w, tasks[4]["id"], position="end"))
    later = await column(w, open_id, cursor=first["next_cursor"])
    assert ids(later) == [tasks[2]["id"], tasks[1]["id"], tasks[0]["id"], tasks[4]["id"]]


async def test_placement_validation_and_permissions(workflow, database):
    w = workflow
    a, b = [await new_task(w) for _ in range(2)]
    target = w.stages[1]["id"]
    for data in ({}, {"position": "middle"}, {"before_task_id": True},
                 {"position": "start", "before_task_id": b["id"]},
                 {"before_task_id": a["id"]}, {"after_task_id": 999999}):
        assert (await reorder(w, a["id"], **data)).status_code == 422
    for headers in (w.other, w.outsider):
        assert (await reorder(w, a["id"], headers=headers, position="end")).status_code in (403, 404)
    assert (await stage(w, a["id"], target, before_task_id=b["id"])).status_code == 422
    assert (await stage(w, a["id"], target, position="start", after_task_id=b["id"])).status_code == 422
    assert (await stage(w, a["id"], target, position=None)).status_code == 422
    assert ids(await column(w, target)) == []
    assert (await w.client.get(f"{w.base}/tasks/{a['id']}/transactions", headers=w.manager)).json() == []
    ok(await stage(w, b["id"], target, position="start"))
    assert (await reorder(w, a["id"], after_task_id=b["id"])).status_code == 422
    _, engine = database
    async with engine.begin() as conn:
        foreign = await conn.scalar(text("""INSERT INTO tasks(team_id,stage_id,title,description,deadline)
            SELECT team_id,id,'Foreign','test',now() FROM team_task_stages
            WHERE team_id=:team AND position=0 RETURNING id"""), {"team": w.ids.other_team})
    assert (await reorder(w, a["id"], after_task_id=foreign)).status_code == 422
    assert (await stage(w, a["id"], target, before_task_id=foreign)).status_code == 422
    assert (await w.client.patch(f"{w.base}/tasks/update-task/{foreign}/position", headers=w.admin,
                                 json={"position": "start"})).status_code == 404


@pytest.mark.asyncio
async def test_concurrent_rebalance_invalidates_only_destination_cursor(workflow, database):
    w = workflow
    open_id, work_id = [s["id"] for s in w.stages[:2]]
    left, right, a, b, x, y = [await new_task(w) for _ in range(6)]
    for task in (x, y):
        ok(await stage(w, task["id"], work_id, position="start"))
    _, engine = database
    async with engine.begin() as conn:
        for task, rank in zip((left, right, a, b), (10, 11, 100, 200)):
            await conn.execute(text("UPDATE tasks SET relative_position=:rank WHERE id=:id"),
                               {"rank": rank, "id": task["id"]})
    old = await column(w, open_id, limit=1)
    unaffected = await column(w, work_id, limit=1)
    responses = await asyncio.gather(*(reorder(w, task["id"], before_task_id=right["id"]) for task in (a, b)))
    for response, task in zip(responses, (a, b)):
        assert ok(response)["change_stage_at"] == task["change_stage_at"]
    current = await column(w, open_id)
    assert ids(current)[0] == left["id"] and ids(current)[-1] == right["id"]
    assert set(ids(current)[1:3]) == {a["id"], b["id"]}
    ranks = [int(task["relative_position"]) for task in current["items"]]
    assert ranks == sorted(set(ranks))
    assert [task["change_stage_at"] for task in (current["items"][0], current["items"][-1])] == [left["change_stage_at"], right["change_stage_at"]]
    stale = await w.client.get(w.base + "/tasks", headers=w.manager,
                               params={"stage_id": open_id, "cursor": old["next_cursor"]})
    assert stale.status_code == 409
    assert ids(await column(w, work_id, cursor=unaffected["next_cursor"])) == [x["id"]]
    async with engine.connect() as conn:
        assert await conn.scalar(text("SELECT rank_version FROM team_task_stages WHERE id=:id"), {"id": open_id}) == 1
