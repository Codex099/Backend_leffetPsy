"""
Service de génération des créneaux récurrents pour les séances individuelles.

Modes :
  - auto  : appelé par le cron toutes les 24h et dès l'activation pour tous les plannings actifs.
  - manuel: déclenché via la route POST /patients/{id}/planning-recurrent/generer
            pour une période date_debut → date_fin donnée.

Formats supportés dans `jours_semaine` :
  - "lundi" (utilise planning.heure_debut / planning.heure_fin)
  - "lundi|09:00|09:45" (mode ponctuel / par jour avec horaires propres)
"""

import uuid
import logging
from datetime import date, time, timedelta
from typing import Dict, Tuple, Optional

from sqlalchemy.orm import Session

from app.models.patient_planning_recurrent import PatientPlanningRecurrent, ModeGenerationEnum
from app.models.seance import Seance, StatutSeanceEnum
from app.models.seance_employe import SeanceEmploye
from app.models.employee_patient_access import EmployeePatientAccess
from app.db.session import SessionLocal
from app.services.access_control_service import invalidate_access_cache
from app.services.conflict_service import check_seance_conflicts

logger = logging.getLogger(__name__)

# Mapping nom de jour → weekday Python (lundi=0, dimanche=6)
JOUR_TO_WEEKDAY = {
    "lundi": 0,
    "mardi": 1,
    "mercredi": 2,
    "jeudi": 3,
    "vendredi": 4,
    "samedi": 5,
    "dimanche": 6,
}


def _parse_hhmm(raw: str) -> Optional[time]:
    try:
        parts = raw.strip().split(":")
        if len(parts) < 2:
            return None
        return time(int(parts[0]), int(parts[1]))
    except Exception:
        return None


def _parse_day_entries(planning: PatientPlanningRecurrent) -> Dict[int, Tuple[Optional[time], Optional[time]]]:
    """
    Extrait les créneaux par jour de la semaine :
    retourne {weekday_int: (heure_debut, heure_fin)}.
    """
    entries: Dict[int, Tuple[Optional[time], Optional[time]]] = {}
    for raw in (planning.jours_semaine or []):
        text = str(raw).strip()
        if not text:
            continue
        parts = text.split("|")
        day_key = parts[0].strip().lower()
        if day_key not in JOUR_TO_WEEKDAY:
            continue
        wd = JOUR_TO_WEEKDAY[day_key]
        start_t = _parse_hhmm(parts[1]) if len(parts) >= 3 else None
        end_t = _parse_hhmm(parts[2]) if len(parts) >= 3 else None
        entries[wd] = (
            start_t or planning.heure_debut,
            end_t or planning.heure_fin,
        )
    return entries


def _ensure_access(emp_id: str, patient_id: str, db: Session) -> None:
    if not emp_id or not patient_id:
        return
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
        invalidate_access_cache(emp_id)


def _generate_slots(
    planning: PatientPlanningRecurrent,
    date_debut: date,
    date_fin: date,
    db: Session,
) -> tuple[int, list[str]]:
    """Génère les séances manquantes pour un planning entre date_debut et date_fin sans créer de conflit."""
    day_entries = _parse_day_entries(planning)
    emp_ids = [planning.employe_id] if planning.employe_id else None

    created = 0
    conflicts: list[str] = []
    current = date_debut
    while current <= date_fin:
        wd = current.weekday()
        if wd in day_entries:
            slot_debut, slot_fin = day_entries[wd]
            if not slot_debut or not slot_fin or slot_fin <= slot_debut:
                current += timedelta(days=1)
                continue

            # Vérifier doublon exact déjà généré
            existing = (
                db.query(Seance)
                .filter(
                    Seance.patient_id == planning.patient_id,
                    Seance.date == current,
                    Seance.heure_debut == slot_debut,
                )
                .first()
            )
            if not existing:
                res = check_seance_conflicts(
                    db=db,
                    patient_id=planning.patient_id,
                    employee_ids=emp_ids,
                    target_date=current,
                    heure_debut=slot_debut,
                    heure_fin=slot_fin,
                )

                if res["has_conflict"]:
                    details_str = " ; ".join(res["details"])
                    msg = (
                        f"Le {current.strftime('%d/%m/%Y')} ({slot_debut.strftime('%H:%M')} - {slot_fin.strftime('%H:%M')}) : "
                        f"{details_str}"
                    )
                    conflicts.append(msg)
                    logger.warning(f"[AutoPlanning] {msg}")
                else:
                    seance = Seance(
                        id=str(uuid.uuid4()),
                        patient_id=planning.patient_id,
                        date=current,
                        heure_debut=slot_debut,
                        heure_fin=slot_fin,
                        statut=StatutSeanceEnum.prevue,
                    )
                    db.add(seance)
                    db.flush()

                    # Assigner le psychologue par défaut si configuré
                    if planning.employe_id:
                        db.add(SeanceEmploye(seance_id=seance.id, employe_id=planning.employe_id))
                        _ensure_access(planning.employe_id, planning.patient_id, db)
                    created += 1
        current += timedelta(days=1)

    db.commit()
    return created, conflicts


