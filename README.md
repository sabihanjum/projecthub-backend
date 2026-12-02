# ProjectHub Backend

FastAPI REST API for ProjectHub: JWT authentication, centralized PBAC policies, SQLAlchemy persistence, Alembic migrations, and PostgreSQL support.

## Run locally

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m alembic upgrade head
python -m uvicorn app.main:app --reload
```

By default, the API uses a local SQLite database. Copy `.env.example` to `.env` to set local values; replace `SECRET_KEY` before any public deployment. Swagger docs are at `/docs`; health check is `/health`.

## Tests

```powershell
python -m pytest -q
```

## Deploy on Render

Connect this repository to Render as a Blueprint and apply `render.yaml`. It creates a free Docker web service and PostgreSQL database. The Blueprint generates a JWT secret and allows browser requests from the separate frontend service.

Free Render web services sleep while idle. The free PostgreSQL plan is time-limited (currently 30 days); verify Render's current plan terms before storing data you need to keep.

## Configuration

`DATABASE_URL`, `SECRET_KEY`, `ACCESS_TOKEN_EXPIRE_MINUTES`, and `CORS_ORIGINS` are environment-based. In the split deployment, set `CORS_ORIGINS` to the exact public frontend origin.
