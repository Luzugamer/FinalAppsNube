# Suite k6 para SisTec: dos empresas, tablas compartidas

Esta carpeta implementa los **16 casos** del plan vigente: C01–C04 (carga),
E01–E04 (estrés), P01–P04 (pico) y R01–R04 (resistencia). La preparación crea **dos empresas nuevas por
ejecución** mediante la API y no modifica datos de negocios preexistentes.

## Preparación

En la VM **sistec-k6**, instale k6 y Python 3. Copie la carpeta completa
`k6-sistec/`. La VM debe poder alcanzar la IPv4 **privada** de la VM app
por HTTP/HTTPS. `BASE_URL` debe apuntar al origen que atiende `/api/`
(proxy web o puerto 8000, según el despliegue).
Si transfiere el ZIP desde su PC, descomprímalo en la VM: contiene la
carpeta `k6-sistec/` completa y actualizada.

```bash
cd ~/k6-sistec
export BASE_URL=http://IP_PRIVADA_APP
export SUPERADMIN_EMAIL='CORREO_SUPERADMIN'
read -rs -p 'Clave del superadmin: ' SUPERADMIN_PASS; echo
export SUPERADMIN_PASS
read -rs -p 'Clave temporal de cuentas k6: ' TEST_PASS; echo
export TEST_PASS
chmod +x ejecutar.sh
python3 preparar.py C01 c0120261020
# Inicie ahora observar.sh en la VM app; después ejecute:
./ejecutar.sh C01 c0120261020 --prepared
```

`RUN_ID` debe ser único y tener al menos cuatro caracteres alfanuméricos;
se normaliza a un máximo de 12. No ponga contraseñas en comandos k6,
archivos de configuración ni Git. `preparar.py` requiere el superadministrador
global y crea, para cada empresa, cuentas `ADMIN`, `TECNICO` y `VENDEDOR`
con la clave temporal indicada. Guarda solo IDs y correos en
`k6/fixtures/CASE_RUN.json`, con permisos 0600. Las contraseñas permanecen
en variables de entorno. La preparación ocurre fuera de la ventana medida y
puede tardar varios minutos, especialmente en E02 y E03. Se informa el avance
cada 50 registros. Si falla
después de crear una empresa, revise o limpie esos datos antes de reutilizar
el RUN_ID: no se conserva un fixture parcial ni se reanuda automáticamente.
La modalidad `--prepared` ejecuta únicamente k6 con un fixture existente;
permite iniciar el monitor después de la preparación y cubrir toda la ventana
medida. Sin esa opción, `ejecutar.sh` prepara los datos y ejecuta la prueba
en una sola invocación.

Puede ejecutar los casos en cualquier orden, **uno por vez**:

```bash
./ejecutar.sh C02 c0220261020
./ejecutar.sh C03 c0320261020
./ejecutar.sh C04 c0420261020
./ejecutar.sh E01 e0120261020
./ejecutar.sh E02 e0220261020
./ejecutar.sh E03 e0320261020
./ejecutar.sh E04 e0420261020
./ejecutar.sh P01 p0120261020
./ejecutar.sh P02 p0220261020
./ejecutar.sh P03 p0320261020
./ejecutar.sh P04 p0420261020
./ejecutar.sh R01 r0120261020
./ejecutar.sh R02 r0220261020
./ejecutar.sh R03 r0320261020
./ejecutar.sh R04 r0420261020
```

## Caso y perfil

| Caso | Datos previos por empresa | Tráfico y duración |
|---|---|---|
| C01 | A: 50 clientes; B: 70; 20 órdenes cada una | Identidad y panel; 12 min: 2/6/3/1 min, 0→10/10/20/0 VU |
| C02 | 50/70 clientes y equipos, 12 licencias por empresa | 70 % lectura, 20 % altas de cliente/equipo, 10 % licencias; 12 min |
| C03 | 20 clientes, 20 órdenes, seis productos con stock 500 | 40 % altas, 20 % estados, 20 % consumo, 20 % lectura; 12 min; órdenes nuevas entran al conjunto de estados |
| C04 | 250 órdenes y 10 comprobantes por empresa | 30 % saldo, 20 % pago, 20 % emisión, 20 % PDF, 10 % detalle; 12 min |
| E01 | 50 clientes, 300 órdenes, seis productos con stock 1 000 por empresa | Mezcla 50/20/10/10/10; cinco escalones de 2 min entre 20 y 60 VU, 2 min adicionales a 60 y 2 min de recuperación; 15 min |
| E02 | 24 productos con stock 10 y órdenes independientes por empresa | Seis rondas de lotes A=5/10/20/40 y B=5 simultáneo; 12 min |
| E03 | Seis rondas, 20 órdenes para pago y 20 para comprobante por ronda y empresa | Dos pagos simultáneos de 80 sobre saldo 100; emisión concurrente y duplicados; 12 min |
| E04 | Tres cuentas por empresa y superadmin | 10 VU de fondo; login 1/2/4/8 por segundo, 2 min 30 s cada tasa y 2 min de recuperación; 12 min |
| P01 | 100 clientes y 100 órdenes por empresa | Tres pulsos a 40 VU y tres a 60, cada uno con 30 s de pico y 60 s de recuperación; 12 min |
| P02 | 100 clientes y 100 órdenes por empresa | B mantiene 10 VU mientras A añade 30/50 VU en tres pulsos por nivel; 12 min |
| P03 | 50 clientes/equipos, dos productos con stock 5 000 por empresa | Crear orden y consumir una unidad cada 5 s durante los pulsos; 12 min |
| P04 | 20 PDF de 10 líneas por empresa; JPEG de 300 KB | 75 % descarga PDF y 25 % QR/foto cada 5 s durante los pulsos; 12 min |
| R01 | 50 clientes, 200 órdenes, seis productos con stock 2 000 por empresa | 10 VU, mezcla 50/20/10/10/10; 2 min de rampa, 11 min constantes y 2 min de bajada |
| R02 | 50 clientes, 100 órdenes, seis productos por empresa | 10 VU con 5 % de rechazos esperados durante 12 min; 3 min de observación de lectura |
| R03 | Cuentas de las dos empresas y un cliente por empresa | 0,2 sesiones QR/s durante 13 min; caducidad después de 11 min y 2 min de observación; 15 min |
| R04 | 50 clientes y 90 órdenes reservadas por empresa | 10 VU de lectura; 10 órdenes, 10 pagos, cinco comprobantes, cinco licencias y dos fotos por minuto durante 12 min; 3 min de lectura final |

