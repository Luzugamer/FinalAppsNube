# Infraestructura y automatización de SisTec

Esta configuración prepara la campaña en **us-east-1**, cuenta AWS verificada
`238913834779`, repositorio `Luzugamer/FinalAppsNube`. Crear los archivos no crea
recursos ni publica cambios. No ejecutar `apply` hasta revisar el plan real.

## Arquitectura

- EC2 de aplicación: `m7i-flex.large`, 40 GiB gp3 cifrados; Caddy gestiona HTTPS,
  Nginx sirve React y balancea dos FastAPI. Redis y el perfil Prometheus/Grafana
  permanecen en esa VM. ELK no forma parte de la versión de AWS.
- RDS PostgreSQL 16 privado, Single-AZ, `db.t4g.micro` (2 vCPU, 1 GiB RAM), 20 GiB gp3 cifrados,
  crecimiento limitado a 40 GiB y respaldo automático de un día, compatible con
  la restricción del plan gratuito actual. `backup_retention_days` permite ampliar
  la retención cuando el plan de la cuenta lo admita; no admite desactivar respaldos.
- S3 privado: fotografías y un bucket separado para versiones y respaldos previos
  a migraciones. Se conserva la excepción existente de enlaces públicos de fotos:
  la aplicación entrega enlaces temporales al objeto privado.
- EC2 independiente `c7i-flex.large` (2 vCPU, 4 GiB RAM), 20 GiB, reservada para un generador de carga.
  Este cambio no instala ni ejecuta pruebas k6.

- Red propia con dos subredes públicas y dos privadas para RDS; sin NAT Gateway,
  ALB, ElastiCache, ECR ni Kubernetes. Las EC2 necesitan salida a Internet.
- Entrada pública solo 80/443; PostgreSQL solo acepta al SG de aplicación.
  Administración mediante Systems Manager, sin abrir SSH. Grafana/Prometheus
  permanecen en loopback y pueden consultarse por port forwarding de SSM.

La cuenta actual está en **Free plan**. AWS rechazó `t3.medium` y
`db.t4g.medium`; los valores anteriores conservan la capacidad de la VM de pruebas
y reducen la memoria de RDS de 4 a 1 GiB. Las futuras mediciones de capacidad deben
registrar esa diferencia. No se cambia automáticamente la cuenta a Paid plan.
Las clases siguen siendo configurables para una campaña con mayor capacidad.

## DNS gratuito y HTTPS

Dejar `domain = ""` produce `https://<IP elástica>.sslip.io`. No requiere comprar
un dominio ni un token DNS. También se admite un subdominio gratuito de DuckDNS
u otro proveedor apuntado a `application_ip`. Route 53 es opcional y solo usa
una zona pública que ya exista; nunca crea zonas ni delegaciones implícitas.

Caddy obtiene y renueva certificados públicos, conservados en sus volúmenes.
Los puertos 80/443 y la resolución pública correcta son necesarios. sslip.io es
un proveedor externo compartido: si hay una limitación DNS o de la autoridad
certificadora, se debe resolver antes de aceptar el despliegue; nunca se omite
la validación TLS. Las comprobaciones locales usan una CA de pruebas aislada,
sin solicitar certificados públicos.

## Inicialización de Terraform

Requisitos: Terraform 1.15.8, credenciales temporales del operador con permiso
para crear esta infraestructura y un directorio privado **fuera del repositorio**.
Los ejemplos siguientes son para Bash; las rutas pueden adaptarse a PowerShell.
El token del conector AWS de Codex no se copia a archivos ni a GitHub.

### Operador y sesión local

`operator/` administra únicamente las identidades IAM: `sistec-operator`, el rol
`sistec-campaign-terraform`, sus políticas y el límite de permisos de los roles
de aplicación. Su estado local se configura en una ruta privada fuera del repo.
No crea VPC, EC2, RDS ni buckets. La contraseña inicial de consola se genera por
una operación administrativa separada, con cambio obligatorio, y nunca entra
en las variables, el plan o el estado de Terraform. No se crean access keys.

