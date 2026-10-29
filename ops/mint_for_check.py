import os, subprocess, sys, uuid
from datetime import timedelta
sys.path.insert(0, "src")
url = subprocess.run([sys.executable, "ops/db_url.py"], check=True, capture_output=True, text=True).stdout.strip()
os.environ["AIO_DATABASE_URL"] = url
from sqlalchemy import select
from ai_observatory.config.settings import Settings, StorageSection
from ai_observatory.db.engine import create_engine_from_settings, make_session_factory
from ai_observatory.db.models import PrincipalModel
from ai_observatory.auth.service import ALLOWED_SCOPES, mint_token
WS = uuid.UUID("ffa934e8-d724-48f3-b9c9-329a61c99077")
settings = Settings(storage=StorageSection(database_url=url))
engine = create_engine_from_settings(settings)
with make_session_factory(engine)() as s:
    p = s.scalars(select(PrincipalModel).where(PrincipalModel.workspace_id == WS, PrincipalModel.kind == "coding_agent").limit(1)).first()
    assert p is not None, "no coding_agent principal"
    tok = mint_token(s, p, sorted(ALLOWED_SCOPES), expires_in=timedelta(hours=1))
    s.commit()
    print(tok.raw)
