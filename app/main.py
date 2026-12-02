from fastapi import Depends, FastAPI, HTTPException, Query, Response, status
from fastapi.security import HTTPAuthorizationCredentials
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.exc import IntegrityError
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, selectinload

from app.auth import bearer, get_current_user, hash_password, issue_token, revoke_token, verify_password
from app.config import settings
from app.database import get_db
from app.models import Project, Task, TaskPriority, TaskStatus, User
from app.policies import authorize, visible_projects_filter
from app.schemas import (
    DashboardOut, LoginInput, MemberInput, PageOut, ProjectCreate, ProjectOut,
    ProjectUpdate, TaskCreate, TaskOut, TaskUpdate, TokenOut, UserCreate, UserOut,
)


app = FastAPI(title="ProjectHub API", version="1.0.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=[origin.strip() for origin in settings.cors_origins.split(",")],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


def project_or_404(db: Session, project_id: int) -> Project:
    project = db.scalar(
        select(Project).options(selectinload(Project.members)).where(Project.id == project_id)
    )
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    return project


def task_or_404(db: Session, task_id: int) -> Task:
    task = db.scalar(
        select(Task).options(selectinload(Task.project).selectinload(Project.members)).where(Task.id == task_id)
    )
    if task is None:
        raise HTTPException(status_code=404, detail="Task not found")
    return task


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/api/auth/register", response_model=TokenOut, status_code=status.HTTP_201_CREATED)
def register(payload: UserCreate, db: Session = Depends(get_db)):
    email = payload.email.lower()
    if db.scalar(select(User).where(User.email == email)):
        raise HTTPException(status_code=409, detail="Email is already registered")
    user = User(name=payload.name, email=email, password_hash=hash_password(payload.password))
    db.add(user)
    try:
        db.commit()
    except IntegrityError as error:
        db.rollback()
        raise HTTPException(status_code=409, detail="Email is already registered") from error
    db.refresh(user)
    return TokenOut(access_token=issue_token(db, user), user=user)


@app.post("/api/auth/login", response_model=TokenOut)
def login(payload: LoginInput, db: Session = Depends(get_db)):
    user = db.scalar(select(User).where(User.email == payload.email.lower()))
    if user is None or not verify_password(payload.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Email or password is incorrect")
    return TokenOut(access_token=issue_token(db, user), user=user)


@app.post("/api/auth/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(
    credentials: HTTPAuthorizationCredentials = Depends(bearer),
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    revoke_token(db, credentials.credentials)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@app.get("/api/auth/me", response_model=UserOut)
def me(user: User = Depends(get_current_user)):
    return user


@app.post("/api/projects", response_model=ProjectOut, status_code=status.HTTP_201_CREATED)
def create_project(payload: ProjectCreate, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    project = Project(name=payload.name.strip(), description=payload.description, owner_id=user.id)
    project.members.append(user)
    db.add(project)
    db.commit()
    db.refresh(project)
    return project


@app.get("/api/projects", response_model=list[ProjectOut])
def list_projects(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return db.scalars(
        select(Project).options(selectinload(Project.members)).where(
            visible_projects_filter(user)
        ).order_by(Project.updated_at.desc())
    ).unique().all()


@app.get("/api/projects/{project_id}", response_model=ProjectOut)
def get_project(project_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    project = project_or_404(db, project_id)
    authorize(user, "view_project", project)
    return project


@app.patch("/api/projects/{project_id}", response_model=ProjectOut)
def update_project(project_id: int, payload: ProjectUpdate, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    project = project_or_404(db, project_id)
    authorize(user, "update_project", project)
    for key, value in payload.model_dump(exclude_unset=True).items():
        if value is None:
            continue
        setattr(project, key, value)
    db.commit()
    db.refresh(project)
    return project


@app.delete("/api/projects/{project_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_project(project_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    project = project_or_404(db, project_id)
    authorize(user, "delete_project", project)
    db.delete(project)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@app.post("/api/projects/{project_id}/members", response_model=ProjectOut)
def add_member(project_id: int, payload: MemberInput, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    project = project_or_404(db, project_id)
    authorize(user, "add_member", project)
    member = db.scalar(select(User).where(User.email == payload.email.lower()))
    if member is None:
        raise HTTPException(status_code=404, detail="User not found")
    if member not in project.members:
        project.members.append(member)
        db.commit()
        db.refresh(project)
    return project


@app.delete("/api/projects/{project_id}/members/{member_id}", response_model=ProjectOut)
def remove_member(project_id: int, member_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    project = project_or_404(db, project_id)
    authorize(user, "remove_member", project)
    member = db.get(User, member_id)
    if member is None or member not in project.members:
        raise HTTPException(status_code=404, detail="Project member not found")
    if member.id == project.owner_id:
        raise HTTPException(status_code=400, detail="Project owner cannot be removed")
    project.members.remove(member)
    db.commit()
    db.refresh(project)
    return project


@app.post("/api/projects/{project_id}/tasks", response_model=TaskOut, status_code=status.HTTP_201_CREATED)
def create_task(project_id: int, payload: TaskCreate, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    project = project_or_404(db, project_id)
    authorize(user, "create_task", project)
    if payload.assignee_id is not None:
        assignee = db.get(User, payload.assignee_id)
        if assignee is None or assignee not in project.members:
            raise HTTPException(status_code=422, detail="Assignee must be a project member")
    task = Task(project_id=project.id, creator_id=user.id, **payload.model_dump())
    db.add(task)
    db.commit()
    db.refresh(task)
    return task


@app.get("/api/projects/{project_id}/tasks", response_model=PageOut)
def list_tasks(
    project_id: int,
    search: str | None = None,
    task_status: TaskStatus | None = Query(default=None, alias="status"),
    priority: TaskPriority | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    project = project_or_404(db, project_id)
    authorize(user, "view_project", project)
    query = select(Task).where(Task.project_id == project_id)
    if search:
        query = query.where(or_(Task.title.ilike(f"%{search}%"), Task.description.ilike(f"%{search}%")))
    if task_status:
        query = query.where(Task.status == task_status)
    if priority:
        query = query.where(Task.priority == priority)
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    items = db.scalars(query.order_by(Task.created_at.desc()).offset((page - 1) * page_size).limit(page_size)).all()
    return PageOut(items=items, total=total, page=page, page_size=page_size)


@app.get("/api/tasks/{task_id}", response_model=TaskOut)
def get_task(task_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    task = task_or_404(db, task_id)
    authorize(user, "view_task", task)
    return task


@app.patch("/api/tasks/{task_id}", response_model=TaskOut)
def update_task(task_id: int, payload: TaskUpdate, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    task = task_or_404(db, task_id)
    authorize(user, "update_task", task)
    updates = payload.model_dump(exclude_unset=True)
    if updates.get("assignee_id") is not None:
        assignee = db.get(User, updates["assignee_id"])
        if assignee is None or assignee not in task.project.members:
            raise HTTPException(status_code=422, detail="Assignee must be a project member")
    if updates.get("status") == TaskStatus.COMPLETED:
        try:
            authorize(user, "complete_task", task, updates)
        except HTTPException as error:
            raise HTTPException(status_code=422, detail="Completed tasks need an assignee, title, and description") from error
    for key, value in updates.items():
        if value is None and key not in {"assignee_id", "due_date"}:
            continue
        setattr(task, key, value)
    db.commit()
    db.refresh(task)
    return task


@app.delete("/api/tasks/{task_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_task(task_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    task = task_or_404(db, task_id)
    authorize(user, "delete_task", task)
    db.delete(task)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@app.get("/api/dashboard", response_model=DashboardOut)
def dashboard(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    projects = db.scalars(select(Project).where(visible_projects_filter(user))).all()
    project_ids = [project.id for project in projects]
    total_tasks = 0
    completed_tasks = 0
    active_projects = 0
    if project_ids:
        total_tasks = db.scalar(select(func.count(Task.id)).where(Task.project_id.in_(project_ids))) or 0
        completed_tasks = db.scalar(select(func.count(Task.id)).where(Task.project_id.in_(project_ids), Task.status == TaskStatus.COMPLETED)) or 0
        active_projects = db.scalar(
            select(func.count(func.distinct(Task.project_id))).where(
                Task.project_id.in_(project_ids), Task.status != TaskStatus.COMPLETED
            )
        ) or 0
    return DashboardOut(
        total_projects=len(projects),
        active_projects=active_projects,
        total_tasks=total_tasks,
        completed_tasks=completed_tasks,
        pending_tasks=db.scalar(
            select(func.count(Task.id)).where(Task.project_id.in_(project_ids), Task.status == TaskStatus.TODO)
        ) if project_ids else 0,
    )