En Windows, `scripts/deployment/aws_session.py --configure` prepara el perfil
`sistec-session` a partir de `sistec-login`. El script requiere Python con boto3
(puede ejecutarse con `uv run --python 3.12 --with boto3==1.42.0 python ...`). Usa `credential_process` para que
AWS CLI obtenga y renueve la sesión del navegador. La ruta de AWS CLI se adapta
para que también funcione con el SDK de Go usado por Terraform.

La sesión inicial de administración se usa solo para los módulos `operator/`
y `bootstrap/`. AWS no permite que root asuma roles. Para la campaña, iniciar
sesión con el usuario IAM y configurar los perfiles separados:

```powershell
aws login --profile sistec-operator-login --region us-east-1
python scripts/deployment/aws_session.py --prepare-operator --profile sistec-terraform
$env:AWS_PROFILE = 'sistec-terraform'
```

El primer inicio de sesión de consola exige cambiar la contraseña. Registrar
el MFA de ese usuario con un nombre que empiece por `sistec-operator`. El usuario
solo puede administrar sus propias credenciales de consola/MFA y asumir su rol;
tiene denegada la creación de claves permanentes. El rol tiene sesiones de una
hora y permisos limitados al proyecto. La cuenta y el rol efectivo se vuelven
a comprobar desde Terraform: `campaign/` rechaza root y otros roles.

Los roles que cree la campaña deben llevar el límite
`sistec-campaign-workload-boundary`. El aprovisionador no puede crear roles sin
él, cambiar sus propias políticas ni pasar roles ajenos a EC2. El límite evita
que modificar una política de aplicación otorgue permisos administrativos de IAM.
El operador también puede abrir terminales SSM en las instancias del proyecto.

Antes del bootstrap inicial, el módulo IAM puede revisarse y ejecutarse con
`AWS_PROFILE=sistec-session`, `TF_DATA_DIR` externo y el backend local apuntando
al archivo privado del operador. Una instalación ya preparada debe conservar
ese estado; no debe volver a crear o importar identidades por suposición.

1. Revisar si ya existe el proveedor OIDC `token.actions.githubusercontent.com`.
   En ese caso usar `create_github_oidc = false`; no crear otro ni apropiarse de él.
2. Copiar `bootstrap/terraform.tfvars.example` a una ruta privada y editarla.
   El bootstrap crea el bucket de estado con versionado y protección de borrado,
   y opcionalmente el proveedor OIDC. Guardar su estado local en esa misma ruta
   privada; contiene identificadores de infraestructura y debe respaldarse.

```bash
umask 077
export PRIVATE_DIR=/ruta/privada/sistec
mkdir -p "$PRIVATE_DIR/bootstrap-data" "$PRIVATE_DIR/campaign-data"
export TF_DATA_DIR="$PRIVATE_DIR/bootstrap-data"
terraform -chdir=infrastructure/terraform/bootstrap init \
  -backend-config="path=$PRIVATE_DIR/bootstrap.tfstate"
terraform -chdir=infrastructure/terraform/bootstrap plan \
  -var-file="$PRIVATE_DIR/bootstrap.tfvars" \
  -out="$PRIVATE_DIR/bootstrap.tfplan"
# Revisar el plan antes de crear recursos:
terraform -chdir=infrastructure/terraform/bootstrap apply "$PRIVATE_DIR/bootstrap.tfplan"
```

3. Copiar los ejemplos `campaign/backend.hcl.example` y
   `campaign/terraform.tfvars.example` al directorio privado. Elegir el correo
   inicial del superadministrador. El estado de la campaña se guarda en S3 con
   cifrado, versionado y bloqueo nativo (`use_lockfile = true`); no usa DynamoDB.

