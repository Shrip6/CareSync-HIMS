from datetime import date
import json
import uuid
from datetime import datetime, date
from decimal import Decimal, InvalidOperation
from uuid import uuid4
import sys
from getpass import getpass
import os
import mysql.connector

from flask import Flask, render_template, redirect, url_for, request, flash
from flask_login import (
    LoginManager, UserMixin, login_user,
    logout_user, login_required, current_user
)
from flask_bcrypt import Bcrypt
from flask_wtf.csrf import CSRFProtect
from dotenv import load_dotenv

from models import get_db_connection, get_settings, update_settings

load_dotenv()   

app = Flask(__name__)

app.config["SECRET_KEY"] = os.getenv("SECRET_KEY")
app.config["WTF_CSRF_ENABLED"] = True

bcrypt = Bcrypt(app)
csrf = CSRFProtect(app)

login_manager = LoginManager()
login_manager.init_app(app)
login_manager.login_view = "login"
login_manager.login_message = "Please login to continue."


# USER MODEL
class User(UserMixin):
    def __init__(self, id, full_name, username, role):
        self.id = id
        self.full_name = full_name
        self.username = username
        self.role = role


# LOAD USER
@login_manager.user_loader
def load_user(user_id):
    connection = None
    cursor = None

    try:
        connection = get_db_connection()
        cursor = connection.cursor(dictionary=True)

        cursor.execute(
            """
            SELECT id, full_name, username, role
            FROM users
            WHERE id = %s AND is_active = 1
            """,
            (user_id,)
        )

        data = cursor.fetchone()

        if data:
            return User(
                data["id"],
                data["full_name"],
                data["username"],
                data["role"]
            )

    except mysql.connector.Error as error:
        app.logger.error("User loading error: %s", error)

    finally:
        if cursor:
            cursor.close()
        if connection and connection.is_connected():
            connection.close()

    return None


# LOGIN
@app.route("/", methods=["GET"])
def index():
    if current_user.is_authenticated:
        return redirect(url_for("dashboard"))
    return redirect(url_for("login"))


@app.route("/login", methods=["GET", "POST"])
def login():

    if current_user.is_authenticated:
        return redirect(url_for("dashboard"))

    if request.method == "POST":

        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")

        if not username or not password:
            flash("Please enter username and password.", "error")
            return render_template("login.html")

        connection = None
        cursor = None

        try:
            connection = get_db_connection()
            cursor = connection.cursor(dictionary=True)

            cursor.execute(
                """
                SELECT id, full_name, username, role, password_hash
                FROM users
                WHERE (username = %s OR email = %s)
                AND is_active = 1
                LIMIT 1
                """,
                (username, username)
            )

            user_data = cursor.fetchone()

            if user_data and bcrypt.check_password_hash(
                user_data["password_hash"], password
            ):

                user = User(
                    user_data["id"],
                    user_data["full_name"],
                    user_data["username"],
                    user_data["role"]
                )

                login_user(user)
                flash("Welcome back!", "success")
                return redirect(url_for("dashboard"))

            flash("Invalid username or password.", "error")

        except mysql.connector.Error:
            app.logger.exception("Login database error")
            flash("Unable to connect to the database. Please try again.", "error")

        finally:
            if cursor:
                cursor.close()
            if connection and connection.is_connected():
                connection.close()

    return render_template("login.html")


# DASHBOARD
@app.route("/dashboard")
@login_required
def dashboard():
    connection = None
    cursor = None

    # Empty database par bhi dashboard zero values show karega.
    stats = {
        "total_patients": 0,
        "today_appointments": 0,
        "occupied_beds": 0,
        "available_beds": 0,
        "total_beds": 0,
        "revenue_collected": 0
    }

    recent_activities = []

    try:
        connection = get_db_connection()
        cursor = connection.cursor(dictionary=True)

        # 1. Total registered patients
        cursor.execute("""
            SELECT COUNT(*) AS total
            FROM patients
        """)
        stats["total_patients"] = cursor.fetchone()["total"]

        # 2. Today's appointments (cancelled appointments excluded)
        cursor.execute("""
            SELECT COUNT(*) AS total
            FROM appointments
            WHERE DATE(appointment_at) = CURDATE()
            AND status != 'Cancelled'
        """)
        stats["today_appointments"] = cursor.fetchone()["total"]

        # 3. Bed status
        cursor.execute("""
            SELECT
                COUNT(*) AS total_beds,
                COALESCE(SUM(status = 'Occupied'), 0) AS occupied_beds,
                COALESCE(SUM(status = 'Available'), 0) AS available_beds
            FROM beds
        """)
        bed_data = cursor.fetchone()

        stats["total_beds"] = bed_data["total_beds"]
        stats["occupied_beds"] = bed_data["occupied_beds"]
        stats["available_beds"] = bed_data["available_beds"]

        # 4. Actual collected revenue from payments
        cursor.execute("""
            SELECT COALESCE(SUM(amount), 0) AS total_revenue
            FROM payments
        """)
        stats["revenue_collected"] = cursor.fetchone()["total_revenue"]

        # 5. Recent patient registrations
        cursor.execute("""
            SELECT
                'Patient Registered' AS activity_type,
                full_name AS description,
                uhid AS reference,
                created_at AS activity_at
            FROM patients
            ORDER BY created_at DESC
            LIMIT 5
        """)
        patient_activities = cursor.fetchall()

        # 6. Recent appointments
        cursor.execute("""
            SELECT
                'Appointment Booked' AS activity_type,
                CONCAT(
                    p.full_name,
                    ' - Dr. ',
                    d.full_name
                ) AS description,
                CAST(a.id AS CHAR) AS reference,
                a.created_at AS activity_at
            FROM appointments a
            JOIN patients p ON p.id = a.patient_id
            JOIN doctors d ON d.id = a.doctor_id
            ORDER BY a.created_at DESC
            LIMIT 5
        """)
        appointment_activities = cursor.fetchall()

        # Combine only actual database records
        recent_activities = patient_activities + appointment_activities
        recent_activities.sort(
            key=lambda activity: activity["activity_at"],
            reverse=True
        )
        recent_activities = recent_activities[:8]

    except mysql.connector.Error:
        app.logger.exception("Dashboard database error")
        flash("Dashboard data could not be loaded. Please try again.", "error")

    finally:
        if cursor:
            cursor.close()
        if connection and connection.is_connected():
            connection.close()

    return render_template(
        "dashboard.html",
        stats=stats,
        recent_activities=recent_activities
    )


