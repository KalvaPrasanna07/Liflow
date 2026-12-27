import io
import json
from datetime import datetime, timedelta, timezone
from urllib.error import URLError
from zoneinfo import ZoneInfo

import app as app_module
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app import DailyStreak, FocusSession, Goal, Notification, ScheduleChangeProposal, SessionLocal, Task, TaskHistory, UserProfile, app, migrate_legacy_roles, streak_totals


client = TestClient(app)


@pytest.fixture(autouse=True)
def disable_external_gemini(monkeypatch):
    monkeypatch.setattr(app_module.settings, "gemini_api_key", "")


@pytest.mark.parametrize("origin", ["http://localhost:5173", "https://liflowai.vercel.app"])
def test_cors_preflight_allows_frontend_origins(origin):
    response = client.options(
        "/api/auth/login",
        headers={
            "Origin": origin,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "authorization,content-type",
        },
    )
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == origin
    assert response.headers["access-control-allow-credentials"] == "true"


def register_user(suffix: str):
    response = client.post("/api/auth/register", json={
        "name": f"Test {suffix}",
        "email": f"{suffix}@example.com",
        "password": "SecurePass123",
        "primaryRole": "STUDENT",
    })
    assert response.status_code == 201
    return response.json()


def auth_headers(token: str):
    return {"Authorization": f"Bearer {token}"}


def test_registration_requires_only_four_fields_and_rejects_missing_role():
    email = f"simplified_{datetime.now().timestamp()}@example.com"
    response = client.post("/api/auth/register", json={
        "name": "Simple User",
        "email": email,
        "password": "SecurePass123",
        "primaryRole": "OTHER",
    })
    assert response.status_code == 201
    profile = client.get("/api/me", headers=auth_headers(response.json()["accessToken"])).json()["profile"]
    assert profile["primaryRole"] == "OTHER"
    assert profile["additionalRoles"] == []
    assert profile["ageRange"] is None
    assert profile["wakeTime"] is None

    missing_role = client.post("/api/auth/register", json={
        "name": "Missing Role",
        "email": f"missing_role_{datetime.now().timestamp()}@example.com",
        "password": "SecurePass123",
    })
    assert missing_role.status_code == 422


def test_registration_task_and_planner():
    suffix = f"fastapi_{datetime.now().timestamp()}"
    auth = register_user(suffix)
    headers = auth_headers(auth["accessToken"])

    task = client.post("/api/tasks", headers=headers, json={
        "title": "Prepare milestone",
        "priority": "HIGH",
        "estimatedMinutes": 45,
        "deadline": (datetime.now(timezone.utc) + timedelta(days=2)).isoformat(),
    })
    assert task.status_code == 201
    assert task.json()["title"] == "Prepare milestone"

    date = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    plan = client.get(f"/api/planner/{date}", headers=headers)
    assert plan.status_code == 200
    assert len(plan.json()["blocks"]) >= 1


@pytest.mark.parametrize(("role", "category"), [
    ("STUDENT", "EDUCATION"),
    ("WORKING_PROFESSIONAL", "WORK"),
    ("HOMEMAKER", "HOUSEHOLD"),
    ("OTHER", "OTHER"),
])
def test_registration_and_dashboard_support_all_primary_roles(role, category):
    auth = client.post("/api/auth/register", json={
        "name": f"Role {role}",
        "email": f"role_{role.lower()}_{datetime.now().timestamp()}@example.com",
        "password": "SecurePass123",
        "primaryRole": role,
        "workingDays": ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday"],
        "availableHours": "5",
        "preferredTime": "Morning",
    })
    assert auth.status_code == 201
    headers = auth_headers(auth.json()["accessToken"])
    profile = client.get("/api/me", headers=headers).json()["profile"]
    assert profile["primaryRole"] == role
    assert profile["additionalRoles"] == []
    task = client.post("/api/tasks", headers=headers, json={"title": "Role task", "category": category})
    assert task.status_code == 201
    dashboard_data = client.get("/api/dashboard", headers=headers).json()
    assert dashboard_data["profileRoles"]["primary"] == role
    assert dashboard_data["importantTasks"][0]["title"] == "Role task"
    assert dashboard_data["recommendations"][0]["title"]
    selected_day = datetime.now(timezone.utc).date() + timedelta(days=1)
    plan = client.get(f"/api/planner/{selected_day.isoformat()}", headers=headers)
    assert plan.status_code == 200
    assert any(block.get("taskId") == task.json()["id"] for block in plan.json()["blocks"])
    goal = client.post("/api/goals", headers=headers, json={"title": "Role goal"})
    assert goal.status_code == 201
    assistant_action = client.post("/api/ai/chat", headers=headers, json={"message": "Complete Role task"})
    assert assistant_action.status_code == 200
    assert assistant_action.json()["action"]["type"] == "TASK_COMPLETED"


def test_role_switch_preserves_tasks_and_schedules_routines_for_active_roles():
    auth = register_user(f"role_switch_{datetime.now().timestamp()}")
    headers = auth_headers(auth["accessToken"])
    selected_day = datetime.now(timezone.utc).date() + timedelta(days=2)
    weekdays = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
    profile = client.patch("/api/me", headers=headers, json={"profile": {
        "primaryRole": "HOMEMAKER",
        "additionalRoles": ["STUDENT", "STUDENT"],
        "availableHours": "4",
        "preferredTime": "Morning",
        "dailyRoutines": [{
            "title": "School pickup",
            "startTime": "10:00",
            "endTime": "10:45",
            "days": [weekdays[selected_day.weekday()]],
            "category": "FAMILY",
            "role": "HOMEMAKER",
        }, {
            "title": "Inactive job search routine",
            "startTime": "13:00",
            "endTime": "13:30",
            "days": [weekdays[selected_day.weekday()]],
            "category": "EDUCATION",
            "role": "OTHER",
        }],
    }})
    assert profile.status_code == 200
    task = client.post("/api/tasks", headers=headers, json={
        "title": "Finish client project",
        "category": "WORK",
        "estimatedMinutes": 30,
    }).json()
    plan = client.get(f"/api/planner/{selected_day.isoformat()}", headers=headers)
    assert plan.status_code == 200
    routine = next(block for block in plan.json()["blocks"] if block["title"] == "School pickup")
    assert not any(block["title"] == "Inactive job search routine" for block in plan.json()["blocks"])
    task_block = next(block for block in plan.json()["blocks"] if block.get("taskId") == task["id"])
    task_start = datetime.fromisoformat(task_block["startAt"])
    task_end = datetime.fromisoformat(task_block["endAt"])
    routine_start = datetime.fromisoformat(routine["startAt"])
    routine_end = datetime.fromisoformat(routine["endAt"])
    assert task_end <= routine_start or task_start >= routine_end

    changed = client.patch("/api/me", headers=headers, json={"profile": {
        "primaryRole": "OTHER",
        "additionalRoles": ["HOMEMAKER", "STUDENT"],
    }})
    assert changed.status_code == 200
    saved_profile = client.get("/api/me", headers=headers).json()["profile"]
    assert saved_profile["primaryRole"] == "OTHER"
    assert saved_profile["additionalRoles"] == ["HOMEMAKER", "STUDENT"]
    assert any(item["id"] == task["id"] for item in client.get("/api/tasks", headers=headers).json())
    updated_plan = client.get(f"/api/planner/{selected_day.isoformat()}", headers=headers)
    assert updated_plan.status_code == 200
    assert any(block.get("taskId") == task["id"] for block in updated_plan.json()["blocks"])
    dashboard_data = client.get("/api/dashboard", headers=headers).json()
    assert dashboard_data["profileRoles"]["primary"] == "OTHER"
    assert dashboard_data["profileRoles"]["additional"] == ["HOMEMAKER", "STUDENT"]


def test_role_validation_and_legacy_student_alias():
    auth = client.post("/api/auth/register", json={
        "name": "Legacy role",
        "email": f"legacy_role_{datetime.now().timestamp()}@example.com",
        "password": "SecurePass123",
        "userType": "COLLEGE_STUDENT",
    })
    assert auth.status_code == 201
    headers = auth_headers(auth.json()["accessToken"])
    saved_profile = client.get("/api/me", headers=headers).json()["profile"]
    assert saved_profile["primaryRole"] == "STUDENT"
    assert saved_profile["userType"] == "COLLEGE_STUDENT"
    invalid = client.patch("/api/me", headers=headers, json={"profile": {"primaryRole": "UNSUPPORTED_ROLE"}})
    assert invalid.status_code == 422
    unsupported = client.post("/api/auth/register", json={
        "name": "Unsupported role",
        "email": f"unsupported_role_{datetime.now().timestamp()}@example.com",
        "password": "SecurePass123",
        "primaryRole": "FREELANCER",
    })
    assert unsupported.status_code == 422


def test_legacy_unsupported_roles_migrate_to_other_without_losing_details():
    auth = register_user(f"legacy_migrate_{datetime.now().timestamp()}")
    headers = auth_headers(auth["accessToken"])
    with SessionLocal() as db:
        profile = db.scalar(select(UserProfile).where(UserProfile.user_id == auth["user"]["id"]))
        profile.user_type = "FREELANCER"
        profile.additional_roles = json.dumps(["JOB_SEEKER", "HOMEMAKER"])
        profile.role_details = json.dumps({
            "FREELANCER": {"clientProjects": "Keep this detail"},
            "HOMEMAKER": {"householdResponsibilities": "Keep this too"},
        })
        profile.daily_routines = json.dumps([{
            "title": "Legacy routine",
            "startTime": "10:00",
            "endTime": "11:00",
            "days": ["Monday"],
            "category": "OTHER",
            "role": "JOB_SEEKER",
        }])
        db.commit()
    migrate_legacy_roles()
    saved = client.get("/api/me", headers=headers).json()["profile"]
    assert saved["primaryRole"] == "OTHER"
    assert saved["additionalRoles"] == ["HOMEMAKER"]
    assert saved["roleDetails"]["OTHER"]["clientProjects"] == "Keep this detail"
    assert saved["roleDetails"]["HOMEMAKER"]["householdResponsibilities"] == "Keep this too"
    assert saved["dailyRoutines"][0]["role"] == "OTHER"