```bash
export TF_DATA_DIR="$PRIVATE_DIR/campaign-data"
export AWS_PROFILE=sistec-terraform
terraform -chdir=infrastructure/terraform/campaign init \
  -backend-config="$PRIVATE_DIR/backend.hcl"
terraform -chdir=infrastructure/terraform/campaign plan \
  -var-file="$PRIVATE_DIR/campaign.tfvars" -out="$PRIVATE_DIR/campaign.tfplan"
# El plan binario puede contener datos sensibles: no subirlo a artefactos públicos.
terraform -chdir=infrastructure/terraform/campaign apply "$PRIVATE_DIR/campaign.tfplan"
terraform -chdir=infrastructure/terraform/campaign output github_variables
```

La infraestructura se administra por separado de las versiones de aplicación.
No se otorga a GitHub permiso de administrador ni `terraform apply`; un cambio de
infraestructura requiere un plan revisado del operador. No se altera una VM
existente ni se importa infraestructura por suposición.

### Comprobación de la base de administración

El bootstrap se aplica y vuelve a planificar hasta obtener cero cambios. Comprobar
en AWS el versionado, cifrado, bloqueo de acceso público y denegación de HTTP del
bucket. El bloqueo de Terraform usa el objeto `.tflock`; no es S3 Object Lock ni
una política de retención de objetos.

Antes de crear la aplicación puede prepararse únicamente
`aws_iam_role.github_deploy` mediante un plan dirigido revisado de `campaign/`.
Esta separación inicial es excepcional: guarda el rol en el estado remoto de la
campaña, pero deja pendientes la red, las instancias, RDS, buckets de aplicación
y las políticas de despliegue. La siguiente etapa debe revisar un plan completo,
sin `-target`; un plan dirigido sin cambios no significa que toda la campaña esté
instalada. El rol conserva su límite de permisos y todavía no tiene políticas
de despliegue adjuntas.

Configurar `AWS_REGION` y `AWS_DEPLOY_ROLE_ARN` en las variables del repositorio y
ejecutar manualmente **Verify AWS foundation** desde `main`. Comprueba los claims
OIDC y la identidad real de STS; no despliega ni accede al estado de Terraform.
Mantener `AWS_DEPLOY_ENABLED=false`. El workflow de despliegue permanece separado.

Conservar los estados administrativos locales de `bootstrap/` y `operator/`
fuera del repositorio y respaldarlos cifrados en el prefijo `sistec/admin-backups/`
del bucket de estado. El rol de campaña solo tiene acceso a su propio estado y
lock, y el rol de GitHub no tiene acceso a esos estados o respaldos.

## GitHub Actions

El workflow `.github/workflows/ci.yml` se ejecuta al subir a `main`, en pull
requests y manualmente. Ejecuta frontend, suites de backend aisladas (unitarias,
integración, migraciones y balanceo), pruebas reales de imágenes de producción,
permisos de BD, Caddy/Nginx y comprobaciones Terraform simuladas sin AWS.

Después de provisionar, copiar a **Settings → Secrets and variables → Actions →
Variables** los valores de la salida `github_variables`. Son identificadores,
no claves. Mantener `AWS_DEPLOY_ENABLED=false` hasta comprobar las instancias
disponibles en SSM y el DNS. Cambiarlo a `true` habilita el despliegue en pushes
a `main`; una ejecución manual requiere marcar además `deploy`.

Para esta campaña se usa `sistecdomain.duckdns.org`, con
`DUCKDNS_TOKEN` en los secretos de Actions. La salida incluye `DUCKDNS_DOMAIN`
y `AWS_APP_PUBLIC_IP`. Antes de enviar el despliegue a SSM, el workflow actualiza
DuckDNS por HTTPS con esa IPv4 explícita y espera hasta que DNS apunte a ella.
No usa la IP del ejecutor de GitHub ni imprime el token o la URL de actualización.
Un rechazo, error de red o propagación incompleta detiene el despliegue. También
detecta un registro AAAA antiguo, que debe corregirse antes de habilitar HTTPS.

