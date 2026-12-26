from src.main import app
from tests.api.workflow_helpers import new_task, ok, stage


def test_collection_contracts():
    paths = app.openapi()["paths"]
    for path, methods in paths.items():
        if "get" not in methods:
            continue
        endpoint = methods["get"]
        content = endpoint["responses"]["200"].get("content", {})
        schema = content.get("application/json", {}).get("schema", {})
        if schema.get("type") != "array":
            continue
        names = {param["name"] for param in endpoint["parameters"]}
        assert {"limit", "q"} <= names and names & {"before", "offset"}, path


async def test_member_filter_and_empty_page(team_with_member, admin_client, test_user):
    url = f"/api/v1/teams/{team_with_member['id']}/"
    for path in (url, url + "members"):
        body = ok(await admin_client.get(path + "?limit=1&role=employee&q=TEST.COM"))
        assert body["members"][0]["user"]["email"] == test_user["email"]
        assert ok(await admin_client.get(path + "?offset=1"))["members"] == []
        assert ok(await admin_client.get(path + "?role=manager"))["members"] == []
        assert (await admin_client.get(path + "?limit=201")).status_code == 422


async def test_transition_visibility_before_limit(workflow):
    w = workflow
    path = w.base + "/stage"
    rows = ok(await w.client.get(path + "?stage_type=MIDDLE&q=WoRk", headers=w.employee))
    assert [s["name"] for s in rows["stages"]] == ["Work"]
    assert ok(await w.client.get(path + "?offset=300", headers=w.employee))["stages"] == []
    for user in [w.employee, w.admin]:
        board = ok(await w.client.get(path + "/board", headers=user))
        url = path + "/transitions"
        page = ok(await w.client.get(url + "?limit=6&offset=2", headers=user))
        assert page["transitions"] == board["transitions"][2:8]
        end = w.stages[-1]["id"]
        links = ok(await w.client.get(url + f"?to_stage_id={end}&q=work", headers=user))
        if user == w.employee:
            assert links["transitions"] == []
        else:
            assert len(links["transitions"]) == 1
            assert links["transitions"][0]["requires_privilege"] is True


async def test_workflow_editor_gets_complete_configuration(workflow):
    w = workflow
    path = w.base + "/stage"
    for i in range(16):
        ok(await w.client.post(path + "/create-stage", headers=w.manager,
                               json={"name": f"Step {i}"}), 201)

    board = ok(await w.client.get(path + "/board", headers=w.manager))
    assert len(board["stages"]) == 21
    ids = [s["id"] for s in board["stages"]]
    stages = ok(await w.client.get(path, headers=w.manager))["stages"]
    assert stages == board["stages"]
    assert ok(await w.client.get(path + "?limit=20", headers=w.manager))["stages"] == stages[:20]

    pairs = list(zip(ids, ids[1:])) + list(zip(ids[1:], ids)) + [(ids[0], ids[2])]
    transitions = [dict(from_stage_id=a, to_stage_id=b, requires_privilege=False) for a, b in pairs]
    url = path + "/transitions"
    saved = ok(await w.client.put(url, headers=w.manager, json={"transitions": transitions}))
    listed = ok(await w.client.get(url, headers=w.manager))
    assert len(listed["transitions"]) == 41
    assert listed == saved
    assert ok(await w.client.get(url + "?limit=20", headers=w.manager))["transitions"] == listed["transitions"][:20]
    assert ok(await w.client.put(url, headers=w.manager, json={"transitions": listed["transitions"]})) == saved

    incomplete = [edge for edge in listed["transitions"]
                  if (edge["from_stage_id"], edge["to_stage_id"]) != (ids[-2], ids[-1])]
    response = await w.client.put(url, headers=w.manager, json={"transitions": incomplete})
    assert response.status_code == 422
    assert response.json()["detail"] == f"Missing primary transition {ids[-2]} -> {ids[-1]} (positions 19 -> 20)"
    assert ok(await w.client.get(url, headers=w.manager)) == saved

    for endpoint in (path, url):
        assert (await w.client.get(endpoint + "?limit=201", headers=w.manager)).status_code == 422


async def test_calendar_combined_page(workflow):
    w = workflow
    task = await new_task(w)
    data = {
        "title": "Task planning",
        "description": "Review",
        "start_time": "2030-01-01T08:00:00Z",
        "end_time": "2030-01-01T09:00:00Z",
    }
    ok(await w.client.post(w.base + "/meeting", json=data, headers=w.admin), 201)
    path = "/api/v1/calendar?start_date=2030-01-01&q=task&limit=1"
    first = ok(await w.client.get(path, headers=w.employee))
    assert first[0]["events"][0]["type"] == "meeting"
    second = ok(await w.client.get(path + "&offset=1", headers=w.employee))
    assert second[0]["events"][0]["id"] == task["id"]
    assert second == ok(await w.client.get(path + "&event_type=task", headers=w.employee))
    assert ok(await w.client.get(path, headers=w.outsider)) == []


async def test_notes_history_and_report_queries(workflow):
    w = workflow
    task = await new_task(w, comment="Waiting")
    path = f"{w.base}/tasks/{task['id']}"
    ok(await stage(w, task["id"], w.stages[1]["id"]))
    events = ok(await w.client.get(path + "/transactions?q=work&limit=1", headers=w.manager))
    assert len(events) == 1
    assert ok(await w.client.get(path + "/transactions?q=missing", headers=w.manager)) == []
    assert ok(await w.client.get(path + "/latest-comments?q=wait", headers=w.manager))[0]["text"] == "Waiting"
    assert (await w.client.get(path + "/return-reasons?limit=4", headers=w.manager)).status_code == 422
    for url in (path + "/history", w.base + "/audit", w.base + "/notifications"):
        items = ok(
            await w.client.get(
                url + f"?q=created&author_id={w.ids.admin}&limit=1",
                headers=w.employee if url.endswith("notifications") else w.admin,
            )
        )
        assert len(items) == 1
    report = w.base + "/reports/workload?q=task&limit=1"
    assert ok(await w.client.get(report, headers=w.admin))[0]["active"] == 1
    assert ok(await w.client.get(report + "&offset=1", headers=w.admin)) == []


async def test_profile_and_admin_membership_paging(admin_client, team):
    ok(await admin_client.post("/api/users/join-team", params={"invite_code": team["invite_code"]}), 201)
    for endpoint, field in [("/api/admin", "team_memberships"), ("/api/users/me", "teams")]:
        assert len(ok(await admin_client.get(endpoint + "?q=TEST&limit=1"))[field]) == 1
        assert ok(await admin_client.get(endpoint + "?offset=1"))[field] == []
        assert ok(await admin_client.get(endpoint + "?q=absent"))[field] == []
