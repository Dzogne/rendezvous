# API de prise de rendez-vous médicaux : Python (>= 3.10) + FastAPI + SQLite
# Installation : pip install fastapi uvicorn
# Lancement    : uvicorn rendezvous:app --reload
# Documentation interactive : http://localhost:8000/docs
import os
import sqlite3
from datetime import datetime

from fastapi import Depends, FastAPI, HTTPException
from pydantic import BaseModel, ConfigDict, Field

DB_PATH = os.getenv("DB_PATH", "rendezvous.db")


def connecter() -> sqlite3.Connection:
    con = sqlite3.connect(DB_PATH, check_same_thread=False)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    return con


def initialiser() -> None:
    con = connecter()
    con.executescript("""
        CREATE TABLE IF NOT EXISTS medecins (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            nom TEXT NOT NULL,
            specialite TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS rendez_vous (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            medecin_id INTEGER NOT NULL REFERENCES medecins(id),
            patient TEXT NOT NULL,
            debut TEXT NOT NULL,
            statut TEXT NOT NULL DEFAULT 'prevu'
        );
        -- Un médecin ne peut pas avoir deux rendez-vous actifs sur le même créneau
        CREATE UNIQUE INDEX IF NOT EXISTS creneau_unique
            ON rendez_vous (medecin_id, debut) WHERE statut = 'prevu';
    """)
    con.close()


def get_db():
    con = connecter()
    try:
        yield con
    finally:
        con.close()


class Medecin(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    nom: str = Field(min_length=1)
    specialite: str = Field(min_length=1)


class RendezVous(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    medecin_id: int
    patient: str = Field(min_length=1)
    debut: datetime  # ex. 2027-01-15T09:30 (heure locale)


initialiser()
app = FastAPI(title="API Rendez-vous médicaux")


def verifier_creneau(debut: datetime) -> str:
    if debut.tzinfo is not None:
        raise HTTPException(422, "Indiquez l'heure locale, sans fuseau")
    if debut <= datetime.now():
        raise HTTPException(422, "La date doit être dans le futur")
    if debut.minute not in (0, 30) or debut.second or debut.microsecond:
        raise HTTPException(422, "Créneaux de 30 minutes uniquement (hh:00 ou hh:30)")
    if not 8 <= debut.hour < 17:
        raise HTTPException(422, "Rendez-vous entre 08:00 et 17:00")
    return debut.isoformat(timespec="minutes")


def lire_rdv(con: sqlite3.Connection, rdv_id: int) -> dict:
    ligne = con.execute("SELECT * FROM rendez_vous WHERE id = ?", (rdv_id,)).fetchone()
    if ligne is None:
        raise HTTPException(404, "Rendez-vous introuvable")
    return dict(ligne)


@app.post("/medecins", status_code=201)
def creer_medecin(m: Medecin, con=Depends(get_db)):
    with con:
        cur = con.execute("INSERT INTO medecins (nom, specialite) VALUES (?, ?)",
                          (m.nom, m.specialite))
    return {"id": cur.lastrowid, **m.model_dump()}


@app.get("/medecins")
def lister_medecins(specialite: str | None = None, con=Depends(get_db)):
    requete, params = "SELECT * FROM medecins", ()
    if specialite:
        requete, params = requete + " WHERE specialite LIKE ?", (f"%{specialite}%",)
    return [dict(l) for l in con.execute(requete, params)]


@app.post("/rendez-vous", status_code=201)
def creer_rdv(r: RendezVous, con=Depends(get_db)):
    debut = verifier_creneau(r.debut)
    if con.execute("SELECT 1 FROM medecins WHERE id = ?", (r.medecin_id,)).fetchone() is None:
        raise HTTPException(404, "Médecin introuvable")
    try:
        with con:
            cur = con.execute(
                "INSERT INTO rendez_vous (medecin_id, patient, debut) VALUES (?, ?, ?)",
                (r.medecin_id, r.patient, debut))
    except sqlite3.IntegrityError:
        raise HTTPException(409, "Créneau déjà réservé")
    return lire_rdv(con, cur.lastrowid)


@app.get("/rendez-vous")
def lister_rdv(medecin_id: int | None = None, con=Depends(get_db)):
    requete, params = "SELECT * FROM rendez_vous", ()
    if medecin_id is not None:
        requete, params = requete + " WHERE medecin_id = ?", (medecin_id,)
    return [dict(l) for l in con.execute(requete + " ORDER BY debut", params)]


@app.put("/rendez-vous/{rdv_id}")
def modifier_rdv(rdv_id: int, r: RendezVous, con=Depends(get_db)):
    if lire_rdv(con, rdv_id)["statut"] != "prevu":
        raise HTTPException(409, "Ce rendez-vous est annulé")
    debut = verifier_creneau(r.debut)
    if con.execute("SELECT 1 FROM medecins WHERE id = ?", (r.medecin_id,)).fetchone() is None:
        raise HTTPException(404, "Médecin introuvable")
    try:
        with con:
            con.execute(
                "UPDATE rendez_vous SET medecin_id = ?, patient = ?, debut = ? WHERE id = ?",
                (r.medecin_id, r.patient, debut, rdv_id))
    except sqlite3.IntegrityError:
        raise HTTPException(409, "Créneau déjà réservé")
    return lire_rdv(con, rdv_id)


@app.delete("/rendez-vous/{rdv_id}")
def annuler_rdv(rdv_id: int, con=Depends(get_db)):
    lire_rdv(con, rdv_id)
    with con:
        con.execute("UPDATE rendez_vous SET statut = 'annule' WHERE id = ?", (rdv_id,))
    return lire_rdv(con, rdv_id)
