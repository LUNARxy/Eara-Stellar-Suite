
## Install uv

Dependencies are managed with [uv](https://docs.astral.sh/uv/).

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
```

## Install dependencies

```bash
uv sync
```

This creates `.venv` and installs the exact versions pinned in `uv.lock`.

## Run the application

```bash
uv run uvicorn main:app --reload
```

See the repository `AGENTS.md` for the required environment variables: `config.py` fails at
import without `SQLALCHEMY_DATABASE_URL` and `JWT_SECRET_KEY`.
