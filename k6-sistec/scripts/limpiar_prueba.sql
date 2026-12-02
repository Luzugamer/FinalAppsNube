-- Uso desde limpiar_prueba.sh. Borra exclusivamente las dos empresas de CASE/RUN_ID.
\set ON_ERROR_STOP on
\if :{?case}
\else
\echo 'Falta -v case=C01'
\quit 2
\endif
\if :{?run_id}
\else
\echo 'Falta -v run_id=RUN_ID'
\quit 2
\endif

BEGIN;

CREATE TEMP TABLE k6_targets ON COMMIT DROP AS
SELECT id, nombre FROM companies
WHERE (nombre = 'K6 ' || :'case' || ' ' || :'run_id' || 'a'
       AND ruc_documento = 'K6' || :'run_id' || 'a')
   OR (nombre = 'K6 ' || :'case' || ' ' || :'run_id' || 'b'
       AND ruc_documento = 'K6' || :'run_id' || 'b');

DO $$
BEGIN
  IF (SELECT count(*) FROM k6_targets) <> 2 THEN
    RAISE EXCEPTION 'Se esperaban exactamente dos empresas para este CASE/RUN_ID';
  END IF;
END $$;

\echo 'Empresas que se eliminarán'
TABLE k6_targets;

-- Las tablas con FK sin CASCADE se eliminan antes de sus padres.
DELETE FROM audit_logs
WHERE empresa_id IN (SELECT id FROM k6_targets)
   OR (empresa_id IS NULL AND accion = 'CREAR_EMPRESA'
       AND entidad = 'Company' AND entidad_id IN (SELECT id FROM k6_targets));
DELETE FROM notifications WHERE empresa_id IN (SELECT id FROM k6_targets);
DELETE FROM invoice_items WHERE empresa_id IN (SELECT id FROM k6_targets);
DELETE FROM invoices WHERE empresa_id IN (SELECT id FROM k6_targets);
DELETE FROM payments WHERE empresa_id IN (SELECT id FROM k6_targets);
DELETE FROM inventory_movements WHERE empresa_id IN (SELECT id FROM k6_targets);
DELETE FROM service_items WHERE empresa_id IN (SELECT id FROM k6_targets);
DELETE FROM licenses WHERE empresa_id IN (SELECT id FROM k6_targets);
DELETE FROM services WHERE empresa_id IN (SELECT id FROM k6_targets);
DELETE FROM equipment WHERE empresa_id IN (SELECT id FROM k6_targets);
DELETE FROM products WHERE empresa_id IN (SELECT id FROM k6_targets);
DELETE FROM clients WHERE empresa_id IN (SELECT id FROM k6_targets);
DELETE FROM users WHERE empresa_id IN (SELECT id FROM k6_targets);
DELETE FROM companies WHERE id IN (SELECT id FROM k6_targets);

DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM companies WHERE id IN (SELECT id FROM k6_targets)) THEN
    RAISE EXCEPTION 'Quedaron empresas de prueba después de la limpieza';
  END IF;
END $$;

COMMIT;
