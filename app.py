from flask import Flask, render_template, request, jsonify
import sqlite3
from datetime import datetime
import math
import os
import tempfile

from dotenv import load_dotenv
from google import genai
load_dotenv()

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")

gemini_client = None

if GEMINI_API_KEY:
    gemini_client = genai.Client(
        api_key=GEMINI_API_KEY
    )
app = Flask(__name__)


# ==================================================
# DATABASE
# ==================================================

DATABASE = "ruralcare.db"


def get_db():
    conn = sqlite3.connect(DATABASE)
    conn.row_factory = sqlite3.Row
    return conn


def haversine_km(lat1, lng1, lat2, lng2):
    """Great-circle distance between two points, in kilometres."""
    radius = 6371.0
    dlat = math.radians(lat2 - lat1)
    dlng = math.radians(lng2 - lng1)
    a = (
        math.sin(dlat / 2) ** 2
        + math.cos(math.radians(lat1))
        * math.cos(math.radians(lat2))
        * math.sin(dlng / 2) ** 2
    )
    return radius * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def init_database():

    conn = get_db()
    cursor = conn.cursor()

    # ----------------------------------------------
    # PHARMACIES TABLE
    # ----------------------------------------------

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS pharmacies (

            id INTEGER PRIMARY KEY AUTOINCREMENT,

            name TEXT NOT NULL,

            owner_name TEXT,

            phone TEXT,

            address TEXT,

            latitude REAL,

            longitude REAL,

            created_at TEXT NOT NULL

        )
    """)


    # ----------------------------------------------
    # MEDICINE INVENTORY TABLE
    # ----------------------------------------------

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS medicine_inventory (

            id INTEGER PRIMARY KEY AUTOINCREMENT,

            pharmacy_id INTEGER NOT NULL,

            medicine_name TEXT NOT NULL,

            available INTEGER NOT NULL DEFAULT 0,

            quantity INTEGER DEFAULT 0,

            updated_at TEXT NOT NULL,

            FOREIGN KEY (pharmacy_id)
                REFERENCES pharmacies(id)

        )
    """)


    conn.commit()
    conn.close()


# ==================================================
# HOME PAGE
# ==================================================

@app.route("/")
def home():
    return render_template("index.html")


# ==================================================
# AI TRIAGE API
# ==================================================

@app.route("/api/triage", methods=["POST"])
def triage():

    data = request.get_json(silent=True) or {}

    symptoms = data.get("symptoms", [])
    details = (data.get("details") or "").strip()
    language = data.get("language", "English")


    # Make sure symptoms is a list

    if isinstance(symptoms, str):
        symptoms = [symptoms] if symptoms else []


    # Remove empty values

    symptoms = [
        str(symptom).strip()
        for symptom in symptoms
        if str(symptom).strip()
    ]


    # Combine symptoms + additional details

    combined_text = " ".join(symptoms)

    if details:
        combined_text += " " + details

    text = combined_text.lower()


    # --------------------------------------------------
    # URGENT RED FLAGS
    # --------------------------------------------------

    urgent_keywords = [
        "chest pain",
        "shortness of breath",
        "difficulty breathing",
        "severe bleeding",
        "unconscious",
        "fainting",
        "seizure"
    ]


    # --------------------------------------------------
    # MEDICAL CONSULTATION SYMPTOMS
    # --------------------------------------------------

    consultation_keywords = [
        "fever",
        "vomiting",
        "diarrhea",
        "dizziness",
        "burning urination",
        "frequent urination",
        "abdominal pain",
        "stomach pain",
        "persistent cough",
        "weakness"
    ]


    # --------------------------------------------------
    # TRIAGE LOGIC
    # --------------------------------------------------

    if any(keyword in text for keyword in urgent_keywords):

        urgency = "Urgent Care Required"

        message = (
            "Some reported symptoms may need prompt professional "
            "medical assessment. Please contact a qualified healthcare "
            "professional or local emergency service."
        )

        level = "urgent"


    elif any(keyword in text for keyword in consultation_keywords):

        urgency = "Medical Consultation Recommended"

        message = (
            "Consider speaking with a qualified healthcare professional, "
            "especially if the symptoms persist, worsen, or are concerning."
        )

        level = "consultation"


    else:

        urgency = "No Urgent Red Flag Detected"

        message = (
            "The prototype did not detect an urgent symptom from the "
            "information provided. Continue monitoring your symptoms "
            "and seek professional medical care if they persist or worsen."
        )

        level = "low"


    # --------------------------------------------------
    # API RESPONSE
    # --------------------------------------------------

    return jsonify({

        "success": True,

        "urgency": urgency,

        "level": level,

        "message": message,

        "language": language,

        "symptoms": symptoms,

        "details": details

    })