# PATIENTS
@app.route("/patients", methods=["GET", "POST"])
@login_required
def patients():
    connection = None
    cursor = None

    if request.method == "POST":

        if current_user.role not in ["Admin", "Reception"]:
            flash("You are not authorized to register patients.", "error")
            return redirect(url_for("patients"))

        full_name = request.form.get("full_name", "").strip()
        date_of_birth = request.form.get("date_of_birth") or None
        gender = request.form.get("gender", "").strip()
        phone = request.form.get("phone", "").strip()
        address = request.form.get("address", "").strip()
        emergency_name = request.form.get("emergency_contact_name", "").strip()
        emergency_phone = request.form.get("emergency_contact_phone", "").strip()
        emergency_relation = request.form.get("emergency_contact_relation", "").strip()

        if not full_name or not gender or not phone:
            flash("Name, gender and phone are required.", "error")
            return redirect(url_for("patients"))

    
        try:
            connection = get_db_connection()
            cursor = connection.cursor(dictionary=True)

            # Check for an existing matching registration
            cursor.execute("""
                SELECT id, uhid
                FROM patients
                WHERE LOWER(TRIM(full_name)) = LOWER(TRIM(%s))
                AND phone = %s
                AND date_of_birth <=> %s
                LIMIT 1
            """, (full_name, phone, date_of_birth))

            existing_patient = cursor.fetchone()

            if existing_patient:
                flash(
                    "A matching patient record already exists. UHID: "
                    + existing_patient["uhid"],
                    "error"
                )
                return redirect(url_for("patients"))

            uhid = "CS" + uuid4().hex[:12].upper()

            cursor.execute("""
                INSERT INTO patients (
                    uhid, full_name, date_of_birth, gender, phone,
                    address, emergency_contact_name,
                    emergency_contact_phone,
                    emergency_contact_relation, created_by
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """, (
                uhid, full_name, date_of_birth, gender, phone,
                address or None, emergency_name or None,
                emergency_phone or None,
                emergency_relation or None, current_user.id
            ))

            connection.commit()
            flash("Patient registered successfully. UHID: " + uhid, "success")

        except mysql.connector.Error:
            if connection:
                connection.rollback()
            app.logger.exception("Patient registration error")
            flash("Unable to register patient. Please check the details.", "error")

        finally:
            if cursor:
                cursor.close()
            if connection and connection.is_connected():
                connection.close()

        return redirect(url_for("patients"))

    search_query = request.args.get("q", "").strip()
    patient_records = []

    try:
        connection = get_db_connection()
        cursor = connection.cursor(dictionary=True)

        if search_query:
            search_value = "%" + search_query + "%"
            cursor.execute("""
                SELECT id, uhid, full_name, date_of_birth,
                       gender, phone, created_at
                FROM patients
                WHERE full_name LIKE %s
                   OR uhid LIKE %s
                   OR phone LIKE %s
                ORDER BY created_at DESC
            """, (search_value, search_value, search_value))
        else:
            cursor.execute("""
                SELECT id, uhid, full_name, date_of_birth,
                       gender, phone, created_at
                FROM patients
                ORDER BY created_at DESC
            """)

        patient_records = cursor.fetchall()

    except mysql.connector.Error:
        app.logger.exception("Patient list error")
        flash("Unable to load patient records.", "error")

    finally:
        if cursor:
            cursor.close()
        if connection and connection.is_connected():
            connection.close()

    return render_template(
    "patients.html",
    patients=patient_records,
    search_query=search_query,
    today=date.today().isoformat()
)


# DOCTORS
@app.route("/doctors", methods=["GET", "POST"])
@login_required
def doctors():

    if current_user.role != "Admin":
        flash("Only Admin can manage doctor records.", "error")
        return redirect(url_for("dashboard"))

    connection = None
    cursor = None

    if request.method == "POST":

        full_name = request.form.get("full_name", "").strip()
        department = request.form.get("department", "").strip()
        speciality = request.form.get("speciality", "").strip()
        phone = request.form.get("phone", "").strip()
        email = request.form.get("email", "").strip().lower()
        fee_input = request.form.get("consultation_fee", "0").strip()

        if not full_name or not department or not speciality:
            flash("Name, department and speciality are required.", "error")
            return redirect(url_for("doctors"))

        try:
            fee = Decimal(fee_input)

            if not fee.is_finite() or fee < 0 or fee > Decimal("99999999.99"):
                raise InvalidOperation

        except (InvalidOperation, ValueError):
            flash("Please enter a valid consultation fee.", "error")
            return redirect(url_for("doctors"))

        connection = None
        cursor = None

        try:
            connection = get_db_connection()
            cursor = connection.cursor(dictionary=True)

            # Check existing doctor contact details
            cursor.execute("""
                SELECT id, full_name
                FROM doctors
                WHERE (%s != '' AND email = %s)
                   OR (%s != '' AND phone = %s)
                LIMIT 1
            """, (email, email, phone, phone))

            existing_doctor = cursor.fetchone()

            if existing_doctor:
                flash(
                    "A doctor with this email or phone already exists.",
                    "error"
                )
                return redirect(url_for("doctors"))

            cursor.execute("""
                INSERT INTO doctors (
                    full_name, department, speciality,
                    phone, email, consultation_fee, is_active
                )
                VALUES (%s, %s, %s, %s, %s, %s, 1)
            """, (
                full_name,
                department,
                speciality,
                phone or None,
                email or None,
                fee
            ))

            connection.commit()
            flash("Doctor record created successfully.", "success")

        except mysql.connector.Error:
            if connection:
                connection.rollback()
            app.logger.exception("Doctor registration error")
            flash("Unable to save doctor record.", "error")

        finally:
            if cursor:
                cursor.close()
            if connection and connection.is_connected():
                connection.close()

        return redirect(url_for("doctors"))

    doctor_records = []

    try:
        connection = get_db_connection()
        cursor = connection.cursor(dictionary=True)

        cursor.execute("""
            SELECT id, full_name, department, speciality,
                   phone, email, consultation_fee, is_active,
                   created_at
            FROM doctors
            ORDER BY created_at DESC
        """)

        doctor_records = cursor.fetchall()

    except mysql.connector.Error:
        app.logger.exception("Doctor list error")
        flash("Unable to load doctor records.", "error")

    finally:
        if cursor:
            cursor.close()
        if connection and connection.is_connected():
            connection.close()

    return render_template(
        "doctors.html",
        doctors=doctor_records
    )
#Appointments

@app.route("/appointments", methods=["GET", "POST"])
@login_required
def appointments():
    if current_user.role not in ["Admin", "Reception"]:
        flash("You do not have permission to manage appointments.", "error")
        return redirect(url_for("dashboard"))

    connection = None
    cursor = None

    try:
        connection = get_db_connection()
        cursor = connection.cursor(dictionary=True)

        if request.method == "POST":
            patient_id = request.form.get("patient_id", "").strip()
            doctor_id = request.form.get("doctor_id", "").strip()
            appointment_date = request.form.get("appointment_date", "").strip()
            appointment_time = request.form.get("appointment_time", "").strip()
            reason = request.form.get("reason", "").strip()

            if not all([patient_id, doctor_id, appointment_date,
                        appointment_time, reason]):
                flash("Please fill all required fields.", "error")
            else:
                cursor.execute(
                    "SELECT id FROM patients WHERE id = %s",
                    (patient_id,)
                )
                patient = cursor.fetchone()

                cursor.execute("""
                    SELECT id, department
                    FROM doctors
                    WHERE id = %s
                """, (doctor_id,))
                doctor = cursor.fetchone()

                if not patient or not doctor:
                    flash("Invalid patient or doctor.", "error")
                else:
                    try:
                        appointment_at = datetime.strptime(
                            f"{appointment_date} {appointment_time}",
                            "%Y-%m-%d %H:%M"
                        )

                        if appointment_at < datetime.now():
                            flash("Please select a future date and time.", "error")
                        else:
                            cursor.execute("""
                                INSERT INTO appointments
                                (patient_id, doctor_id, department,
                                 appointment_at, reason, created_by)
                                VALUES (%s, %s, %s, %s, %s, %s)
                            """, (
                                patient_id,
                                doctor_id,
                                doctor["department"],
                                appointment_at,
                                reason,
                                current_user.id
                            ))

                            connection.commit()
                            flash("Appointment created successfully!", "success")
                            return redirect(url_for("appointments"))

                    except ValueError:
                        flash("Invalid appointment date or time.", "error")

        cursor.execute("""
            SELECT id, uhid, full_name
            FROM patients
            ORDER BY full_name
        """)
        patients = cursor.fetchall()

        cursor.execute("""
            SELECT id, full_name, department, speciality
            FROM doctors
            ORDER BY full_name
        """)
        doctors = cursor.fetchall()

        cursor.execute("""
            SELECT a.id, a.appointment_at, a.department,
                   a.reason, a.status,
                   p.uhid, p.full_name AS patient_name,
                   d.full_name AS doctor_name
            FROM appointments a
            JOIN patients p ON a.patient_id = p.id
            JOIN doctors d ON a.doctor_id = d.id
            ORDER BY a.appointment_at DESC
        """)
        appointment_list = cursor.fetchall()
        return render_template(
            "appointments.html",
            patients=patients,
            doctors=doctors,
            appointments=appointment_list,
            today=date.today().isoformat()
        )

    except mysql.connector.Error:
        if connection:
            connection.rollback()
        app.logger.exception("Appointments module error")
        flash("Database error. Please try again.", "error")
        return redirect(url_for("dashboard"))

    finally:
        if cursor:
            cursor.close()
        if connection and connection.is_connected():
            connection.close()

