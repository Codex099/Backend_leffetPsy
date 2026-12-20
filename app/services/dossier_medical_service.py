from datetime import datetime, timezone

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.models.dossier_medical import DossierMedical
from app.models.patient import Patient
from app.schemas.dossier_medical import DossierMedicalUpdate


def _attach_patient_fields(dossier: DossierMedical, db: Session) -> DossierMedical:
    """Enrichit le DossierMedical avec les champs démographiques stockés sur Patient."""
    patient = db.query(Patient).filter(Patient.id == dossier.patient_id).first()
    if patient:
        setattr(dossier, "date_naissance", patient.date_naissance)
        setattr(dossier, "nombre_freres_soeurs", patient.nombre_freres_soeurs)
        setattr(dossier, "rang_fratrie", patient.ordre_naissance)
    return dossier


def get_by_patient(patient_id: str, db: Session) -> DossierMedical:
    d = db.query(DossierMedical).filter(DossierMedical.patient_id == patient_id).first()
    if not d:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Dossier médical introuvable")
    return _attach_patient_fields(d, db)


def update(patient_id: str, data: DossierMedicalUpdate, employee_id: str, db: Session) -> DossierMedical:
    dossier = db.query(DossierMedical).filter(DossierMedical.patient_id == patient_id).first()
    if not dossier:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Dossier médical introuvable")

    payload = data.model_dump(exclude_unset=True)

    # Synchroniser les champs démographiques portés par le modèle Patient
    patient_fields = {}
    if "date_naissance" in payload:
        patient_fields["date_naissance"] = payload.pop("date_naissance")
    if "nombre_freres_soeurs" in payload:
        patient_fields["nombre_freres_soeurs"] = payload.pop("nombre_freres_soeurs")
    if "rang_fratrie" in payload:
        patient_fields["ordre_naissance"] = payload.pop("rang_fratrie")

    if patient_fields:
        patient = db.query(Patient).filter(Patient.id == patient_id).first()
        if patient:
            for k, v in patient_fields.items():
                setattr(patient, k, v)

    for field, value in payload.items():
        setattr(dossier, field, value)
    dossier.mis_a_jour_par = employee_id
    dossier.date_maj = datetime.now(timezone.utc)
    db.commit()
    db.refresh(dossier)
    return _attach_patient_fields(dossier, db)
