from datetime import datetime
import json
import os
import unicodedata
import urllib.parse
import urllib.request
from flask import Flask, jsonify, make_response, request
from flask_cors import CORS
import mysql.connector

app = Flask(__name__)
CORS(
    app,
    resources={
        r"/*": {
            "origins": "*",
            "methods": ["GET", "POST", "OPTIONS"],
            "allow_headers": ["Content-Type", "Authorization"],
        }
    },
)

DB_CONFIG = {
    "host": os.environ.get("AIVEN_HOST"),
    "port": int(os.environ.get("AIVEN_PORT", 27698)),
    "user": os.environ.get("AIVEN_USER"),
    "password": os.environ.get("AIVEN_PASSWORD"),
    "database": os.environ.get("AIVEN_DB", "defaultdb"),
    "ssl_disabled": False,
}


def get_conn():
    return mysql.connector.connect(**DB_CONFIG)


def normalizuj_kljuc(tekst):
    if not tekst:
        return ""
    s = str(tekst).strip().lower()
    zamene = {"č": "c", "ć": "c", "ž": "z", "š": "s", "đ": "dj"}
    for k, v in zamene.items():
        s = s.replace(k, v)
    s = unicodedata.normalize("NFKD", s)
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    return " ".join(s.split())


def dobij_mesto_iz_gps(gps_str):
    if not gps_str or "," not in str(gps_str):
        return str(gps_str or "").strip()
    try:
        delovi = [x.strip() for x in str(gps_str).split(",", 1)]
        lat, lon = float(delovi[0]), float(delovi[1])
        url = (
            "https://nominatim.openstreetmap.org/reverse"
            f"?format=jsonv2&lat={urllib.parse.quote(str(lat))}&lon={urllib.parse.quote(str(lon))}"
        )
        req = urllib.request.Request(
            url,
            headers={"User-Agent": "BvSkenerApp/1.0 (contact@bv-system.local)"},
        )
        with urllib.request.urlopen(req, timeout=4) as resp:
            podaci = json.loads(resp.read().decode("utf-8"))
        addr = podaci.get("address") or {}
        mesto = (
            addr.get("city")
            or addr.get("town")
            or addr.get("village")
            or addr.get("municipality")
            or addr.get("county")
        )
        return str(mesto).strip() if mesto else str(gps_str).strip()
    except Exception:
        return str(gps_str).strip()


@app.after_request
def add_cors_headers(response):
    response.headers["Access-Control-Allow-Origin"] = "*"
    response.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
    response.headers["Access-Control-Allow-Headers"] = "Content-Type, Authorization"
    return response


@app.route("/klijenti", methods=["POST", "OPTIONS"])
def dodaj_klijenta():
    if request.method == "OPTIONS":
        return make_response("", 204)

    data = request.get_json(silent=True) or {}
    klijent = " ".join(str(data.get("klijent") or "").split()).strip()
    mesto = " ".join(str(data.get("mesto") or "").split()).strip()

    if not klijent or not mesto:
        return jsonify({
            "status": "error",
            "ok": False,
            "detail": "Naziv klijenta i mesto su obavezni.",
            "error": "Naziv klijenta i mesto su obavezni.",
        }), 400

    klijent_norm = normalizuj_kljuc(klijent)
    mesto_norm = normalizuj_kljuc(mesto)

    conn = get_conn()
    cursor = None
    try:
        cursor = conn.cursor(dictionary=True)

        cursor.execute("SELECT id, klijent, mesto FROM klijenti")
        postojeci_redovi = cursor.fetchall() or []
        for red in postojeci_redovi:
            if (
                normalizuj_kljuc(red.get("klijent")) == klijent_norm
                and normalizuj_kljuc(red.get("mesto")) == mesto_norm
            ):
                return jsonify({
                    "status": "error",
                    "ok": False,
                    "duplicate": True,
                    "detail": "Klijent sa istim nazivom i mestom već postoji.",
                    "error": "Klijent sa istim nazivom i mestom već postoji.",
                }), 409

        cursor.execute(
            "INSERT INTO klijenti (klijent, mesto) VALUES (%s, %s)",
            (klijent, mesto),
        )
        conn.commit()

        return jsonify({
            "status": "ok",
            "ok": True,
            "id": int(cursor.lastrowid),
            "klijent": klijent,
            "mesto": mesto,
        }), 201
    finally:
        if cursor is not None:
            cursor.close()
        conn.close()


