import os
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from sqlalchemy import text
# pyrefly: ignore [missing-import]

from app.core.config import settings
from app.db.session import engine, Base
import app.models  # Charge tous les modèles SQLAlchemy

from app.services.planning_service import run_auto_generation
from app.routes import (
    auth,
    parents,
    patients,
    dossiers_medicaux,
    employees,
    groupes,
    seances,
    seances_groupe,
    taches,
    calendrier,
    plans_therapeutiques,
    notes_patients,
    uploads,
    mcp,
    cron,
)

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("psycare")


@asynccontextmanager
async def lifespan(app: FastAPI):
    # 1. Création des tables DB au démarrage
    logger.info("Création des tables de base de données si absentes...")
    Base.metadata.create_all(bind=engine)
    try:
        with engine.begin() as conn:
            dialect = engine.dialect.name
            if dialect == "postgresql":
                conn.execute(text(
                    "ALTER TABLE employees ADD COLUMN IF NOT EXISTS peut_creer_taches BOOLEAN NOT NULL DEFAULT FALSE"
                ))
            elif dialect == "sqlite":
                cols = {r[1] for r in conn.execute(text("PRAGMA table_info(employees)")).fetchall()}
                if "peut_creer_taches" not in cols:
                    conn.execute(text(
                        "ALTER TABLE employees ADD COLUMN peut_creer_taches BOOLEAN NOT NULL DEFAULT 0"
                    ))
    except Exception as exc:
        logger.warning(f"Migration légère employees.peut_creer_taches ignorée : {exc}")

    yield

app = FastAPI(
    title="PsyCare API",
    description="API REST Backend pour la clinique de psychologie PsyCare",
    version="1.0.0",
    lifespan=lifespan,
)

# Configuration CORS (Authorization Bearer uniquement — pas de cookies)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Compression GZip des réponses API (réduit la charge réseau sur connexions mobiles faibles)
# minimum_size=1000 : ne compresse que les réponses ≥ 1 Ko (évite le surcoût sur les petites réponses)
app.add_middleware(GZipMiddleware, minimum_size=1000)

# S'essayer de créer le dossier d'upload (échouera silencieusement sur Vercel car read-only)
try:
    os.makedirs(settings.UPLOAD_DIR, exist_ok=True)
    # Montage du dossier d'uploads pour servir les fichiers statiques en local
    app.mount("/uploads", StaticFiles(directory=settings.UPLOAD_DIR), name="uploads")
except OSError:
    logger.warning("Impossible de créer le dossier d'uploads. (Ignoré sur Vercel)")


# Enregistrement des routers
app.include_router(auth.router)
app.include_router(parents.router)
app.include_router(patients.router)
app.include_router(dossiers_medicaux.router)
app.include_router(employees.router)
app.include_router(groupes.router)
app.include_router(seances.router)
app.include_router(seances_groupe.router)
app.include_router(taches.router)
app.include_router(calendrier.router)
app.include_router(plans_therapeutiques.router)
app.include_router(notes_patients.router)
app.include_router(uploads.router)
app.include_router(mcp.router)
app.include_router(cron.router)


@app.get("/api/health", tags=["Health"])
def health_check():
    return {"status": "ok", "app": "PsyCare Backend"}
