"""Initialize metrics once per container, before starting any Uvicorn worker."""
import os
from pathlib import Path
import sys


def main(application="app.main:app"):
    path = Path(os.environ.setdefault("PROMETHEUS_MULTIPROC_DIR", "/tmp/sistec-prometheus")).resolve()
    if path.parent != Path("/tmp") or not path.name.startswith("sistec-"):
        raise RuntimeError("El directorio de métricas debe ser temporal y exclusivo del contenedor")
    path.mkdir(parents=True, exist_ok=True)
    for file in path.glob("*.db"):
        file.unlink()
    from app.core.config import settings
    from app.db.startup import main as startup, verify_schema
    if settings.DB_STARTUP_MODE == "initialize":
        startup()
    else:
        verify_schema()
    os.execvp("uvicorn", ["uvicorn", application, *sys.argv[1:]])


if __name__ == "__main__":
    main()