@app.get("/nalog-opcije")
def get_nalog_opcije():
    conn = get_conn()
    cur = None
    try:
        cur = conn.cursor(dictionary=True)

        cur.execute(
            """
            SELECT DISTINCT TRIM(ime_prezime) AS vrednost
            FROM zaposleni
            WHERE aktivan = 1 AND TRIM(COALESCE(ime_prezime, '')) <> ''
            ORDER BY vrednost ASC
            """
        )
        inspektori = [r["vrednost"] for r in (cur.fetchall() or [])]

        def distinct_kolona(kolona):
            cur.execute(
                f"""
                SELECT DISTINCT TRIM({kolona}) AS vrednost
                FROM Brojevi_posla
                WHERE TRIM(COALESCE({kolona}, '')) <> ''
                  AND TRIM({kolona}) <> '-'
                ORDER BY vrednost ASC
                """
            )
            return [r["vrednost"] for r in (cur.fetchall() or [])]

        return jsonify({
            "status": "ok",
            "inspektori": inspektori,
            "vrste_posla": distinct_kolona("Vrsta_posla"),
            "vrste_robe": distinct_kolona("Vrsta_robe"),
            "robe": distinct_kolona("Roba"),
            "mesta_kontrole": distinct_kolona("Mesto_kontrole"),
            "mesta": distinct_kolona("Mesto"),
        }), 200
    finally:
        if cur is not None:
            cur.close()
        conn.close()


def _sledeci_br_posla(cur, godina):
    cur.execute(
        """
        SELECT Br_posla
        FROM Brojevi_posla
        WHERE Br_posla LIKE %s
        FOR UPDATE
        """,
        (f"%/{godina}",),
    )
    max_br = 0
    for r in cur.fetchall() or []:
        raw = str(r.get("Br_posla") or "").strip()
        if "/" not in raw:
            continue
        levo, desno = raw.split("/", 1)
        if desno.strip() == str(godina) and levo.strip().isdigit():
            max_br = max(max_br, int(levo.strip()))
    return f"{max_br + 1}/{godina}"


