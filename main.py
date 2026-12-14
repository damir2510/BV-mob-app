from datetime import datetime
import os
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


@app.after_request
def add_cors_headers(response):
    response.headers["Access-Control-Allow-Origin"] = "*"
    response.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
    response.headers["Access-Control-Allow-Headers"] = "Content-Type, Authorization"
    return response


@app.post("/login")
def login_zaposleni():
    podaci = request.get_json(silent=True) or {}
    korisnicko_ime = str(podaci.get("korisnicko_ime") or "").strip().lower()
    lozinka = str(podaci.get("lozinka") or "").strip()
    device_model = str(podaci.get("device_model") or "").strip()[:100]

    if not korisnicko_ime or not lozinka:
        return jsonify({"status": "error", "detail": "Unesite korisničko ime i lozinku."}), 400

    conn = get_conn()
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
        cur.close()
        conn.close()


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port, debug=False)