def test_registration_saves_multiple_roles_and_custom_task_categories():
    auth = client.post("/api/auth/register", json={
        "name": "Multi-role",
        "email": f"multi_role_{datetime.now().timestamp()}@example.com",
        "password": "SecurePass123",
        "primaryRole": "WORKING_PROFESSIONAL",
        "additionalRoles": ["STUDENT", "HOMEMAKER", "OTHER"],
        "roleDetails": {
            "STUDENT": {"course": "Statistics"},
            "WORKING_PROFESSIONAL": {"jobTitle": "Engineer"},
        },
    })
    assert auth.status_code == 201
    headers = auth_headers(auth.json()["accessToken"])
    profile = client.get("/api/me", headers=headers).json()["profile"]
    assert profile["primaryRole"] == "WORKING_PROFESSIONAL"
    assert profile["additionalRoles"] == ["STUDENT", "HOMEMAKER", "OTHER"]
    assert profile["roleDetails"]["STUDENT"]["course"] == "Statistics"
    custom_task = client.post("/api/tasks", headers=headers, json={
        "title": "Community event",
        "category": "Volunteering",
    })
    assert custom_task.status_code == 201
    assert custom_task.json()["category"] == "Volunteering"


def test_profile_rejects_invalid_regular_routines():
    auth = register_user(f"invalid_routine_{datetime.now().timestamp()}")
    headers = auth_headers(auth["accessToken"])
    invalid_days = client.patch("/api/me", headers=headers, json={"profile": {
        "dailyRoutines": [{
            "title": "Invalid day",
            "startTime": "10:00",
            "endTime": "11:00",
            "days": ["Funday"],
        }],
    }})
    assert invalid_days.status_code == 422
    invalid_time = client.patch("/api/me", headers=headers, json={"profile": {
        "dailyRoutines": [{
            "title": "Invalid time",
            "startTime": "11:00",
            "endTime": "10:00",
            "days": ["Monday"],
        }],
    }})
    assert invalid_time.status_code == 422


def test_role_dashboard_recommendations_use_actual_postponement_history():
    auth = register_user(f"role_history_{datetime.now().timestamp()}")
    headers = auth_headers(auth["accessToken"])
    task = client.post("/api/tasks", headers=headers, json={
        "title": "Practice algebra",
        "category": "EDUCATION",
    }).json()
    with SessionLocal() as db:
        for days_ago in (2, 1):
            db.add(TaskHistory(
                task_id=task["id"],
                action="POSTPONED",
                details="Deadline moved",
                created_at=datetime.now(timezone.utc) - timedelta(days=days_ago),
            ))
        db.commit()
    result = client.get("/api/dashboard", headers=headers)
    assert result.status_code == 200
    suggestion = result.json()["recommendations"][0]
    assert suggestion["title"] == "Make study easier"
    assert "Practice algebra" in suggestion["message"]
    assert "2 times in the last 90 days" in suggestion["message"]


def test_planner_uses_profile_hours_and_lists_tasks_that_do_not_fit():
    auth = register_user(f"profile_plan_{datetime.now().timestamp()}")
    headers = auth_headers(auth["accessToken"])
    updated = client.patch("/api/me", headers=headers, json={"profile": {
        "wakeTime": "10:00",
        "sleepTime": "12:00",
        "availableHours": "1",
        "preferredTime": "Morning",
    }})
    assert updated.status_code == 200
    short_task = client.post("/api/tasks", headers=headers, json={
        "title": "Short study session",
        "estimatedMinutes": 30,
    }).json()
    long_task = client.post("/api/tasks", headers=headers, json={
        "title": "Long study session",
        "estimatedMinutes": 35,
    }).json()

    date = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    plan = client.get(f"/api/planner/{date}", headers=headers).json()
    task_blocks = [block for block in plan["blocks"] if block["type"] == "TASK"]
    assert [block["taskId"] for block in task_blocks] == [short_task["id"]]
    assert datetime.fromisoformat(task_blocks[0]["startAt"]).hour == 10
    assert plan["unscheduledTasks"] == [{
        "taskId": long_task["id"],
        "title": long_task["title"],
        "reason": "It does not fit within the free hours set in your profile.",
    }]


def test_planner_keeps_scheduled_tasks_clear_of_fixed_commitments():
    auth = register_user(f"commitment_plan_{datetime.now().timestamp()}")
    headers = auth_headers(auth["accessToken"])
    updated = client.patch("/api/me", headers=headers, json={"profile": {
        "wakeTime": "09:00",
        "sleepTime": "12:00",
        "availableHours": "3",
        "preferredTime": "Morning",
    }})
    assert updated.status_code == 200
    date = "2031-01-15"
    client.post("/api/commitments", headers=headers, json={
        "title": "Class",
        "startAt": f"{date}T10:00:00+00:00",
        "endAt": f"{date}T11:00:00+00:00",
    })
    for title in ("Read chapter", "Practice questions"):
        created = client.post("/api/tasks", headers=headers, json={
            "title": title,
            "estimatedMinutes": 30,
        })
        assert created.status_code == 201

    plan = client.get(f"/api/planner/{date}", headers=headers).json()
    task_blocks = [block for block in plan["blocks"] if block["type"] == "TASK"]
    assert len(task_blocks) == 2
    commitment_start = datetime.fromisoformat(f"{date}T10:00:00+00:00")
    commitment_end = datetime.fromisoformat(f"{date}T11:00:00+00:00")
    for block in task_blocks:
        start = datetime.fromisoformat(block["startAt"]).replace(tzinfo=timezone.utc)
        end = datetime.fromisoformat(block["endAt"]).replace(tzinfo=timezone.utc)
        assert end <= commitment_start or start >= commitment_end
    assert plan["unscheduledTasks"] == []


def test_weekly_planner_distributes_tasks_across_days_without_duplicates():
    auth = register_user(f"weekly_plan_{datetime.now().timestamp()}")
    headers = auth_headers(auth["accessToken"])
    for index in range(3):
        client.post("/api/tasks", headers=headers, json={
            "title": f"Weekly task {index}",
            "estimatedMinutes": 30,
        })
    start = "2031-03-03"
    weekly = client.get(f"/api/weekly/{start}", headers=headers)
    assert weekly.status_code == 200
    plans = weekly.json()
    assert len(plans) == 7
    task_appearances = {}
    for item in plans:
        for block in item["plan"]["blocks"]:
            if block["type"] == "TASK" and block.get("taskId"):
                task_appearances.setdefault(block["taskId"], []).append(item["date"])
    assert all(len(dates) == 1 for dates in task_appearances.values())


def test_day_planner_proposal_edit_confirmation_and_persistence():
    auth = register_user(f"day_planner_{datetime.now().timestamp()}")
    headers = auth_headers(auth["accessToken"])
    task = client.post("/api/tasks", headers=headers, json={
        "title": "Proposal task",
        "estimatedMinutes": 45,
        "priority": "HIGH",
    }).json()
    date = "2031-03-05"
    proposal = client.get(f"/api/day-planner/{date}", headers=headers)
    assert proposal.status_code == 200
    assert proposal.json()["status"] == "PROPOSED"
    assert any(block["taskId"] == task["id"] for block in proposal.json()["blocks"])
    task_block = next(block for block in proposal.json()["blocks"] if block["taskId"] == task["id"])

    edited = client.patch(
        f"/api/day-planner/{date}/blocks/{task_block['id']}",
        headers=headers,
        json={"durationMinutes": 60},
    )
    assert edited.status_code == 200
    assert edited.json()["status"] == "PROPOSED"
    edited_block = next(block for block in edited.json()["blocks"] if block["taskId"] == task["id"])
    assert (
        datetime.fromisoformat(edited_block["endAt"]) -
        datetime.fromisoformat(edited_block["startAt"])
    ).total_seconds() == 3600

    confirmed = client.post(f"/api/day-planner/{date}/confirm", headers=headers)
    assert confirmed.status_code == 200
    assert confirmed.json()["status"] == "CONFIRMED"
    refreshed = client.get(f"/api/day-planner/{date}", headers=headers)
    assert refreshed.status_code == 200
    assert refreshed.json()["status"] == "CONFIRMED"
    saved_plan = client.get(f"/api/planner/{date}", headers=headers).json()
    assert any(block["taskId"] == task["id"] for block in saved_plan["blocks"])


def test_day_planner_natural_request_changes_proposal():
    auth = register_user(f"day_request_{datetime.now().timestamp()}")
    headers = auth_headers(auth["accessToken"])
    client.post("/api/tasks", headers=headers, json={
        "title": "Evening task",
        "estimatedMinutes": 60,
        "priority": "HIGH",
    })
    date = "2031-03-06"
    client.get(f"/api/day-planner/{date}", headers=headers)
    response = client.post(f"/api/day-planner/{date}/request", headers=headers, json={
        "message": "Keep my evening free",
    })
    assert response.status_code == 200
    assert "5 pm" in response.json()["explanation"].lower()
    assert all(
        block["type"] == "COMMITMENT"
        or datetime.fromisoformat(block["startAt"]).hour < 17
        for block in response.json()["blocks"]
    )