El workflow comprueba los claims OIDC emitidos antes de pedir el rol AWS, sin
imprimir el JWT. Esta comprobación detecta diferencias de configuración;
la validación criptográfica y la autorización efectiva las realiza AWS STS.

El rol OIDC solo confía en
`repo:Luzugamer@178255475/FinalAppsNube@1481354913:ref:refs/heads/main` y
audiencia `sts.amazonaws.com`. No hay claves AWS permanentes en GitHub. Activar
protección de `main` con los checks del workflow antes del uso regular; revisar
quién puede modificar Actions y su variable de activación. No usa
`pull_request_target` ni entrega permisos de despliegue a PRs.

La primera publicación usa `GITHUB_TOKEN` para GHCR. Las etiquetas contienen el
SHA completo del commit y el identificador/intento del workflow, de modo que una
repetición no sobreescribe una etiqueta anterior. Se prueban los mismos IDs de imagen antes de publicarlos.
Una copia `docker save` con manifiesto y SHA-256 viaja al bucket privado mediante
OIDC, bajo `releases/<commit>/<sha256>.tar.gz`. La VM descarga esa copia con su rol: no recibe un PAT ni un token de GitHub,
no compila código y no necesita que los paquetes GHCR sean públicos.

El documento SSM acepta únicamente un commit de 40 dígitos hexadecimales y un
checksum SHA-256. GitHub solo puede invocar ese documento en la EC2 de aplicación,
subir versiones a su prefijo y consultar el resultado. El workflow espera a que
SSM termine y falla si la operación remota falla. La concurrencia está limitada
en GitHub y con `flock` en la VM; cancelar la espera no debe interpretarse como
cancelar una operación remota ya enviada.

## Secretos y ciclo del despliegue

RDS administra su contraseña maestra en Secrets Manager. La primera ejecución
crea un parámetro SSM SecureString `/<nombre de campaña>/runtime` con claves JWT,
2FA, Redis, contraseñas de BD, monitoreo y superadministrador. La creación es
condicional: los siguientes despliegues conservan las claves. Terraform nunca
recibe sus valores. Las contraseñas de demostración no se habilitan en AWS.

El agente usa la cuenta maestra solo para preparar dos roles: `sistec_migrator`
puede crear el esquema y `sistec_runtime` solo opera los datos. La contraseña de
la cuenta maestra no llega a FastAPI. El runtime no puede cambiar el esquema ni
alterar la tabla `alembic_version`. El migrador y las réplicas verifican TLS de
PostgreSQL con el certificado y hostname de RDS.

Cada versión se descarga y verifica antes de detener la aplicación. El agente
pausa la entrada y las réplicas, guarda un `pg_dump` cifrado en S3, inicializa o
migra una sola vez, aplica los permisos y arranca Redis, dos réplicas, Nginx y
Caddy. Comprueba HTTPS con la CA pública, React, readiness, autenticación y dos
réplicas activas. Hay una ventana de mantenimiento; no se promete disponibilidad
continua durante migraciones.

Si falla, detiene la versión incompleta. Solo recupera las imágenes previas
cuando la revisión Alembic sigue siendo la misma. Si el esquema cambió, requiere
revisión del operador: no ejecuta downgrade ni restaura automáticamente datos.
Conserva el puntero de la última versión aceptada y el resultado privado bajo
`/var/lib/sistec`. Los errores de comandos se guardan allí con permisos 0600;
los logs de GitHub y SSM no muestran contraseñas.

Recuperar la contraseña inicial únicamente desde el parámetro privado con una
sesión de operador autorizada y cambiarla al acceder. No copiar el JSON a logs,
issues o reportes. La rotación de secretos es una operación independiente del
despliegue y debe conservar la clave que cifra el 2FA existente.

## Validación sin provisionar

