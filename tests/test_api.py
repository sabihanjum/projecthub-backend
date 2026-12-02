import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import Settings
from app.database import Base, get_db
from app.main import app


@pytest.fixture
def client():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    TestingSession = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    Base.metadata.create_all(bind=engine)

    def override_get_db():
        db = TestingSession()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()
    Base.metadata.drop_all(bind=engine)
    engine.dispose()


def register(client: TestClient, email: str, name: str):
    response = client.post(
        "/api/auth/register",
        json={"name": name, "email": email, "password": "secure-password"},
    )
    assert response.status_code == 201
    return response.json()


def auth(token: str):
    return {"Authorization": f"Bearer {token}"}


def test_postgres_urls_use_installed_psycopg_driver():
    assert Settings(database_url="postgres://user:pass@db.example/app").database_url == (
        "postgresql+psycopg://user:pass@db.example/app"
    )
    assert Settings(database_url="postgresql://user:pass@db.example/app").database_url == (
        "postgresql+psycopg://user:pass@db.example/app"
    )


def test_registration_login_and_token_revocation(client: TestClient):
    result = register(client, "owner@example.com", "Owner")
    assert result["user"]["email"] == "owner@example.com"
    assert client.get("/api/projects").status_code == 401
    assert client.post("/api/auth/logout", headers=auth(result["access_token"])).status_code == 204
    assert client.get("/api/projects", headers=auth(result["access_token"])).status_code == 401
    login = client.post("/api/auth/login", json={"email": "owner@example.com", "password": "secure-password"})
    assert login.status_code == 200


def test_project_policies_task_filters_and_completion(client: TestClient):
    owner = register(client, "owner@example.com", "Owner")
    member = register(client, "member@example.com", "Member")
    outsider = register(client, "outsider@example.com", "Outsider")
    owner_headers, member_headers, outsider_headers = map(
        auth, (owner["access_token"], member["access_token"], outsider["access_token"])
    )

    project = client.post("/api/projects", headers=owner_headers, json={"name": "Launch"}).json()
    project_id = project["id"]
    assert client.get(f"/api/projects/{project_id}", headers=outsider_headers).status_code == 403
    assert client.patch(f"/api/projects/{project_id}", headers=member_headers, json={"name": "Other"}).status_code == 403
    assert client.post(
        f"/api/projects/{project_id}/members",
        headers=owner_headers,
        json={"email": "member@example.com"},
    ).status_code == 200

    denied = client.post(
        f"/api/projects/{project_id}/tasks", headers=outsider_headers, json={"title": "Blocked"}
    )
    assert denied.status_code == 403
    created = client.post(
        f"/api/projects/{project_id}/tasks",
        headers=member_headers,
        json={"title": "Prepare release", "assignee_id": member["user"]["id"], "priority": "High"},
    )
    assert created.status_code == 201
    task = created.json()

    incomplete = client.patch(f"/api/tasks/{task['id']}", headers=member_headers, json={"status": "Completed"})
    assert incomplete.status_code == 422
    complete = client.patch(
        f"/api/tasks/{task['id']}",
        headers=member_headers,
        json={"status": "Completed", "description": "Publish the release notes"},
    )
    assert complete.status_code == 200
    assert complete.json()["status"] == "Completed"
    filtered = client.get(
        f"/api/projects/{project_id}/tasks?status=Completed&priority=High&page=1&page_size=1",
        headers=member_headers,
    )
    assert filtered.status_code == 200
    assert filtered.json()["total"] == 1
    assert len(filtered.json()["items"]) == 1
    assert client.delete(f"/api/tasks/{task['id']}", headers=owner_headers).status_code == 403


def test_task_delete_only_project_owner_and_todo(client: TestClient):
    owner = register(client, "owner@example.com", "Owner")
    member = register(client, "member@example.com", "Member")
    owner_headers, member_headers = auth(owner["access_token"]), auth(member["access_token"])
    project = client.post("/api/projects", headers=owner_headers, json={"name": "Plan"}).json()
    client.post(f"/api/projects/{project['id']}/members", headers=owner_headers, json={"email": "member@example.com"})
    task = client.post(
        f"/api/projects/{project['id']}/tasks", headers=member_headers, json={"title": "Draft"}
    ).json()
    assert client.delete(f"/api/tasks/{task['id']}", headers=member_headers).status_code == 403
    assert client.delete(f"/api/tasks/{task['id']}", headers=owner_headers).status_code == 204
    removed = client.delete(
        f"/api/projects/{project['id']}/members/{member['user']['id']}", headers=owner_headers
    )
    assert removed.status_code == 200
    assert client.get(f"/api/projects/{project['id']}", headers=member_headers).status_code == 403
