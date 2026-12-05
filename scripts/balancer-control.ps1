# Host-only Docker lifecycle operations for the isolated sistec-test project.
# Containers never receive the Docker socket. Requests contain an action and nonce only.
function Invoke-BalancerSuite {
    param([string[]]$ComposeBase, [string]$ReportDirectory)
    $ErrorActionPreference = 'Stop'
    $requestFile = Join-Path $ReportDirectory 'balancer-control-request.json'
    $responseFile = Join-Path $ReportDirectory 'balancer-control-response.json'
    $log = Join-Path $ReportDirectory 'balancer-compose.log'
    $targetId = @(docker @ComposeBase -p sistec-test --profile balancer ps -q backend-balanced)[0]
    if (-not $targetId) { throw 'No hay replicas aisladas para la prueba.' }
    $holder = $null
    $handled = ''
    $context = @{ Arguments = @($ComposeBase + @('-p','sistec-test','--profile','balancer','run','--rm','--no-deps','balancer')); Log = $log }
    $job = Start-Job -ArgumentList $context -ScriptBlock {
        param($Context)
        # Docker writes lifecycle progress to stderr even on successful runs.
        $ErrorActionPreference = 'Continue'
        $arguments = @($Context.Arguments)
        & docker @arguments *> $Context.Log
        return $LASTEXITCODE
    }
    try {
        while ($job.State -eq 'Running' -or $job.State -eq 'NotStarted') {
            if (Test-Path -LiteralPath $requestFile) {
                $request = Get-Content -LiteralPath $requestFile -Raw | ConvertFrom-Json
                if ($request.id -ne $handled) {
                    if ($request.id -notmatch '^[a-f0-9]{32}$' -or $request.action -notin @('stop','start','recreate')) {
                        throw 'Solicitud de control no permitida.'
                    }
                    $labels = (docker inspect --format '{{json .Config.Labels}}' $targetId) | ConvertFrom-Json
                    if ($labels.'com.docker.compose.project' -ne 'sistec-test' -or $labels.'com.docker.compose.service' -ne 'backend-balanced') {
                        throw 'El contenedor no pertenece al entorno de pruebas autorizado.'
                    }
                    $details = @{}
                    switch ($request.action) {
                        'stop' {
                            $networks = (docker inspect --format '{{json .NetworkSettings.Networks}}' $targetId) | ConvertFrom-Json
                            $network = @($networks.PSObject.Properties | Where-Object Name -like '*_proxy-test')[0]
                            $details.stopped_address = $network.Value.IPAddress
                            docker stop --time 2 $targetId | Out-Null
                        }
                        'start' { docker start $targetId | Out-Null }
                        'recreate' {
                            $otherIds = @(docker @ComposeBase -p sistec-test --profile balancer ps -q backend-balanced | Where-Object { $_ -ne $targetId })
                            $networks = (docker inspect --format '{{json .NetworkSettings.Networks}}' $targetId) | ConvertFrom-Json
                            $network = @($networks.PSObject.Properties | Where-Object Name -like '*_proxy-test')[0]
                            $details.old_address = $network.Value.IPAddress
                            docker rm -f $targetId | Out-Null
                            if ($LASTEXITCODE -ne 0) { throw 'No se pudo recrear la replica de pruebas.' }
                            $holder = 'sistec-test-dns-' + $request.id
                            docker run -d --rm --name $holder --label com.sistec.test-helper=balancer `
                                --network $network.Name --ip $details.old_address --user redis --read-only `
                                --cap-drop ALL --tmpfs /data:rw,noexec,nosuid,size=1m redis:7.4.7-alpine sleep 180 | Out-Null
                            if ($LASTEXITCODE -ne 0) { throw 'No se pudo reservar la direccion anterior para verificar DNS.' }
                            docker @ComposeBase -p sistec-test --profile balancer up -d --no-deps --wait --wait-timeout 120 --scale backend-balanced=2 backend-balanced | Out-Null
                            if ($LASTEXITCODE -ne 0) { throw 'No se pudo reconstruir la replica de pruebas.' }
                            $targetId = @(docker @ComposeBase -p sistec-test --profile balancer ps -q backend-balanced | Where-Object { $_ -notin $otherIds })[0]
                            $current = (docker inspect --format '{{json .NetworkSettings.Networks}}' $targetId) | ConvertFrom-Json
                            $details.new_address = $current.($network.Name).IPAddress
                            if ($details.old_address -eq $details.new_address) { throw 'La prueba debe cambiar realmente la IP de la replica.' }
                        }
                    }
                    if ($LASTEXITCODE -ne 0) { throw 'Fallo la operacion Docker de pruebas.' }
                    $handled = $request.id
                    $answer = @{id=$handled; ok=$true; action=$request.action; details=$details} | ConvertTo-Json -Depth 5
                    $temporary = $responseFile + '.tmp'
                    [IO.File]::WriteAllText($temporary, $answer, (New-Object Text.UTF8Encoding($false)))
                    Move-Item -LiteralPath $temporary -Destination $responseFile -Force
                    Write-Host "Balanceo: verificada operacion $($request.action) en una replica aislada."
                }
            }
            Start-Sleep -Milliseconds 100
        }
        $code = Receive-Job -Job $job -Wait -ErrorAction Stop
        if ([int]$code -ne 0) { throw "Fallaron las pruebas de balanceo; consulta $log" }
    } finally {
        if ($job.State -eq 'Running') { Stop-Job -Job $job }
        Remove-Job -Job $job -Force -ErrorAction SilentlyContinue
        if ($holder) {
            $helperIds = @(docker ps -a --filter "name=^$holder$" --filter 'label=com.sistec.test-helper=balancer' --format '{{.ID}}')
            foreach ($helperId in $helperIds) { docker rm -f $helperId | Out-Null }
        }
    }
}
