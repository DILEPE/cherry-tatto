-- Desglose del abono: transferencia y efectivo.
-- Idempotente: solo añade columnas si no existen.

SET @has_transfer := (
    SELECT COUNT(*)
    FROM information_schema.columns
    WHERE table_schema = DATABASE()
      AND table_name = 'appointment_payments'
      AND column_name = 'transfer_amount'
);

SET @ddl_transfer := IF(
    @has_transfer = 0,
    'ALTER TABLE appointment_payments ADD COLUMN transfer_amount DECIMAL(12,2) NOT NULL DEFAULT 0.00 AFTER amount',
    'SELECT 1'
);
PREPARE stmt_transfer FROM @ddl_transfer;
EXECUTE stmt_transfer;
DEALLOCATE PREPARE stmt_transfer;

SET @has_cash := (
    SELECT COUNT(*)
    FROM information_schema.columns
    WHERE table_schema = DATABASE()
      AND table_name = 'appointment_payments'
      AND column_name = 'cash_amount'
);

SET @ddl_cash := IF(
    @has_cash = 0,
    'ALTER TABLE appointment_payments ADD COLUMN cash_amount DECIMAL(12,2) NOT NULL DEFAULT 0.00 AFTER transfer_amount',
    'SELECT 1'
);
PREPARE stmt_cash FROM @ddl_cash;
EXECUTE stmt_cash;
DEALLOCATE PREPARE stmt_cash;

-- Abonos viejos: todo el monto queda como efectivo.
UPDATE appointment_payments
SET cash_amount = amount,
    transfer_amount = 0
WHERE COALESCE(transfer_amount, 0) = 0
  AND COALESCE(cash_amount, 0) = 0
  AND COALESCE(amount, 0) > 0;
