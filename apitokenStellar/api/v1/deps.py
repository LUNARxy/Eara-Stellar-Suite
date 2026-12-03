from config import JWT_SECRET_KEY, settings
from api.v1.database import SessionLocal
from fastapi.security import OAuth2PasswordBearer

SECRET_KEY = JWT_SECRET_KEY
ALGORITHM = "HS256"
# Short-lived access tokens; the refresh cookie carries the long-lived part.
ACCESS_TOKEN_EXPIRE_MINUTES = settings.AUTH_ACCESS_TOKEN_EXPIRE_MINUTES
REFRESH_TOKEN_EXPIRE_MINUTES = settings.AUTH_REFRESH_TOKEN_EXPIRE_MINUTES

_reusable_oauth2 = OAuth2PasswordBearer(
    tokenUrl=f"/v1/public/login/access_token"
)


# Dependency
def _get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
