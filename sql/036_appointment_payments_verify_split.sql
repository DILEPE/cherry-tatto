-- Al verificar un abono, el admin marca si confirma transferencia y/o efectivo.

SET @has_tv := (
    SELECT COUNT(*)
    FROM information_schema.columns
    WHERE table_schema = DATABASE()
      AND table_name = 'appointment_payments'
      AND column_name = 'transfer_verified'
);

SET @ddl_tv := IF(
    @has_tv = 0,
    'ALTER TABLE appointment_payments ADD COLUMN transfer_verified TINYINT(1) NOT NULL DEFAULT 0 AFTER verified_by',
    'SELECT 1'
);
PREPARE stmt_tv FROM @ddl_tv;
EXECUTE stmt_tv;
DEALLOCATE PREPARE stmt_tv;

SET @has_cv := (
    SELECT COUNT(*)
    FROM information_schema.columns
    WHERE table_schema = DATABASE()
      AND table_name = 'appointment_payments'
      AND column_name = 'cash_verified'
);

SET @ddl_cv := IF(
    @has_cv = 0,
    'ALTER TABLE appointment_payments ADD COLUMN cash_verified TINYINT(1) NOT NULL DEFAULT 0 AFTER transfer_verified',
    'SELECT 1'
);
PREPARE stmt_cv FROM @ddl_cv;
EXECUTE stmt_cv;
DEALLOCATE PREPARE stmt_cv;