def test_completed_task_is_removed_from_saved_plan_and_commitment_can_be_updated():
    auth = register_user(f"task_lifecycle_{datetime.now().timestamp()}")
    headers = auth_headers(auth["accessToken"])
    date = "2031-03-04"
    task = client.post("/api/tasks", headers=headers, json={"title": "Finish early", "estimatedMinutes": 30}).json()
    original = client.get(f"/api/planner/{date}", headers=headers).json()
    assert any(block["taskId"] == task["id"] for block in original["blocks"])
    client.patch(f"/api/tasks/{task['id']}", headers=headers, json={"completed": True})
    refreshed = client.get(f"/api/planner/{date}?refresh=true", headers=headers).json()
    assert all(block.get("taskId") != task["id"] for block in refreshed["blocks"])

    commitment = client.post("/api/commitments", headers=headers, json={
        "title": "Class",
        "startAt": f"{date}T10:00:00+00:00",
        "endAt": f"{date}T11:00:00+00:00",
    }).json()
    updated = client.patch(f"/api/commitments/{commitment['id']}", headers=headers, json={
        "title": "Updated class",
        "startAt": f"{date}T12:00:00+00:00",
        "endAt": f"{date}T13:00:00+00:00",
    })
    assert updated.status_code == 200
    assert updated.json()["title"] == "Updated class"
    assert client.delete(f"/api/commitments/{commitment['id']}", headers=headers).status_code == 204


def test_adaptive_schedule_preview_waits_for_acceptance_and_persists():
    auth = register_user(f"adapt_plan_{datetime.now().timestamp()}")
    headers = auth_headers(auth["accessToken"])
    task = client.post("/api/tasks", headers=headers, json={
        "title": "Review notes",
        "estimatedMinutes": 30,
    }).json()
    date = "2031-02-10"
    original = client.get(f"/api/planner/{date}", headers=headers).json()
    original_task = next(block for block in original["blocks"] if block["taskId"] == task["id"])

    preview = client.post(f"/api/planner/{date}/adapt", headers=headers, json={
        "taskId": task["id"],
        "newStartAt": f"{date}T11:00:00",
        "reason": "I have a class in the morning",
    })
    assert preview.status_code == 201
    proposal = preview.json()
    assert proposal["status"] == "PENDING"
    changed = next(block for block in proposal["blocks"] if block["taskId"] == task["id"])
    assert changed["startAt"] != original_task["startAt"]

    pending_plan = client.get(f"/api/planner/{date}", headers=headers).json()
    assert next(block for block in pending_plan["blocks"] if block["taskId"] == task["id"])["startAt"] == original_task["startAt"]
    assert pending_plan["pendingProposal"]["id"] == proposal["id"]

    accepted = client.post(f"/api/planner/{date}/proposals/{proposal['id']}/accept", headers=headers)
    assert accepted.status_code == 200
    assert accepted.json()["status"] == "ACCEPTED"
    saved_plan = client.get(f"/api/planner/{date}", headers=headers).json()
    saved_task = next(block for block in saved_plan["blocks"] if block["taskId"] == task["id"])
    assert saved_task["startAt"] == changed["startAt"]
    assert saved_plan["status"] == "ADAPTED"
    with SessionLocal() as db:
        saved_proposal = db.get(ScheduleChangeProposal, proposal["id"])
    assert saved_proposal is not None and saved_proposal.status == "ACCEPTED"


def test_rejecting_schedule_preview_keeps_the_current_plan():
    auth = register_user(f"reject_adapt_{datetime.now().timestamp()}")
    headers = auth_headers(auth["accessToken"])
    task = client.post("/api/tasks", headers=headers, json={"title": "Read notes"}).json()
    date = "2031-02-11"
    original = client.get(f"/api/planner/{date}", headers=headers).json()
    original_task = next(block for block in original["blocks"] if block["taskId"] == task["id"])
    proposal = client.post(f"/api/planner/{date}/adapt", headers=headers, json={
        "taskId": task["id"],
        "newStartAt": f"{date}T12:00:00",
    }).json()

    rejected = client.post(f"/api/planner/{date}/proposals/{proposal['id']}/reject", headers=headers)
    assert rejected.status_code == 200
    current_plan = client.get(f"/api/planner/{date}", headers=headers).json()
    current_task = next(block for block in current_plan["blocks"] if block["taskId"] == task["id"])
    assert current_task["startAt"] == original_task["startAt"]
    assert current_plan["pendingProposal"] is None


def test_stale_schedule_proposal_is_superseded_and_user_scoped():
    auth = register_user(f"stale_adapt_{datetime.now().timestamp()}")
    other_auth = register_user(f"other_adapt_{datetime.now().timestamp()}")
    headers = auth_headers(auth["accessToken"])
    other_headers = auth_headers(other_auth["accessToken"])
    task = client.post("/api/tasks", headers=headers, json={"title": "Plan a review"}).json()
    date = "2031-02-12"
    client.get(f"/api/planner/{date}", headers=headers)
    proposal = client.post(f"/api/planner/{date}/adapt", headers=headers, json={
        "taskId": task["id"],
        "newStartAt": f"{date}T12:00:00",
    }).json()

    cross_user = client.post(f"/api/planner/{date}/proposals/{proposal['id']}/accept", headers=other_headers)
    assert cross_user.status_code == 404
    refreshed = client.get(f"/api/planner/{date}?refresh=true", headers=headers)
    assert refreshed.status_code == 200
    stale_acceptance = client.post(f"/api/planner/{date}/proposals/{proposal['id']}/accept", headers=headers)
    assert stale_acceptance.status_code == 409
    with SessionLocal() as db:
        saved_proposal = db.get(ScheduleChangeProposal, proposal["id"])
    assert saved_proposal is not None and saved_proposal.status == "SUPERSEDED"


def test_due_reminders_use_profile_timezone_quiet_hours_and_deduplication():
    auth = register_user(f"reminders_{datetime.now().timestamp()}")
    headers = auth_headers(auth["accessToken"])
    user_zone = ZoneInfo("America/Los_Angeles")
    local_now = datetime.now(user_zone)
    current_minute = local_now.hour * 60 + local_now.minute
    quiet_start = (current_minute - 1) % (24 * 60)
    quiet_end = (current_minute + 61) % (24 * 60)
    def clock_text(minutes: int) -> str:
        return f"{minutes // 60:02d}:{minutes % 60:02d}"

    updated = client.patch("/api/me", headers=headers, json={"profile": {
        "timeZone": "America/Los_Angeles",
        "quietHoursStart": clock_text(quiet_start),
        "quietHoursEnd": clock_text(quiet_end),
    }})
    assert updated.status_code == 200
    task = client.post("/api/tasks", headers=headers, json={
        "title": "Submit report",
        "deadline": (datetime.now(timezone.utc) + timedelta(minutes=30)).isoformat(),
    }).json()

    quiet_notifications = client.get("/api/notifications", headers=headers).json()["items"]
    assert all(item["title"] != "Task due today" and item["title"] != "Task due tomorrow" for item in quiet_notifications)

    disabled_quiet_hours = client.patch("/api/me", headers=headers, json={"profile": {
        "quietHoursStart": "00:00",
        "quietHoursEnd": "00:00",
    }})
    assert disabled_quiet_hours.status_code == 200
    milestone_due = datetime.now(user_zone).replace(hour=12, minute=0, second=0, microsecond=0) + timedelta(days=1)
    if milestone_due <= datetime.now(user_zone):
        milestone_due += timedelta(days=1)
    exam_due = datetime.now(user_zone).replace(hour=12, minute=0, second=0, microsecond=0) + timedelta(days=7)
    exam = client.post("/api/exams", headers=headers, json={
        "name": "GRE",
        "examDate": exam_due.astimezone(timezone.utc).isoformat(),
    })
    assert exam.status_code == 201
    goal = client.post("/api/goals", headers=headers, json={"title": "Finish exam prep"}).json()
    milestone = client.post(f"/api/goals/{goal['id']}/milestones", headers=headers, json={
        "title": "Review practice test",
        "dueDate": milestone_due.astimezone(timezone.utc).isoformat(),
    })
    assert milestone.status_code == 201
    reminder_time = datetime.now(user_zone)
    due_deadline = datetime.fromisoformat(task["deadline"])
    if due_deadline.tzinfo is None:
        due_deadline = due_deadline.replace(tzinfo=timezone.utc)
    due_local = due_deadline.astimezone(user_zone)
    first_list = client.get("/api/notifications", headers=headers).json()["items"]
    second_list = client.get("/api/notifications", headers=headers).json()["items"]
    due_reminders = [item for item in second_list if "Submit report" in item["message"]]
    assert len(due_reminders) == 1
    expected_title = "Task due today" if due_local.date() == reminder_time.date() else "Task due tomorrow"
    assert due_reminders[0]["title"] == expected_title
    assert any(item["title"] == "Exam coming up" and "GRE" in item["message"] for item in second_list)
    assert any(item["title"] == "Goal step coming up" and "Review practice test" in item["message"] for item in second_list)
    assert len([item for item in first_list if "Submit report" in item["message"]]) == 1
    with SessionLocal() as db:
        saved = db.scalars(select(Notification).where(Notification.user_id == auth["user"]["id"])).all()
    assert len([item for item in saved if item.dedupe_key and item.dedupe_key.startswith("task:")]) == 1
    assert len([item for item in saved if item.dedupe_key and item.dedupe_key.startswith("exam:")]) == 1
    assert len([item for item in saved if item.dedupe_key and item.dedupe_key.startswith("milestone:")]) == 1


