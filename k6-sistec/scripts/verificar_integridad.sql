-- Ejecutar con: psql -v run_id=RUN_ID -f verificar_integridad.sql
\set ON_ERROR_STOP on
\if :{?run_id}
\else
\echo 'Falta -v run_id=RUN_ID'
\quit 2
\endif

CREATE TEMP VIEW k6_tenants AS
SELECT id, nombre FROM companies
WHERE split_part(nombre, ' ', 1) = 'K6'
  AND split_part(nombre, ' ', 2) ~ '^[CEPR]0[1-4]$'
  AND split_part(nombre, ' ', 3) IN (:'run_id' || 'a', :'run_id' || 'b');

\echo 'Empresas del ensayo (deben ser exactamente dos)'
SELECT id,nombre FROM k6_tenants ORDER BY id;
DO $$
BEGIN
  IF (SELECT count(*) FROM k6_tenants) <> 2 THEN
    RAISE EXCEPTION 'RUN_ID debe identificar exactamente dos empresas k6';
  END IF;
END $$;

\echo 'Sobrepagos (debe devolver 0 filas)'
SELECT s.empresa_id,s.id AS servicio_id,
  s.monto+COALESCE((SELECT sum(subtotal) FROM service_items WHERE servicio_id=s.id),0) AS total,
  COALESCE((SELECT sum(monto) FROM payments WHERE servicio_id=s.id AND estado='PAGADO'),0) AS pagado
FROM services s JOIN k6_tenants k ON k.id=s.empresa_id
WHERE COALESCE((SELECT sum(monto) FROM payments WHERE servicio_id=s.id AND estado='PAGADO'),0)
  > s.monto+COALESCE((SELECT sum(subtotal) FROM service_items WHERE servicio_id=s.id),0);

\echo 'Stock negativo (debe devolver 0 filas)'
SELECT p.empresa_id,p.id,p.stock FROM products p
JOIN k6_tenants k ON k.id=p.empresa_id WHERE p.stock<0;

\echo 'Stock frente al saldo inicial y movimientos (debe devolver 0 filas)'
WITH expected AS (
 SELECT p.id,p.empresa_id,p.stock,
   CASE split_part(k.nombre,' ',2)
     WHEN 'C03' THEN 500 WHEN 'E02' THEN 10
     WHEN 'P03' THEN 5000 WHEN 'R01' THEN 2000
     WHEN 'R02' THEN CASE WHEN right(p.codigo,4)='0000' THEN 10 ELSE 1000 END
     ELSE 1000 END AS initial_stock,
   COALESCE((SELECT sum(CASE WHEN m.tipo='ENTRADA' THEN m.cantidad ELSE -m.cantidad END)
             FROM inventory_movements m WHERE m.producto_id=p.id),0) AS delta
 FROM products p JOIN k6_tenants k ON k.id=p.empresa_id
)
SELECT * FROM expected WHERE stock<>initial_stock+delta;

\echo 'Detalles de servicio con empresa diferente (debe devolver 0 filas)'
SELECT si.id,si.empresa_id,s.empresa_id AS orden_empresa,p.empresa_id AS producto_empresa
FROM service_items si JOIN services s ON s.id=si.servicio_id
JOIN products p ON p.id=si.producto_id JOIN k6_tenants k ON k.id=si.empresa_id
WHERE si.empresa_id<>s.empresa_id OR si.empresa_id<>p.empresa_id;

\echo 'Órdenes asociadas a otra empresa (debe devolver 0 filas)'
SELECT s.id,s.empresa_id,c.empresa_id AS cliente_empresa,e.empresa_id AS equipo_empresa,
 u.empresa_id AS responsable_empresa
FROM services s JOIN clients c ON c.id=s.cliente_id
LEFT JOIN equipment e ON e.id=s.equipo_id
LEFT JOIN users u ON u.id=s.usuario_responsable_id
JOIN k6_tenants k ON k.id=s.empresa_id
WHERE s.empresa_id<>c.empresa_id
 OR (e.id IS NOT NULL AND (s.empresa_id<>e.empresa_id OR e.cliente_id<>s.cliente_id))
 OR (u.id IS NOT NULL AND s.empresa_id<>u.empresa_id);

