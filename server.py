import re
from datetime import datetime
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
import pymysql

app = FastAPI()

DB_CONFIG = {
    "host": "TVOJ_MYSQL_HOST",
    "port": 3306,
    "user": "TVOJ_MYSQL_USER",
    "password": "TVOJ_MYSQL_PASSWORD",
    "database": "TVOJ_MYSQL_BAZA",
    "cursorclass": pymysql.cursors.DictCursor,
}


class LoginZahtev(BaseModel):
    korisnicko_ime: str
    lozinka: str
    telefon: str = ""
    device_model: str = ""


def normalizuj_telefon(tel: str) -> str:
    cifre = re.sub(r"[^0-9]", "", tel or "")
    if cifre.startswith("381"):
        cifre = "0" + cifre[3:]
    return cifre


def get_conn():
    return pymysql.connect(**DB_CONFIG)


@app.post("/login")
def login_zaposleni(podaci: LoginZahtev):
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT
                    id,
                    ime_prezime,
                    telefon,
                    inicijali,
                    aktivan,
                    korisnicko_ime,
                    lozinka,
                    is_premium
                FROM zaposleni
                WHERE korisnicko_ime = %s
                LIMIT 1
                """,
                (podaci.korisnicko_ime.strip(),),
            )
            korisnik = cur.fetchone()

        if not korisnik:
            raise HTTPException(status_code=401, detail="Pogrešno korisničko ime ili lozinka.")

        if int(korisnik["aktivan"] or 0) != 1:
            raise HTTPException(status_code=403, detail="Nalog nije aktivan.")

        if str(korisnik["lozinka"] or "").strip() != podaci.lozinka.strip():
            raise HTTPException(status_code=401, detail="Pogrešno korisničko ime ili lozinka.")

        if podaci.telefon.strip():
            tel_baza = normalizuj_telefon(korisnik["telefon"])
            tel_unos = normalizuj_telefon(podaci.telefon)
            if tel_baza and tel_baza != tel_unos:
                raise HTTPException(status_code=401, detail="Broj telefona se ne poklapa sa evidencijom.")

        sada = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        model_uredjaja = (podaci.device_model or "").strip()[:100]

        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE zaposleni
                SET device_model = %s,
                    last_seen = %s
                WHERE id = %s
                """,
                (model_uredjaja, sada, korisnik["id"]),
            )
        conn.commit()

        return {
            "status": "ok",
            "id": int(korisnik["id"]),
            "ime_prezime": korisnik["ime_prezime"] or "",
            "inicijali": korisnik["inicijali"] or "",
            "is_premium": bool(korisnik["is_premium"]),
        }
    finally:
        conn.close()