def test_notification_center_event_actions_filters_and_user_privacy():
    auth = register_user(f"notification_center_{datetime.now().timestamp()}")
    other = register_user(f"notification_other_{datetime.now().timestamp()}")
    headers = auth_headers(auth["accessToken"])
    other_headers = auth_headers(other["accessToken"])
    client.patch("/api/me", headers=headers, json={"profile": {
        "quietHoursStart": "00:00",
        "quietHoursEnd": "00:00",
    }})

    task = client.post("/api/tasks", headers=headers, json={
        "title": "Notification task",
        "deadline": (datetime.now(timezone.utc) + timedelta(days=1)).isoformat(),
    }).json()
    goal = client.post("/api/goals", headers=headers, json={"title": "Notification goal"}).json()
    milestone = client.post(f"/api/goals/{goal['id']}/milestones", headers=headers, json={
        "title": "Notification milestone",
        "progressValue": 25,
    }).json()
    client.patch(f"/api/milestones/{milestone['id']}", headers=headers, json={"completed": True})

    focus = client.post("/api/focus", headers=headers, json={"minutes": 1}).json()
    with SessionLocal() as db:
        session = db.get(FocusSession, focus["id"])
        session.target_end_at = datetime.now(timezone.utc) - timedelta(minutes=1)
        db.commit()
    assert client.get("/api/focus", headers=headers).json()["status"] == "COMPLETED"

    center = client.get("/api/notifications?category=TASK,GOAL,FOCUS&limit=20", headers=headers)
    assert center.status_code == 200
    payload = center.json()
    assert payload["unreadCount"] >= 3
    assert any(item["category"] == "TASK" and item["referenceId"] == task["id"] for item in payload["items"])
    assert any(item["category"] == "GOAL" and item["referenceId"] == milestone["id"] for item in payload["items"])
    assert any(item["category"] == "FOCUS" and item["referenceId"] == focus["id"] for item in payload["items"])

    item = payload["items"][0]
    assert client.patch(f"/api/notifications/{item['id']}", headers=headers).status_code == 200
    assert client.patch(f"/api/notifications/{item['id']}", headers=other_headers).status_code == 404
    assert client.delete(f"/api/notifications/{item['id']}", headers=other_headers).status_code == 404
    assert client.patch("/api/notifications/read-all", headers=headers).status_code == 200
    assert client.get("/api/notifications?unread=true", headers=headers).json()["unreadCount"] == 0
    assert client.delete("/api/notifications", headers=headers).status_code == 200
    assert client.get("/api/notifications", headers=headers).json()["items"] == []


def test_analytics_postponement_insights_are_explainable_and_user_scoped():
    auth = register_user(f"postpone_insight_{datetime.now().timestamp()}")
    other_auth = register_user(f"other_postpone_{datetime.now().timestamp()}")
    headers = auth_headers(auth["accessToken"])
    other_headers = auth_headers(other_auth["accessToken"])
    task = client.post("/api/tasks", headers=headers, json={"title": "Finish portfolio"}).json()
    other_task = client.post("/api/tasks", headers=other_headers, json={"title": "Private task"}).json()
    with SessionLocal() as db:
        for days_ago in (2, 1):
            db.add(TaskHistory(
                task_id=task["id"],
                action="POSTPONED",
                created_at=datetime.now(timezone.utc) - timedelta(days=days_ago),
            ))
        db.add(TaskHistory(
            task_id=task["id"],
            action="POSTPONED",
            created_at=datetime.now(timezone.utc) - timedelta(days=100),
        ))
        for _ in range(3):
            db.add(TaskHistory(task_id=other_task["id"], action="POSTPONED"))
        db.commit()

    insights = client.get("/api/analytics", headers=headers).json()["postponementInsights"]
    assert len(insights) == 1
    assert insights[0]["taskId"] == task["id"]
    assert insights[0]["count"] == 2
    assert "smaller first step" in insights[0]["message"]
    other_insights = client.get("/api/analytics", headers=other_headers).json()["postponementInsights"]
    assert len(other_insights) == 1
    assert other_insights[0]["taskId"] == other_task["id"]
    assert task["id"] not in {item["taskId"] for item in other_insights}