Los picos se repiten tres veces por nivel, con 60 s de recuperación después
de cada uno. E02 y E03 usan escenarios de
iteración única por VU para generar las solicitudes concurrentes. El
superadministrador se utiliza solo para crear las empresas y los usuarios;
las operaciones medidas se hacen con cuentas de sus respectivas empresas.

## Observación simultánea en la VM app

Ejecute el monitor antes de k6, con el mismo RUN_ID. En picos use muestreo
de 1 s; en resistencia, 10 s. R02 y R03 ya incluyen la observación
final en su duración nominal. Deje margen para la preparación previa de datos.

```bash
cd ~/sistec
bash scripts/observar.sh c0120261020 840 1
bash scripts/observar.sh r0320261020 1080 10
```

El CSV captura CPU y memoria de backend, PostgreSQL y frontend, memoria y
disco disponibles, conexiones, transacciones ociosas y esperas por lock.
Los nombres de contenedores esperados en AWS son `sistec_backend`,
`sistec_postgres` y `sistec_web`; compruébelos con `docker ps`.
Configure `POSTGRES_USER` y `POSTGRES_DB` en la terminal del monitor si
difieren de `sistec_user`/`sistec_db`. El monitor no lee archivos .env.
Para R03 reserve al menos 1 GB libre y mantenga 15 % de espacio en disco;
registre el número de workers del backend, porque las sesiones QR viven en
la memoria de cada proceso.

Al terminar, verifique la base desde la VM app. Copie el SQL a
`~/sistec/scripts/verificar_integridad.sql` si no está allí:

```bash
set -o pipefail
docker exec -i sistec_postgres psql -U sistec_user -d sistec_db \
  -v run_id=c0120261020 -f /dev/stdin < scripts/verificar_integridad.sql \
  | tee integridad_c0120261020.txt
```

La primera consulta debe listar exactamente dos empresas. Las consultas
de violaciones deben devolver **cero filas**. El SQL comprueba sobrepagos,
stock negativo, empresas inconsistentes, salidas y consumo descuadrados,
y comprobantes duplicados. E03 puede exponer un defecto real del backend:
la comprobación del saldo y el correlativo no están serializados por orden/
serie; un fallo de esta prueba es un resultado válido, no debe ocultarse.

Después de guardar la verificación y los resultados, limpie solo ese caso
desde la VM app. Copie allí `limpiar_prueba.sh` y `limpiar_prueba.sql` junto a
`verificar_integridad.sql`. El script exige que existan exactamente las dos
empresas identificadas por CASE/RUN_ID, elimina sus datos en orden de FK y
luego borra sus fotografías de `data/uploads/<empresa_id>`:

```bash
cd ~/sistec
bash scripts/limpiar_prueba.sh C01 c0120261020
```

Los usuarios iniciales, el superadministrador y las demás empresas no forman
parte del borrado. No ejecute la limpieza mientras el caso todavía está activo.

## Resultados y decisión

`ejecutar.sh` guarda en `k6/resultados/` el log, resumen k6,
series JSONL y nueve CSV: por empresa/operación/fase y por ventanas de
1, 10, 20, 30, 60, 100, 120 y 150 s. Los CSV registran RPS, TPS, transferencia,
percentiles y tamaño de muestra; un p95 con menos de 20 muestras se marca
como insuficiente. Conserve también
el CSV del monitor, el RUN_ID, fecha UTC, commit desplegado, especificación
de ambas VM y versión de k6. Las series distinguen errores inesperados de
rechazos 4xx esperados. `dropped_iterations` debe ser cero.

Se aplican los límites del plan: p95 de lecturas hasta 2 s, login y
escrituras hasta 3 s, PDF/foto hasta 5 s; errores inesperados bajo 1 % en
carga y en el pico planificado, ninguna fuga entre empresas ni violación de
integridad. El último escalón estable de E01 se determina con las series
por escalón, como límite exploratorio; R01 compara ventanas iniciales y
finales de 2 min (deriva p95 ≤ 20 %).
Una decisión de capacidad requiere revisar también CPU, RAM, disco,
conexiones y tráfico efectivo, no solo el resumen global. Si el tamaño
de la VM no sostiene los 10 VUs base, detenga el ensayo y publique un
perfil de capacidad revisado; no reinterprete el resultado como aprobado.
Durante el ensayo, detenga manualmente la carga si los errores inesperados
superan 10 % durante 30 s, el disco libre baja de 15 % o aparece
OOM. En picos la recuperación exige tres ventanas consecutivas de 20 s dentro
de los límites.

Los tiempos de resistencia permiten detectar degradación temprana;
no prueban estabilidad durante una jornada completa. Los 16 escenarios suman
3 h 27 min sin preparación ni conciliación.

La suite **no se ha ejecutado contra AWS desde este repositorio**. Antes
de usarla, confirme API accesible, credenciales válidas, espacio para
fixtures y fotos, y política de conservar o limpiar los datos de prueba.