@app.route("/brojevi-posla", methods=["POST", "OPTIONS"])
def kreiraj_nalog():
    if request.method == "OPTIONS":
        return make_response("", 204)

    podaci = request.get_json(silent=True) or {}

    inspektor = " ".join(str(podaci.get("inspektor") or "").split()).strip()
    vrsta_posla = " ".join(str(podaci.get("vrsta_posla") or "").split()).strip()
    vrsta_robe = " ".join(str(podaci.get("vrsta_robe") or "").split()).strip()
    roba = " ".join(str(podaci.get("roba") or "").split()).strip()
    klijent = " ".join(str(podaci.get("klijent") or "").split()).strip()
    mesto_klijenta = " ".join(str(podaci.get("mesto_klijenta") or "").split()).strip()
    mesto_kontrole = " ".join(str(podaci.get("mesto_kontrole") or "").split()).strip()
    mesto = " ".join(str(podaci.get("mesto") or "").split()).strip()
    izvoz = "Da" if bool(podaci.get("izvoz")) else "Ne"
    dupla_nom = bool(podaci.get("dupla_nominacija"))
    klijent_2 = " ".join(str(podaci.get("klijent_2") or "").split()).strip() if dupla_nom else ""
    mesto_klijenta_2 = (
        " ".join(str(podaci.get("mesto_klijenta_2") or "").split()).strip() if dupla_nom else ""
    )
    napomena = str(podaci.get("napomena") or "").strip()

    obavezno = {
        "inspektor": inspektor,
        "vrsta_posla": vrsta_posla,
        "vrsta_robe": vrsta_robe,
        "roba": roba,
        "klijent": klijent,
        "mesto_klijenta": mesto_klijenta,
        "mesto_kontrole": mesto_kontrole,
        "mesto": mesto,
    }
    if dupla_nom and (not klijent_2 or not mesto_klijenta_2):
        return jsonify({
            "status": "error",
            "detail": "Kod duple nominacije su obavezni Klijent 2 i Mesto klijenta 2.",
        }), 400

    nedostaje = [k for k, v in obavezno.items() if not v]
    if nedostaje:
        return jsonify({
            "status": "error",
            "detail": f"Popunite obavezna polja: {', '.join(nedostaje)}.",
        }), 400

    conn = get_conn()
    cur = None
    try:
        conn.start_transaction()
        cur = conn.cursor(dictionary=True)

        godina = datetime.now().year
        datum_sql = datetime.now().strftime("%Y-%m-%d")

        for _ in range(5):
            novi_br_posla = _sledeci_br_posla(cur, godina)
            try:
                cur.execute(
                    """
                    INSERT INTO Brojevi_posla (
                        Br_posla,
                        Datum,
                        Inspektor,
                        Vrsta_posla,
                        Vrsta_robe,
                        Roba,
                        Klijent,
                        Mesto_klijenta,
                        Klijent_2,
                        Mesto_klijenta_2,
                        Mesto_kontrole,
                        Mesto,
                        Status_naloga,
                        Izvoz,
                        Napomena
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        novi_br_posla,
                        datum_sql,
                        inspektor,
                        vrsta_posla,
                        vrsta_robe,
                        roba,
                        klijent,
                        mesto_klijenta,
                        klijent_2 or None,
                        mesto_klijenta_2 or None,
                        mesto_kontrole,
                        mesto,
                        "Otvoren",
                        izvoz,
                        napomena or None,
                    ),
                )
                conn.commit()
                return jsonify({
                    "status": "ok",
                    "id": int(cur.lastrowid),
                    "br_posla": novi_br_posla,
                    "status_naloga": "Otvoren",
                }), 201
            except mysql.connector.Error as err:
                if err.errno == 1062:
                    conn.rollback()
                    continue
                conn.rollback()
                raise

        return jsonify({
            "status": "error",
            "detail": "Nije uspelo dodeljivanje jedinstvenog broja posla. Pokušajte ponovo.",
        }), 409
    except Exception:
        conn.rollback()
        raise
    finally:
        if cur is not None:
            cur.close()
        conn.close()


@app.get("/brojevi-posla")
def get_brojevi_posla():
    pretraga = normalizuj_kljuc(request.args.get("q", ""))

    conn = get_conn()
    cur = None
    try:
        cur = conn.cursor(dictionary=True)

        cur.execute("SELECT ime_prezime, region FROM zaposleni")
        mapa_regiona = {}
        for z in cur.fetchall() or []:
            kljuc = normalizuj_kljuc(z.get("ime_prezime"))
            if kljuc:
                mapa_regiona[kljuc] = (z.get("region") or "").strip() or "-"

        cur.execute(
            """
            SELECT *
            FROM Brojevi_posla
            WHERE LOWER(TRIM(COALESCE(Status_naloga, ''))) LIKE 'otvoren%'
            ORDER BY Datum DESC, id DESC
            """
        )

        redovi = cur.fetchall() or []
        rezultat = []

        for r in redovi:
            insp = (r.get("Inspektor") or "").strip()
            reg = mapa_regiona.get(normalizuj_kljuc(insp), "-")
            datum_val = r.get("Datum")
            datum_str = (
                datum_val.strftime("%d.%m.%Y.")
                if hasattr(datum_val, "strftime")
                else str(datum_val or "-")
            )

            k1 = (r.get("Klijent") or "").strip()
            mk1 = (r.get("Mesto_klijenta") or "").strip()
            k2 = (r.get("Klijent_2") or "").strip()
            mk2 = (r.get("Mesto_klijenta_2") or "").strip()
            dupla_nom = bool(k1 and k1 != "-" and k2 and k2 != "-")

            stavka = {
                "id": int(r["id"]),
                "br_posla": (r.get("Br_posla") or "").strip(),
                "datum": datum_str,
                "region": reg,
                "vrsta_posla": (r.get("Vrsta_posla") or "").strip(),
                "vrsta_robe": (r.get("Vrsta_robe") or "").strip(),
                "roba": (r.get("Roba") or "").strip(),
                "klijent": k1,
                "mesto_klijenta": mk1,
                "klijent_2": k2,
                "mesto_klijenta_2": mk2,
                "dupla_nominacija": dupla_nom,
                "mesto_kontrole": (r.get("Mesto_kontrole") or "").strip(),
                "mesto": (r.get("Mesto") or "").strip(),
                "status_naloga": (r.get("Status_naloga") or "Otvoren").strip(),
                "izvoz": (r.get("Izvoz") or "").strip(),
                "napomena": (r.get("Napomena") or "").strip(),
            }

            if pretraga:
                objedinjen = normalizuj_kljuc(
                    " ".join(
                        [
                            stavka["br_posla"],
                            stavka["datum"],
                            stavka["region"],
                            stavka["vrsta_posla"],
                            stavka["vrsta_robe"],
                            stavka["roba"],
                            stavka["klijent"],
                            stavka["mesto_klijenta"],
                            stavka["klijent_2"],
                            stavka["mesto_klijenta_2"],
                            stavka["mesto_kontrole"],
                            stavka["mesto"],
                            stavka["status_naloga"],
                            stavka["izvoz"],
                            stavka["napomena"],
                        ]
                    )
                )
                if not all(deo in objedinjen for deo in pretraga.split()):
                    continue

            rezultat.append(stavka)

        return jsonify({"status": "ok", "nalozi": rezultat}), 200
    finally:
        if cur is not None:
            cur.close()
        conn.close()


@app.get("/klijenti")
def get_klijenti():
    pretraga = normalizuj_kljuc(request.args.get("q", ""))

    conn = get_conn()
    cur = None
    try:
        cur = conn.cursor(dictionary=True)
        cur.execute(
            """
            SELECT
                id,
                klijent,
                mesto,
                grupacija,
                adresa,
                email,
                filijala
            FROM klijenti
            ORDER BY klijent ASC, id DESC
            """
        )
        redovi = cur.fetchall() or []
        rezultat = []

        for r in redovi:
            stavka = {
                "id": int(r["id"]),
                "klijent": (r.get("klijent") or "").strip(),
                "mesto": (r.get("mesto") or "").strip(),
                "grupacija": (r.get("grupacija") or "").strip(),
                "adresa": (r.get("adresa") or "").strip(),
                "email": (r.get("email") or "").strip(),
                "filijala": (r.get("filijala") or "").strip(),
            }

            if pretraga:
                objedinjen = normalizuj_kljuc(
                    " ".join(
                        [
                            stavka["klijent"],
                            stavka["mesto"],
                            stavka["grupacija"],
                            stavka["adresa"],
                            stavka["email"],
                            stavka["filijala"],
                        ]
                    )
                )
                if not all(deo in objedinjen for deo in pretraga.split()):
                    continue

            rezultat.append(stavka)

        return jsonify({"status": "ok", "klijenti": rezultat}), 200
    finally:
        if cur is not None:
            cur.close()
        conn.close()


@app.post("/login")
def login_zaposleni():
    podaci = request.get_json(silent=True) or {}
    korisnicko_ime = str(podaci.get("korisnicko_ime") or "").strip().lower()
    lozinka = str(podaci.get("lozinka") or "").strip()
    device_model = str(podaci.get("device_model") or "").strip()[:100]
    fcm_token = str(podaci.get("fcm_token") or "").strip()[:255]

    if not korisnicko_ime or not lozinka:
        return jsonify({"status": "error", "detail": "Unesite korisničko ime i lozinku."}), 400

    conn = get_conn()
    cur = None
    try:
        cur = conn.cursor(dictionary=True)
        cur.execute(
            """
            SELECT
                id,
                ime_prezime,
                aktivan,
                korisnicko_ime,
                lozinka,
                is_premium,
                region
            FROM zaposleni
            WHERE LOWER(TRIM(korisnicko_ime)) = %s
            LIMIT 1
            """,
            (korisnicko_ime,),
        )
        korisnik = cur.fetchone()

        if not korisnik:
            return jsonify({"status": "error", "detail": "Pogrešno korisničko ime ili lozinka."}), 401

        if int(korisnik.get("aktivan") or 0) != 1:
            return jsonify({"status": "error", "detail": "Nalog nije aktivan."}), 403

        if str(korisnik.get("lozinka") or "").strip() != lozinka:
            return jsonify({"status": "error", "detail": "Pogrešno korisničko ime ili lozinka."}), 401

        sada = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        if fcm_token:
            cur.execute(
                """
                UPDATE zaposleni
                SET device_model = %s,
                    last_seen = %s,
                    fcm_token = %s
                WHERE id = %s
                """,
                (device_model, sada, fcm_token, korisnik["id"]),
            )
        else:
            cur.execute(
                """
                UPDATE zaposleni
                SET device_model = %s,
                    last_seen = %s
                WHERE id = %s
                """,
                (device_model, sada, korisnik["id"]),
            )
        conn.commit()

        return jsonify({
            "status": "ok",
            "id": int(korisnik["id"]),
            "ime_prezime": korisnik.get("ime_prezime") or "",
            "is_premium": bool(korisnik.get("is_premium")),
            "region": korisnik.get("region") or "",
        }), 200
    finally:
        if cur is not None:
            cur.close()
        conn.close()


@app.route("/skener-opreme", methods=["POST", "OPTIONS"])
def skener_opreme():
    if request.method == "OPTIONS":
        return make_response("", 204)

    podaci = request.get_json(silent=True) or {}
    akcija = str(podaci.get("akcija") or "lista").strip().lower()
    bar_kod = str(podaci.get("bar_kod") or "").strip()
    radnik_ime = str(podaci.get("radnik_ime") or "").strip()
    gps_koordinate = str(podaci.get("gps_koordinate") or "").strip()

    conn = get_conn()
    cur = None
    try:
        cur = conn.cursor(dictionary=True)

        moji_aparati = []
        if radnik_ime:
            cur.execute(
                """
                SELECT
                    id,
                    inventarni_broj,
                    bar_kod,
                    vrsta_opreme,
                    naziv_proizvodjac,
                    proizvodjac,
                    seriski_broj,
                    trenutni_radnik,
                    zadnja_lokacija,
                    gps_koordinate,
                    status,
                    datum_kontrole,
                    vazi_do
                FROM oprema
                WHERE LOWER(TRIM(COALESCE(trenutni_radnik, ''))) = LOWER(%s)
                ORDER BY id DESC
                """,
                (radnik_ime,),
            )
            moji_aparati = cur.fetchall() or []

        if akcija == "lista":
            return jsonify({
                "status": "ok",
                "moji_aparati": moji_aparati,
            }), 200

        if not bar_kod:
            return jsonify({
                "status": "error",
                "detail": "Nedostaje bar_kod.",
            }), 400

        cur.execute(
            """
            SELECT *
            FROM oprema
            WHERE TRIM(bar_kod) = %s OR TRIM(inventarni_broj) = %s
            LIMIT 1
            """,
            (bar_kod, bar_kod),
        )
        aparat = cur.fetchone()
        if not aparat:
            return jsonify({
                "status": "error",
                "detail": "Aparat nije pronađen.",
            }), 404

        oprema_id = int(aparat["id"])

        if akcija == "azuriraj":
            sada_dt = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            sada_date = datetime.now().strftime("%Y-%m-%d")
            lokacija_naziv = (
                dobij_mesto_iz_gps(gps_koordinate)
                if gps_koordinate
                else (aparat.get("zadnja_lokacija") or "")
            )
            gps_za_upis = gps_koordinate or (aparat.get("gps_koordinate") or "")
            radnik_za_upis = radnik_ime or (aparat.get("trenutni_radnik") or "")

            cur.execute(
                """
                UPDATE oprema
                SET trenutni_radnik = %s,
                    zadnja_lokacija = %s,
                    gps_koordinate = %s,
                    datum_kontrole = %s
                WHERE id = %s
                """,
                (radnik_za_upis, lokacija_naziv, gps_za_upis, sada_date, oprema_id),
            )
            cur.execute(
                """
                INSERT INTO istorija_provera (
                    oprema_id,
                    datum_provere,
                    radnik_ime,
                    lokacija_naziv,
                    gps_koordinate
                )
                VALUES (%s, %s, %s, %s, %s)
                """,
                (oprema_id, sada_dt, radnik_za_upis, lokacija_naziv, gps_za_upis),
            )
            conn.commit()

            cur.execute("SELECT * FROM oprema WHERE id = %s LIMIT 1", (oprema_id,))
            aparat = cur.fetchone()

            if radnik_za_upis:
                cur.execute(
                    """
                    SELECT
                        id,
                        inventarni_broj,
                        bar_kod,
                        vrsta_opreme,
                        naziv_proizvodjac,
                        proizvodjac,
                        seriski_broj,
                        trenutni_radnik,
                        zadnja_lokacija,
                        gps_koordinate,
                        status,
                        datum_kontrole,
                        vazi_do
                    FROM oprema
                    WHERE LOWER(TRIM(COALESCE(trenutni_radnik, ''))) = LOWER(%s)
                    ORDER BY id DESC
                    """,
                    (radnik_za_upis,),
                )
                moji_aparati = cur.fetchall() or []

        cur.execute(
            """
            SELECT
                id,
                oprema_id,
                datum_provere,
                radnik_ime,
                lokacija_naziv,
                gps_koordinate
            FROM istorija_provera
            WHERE oprema_id = %s
            ORDER BY datum_provere DESC, id DESC
            LIMIT 30
            """,
            (oprema_id,),
        )
        istorija = cur.fetchall() or []

        return jsonify({
            "status": "ok",
            "aparat": aparat,
            "istorija": istorija,
            "moji_aparati": moji_aparati,
        }), 200
    finally:
        if cur is not None:
            cur.close()
        conn.close()


@app.route("/sacuvaj-fcm-token", methods=["POST", "OPTIONS"])
def sacuvaj_fcm_token():
    if request.method == "OPTIONS":
        resp = make_response("", 204)
        resp.headers["Access-Control-Allow-Origin"] = "*"
        resp.headers["Access-Control-Allow-Methods"] = "POST, OPTIONS"
        resp.headers["Access-Control-Allow-Headers"] = "Content-Type, Authorization"
        return resp

    podaci = request.get_json(silent=True) or {}
    korisnik_id = podaci.get("user_id") or podaci.get("id")
    fcm_token = str(podaci.get("fcm_token") or "").strip()

    if not korisnik_id or not fcm_token:
        return jsonify({"status": "error", "detail": "Nedostaje user_id ili fcm_token."}), 400

    conn = get_conn()
    cur = None
    try:
        cur = conn.cursor()
        cur.execute(
            "UPDATE zaposleni SET fcm_token = %s WHERE id = %s",
            (fcm_token, int(korisnik_id)),
        )
        conn.commit()
        if cur.rowcount == 0:
            return jsonify({"status": "error", "detail": "Korisnik nije pronađen."}), 404

        return jsonify({"status": "ok"}), 200
    finally:
        if cur is not None:
            cur.close()
        conn.close()


@app.route("/change-password", methods=["POST", "OPTIONS"])
def promeni_lozinku():
    if request.method == "OPTIONS":
        resp = make_response("", 204)
        resp.headers["Access-Control-Allow-Origin"] = "*"
        resp.headers["Access-Control-Allow-Methods"] = "POST, OPTIONS"
        resp.headers["Access-Control-Allow-Headers"] = "Content-Type, Authorization"
        return resp

    podaci = request.get_json(silent=True) or {}
    korisnik_id = podaci.get("id")
    nova_lozinka = str(podaci.get("nova_lozinka") or "").strip()

    if not korisnik_id:
        return jsonify({"status": "error", "detail": "Nedostaje ID korisnika."}), 400

    if not (4 <= len(nova_lozinka) <= 8):
        return jsonify({"status": "error", "detail": "Lozinka mora imati između 4 i 8 karaktera."}), 400

    conn = get_conn()
    cur = None
    try:
        cur = conn.cursor()
        cur.execute(
            """
            UPDATE zaposleni
            SET lozinka = %s
            WHERE id = %s
            """,
            (nova_lozinka, int(korisnik_id)),
        )
        conn.commit()
        if cur.rowcount == 0:
            return jsonify({"status": "error", "detail": "Korisnik nije pronađen."}), 404

        return jsonify({"status": "ok", "message": "Lozinka je uspešno promenjena."}), 200
    finally:
        if cur is not None:
            cur.close()
        conn.close()


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port, debug=False)