# ==================================================
# PHARMACY SEARCH API
# ==================================================

@app.route("/api/pharmacy/search", methods=["GET"])
def search_medicine():

    medicine = request.args.get("medicine", "").strip()

    if not medicine:

        return jsonify({
            "success": False,
            "message": "Please enter a medicine name."
        }), 400


    # Optional user location for distance calculation.

    try:

        user_lat = float(request.args.get("lat"))

    except (TypeError, ValueError):

        user_lat = None


    try:

        user_lng = float(request.args.get("lng"))

    except (TypeError, ValueError):

        user_lng = None


    conn = get_db()

    cursor = conn.cursor()


    # Return ALL matching pharmacies, including those
    # currently out of stock. Sorting is handled below.

    cursor.execute("""
        SELECT

            pharmacies.id AS pharmacy_id,

            pharmacies.name AS pharmacy_name,

            pharmacies.owner_name,

            pharmacies.phone,

            pharmacies.address,

            pharmacies.latitude,

            pharmacies.longitude,

            medicine_inventory.medicine_name,

            medicine_inventory.available,

            medicine_inventory.quantity,

            medicine_inventory.updated_at

        FROM medicine_inventory

        INNER JOIN pharmacies

            ON pharmacies.id = medicine_inventory.pharmacy_id

        WHERE

            LOWER(
                medicine_inventory.medicine_name
            ) LIKE LOWER(?)

    """, (f"%{medicine}%",))


    results = cursor.fetchall()

    conn.close()


    pharmacies = []


    for row in results:

        distance_km = None

        if (
            user_lat is not None
            and user_lng is not None
            and row["latitude"] is not None
            and row["longitude"] is not None
        ):

            distance_km = round(
                haversine_km(
                    user_lat,
                    user_lng,
                    row["latitude"],
                    row["longitude"]
                ),
                1
            )


        pharmacies.append({

            "pharmacy_id": row["pharmacy_id"],

            "pharmacy_name": row["pharmacy_name"],

            "owner_name": row["owner_name"],

            "phone": row["phone"],

            "address": row["address"],

            "latitude": row["latitude"],

            "longitude": row["longitude"],

            "medicine_name": row["medicine_name"],

            "available": bool(row["available"]),

            "quantity": row["quantity"],

            "updated_at": row["updated_at"],

            "distance_km": distance_km

        })


    # In-stock pharmacies first, then nearest first.

    pharmacies.sort(
        key=lambda pharmacy: (
            0 if pharmacy["available"] else 1,
            pharmacy["distance_km"]
            if pharmacy["distance_km"] is not None
            else float("inf")
        )
    )


    return jsonify({

        "success": True,

        "medicine": medicine,

        "count": len(pharmacies),

        "pharmacies": pharmacies

    })


# ==================================================
# PHARMACY REGISTRATION API
# ==================================================

@app.route("/api/pharmacy/register", methods=["POST"])
def register_pharmacy():

    data = request.get_json(silent=True) or {}


    name = (data.get("name") or "").strip()

    owner_name = (data.get("owner_name") or "").strip()

    phone = (data.get("phone") or "").strip()

    address = (data.get("address") or "").strip()

    latitude = data.get("latitude")

    longitude = data.get("longitude")


    if not name:

        return jsonify({

            "success": False,

            "message": "Pharmacy name is required."

        }), 400


    conn = get_db()

    cursor = conn.cursor()


    created_at = datetime.now().isoformat(timespec="seconds")


    cursor.execute("""
        INSERT INTO pharmacies
        (
            name,
            owner_name,
            phone,
            address,
            latitude,
            longitude,
            created_at
        )

        VALUES (?, ?, ?, ?, ?, ?, ?)

    """, (
        name,
        owner_name,
        phone,
        address,
        latitude,
        longitude,
        created_at
    ))


    pharmacy_id = cursor.lastrowid

    conn.commit()

    conn.close()


    return jsonify({

        "success": True,

        "message": "Pharmacy registered successfully.",

        "pharmacy_id": pharmacy_id

    })