\echo 'Pagos asociados a otra empresa (debe devolver 0 filas)'
SELECT p.id,p.empresa_id,s.empresa_id AS orden_empresa
FROM payments p JOIN services s ON s.id=p.servicio_id
JOIN k6_tenants k ON k.id=p.empresa_id WHERE p.empresa_id<>s.empresa_id;

\echo 'Movimientos con empresa diferente (debe devolver 0 filas)'
SELECT m.id,m.empresa_id,p.empresa_id AS producto_empresa,s.empresa_id AS orden_empresa
FROM inventory_movements m JOIN products p ON p.id=m.producto_id
LEFT JOIN services s ON s.id=m.servicio_id JOIN k6_tenants k ON k.id=m.empresa_id
WHERE m.empresa_id<>p.empresa_id OR (m.servicio_id IS NOT NULL AND m.empresa_id<>s.empresa_id);

\echo 'Consumo sin salida equivalente por producto y orden (debe devolver 0 filas)'
WITH items AS (
 SELECT empresa_id,producto_id,servicio_id,sum(cantidad) qty
 FROM service_items GROUP BY 1,2,3
), movements AS (
 SELECT empresa_id,producto_id,servicio_id,sum(cantidad) qty
 FROM inventory_movements WHERE tipo='SALIDA' GROUP BY 1,2,3
)
SELECT COALESCE(i.empresa_id,m.empresa_id) empresa_id,
 COALESCE(i.producto_id,m.producto_id) producto_id,
 COALESCE(i.servicio_id,m.servicio_id) servicio_id,
 COALESCE(i.qty,0) items,COALESCE(m.qty,0) salidas
FROM items i FULL JOIN movements m USING(empresa_id,producto_id,servicio_id)
JOIN k6_tenants k ON k.id=COALESCE(i.empresa_id,m.empresa_id)
WHERE COALESCE(i.qty,0)<>COALESCE(m.qty,0);

\echo 'Comprobantes duplicados por orden (debe devolver 0 filas)'
SELECT i.empresa_id,i.servicio_id,count(*) cantidad FROM invoices i
JOIN k6_tenants k ON k.id=i.empresa_id
GROUP BY i.empresa_id,i.servicio_id HAVING count(*)>1;

\echo 'Comprobantes o detalles con pertenencia incoherente (debe devolver 0 filas)'
SELECT i.id AS comprobante,i.empresa_id,s.empresa_id AS orden_empresa,
 c.empresa_id AS cliente_empresa FROM invoices i
JOIN services s ON s.id=i.servicio_id JOIN clients c ON c.id=i.cliente_id
JOIN k6_tenants k ON k.id=i.empresa_id
WHERE i.empresa_id<>s.empresa_id OR i.empresa_id<>c.empresa_id
UNION ALL
SELECT ii.id,ii.empresa_id,i.empresa_id,p.empresa_id
FROM invoice_items ii JOIN invoices i ON i.id=ii.comprobante_id
LEFT JOIN products p ON p.id=ii.producto_id JOIN k6_tenants k ON k.id=ii.empresa_id
WHERE ii.empresa_id<>i.empresa_id OR (ii.producto_id IS NOT NULL AND ii.empresa_id<>p.empresa_id);

\echo 'Totales de comprobante incoherentes (debe devolver 0 filas)'
SELECT i.id,i.empresa_id,i.total,
 s.monto+COALESCE((SELECT sum(subtotal) FROM service_items WHERE servicio_id=s.id),0) AS orden_total,
 COALESCE((SELECT sum(subtotal) FROM invoice_items WHERE comprobante_id=i.id),0) AS detalle_total
FROM invoices i JOIN services s ON s.id=i.servicio_id
JOIN k6_tenants k ON k.id=i.empresa_id
WHERE i.total<>s.monto+COALESCE((SELECT sum(subtotal) FROM service_items WHERE servicio_id=s.id),0)
 OR i.total<>COALESCE((SELECT sum(subtotal) FROM invoice_items WHERE comprobante_id=i.id),0);

\echo 'Resumen por empresa'
SELECT k.id,k.nombre,
 (SELECT count(*) FROM clients WHERE empresa_id=k.id) clientes,
 (SELECT count(*) FROM services WHERE empresa_id=k.id) ordenes,
 (SELECT count(*) FROM payments WHERE empresa_id=k.id) pagos,
 (SELECT count(*) FROM invoices WHERE empresa_id=k.id) comprobantes
FROM k6_tenants k;
