-- Cotización de la cita: cuánto valdría en transferencia vs efectivo.
-- No es un abono: no suma ni resta saldo.
SET @has_qt := (
    SELECT COUNT(*) FROM INFORMATION_SCHEMA.COLUMNS
    WHERE TABLE_SCHEMA = DATABASE()
      AND TABLE_NAME = 'appointments'
      AND COLUMN_NAME = 'quoted_transfer_amount'
);
SET @ddl_qt := IF(
    @has_qt = 0,
    'ALTER TABLE appointments ADD COLUMN quoted_transfer_amount DECIMAL(12,2) NOT NULL DEFAULT 0.00 AFTER pending_balance',
    'SELECT 1'
);
PREPARE stmt_qt FROM @ddl_qt;
EXECUTE stmt_qt;
DEALLOCATE PREPARE stmt_qt;

SET @has_qc := (
    SELECT COUNT(*) FROM INFORMATION_SCHEMA.COLUMNS
    WHERE TABLE_SCHEMA = DATABASE()
      AND TABLE_NAME = 'appointments'
      AND COLUMN_NAME = 'quoted_cash_amount'
);
SET @ddl_qc := IF(
    @has_qc = 0,
    'ALTER TABLE appointments ADD COLUMN quoted_cash_amount DECIMAL(12,2) NOT NULL DEFAULT 0.00 AFTER quoted_transfer_amount',
    'SELECT 1'
);
PREPARE stmt_qc FROM @ddl_qc;
EXECUTE stmt_qc;
DEALLOCATE PREPARE stmt_qc;