# ==================================================
# PHARMACY INVENTORY UPDATE API
# ==================================================

@app.route("/api/pharmacy/inventory", methods=["POST"])
def update_inventory():

    data = request.get_json(silent=True) or {}


    pharmacy_id = data.get("pharmacy_id")

    medicine_name = (data.get("medicine_name") or "").strip()

    available = data.get("available", False)

    quantity = data.get("quantity", 0)


    if not pharmacy_id:

        return jsonify({

            "success": False,

            "message": "Pharmacy ID is required."

        }), 400


    if not medicine_name:

        return jsonify({

            "success": False,

            "message": "Medicine name is required."

        }), 400


    try:

        quantity = int(quantity)

    except (ValueError, TypeError):

        quantity = 0


    available = 1 if available else 0


    updated_at = datetime.now().isoformat(
        timespec="seconds"
    )


    conn = get_db()

    cursor = conn.cursor()


    # Check whether this pharmacy already
    # has this medicine in its inventory.

    cursor.execute("""
        SELECT id

        FROM medicine_inventory

        WHERE pharmacy_id = ?

        AND LOWER(medicine_name) = LOWER(?)

    """, (
        pharmacy_id,
        medicine_name
    ))


    existing = cursor.fetchone()


    if existing:

        cursor.execute("""
            UPDATE medicine_inventory

            SET

                available = ?,

                quantity = ?,

                updated_at = ?,

                medicine_name = ?

            WHERE id = ?

        """, (
            available,
            quantity,
            updated_at,
            medicine_name,
            existing["id"]
        ))


    else:

        cursor.execute("""
            INSERT INTO medicine_inventory
            (
                pharmacy_id,
                medicine_name,
                available,
                quantity,
                updated_at
            )

            VALUES (?, ?, ?, ?, ?)

        """, (
            pharmacy_id,
            medicine_name,
            available,
            quantity,
            updated_at
        ))


    conn.commit()

    conn.close()


    return jsonify({

        "success": True,

        "message": "Medicine availability updated successfully.",

        "medicine": medicine_name,

        "available": bool(available),

        "quantity": quantity,

        "updated_at": updated_at

    })


# ==================================================
# PHARMACY LIST API
# ==================================================

@app.route("/api/pharmacies", methods=["GET"])
def get_pharmacies():

    conn = get_db()

    cursor = conn.cursor()


    cursor.execute("""
        SELECT *

        FROM pharmacies

        ORDER BY name
    """)


    rows = cursor.fetchall()

    conn.close()


    pharmacies = []


    for row in rows:

        pharmacies.append({

            "id": row["id"],

            "name": row["name"],

            "owner_name": row["owner_name"],

            "phone": row["phone"],

            "address": row["address"],

            "latitude": row["latitude"],

            "longitude": row["longitude"],

            "created_at": row["created_at"]

        })


    return jsonify({

        "success": True,

        "count": len(pharmacies),

        "pharmacies": pharmacies

    })
@app.route("/api/pharmacy/<int:pharmacy_id>/inventory", methods=["GET"])
def get_pharmacy_inventory(pharmacy_id):

    conn = get_db()
    cursor = conn.cursor()

    cursor.execute("""
        SELECT
            id,
            medicine_name,
            available,
            quantity,
            updated_at
        FROM medicine_inventory
        WHERE pharmacy_id = ?
        ORDER BY medicine_name
    """, (pharmacy_id,))

    rows = cursor.fetchall()
    conn.close()

    inventory = []

    for row in rows:
        inventory.append({
            "id": row["id"],
            "medicine_name": row["medicine_name"],
            "available": bool(row["available"]),
            "quantity": row["quantity"],
            "updated_at": row["updated_at"]
        })

    return jsonify({
        "success": True,
        "pharmacy_id": pharmacy_id,
        "count": len(inventory),
        "inventory": inventory
    })