def test_gate_syllabus_import_uses_official_pdf_topics_and_is_idempotent(monkeypatch):
    auth = register_user(f"gate_syllabus_{datetime.now().timestamp()}")
    headers = auth_headers(auth["accessToken"])
    exam = client.post("/api/exams", headers=headers, json={
        "name": "GATE",
        "year": 2026,
        "stream": "Computer Science",
    }).json()
    mathematics = client.post(f"/api/exams/{exam['id']}/subjects", headers=headers, json={
        "name": "Section 1: Engineering Mathematics",
    }).json()
    completed_topic = client.post(f"/api/exams/subjects/{mathematics['id']}/topics", headers=headers, json={
        "title": "Discrete Mathematics: Sets and relations",
        "status": "COMPLETED",
    }).json()
    official_page = b"""
      <a href="doc/GATE2026_Syllabus/CS_2026_Syllabus.pdf">Computer Science &amp; Information Technology</a>
      <a href="doc/GATE2026_Syllabus/CS_2026_Syllabus.pdf">CS</a>
      <a href="https://not-official.example/CS_2026_Syllabus.pdf">CS</a>
    """
    paper_pdf = b"official-paper-pdf"
    aptitude_pdf = b"official-aptitude-pdf"

    def fake_urlopen(request, timeout):
        assert timeout == 12
        url = request.full_url
        if url == app_module.GATE_SYLLABUS_PAGE:
            return io.BytesIO(official_page)
        if url.endswith("/CS_2026_Syllabus.pdf"):
            return io.BytesIO(paper_pdf)
        if url.endswith("/GA_2026_Syllabus.pdf"):
            return io.BytesIO(aptitude_pdf)
        raise AssertionError(f"Unexpected official-syllabus URL: {url}")

    paper_text = """GATE 2026
Section 1: Engineering Mathematics
Discrete Mathematics: Sets and relations. Graphs: connectivity and paths.
Section 2: Digital Logic
Boolean algebra. Number representations.
"""
    aptitude_text = """GATE 2026
GA General Aptitude
Verbal Aptitude
Basic vocabulary: words and meanings.
Quantitative Aptitude
Rates and percentages.
"""
    monkeypatch.setattr(app_module.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(
        app_module,
        "extract_official_pdf_text",
        lambda content: paper_text if content == paper_pdf else aptitude_text,
    )

    first = client.post(f"/api/exams/{exam['id']}/retrieve-syllabus", headers=headers)
    assert first.status_code == 200
    assert first.json()["status"] == "EXTRACTED"
    assert first.json()["topicsAdded"] >= 5
    listed = next(item for item in client.get("/api/exams", headers=headers).json() if item["id"] == exam["id"])
    mathematics = next(subject for subject in listed["subjects"] if subject["name"] == "Section 1: Engineering Mathematics")
    preserved = next(topic for topic in mathematics["topics"] if topic["id"] == completed_topic["id"])
    assert preserved["status"] == "COMPLETED"
    assert any(subject["name"] == "General Aptitude" for subject in listed["subjects"])

    second = client.post(f"/api/exams/{exam['id']}/retrieve-syllabus", headers=headers)
    assert second.status_code == 200
    assert second.json()["topicsAdded"] == 0


def test_manual_syllabus_edit_delete_and_subtopics():
    auth = register_user(f"manual_syllabus_{datetime.now().timestamp()}")
    headers = auth_headers(auth["accessToken"])
    exam = client.post("/api/exams", headers=headers, json={"name": "Custom Exam", "year": 2027}).json()
    subject = client.post(f"/api/exams/{exam['id']}/subjects", headers=headers, json={"name": "Subject"}).json()
    topic = client.post(f"/api/exams/subjects/{subject['id']}/topics", headers=headers, json={"title": "Topic"}).json()
    subtopic = client.post(f"/api/exams/subjects/{subject['id']}/topics", headers=headers, json={
        "title": "Subtopic",
        "parentTopicId": topic["id"],
    }).json()

    edited = client.patch(f"/api/exams/topics/{subtopic['id']}", headers=headers, json={
        "title": "Edited subtopic",
        "status": "REVISION_REQUIRED",
        "orderIndex": 2,
    })
    assert edited.status_code == 200
    assert edited.json()["title"] == "Edited subtopic"
    assert edited.json()["status"] == "REVISION_REQUIRED"

    subject_edit = client.patch(f"/api/exams/subjects/{subject['id']}", headers=headers, json={
        "name": "Edited Subject",
        "orderIndex": 3,
    })
    assert subject_edit.status_code == 200
    assert subject_edit.json()["name"] == "Edited Subject"

    listed = client.get("/api/exams", headers=headers).json()
    saved_exam = next(item for item in listed if item["id"] == exam["id"])
    saved_subject = saved_exam["subjects"][0]
    assert saved_subject["name"] == "Edited Subject"
    assert any(item["parentTopicId"] == topic["id"] for item in saved_subject["topics"])

    assert client.delete(f"/api/exams/topics/{subtopic['id']}", headers=headers).status_code == 204
    assert client.delete(f"/api/exams/subjects/{subject['id']}", headers=headers).status_code == 204
    listed = client.get("/api/exams", headers=headers).json()
    assert all(item["id"] != subject["id"] for item in listed[0]["subjects"])


def test_exam_study_plan_uses_saved_topics_local_days_and_completion_state():
    auth = register_user(f"exam_plan_{datetime.now().timestamp()}")
    other_auth = register_user(f"other_exam_plan_{datetime.now().timestamp()}")
    headers = auth_headers(auth["accessToken"])
    other_headers = auth_headers(other_auth["accessToken"])
    profile = client.patch("/api/me", headers=headers, json={"profile": {
        "timeZone": "America/Los_Angeles",
        "restDays": json.dumps([None, (datetime.now(ZoneInfo("America/Los_Angeles")).date() + timedelta(days=1)).strftime("%A")]),
    }})
    assert profile.status_code == 200
    user_zone = ZoneInfo("America/Los_Angeles")
    exam_day = datetime.now(user_zone).date() + timedelta(days=3)
    exam_date = datetime.combine(exam_day, datetime.min.time().replace(hour=12), tzinfo=user_zone)
    exam = client.post("/api/exams", headers=headers, json={
        "name": "GATE",
        "year": 2026,
        "examDate": exam_date.astimezone(timezone.utc).isoformat(),
    }).json()
    subject = client.post(f"/api/exams/{exam['id']}/subjects", headers=headers, json={"name": "Computer Science"}).json()
    topic_payloads = [
        {"title": "Trees", "status": "NOT_STARTED"},
        {"title": "Graphs", "status": "IN_PROGRESS"},
        {"title": "Algorithms", "status": "NOT_STARTED"},
        {"title": "Review calculus", "status": "COMPLETED", "revisionRequested": True},
        {"title": "Linear algebra", "status": "COMPLETED"},
    ]
    for topic in topic_payloads:
        created = client.post(f"/api/exams/subjects/{subject['id']}/topics", headers=headers, json=topic)
        assert created.status_code == 201

    before = client.get(f"/api/exams/{exam['id']}/study-plan", headers=headers).json()
    assert len(before["sessions"]) == 0
    assert len(before["unscheduledTopics"]) == 4
    planned = client.post(f"/api/exams/{exam['id']}/study-plan", headers=headers, json={
        "minutesPerDay": 90,
        "sessionMinutes": 45,
    })
    assert planned.status_code == 200
    plan = planned.json()
    assert plan["newSessions"] == 4
    assert plan["unplannedTopicCount"] == 0
    assert len(plan["sessions"]) == 4
    assert any(session["topicTitle"] == "Review calculus" and session["type"] == "REVISION" for session in plan["sessions"])
    assert all(datetime.fromisoformat(session["scheduledDate"]).date() < exam_day for session in plan["sessions"])
    rest_day = exam_day - timedelta(days=2)
    assert all(datetime.fromisoformat(session["scheduledDate"]).date() != rest_day for session in plan["sessions"])

    first_session = plan["sessions"][0]
    study_day = first_session["scheduledDate"]
    task = client.post("/api/tasks", headers=headers, json={
        "title": "Finish practice questions",
        "category": "EDUCATION",
        "estimatedMinutes": 45,
    }).json()
    day_plan = client.get(f"/api/planner/{study_day}", headers=headers)
    assert day_plan.status_code == 200
    session_block = next(
        block for block in day_plan.json()["blocks"]
        if block.get("studySessionId") == first_session["id"]
    )
    task_block = next(block for block in day_plan.json()["blocks"] if block.get("taskId") == task["id"])
    assert session_block["type"] == "STUDY_SESSION"
    assert session_block["status"] == "PLANNED"
    assert datetime.fromisoformat(task_block["endAt"]) <= datetime.fromisoformat(session_block["startAt"]) or (
        datetime.fromisoformat(task_block["startAt"]) >= datetime.fromisoformat(session_block["endAt"])
    )
    assert client.get(f"/api/planner/{study_day}", headers=headers).json()["blocks"]
    proposal = client.post(f"/api/planner/{study_day}/adapt", headers=headers, json={
        "taskId": task["id"],
        "newStartAt": f"{study_day}T12:00:00Z",
        "reason": "Keep time for study",
    })
    assert proposal.status_code == 201
    accepted = client.post(
        f"/api/planner/{study_day}/proposals/{proposal.json()['id']}/accept",
        headers=headers,
    )
    assert accepted.status_code == 200
    assert any(block.get("studySessionId") == first_session["id"] for block in accepted.json()["blocks"])
    completed = client.patch(f"/api/exam-study-sessions/{first_session['id']}", headers=headers, json={"completed": True})
    assert completed.status_code == 200
    assert completed.json()["status"] == "COMPLETED"
    completed_plan = client.get(f"/api/planner/{study_day}", headers=headers).json()
    assert next(block for block in completed_plan["blocks"] if block.get("studySessionId") == first_session["id"])["status"] == "COMPLETED"
    regenerated = client.post(f"/api/exams/{exam['id']}/study-plan", headers=headers, json={
        "minutesPerDay": 90,
        "sessionMinutes": 45,
    })
    assert regenerated.status_code == 200
    assert regenerated.json()["newSessions"] == 3
    assert sum(session["status"] == "COMPLETED" for session in regenerated.json()["sessions"]) == 1
    assert len(regenerated.json()["sessions"]) == 4
    assert len({session["topicId"] for session in regenerated.json()["sessions"]}) == 4
    assert client.get(f"/api/exams/{exam['id']}/study-plan", headers=other_headers).status_code == 404
    assert client.patch(f"/api/exam-study-sessions/{first_session['id']}", headers=other_headers, json={"completed": True}).status_code == 404


def test_user_data_isolated():
    first = register_user(f"isolated_a_{datetime.now().timestamp()}")
    second = register_user(f"isolated_b_{datetime.now().timestamp()}")
    first_headers = auth_headers(first["accessToken"])
    second_headers = auth_headers(second["accessToken"])

    created = client.post("/api/tasks", headers=first_headers, json={"title": "Private task"})
    assert created.status_code == 201

    first_tasks = client.get("/api/tasks", headers=first_headers)
    second_tasks = client.get("/api/tasks", headers=second_headers)
    assert any(task["title"] == "Private task" for task in first_tasks.json())
    assert all(task["title"] != "Private task" for task in second_tasks.json())


def test_update_clear_goals_focus_exam_and_rewards():
    auth = register_user(f"features_{datetime.now().timestamp()}")
    headers = auth_headers(auth["accessToken"])

    task = client.post("/api/tasks", headers=headers, json={"title": "Reward task", "priority": "HIGH"}).json()
    completed = client.patch(f"/api/tasks/{task['id']}", headers=headers, json={"completed": True})
    assert completed.status_code == 200
    assert completed.json()["completed"] is True

    repeated = client.patch(f"/api/tasks/{task['id']}", headers=headers, json={"completed": True})
    assert repeated.status_code == 200
    journey = client.get("/api/journey", headers=headers)
    assert journey.status_code == 200
    assert journey.json()["points"] == 20

    goal = client.post("/api/goals", headers=headers, json={"title": "Learning goal"}).json()
    milestone = client.post(f"/api/goals/{goal['id']}/milestones", headers=headers, json={"title": "First chapter", "progressValue": 25}).json()
    milestone = client.patch(f"/api/milestones/{milestone['id']}", headers=headers, json={"completed": True}).json()
    assert milestone["completed"] is True

    focus = client.post("/api/focus", headers=headers, json={"minutes": 35}).json()
    with SessionLocal() as db:
        session = db.get(FocusSession, focus["id"])
        session.target_end_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        db.commit()
    expired = client.get("/api/focus", headers=headers)
    assert expired.status_code == 200
    assert expired.json()["status"] == "COMPLETED"
    assert client.get("/api/focus", headers=headers).json() is None
    analytics = client.get("/api/analytics", headers=headers)
    assert analytics.status_code == 200
    assert analytics.json()["todayMinutes"] == 35

    exam = client.post("/api/exams", headers=headers, json={"name": "Test Exam", "year": 2027}).json()
    subject = client.post(f"/api/exams/{exam['id']}/subjects", headers=headers, json={"name": "Test Subject"}).json()
    topic = client.post(f"/api/exams/subjects/{subject['id']}/topics", headers=headers, json={"title": "Test Topic"}).json()
    topic = client.patch(f"/api/exams/topics/{topic['id']}", headers=headers, json={"status": "COMPLETED"}).json()
    assert topic["status"] == "COMPLETED"

    cleared = client.delete("/api/tasks", headers=headers)
    assert cleared.status_code == 200
    assert cleared.json()["cleared"] >= 1


def test_chatbot_milestone_delete_and_focus_restore():
    suffix = f"update_{datetime.now().timestamp()}"
    auth = register_user(suffix)
    headers = auth_headers(auth["accessToken"])

    chat = client.post("/api/ai/chat", headers=headers, json={"message": "Add a task to submit Java project tomorrow"})
    assert chat.status_code == 200
    assert chat.json()["action"]["type"] == "TASK_CREATED"
    task_id = chat.json()["action"]["taskId"]
    assert any(task["id"] == task_id for task in client.get("/api/tasks", headers=headers).json())

    goal = client.post("/api/goals", headers=headers, json={"title": "Ship portfolio"}).json()
    first = client.post(f"/api/goals/{goal['id']}/milestones", headers=headers, json={
        "title": "Design", "description": "Create layouts", "progressValue": 40,
        "dueDate": (datetime.now(timezone.utc) + timedelta(days=5)).isoformat(),
    }).json()
    second = client.post(f"/api/goals/{goal['id']}/milestones", headers=headers, json={
        "title": "Build", "progressValue": 80,
    }).json()
    client.patch(f"/api/milestones/{first['id']}", headers=headers, json={"completed": True})
    client.patch(f"/api/milestones/{second['id']}", headers=headers, json={"completed": True})
    deleted = client.delete(f"/api/milestones/{first['id']}", headers=headers)
    assert deleted.status_code == 204
    updated_goal = client.get("/api/goals", headers=headers).json()[0]
    assert updated_goal["progress"] == 100

    focus = client.post("/api/focus", headers=headers, json={"minutes": 45}).json()
    paused = client.patch(f"/api/focus/{focus['id']}", headers=headers, json={"paused": True})
    assert paused.status_code == 200
    restored = client.post("/api/focus", headers=headers, json={"minutes": 45}).json()
    assert restored["id"] == focus["id"]
    assert restored["paused"] is True


def test_dashboard_unscheduled_chat_and_exam_delete():
    auth = register_user(f"dashboard_{datetime.now().timestamp()}")
    headers = auth_headers(auth["accessToken"])

    task = client.post("/api/tasks", headers=headers, json={"title": "Read chapter"}).json()
    dashboard = client.get("/api/dashboard", headers=headers)
    assert dashboard.status_code == 200
    assert any(item["id"] == task["id"] for item in dashboard.json()["unscheduledTasks"])

    chat = client.post("/api/ai/chat", headers=headers, json={"message": "What should I do today?"})
    assert chat.status_code == 200
    assert "pending" in chat.json()["reply"].lower() or "Read chapter" in chat.json()["reply"]

    exam = client.post("/api/exams", headers=headers, json={"name": "GATE", "year": 2027, "stream": "CSE"}).json()
    deleted = client.delete(f"/api/exams/{exam['id']}", headers=headers)
    assert deleted.status_code == 204
    assert all(item["id"] != exam["id"] for item in client.get("/api/exams", headers=headers).json())


def test_goal_progress_uses_completed_milestone_count():
    auth = register_user(f"goal_progress_{datetime.now().timestamp()}")
    headers = auth_headers(auth["accessToken"])
    goal = client.post("/api/goals", headers=headers, json={"title": "GATE preparation"}).json()
    milestones = [
        client.post(f"/api/goals/{goal['id']}/milestones", headers=headers, json={
            "title": f"Milestone {index}", "progressValue": index * 17,
        }).json()
        for index in range(4)
    ]

    for milestone in milestones[:2]:
        client.patch(f"/api/milestones/{milestone['id']}", headers=headers, json={"completed": True})
    listed_goal = next(item for item in client.get("/api/goals", headers=headers).json() if item["id"] == goal["id"])
    assert listed_goal["progress"] == 50
    with SessionLocal() as db:
        assert db.get(Goal, goal["id"]).progress == 50

    client.patch(f"/api/milestones/{milestones[2]['id']}", headers=headers, json={"completed": True})
    listed_goal = next(item for item in client.get("/api/goals", headers=headers).json() if item["id"] == goal["id"])
    assert listed_goal["progress"] == 75

    added = client.post(f"/api/goals/{goal['id']}/milestones", headers=headers, json={"title": "Final review"}).json()
    listed_goal = next(item for item in client.get("/api/goals", headers=headers).json() if item["id"] == goal["id"])
    assert listed_goal["progress"] == 60

    assert client.delete(f"/api/milestones/{milestones[3]['id']}", headers=headers).status_code == 204
    listed_goal = next(item for item in client.get("/api/goals", headers=headers).json() if item["id"] == goal["id"])
    assert listed_goal["progress"] == 75
    assert added["id"] in {milestone["id"] for milestone in listed_goal["milestones"]}
    with SessionLocal() as db:
        assert db.get(Goal, goal["id"]).progress == 75

    manual_goal = client.post("/api/goals", headers=headers, json={"title": "Manual progress", "progress": 35}).json()
    listed_manual_goal = next(item for item in client.get("/api/goals", headers=headers).json() if item["id"] == manual_goal["id"])
    assert listed_manual_goal["progress"] == 35


def test_clear_tasks_refreshes_active_views_and_preserves_history_and_other_users():
    first = register_user(f"clear_first_{datetime.now().timestamp()}")
    second = register_user(f"clear_second_{datetime.now().timestamp()}")
    first_headers = auth_headers(first["accessToken"])
    second_headers = auth_headers(second["accessToken"])
    first_task = client.post("/api/tasks", headers=first_headers, json={"title": "Clear this task"}).json()
    second_task = client.post("/api/tasks", headers=second_headers, json={"title": "Keep this task"}).json()
    date = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    initial_plan = client.get(f"/api/planner/{date}", headers=first_headers).json()
    assert any(block["taskId"] == first_task["id"] for block in initial_plan["blocks"])

    cleared = client.delete("/api/tasks", headers=first_headers)
    assert cleared.status_code == 200
    assert cleared.json()["cleared"] == 1
    assert client.get("/api/tasks", headers=first_headers).json() == []
    assert [task["id"] for task in client.get("/api/tasks", headers=second_headers).json()] == [second_task["id"]]
    chat = client.post("/api/ai/chat", headers=first_headers, json={"message": "Complete Clear this task"})
    assert chat.status_code == 200
    assert chat.json()["action"] is None
    assert "active task matching that title" in chat.json()["reply"].lower()

    dashboard = client.get("/api/dashboard", headers=first_headers).json()
    assert dashboard["pendingTasks"] == 0
    assert dashboard["completedToday"] == 0
    assert dashboard["importantTasks"] == []
    assert all(item.get("taskId") is None for item in dashboard["schedule"])
    updated_plan = client.get(f"/api/planner/{date}", headers=first_headers).json()
    assert all(block["taskId"] != first_task["id"] for block in updated_plan["blocks"])

    with SessionLocal() as db:
        history = db.scalars(select(TaskHistory).where(TaskHistory.task_id == first_task["id"])).all()
        retained_task = db.get(Task, first_task["id"])
    assert any(entry.action == "CLEARED" for entry in history)
    assert retained_task is not None and retained_task.cleared_at is not None


def test_custom_focus_duration_restores_without_creating_a_second_session():
    auth = register_user(f"focus_duration_{datetime.now().timestamp()}")
    headers = auth_headers(auth["accessToken"])
    started = client.post("/api/focus", headers=headers, json={"minutes": 95})
    assert started.status_code == 201
    session_id = started.json()["id"]
    assert started.json()["minutes"] == 95

    restored = client.get("/api/focus", headers=headers)
    assert restored.status_code == 200
    assert restored.json()["id"] == session_id
    assert restored.json()["minutes"] == 95
    resumed = client.post("/api/focus", headers=headers, json={"minutes": 25}).json()
    assert resumed["id"] == session_id

    paused = client.patch(f"/api/focus/{session_id}", headers=headers, json={"paused": True})
    assert paused.status_code == 200
    paused_seconds = paused.json()["pausedRemainingSeconds"]
    with SessionLocal() as db:
        session = db.get(FocusSession, session_id)
        session.paused_at = datetime.now(timezone.utc) - timedelta(hours=2)
        db.commit()
    restored_paused = client.get("/api/focus", headers=headers).json()
    assert restored_paused["paused"] is True
    assert restored_paused["id"] == session_id
    assert restored_paused["pausedRemainingSeconds"] == paused_seconds
    resumed = client.patch(f"/api/focus/{session_id}", headers=headers, json={"paused": False})
    assert resumed.status_code == 200
    assert resumed.json()["paused"] is False
    resumed_target = datetime.fromisoformat(resumed.json()["targetEndAt"])
    assert (resumed_target - datetime.now(timezone.utc)).total_seconds() >= paused_seconds - 2

    client.post(f"/api/focus/{session_id}/stop", headers=headers, json={"status": "STOPPED", "elapsedMinutes": 0})
    assert client.get("/api/focus", headers=headers).json() is None


def test_registration_persists_onboarding_preferences_and_login_remains_available():
    email = f"onboarding_{datetime.now().timestamp()}@example.com"
    response = client.post("/api/auth/register", json={
        "name": "Onboarding User",
        "email": email,
        "password": "SecurePass123",
        "ageRange": "25_34",
        "primaryRole": "WORKING_PROFESSIONAL",
        "additionalRoles": ["OTHER"],
        "roleDetails": {
            "WORKING_PROFESSIONAL": {"jobTitle": "Engineer"},
            "OTHER": {"personalGoals": "Learn a new skill"},
        },
        "goals": "Improve skills",
        "interests": ["CAREER", "HEALTH"],
        "wakeTime": "06:30",
        "sleepTime": "22:30",
        "planningStyle": "FLEXIBLE",
        "remindersEnabled": False,
    })
    assert response.status_code == 201
    headers = auth_headers(response.json()["accessToken"])
    profile = client.get("/api/me", headers=headers).json()["profile"]
    assert profile["ageRange"] == "25_34"
    assert profile["primaryRole"] == "WORKING_PROFESSIONAL"
    assert profile["additionalRoles"] == ["OTHER"]
    assert profile["roleDetails"]["WORKING_PROFESSIONAL"]["jobTitle"] == "Engineer"
    assert profile["goals"] == "Improve skills"
    assert profile["interests"] == ["CAREER", "HEALTH"]
    assert profile["wakeTime"] == "06:30"
    assert profile["sleepTime"] == "22:30"
    assert profile["planningStyle"] == "FLEXIBLE"
    assert profile["examPreparationVisible"] is False
    assert profile["remindersEnabled"] is False
    updated_profile = client.patch("/api/me", headers=headers, json={"profile": {"dailyTaskTarget": 5}})
    assert updated_profile.status_code == 200
    assert updated_profile.json()["profile"]["dailyTaskTarget"] == 5
    assert client.post("/api/auth/register", json={
        "name": "Duplicate", "email": email, "password": "SecurePass123", "primaryRole": "OTHER",
    }).status_code == 409
    login = client.post("/api/auth/login", json={"email": email, "password": "SecurePass123"})
    assert login.status_code == 200


@pytest.mark.parametrize(("primary_role", "additional_roles", "expected_visible"), [
    ("STUDENT", [], True),
    ("WORKING_PROFESSIONAL", [], False),
    ("OTHER", [], False),
    ("WORKING_PROFESSIONAL", ["STUDENT"], True),
])
def test_exam_preparation_visibility_follows_roles_without_deleting_data(primary_role, additional_roles, expected_visible):
    auth = client.post("/api/auth/register", json={
        "name": "Exam Preferences",
        "email": f"exam_pref_{primary_role}_{datetime.now().timestamp()}@example.com",
        "password": "SecurePass123",
        "primaryRole": primary_role,
        "additionalRoles": additional_roles,
    }).json()
    headers = auth_headers(auth["accessToken"])
    assert client.get("/api/me", headers=headers).json()["profile"]["examPreparationVisible"] is expected_visible
    exam_date = datetime.now(timezone.utc) + timedelta(days=14)
    exam = client.post("/api/exams", headers=headers, json={
        "name": "Existing exam", "examDate": exam_date.isoformat(),
    }).json()
    with SessionLocal() as db:
        db.add(Notification(
            user_id=auth["user"]["id"],
            title="Exam reminder",
            message="Your exam is coming up.",
            dedupe_key=f"exam:test:{exam['id']}",
        ))
        db.commit()
    notifications = client.get("/api/notifications", headers=headers).json()["items"]
    assert any(item["title"] == "Exam reminder" for item in notifications) is expected_visible
    upcoming = client.get("/api/dashboard", headers=headers).json()["upcomingExams"]
    assert any(item["id"] == exam["id"] for item in upcoming) is expected_visible

    updated = client.patch("/api/me", headers=headers, json={"profile": {"primaryRole": "STUDENT"}})
    assert updated.status_code == 200
    assert updated.json()["profile"]["examPreparationVisible"] is True
    assert any(item["id"] == exam["id"] for item in client.get("/api/exams", headers=headers).json())
    assert any(item["title"] == "Exam reminder" for item in client.get("/api/notifications", headers=headers).json()["items"])
    assert any(item["id"] == exam["id"] for item in client.get("/api/dashboard", headers=headers).json()["upcomingExams"])

    updated = client.patch("/api/me", headers=headers, json={"profile": {"primaryRole": "OTHER"}})
    assert updated.status_code == 200
    assert updated.json()["profile"]["examPreparationVisible"] is False
    assert any(item["id"] == exam["id"] for item in client.get("/api/exams", headers=headers).json())
    assert all(item["title"] != "Exam reminder" for item in client.get("/api/notifications", headers=headers).json()["items"])
    assert all(item["id"] != exam["id"] for item in client.get("/api/dashboard", headers=headers).json()["upcomingExams"])


def test_focus_early_stop_uses_server_elapsed_time_and_repeated_stop_is_idempotent():
    auth = register_user(f"focus_actual_{datetime.now().timestamp()}")
    headers = auth_headers(auth["accessToken"])
    started = client.post("/api/focus", headers=headers, json={"minutes": 35}).json()
    now = datetime.now(timezone.utc)
    with SessionLocal() as db:
        session = db.get(FocusSession, started["id"])
        session.started_at = now - timedelta(minutes=2, seconds=10)
        session.target_end_at = now + timedelta(minutes=32, seconds=50)
        db.commit()

    stopped = client.post(f"/api/focus/{started['id']}/stop", headers=headers, json={
        "status": "STOPPED", "elapsedMinutes": 999,
    })
    assert stopped.status_code == 200
    assert stopped.json()["actualMinutes"] == 2
    repeated = client.post(f"/api/focus/{started['id']}/stop", headers=headers, json={"status": "STOPPED"})
    assert repeated.status_code == 200
    assert repeated.json()["actualMinutes"] == 2


def test_streak_totals_count_local_days_once_and_skip_rest_days():
    user_tz = ZoneInfo("Asia/Kolkata")

    def completed_day(day: datetime, row_id: str):
        local_start = day.replace(hour=0, minute=0, second=0, microsecond=0)
        return DailyStreak(
            id=row_id,
            user_id="streak-test",
            date=local_start.astimezone(timezone.utc).replace(tzinfo=None),
            completed=True,
        )

    rows = [
        completed_day(datetime(2026, 1, 3, tzinfo=user_tz), "saturday"),
        completed_day(datetime(2026, 1, 5, tzinfo=user_tz), "monday"),
        completed_day(datetime(2026, 1, 6, tzinfo=user_tz), "tuesday"),
        completed_day(datetime(2026, 1, 6, tzinfo=user_tz), "duplicate-tuesday"),
    ]

    assert streak_totals(rows, datetime(2026, 1, 6, 12, tzinfo=user_tz), user_tz, ["Sunday"]) == (3, 3)
    assert streak_totals(rows[:2] + rows[3:], datetime(2026, 1, 7, 12, tzinfo=user_tz), user_tz, ["Sunday"]) == (3, 3)


def test_daily_target_advances_streak_only_once_per_day():
    auth = register_user(f"daily_streak_{datetime.now().timestamp()}")
    headers = auth_headers(auth["accessToken"])
    tasks = [
        client.post("/api/tasks", headers=headers, json={"title": f"Daily task {index}"}).json()
        for index in range(3)
    ]

    for task in tasks:
        completed = client.patch(f"/api/tasks/{task['id']}", headers=headers, json={"completed": True})
        assert completed.status_code == 200
    after_target = client.get("/api/dashboard", headers=headers).json()["streak"]
    assert after_target["todayProgress"] == 3
    assert after_target["current"] == 1

    client.patch(f"/api/tasks/{tasks[0]['id']}", headers=headers, json={"completed": True})
    after_repeat = client.get("/api/dashboard", headers=headers).json()["streak"]
    assert after_repeat["todayProgress"] == 3
    assert after_repeat["current"] == 1


def test_gemini_chat_executes_validated_actions_and_keeps_conversation_history(monkeypatch):
    auth = register_user(f"gemini_actions_{datetime.now().timestamp()}")
    headers = auth_headers(auth["accessToken"])
    monkeypatch.setattr(app_module.settings, "gemini_api_key", "test-api-key")
    intents = [
        {
            "intent": "CREATE_TASK",
            "reply": "I will create it.",
            "taskTitle": "Java assignment",
            "dueDate": (datetime.now(timezone.utc) + timedelta(days=2)).date().isoformat(),
        },
        {
            "intent": "COMPLETE_TASK",
            "reply": "I completed it.",
            "taskTitle": "Java assignment",
            "dueDate": "",
        },
    ]
    captured_requests = []

    def fake_urlopen(request, timeout):
        captured_requests.append(request)
        assert timeout == app_module.settings.gemini_timeout_seconds
        assert request.get_header("X-goog-api-key") == "test-api-key"
        assert "gemini-3.5-flash-lite:generateContent" in request.full_url
        generation_config = json.loads(request.data)["generationConfig"]
        assert generation_config["responseMimeType"] == "application/json"
        assert generation_config["responseJsonSchema"]["type"] == "object"
        response_body = {
            "candidates": [{
                "content": {
                    "parts": [{"text": json.dumps(intents.pop(0))}],
                },
            }],
        }
        return io.BytesIO(json.dumps(response_body).encode("utf-8"))

    monkeypatch.setattr(app_module.urllib.request, "urlopen", fake_urlopen)
    created = client.post("/api/ai/chat", headers=headers, json={
        "message": "Add a Java assignment for the day after tomorrow",
    })
    assert created.status_code == 200
    assert created.json()["provider"] == "gemini"
    assert created.json()["fallback"] is False
    assert created.json()["action"]["type"] == "TASK_CREATED"
    assert "test-api-key" not in created.text
    task_id = created.json()["action"]["taskId"]

    completed = client.post("/api/ai/chat", headers=headers, json={
        "message": "I finished the Java assignment",
        "conversationId": created.json()["conversationId"],
    })
    assert completed.status_code == 200
    assert completed.json()["action"]["type"] == "TASK_COMPLETED"
    assert next(task for task in client.get("/api/tasks", headers=headers).json() if task["id"] == task_id)["completed"] is True
    second_request = json.loads(captured_requests[1].data)
    assert len(second_request["contents"]) == 3
    assert second_request["contents"][-1]["role"] == "user"


def test_gemini_failure_uses_and_reports_deterministic_fallback(monkeypatch):
    auth = register_user(f"gemini_fallback_{datetime.now().timestamp()}")
    headers = auth_headers(auth["accessToken"])
    monkeypatch.setattr(app_module.settings, "gemini_api_key", "test-api-key")

    def unavailable(*_args, **_kwargs):
        raise URLError("offline")

    monkeypatch.setattr(app_module.urllib.request, "urlopen", unavailable)
    response = client.post("/api/ai/chat", headers=headers, json={"message": "What should I do today?"})
    assert response.status_code == 200
    assert response.json()["fallback"] is True
    assert response.json()["fallbackReason"] == "provider_unavailable"
    assert response.json()["provider"] == "builtin"
    assert "Gemini couldn’t respond" not in response.json()["reply"]


def test_invalid_gemini_json_falls_back_without_claiming_an_action(monkeypatch):
    auth = register_user(f"gemini_invalid_{datetime.now().timestamp()}")
    headers = auth_headers(auth["accessToken"])
    monkeypatch.setattr(app_module.settings, "gemini_api_key", "test-api-key")

    def invalid_response(*_args, **_kwargs):
        return io.BytesIO(json.dumps({
            "candidates": [{
                "content": {
                    "parts": [{"text": "not valid json"}],
                },
            }],
        }).encode("utf-8"))

    monkeypatch.setattr(app_module.urllib.request, "urlopen", invalid_response)
    response = client.post("/api/ai/chat", headers=headers, json={"message": "I feel overwhelmed"})
    assert response.status_code == 200
    assert response.json()["fallback"] is True
    assert response.json()["fallbackReason"] == "invalid_response"
    assert response.json()["provider"] == "builtin"
    assert response.json()["action"] is None


def test_missing_gemini_key_reports_builtin_assistant():
    auth = register_user(f"gemini_missing_{datetime.now().timestamp()}")
    headers = auth_headers(auth["accessToken"])

    response = client.post("/api/ai/chat", headers=headers, json={"message": "Hello"})
    assert response.status_code == 200
    assert response.json()["fallback"] is True
    assert response.json()["fallbackReason"] == "api_key_missing"
    assert response.json()["provider"] == "builtin"


def test_gemini_can_postpone_only_a_single_matching_active_task(monkeypatch):
    auth = register_user(f"gemini_postpone_{datetime.now().timestamp()}")
    headers = auth_headers(auth["accessToken"])
    task = client.post("/api/tasks", headers=headers, json={"title": "Java assignment"}).json()
    monkeypatch.setattr(app_module.settings, "gemini_api_key", "test-api-key")
    target_date = (datetime.now(timezone.utc) + timedelta(days=4)).date().isoformat()
    model_intent = {
        "intent": "POSTPONE_TASK",
        "reply": "I moved it.",
        "taskTitle": "Java assignment",
        "dueDate": target_date,
    }

    def fake_urlopen(*_args, **_kwargs):
        return io.BytesIO(json.dumps({
            "candidates": [{
                "content": {
                    "parts": [{"text": json.dumps(model_intent)}],
                },
            }],
        }).encode("utf-8"))

    monkeypatch.setattr(app_module.urllib.request, "urlopen", fake_urlopen)
    response = client.post("/api/ai/chat", headers=headers, json={"message": f"Move Java assignment to {target_date}"})
    assert response.status_code == 200
    assert response.json()["action"] == {"type": "TASK_POSTPONED", "taskId": task["id"]}
    updated_task = next(item for item in client.get("/api/tasks", headers=headers).json() if item["id"] == task["id"])
    assert updated_task["deadline"].startswith(target_date)
    with SessionLocal() as db:
        history = db.scalars(select(TaskHistory).where(TaskHistory.task_id == task["id"])).all()
    assert any(item.action == "POSTPONED" for item in history)


def test_gemini_does_not_complete_another_users_or_ambiguous_tasks(monkeypatch):
    owner = register_user(f"gemini_owner_{datetime.now().timestamp()}")
    requester = register_user(f"gemini_requester_{datetime.now().timestamp()}")
    owner_headers = auth_headers(owner["accessToken"])
    requester_headers = auth_headers(requester["accessToken"])
    private_task = client.post("/api/tasks", headers=owner_headers, json={"title": "Private assignment"}).json()
    draft = client.post("/api/tasks", headers=requester_headers, json={"title": "Java assignment draft"}).json()
    final = client.post("/api/tasks", headers=requester_headers, json={"title": "Java assignment final"}).json()
    monkeypatch.setattr(app_module.settings, "gemini_api_key", "test-api-key")
    intents = [
        {"intent": "COMPLETE_TASK", "reply": "Done.", "taskTitle": "Private assignment", "dueDate": ""},
        {"intent": "COMPLETE_TASK", "reply": "Done.", "taskTitle": "Java assignment", "dueDate": ""},
    ]

    def fake_urlopen(*_args, **_kwargs):
        return io.BytesIO(json.dumps({
            "candidates": [{
                "content": {
                    "parts": [{"text": json.dumps(intents.pop(0))}],
                },
            }],
        }).encode("utf-8"))

    monkeypatch.setattr(app_module.urllib.request, "urlopen", fake_urlopen)
    cross_user = client.post("/api/ai/chat", headers=requester_headers, json={"message": "Finish Private assignment"})
    assert cross_user.status_code == 200
    assert cross_user.json()["action"] is None

    ambiguous = client.post("/api/ai/chat", headers=requester_headers, json={"message": "Finish Java assignment"})
    assert ambiguous.status_code == 200
    assert ambiguous.json()["action"] is None
    assert len(client.get("/api/tasks", headers=owner_headers).json()) == 1
    requester_tasks = client.get("/api/tasks", headers=requester_headers).json()
    assert {task["id"] for task in requester_tasks} == {draft["id"], final["id"]}
    assert all(not task["completed"] for task in requester_tasks)
    assert next(task for task in client.get("/api/tasks", headers=owner_headers).json() if task["id"] == private_task["id"])["completed"] is False


def test_gemini_plan_and_productivity_summary_use_saved_data(monkeypatch):
    auth = register_user(f"gemini_planning_{datetime.now().timestamp()}")
    headers = auth_headers(auth["accessToken"])
    task = client.post("/api/tasks", headers=headers, json={"title": "Review lecture notes"}).json()
    monkeypatch.setattr(app_module.settings, "gemini_api_key", "test-api-key")
    intents = [
        {"intent": "PLAN_DAY", "reply": "Planning it.", "taskTitle": "", "dueDate": ""},
        {"intent": "PRODUCTIVITY_SUMMARY", "reply": "Summary.", "taskTitle": "", "dueDate": ""},
    ]

    def fake_urlopen(*_args, **_kwargs):
        return io.BytesIO(json.dumps({
            "candidates": [{
                "content": {
                    "parts": [{"text": json.dumps(intents.pop(0))}],
                },
            }],
        }).encode("utf-8"))

    monkeypatch.setattr(app_module.urllib.request, "urlopen", fake_urlopen)
    planned = client.post("/api/ai/chat", headers=headers, json={"message": "Plan my day"})
    assert planned.status_code == 200
    assert planned.json()["action"]["type"] == "PLAN_GENERATED"
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    saved_plan = client.get(f"/api/planner/{today}", headers=headers).json()
    assert any(block["taskId"] == task["id"] for block in saved_plan["blocks"])

    summary = client.post("/api/ai/chat", headers=headers, json={
        "message": "Summarize my productivity this week",
        "conversationId": planned.json()["conversationId"],
    })
    assert summary.status_code == 200
    assert "0 tasks" in summary.json()["reply"]
    assert "hours" in summary.json()["reply"]


def test_deterministic_chat_plan_fallback_updates_the_schedule(monkeypatch):
    auth = register_user(f"chat_plan_fallback_{datetime.now().timestamp()}")
    headers = auth_headers(auth["accessToken"])
    task = client.post("/api/tasks", headers=headers, json={
        "title": "Fallback planning task",
        "estimatedMinutes": 30,
    }).json()
    monkeypatch.setattr(app_module.settings, "gemini_api_key", "")
    response = client.post("/api/ai/chat", headers=headers, json={
        "message": "Plan my day and make it manageable",
    })
    assert response.status_code == 200
    assert response.json()["fallback"] is True
    assert response.json()["action"]["type"] == "PLAN_GENERATED"
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    plan = client.get(f"/api/planner/{today}", headers=headers).json()
    assert any(block["taskId"] == task["id"] for block in plan["blocks"])


def test_gemini_receives_selected_roles_without_free_form_profile_details(monkeypatch):
    auth = register_user(f"gemini_roles_{datetime.now().timestamp()}")
    headers = auth_headers(auth["accessToken"])
    updated = client.patch("/api/me", headers=headers, json={"profile": {
        "primaryRole": "STUDENT",
        "additionalRoles": ["HOMEMAKER"],
        "preferredTime": "Evening",
        "availableHours": "3",
        "responsibilities": "Private family details",
        "roleDetails": {"HOMEMAKER": {"householdResponsibilities": "Confidential family information"}},
    }})
    assert updated.status_code == 200
    monkeypatch.setattr(app_module.settings, "gemini_api_key", "test-api-key")
    captured = {}

    def fake_urlopen(request, **_kwargs):
        captured.update(json.loads(request.data.decode("utf-8")))
        return io.BytesIO(json.dumps({
            "candidates": [{
                "content": {
                    "parts": [{"text": json.dumps({
                        "intent": "CHAT",
                        "reply": "I can help plan both parts of your week.",
                        "taskTitle": "",
                        "dueDate": "",
                    })}],
                },
            }],
        }).encode("utf-8"))

    monkeypatch.setattr(app_module.urllib.request, "urlopen", fake_urlopen)
    response = client.post("/api/ai/chat", headers=headers, json={"message": "Help me plan my week"})
    assert response.status_code == 200
    assert response.json()["provider"] == "gemini"
    system_text = captured["systemInstruction"]["parts"][0]["text"]
    assert "Student, Homemaker" in system_text
    assert "Evening" in system_text
    assert "Private family details" not in system_text
    assert "Confidential family information" not in system_text
