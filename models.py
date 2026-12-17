

import os
import mysql.connector
from dotenv import load_dotenv

load_dotenv()

DB_CONFIG = {
    "host": os.getenv("MYSQL_HOST", "localhost"),
    "port": int(os.getenv("MYSQL_PORT", "3306")),
    "user": os.getenv("MYSQL_USER", "root"),
    "password": os.getenv("MYSQL_PASSWORD"),
    "database": os.getenv("MYSQL_DATABASE", "hims_db"),
}

# Enable SSL when a CA certificate is configured
ssl_ca = os.getenv("MYSQL_SSL_CA")

if ssl_ca:
    DB_CONFIG.update({
        "ssl_ca": ssl_ca,
        "ssl_verify_cert": True,
        "ssl_verify_identity": True,
    })


def get_db_connection():
    return mysql.connector.connect(**DB_CONFIG)



def get_settings():
    connection = None
    cursor = None

    try:
        connection = get_db_connection()
        cursor = connection.cursor(dictionary=True)

        cursor.execute("SELECT * FROM settings ORDER BY id ASC LIMIT 1")
        settings = cursor.fetchone()

        if not settings:
            cursor.execute("""
                INSERT INTO settings (
                    hospital_name,
                    date_format,
                    currency,
                    timezone
                )
                VALUES (%s, %s, %s, %s)
            """, ("CareSync Hospital", "DD-MM-YYYY", "INR", "Asia/Kolkata"))

            connection.commit()

            cursor.execute("SELECT * FROM settings ORDER BY id ASC LIMIT 1")
            settings = cursor.fetchone()

        return settings

    finally:
        if cursor:
            cursor.close()
        if connection and connection.is_connected():
            connection.close()


def update_settings(data):
    connection = None
    cursor = None

    try:
        connection = get_db_connection()
        cursor = connection.cursor()

        cursor.execute("""
            UPDATE settings
            SET hospital_name = %s,
                hospital_email = %s,
                phone_number = %s,
                website = %s,
                hospital_address = %s,
                date_format = %s,
                currency = %s,
                timezone = %s
            WHERE id = (
                SELECT id FROM (
                    SELECT id FROM settings ORDER BY id ASC LIMIT 1
                ) AS selected_setting
            )
        """, (
            data.get("hospital_name"),
            data.get("hospital_email"),
            data.get("phone_number"),
            data.get("website"),
            data.get("hospital_address"),
            data.get("date_format"),
            data.get("currency"),
            data.get("timezone")
        ))

        connection.commit()
        return True

    except mysql.connector.Error:
        if connection:
            connection.rollback()
        raise

    finally:
        if cursor:
            cursor.close()
        if connection and connection.is_connected():
            connection.close()



def test_db_connection():
    connection = None

    try:
        connection = get_db_connection()

        if connection.is_connected():
            print("MySQL Database Connected Successfully!")

            cursor = connection.cursor()
            cursor.execute("SELECT DATABASE()")
            database = cursor.fetchone()

            print("Connected Database:", database[0])
            cursor.close()

    except mysql.connector.Error as error:
        print("Database Connection Error:", error)

    finally:
        if connection and connection.is_connected():
            connection.close()


if __name__ == "__main__":
    test_db_connection()
