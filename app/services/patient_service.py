import uuid
from datetime import date
from typing import List, Optional

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.models.patient import Patient, SexeEnum
from app.models.patient_parent import PatientParent
from app.models.parent import Parent
from app.models.dossier_medical import DossierMedical
from app.models.employee_patient_access import EmployeePatientAccess
from app.schemas.patient import PatientCreate, PatientUpdate, AssocierParentRequest
from app.services.access_control_service import get_accessible_patient_ids, invalidate_access_cache



def _get_max_birth_date(age_min: int) -> date:
    today = date.today()
    try:
        return today.replace(year=today.year - age_min)
    except ValueError:
        return today.replace(year=today.year - age_min, day=28)


def _get_min_birth_date(age_max: int) -> date:
    today = date.today()
    try:
        return today.replace(year=today.year - age_max - 1)
    except ValueError:
        return today.replace(year=today.year - age_max - 1, day=28)


def get_all(
    employee,
    db: Session,
    actif: Optional[bool] = None,
    sexe: Optional[SexeEnum] = None,
    age_min: Optional[int] = None,
    age_max: Optional[int] = None,
    limit: int = 100,
    offset: int = 0,
) -> List[Patient]:
    patient_ids = get_accessible_patient_ids(employee, db)
    q = db.query(Patient)
    if patient_ids is not None:
        q = q.filter(Patient.id.in_(patient_ids))
    if actif is not None:
        q = q.filter(Patient.est_actif == actif)
    if sexe is not None:
        q = q.filter(Patient.sexe == sexe)
    if age_min is not None:
        q = q.filter(Patient.date_naissance.isnot(None), Patient.date_naissance <= _get_max_birth_date(age_min))
    if age_max is not None:
        q = q.filter(Patient.date_naissance.isnot(None), Patient.date_naissance > _get_min_birth_date(age_max))
    return q.offset(offset).limit(limit).all()



def get_by_id(patient_id: str, db: Session) -> Patient:
    p = db.query(Patient).filter(Patient.id == patient_id).first()
    if not p:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Patient introuvable")
    return p


def create(data: PatientCreate, db: Session, creator_employee=None) -> Patient:
    patient = Patient(id=str(uuid.uuid4()), **data.model_dump())
    db.add(patient)
    db.flush()

    # Créer automatiquement un dossier médical vide
    dossier = DossierMedical(id=str(uuid.uuid4()), patient_id=patient.id)
    db.add(dossier)

    # Donner immédiatement accès au créateur non-admin
    if creator_employee is not None and getattr(creator_employee, "role", None) != "admin":
        db.add(EmployeePatientAccess(employee_id=creator_employee.id, patient_id=patient.id))

    db.commit()
    if creator_employee is not None and getattr(creator_employee, "role", None) != "admin":
        invalidate_access_cache(creator_employee.id)
    db.refresh(patient)
    return patient


def update(patient_id: str, data: PatientUpdate, db: Session) -> Patient:
    patient = get_by_id(patient_id, db)
    for field, value in data.model_dump(exclude_unset=True).items():
        setattr(patient, field, value)
    db.commit()
    db.refresh(patient)
    return patient


def delete(patient_id: str, db: Session) -> None:
    patient = get_by_id(patient_id, db)
    db.delete(patient)
    db.commit()


def associer_parent(patient_id: str, data: AssocierParentRequest, db: Session) -> dict:
    # Vérifier que le patient et le parent existent
    get_by_id(patient_id, db)
    if not db.query(Parent).filter(Parent.id == data.parent_id).first():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Parent introuvable")

    # Si déjà associé, mettre à jour son rôle au lieu d'échouer avec 409
    existing = (
        db.query(PatientParent)
        .filter(PatientParent.patient_id == patient_id, PatientParent.parent_id == data.parent_id)
        .first()
    )
    if existing:
        existing.role = data.role
        db.commit()
        return {"message": "Rôle du parent mis à jour avec succès", "updated": True}

    lien = PatientParent(patient_id=patient_id, parent_id=data.parent_id, role=data.role)
    db.add(lien)
    db.commit()
    return {"message": "Parent associé avec succès", "created": True}


def dissocier_parent(patient_id: str, parent_id: str, db: Session) -> None:
    get_by_id(patient_id, db)
    lien = (
        db.query(PatientParent)
        .filter(PatientParent.patient_id == patient_id, PatientParent.parent_id == parent_id)
        .first()
    )
    if not lien:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Association introuvable")
    db.delete(lien)
    db.commit()


def get_parents(patient_id: str, db: Session) -> list:
    rows = (
        db.query(PatientParent)
        .filter(PatientParent.patient_id == patient_id)
        .all()
    )
    if not rows:
        return []
    parent_ids = [r.parent_id for r in rows]
    parents_by_id = {
        p.id: p for p in db.query(Parent).filter(Parent.id.in_(parent_ids)).all()
    }
    res = []
    for r in rows:
        parent = parents_by_id.get(r.parent_id)
        if parent:
            res.append({
                "patient_id": r.patient_id,
                "parent_id": r.parent_id,
                "role": r.role,
                "parent": {
                    "id": parent.id,
                    "nom": parent.nom,
                    "prenom": parent.prenom,
                    "telephone": parent.telephone,
                    "etat_civil": parent.etat_civil,
                    "adresse": parent.adresse
                }
            })
    return res

