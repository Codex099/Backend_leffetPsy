import logging
import uuid
from datetime import date as date_type
from typing import List, Optional

from fastapi import HTTPException, status
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.models.seance import Seance, StatutSeanceEnum
from app.models.seance_employe import SeanceEmploye
from app.models.employee_patient_access import EmployeePatientAccess
from app.models.patient_planning_recurrent import PatientPlanningRecurrent, ModeGenerationEnum
from app.schemas.seance import SeanceCreate, SeanceUpdate, PatientPlanningRecurrentCreate
from app.services import enrichment_service
from app.services.access_control_service import get_accessible_patient_ids, invalidate_access_cache
from app.services.conflict_service import validate_seance_availability

logger = logging.getLogger(__name__)


def _ensure_access(emp_id: str, patient_id: str, db: Session) -> bool:
    """Garantit que l'employé a un accès direct au patient."""
    if not emp_id or not patient_id:
        return False
    existing = (
        db.query(EmployeePatientAccess)
        .filter(
            EmployeePatientAccess.employee_id == emp_id,
            EmployeePatientAccess.patient_id == patient_id,
        )
        .first()
    )
    if not existing:
        db.add(EmployeePatientAccess(employee_id=emp_id, patient_id=patient_id))
        return True
    return False


def _enrich(target, db: Session):
    """Attache le patient et les employe_ids : l'agenda et le dashboard affichent le nom et les praticiens."""
    if not target:
        return target
    items = target if isinstance(target, list) else [target]
    seance_ids = [s.id for s in items if hasattr(s, "id") and s.id]
    if seance_ids:
        rows = db.query(SeanceEmploye.seance_id, SeanceEmploye.employe_id).filter(
            SeanceEmploye.seance_id.in_(seance_ids)
        ).all()
        mapping = {}
        for s_id, e_id in rows:
            mapping.setdefault(s_id, []).append(e_id)
        for s in items:
            setattr(s, "employe_ids", mapping.get(s.id, []))
    return enrichment_service.attach_patient(target, db)


def get_all(
    employee,
    db: Session,
    patient_id: Optional[str] = None,
    date: Optional[date_type] = None,
    date_debut: Optional[date_type] = None,
    date_fin: Optional[date_type] = None,
    statut: Optional[StatutSeanceEnum] = None,
    limit: int = 100,
    offset: int = 0,
) -> List[Seance]:
    patient_ids = get_accessible_patient_ids(employee, db)
    q = db.query(Seance)
    # Le périmètre d'accès s'applique toujours : les filtres s'y ajoutent.
    if patient_ids is not None:
        my_seance_ids = [
            r[0]
            for r in db.query(SeanceEmploye.seance_id)
            .filter(SeanceEmploye.employe_id == employee.id)
            .all()
        ]
        q = q.filter(
            or_(
                Seance.patient_id.in_(patient_ids),
                Seance.id.in_(my_seance_ids),
            )
        )
    if patient_id is not None:
        q = q.filter(Seance.patient_id == patient_id)
    if date is not None:
        q = q.filter(Seance.date == date)
    if date_debut is not None:
        q = q.filter(Seance.date >= date_debut)
    if date_fin is not None:
        q = q.filter(Seance.date <= date_fin)
    if statut is not None:
        q = q.filter(Seance.statut == statut)
    seances = q.order_by(Seance.date.desc()).offset(offset).limit(limit).all()
    return _enrich(seances, db)


def get_by_id(seance_id: str, db: Session) -> Seance:
    s = db.query(Seance).filter(Seance.id == seance_id).first()
    if not s:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Séance introuvable")
    return _enrich(s, db)


def create(data: SeanceCreate, db: Session) -> Seance:
    # Validation des conflits d'horaires pour le patient ET les praticiens assignés
    if (
        data.statut != StatutSeanceEnum.annulee
        and data.heure_debut
        and data.heure_fin
    ):
        validate_seance_availability(
            db=db,
            patient_id=data.patient_id,
            employee_ids=data.employe_ids,
            target_date=data.date,
            heure_debut=data.heure_debut,
            heure_fin=data.heure_fin,
        )

    seance_data = data.model_dump(exclude={"employe_ids"})
    seance = Seance(id=str(uuid.uuid4()), **seance_data)
    db.add(seance)
    db.flush()

    granted_emps = []
    for emp_id in (data.employe_ids or []):
        db.add(SeanceEmploye(seance_id=seance.id, employe_id=emp_id))
        if seance.patient_id and _ensure_access(emp_id, seance.patient_id, db):
            granted_emps.append(emp_id)

    db.commit()
    for emp_id in granted_emps:
        invalidate_access_cache(emp_id)
    db.refresh(seance)
    # Si la séance est terminée (faite), prolonger de 4 semaines si créneaux automatiques
    if seance.statut == StatutSeanceEnum.faite and seance.patient_id:
        try:
            from app.services import planning_service
            planning_service.check_and_extend_creneaux_auto(seance.patient_id, db)
        except Exception as exc:
            logger.warning(f"Erreur prolongation auto pour patient {seance.patient_id}: {exc}")
    return _enrich(seance, db)