# ==================================================
# VOICE TRANSCRIPTION API
# ==================================================

# ==================================================
# VOICE TRANSCRIPTION API
# ==================================================

@app.route("/api/transcribe", methods=["POST"])
def transcribe_audio():

    if gemini_client is None:
        return jsonify({
            "success": False,
            "message": "Gemini API key is not configured."
        }), 500

    if "audio" not in request.files:
        return jsonify({
            "success": False,
            "message": "No audio file was received."
        }), 400

    audio_file = request.files["audio"]

    audio_bytes = audio_file.read()

    if not audio_bytes:
        return jsonify({
            "success": False,
            "message": "The recorded audio is empty."
        }), 400

    try:

        # Get selected language from frontend
        language = request.form.get("language", "English")

        language_codes = {
            "English": "en-US",
            "Hindi": "hi-IN",
            "Kannada": "kn-IN",
            "Marathi": "mr-IN",
            "Tamil": "ta-IN",
            "Telugu": "te-IN"
        }

        language_code = language_codes.get(
            language,
            "en-US"
        )

        # Save recording temporarily
        with tempfile.NamedTemporaryFile(
            delete=False,
            suffix=".webm"
        ) as temp_file:

            temp_file.write(audio_bytes)
            temp_path = temp_file.name

        print("Received audio:", len(audio_bytes), "bytes")
        print("Selected language:", language)
        print("Language code:", language_code)

        # Upload audio to Gemini Files API with the correct MIME type
        uploaded_file = gemini_client.files.upload(
            file=temp_path,
            config={"mime_type": "audio/webm"}
        )

        print("Audio uploaded:", uploaded_file.uri)
        print("Audio MIME type:", uploaded_file.mime_type)

        # Transcribe using generate_content (available in this SDK version)
        try:

            response = gemini_client.models.generate_content(
                model=os.getenv(
                    "GEMINI_TRANSCRIBE_MODEL",
                    "gemini-3.5-transcribe"
                ),
                contents=[
                    uploaded_file,
                    "Transcribe this audio exactly in its original "
                    "language (" + language + "). Return only the "
                    "transcribed text, with no extra commentary."
                ],
                config={"temperature": 0}
            )

            transcript = (response.text or "").strip()

        finally:

            # Always delete the uploaded file from Gemini
            try:
                gemini_client.files.delete(
                    name=uploaded_file.name
                )
                print(
                    "Uploaded Gemini file deleted:",
                    uploaded_file.name
                )
            except Exception as delete_error:
                print(
                    "Could not delete uploaded Gemini file:",
                    repr(delete_error)
                )

        print("Gemini transcription:", transcript)

        # Remove temporary file
        try:
            os.remove(temp_path)
        except OSError:
            pass

        if not transcript:
            return jsonify({
                "success": False,
                "message": "Gemini returned an empty transcription."
            }), 500

        return jsonify({
            "success": True,
            "text": transcript
        })

    except Exception as error:

        print("========================================")
        print("GEMINI TRANSCRIPTION ERROR:")
        print(repr(error))
        print("========================================")

        try:
            if "temp_path" in locals():
                os.remove(temp_path)
        except OSError:
            pass

        return jsonify({
            "success": False,
            "message": f"Voice transcription failed: {error}"
        }), 500


# ==================================================
# ADMIN STATS API
# ==================================================

@app.route("/api/admin/stats", methods=["GET"])
def admin_stats():

    conn = get_db()
    cursor = conn.cursor()

    pharmacies = cursor.execute(
        "SELECT COUNT(*) FROM pharmacies"
    ).fetchone()[0]

    medicines = cursor.execute(
        "SELECT COUNT(DISTINCT LOWER(medicine_name)) FROM medicine_inventory"
    ).fetchone()[0]

    conn.close()

    return jsonify({
        "pharmacies": pharmacies,
        "medicines": medicines
    })


# ==================================================
# INITIALIZE DATABASE
# ==================================================

init_database()


# ==================================================
# START APPLICATION
# ==================================================

if __name__ == "__main__":

    app.run(
        host="127.0.0.1",
        port=5000,
        debug=True
    )
