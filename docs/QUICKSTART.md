# Quickstart

Needs Python 3.11+ (below 3.15), Poetry, and a local PostgreSQL server. Run all PowerShell commands from the project root folder.
For design choices and algorithms, read [PROGRESS.md](PROGRESS.md).

## 1. Setup (PowerShell)

Make sure PostgreSQL is running locally on `127.0.0.1:5432` with the role `expense` (password `expense`) and two databases: `expense_app` (live demo) and `expense_test` (automated tests).

```powershell
poetry install
poetry run alembic upgrade head
poetry run python seed.py
```

Optional environment variables (defaults shown):

```powershell
$env:DATABASE_URL = "postgresql+psycopg://expense:expense@127.0.0.1:5432/expense_app"
$env:TEST_DATABASE_URL = "postgresql+psycopg://expense:expense@127.0.0.1:5432/expense_test"
$env:CORS_ALLOW_ORIGINS = "[http://127.0.0.1:8501](http://127.0.0.1:8501),http://localhost:8501"
```

## 2. Run the Backend and UI

Terminal 1, start FastAPI:

```powershell
poetry run uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Open Swagger UI at `http://127.0.0.1:8000/docs`.
Structured JSON logs print to stdout, and every response includes an `X-Request-ID` header.

Terminal 2, start Streamlit from the same project folder:

```powershell
# Optional. This is already the default backend URL.
$env:API_BASE_URL = "[http://127.0.0.1:8000](http://127.0.0.1:8000)"
poetry run streamlit run ui/app.py
```

Open the UI at `http://127.0.0.1:8501`. The backend stays on port `8000`.
The UI client uses an explicit URL first, then `API_BASE_URL`, then `http://127.0.0.1:8000`.


## 3.test
poetry run pytest