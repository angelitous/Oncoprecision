[CmdletBinding()]
param(
    [Parameter(Mandatory = $false)]
    [string]$BackupRoot
)

$ErrorActionPreference = "Stop"
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$PythonScript = Join-Path $PSScriptRoot "close_g0.py"
$ExpectedOriginPattern = '(^|[:/])angelitous/Oncoprecision(?:\.git)?$'

function Invoke-Git {
    param([Parameter(Mandatory = $true)][string[]]$GitArgs)
    $output = & git -C $RepoRoot @GitArgs
    if ($LASTEXITCODE -ne 0) {
        throw "Git falló: git $($GitArgs -join ' ')"
    }
    return $output
}

try {
    if (-not (Get-Command git -ErrorAction SilentlyContinue)) {
        throw "Git no está instalado o no está disponible en PATH."
    }
    if (-not (Get-Command py -ErrorAction SilentlyContinue)) {
        throw "No se encontró el launcher py de Python. Instala Python 3 y vuelve a ejecutar."
    }
    if (-not (Test-Path -LiteralPath $PythonScript -PathType Leaf)) {
        throw "No se encuentra scripts/close_g0.py. Actualiza el checkout a sprint/S0."
    }

    $origin = (& git -C $RepoRoot remote get-url origin).Trim()
    if ($LASTEXITCODE -ne 0 -or $origin -notmatch $ExpectedOriginPattern) {
        throw "El remoto origin no corresponde a angelitous/Oncoprecision. No se modifica este checkout."
    }

    $dirty = & git -C $RepoRoot status --porcelain
    if ($LASTEXITCODE -ne 0) {
        throw "No se pudo consultar el estado del checkout."
    }
    if ($dirty) {
        throw "El checkout contiene cambios locales. No se hará stash, reset ni sobrescritura. Guarda o resuelve esos cambios y vuelve a ejecutar."
    }

    Write-Host "Actualizando sprint/S0 desde origin..."
    Invoke-Git @("fetch", "--prune", "origin", "sprint/S0") | Out-Null

    $currentBranch = (Invoke-Git @("branch", "--show-current")).Trim()
    if ($currentBranch -ne "sprint/S0") {
        $branchExists = & git -C $RepoRoot show-ref --verify --quiet refs/heads/sprint/S0
        if ($LASTEXITCODE -eq 0) {
            Invoke-Git @("switch", "sprint/S0") | Out-Null
        }
        else {
            Invoke-Git @("switch", "--create", "sprint/S0", "--track", "origin/sprint/S0") | Out-Null
        }
    }

    Invoke-Git @("pull", "--ff-only", "origin", "sprint/S0") | Out-Null

    # The original Colab export is hash-sealed. A normal "git restore" may
    # skip rewriting a CRLF worktree file because Git normalizes it as clean.
    # Force checkout the index blob with autocrlf disabled for this operation.
    $sealedSource = "oncoprecision_arp_aime_colab_v0_2.py"
    Invoke-Git @("-c", "core.autocrlf=false", "-c", "core.eol=lf", "checkout-index", "--force", "--", $sealedSource) | Out-Null

    $manifestPath = Join-Path $RepoRoot "docs\forensics\embedded_artifacts_manifest.json"
    $manifest = Get-Content -LiteralPath $manifestPath -Raw | ConvertFrom-Json
    $expectedSha = ([string]$manifest.root_source.sha256).ToLowerInvariant()
    $actualSha = (Get-FileHash -LiteralPath (Join-Path $RepoRoot $sealedSource) -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($actualSha -ne $expectedSha) {
        $lineInfo = & git -C $RepoRoot check-attr text eol -- $sealedSource
        $autoCrlf = & git -C $RepoRoot config --get core.autocrlf
        throw "SHA-256 local no coincide tras checkout forzado. Esperado=$expectedSha; observado=$actualSha; core.autocrlf=$autoCrlf; atributos=$($lineInfo -join '; '). No se ejecuta la extracción."
    }
    Write-Host "SOURCE_SHA256=PASS ($actualSha)"

    $restoredStatus = & git -C $RepoRoot status --porcelain
    if ($LASTEXITCODE -ne 0 -or $restoredStatus) {
        throw "El checkout no quedó limpio tras restaurar el archivo fuente sellado. No se ejecuta la extracción."
    }

    $head = (Invoke-Git @("rev-parse", "HEAD")).Trim()
    $remoteHead = (Invoke-Git @("rev-parse", "origin/sprint/S0")).Trim()
    if ($head -ne $remoteHead) {
        throw "El checkout local no coincide con origin/sprint/S0; se detiene sin modificar más archivos."
    }

    Write-Host "Rama confirmada: sprint/S0 ($head)"
    Write-Host "Python:"
    & py -3 --version
    if ($LASTEXITCODE -ne 0) {
        throw "Python 3 no está disponible mediante py -3."
    }

    if ([string]::IsNullOrWhiteSpace($BackupRoot)) {
        $enteredPath = Read-Host "Ruta de disco externo para el bundle offline (ej. E:\OncoPrecisionBackups). Enter para omitir por ahora"
        if (-not [string]::IsNullOrWhiteSpace($enteredPath)) {
            $BackupRoot = $enteredPath.Trim('"').Trim()
        }
    }

    $pythonArgs = @("-3", $PythonScript)
    if (-not [string]::IsNullOrWhiteSpace($BackupRoot)) {
        $pythonArgs += @("--backup-root", $BackupRoot)
    }

    Write-Host "Ejecutando sellado estático. No se ejecutará código heredado ni se descargarán datos."
    & py @pythonArgs
    if ($LASTEXITCODE -ne 0) {
        throw "Falló el sellado estático. Conserva el mensaje de error y no ejecutes el código legado."
    }

    Write-Host ""
    Write-Host "Cuarentena local completada. G0 permanece INCOMPLETE hasta verificar el sandbox histórico y el tag."
    exit 0
}
catch {
    Write-Error $_
    exit 1
}