# LOGOUT
@app.route("/logout", methods=["POST"])
@login_required
def logout():
    logout_user()
    flash("You have been logged out.", "success")
    return redirect(url_for("login"))


@app.errorhandler(404)
def page_not_found(error):
    return "Page not found", 404



def create_admin():
    print("\n===== HIMS ADMIN SETUP =====")

    full_name = input("Admin Full Name: ").strip()
    username = input("Admin Username: ").strip()
    email = input("Admin Email: ").strip()
    password = getpass("Admin Password: ")
    confirm_password = getpass("Confirm Password: ")

    if not all([full_name, username, email, password]):
        print("Error: All fields are required.")
        return

    if password != confirm_password:
        print("Error: Passwords do not match.")
        return

    if len(password) < 10:
        print("Error: Password must be at least 10 characters.")
        return

    connection = None
    cursor = None

    try:
        connection = get_db_connection()
        cursor = connection.cursor()

        cursor.execute(
            """
            SELECT id FROM users
            WHERE username = %s OR email = %s
            """,
            (username, email)
        )

        if cursor.fetchone():
            print("Error: Username or email already exists.")
            return

        password_hash = bcrypt.generate_password_hash(
            password
        ).decode("utf-8")

        cursor.execute(
            """
            INSERT INTO users
            (full_name, username, email, password_hash, role, is_active)
            VALUES (%s, %s, %s, %s, 'Admin', 1)
            """,
            (full_name, username, email, password_hash)
        )

        connection.commit()
        print("\nAdmin account created successfully!")
        print("Role: Admin")

    except mysql.connector.Error as error:
        if connection:
            connection.rollback()
        print("Database error:", error)

    finally:
        if cursor:
            cursor.close()
        if connection and connection.is_connected():
            connection.close()


def create_user():
    print("\n===== HIMS USER SETUP =====")

    full_name = input("Full Name: ").strip()
    username = input("Username: ").strip()
    email = input("Email: ").strip()
    role = input("Role (Reception/Doctor/Nurse/Billing/Lab): ").strip()
    password = getpass("Password: ")
    confirm_password = getpass("Confirm Password: ")

    allowed_roles = ["Reception", "Doctor", "Nurse", "Billing", "Lab"]

    if not all([full_name, username, email, role, password]):
        print("Error: All fields are required.")
        return

    if role not in allowed_roles:
        print("Error: Invalid role.")
        return

    if password != confirm_password:
        print("Error: Passwords do not match.")
        return

    if len(password) < 10:
        print("Error: Password must be at least 10 characters.")
        return

    connection = None
    cursor = None

    try:
        connection = get_db_connection()
        cursor = connection.cursor()

        cursor.execute(
            "SELECT id FROM users WHERE username = %s OR email = %s",
            (username, email)
        )

        if cursor.fetchone():
            print("Error: Username or email already exists.")
            return

        password_hash = bcrypt.generate_password_hash(
            password
        ).decode("utf-8")

        cursor.execute(
            """
            INSERT INTO users
            (full_name, username, email, password_hash, role, is_active)
            VALUES (%s, %s, %s, %s, %s, 1)
            """,
            (full_name, username, email, password_hash, role)
        )

        connection.commit()
        print("\nUser account created successfully!")
        print("Role:", role)

    except mysql.connector.Error as error:
        if connection:
            connection.rollback()
        print("Database error:", error)

    finally:
        if cursor:
            cursor.close()
        if connection and connection.is_connected():
            connection.close()


#Consultation

@app.route("/consultation", methods=["GET", "POST"])
@login_required
def consultation():

    if current_user.role not in ["Admin", "Doctor"]:
        flash("You do not have permission to manage consultations.", "error")
        return redirect(url_for("dashboard"))

    connection = None
    cursor = None

    try:
        connection = get_db_connection()
        cursor = connection.cursor(dictionary=True)

        # SAVE CONSULTATION
        if request.method == "POST":

            appointment_id = request.form.get("appointment_id", "").strip()
            symptoms = request.form.get("symptoms", "").strip()
            diagnosis = request.form.get("diagnosis", "").strip()
            notes = request.form.get("notes", "").strip()
            advice = request.form.get("advice", "").strip()
            prescription_text = request.form.get("prescription", "").strip()

            if not appointment_id or not diagnosis:
                flash("Please select an appointment and enter diagnosis.", "error")

            else:
                # Check appointment exists
                cursor.execute("""
                    SELECT id, patient_id, doctor_id
                    FROM appointments
                    WHERE id = %s
                """, (appointment_id,))

                appointment = cursor.fetchone()

                if not appointment:
                    flash("Selected appointment does not exist.", "error")

                else:
                    # Prevent duplicate consultation
                    cursor.execute("""
                        SELECT id
                        FROM consultations
                        WHERE appointment_id = %s
                    """, (appointment_id,))

                    existing = cursor.fetchone()

                    if existing:
                        flash("Consultation already exists for this appointment.", "error")

                    else:
                        # Store prescription as valid JSON
                        prescription_data = None

                        if prescription_text:
                            prescription_data = json.dumps({
                                "details": prescription_text
                            })

                        cursor.execute("""
                            INSERT INTO consultations
                            (
                                appointment_id,
                                patient_id,
                                doctor_id,
                                symptoms,
                                diagnosis,
                                notes,
                                advice,
                                prescription
                            )
                            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                        """, (
                            appointment["id"],
                            appointment["patient_id"],
                            appointment["doctor_id"],
                            symptoms or None,
                            diagnosis,
                            notes or None,
                            advice or None,
                            prescription_data
                        ))

                        # Mark appointment as completed
                        cursor.execute("""
                            UPDATE appointments
                            SET status = 'Completed'
                            WHERE id = %s
                        """, (appointment_id,))

                        connection.commit()

                        flash("Consultation saved successfully!", "success")
                        return redirect(url_for("consultation"))

        # FETCH APPOINTMENTS WITHOUT CONSULTATION
        cursor.execute("""
            SELECT
                a.id,
                a.appointment_at,
                a.department,
                p.full_name AS patient_name,
                p.uhid,
                d.full_name AS doctor_name
            FROM appointments a
            JOIN patients p ON a.patient_id = p.id
            JOIN doctors d ON a.doctor_id = d.id
            LEFT JOIN consultations c ON a.id = c.appointment_id
            WHERE c.id IS NULL
            ORDER BY a.appointment_at DESC
        """)

        available_appointments = cursor.fetchall()

        # FETCH SAVED CONSULTATIONS
        cursor.execute("""
            SELECT
                c.id,
                c.appointment_id,
                c.symptoms,
                c.diagnosis,
                c.notes,
                c.advice,
                c.prescription,
                c.consulted_at,
                p.full_name AS patient_name,
                p.uhid,
                d.full_name AS doctor_name,
                a.department
            FROM consultations c
            JOIN patients p ON c.patient_id = p.id
            JOIN doctors d ON c.doctor_id = d.id
            JOIN appointments a ON c.appointment_id = a.id
            ORDER BY c.consulted_at DESC
        """)

        consultation_list = cursor.fetchall()

        return render_template(
            "consultation.html",
            available_appointments=available_appointments,
            consultations=consultation_list
        )

    except mysql.connector.Error:
        if connection:
            connection.rollback()

        app.logger.exception("Consultation module error")
        flash("Database error. Please try again.", "error")
        return redirect(url_for("dashboard"))

    finally:
        if cursor:
            cursor.close()

        if connection and connection.is_connected():
            connection.close()

