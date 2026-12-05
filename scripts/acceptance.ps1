<#
.SYNOPSIS
Verifica los diez criterios de aceptación en Docker local.
.DESCRIPTION
Ejecuta la aceptación dos veces con BD de pruebas nueva, reinicia desarrollo
y compara sus datos y secuencias. Los reportes van fuera del proyecto.
.EXAMPLE
.\scripts\acceptance.ps1
#>
[CmdletBinding()]
param([string]$WorkRoot)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$projectRoot = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
if (-not $WorkRoot) { $WorkRoot = Join-Path (Split-Path -Parent $projectRoot) 'Nueva carpeta\tmp' }
$WorkRoot = [IO.Path]::GetFullPath($WorkRoot)
if ($WorkRoot -eq $projectRoot -or $WorkRoot.StartsWith($projectRoot + [IO.Path]::DirectorySeparatorChar,
        [StringComparison]::OrdinalIgnoreCase)) { throw 'WorkRoot debe estar fuera del proyecto.' }
$campaignId = (Get-Date -Format 'yyyyMMdd-HHmmss') + '-' + [Guid]::NewGuid().ToString('N').Substring(0,6)
$directory = Join-Path $WorkRoot ('salida\aceptacion\' + $campaignId)
[IO.Directory]::CreateDirectory($directory) | Out-Null
$localScript = Join-Path $PSScriptRoot 'local.ps1'
$encoding = New-Object Text.UTF8Encoding($false)

function Save-Json {
    param([string]$Name, $Value)
    [IO.File]::WriteAllText((Join-Path $directory $Name), ($Value | ConvertTo-Json -Depth 100), $encoding)
}

function Get-DevelopmentSnapshot {
    param([string]$Label)
    $source = Get-Content -LiteralPath (Join-Path $projectRoot 'backend\testing\environment_snapshot.py') -Raw
    $replicas = @(docker ps --filter 'label=com.docker.compose.project=sistec-dev' --filter 'label=com.docker.compose.service=backend' --format '{{.ID}}')
    if (-not $replicas.Count) { throw 'No hay una replica de desarrollo disponible.' }
    $snapshotJson = ($source | docker exec -i $replicas[0] python -) -join "`n"
    if ($LASTEXITCODE -ne 0) { throw 'No se pudo leer desarrollo; inícialo con scripts/local.ps1 dev-up.' }
    $snapshot = $snapshotJson | ConvertFrom-Json
    Save-Json ($Label + '.json') $snapshot
    return $snapshotJson
}

function Invoke-AcceptanceRun {
    param([string]$Label)
    & $localScript test-acceptance -WorkRoot $WorkRoot *>&1 | Tee-Object -FilePath (Join-Path $directory ($Label + '.log')) | Out-Host
    $index = Get-Content -LiteralPath (Join-Path $WorkRoot 'salida\sistec-local\last-run.json') -Raw | ConvertFrom-Json
    if ($index.action -ne 'test-acceptance' -or $index.failed) { throw 'La ejecución de aceptación no terminó correctamente.' }
    $manifest = Get-Content -LiteralPath (Join-Path $index.report_directory 'acceptance.json') -Raw | ConvertFrom-Json
    if (-not $manifest.passed) { throw 'Hay criterios de negocio pendientes.' }
    Save-Json ($Label + '-run.json') $index
    return $index.report_directory
}

try {
    # local.ps1 verifies Docker is local before any direct Docker operation here.
    & $localScript dev-status -WorkRoot $WorkRoot | Out-Host
    $before = Get-DevelopmentSnapshot 'development-before'
    $first = Invoke-AcceptanceRun 'first'
    $afterFirst = Get-DevelopmentSnapshot 'development-after-first'
    if ($before -cne $afterFirst) { throw 'Las pruebas alteraron el estado de desarrollo.' }
    & $localScript dev-restart -WorkRoot $WorkRoot *>&1 | Tee-Object -FilePath (Join-Path $directory 'restart.log') | Out-Host
    $afterRestart = Get-DevelopmentSnapshot 'development-after-restart'
    if ($before -cne $afterRestart) { throw 'El reinicio alteró datos o secuencias de desarrollo.' }
    $second = Invoke-AcceptanceRun 'second'
    if ($first -eq $second) { throw 'Las ejecuciones deben tener evidencias independientes.' }
    $afterSecond = Get-DevelopmentSnapshot 'development-after-second'
    if ($before -cne $afterSecond) { throw 'La regeneración de pruebas alteró desarrollo.' }
    $firstBurst = Get-Content -LiteralPath (Join-Path $first 'baseline\acceptance-stock-40.json') -Raw | ConvertFrom-Json
    $secondBurst = Get-Content -LiteralPath (Join-Path $second 'baseline\acceptance-stock-40.json') -Raw | ConvertFrom-Json
    if ($firstBurst.test_instance_started_at -eq $secondBurst.test_instance_started_at) {
        throw 'No se confirmó una nueva instancia de PostgreSQL de pruebas.'
    }
    Save-Json 'result.json' ([ordered]@{ passed = $true; first_run = $first; second_run = $second;
        environment_criterion = [ordered]@{ id = 'A10'; passed = $true; development_data_preserved = $true;
            development_sequences_preserved = $true; test_database_regenerated = $true } })
    Write-Host "Aceptación completa: $directory"
} catch {
    Save-Json 'failure.json' ([ordered]@{ passed = $false; reason = $_.Exception.Message })
    throw
}