def update(seance_id: str, data: SeanceUpdate, db: Session) -> Seance:
    seance = get_by_id(seance_id, db)
    update_data = data.model_dump(exclude_unset=True, exclude={"employe_ids", "employe_id"})
    for field, value in update_data.items():
        setattr(seance, field, value)

    if seance.heure_debut and seance.heure_fin and seance.heure_fin <= seance.heure_debut:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="L'heure de fin doit être strictement postérieure à l'heure de début.",
        )

    target_emp_ids = data.employe_ids
    if target_emp_ids is None and getattr(data, "employe_id", None) is not None:
        target_emp_ids = [data.employe_id]
    if target_emp_ids is None:
        existing_emp_rows = db.query(SeanceEmploye.employe_id).filter(SeanceEmploye.seance_id == seance_id).all()
        target_emp_ids = [r[0] for r in existing_emp_rows]

    # Validation des conflits d'horaires pour le patient ET les praticiens assignés
    if (
        seance.statut != StatutSeanceEnum.annulee
        and seance.date
        and seance.heure_debut
        and seance.heure_fin
    ):
        validate_seance_availability(
            db=db,
            patient_id=seance.patient_id,
            employee_ids=target_emp_ids,
            target_date=seance.date,
            heure_debut=seance.heure_debut,
            heure_fin=seance.heure_fin,
            exclude_seance_id=seance.id,
        )

    granted_emps = []
    if target_emp_ids is not None:
        db.query(SeanceEmploye).filter(SeanceEmploye.seance_id == seance_id).delete()
        for emp_id in target_emp_ids:
            db.add(SeanceEmploye(seance_id=seance_id, employe_id=emp_id))
            if seance.patient_id and _ensure_access(emp_id, seance.patient_id, db):
                granted_emps.append(emp_id)

    db.commit()
    for emp_id in granted_emps:
        invalidate_access_cache(emp_id)
    db.refresh(seance)
    return _enrich(seance, db)


def delete(seance_id: str, db: Session) -> None:
    seance = get_by_id(seance_id, db)
    db.delete(seance)
    db.commit()


# ── Planning récurrent ─────────────────────────────────────────────────────────

def get_planning_recurrent(patient_id: str, db: Session) -> Optional[PatientPlanningRecurrent]:
    return db.query(PatientPlanningRecurrent).filter(
        PatientPlanningRecurrent.patient_id == patient_id
    ).first()


def set_planning_recurrent(patient_id: str, data: PatientPlanningRecurrentCreate, db: Session) -> PatientPlanningRecurrent:
    from app.services import planning_service
    from datetime import timedelta

    existing = get_planning_recurrent(patient_id, db)
    if existing:
        for field, value in data.model_dump(exclude={"employe_ids"}).items():
            setattr(existing, field, value)
        db.commit()
        db.refresh(existing)
        planning = existing
    else:
        planning = PatientPlanningRecurrent(
            id=str(uuid.uuid4()),
            patient_id=patient_id,
            **data.model_dump(exclude={"employe_ids"}),
        )
        db.add(planning)
        db.commit()
        db.refresh(planning)

    today = date_type.today()
    debut = max(planning.date_debut, today)
    fin = debut + timedelta(days=planning.horizon_jours or 28)
    if planning.date_fin:
        fin = min(planning.date_fin, fin)

    created = 0
    conflicts: list[str] = []
    if debut <= fin:
        if planning.mode_generation == ModeGenerationEnum.auto:
            created, conflicts = planning_service.generer_creneaux_manuel(planning, debut, fin, db)
        else:
            conflicts = planning_service.preview_planning_conflicts(planning, debut, fin, db)

    setattr(planning, "generated_count", created)
    setattr(planning, "conflicts", conflicts)
    return planning
