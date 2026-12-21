from typing import List, Optional
from datetime import date as date_type
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.core.security import get_current_employee
from app.schemas.seance_groupe import SeanceGroupeCreate, SeanceGroupeUpdate, SeanceGroupeResponse, ParticipantUpdate, ParticipantResponse
from app.services import seance_groupe_service

router = APIRouter(prefix="/api/seances-groupe", tags=["Séances de Groupe"])


@router.get("", response_model=List[SeanceGroupeResponse])
def list_seances_groupe(
    groupe_id: Optional[str] = None,
    employe_id: Optional[str] = None,
    patient_id: Optional[str] = None,
    date: Optional[date_type] = None,
    date_debut: Optional[date_type] = None,
    date_fin: Optional[date_type] = None,
    limit: int = 100,
    offset: int = 0,
    db: Session = Depends(get_db),
    employee=Depends(get_current_employee),
):
    """
    Liste les séances de groupe, groupe / animateur / participants imbriqués.
    Filtré selon le périmètre d'accès pour les non-admins.
    """
    return seance_groupe_service.get_all(
        db,
        groupe_id=groupe_id, employe_id=employe_id, patient_id=patient_id,
        date=date, date_debut=date_debut, date_fin=date_fin,
        limit=limit, offset=offset,
        employee=employee,
    )


@router.post("", response_model=SeanceGroupeResponse, status_code=status.HTTP_201_CREATED)
def create_seance_groupe(data: SeanceGroupeCreate, db: Session = Depends(get_db), employee=Depends(get_current_employee)):
    if employee.role != "admin":
        from app.services import groupe_service
        groupe_service.check_groupe_access(data.groupe_id, employee, db)
    return seance_groupe_service.create(data, db)


@router.get("/{seance_id}", response_model=SeanceGroupeResponse)
def get_seance_groupe(seance_id: str, db: Session = Depends(get_db), employee=Depends(get_current_employee)):
    seance = seance_groupe_service.get_detail(seance_id, db)
    if employee.role != "admin" and seance.employe_id != employee.id:
        from app.services.access_control_service import get_accessible_patient_ids
        accessible_ids = get_accessible_patient_ids(employee, db) or []
        part_ids = [p.patient_id for p in (seance.participants or [])]
        # Vérifier si l'employé est concerné par au moins un participant
        if not any(pid in accessible_ids for pid in part_ids):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Accès à cette séance de groupe non autorisé (vous n'êtes pas concerné par ce groupe).",
            )
    return seance


@router.put("/{seance_id}", response_model=SeanceGroupeResponse)
@router.patch("/{seance_id}", response_model=SeanceGroupeResponse)
def update_seance_groupe(seance_id: str, data: SeanceGroupeUpdate, db: Session = Depends(get_db), employee=Depends(get_current_employee)):
    seance = seance_groupe_service.get_by_id(seance_id, db)
    if employee.role != "admin" and seance.employe_id and seance.employe_id != employee.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Seul le spécialiste responsable de la séance de groupe peut la modifier.",
        )
    return seance_groupe_service.update(seance_id, data, db)


@router.delete("/{seance_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_seance_groupe(seance_id: str, db: Session = Depends(get_db), employee=Depends(get_current_employee)):
    seance = seance_groupe_service.get_by_id(seance_id, db)
    if employee.role != "admin" and seance.employe_id != employee.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Seul l'administrateur ou l'animateur responsable peut supprimer cette séance de groupe.",
        )
    seance_groupe_service.delete(seance_id, db)


@router.put("/{seance_id}/participants/{patient_id}", response_model=ParticipantResponse)
@router.patch("/{seance_id}/participants/{patient_id}", response_model=ParticipantResponse)
def update_participant(seance_id: str, patient_id: str, data: ParticipantUpdate, db: Session = Depends(get_db), employee=Depends(get_current_employee)):
    from app.services.access_control_service import check_patient_access
    check_patient_access(patient_id, employee, db)
    seance = seance_groupe_service.get_by_id(seance_id, db)
    if employee.role == "admin" and seance.employe_id and seance.employe_id != employee.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="L'administrateur a un accès en lecture seule aux notes des participants.",
        )
    if employee.role != "admin" and seance.employe_id and seance.employe_id != employee.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Seul le spécialiste responsable de la séance de groupe peut modifier les notes des participants.",
        )
    return seance_groupe_service.update_participant(seance_id, patient_id, data, employee.id, db)
