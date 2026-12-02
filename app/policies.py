from fastapi import HTTPException, status
from sqlalchemy import or_
from sqlalchemy.sql.elements import ColumnElement

from app.models import Project, Task, TaskStatus, User


def visible_projects_filter(user: User) -> ColumnElement[bool]:
    return or_(Project.owner_id == user.id, Project.members.any(User.id == user.id))


def authorize(user: User, action: str, resource: Project | Task, changes: dict | None = None) -> None:
    allowed = False
    if action == "view_project" and isinstance(resource, Project):
        allowed = resource.owner_id == user.id or any(member.id == user.id for member in resource.members)
    elif action in {"update_project", "delete_project"} and isinstance(resource, Project):
        allowed = resource.owner_id == user.id
    elif action == "create_task" and isinstance(resource, Project):
        allowed = resource.owner_id == user.id or any(member.id == user.id for member in resource.members)
    elif action == "view_task" and isinstance(resource, Task):
        project = resource.project
        allowed = project.owner_id == user.id or any(member.id == user.id for member in project.members)
    elif action == "update_task" and isinstance(resource, Task):
        allowed = resource.creator_id == user.id or resource.assignee_id == user.id
    elif action == "delete_task" and isinstance(resource, Task):
        allowed = resource.status == TaskStatus.TODO and resource.project.owner_id == user.id
    elif action == "complete_task" and isinstance(resource, Task):
        proposed = changes or {}
        assignee_id = proposed.get("assignee_id", resource.assignee_id)
        title = proposed.get("title", resource.title)
        description = proposed.get("description", resource.description)
        allowed = assignee_id is not None and bool(title and title.strip()) and bool(description and description.strip())
    elif action in {"add_member", "remove_member"} and isinstance(resource, Project):
        allowed = resource.owner_id == user.id

    if not allowed:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Action not permitted by policy")