#Admission


@app.route("/admissions", methods=["GET", "POST"])
@login_required
def admissions():

    if current_user.role not in ["Admin", "Reception"]:
        flash("You do not have permission to manage admissions.", "error")
        return redirect(url_for("dashboard"))

    connection = None
    cursor = None

    try:
        connection = get_db_connection()
        cursor = connection.cursor(dictionary=True)

        if request.method == "POST":

            action = request.form.get("action", "").strip()

            # 1. ADD WARD
            if action == "add_ward":

                ward_name = request.form.get("ward_name", "").strip()
                ward_type = request.form.get("ward_type", "").strip()
                description = request.form.get("description", "").strip()

                if not ward_name or not ward_type:
                    flash("Please enter ward name and type.", "error")

                else:
                    cursor.execute("""
                        SELECT id FROM wards
                        WHERE ward_name = %s
                    """, (ward_name,))

                    if cursor.fetchone():
                        flash("This ward already exists.", "error")

                    else:
                        cursor.execute("""
                            INSERT INTO wards
                            (ward_name, ward_type, description)
                            VALUES (%s, %s, %s)
                        """, (
                            ward_name,
                            ward_type,
                            description or None
                        ))

                        connection.commit()
                        flash("Ward added successfully!", "success")

                return redirect(url_for("admissions"))

            # 2. ADD BED
            elif action == "add_bed":

                ward_id = request.form.get("ward_id", "").strip()
                bed_number = request.form.get("bed_number", "").strip()
                bed_type = request.form.get("bed_type", "").strip()

                if not all([ward_id, bed_number, bed_type]):
                    flash("Please fill all bed details.", "error")

                else:
                    cursor.execute("""
                        SELECT id FROM wards
                        WHERE id = %s AND is_active = 1
                    """, (ward_id,))

                    ward = cursor.fetchone()

                    if not ward:
                        flash("Selected ward does not exist.", "error")

                    else:
                        cursor.execute("""
                            SELECT id FROM beds
                            WHERE ward_id = %s AND bed_number = %s
                        """, (ward_id, bed_number))

                        if cursor.fetchone():
                            flash("This bed number already exists in this ward.", "error")

                        else:
                            cursor.execute("""
                                INSERT INTO beds
                                (ward_id, bed_number, bed_type)
                                VALUES (%s, %s, %s)
                            """, (ward_id, bed_number, bed_type))

                            connection.commit()
                            flash("Bed added successfully!", "success")

                return redirect(url_for("admissions"))

            # 3. ADMIT PATIENT
            elif action == "add_admission":

                patient_id = request.form.get("patient_id", "").strip()
                doctor_id = request.form.get("doctor_id", "").strip()
                bed_id = request.form.get("bed_id", "").strip()
                admission_reason = request.form.get("admission_reason", "").strip()
                admission_at_text = request.form.get("admission_at", "").strip()

                if not all([
                    patient_id,
                    doctor_id,
                    bed_id,
                    admission_reason
                ]):
                    flash("Please fill all required admission details.", "error")

                else:
                    # Validate admission date
                    admission_at = None

                    if admission_at_text:
                        admission_at = datetime.strptime(
                            admission_at_text,
                            "%Y-%m-%dT%H:%M"
                        )

                    # Verify patient
                    cursor.execute("""
                        SELECT id FROM patients
                        WHERE id = %s
                    """, (patient_id,))

                    patient = cursor.fetchone()

                    # Verify doctor and department
                    cursor.execute("""
                        SELECT id, department
                        FROM doctors
                        WHERE id = %s
                    """, (doctor_id,))

                    doctor = cursor.fetchone()

                    # Lock selected bed to prevent simultaneous booking
                    cursor.execute("""
                        SELECT id, ward_id, status
                        FROM beds
                        WHERE id = %s
                        FOR UPDATE
                    """, (bed_id,))

                    bed = cursor.fetchone()

                    if not patient:
                        flash("Selected patient does not exist.", "error")

                    elif not doctor:
                        flash("Selected doctor does not exist.", "error")

                    elif not bed:
                        flash("Selected bed does not exist.", "error")

                    elif bed["status"] != "Available":
                        flash("This bed is not available.", "error")

                    else:
                        # Check if patient already has an active admission
                        cursor.execute("""
                            SELECT id FROM admissions
                            WHERE active_patient_id = %s
                        """, (patient_id,))

                        active_admission = cursor.fetchone()

                        if active_admission:
                            flash("This patient already has an active admission.", "error")

                        else:
                            cursor.execute("""
                                INSERT INTO admissions
                                (
                                    patient_id,
                                    doctor_id,
                                    bed_id,
                                    department,
                                    admission_reason,
                                    admission_at,
                                    created_by
                                )
                                VALUES (%s, %s, %s, %s, %s,
                                        COALESCE(%s, CURRENT_TIMESTAMP), %s)
                            """, (
                                patient_id,
                                doctor_id,
                                bed_id,
                                doctor["department"],
                                admission_reason,
                                admission_at,
                                current_user.id
                            ))

                            cursor.execute("""
                                UPDATE beds
                                SET status = 'Occupied'
                                WHERE id = %s
                            """, (bed_id,))

                            connection.commit()
                            flash("Patient admitted successfully!", "success")

                return redirect(url_for("admissions"))

            else:
                flash("Invalid admission action.", "error")
                return redirect(url_for("admissions"))

        # FETCH WARDS
        cursor.execute("""
            SELECT id, ward_name, ward_type, description
            FROM wards
            WHERE is_active = 1
            ORDER BY ward_name
        """)
        wards = cursor.fetchall()

        # FETCH ALL BEDS
        cursor.execute("""
            SELECT
                b.id,
                b.bed_number,
                b.bed_type,
                b.status,
                w.ward_name
            FROM beds b
            JOIN wards w ON b.ward_id = w.id
            ORDER BY w.ward_name, b.bed_number
        """)
        beds = cursor.fetchall()

        # FETCH AVAILABLE BEDS
        cursor.execute("""
            SELECT
                b.id,
                b.bed_number,
                b.bed_type,
                w.ward_name
            FROM beds b
            JOIN wards w ON b.ward_id = w.id
            WHERE b.status = 'Available'
              AND w.is_active = 1
            ORDER BY w.ward_name, b.bed_number
        """)
        available_beds = cursor.fetchall()

        # FETCH PATIENTS
        cursor.execute("""
            SELECT id, full_name, uhid
            FROM patients
            ORDER BY full_name
        """)
        patients = cursor.fetchall()

        # FETCH DOCTORS
        cursor.execute("""
            SELECT id, full_name, department, speciality
            FROM doctors
            ORDER BY full_name
        """)
        doctors = cursor.fetchall()

        # FETCH ADMISSION RECORDS
        cursor.execute("""
            SELECT
                a.id,
                a.admission_at,
                a.department,
                a.admission_reason,
                a.status,
                p.full_name AS patient_name,
                p.uhid,
                d.full_name AS doctor_name,
                b.bed_number,
                w.ward_name
            FROM admissions a
            JOIN patients p ON a.patient_id = p.id
            JOIN doctors d ON a.doctor_id = d.id
            LEFT JOIN beds b ON a.bed_id = b.id
            LEFT JOIN wards w ON b.ward_id = w.id
            ORDER BY a.admission_at DESC
        """)
        admission_list = cursor.fetchall()

        return render_template(
            "admissions.html",
            wards=wards,
            beds=beds,
            available_beds=available_beds,
            patients=patients,
            doctors=doctors,
            admissions=admission_list
        )

    except ValueError:
        if connection:
            connection.rollback()

        flash("Invalid admission date and time.", "error")
        return redirect(url_for("admissions"))

    except mysql.connector.Error:
        if connection:
            connection.rollback()

        app.logger.exception("Admissions module error")
        flash("Database error. Please try again.", "error")
        return redirect(url_for("dashboard"))

    finally:
        if cursor:
            cursor.close()

        if connection and connection.is_connected():
            connection.close()


