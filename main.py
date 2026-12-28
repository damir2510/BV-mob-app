import urllib.request
import urllib.parse
import json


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

        # 1. Lista aparata zaduženih na radnika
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

        # Pronađi aparat po bar_kod ili inventarni_broj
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

        # 2. Ažuriranje pri skeniranju
        if akcija == "azuriraj":
            sada_dt = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            sada_date = datetime.now().strftime("%Y-%m-%d")
            lokacija_naziv = dobij_mesto_iz_gps(gps_koordinate) if gps_koordinate else (aparat.get("zadnja_lokacija") or "")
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

            # Osveži aparat i listu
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

        # 3. Istorija provera za aparat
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
