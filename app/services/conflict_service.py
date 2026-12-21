from typing import Optional, List, Dict, Any
from datetime import date as date_type, time as time_type
from fastapi import HTTPException, status
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.models.seance import Seance, StatutSeanceEnum
from app.models.seance_employe import SeanceEmploye
from app.models.seance_groupe import SeanceGroupe, StatutSeanceGroupeEnum
from app.models.seance_groupe_participant import SeanceGroupeParticipant
from app.models.patient_groupe import PatientGroupe
from app.models.employee import Employee
from app.models.patient import Patient
from app.models.groupe import Groupe


def check_patient_conflict(
    db: Session,
    patient_id: str,
    target_date: date_type,
    heure_debut: time_type,
    heure_fin: time_type,
    exclude_seance_id: Optional[str] = None,
    exclude_seance_groupe_id: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """
    Vérifie si un patient a déjà une séance (individuelle ou de groupe) qui se chevauche
    avec l'intervalle [heure_debut, heure_fin] le jour target_date.

    Condition d'intersection stricte :
        existing.heure_debut < heure_fin AND existing.heure_fin > heure_debut
    Les séances annulées ('annulee') sont exclues car le créneau est libéré.
    """
    if not patient_id or not target_date or not heure_debut or not heure_fin:
        return None

    patient = db.query(Patient).filter(Patient.id == patient_id).first()
    patient_nom = f"{patient.prenom} {patient.nom}".strip() if patient else f"Patient {patient_id}"

    # 1. Vérifier les séances individuelles du patient
    query_indiv = db.query(Seance).filter(
        Seance.patient_id == patient_id,
        Seance.date == target_date,
        Seance.statut != StatutSeanceEnum.annulee,
        Seance.heure_debut.isnot(None),
        Seance.heure_fin.isnot(None),
        Seance.heure_debut < heure_fin,
        Seance.heure_fin > heure_debut,
    )
    if exclude_seance_id:
        query_indiv = query_indiv.filter(Seance.id != exclude_seance_id)

    conflit_indiv = query_indiv.first()
    if conflit_indiv:
        emp_links = (
            db.query(Employee)
            .join(SeanceEmploye, SeanceEmploye.employe_id == Employee.id)
            .filter(SeanceEmploye.seance_id == conflit_indiv.id)
            .all()
        )
        emp_noms = ", ".join(f"{e.prenom} {e.nom}".strip() for e in emp_links)
        avec_emp = f" avec {emp_noms}" if emp_noms else ""

        debut_str = (
            conflit_indiv.heure_debut.strftime("%H:%M")
            if conflit_indiv.heure_debut
            else "?"
        )
        fin_str = (
            conflit_indiv.heure_fin.strftime("%H:%M")
            if conflit_indiv.heure_fin
            else "?"
        )
        date_str = target_date.strftime("%d/%m/%Y")

        detail = (
            f"Conflit Patient ({patient_nom}) : {patient_nom} a déjà une séance individuelle "
            f"le {date_str} de {debut_str} à {fin_str}{avec_emp}."
        )
        return {
            "scope": "patient",
            "type": "individuelle",
            "patient_id": patient_id,
            "patient_nom": patient_nom,
            "seance_id": conflit_indiv.id,
            "target_date": target_date,
            "date_str": date_str,
            "heure_debut": debut_str,
            "heure_fin": fin_str,
            "conflit_avec": f"Séance individuelle{avec_emp}",
            "detail": detail,
        }

    # 2. Vérifier les séances de groupe où le patient est participant ou membre du groupe
    participant_seance_ids = select(SeanceGroupeParticipant.seance_groupe_id).where(
        SeanceGroupeParticipant.patient_id == patient_id
    )
    member_groupe_ids = select(PatientGroupe.groupe_id).where(
        PatientGroupe.patient_id == patient_id
    )

    query_groupe = db.query(SeanceGroupe).filter(
        SeanceGroupe.date == target_date,
        SeanceGroupe.statut != StatutSeanceGroupeEnum.annulee,
        SeanceGroupe.heure_debut.isnot(None),
        SeanceGroupe.heure_fin.isnot(None),
        SeanceGroupe.heure_debut < heure_fin,
        SeanceGroupe.heure_fin > heure_debut,
        or_(
            SeanceGroupe.id.in_(participant_seance_ids),
            SeanceGroupe.groupe_id.in_(member_groupe_ids),
        ),
    )
    if exclude_seance_groupe_id:
        query_groupe = query_groupe.filter(
            SeanceGroupe.id != exclude_seance_groupe_id
        )

    conflit_groupe = query_groupe.first()
    if conflit_groupe:
        groupe = (
            db.query(Groupe).filter(Groupe.id == conflit_groupe.groupe_id).first()
            if conflit_groupe.groupe_id
            else None
        )
        groupe_nom = groupe.nom if groupe else "Groupe"
        debut_str = (
            conflit_groupe.heure_debut.strftime("%H:%M")
            if conflit_groupe.heure_debut
            else "?"
        )
        fin_str = (
            conflit_groupe.heure_fin.strftime("%H:%M")
            if conflit_groupe.heure_fin
            else "?"
        )
        date_str = target_date.strftime("%d/%m/%Y")

        detail = (
            f"Conflit Patient ({patient_nom}) : {patient_nom} a déjà une séance de groupe "
            f"(« {groupe_nom} ») le {date_str} de {debut_str} à {fin_str}."
        )
        return {
            "scope": "patient",
            "type": "groupe",
            "patient_id": patient_id,
            "patient_nom": patient_nom,
            "seance_id": conflit_groupe.id,
            "target_date": target_date,
            "date_str": date_str,
            "heure_debut": debut_str,
            "heure_fin": fin_str,
            "conflit_avec": f"Séance de groupe « {groupe_nom} »",
            "detail": detail,
        }

    return None


def check_employee_conflict(
    db: Session,
    employee_id: str,
    target_date: date_type,
    heure_debut: time_type,
    heure_fin: time_type,
    exclude_seance_id: Optional[str] = None,
    exclude_seance_groupe_id: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """
    Vérifie si un employé a déjà une séance (individuelle ou groupe) qui se chevauche
    avec l'intervalle [heure_debut, heure_fin] le jour target_date.

    Condition d'intersection stricte :
        existing.heure_debut < heure_fin AND existing.heure_fin > heure_debut
    Les séances annulées ('annulee') sont exclues car le créneau est libéré.
    """
    if not employee_id or not target_date or not heure_debut or not heure_fin:
        return None

    # Récupérer l'employé pour le nom d'affichage
    emp = db.query(Employee).filter(Employee.id == employee_id).first()
    emp_nom = f"{emp.prenom} {emp.nom}".strip() if emp else f"Employé {employee_id}"

    # 1. Vérifier les séances individuelles
    query_indiv = (
        db.query(Seance)
        .join(SeanceEmploye, SeanceEmploye.seance_id == Seance.id)
        .filter(
            SeanceEmploye.employe_id == employee_id,
            Seance.date == target_date,
            Seance.statut != StatutSeanceEnum.annulee,
            Seance.heure_debut.isnot(None),
            Seance.heure_fin.isnot(None),
            # Chevauchement d'horaires
            Seance.heure_debut < heure_fin,
            Seance.heure_fin > heure_debut,
        )
    )
    if exclude_seance_id:
        query_indiv = query_indiv.filter(Seance.id != exclude_seance_id)

    conflit_indiv = query_indiv.first()
    if conflit_indiv:
        patient = (
            db.query(Patient).filter(Patient.id == conflit_indiv.patient_id).first()
            if conflit_indiv.patient_id
            else None
        )
        patient_nom = (
            f"{patient.prenom} {patient.nom}".strip() if patient else "Patient"
        )
        debut_str = (
            conflit_indiv.heure_debut.strftime("%H:%M")
            if conflit_indiv.heure_debut
            else "?"
        )
        fin_str = (
            conflit_indiv.heure_fin.strftime("%H:%M")
            if conflit_indiv.heure_fin
            else "?"
        )
        date_str = target_date.strftime("%d/%m/%Y")

        detail = (
            f"Conflit Psychologue ({emp_nom}) : {emp_nom} a déjà une séance individuelle "
            f"le {date_str} de {debut_str} à {fin_str} avec le patient {patient_nom}."
        )
        return {
            "scope": "employee",
            "type": "individuelle",
            "employee_id": employee_id,
            "employee_nom": emp_nom,
            "seance_id": conflit_indiv.id,
            "target_date": target_date,
            "date_str": date_str,
            "heure_debut": debut_str,
            "heure_fin": fin_str,
            "conflit_avec": f"Séance individuelle avec {patient_nom}",
            "detail": detail,
        }

    # 2. Vérifier les séances de groupe
    query_groupe = db.query(SeanceGroupe).filter(
        SeanceGroupe.employe_id == employee_id,
        SeanceGroupe.date == target_date,
        SeanceGroupe.statut != StatutSeanceGroupeEnum.annulee,
        SeanceGroupe.heure_debut.isnot(None),
        SeanceGroupe.heure_fin.isnot(None),
        # Chevauchement d'horaires
        SeanceGroupe.heure_debut < heure_fin,
        SeanceGroupe.heure_fin > heure_debut,
    )
    if exclude_seance_groupe_id:
        query_groupe = query_groupe.filter(
            SeanceGroupe.id != exclude_seance_groupe_id
        )

    conflit_groupe = query_groupe.first()
    if conflit_groupe:
        groupe = (
            db.query(Groupe).filter(Groupe.id == conflit_groupe.groupe_id).first()
            if conflit_groupe.groupe_id
            else None
        )
        groupe_nom = groupe.nom if groupe else "Groupe"
        debut_str = (
            conflit_groupe.heure_debut.strftime("%H:%M")
            if conflit_groupe.heure_debut
            else "?"
        )
        fin_str = (
            conflit_groupe.heure_fin.strftime("%H:%M")
            if conflit_groupe.heure_fin
            else "?"
        )
        date_str = target_date.strftime("%d/%m/%Y")

        detail = (
            f"Conflit Psychologue ({emp_nom}) : {emp_nom} a déjà une séance de groupe "
            f"(« {groupe_nom} ») le {date_str} de {debut_str} à {fin_str}."
        )
        return {
            "scope": "employee",
            "type": "groupe",
            "employee_id": employee_id,
            "employee_nom": emp_nom,
            "seance_id": conflit_groupe.id,
            "target_date": target_date,
            "date_str": date_str,
            "heure_debut": debut_str,
            "heure_fin": fin_str,
            "conflit_avec": f"Séance collective groupe « {groupe_nom} »",
            "detail": detail,
        }

    return None


def check_seance_conflicts(
    db: Session,
    patient_id: Optional[str],
    employee_ids: Optional[List[str]],
    target_date: date_type,
    heure_debut: time_type,
    heure_fin: time_type,
    exclude_seance_id: Optional[str] = None,
    exclude_seance_groupe_id: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Vérifie simultanément la disponibilité du patient ET des psychologues assignés.
    Retourne le détail exact de chaque conflit trouvé.
    """
    patient_conflict: Optional[Dict[str, Any]] = None
    employee_conflicts: List[Dict[str, Any]] = []
    details: List[str] = []

    if patient_id and target_date and heure_debut and heure_fin:
        patient_conflict = check_patient_conflict(
            db=db,
            patient_id=patient_id,
            target_date=target_date,
            heure_debut=heure_debut,
            heure_fin=heure_fin,
            exclude_seance_id=exclude_seance_id,
            exclude_seance_groupe_id=exclude_seance_groupe_id,
        )
        if patient_conflict:
            details.append(patient_conflict["detail"])

    if employee_ids and target_date and heure_debut and heure_fin:
        seen_emps = set()
        for emp_id in employee_ids:
            if not emp_id or str(emp_id) in seen_emps:
                continue
            seen_emps.add(str(emp_id))
            conflit = check_employee_conflict(
                db=db,
                employee_id=str(emp_id),
                target_date=target_date,
                heure_debut=heure_debut,
                heure_fin=heure_fin,
                exclude_seance_id=exclude_seance_id,
                exclude_seance_groupe_id=exclude_seance_groupe_id,
            )
            if conflit:
                employee_conflicts.append(conflit)
                details.append(conflit["detail"])

    has_conflict = bool(details)
    summary = (
        "Conflit d'horaires :\n• " + "\n• ".join(details)
        if details
        else ""
    )
    return {
        "has_conflict": has_conflict,
        "patient_conflict": patient_conflict,
        "employee_conflicts": employee_conflicts,
        "details": details,
        "summary": summary,
    }


def validate_seance_availability(
    db: Session,
    patient_id: Optional[str],
    employee_ids: Optional[List[str]],
    target_date: date_type,
    heure_debut: time_type,
    heure_fin: time_type,
    exclude_seance_id: Optional[str] = None,
    exclude_seance_groupe_id: Optional[str] = None,
) -> None:
    """
    Vérifie que ni le patient ni aucun psychologue assigné n'a de conflit sur ce créneau.
    Lève HTTPException(409) avec le détail exact des conflits trouvés.
    """
    res = check_seance_conflicts(
        db=db,
        patient_id=patient_id,
        employee_ids=employee_ids,
        target_date=target_date,
        heure_debut=heure_debut,
        heure_fin=heure_fin,
        exclude_seance_id=exclude_seance_id,
        exclude_seance_groupe_id=exclude_seance_groupe_id,
    )
    if res["has_conflict"]:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=res["summary"],
        )


def validate_group_seance_availability(
    db: Session,
    groupe_id: str,
    employee_id: Optional[str],
    target_date: date_type,
    heure_debut: time_type,
    heure_fin: time_type,
    exclude_seance_groupe_id: Optional[str] = None,
) -> None:
    """
    Vérifie la disponibilité de l'animateur ET des patients membres du groupe.
    Lève HTTPException(409) avec le détail exact de chaque conflit.
    """
    if not target_date or not heure_debut or not heure_fin:
        return

    details: List[str] = []

    if employee_id:
        emp_c = check_employee_conflict(
            db=db,
            employee_id=employee_id,
            target_date=target_date,
            heure_debut=heure_debut,
            heure_fin=heure_fin,
            exclude_seance_groupe_id=exclude_seance_groupe_id,
        )
        if emp_c:
            details.append(emp_c["detail"])

    # Vérifier les patients membres du groupe (et participants déjà enregistrés s'il s'agit d'une MAJ)
    patient_ids = {
        r[0]
        for r in db.query(PatientGroupe.patient_id)
        .filter(PatientGroupe.groupe_id == groupe_id)
        .all()
    }
    if exclude_seance_groupe_id:
        part_ids = {
            r[0]
            for r in db.query(SeanceGroupeParticipant.patient_id)
            .filter(SeanceGroupeParticipant.seance_groupe_id == exclude_seance_groupe_id)
            .all()
        }
        patient_ids |= part_ids

    for pid in patient_ids:
        pat_c = check_patient_conflict(
            db=db,
            patient_id=pid,
            target_date=target_date,
            heure_debut=heure_debut,
            heure_fin=heure_fin,
            exclude_seance_groupe_id=exclude_seance_groupe_id,
        )
        if pat_c:
            details.append(pat_c["detail"])

    if details:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Conflit d'horaires :\n• " + "\n• ".join(details),
        )


def validate_employees_no_conflict(
    db: Session,
    employee_ids: Optional[List[str]],
    target_date: date_type,
    heure_debut: time_type,
    heure_fin: time_type,
    exclude_seance_id: Optional[str] = None,
    exclude_seance_groupe_id: Optional[str] = None,
) -> None:
    """
    Compatibilité ascendante : vérifie uniquement les employés.
    """
    validate_seance_availability(
        db=db,
        patient_id=None,
        employee_ids=employee_ids,
        target_date=target_date,
        heure_debut=heure_debut,
        heure_fin=heure_fin,
        exclude_seance_id=exclude_seance_id,
        exclude_seance_groupe_id=exclude_seance_groupe_id,
    )