@app.route("/billing", methods=["GET", "POST"])
@login_required
def billing():

    if current_user.role not in ["Admin", "Reception", "Billing"]:
        flash("You do not have permission to access Billing.", "danger")
        return redirect(url_for("dashboard"))

    connection = None
    cursor = None

    try:
        connection = get_db_connection()
        cursor = connection.cursor(dictionary=True)

        if request.method == "POST":

            patient_id = request.form.get("patient_id", "").strip()
            bill_type = request.form.get("bill_type", "").strip()
            appointment_id = request.form.get("appointment_id") or None
            admission_id = request.form.get("admission_id") or None

            descriptions = request.form.getlist("description[]")
            item_types = request.form.getlist("item_type[]")
            quantities = request.form.getlist("quantity[]")
            prices = request.form.getlist("unit_price[]")

            if not patient_id or bill_type not in ["OPD", "IPD", "Other"]:
                flash("Please select a valid patient and bill type.", "danger")
                return redirect(url_for("billing"))

            if bill_type == "OPD" and not appointment_id:
                flash("Please select an OPD appointment.", "danger")
                return redirect(url_for("billing"))

            if bill_type == "IPD" and not admission_id:
                flash("Please select an IPD admission.", "danger")
                return redirect(url_for("billing"))

            cursor.execute(
                "SELECT id FROM patients WHERE id = %s",
                (patient_id,)
            )
            if not cursor.fetchone():
                flash("Selected patient was not found.", "danger")
                return redirect(url_for("billing"))

            if bill_type == "OPD":
                cursor.execute(
                    "SELECT id FROM appointments WHERE id = %s AND patient_id = %s",
                    (appointment_id, patient_id)
                )
                if not cursor.fetchone():
                    flash("Selected appointment does not belong to this patient.", "danger")
                    return redirect(url_for("billing"))

                admission_id = None

            elif bill_type == "IPD":
                cursor.execute(
                    """SELECT id FROM admissions
                       WHERE id = %s AND patient_id = %s
                       AND status = 'Admitted'""",
                    (admission_id, patient_id)
                )
                if not cursor.fetchone():
                    flash("Selected admission is invalid or not active.", "danger")
                    return redirect(url_for("billing"))

                appointment_id = None

            else:
                appointment_id = None
                admission_id = None

            allowed_types = [
                "Consultation", "Room", "Procedure",
                "Lab", "Pharmacy", "Other"
            ]

            bill_items_data = []
            subtotal = Decimal("0.00")

            for description, item_type, quantity, price in zip(
                descriptions, item_types, quantities, prices
            ):
                description = description.strip()

                if not description and not quantity and not price:
                    continue

                if not description or item_type not in allowed_types:
                    raise ValueError("Please enter valid bill item details.")

                qty = Decimal(quantity)
                unit_price = Decimal(price)

                if not qty.is_finite() or not unit_price.is_finite():
                    raise ValueError("Invalid quantity or price.")

                if qty <= 0 or unit_price < 0:
                    raise ValueError("Quantity must be positive and price cannot be negative.")

                qty = qty.quantize(Decimal("0.01"))
                unit_price = unit_price.quantize(Decimal("0.01"))
                line_total = (qty * unit_price).quantize(Decimal("0.01"))

                subtotal += line_total

                bill_items_data.append((
                    item_type,
                    description,
                    qty,
                    unit_price
                ))

            if not bill_items_data:
                raise ValueError("Please add at least one bill item.")

            discount = Decimal(request.form.get("discount", "0") or "0")
            tax = Decimal(request.form.get("tax", "0") or "0")

            if not discount.is_finite() or not tax.is_finite():
                raise ValueError("Invalid discount or tax amount.")

            discount = discount.quantize(Decimal("0.01"))
            tax = tax.quantize(Decimal("0.01"))

            if discount < 0 or tax < 0 or discount > subtotal:
                raise ValueError("Please enter valid discount and tax amounts.")

            bill_number = "CSB" + uuid.uuid4().hex[:12].upper()

            cursor.execute(
                """
                INSERT INTO bills
                (bill_number, patient_id, appointment_id, admission_id,
                 bill_type, subtotal, discount, tax)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    bill_number,
                    patient_id,
                    appointment_id,
                    admission_id,
                    bill_type,
                    subtotal,
                    discount,
                    tax
                )
            )

            bill_id = cursor.lastrowid

            for item in bill_items_data:
                cursor.execute(
                    """
                    INSERT INTO bill_items
                    (bill_id, item_type, description, quantity, unit_price)
                    VALUES (%s, %s, %s, %s, %s)
                    """,
                    (bill_id, *item)
                )

            connection.commit()

            flash(f"Bill {bill_number} generated successfully.", "success")
            return redirect(url_for("billing"))

        # Dropdown data
        cursor.execute(
            "SELECT id, full_name, uhid FROM patients ORDER BY full_name"
        )
        patients = cursor.fetchall()

        cursor.execute(
            """
            SELECT a.id, a.patient_id, a.appointment_at,
                   p.full_name AS patient_name, p.uhid,
                   d.full_name AS doctor_name
            FROM appointments a
            JOIN patients p ON a.patient_id = p.id
            JOIN doctors d ON a.doctor_id = d.id
            ORDER BY a.appointment_at DESC
            """
        )
        appointments = cursor.fetchall()

        cursor.execute(
            """
            SELECT a.id, a.patient_id, a.admission_at,
                   p.full_name AS patient_name, p.uhid,
                   d.full_name AS doctor_name
            FROM admissions a
            JOIN patients p ON a.patient_id = p.id
            JOIN doctors d ON a.doctor_id = d.id
            WHERE a.status = 'Admitted'
            ORDER BY a.admission_at DESC
            """
        )
        active_admissions = cursor.fetchall()

        # Existing bills
        cursor.execute(
            """
            SELECT b.id, b.bill_number, b.bill_type,
                   b.subtotal, b.discount, b.tax,
                   b.grand_total, b.paid_amount,
                   b.balance, b.payment_status, b.created_at,
                   p.full_name AS patient_name, p.uhid
            FROM bills b
            JOIN patients p ON b.patient_id = p.id
            ORDER BY b.id DESC
            """
        )
        bills = cursor.fetchall()

        # Bill item details
        cursor.execute(
            """
            SELECT bi.bill_id, bi.item_type, bi.description,
                   bi.quantity, bi.unit_price, bi.line_total
            FROM bill_items bi
            ORDER BY bi.id
            """
        )
        bill_items = cursor.fetchall()

        return render_template(
            "billing.html",
            patients=patients,
            appointments=appointments,
            active_admissions=active_admissions,
            bills=bills,
            bill_items=bill_items
        )

    except (ValueError, InvalidOperation):
        if connection:
            connection.rollback()
        flash("Please enter valid bill details and amounts.", "danger")
        return redirect(url_for("billing"))

    except mysql.connector.Error as e:
        if connection:
            connection.rollback()
        app.logger.exception("Billing database error: %s", e)
        flash("A database error occurred while processing the bill.", "danger")
        return redirect(url_for("dashboard"))

    finally:
        if cursor:
            cursor.close()
        if connection:
            connection.close()


########payment


@app.route("/payments", methods=["GET", "POST"])
@login_required
def payments():
    if current_user.role not in ["Admin", "Reception", "Billing"]:
        flash("You do not have permission to access Payments.", "danger")
        return redirect(url_for("dashboard"))

    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)

    
        if request.method == "POST":
            bill_id = request.form.get("bill_id", "").strip()
            amount_text = request.form.get("amount", "").strip()
            payment_mode = request.form.get("payment_mode", "").strip()
            reference = request.form.get("reference", "").strip() or None

            allowed_modes = [
                "Cash", "Card", "UPI", "Bank Transfer", "Other"
            ]

            if not bill_id or not amount_text or payment_mode not in allowed_modes:
                flash("Please fill all required payment details.", "danger")
                return redirect(url_for("payments"))

            try:
                amount = Decimal(amount_text)
                if not amount.is_finite() or amount <= 0:
                    raise InvalidOperation
                amount = amount.quantize(Decimal("0.01"))
            except (InvalidOperation, ValueError):
                flash("Enter a valid payment amount.", "danger")
                return redirect(url_for("payments"))

            if reference and len(reference) > 120:
                flash("Reference cannot exceed 120 characters.", "danger")
                return redirect(url_for("payments"))

            cursor.execute(
                """
                SELECT id, bill_number, grand_total, paid_amount, balance
                FROM bills
                WHERE id = %s
                FOR UPDATE
                """,
                (bill_id,)
            )
            bill = cursor.fetchone()

            if not bill:
                conn.rollback()
                flash("Bill not found.", "danger")
                return redirect(url_for("payments"))

            current_balance = Decimal(str(bill["balance"]))

            if current_balance <= 0:
                conn.rollback()
                flash("This bill is already fully paid.", "warning")
                return redirect(url_for("payments"))

            if amount > current_balance:
                conn.rollback()
                flash(
                    f"Payment cannot exceed the remaining balance of ₹{current_balance:.2f}.",
                    "danger"
                )
                return redirect(url_for("payments"))

            cursor.execute(
                """
                INSERT INTO payments
                    (bill_id, amount, payment_mode, reference, received_by)
                VALUES (%s, %s, %s, %s, %s)
                """,
                (
                    bill_id,
                    amount,
                    payment_mode,
                    reference,
                    current_user.id
                )
            )

            cursor.execute(
                """
                UPDATE bills
                SET paid_amount = paid_amount + %s
                WHERE id = %s
                """,
                (amount, bill_id)
            )

            conn.commit()
            flash("Payment recorded successfully!", "success")
            return redirect(url_for("payments"))

        cursor.execute(
            """
            SELECT
                b.id,
                b.bill_number,
                b.bill_type,
                b.grand_total,
                b.paid_amount,
                b.balance,
                p.uhid,
                p.full_name
            FROM bills b
            JOIN patients p ON p.id = b.patient_id
            WHERE b.balance > 0
            ORDER BY b.created_at DESC
            """
        )
        pending_bills = cursor.fetchall()

        cursor.execute(
            """
            SELECT
                py.id,
                py.amount,
                py.payment_mode,
                py.reference,
                py.paid_at,
                b.bill_number,
                p.uhid,
                p.full_name,
                u.full_name AS received_by_name
            FROM payments py
            JOIN bills b ON b.id = py.bill_id
            JOIN patients p ON p.id = b.patient_id
            LEFT JOIN users u ON u.id = py.received_by
            ORDER BY py.paid_at DESC, py.id DESC
            """
        )
        payment_records = cursor.fetchall()

        cursor.execute(
            """
            SELECT
                COUNT(*) AS total_payments,
                COALESCE(SUM(amount), 0) AS total_collected
            FROM payments
            """
        )
        payment_summary = cursor.fetchone()

        return render_template(
            "payments.html",
            pending_bills=pending_bills,
            payment_records=payment_records,
            payment_summary=payment_summary
        )


    except Exception:
        if conn and conn.is_connected():
            conn.rollback()

        app.logger.exception("Payments module error")
        flash("Unable to process payment. Please try again.", "danger")
        return redirect(url_for("payments"))

    finally:
        if cursor:
            cursor.close()

        if conn and conn.is_connected():
            conn.close()


#### Discharge


@app.route("/discharge", methods=["GET", "POST"])
@login_required
def discharge():
    allowed_roles = ["Admin", "Reception", "Doctor", "Nurse"]

    if current_user.role not in allowed_roles:
        flash("You do not have permission to access Discharge.", "danger")
        return redirect(url_for("dashboard"))

    conn = None
    cursor = None

    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)

    
        if request.method == "POST":
            admission_id = request.form.get("admission_id", "").strip()
            diagnosis = request.form.get("diagnosis", "").strip()
            discharge_summary = request.form.get("discharge_summary", "").strip()
            advice = request.form.get("advice", "").strip()
            follow_up_text = request.form.get("follow_up_date", "").strip()

            if not admission_id or not diagnosis:
                flash("Please select an admission and enter the diagnosis.", "danger")
                return redirect(url_for("discharge"))

            follow_up_date = None
            if follow_up_text:
                try:
                    follow_up_date = datetime.strptime(
                        follow_up_text, "%Y-%m-%d"
                    ).date()
                except ValueError:
                    flash("Please enter a valid follow-up date.", "danger")
                    return redirect(url_for("discharge"))

            # Lock the admission row while processing discharge.
            cursor.execute(
                """
                SELECT id, patient_id, bed_id, status
                FROM admissions
                WHERE id = %s
                FOR UPDATE
                """,
                (admission_id,)
            )
            admission = cursor.fetchone()

            if not admission or admission["status"] != "Admitted":
                conn.rollback()
                flash("This admission is not active or was not found.", "danger")
                return redirect(url_for("discharge"))

            # Lock and check all outstanding bills for this patient.
            cursor.execute(
                """
                SELECT id, balance
                FROM bills
                WHERE patient_id = %s AND balance > 0
                FOR UPDATE
                """,
                (admission["patient_id"],)
            )
            unpaid_bills = cursor.fetchall()

            outstanding_balance = sum(
                (Decimal(str(bill["balance"])) for bill in unpaid_bills),
                Decimal("0.00")
            )

            if outstanding_balance > 0:
                conn.rollback()
                flash(
                    f"Discharge blocked. Outstanding patient balance: ₹{outstanding_balance:.2f}. Please clear all pending bills first.",
                    "danger"
                )
                return redirect(url_for("discharge"))

            # Check whether a discharge record already exists.
            cursor.execute(
                """
                SELECT id, final_status
                FROM discharges
                WHERE admission_id = %s
                FOR UPDATE
                """,
                (admission_id,)
            )
            existing_discharge = cursor.fetchone()

            if existing_discharge and existing_discharge["final_status"] == "Completed":
                conn.rollback()
                flash("This admission has already been discharged.", "warning")
                return redirect(url_for("discharge"))

            if existing_discharge:
                cursor.execute(
                    """
                    UPDATE discharges
                    SET patient_id = %s,
                        discharge_at = NOW(),
                        diagnosis = %s,
                        discharge_summary = %s,
                        advice = %s,
                        follow_up_date = %s,
                        final_status = 'Completed',
                        discharged_by = %s
                    WHERE id = %s
                    """,
                    (
                        admission["patient_id"],
                        diagnosis,
                        discharge_summary or None,
                        advice or None,
                        follow_up_date,
                        current_user.id,
                        existing_discharge["id"]
                    )
                )
            else:
                cursor.execute(
                    """
                    INSERT INTO discharges
                    (
                        admission_id,
                        patient_id,
                        discharge_at,
                        diagnosis,
                        discharge_summary,
                        advice,
                        follow_up_date,
                        final_status,
                        discharged_by
                    )
                    VALUES (%s, %s, NOW(), %s, %s, %s, %s, 'Completed', %s)
                    """,
                    (
                        admission_id,
                        admission["patient_id"],
                        diagnosis,
                        discharge_summary or None,
                        advice or None,
                        follow_up_date,
                        current_user.id
                    )
                )

            cursor.execute(
                """
                UPDATE admissions
                SET status = 'Discharged'
                WHERE id = %s
                """,
                (admission_id,)
            )

            if admission["bed_id"]:
                cursor.execute(
                    """
                    UPDATE beds
                    SET status = 'Available'
                    WHERE id = %s
                    """,
                    (admission["bed_id"],)
                )

            conn.commit()
            flash("Patient discharged successfully!", "success")
            return redirect(url_for("discharge"))

        # Currently admitted patients.
        cursor.execute(
            """
            SELECT
                a.id AS admission_id,
                a.patient_id,
                a.department,
                a.admission_reason,
                a.admission_at,
                p.full_name,
                p.uhid,
                b.bed_number,
                w.ward_name,
                COALESCE(
                    (
                        SELECT SUM(bi.balance)
                        FROM bills bi
                        WHERE bi.patient_id = a.patient_id
                    ), 0
                ) AS outstanding_balance
            FROM admissions a
            JOIN patients p ON p.id = a.patient_id
            LEFT JOIN beds b ON b.id = a.bed_id
            LEFT JOIN wards w ON w.id = b.ward_id
            WHERE a.status = 'Admitted'
            ORDER BY a.admission_at DESC
            """
        )
        active_admissions = cursor.fetchall()

        # Completed discharge history.
        cursor.execute(
            """
            SELECT
                d.id,
                d.admission_id,
                d.discharge_at,
                d.diagnosis,
                d.discharge_summary,
                d.advice,
                d.follow_up_date,
                d.final_status,
                p.full_name,
                p.uhid,
                u.full_name AS discharged_by_name
            FROM discharges d
            JOIN patients p ON p.id = d.patient_id
            LEFT JOIN users u ON u.id = d.discharged_by
            ORDER BY d.created_at DESC
            """
        )
        discharge_records = cursor.fetchall()

        return render_template(
            "discharge.html",
            active_admissions=active_admissions,
            discharge_records=discharge_records
        )

    except Exception:
        if conn and conn.is_connected():
            conn.rollback()

        app.logger.exception("Discharge module error")
        flash("Unable to process discharge. Please try again.", "danger")
        return redirect(url_for("discharge"))

    finally:
        if cursor:
            cursor.close()

        if conn and conn.is_connected():
            conn.close()
    

###Repots


# REPORTS

@app.route("/reports")
@login_required
def reports():

    if current_user.role not in ["Admin", "Reception", "Billing"]:
        flash("You do not have permission to access Reports.", "danger")
        return redirect(url_for("dashboard"))

    connection = None
    cursor = None

    # Default values for an empty database
    summary = {
        "total_patients": 0,
        "total_appointments": 0,
        "active_admissions": 0,
        "discharged_admissions": 0,
        "total_discharge_records": 0,
        "total_billed": Decimal("0.00"),
        "total_collected": Decimal("0.00"),
        "outstanding_balance": Decimal("0.00"),
        "total_beds": 0
    }

    appointment_status = []
    admission_status = []
    bed_status = []
    bill_type_summary = []
    ward_summary = []

    try:
        connection = get_db_connection()
        cursor = connection.cursor(dictionary=True)

        # 1. PATIENT STATISTICS
        cursor.execute("""
            SELECT COUNT(*) AS total
            FROM patients
        """)
        summary["total_patients"] = cursor.fetchone()["total"]

        # 2. APPOINTMENT STATISTICS
        cursor.execute("""
            SELECT COUNT(*) AS total
            FROM appointments
        """)
        summary["total_appointments"] = cursor.fetchone()["total"]

        cursor.execute("""
            SELECT status, COUNT(*) AS total
            FROM appointments
            GROUP BY status
            ORDER BY status
        """)
        appointment_status = cursor.fetchall()

        # 3. ADMISSION STATISTICS
        cursor.execute("""
            SELECT
                COALESCE(SUM(status = 'Admitted'), 0) AS active,
                COALESCE(SUM(status = 'Discharged'), 0) AS discharged
            FROM admissions
        """)
        admission_data = cursor.fetchone()

        summary["active_admissions"] = admission_data["active"]
        summary["discharged_admissions"] = admission_data["discharged"]

        cursor.execute("""
            SELECT COUNT(*) AS total
            FROM discharges
            WHERE final_status = 'Completed'
        """)
        summary["total_discharge_records"] = cursor.fetchone()["total"]

        cursor.execute("""
            SELECT status, COUNT(*) AS total
            FROM admissions
            GROUP BY status
            ORDER BY status
        """)
        admission_status = cursor.fetchall()

        # 4. FINANCIAL STATISTICS
        cursor.execute("""
            SELECT
                COALESCE(SUM(grand_total), 0) AS total_billed,
                COALESCE(SUM(balance), 0) AS outstanding_balance
            FROM bills
        """)
        billing_data = cursor.fetchone()

        summary["total_billed"] = billing_data["total_billed"]
        summary["outstanding_balance"] = billing_data["outstanding_balance"]

        cursor.execute("""
            SELECT COALESCE(SUM(amount), 0) AS total_collected
            FROM payments
        """)
        summary["total_collected"] = cursor.fetchone()["total_collected"]

        cursor.execute("""
            SELECT
                bill_type,
                COUNT(*) AS total_bills,
                COALESCE(SUM(grand_total), 0) AS billed_amount,
                COALESCE(SUM(paid_amount), 0) AS paid_amount,
                COALESCE(SUM(balance), 0) AS pending_amount
            FROM bills
            GROUP BY bill_type
            ORDER BY bill_type
        """)
        bill_type_summary = cursor.fetchall()

        # 5. BED STATISTICS
        cursor.execute("""
            SELECT
                COUNT(*) AS total,
                COALESCE(SUM(status = 'Available'), 0) AS available,
                COALESCE(SUM(status = 'Occupied'), 0) AS occupied,
                COALESCE(SUM(status = 'Cleaning'), 0) AS cleaning,
                COALESCE(SUM(status = 'Maintenance'), 0) AS maintenance
            FROM beds
        """)
        bed_data = cursor.fetchone()

        summary["total_beds"] = bed_data["total"]

        bed_status = [
            {"status": "Available", "total": bed_data["available"]},
            {"status": "Occupied", "total": bed_data["occupied"]},
            {"status": "Cleaning", "total": bed_data["cleaning"]},
            {"status": "Maintenance", "total": bed_data["maintenance"]}
        ]

        # 6. WARD-WISE BED SUMMARY
        cursor.execute("""
            SELECT
                w.ward_name,
                w.ward_type,
                COUNT(b.id) AS total_beds,
                COALESCE(SUM(b.status = 'Available'), 0) AS available,
                COALESCE(SUM(b.status = 'Occupied'), 0) AS occupied,
                COALESCE(SUM(b.status = 'Cleaning'), 0) AS cleaning,
                COALESCE(SUM(b.status = 'Maintenance'), 0) AS maintenance
            FROM wards w
            LEFT JOIN beds b ON b.ward_id = w.id
            WHERE w.is_active = 1
            GROUP BY w.id, w.ward_name, w.ward_type
            ORDER BY w.ward_name
        """)
        ward_summary = cursor.fetchall()

    except mysql.connector.Error:
        app.logger.exception("Reports database error")
        flash("Unable to load reports. Please try again.", "danger")

    finally:
        if cursor:
            cursor.close()
        if connection and connection.is_connected():
            connection.close()

    return render_template(
        "reports.html",
        summary=summary,
        appointment_status=appointment_status,
        admission_status=admission_status,
        bed_status=bed_status,
        bill_type_summary=bill_type_summary,
        ward_summary=ward_summary
    )
####Settings

@app.route("/settings", methods=["GET", "POST"])
@login_required
def settings():

    if current_user.role != "Admin":
        flash("Only Admin can access system settings.", "danger")
        return redirect(url_for("dashboard"))

    settings_data = get_settings()

    if request.method == "POST":

        hospital_name = request.form.get("hospital_name", "").strip()
        hospital_email = request.form.get("hospital_email", "").strip()
        phone_number = request.form.get("phone_number", "").strip()
        website = request.form.get("website", "").strip()
        hospital_address = request.form.get("hospital_address", "").strip()

        date_format = request.form.get("date_format", "")
        currency = request.form.get("currency", "")
        timezone = request.form.get("timezone", "")

        current_password = request.form.get("current_password", "")
        new_password = request.form.get("new_password", "")
        confirm_password = request.form.get("confirm_password", "")

        # Validate hospital settings
        if not hospital_name:
            flash("Hospital name is required.", "danger")
            return render_template("settings.html", settings=settings_data)

        if date_format not in ["DD-MM-YYYY", "MM-DD-YYYY", "YYYY-MM-DD"]:
            flash("Invalid date format selected.", "danger")
            return render_template("settings.html", settings=settings_data)

        if currency not in ["INR", "USD", "EUR"]:
            flash("Invalid currency selected.", "danger")
            return render_template("settings.html", settings=settings_data)

        if timezone not in ["Asia/Kolkata", "UTC"]:
            flash("Invalid timezone selected.", "danger")
            return render_template("settings.html", settings=settings_data)

        if len(hospital_name) > 150 or len(hospital_email) > 150:
            flash("Hospital name or email is too long.", "danger")
            return render_template("settings.html", settings=settings_data)

        if len(phone_number) > 20 or len(website) > 255:
            flash("Phone number or website is too long.", "danger")
            return render_template("settings.html", settings=settings_data)

        # Check password fields
        password_change_requested = any([
            current_password,
            new_password,
            confirm_password
        ])

        if password_change_requested:

            if not current_password or not new_password or not confirm_password:
                flash("Please fill all three password fields.", "danger")
                return render_template("settings.html", settings=settings_data)

            if len(new_password) < 10:
                flash("New password must contain at least 10 characters.", "danger")
                return render_template("settings.html", settings=settings_data)

            if new_password != confirm_password:
                flash("New password and confirm password do not match.", "danger")
                return render_template("settings.html", settings=settings_data)

            connection = None
            cursor = None

            try:
                connection = get_db_connection()
                cursor = connection.cursor()

                cursor.execute(
                    "SELECT password_hash FROM users WHERE id = %s",
                    (current_user.id,)
                )

                user_record = cursor.fetchone()

                if not user_record or not bcrypt.check_password_hash(
                    user_record[0], current_password
                ):
                    flash("Current password is incorrect.", "danger")
                    return render_template("settings.html", settings=settings_data)

                new_password_hash = bcrypt.generate_password_hash(
                    new_password
                ).decode("utf-8")

                cursor.execute(
                    "UPDATE users SET password_hash = %s WHERE id = %s",
                    (new_password_hash, current_user.id)
                )

                connection.commit()

            except mysql.connector.Error:
                if connection:
                    connection.rollback()

                flash("Password update failed. Please try again.", "danger")
                return render_template("settings.html", settings=settings_data)

            finally:
                if cursor:
                    cursor.close()

                if connection and connection.is_connected():
                    connection.close()

        # Save hospital and system settings
        try:
            update_settings({
                "hospital_name": hospital_name,
                "hospital_email": hospital_email,
                "phone_number": phone_number,
                "website": website,
                "hospital_address": hospital_address,
                "date_format": date_format,
                "currency": currency,
                "timezone": timezone
            })

            flash("Settings saved successfully!", "success")
            return redirect(url_for("settings"))

        except mysql.connector.Error:
            flash("Unable to save settings. Please try again.", "danger")
            settings_data = get_settings()

    return render_template("settings.html", settings=settings_data)



if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "create-admin":
        create_admin()
    elif len(sys.argv) > 1 and sys.argv[1] == "create-user":
        create_user()
    else:
        app.run(debug=False)
