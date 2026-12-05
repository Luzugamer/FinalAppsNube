<#
.SYNOPSIS
Inicia desarrollo o ejecuta pruebas aisladas con Docker Desktop (Linux).
.DESCRIPTION
No carga el .env del proyecto. La configuracion privada y los reportes se
guardan fuera del repositorio, en Nueva carpeta\tmp, salvo -WorkRoot explicito.
Detener desarrollo conserva sus volumenes; test-clean solo elimina sistec-test.
monitor-* administra Prometheus/Grafana; elk-* administra ELK.
obs-* conserva la operacion conjunta de ambos perfiles. dev-up respeta la seleccion guardada.
.EXAMPLE
.\scripts\local.ps1 dev-up
.EXAMPLE
.\scripts\local.ps1 test-all
.EXAMPLE
.\scripts\local.ps1 monitor-up
.EXAMPLE
.\scripts\local.ps1 elk-up
#>
[CmdletBinding()]
param(
    [Parameter(Position=0)]
    [ValidateSet('dev-up','dev-down','dev-restart','dev-status','dev-logs',
                 'test-unit','test-integration','test-migration','test-all','test-clean',
                 'test-baseline','test-reproduce','test-installation','test-acceptance','test-redis',
                 'obs-up','obs-down','obs-status','obs-logs','monitor-up','monitor-down','monitor-status','monitor-logs',
                 'elk-up','elk-down','elk-status','elk-logs','test-observability','test-mfa','test-live','test-balancer','test-storage')]
    [string]$Action = 'dev-status',
    [string]$WorkRoot,
    [ValidateRange(1,8)] [int]$Replicas = 0
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$projectRoot = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
if (-not $WorkRoot) {
    $WorkRoot = Join-Path (Split-Path -Parent $projectRoot) 'Nueva carpeta\tmp'
}
$WorkRoot = [IO.Path]::GetFullPath($WorkRoot)
if ($WorkRoot.StartsWith($projectRoot + [IO.Path]::DirectorySeparatorChar,
        [StringComparison]::OrdinalIgnoreCase) -or $WorkRoot -eq $projectRoot) {
    throw 'WorkRoot debe estar fuera del proyecto.'
}
$stateDirectory = Join-Path $WorkRoot 'sistec-local'
$outputDirectory = Join-Path $WorkRoot 'salida\sistec-local'
[IO.Directory]::CreateDirectory($stateDirectory) | Out-Null
[IO.Directory]::CreateDirectory($outputDirectory) | Out-Null
$settingsPath = Join-Path $stateDirectory 'settings.json'

function New-LocalSecret {
    $bytes = New-Object byte[] 32
    $rng = [Security.Cryptography.RandomNumberGenerator]::Create()
    try { $rng.GetBytes($bytes) } finally { $rng.Dispose() }
    return ([BitConverter]::ToString($bytes) -replace '-', '').ToLowerInvariant()
}

if (-not (Test-Path -LiteralPath $settingsPath)) {
    $settings = Get-Content -LiteralPath (Join-Path $projectRoot 'config\local.example.json') -Raw | ConvertFrom-Json
    $settings.DevDatabasePassword = New-LocalSecret
    $settings.TestDatabasePassword = New-LocalSecret
    $settings.SecretKey = New-LocalSecret
    [IO.File]::WriteAllText($settingsPath, ($settings | ConvertTo-Json), (New-Object Text.UTF8Encoding($false)))
}
$settings = Get-Content -LiteralPath $settingsPath -Raw | ConvertFrom-Json
$settingsChanged = $false
foreach ($entry in @{MonitoringEnabled=$false; ElkEnabled=$false}.GetEnumerator()) {
    if (-not $settings.PSObject.Properties[$entry.Key]) {
        $settings | Add-Member -NotePropertyName $entry.Key -NotePropertyValue $entry.Value
        $settingsChanged = $true
    }
}
foreach ($property in @('MonitoringEnabled','ElkEnabled')) {
    if ($settings.$property -isnot [bool]) { throw "$property debe ser un booleano en settings.json." }
}
$monitorAction = $Action.StartsWith('monitor-') -or $Action.StartsWith('obs-')
$elkAction = $Action.StartsWith('elk-') -or $Action.StartsWith('obs-')
if ($Action -in @('monitor-up','obs-up')) { $settings.MonitoringEnabled = $true }
if ($Action -in @('monitor-down','obs-down')) { $settings.MonitoringEnabled = $false }
if ($Action -in @('elk-up','obs-up')) { $settings.ElkEnabled = $true }
if ($Action -in @('elk-down','obs-down')) { $settings.ElkEnabled = $false }
$monitorSelected = $settings.MonitoringEnabled -or $monitorAction
$elkSelected = $settings.ElkEnabled -or $elkAction
$secretProperties = @('DevRedisPassword','TestRedisPassword','MfaEncryptionKey')
if ($monitorSelected) { $secretProperties += @('MetricsToken','GrafanaPassword') }
if ($elkSelected) { $secretProperties += @('LogIngestToken','ElasticPassword','KibanaPassword','LogWriterPassword','ObserverPassword','KibanaEncryptionKey') }
foreach ($property in $secretProperties) {
    if (-not $settings.PSObject.Properties[$property]) {
        $settings | Add-Member -NotePropertyName $property -NotePropertyValue (New-LocalSecret)
        $settingsChanged = $true
    } elseif ([string]::IsNullOrWhiteSpace($settings.$property)) {
        $settings.$property = New-LocalSecret
        $settingsChanged = $true
    }
}
foreach ($entry in @{PrometheusPort=9090; GrafanaPort=3001; KibanaPort=5601}.GetEnumerator()) {
    if (-not $settings.PSObject.Properties[$entry.Key]) {
        $settings | Add-Member -NotePropertyName $entry.Key -NotePropertyValue $entry.Value
        $settingsChanged = $true
    }
}
foreach ($entry in @{BackendReplicas=2; DevProxyPrefix='172.29.242'; TestProxyPrefix='172.29.243'}.GetEnumerator()) {
    if (-not $settings.PSObject.Properties[$entry.Key]) {
        $settings | Add-Member -NotePropertyName $entry.Key -NotePropertyValue $entry.Value
        $settingsChanged = $true
    }
}
if ($Replicas) { $settings.BackendReplicas = $Replicas; $settingsChanged = $true }
if ([int]$settings.BackendReplicas -lt 1 -or [int]$settings.BackendReplicas -gt 8) { throw 'BackendReplicas debe estar entre 1 y 8.' }
foreach ($prefix in @($settings.DevProxyPrefix, $settings.TestProxyPrefix)) {
    if ($prefix -notmatch '^172\.(1[6-9]|2[0-9]|3[01])\.([0-9]{1,3})$' -or [int]($prefix.Split('.')[2]) -gt 255) {
        throw 'Los prefijos de proxy deben identificar una red privada 172.16-31.x.0/24.'
    }
}
if ($settings.DevProxyPrefix -eq $settings.TestProxyPrefix) { throw 'Las redes de desarrollo y pruebas deben ser distintas.' }

$ports = @($settings.FrontendPort, $settings.ApiPort, $settings.PostgresPort,
           $settings.PrometheusPort, $settings.GrafanaPort, $settings.KibanaPort)
foreach ($port in $ports) {
    if ([int]$port -lt 1024 -or [int]$port -gt 65535) { throw 'Puerto local fuera de rango.' }
}
if (@($ports | Select-Object -Unique).Count -ne $ports.Count) { throw 'Los puertos locales deben ser distintos.' }
foreach ($property in @('DevDatabasePassword','TestDatabasePassword','SecretKey')) {
    if ([string]::IsNullOrWhiteSpace($settings.$property)) { throw "Falta $property en settings.json" }
}

$runId = (Get-Date -Format 'yyyyMMdd-HHmmss') + '-' + [Guid]::NewGuid().ToString('N').Substring(0,6)
$secretDirectory = Join-Path $stateDirectory 'observability-secrets'
[IO.Directory]::CreateDirectory($secretDirectory) | Out-Null
$encoding = New-Object Text.UTF8Encoding($false)
$monitorSecrets = @{}
if ($monitorSelected) {
    $monitorSecrets = @{metrics_token=[string]$settings.MetricsToken; grafana_password=[string]$settings.GrafanaPassword}
}
foreach ($entry in $monitorSecrets.GetEnumerator()) {
    $secretPath = Join-Path $secretDirectory $entry.Key
    if (-not (Test-Path -LiteralPath $secretPath) -or (Get-Content -LiteralPath $secretPath -Raw) -cne $entry.Value) {
        [IO.File]::WriteAllText($secretPath, $entry.Value, $encoding)
    }
}
$reportDirectory = $outputDirectory
if ($Action -in @('test-unit','test-integration','test-migration','test-all','test-baseline','test-reproduce','test-installation','test-acceptance','test-redis','test-observability','test-mfa','test-live','test-balancer','test-storage')) {
    $reportDirectory = Join-Path $outputDirectory $runId
    [IO.Directory]::CreateDirectory($reportDirectory) | Out-Null
}
$variables = @{
    COMPOSE_PROFILES = ''
    SISTEC_FRONTEND_PORT = [string]$settings.FrontendPort
    SISTEC_API_PORT = [string]$settings.ApiPort
    SISTEC_POSTGRES_PORT = [string]$settings.PostgresPort
    SISTEC_PROXY_SUBNET = [string]$settings.DevProxyPrefix + '.0/24'
    SISTEC_PROXY_POOL = [string]$settings.DevProxyPrefix + '.128/25'
    SISTEC_PROXY_ADDRESS = [string]$settings.DevProxyPrefix + '.2'
    SISTEC_TEST_PROXY_SUBNET = [string]$settings.TestProxyPrefix + '.0/24'
    SISTEC_TEST_PROXY_POOL = [string]$settings.TestProxyPrefix + '.128/25'
    SISTEC_TEST_PROXY_ADDRESS = [string]$settings.TestProxyPrefix + '.2'
    SISTEC_DEV_DB_PASSWORD = [string]$settings.DevDatabasePassword
    SISTEC_TEST_DB_PASSWORD = [string]$settings.TestDatabasePassword
    SISTEC_LOCAL_SECRET = [string]$settings.SecretKey
    SISTEC_MFA_ENCRYPTION_KEY = [string]$settings.MfaEncryptionKey
    SISTEC_DEV_REDIS_PASSWORD = [string]$settings.DevRedisPassword
    SISTEC_TEST_REDIS_PASSWORD = [string]$settings.TestRedisPassword
    SISTEC_TEST_REDIS_ID = $runId
    SISTEC_TEST_REDIS_NAMESPACE = 'test-' + $runId
    SISTEC_METRICS_TOKEN = $(if ($settings.MonitoringEnabled) { [string]$settings.MetricsToken } else { '' })
    SISTEC_LOG_INGEST_URL = $(if ($settings.ElkEnabled) { 'http://logstash:8080' } else { '' })
    SISTEC_LOG_INGEST_TOKEN = $(if ($settings.ElkEnabled) { [string]$settings.LogIngestToken } else { '' })
    SISTEC_OBS_SECRET_DIR = $secretDirectory
    SISTEC_PROMETHEUS_PORT = [string]$settings.PrometheusPort
    SISTEC_GRAFANA_PORT = [string]$settings.GrafanaPort
    SISTEC_KIBANA_PORT = [string]$settings.KibanaPort
    SISTEC_DEV_DATABASE_URL = 'postgresql://sistec_dev_user:' + [Uri]::EscapeDataString($settings.DevDatabasePassword) + '@postgres-dev:5432/sistec_dev'
    SISTEC_TEST_DATABASE_URL = 'postgresql://sistec_test_user:' + [Uri]::EscapeDataString($settings.TestDatabasePassword) + '@postgres-test:5432/siges_test'
    SISTEC_MIGRATION_DATABASE_URL = 'postgresql://sistec_test_user:' + [Uri]::EscapeDataString($settings.TestDatabasePassword) + '@postgres-migration:5432/siges_legacy'
    SISTEC_REPORT_DIR = $reportDirectory
}
if ($elkSelected) {
    foreach ($entry in @{SISTEC_ELASTIC_PASSWORD='ElasticPassword'; SISTEC_KIBANA_PASSWORD='KibanaPassword'; SISTEC_LOG_WRITER_PASSWORD='LogWriterPassword'; SISTEC_OBSERVER_PASSWORD='ObserverPassword'; SISTEC_KIBANA_ENCRYPTION_KEY='KibanaEncryptionKey'}.GetEnumerator()) {
        $variables[$entry.Key] = [string]$settings.($entry.Value)
    }
    # Setup containers need this token even while disabling an existing ELK stack.
    if (-not $settings.ElkEnabled) { $variables['SISTEC_LOG_INGEST_TOKEN'] = [string]$settings.LogIngestToken }
}
$previousEnvironment = @{}
foreach ($key in $variables.Keys) {
    $previousEnvironment[$key] = [Environment]::GetEnvironmentVariable($key, 'Process')
    [Environment]::SetEnvironmentVariable($key, $variables[$key], 'Process')
}
$composeBase = @('compose', '--env-file', (Join-Path $projectRoot 'config\compose.defaults'),
                 '-f', (Join-Path $projectRoot 'compose.local.yml'))
if ($monitorSelected) { $composeBase += @('-f', (Join-Path $projectRoot 'compose.observability.yml')) }
if ($elkSelected) { $composeBase += @('-f', (Join-Path $projectRoot 'compose.elk.yml')) }

function Invoke-LocalCompose {
    param([string]$Project, [string[]]$Arguments)
    if ($Arguments.Count -ge 2 -and $Arguments[0] -eq '--profile' -and $Arguments[1] -eq '*') {
        # On Unix, splatted wildcards expand to filenames. Keep this profile literal.
        $remainingArguments = @($Arguments | Select-Object -Skip 2)
        & docker @composeBase -p $Project --profile '*' @remainingArguments
    } else {
        & docker @composeBase -p $Project @Arguments
    }
    if ($LASTEXITCODE -ne 0) { throw "Docker Compose termino con codigo $LASTEXITCODE." }
}

function Clear-TestEnvironment {
    # Fixed project; development always uses a different Compose namespace.
    Invoke-LocalCompose -Project 'sistec-test' -Arguments @('--profile','*','down','--volumes','--remove-orphans')
}

function Start-Development {
    Invoke-LocalCompose 'sistec-dev' @('--profile','dev','build','backend','gateway','frontend')
    Invoke-LocalCompose 'sistec-dev' @('--profile','dev','up','-d','--wait','postgres-dev','redis-dev')
    Invoke-LocalCompose 'sistec-dev' @('--profile','dev','run','--rm','--no-deps','initialize')
    Invoke-LocalCompose 'sistec-dev' @('--profile','dev','up','-d','--no-deps','--wait','--wait-timeout','180','--scale',"backend=$($settings.BackendReplicas)",'backend','gateway','frontend')
    $prometheus = @(docker ps --filter 'label=com.docker.compose.project=sistec-dev' --filter 'label=com.docker.compose.service=prometheus' --format '{{.ID}}')
    if ($prometheus.Count) {
        docker kill --signal HUP $prometheus[0] | Out-Null
        if ($LASTEXITCODE -ne 0) { throw 'No se pudo recargar el descubrimiento de replicas en Prometheus.' }
    }
}

function Start-ConfiguredObservers {
    if ($settings.MonitoringEnabled) {
        Invoke-LocalCompose 'sistec-dev' @('--profile','monitoring','up','-d','--wait','--wait-timeout','180','prometheus','grafana','node-exporter')
    }
    if ($settings.ElkEnabled) {
        Invoke-LocalCompose 'sistec-dev' @('--profile','elk','up','-d','--build','--wait','--wait-timeout','360','logstash','kibana')
        Invoke-LocalCompose 'sistec-dev' @('--profile','elk','--profile','elk-setup','run','--rm','--no-deps','kibana-setup')
    }
}

$lock = $null
try {
    Get-Command docker -ErrorAction Stop | Out-Null
    $dockerEndpoint = & docker context inspect --format '{{.Endpoints.docker.Host}}'
    if ($LASTEXITCODE -ne 0 -or $dockerEndpoint -notmatch '^(npipe|unix)://' -or
            ($env:DOCKER_HOST -and $env:DOCKER_HOST -notmatch '^(npipe|unix)://')) {
        throw 'Este comando solo admite un motor Docker local; no se usara un servidor remoto.'
    }
    & docker info --format '{{.OSType}}' | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'Inicia Docker Desktop con el motor Linux y vuelve a ejecutar.' }
    $lockName = if ($Action.StartsWith('test-')) { 'tests.lock' } else { 'development.lock' }
    $lock = [IO.File]::Open((Join-Path $stateDirectory $lockName), [IO.FileMode]::OpenOrCreate,
                          [IO.FileAccess]::ReadWrite, [IO.FileShare]::None)
    switch ($Action) {
        'dev-up' {
            Start-Development
            Start-ConfiguredObservers
            Write-Host "Interfaz: http://localhost:$($settings.FrontendPort)"
            Write-Host "API: http://localhost:$($settings.ApiPort)/docs"
        }
        'dev-down' { Invoke-LocalCompose 'sistec-dev' @('--profile','*','down') }
        'dev-restart' {
            Invoke-LocalCompose 'sistec-dev' @('--profile','dev','restart','backend','gateway','frontend')
            Invoke-LocalCompose 'sistec-dev' @('--profile','dev','up','-d','--no-deps','--wait','--wait-timeout','180','--scale',"backend=$($settings.BackendReplicas)",'backend','gateway','frontend')
        }
        'dev-status' { Invoke-LocalCompose 'sistec-dev' @('--profile','dev','ps','--all') }
        'dev-logs' { Invoke-LocalCompose 'sistec-dev' @('--profile','dev','logs','--tail','100') }
        'test-clean' { Clear-TestEnvironment }
        { $_ -in @('monitor-up','elk-up','obs-up') } {
            Start-Development
            Start-ConfiguredObservers
            if ($Action -in @('monitor-up','obs-up')) {
                Write-Host "Grafana: http://localhost:$($settings.GrafanaPort) (usuario sistec)"
                Write-Host "Prometheus: http://localhost:$($settings.PrometheusPort)"
            }
            if ($Action -in @('elk-up','obs-up')) {
                Write-Host "Kibana: http://localhost:$($settings.KibanaPort) (usuario sistec_observer)"
            }
            Write-Host "Credenciales privadas: $settingsPath"
        }
        { $_ -in @('monitor-down','elk-down','obs-down') } {
            $services = @()
            if ($monitorAction) { $services += @('prometheus','grafana','node-exporter') }
            if ($elkAction) { $services += @('kibana','logstash','elasticsearch','elastic-setup','kibana-setup') }
            Invoke-LocalCompose 'sistec-dev' (@('--profile','*','stop') + $services)
            Invoke-LocalCompose 'sistec-dev' (@('--profile','*','rm','-f') + $services)
            $backends = @(docker ps --filter 'label=com.docker.compose.project=sistec-dev' --filter 'label=com.docker.compose.service=backend' --format '{{.ID}}')
            if ($backends.Count) {
                Invoke-LocalCompose 'sistec-dev' @('--profile','dev','up','-d','--no-deps','--wait','--wait-timeout','180','--scale',"backend=$($settings.BackendReplicas)",'backend')
            }
            Write-Host 'Perfil detenido; se conservaron los volumenes y los datos.'
        }
        { $_ -in @('monitor-status','elk-status','obs-status','monitor-logs','elk-logs','obs-logs') } {
            $services = @()
            if ($monitorAction) { $services += @('prometheus','grafana','node-exporter') }
            if ($elkAction) { $services += @('kibana','logstash','elasticsearch','elastic-setup','kibana-setup') }
            $arguments = if ($Action.EndsWith('-status')) { @('--profile','*','ps','--all') } else { @('--profile','*','logs','--tail','60') }
            Invoke-LocalCompose 'sistec-dev' ($arguments + $services)
        }
        default {
            $suites = if ($Action -eq 'test-all') { @('unit','integration','migration','balancer') }
                      elseif ($Action -eq 'test-baseline') { @('unit','integration','migration') }
                      elseif ($Action -eq 'test-reproduce') { @('integration') }
                      elseif ($Action -eq 'test-installation') { @('migration') }
                      elseif ($Action -eq 'test-acceptance') { @('integration') }
                      elseif ($Action -eq 'test-redis') { @('integration') }
                      elseif ($Action -eq 'test-observability') { @('integration') }
                      elseif ($Action -eq 'test-mfa') { @('integration') }
                      elseif ($Action -eq 'test-live') { @('integration') }
                      elseif ($Action -eq 'test-storage') { @('integration') }
                      elseif ($Action -eq 'test-balancer') { @('balancer') }
                      else { @($Action.Substring(5)) }
            $selection = if ($Action -eq 'test-baseline') { 'baseline' }
                         elseif ($Action -eq 'test-reproduce') { 'reproduce' }
                         elseif ($Action -eq 'test-installation') { 'installation' }
                         elseif ($Action -eq 'test-acceptance') { 'acceptance' }
                         elseif ($Action -eq 'test-redis') { 'redis' }
                         elseif ($Action -eq 'test-observability') { 'observability' }
                         elseif ($Action -eq 'test-mfa') { 'mfa' }
                         elseif ($Action -eq 'test-live') { 'live' }
                         elseif ($Action -eq 'test-storage') { 'storage' }
                         else { 'all' }
            $suiteFailed = $false
            Invoke-LocalCompose 'sistec-test' @('--profile','unit','build','unit')
            foreach ($suite in $suites) {
                Clear-TestEnvironment
                try {
                    if ($suite -eq 'balancer') {
                        Invoke-LocalCompose 'sistec-test' @('--profile','balancer','build','gateway-balanced')
                        Invoke-LocalCompose 'sistec-test' @('--profile','balancer','up','-d','--wait','postgres-test','redis-test')
                        Invoke-LocalCompose 'sistec-test' @('--profile','balancer','run','--rm','--no-deps','initialize-balanced')
                        Invoke-LocalCompose 'sistec-test' @('--profile','balancer','up','-d','--no-deps','--wait','--wait-timeout','120','--scale','backend-balanced=2','backend-balanced','gateway-balanced')
                        . (Join-Path $PSScriptRoot 'balancer-control.ps1')
                        Invoke-BalancerSuite -ComposeBase $composeBase -ReportDirectory $reportDirectory
                        continue
                    }
                    if ($suite -ne 'unit') {
                        $databaseService = if ($suite -eq 'migration') { 'postgres-migration' } else { 'postgres-test' }
                        Invoke-LocalCompose 'sistec-test' @('--profile',$suite,'up','-d','--wait','--wait-timeout','120',$databaseService,'redis-test')
                    }
                    Invoke-LocalCompose 'sistec-test' @('--profile',$suite,'run','--rm','--no-deps','-e',"TEST_SELECTION=$selection",$suite)
                } catch {
                    $suiteFailed = $true
                    Write-Warning "Fallo la suite ${suite}: $($_.Exception.Message)"
                    Invoke-LocalCompose 'sistec-test' @('--profile',$suite,'logs','--no-color','--tail','150')
                } finally {
                    Clear-TestEnvironment
                }
            }
            $runRecord = [ordered]@{ action = $Action; selection = $selection; suites = $suites;
                report_directory = $reportDirectory; failed = $suiteFailed; run_id = $runId }
            $runJson = $runRecord | ConvertTo-Json -Depth 6
            [IO.File]::WriteAllText((Join-Path $reportDirectory 'run.json'), $runJson, (New-Object Text.UTF8Encoding($false)))
            [IO.File]::WriteAllText((Join-Path $outputDirectory 'last-run.json'), $runJson, (New-Object Text.UTF8Encoding($false)))
            Write-Host "Reportes: $reportDirectory"
            if ($suiteFailed) { throw 'Una o mas suites fallaron; consulta los reportes.' }
        }
    }
    if ($settingsChanged -or $Action -in @('monitor-up','monitor-down','elk-up','elk-down','obs-up','obs-down')) {
        [IO.File]::WriteAllText($settingsPath, ($settings | ConvertTo-Json), (New-Object Text.UTF8Encoding($false)))
    }
} finally {
    if ($lock) { $lock.Dispose() }
    foreach ($key in $previousEnvironment.Keys) {
        [Environment]::SetEnvironmentVariable($key, $previousEnvironment[$key], 'Process')
    }
}