def preview_planning_conflicts(
    planning: PatientPlanningRecurrent,
    date_debut: date,
    date_fin: date,
    db: Session,
) -> list[str]:
    """Vérifie sans écrire en base les conflits Patient / Psychologue sur une période."""
    day_entries = _parse_day_entries(planning)
    emp_ids = [planning.employe_id] if planning.employe_id else None
    conflicts: list[str] = []
    current = date_debut

    while current <= date_fin:
        wd = current.weekday()
        if wd in day_entries:
            slot_debut, slot_fin = day_entries[wd]
            if slot_debut and slot_fin and slot_fin > slot_debut:
                existing = (
                    db.query(Seance)
                    .filter(
                        Seance.patient_id == planning.patient_id,
                        Seance.date == current,
                        Seance.heure_debut == slot_debut,
                    )
                    .first()
                )
                if not existing:
                    res = check_seance_conflicts(
                        db=db,
                        patient_id=planning.patient_id,
                        employee_ids=emp_ids,
                        target_date=current,
                        heure_debut=slot_debut,
                        heure_fin=slot_fin,
                    )
                    if res["has_conflict"]:
                        details_str = " ; ".join(res["details"])
                        conflicts.append(
                            f"Le {current.strftime('%d/%m/%Y')} ({slot_debut.strftime('%H:%M')} - {slot_fin.strftime('%H:%M')}) : {details_str}"
                        )
        current += timedelta(days=1)

    return conflicts


def generer_creneaux_manuel(
    planning: PatientPlanningRecurrent,
    date_debut: date,
    date_fin: date,
    db: Session,
) -> tuple[int, list[str]]:
    """Génération manuelle pour une période donnée (déclenchée par route API)."""
    return _generate_slots(planning, date_debut, date_fin, db)


def check_and_extend_creneaux_auto(patient_id: str, db: Session) -> int:
    """
    Si le planning est en mode 'auto', vérifie si la séance finale ou presque finale
    du créneau actuel est atteinte (séances futures <= 1 ou dernière séance dans <= 7 jours).
    Génère alors automatiquement un nouveau créneau de 4 semaines (28 jours)
    à partir du lendemain de la dernière séance.
    """
    planning = (
        db.query(PatientPlanningRecurrent)
        .filter(
            PatientPlanningRecurrent.patient_id == patient_id,
            PatientPlanningRecurrent.mode_generation == ModeGenerationEnum.auto,
        )
        .first()
    )
    if not planning:
        return 0

    today = date.today()
    if planning.date_fin and planning.date_fin < today:
        return 0

    derniere_seance = (
        db.query(Seance)
        .filter(Seance.patient_id == patient_id)
        .order_by(Seance.date.desc())
        .first()
    )

    futures_prevues = (
        db.query(Seance)
        .filter(
            Seance.patient_id == patient_id,
            Seance.date >= today,
            Seance.statut == StatutSeanceEnum.prevue,
        )
        .count()
    )

    horizon_jours = planning.horizon_jours or 28
    # Si fin de créneau (0 ou 1 séance restante, ou dernière séance passée/aujourd'hui)
    if futures_prevues <= 1 or not derniere_seance or derniere_seance.date <= today:
        start_date = (derniere_seance.date + timedelta(days=1)) if (derniere_seance and derniere_seance.date >= today) else today
        end_date = start_date + timedelta(days=horizon_jours)
        if planning.date_fin:
            end_date = min(planning.date_fin, end_date)
        if start_date <= end_date:
            created, _ = _generate_slots(planning, start_date, end_date, db)
            logger.info(f"[AutoPlanning] {created} créneaux de 4 semaines générés pour le patient {patient_id}")
            return created
    return 0


def run_auto_generation() -> None:
    """
    Tâche planifiée (cron) : génère les créneaux pour tous les plannings
    en mode `auto` qui sont encore actifs.
    """
    db: Session = SessionLocal()
    try:
        today = date.today()
        plannings = (
            db.query(PatientPlanningRecurrent)
            .filter(PatientPlanningRecurrent.mode_generation == ModeGenerationEnum.auto)
            .all()
        )
        total = 0
        for p in plannings:
            if p.date_fin and p.date_fin < today:
                continue  # planning terminé
            horizon = today + timedelta(days=p.horizon_jours or 28)
            fin = min(p.date_fin, horizon) if p.date_fin else horizon
            debut = max(p.date_debut, today)
            if debut <= fin:
                c, _ = _generate_slots(p, debut, fin, db)
                total += c
        logger.info(f"[AutoPlanning] {total} créneaux générés pour {len(plannings)} plannings")
    except Exception as exc:
        logger.error(f"[AutoPlanning] Erreur : {exc}")
        db.rollback()
    finally:
        db.close()
