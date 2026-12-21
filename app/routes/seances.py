from typing import List, Optional
from datetime import date as date_type
from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.core.security import get_current_employee
from app.models.seance import StatutSeanceEnum
from app.schemas.seance import (
    SeanceCreate, SeanceUpdate, SeanceResponse,
    PatientPlanningRecurrentCreate, PatientPlanningRecurrentResponse,
    GenererCreneauxRequest,
)
from app.services import seance_service
from app.services import planning_service
from app.services.access_control_service import check_patient_access

router = APIRouter(tags=["Séances"])


# ── Séances individuelles ──────────────────────────────────────────────────────

@router.get("/api/seances", response_model=List[SeanceResponse])
def list_seances(
    patient_id: Optional[str] = None,
    date: Optional[date_type] = None,
    date_debut: Optional[date_type] = None,
    date_fin: Optional[date_type] = None,
    statut: Optional[StatutSeanceEnum] = None,
    limit: int = 100,
    offset: int = 0,
    db: Session = Depends(get_db),
    employee=Depends(get_current_employee),
):
    """
    Liste les séances accessibles à l'employé, patient imbriqué compris.

    Filtres optionnels : ?patient_id=, ?date=YYYY-MM-DD (jour précis),
    ?date_debut= & ?date_fin= (intervalle pour l'agenda),
    ?statut=prevue|faite|annulee|retardee, ?limit=, ?offset=.
    """
    return seance_service.get_all(
        employee, db,
        patient_id=patient_id, date=date, date_debut=date_debut, date_fin=date_fin,
        statut=statut, limit=limit, offset=offset,
    )


@router.post("/api/seances", response_model=SeanceResponse, status_code=status.HTTP_201_CREATED)
def create_seance(data: SeanceCreate, db: Session = Depends(get_db), employee=Depends(get_current_employee)):
    check_patient_access(data.patient_id, employee, db)
    return seance_service.create(data, db)


@router.get("/api/seances/{seance_id}", response_model=SeanceResponse)
def get_seance(seance_id: str, db: Session = Depends(get_db), employee=Depends(get_current_employee)):
    seance = seance_service.get_by_id(seance_id, db)
    check_patient_access(seance.patient_id, employee, db)
    return seance


@router.put("/api/seances/{seance_id}", response_model=SeanceResponse)
@router.patch("/api/seances/{seance_id}", response_model=SeanceResponse)
def update_seance(seance_id: str, data: SeanceUpdate, db: Session = Depends(get_db), employee=Depends(get_current_employee)):
    seance = seance_service.get_by_id(seance_id, db)
    check_patient_access(seance.patient_id, employee, db)

    # Contrôle de modification du compte-rendu clinique
    is_updating_report = (
        data.description_etat is not None or
        data.statut_presence is not None or
        data.medias is not None or
        data.reponses_questionnaire is not None
    )

    employe_ids = getattr(seance, "employe_ids", [])

    if is_updating_report:
        if employee.role == "admin":
            if employe_ids and employee.id not in employe_ids:
                from fastapi import HTTPException
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="L'administrateur a un accès en lecture seule au compte-rendu clinique. Seul le spécialiste auteur peut le modifier.",
                )
        else:
            if employe_ids and employee.id not in employe_ids:
                from fastapi import HTTPException
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Seul le spécialiste auteur de cette séance peut modifier son compte-rendu clinique.",
                )
    elif employee.role != "admin" and employe_ids and employee.id not in employe_ids:
        from fastapi import HTTPException
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Seul l'administrateur ou le spécialiste assigné peut modifier cette séance.",
        )

    return seance_service.update(seance_id, data, db)


@router.delete("/api/seances/{seance_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_seance(seance_id: str, db: Session = Depends(get_db), employee=Depends(get_current_employee)):
    seance = seance_service.get_by_id(seance_id, db)
    check_patient_access(seance.patient_id, employee, db)
    employe_ids = getattr(seance, "employe_ids", [])
    if employee.role != "admin" and employe_ids and employee.id not in employe_ids:
        from fastapi import HTTPException
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Seul l'administrateur ou le spécialiste assigné peut supprimer cette séance.",
        )
    seance_service.delete(seance_id, db)


# ── Planning récurrent patient ─────────────────────────────────────────────────

@router.get("/api/patients/{patient_id}/planning-recurrent", response_model=PatientPlanningRecurrentResponse)
def get_planning(patient_id: str, db: Session = Depends(get_db), employee=Depends(get_current_employee)):
    check_patient_access(patient_id, employee, db)
    planning = seance_service.get_planning_recurrent(patient_id, db)
    if not planning:
        from fastapi import HTTPException
        raise HTTPException(status_code=404, detail="Aucun planning récurrent configuré")
    return planning


@router.post("/api/patients/{patient_id}/planning-recurrent", response_model=PatientPlanningRecurrentResponse, status_code=status.HTTP_201_CREATED)
def set_planning(patient_id: str, data: PatientPlanningRecurrentCreate, db: Session = Depends(get_db), employee=Depends(get_current_employee)):
    check_patient_access(patient_id, employee, db)
    return seance_service.set_planning_recurrent(patient_id, data, db)


@router.post("/api/patients/{patient_id}/planning-recurrent/generer")
def generer_creneaux(patient_id: str, data: GenererCreneauxRequest, db: Session = Depends(get_db), employee=Depends(get_current_employee)):
    check_patient_access(patient_id, employee, db)
    planning = seance_service.get_planning_recurrent(patient_id, db)
    if not planning:
        from fastapi import HTTPException
        raise HTTPException(status_code=404, detail="Aucun planning récurrent configuré")
    count, conflicts = planning_service.generer_creneaux_manuel(planning, data.date_debut, data.date_fin, db)
    return {
        "message": f"{count} créneaux générés",
        "created": count,
        "conflicts": conflicts,
    }