```bash
terraform fmt -check -recursive infrastructure/terraform
terraform -chdir=infrastructure/terraform/bootstrap init -backend=false
terraform -chdir=infrastructure/terraform/bootstrap validate
terraform -chdir=infrastructure/terraform/campaign init -backend=false
terraform -chdir=infrastructure/terraform/campaign validate
terraform -chdir=infrastructure/terraform/campaign test
python3 -m pip install -r scripts/deployment/requirements-test.txt
python3 -m unittest discover -s scripts/deployment/tests -v
```

`terraform test` usa un proveedor AWS simulado y no llama a AWS. Los archivos de
lock fijan el proveedor. En local establecer `TF_DATA_DIR` y las salidas en el
directorio temporal externo acordado. En GitHub se usa `RUNNER_TEMP`; los
artefactos conservan resultados y la identidad de la versión, nunca secretos.

Las políticas del aprovisionador se obtienen de un plan JSON de creación mediante
IAM Policy Autopilot y se acotan con `scripts/deployment/scope_provisioning_policy.py`.
La base y el plan se mantienen en el directorio privado externo. El resultado
versionado está en `operator/policies/`. Esta base cubre la creación y configuración
actual; un plan futuro de eliminación o reemplazo debe generar y revisar sus
permisos específicos antes de ejecutarse. No se otorga `AdministratorAccess`.

Los permisos de identidad se obtuvieron con IAM Policy Autopilot y se limitaron
a recursos y parámetros usados. Reproducir la base desde la raíz del repositorio:

```bash
uvx iam-policy-autopilot@latest generate-policies \
  "$PWD/scripts/deployment/publish_release.py" \
  "$PWD/scripts/deployment/deploy.py" \
  "$PWD/backend/app/infrastructure/photo_storage.py" \
  --region us-east-1 --account 238913834779 \
  --service-hints s3 ssm secretsmanager \
  --tf-dir "$PWD/infrastructure/terraform/campaign" --pretty
```

`policies/actions.json` conserva las acciones utilizadas de esa base, excluyendo
las opciones ACL, etiquetas, Object Lambda, PassRole y claves KMS personalizadas
que nuestros llamados no usan. `iam.tf` les asigna los buckets, prefijos,
parámetro, secreto, instancia y documento concretos. `GetCommandInvocation`
requiere `Resource="*"`; no se concede ejecución arbitraria de comandos.
La política administrada del agente SSM incluye lecturas generales de parámetros;
una denegación explícita limita la aplicación a su propio parámetro e impide que
la VM generadora lea parámetros privados de la aplicación u otros proyectos.

Los cambios a `cloud-init` o al agente son cambios de infraestructura y requieren
su plan Terraform coordinado. Pueden reemplazar la EC2 de aplicación; los datos
de negocio y las fotografías permanecen en RDS y S3. El workflow de versiones
de aplicación no aplica estos cambios de infraestructura por su cuenta.

## Cierre de campaña

No hay eliminación programada. Al terminar, archivar evidencias, fotografías y
respaldos; desactivar `AWS_DEPLOY_ENABLED`; revisar los datos y después preparar
un plan de destrucción. RDS conserva protección de borrado y snapshot final;
los buckets no se vacían por fuerza. La instantánea final, los objetos versionados,
el estado de bootstrap y el parámetro SSM generado necesitan una decisión
explícita de conservación o eliminación. Pueden seguir generando cargos tras
eliminar las instancias. El nombre del snapshot final debe estar libre antes de
repetir una campaña con el mismo identificador.

Referencias: [estado S3](https://developer.hashicorp.com/terraform/language/backend/s3),
[OIDC de GitHub con AWS](https://docs.github.com/en/actions/how-tos/secure-your-work/security-harden-deployments/oidc-in-aws),
[HTTPS de Caddy](https://caddyserver.com/docs/automatic-https),
[DNS de sslip.io](https://sslip.io/).
