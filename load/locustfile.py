"""Read-only scenario against a disposable team. Supply an existing API token."""
import os

from locust import HttpUser, between, task


class BoardUser(HttpUser):
    wait_time = between(0.1, 0.4)

    def on_start(self):
        self.client.headers["Authorization"] = "Bearer " + os.environ["LOAD_TOKEN"]
        self.path = "/api/v1/teams/" + str(int(os.environ["LOAD_TEAM_ID"]))

    @task(3)
    def tasks_page(self):
        with self.client.get(self.path + "/tasks?limit=30", name="tasks", catch_response=True) as r:
            if r.status_code != 200 or not isinstance(r.json(), list):
                r.failure("Expected a task page")

    @task
    def profile(self):
        self.client.get("/api/v1/users/me", name="profile")
