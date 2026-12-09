from contextlib import contextmanager
from typing import Iterator

import mysql.connector
from mysql.connector import Error
from mysql.connector.connection import MySQLConnection


class DatabaseManager:
    """Gestiona la conexión física a MySQL."""

    def __init__(self, host, user, password, database):
        self.config = {
            "host": host,
            "user": user,
            "password": password,
            "database": database,
        }

    def ensure_appointment_date_datetime(self) -> None:
        """Si `appointment_date` es tipo DATE, amplía a DATETIME para guardar hora de cita."""
        conn = self.get_connection()
        if conn is None:
            return
        try:
            cur = conn.cursor()
            cur.execute(
                """
                SELECT DATA_TYPE FROM INFORMATION_SCHEMA.COLUMNS
                WHERE TABLE_SCHEMA = DATABASE()
                  AND TABLE_NAME = 'appointments'
                  AND COLUMN_NAME = 'appointment_date'
                """
            )
            row = cur.fetchone()
            if row and str(row[0]).lower() == "date":
                cur.execute("ALTER TABLE appointments MODIFY COLUMN appointment_date DATETIME")
                conn.commit()
                print("[DB] appointments.appointment_date → DATETIME")
        except Exception as e:
            print(f"[DB] Migración appointment_date omitida o ya aplicada: {e}")
        finally:
            conn.close()

    def ensure_appointment_is_priority_column(self) -> None:
        """Añade `is_priority` (BOOLEAN) si no existe, para marcar citas prioritarias en agenda."""
        conn = self.get_connection()
        if conn is None:
            return
        try:
            cur = conn.cursor()
            cur.execute(
                """
                SELECT COUNT(*) FROM INFORMATION_SCHEMA.COLUMNS
                WHERE TABLE_SCHEMA = DATABASE()
                  AND TABLE_NAME = 'appointments'
                  AND COLUMN_NAME = 'is_priority'
                """
            )
            row = cur.fetchone()
            if row and int(row[0]) == 0:
                cur.execute(
                    "ALTER TABLE appointments ADD COLUMN is_priority TINYINT(1) NOT NULL DEFAULT 0"
                )
                conn.commit()
                print("[DB] appointments.is_priority añadida")
        except Exception as e:
            print(f"[DB] Migración is_priority omitida o ya aplicada: {e}")
        finally:
            conn.close()

    def ensure_appointment_payment_paid_on_column(self) -> None:
        """Añade paid_on DATE en appointment_payments para registrar día del abono (opcional)."""
        conn = self.get_connection()
        if conn is None:
            return
        try:
            cur = conn.cursor()
            cur.execute(
                """
                SELECT COUNT(*) FROM INFORMATION_SCHEMA.COLUMNS
                WHERE TABLE_SCHEMA = DATABASE()
                  AND TABLE_NAME = 'appointment_payments'
                  AND COLUMN_NAME = 'paid_on'
                """
            )
            row = cur.fetchone()
            if row and int(row[0]) == 0:
                cur.execute(
                    """
                    ALTER TABLE appointment_payments
                    ADD COLUMN paid_on DATE NULL COMMENT 'Fecha en que el cliente abona'
                    AFTER note
                    """
                )
                conn.commit()
                print("[DB] appointment_payments.paid_on añadida")
        except Exception as e:
            print(f"[DB] Migración appointment_payments.paid_on omitida o ya aplicada: {e}")
        finally:
            conn.close()

    def ensure_appointment_payment_split_columns(self) -> None:
        """Añade transfer_amount y cash_amount en appointment_payments."""
        conn = self.get_connection()
        if conn is None:
            return
        try:
            cur = conn.cursor()
            for col, after in (("transfer_amount", "amount"), ("cash_amount", "transfer_amount")):
                cur.execute(
                    """
                    SELECT COUNT(*) FROM INFORMATION_SCHEMA.COLUMNS
                    WHERE TABLE_SCHEMA = DATABASE()
                      AND TABLE_NAME = 'appointment_payments'
                      AND COLUMN_NAME = %s
                    """,
                    (col,),
                )
                row = cur.fetchone()
                if row and int(row[0]) == 0:
                    cur.execute(
                        f"""
                        ALTER TABLE appointment_payments
                        ADD COLUMN {col} DECIMAL(12,2) NOT NULL DEFAULT 0.00
                        AFTER {after}
                        """
                    )
                    conn.commit()
                    print(f"[DB] appointment_payments.{col} añadida")
            cur.execute(
                """
                UPDATE appointment_payments
                SET cash_amount = amount, transfer_amount = 0
                WHERE COALESCE(transfer_amount, 0) = 0
                  AND COALESCE(cash_amount, 0) = 0
                  AND COALESCE(amount, 0) > 0
                """
            )
            conn.commit()
            for col, after in (
                ("transfer_verified", "verified_by"),
                ("cash_verified", "transfer_verified"),
            ):
                cur.execute(
                    """
                    SELECT COUNT(*) FROM INFORMATION_SCHEMA.COLUMNS
                    WHERE TABLE_SCHEMA = DATABASE()
                      AND TABLE_NAME = 'appointment_payments'
                      AND COLUMN_NAME = %s
                    """,
                    (col,),
                )
                flag_row = cur.fetchone()
                if flag_row and int(flag_row[0]) == 0:
                    cur.execute(
                        f"""
                        ALTER TABLE appointment_payments
                        ADD COLUMN {col} TINYINT(1) NOT NULL DEFAULT 0
                        AFTER {after}
                        """
                    )
                    conn.commit()
                    print(f"[DB] appointment_payments.{col} añadida")
        except Exception as e:
            print(f"[DB] Migración split transferencia/efectivo omitida o ya aplicada: {e}")
        finally:
            conn.close()

    def ensure_appointment_quoted_split_columns(self) -> None:
        """Cotización transferencia/efectivo en la cita (no es abono)."""
        conn = self.get_connection()
        if conn is None:
            return
        try:
            cur = conn.cursor()
            for col, after in (
                ("quoted_transfer_amount", "pending_balance"),
                ("quoted_cash_amount", "quoted_transfer_amount"),
            ):
                cur.execute(
                    """
                    SELECT COUNT(*) FROM INFORMATION_SCHEMA.COLUMNS
                    WHERE TABLE_SCHEMA = DATABASE()
                      AND TABLE_NAME = 'appointments'
                      AND COLUMN_NAME = %s
                    """,
                    (col,),
                )
                row = cur.fetchone()
                if row and int(row[0]) == 0:
                    cur.execute(
                        f"""
                        ALTER TABLE appointments
                        ADD COLUMN {col} DECIMAL(12,2) NOT NULL DEFAULT 0.00
                        AFTER {after}
                        """
                    )
                    conn.commit()
                    print(f"[DB] appointments.{col} añadida")
        except Exception as e:
            print(f"[DB] Migración cotización transferencia/efectivo omitida o ya aplicada: {e}")
        finally:
            conn.close()

    def ensure_appointment_signing_ot_table(self) -> None:
        """Tabla de códigos OTP de 6 dígitos para firma del cliente."""
        conn = self.get_connection()
        if conn is None:
            return
        try:
            cur = conn.cursor()
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS appointment_signing_ot (
                    id              BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
                    appointment_id  BIGINT UNSIGNED NOT NULL,
                    customer_id     BIGINT UNSIGNED NOT NULL,
                    code            CHAR(6)         NOT NULL,
                    created_at      TIMESTAMP       NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    consumed_at     TIMESTAMP       NULL DEFAULT NULL,
                    revoked_at      TIMESTAMP       NULL DEFAULT NULL,
                    PRIMARY KEY (id),
                    UNIQUE KEY uq_appointment_signing_ot_code (code),
                    INDEX idx_signing_ot_appointment (appointment_id),
                    INDEX idx_signing_ot_active (appointment_id, consumed_at, revoked_at),
                    CONSTRAINT fk_signing_ot_appointment
                        FOREIGN KEY (appointment_id) REFERENCES appointments (id),
                    CONSTRAINT fk_signing_ot_customer
                        FOREIGN KEY (customer_id) REFERENCES customers (id)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
                """
            )
            conn.commit()
        except Exception as e:
            print(f"[DB] Migración appointment_signing_ot omitida o ya aplicada: {e}")
        finally:
            conn.close()

    def get_connection(self) -> MySQLConnection | None:
        try:
            return mysql.connector.connect(**self.config)
        except Error as e:
            print(f"Error conectando a MySQL: {e}")
            return None

    @contextmanager
    def transaction(self) -> Iterator[MySQLConnection]:
        """Context manager: una transacción (commit/rollback) por bloque."""
        conn = self.get_connection()
        if conn is None:
            raise ConnectionError("No se pudo establecer conexión con MySQL.")
        try:
            conn.autocommit = False
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()