[CmdletBinding()]
param(
    [string]$RepositoryRoot = "C:\Users\angel\Oncoprecision",
    [switch]$SkipGitUpdate,
    [switch]$SkipRangePreflight
)

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"

$Repository = "angelitous/Oncoprecision"
$Branch = "integration/mammo-mx-remote-runtime-main-20261222"
$PrNumber = 53
$StateRoot = Join-Path $env:LOCALAPPDATA "OncoPrecision\MammoMXRemote"
$Python = Join-Path $StateRoot ".venv\Scripts\python.exe"
$ReportsRoot = Join-Path $StateRoot "reports"
$PreflightReport = Join-Path $ReportsRoot "mammo-mx-preflight.json"
$UtcStamp = (Get-Date).ToUniversalTime().ToString("yyyyMMdd-HHmmss")
$DiagnosticReport = Join-Path $ReportsRoot "mammo-mx-readiness-$UtcStamp.json"
$IdentityKey = Join-Path $StateRoot "secrets\mammo-mx-identity-key.bin"
$Checks = @()

function Add-Check {
    param(
        [string]$Section,
        [string]$Name,
        [string]$Status,
        [string]$Detail
    )
    $script:Checks += [pscustomobject]@{
        section = $Section
        name = $Name
        status = $Status
        detail = $Detail
    }
}

function Invoke-GitChecked {
    param([string[]]$Arguments)
    $output = & git -C $RepositoryRoot @Arguments 2>&1
    $code = $LASTEXITCODE
    if ($code -ne 0) {
        throw ("git " + ($Arguments -join " ") + " failed: " + (($output | Out-String).Trim()))
    }
    return ($output | Out-String).Trim()
}

function Write-Section {
    param([string]$Name)
    Write-Host ""
    Write-Host ("========== " + $Name + " ==========") -ForegroundColor Cyan
}

$Summary = [ordered]@{
    generated_at_utc = (Get-Date).ToUniversalTime().ToString("o")
    repository = $Repository
    branch = $Branch
    report_path = $DiagnosticReport
    checks = @()
    git = [ordered]@{}
    github = [ordered]@{}
    python = [ordered]@{}
    identity_key = [ordered]@{}
    local_research_state = $null
    supervisor_preflights = @()
    remote_preflight = $null
    decision = [ordered]@{}
}

try {
    Write-Section "1. REPOSITORY AND BRANCH"

    if (!(Test-Path (Join-Path $RepositoryRoot ".git"))) {
        throw "RepositoryRoot is not a Git checkout: $RepositoryRoot"
    }

    $remoteUrl = Invoke-GitChecked -Arguments @("remote", "get-url", "origin")
    if ($remoteUrl -notmatch "github\.com[:/]angelitous/Oncoprecision(\.git)?$") {
        throw "origin does not point to angelitous/Oncoprecision: $remoteUrl"
    }

    $dirtyLines = @(& git -C $RepositoryRoot status --porcelain)
    $isClean = ($dirtyLines.Count -eq 0)
    $initialBranch = Invoke-GitChecked -Arguments @("branch", "--show-current")
    $updateResult = "NOT_REQUESTED"
    $updateError = $null

    if ($SkipGitUpdate) {
        $updateResult = "SKIPPED_BY_PARAMETER"
    }
    elseif (!$isClean) {
        $updateResult = "BLOCKED_DIRTY_WORKTREE"
        $updateError = "Working tree contains local changes; no checkout or merge was attempted."
        Add-Check "git" "Safe fast-forward update" "BLOCKED" $updateError
    }
    else {
        try {
            $remoteRef = "refs/remotes/origin/$Branch"
            $fetchSpec = "+refs/heads/${Branch}:${remoteRef}"
            $fetchOutput = & git -C $RepositoryRoot fetch origin $fetchSpec 2>&1
            $fetchExit = $LASTEXITCODE
            if ($fetchExit -ne 0) {
                throw ("git fetch failed (exit " + $fetchExit + "): " + (($fetchOutput | Out-String).Trim()))
            }

            if ($initialBranch -ne $Branch) {
                $branchRef = "refs/heads/$Branch"
                & git -C $RepositoryRoot show-ref --verify --quiet $branchRef
                if ($LASTEXITCODE -eq 0) {
                    Invoke-GitChecked -Arguments @("switch", $Branch) | Out-Null
                }
                else {
                    Invoke-GitChecked -Arguments @("switch", "--track", "-c", $Branch, "origin/$Branch") | Out-Null
                }
            }

            $localHeadBeforeMerge = Invoke-GitChecked -Arguments @("rev-parse", "HEAD")
            $remoteHeadBeforeMerge = Invoke-GitChecked -Arguments @("rev-parse", $remoteRef)
            if ($localHeadBeforeMerge -eq $remoteHeadBeforeMerge) {
                $updateResult = "ALREADY_UP_TO_DATE"
            }
            else {
                & git -C $RepositoryRoot merge-base --is-ancestor HEAD $remoteRef
                $localIsAncestor = ($LASTEXITCODE -eq 0)
                if ($localIsAncestor) {
                    $mergeOutput = & git -C $RepositoryRoot merge --ff-only $remoteRef 2>&1
                    $mergeExit = $LASTEXITCODE
                    if ($mergeExit -ne 0) {
                        throw ("git merge --ff-only failed (exit " + $mergeExit + "): " + (($mergeOutput | Out-String).Trim()))
                    }
                    $updateResult = "UPDATED_FAST_FORWARD"
                }
                else {
                    & git -C $RepositoryRoot merge-base --is-ancestor $remoteRef HEAD
                    $remoteIsAncestor = ($LASTEXITCODE -eq 0)
                    if ($remoteIsAncestor) {
                        $updateResult = "LOCAL_AHEAD_OF_REMOTE"
                        $updateError = "Local branch contains commits not present on origin; no reset or force update was attempted."
                        Add-Check "git" "Safe fast-forward update" "REVIEW_REQUIRED" $updateError
                    }
                    else {
                        throw "Local and remote branches have diverged; no merge, reset or rebase was attempted."
                    }
                }
            }
        }
        catch {
            $updateResult = "UPDATE_FAILED"
            $updateError = $_.Exception.Message
            Add-Check "git" "Safe fast-forward update" "BLOCKED" $updateError
        }
    }


    $head = Invoke-GitChecked -Arguments @("rev-parse", "HEAD")
    $localBranch = Invoke-GitChecked -Arguments @("branch", "--show-current")
    $finalDirty = @(& git -C $RepositoryRoot status --porcelain)
    $Summary.git = [ordered]@{
        origin = $remoteUrl
        current_branch = $localBranch
        head = $head
        clean_worktree = ($finalDirty.Count -eq 0)
        update = $updateResult
        update_error = $updateError
        dirty_entries = $finalDirty.Count
    }

    if ($localBranch -eq $Branch) {
        Add-Check "git" "Expected branch" "PASS" $localBranch
    }
    else {
        Add-Check "git" "Expected branch" "BLOCKED" ("Current branch is " + $localBranch)
    }

    Write-Host ("Branch: " + $localBranch)
    Write-Host ("Commit: " + $head)
    Write-Host ("Worktree clean: " + ($finalDirty.Count -eq 0))
    Write-Host ("Update: " + $updateResult)

    Write-Section "2. GITHUB PR AND CI"

    $githubHeaders = @{
        Accept = "application/vnd.github+json"
        "X-GitHub-Api-Version" = "2022-11-28"
        "User-Agent" = "OncoPrecision-readiness-diagnostic"
    }
    $githubApiOk = $false
    try {
        $encodedBranch = [uri]::EscapeDataString($Branch)
        $branchInfo = Invoke-RestMethod -Method Get -Uri "https://api.github.com/repos/$Repository/branches/$encodedBranch" -Headers $githubHeaders -TimeoutSec 30
        $prInfo = Invoke-RestMethod -Method Get -Uri "https://api.github.com/repos/$Repository/pulls/$PrNumber" -Headers $githubHeaders -TimeoutSec 30
        $workflowInfo = Invoke-RestMethod -Method Get -Uri "https://api.github.com/repos/$Repository/actions/runs?branch=$encodedBranch&per_page=100" -Headers $githubHeaders -TimeoutSec 30

        $remoteHead = [string]$branchInfo.commit.sha
        $runsForHead = @($workflowInfo.workflow_runs | Where-Object { $_.head_sha -eq $remoteHead })
        $ciRows = @($runsForHead | Sort-Object created_at -Descending | ForEach-Object {
            [pscustomobject]@{
                workflow = $_.name
                event = $_.event
                status = $_.status
                conclusion = $_.conclusion
                head_sha = $_.head_sha
                created_at = $_.created_at
                html_url = $_.html_url
            }
        })

        $assurance = @($ciRows | Where-Object { $_.workflow -eq "OncoPrecision continuous code assurance" -and $_.event -eq "pull_request" } | Select-Object -First 1)
        $modelSmoke = @($ciRows | Where-Object { $_.workflow.StartsWith("Detection model smoke") -and $_.event -eq "pull_request" } | Select-Object -First 1)

        $assuranceSummary = $null
        $modelSmokeSummary = $null
        if ($assurance.Count -gt 0) { $assuranceSummary = $assurance[0] }
        if ($modelSmoke.Count -gt 0) { $modelSmokeSummary = $modelSmoke[0] }

        $Summary.github = [ordered]@{
            api_access = "PASS"
            remote_branch_head = $remoteHead
            local_head_matches_remote = ($head -eq $remoteHead)
            pr_number = $PrNumber
            pr_state = $prInfo.state
            pr_merged = [bool]$prInfo.merged
            pr_base = $prInfo.base.ref
            pr_head = $prInfo.head.sha
            pr_url = $prInfo.html_url
            ci_for_remote_head = $ciRows
            continuous_assurance = $assuranceSummary
            synthetic_model_smoke = $modelSmokeSummary
        }
        $githubApiOk = $true

        if ($head -eq $remoteHead) {
            Add-Check "github" "Local commit matches GitHub branch" "PASS" $remoteHead
        }
        else {
            Add-Check "github" "Local commit matches GitHub branch" "BLOCKED" ("Local " + $head + "; remote " + $remoteHead)
        }

        if ($prInfo.state -eq "open" -and !$prInfo.merged -and $prInfo.base.ref -eq "main") {
            Add-Check "github" "PR #53 state" "PASS" "Open against main; not merged."
        }
        else {
            Add-Check "github" "PR #53 state" "REVIEW_REQUIRED" ("state=" + $prInfo.state + "; merged=" + $prInfo.merged + "; base=" + $prInfo.base.ref)
        }

        if ($assurance.Count -gt 0) {
            Add-Check "github-ci" "Continuous code assurance" ([string]$assurance[0].conclusion) ([string]$assurance[0].status)
        }
        else {
            Add-Check "github-ci" "Continuous code assurance" "PENDING_OR_MISSING" "No pull_request run found for the remote branch head."
        }
        if ($modelSmoke.Count -gt 0) {
            Add-Check "github-ci" "Synthetic model smoke" ([string]$modelSmoke[0].conclusion) ([string]$modelSmoke[0].status)
        }
        else {
            Add-Check "github-ci" "Synthetic model smoke" "PENDING_OR_MISSING" "No pull_request run found for the remote branch head."
        }

        Write-Host ("GitHub head: " + $remoteHead)
        Write-Host ("PR #" + $PrNumber + ": " + $prInfo.state + "; merged=" + $prInfo.merged)
        foreach ($run in $ciRows) {
            Write-Host ("CI: " + $run.workflow + " | " + $run.event + " | " + $run.status + " | " + $run.conclusion)
        }
    }
    catch {
        $Summary.github = [ordered]@{
            api_access = "UNAVAILABLE"
            error = $_.Exception.Message
        }
        Add-Check "github" "GitHub API inspection" "REVIEW_REQUIRED" $_.Exception.Message
        Write-Warning ("GitHub API inspection failed: " + $_.Exception.Message)
    }

    Write-Section "3. PYTHON ENVIRONMENT AND LOCAL STATE"

    if (Test-Path $Python) {
        $Summary.python.executable = $Python
        $versionOutput = & $Python --version 2>&1
        $Summary.python.version = (($versionOutput | Out-String).Trim())

        $packageScript = Join-Path $env:TEMP ("oncoprecision-packages-" + [guid]::NewGuid().ToString("N") + ".py")
        $packageJson = Join-Path $ReportsRoot ("python-packages-" + $UtcStamp + ".json")
        $packageSummary = Join-Path $ReportsRoot ("python-packages-" + $UtcStamp + ".txt")
        $packageCode = @'
import importlib.metadata as md
import json
import sys
names = ("oncoprecision", "pydicom", "numpy", "scipy", "cryptography", "jsonschema", "pytest")
items = []
for name in names:
    try:
        version = md.version(name)
        state = "PRESENT"
    except md.PackageNotFoundError:
        version = None
        state = "MISSING"
    items.append({"name": name, "status": state, "version": version})
payload = {"python": sys.version, "packages": items}
with open(sys.argv[1], "w", encoding="utf-8") as stream:
    json.dump(payload, stream, ensure_ascii=False, indent=2)
with open(sys.argv[2], "w", encoding="utf-8") as stream:
    for item in items:
        stream.write("PACKAGE\t{}\t{}\t{}\n".format(
            item["name"], item["status"], item["version"] or ""
        ))
'@
        try {
            Set-Content -LiteralPath $packageScript -Value $packageCode -Encoding UTF8
            & $Python $packageScript $packageJson $packageSummary
            $packageExit = $LASTEXITCODE
            if ($packageExit -eq 0 -and (Test-Path $packageSummary)) {
                $Summary.python.package_report_path = $packageJson
                $packageLines = @(Get-Content -LiteralPath $packageSummary)
                foreach ($packageLine in $packageLines) {
                    $packageParts = $packageLine -split ([string][char]9)
                    if ($packageParts.Count -lt 3) { continue }
                    $packageName = $packageParts[1]
                    $packageState = $packageParts[2]
                    $packageVersion = if ($packageParts.Count -ge 4) { $packageParts[3] } else { "" }
                    $requiredPackage = $packageName -in @("oncoprecision", "pydicom", "numpy", "scipy", "cryptography", "jsonschema")
                    if ($packageState -eq "PRESENT") {
                        Add-Check "python" ("Package " + $packageName) "PASS" $packageVersion
                    }
                    elseif ($requiredPackage) {
                        Add-Check "python" ("Package " + $packageName) "BLOCKED" "Required runtime package is missing."
                    }
                    else {
                        Add-Check "python" ("Optional package " + $packageName) "REVIEW_REQUIRED" "Not installed; not required for the runtime readiness diagnostic."
                    }
                }
            }
            else {
                Add-Check "python" "Package inventory" "BLOCKED" ("Package inventory helper exit code " + $packageExit)
            }
        }
        catch {
            Add-Check "python" "Package inventory" "BLOCKED" $_.Exception.Message
        }
        finally {
            Remove-Item -LiteralPath $packageScript -Force -ErrorAction SilentlyContinue
        }
    }
    else {
        $Summary.python.executable = $Python
        Add-Check "python" "Project virtual environment" "BLOCKED" "Expected Python environment not found."
    }

    if (!(Test-Path $ReportsRoot)) {
        New-Item -ItemType Directory -Path $ReportsRoot -Force | Out-Null
    }

    $Summary.identity_key.path = $IdentityKey
    if (Test-Path $IdentityKey) {
        $keyItem = Get-Item -LiteralPath $IdentityKey
        $Summary.identity_key.exists = $true
        $Summary.identity_key.bytes = $keyItem.Length
        $Summary.identity_key.content_exposed = $false
        if ($keyItem.Length -ge 32) {
            Add-Check "identity" "HMAC key file" "PASS" ("Exists; " + $keyItem.Length + " bytes. Key contents were not read or printed.")
        }
        else {
            Add-Check "identity" "HMAC key file" "BLOCKED" ("Key file is only " + $keyItem.Length + " bytes; at least 32 required.")
        }

        try {
            $acl = Get-Acl -LiteralPath $IdentityKey
            $broadRead = @($acl.Access | Where-Object {
                $_.AccessControlType -eq "Allow" -and
                $_.IdentityReference.Value -match "Everyone|Authenticated Users|BUILTIN\\Users|\\Users$|Domain Users" -and
                $_.FileSystemRights.ToString() -match "Read|FullControl|Modify"
            })
            $Summary.identity_key.broad_read_acl_entries = $broadRead.Count
            if ($broadRead.Count -eq 0) {
                Add-Check "identity" "Windows key ACL heuristic" "REVIEW_REQUIRED" "No broad-read ACE detected by the simple name check; verify the effective DACL manually."
            }
            else {
                Add-Check "identity" "Windows key ACL heuristic" "BLOCKED" ($broadRead.Count.ToString() + " broad-read ACL entry/entries detected. Review with icacls.")
            }
        }
        catch {
            Add-Check "identity" "Windows key ACL" "REVIEW_REQUIRED" $_.Exception.Message
        }
    }
    else {
        $Summary.identity_key.exists = $false
        Add-Check "identity" "HMAC key file" "BLOCKED" "Expected key file not found. Do not generate or rotate it automatically."
    }

    if (Test-Path $Python) {
        $helperPath = Join-Path $env:TEMP ("oncoprecision-local-state-" + [guid]::NewGuid().ToString("N") + ".py")
        $stateJsonPath = Join-Path $ReportsRoot ("mammo-mx-local-state-" + $UtcStamp + ".json")
        $stateSummaryPath = Join-Path $ReportsRoot ("mammo-mx-local-state-" + $UtcStamp + ".txt")
        $helperErrorPath = Join-Path $env:TEMP ("oncoprecision-local-state-" + [guid]::NewGuid().ToString("N") + ".err")
        $helperCode = @'
import json, sys, sqlite3
from pathlib import Path
from datetime import datetime, timezone

repo = Path(sys.argv[1])
state = Path(sys.argv[2])
result_path = Path(sys.argv[3])
summary_path = Path(sys.argv[4])
out = {
    "governance_records": [],
    "evidence_files": [],
    "artifact_inventory": [],
    "sqlite_databases": [],
    "task_gate_requirements": {},
}
summary = []

def known(value):
    return isinstance(value, str) and bool(value.strip()) and value.strip().upper() != "UNKNOWN"

try:
    from oncoprecision.governance.contracts import DatasetRecord
    records = sorted((state / "governance").glob("mammo-mx.dataset-record*.json"))
    if not records:
        summary.append("RECORD_NONE")
    for p in records:
        item = {"file": p.name}
        try:
            rec = DatasetRecord.from_dict(json.loads(p.read_text(encoding="utf-8")))
            required = {
                "license_id": known(rec.license_id),
                "license_reference": known(rec.license_reference),
                "rights_holder": known(rec.rights_holder),
                "permitted_use_scope": known(rec.permitted_use_scope),
                "redistribution_conditions": known(rec.redistribution_conditions),
                "research_restrictions": known(rec.research_restrictions),
                "authorization_date": known(rec.authorization_date),
                "authorization_evidence_reference": known(rec.authorization_evidence_reference),
                "responsible_for_intake": known(rec.responsible_for_intake),
            }
            item.update({
                "dataset_id": rec.dataset_id,
                "version": rec.version,
                "admission_status": rec.admission_status.value,
                "academic_research_use_gate": rec.academic_research_use_gate,
                "validation_status": rec.validation_status.value,
                "academic_use": rec.academic_use.value,
                "commercial_use": rec.commercial_use.value,
                "consent_status": rec.consent_status.value,
                "ethics_status": rec.ethics_status.value,
                "deidentification_status": rec.deidentification_status.value,
                "required_fields": required,
            })
            summary.append("RECORD\t{}\t{}\t{}".format(
                p.name, rec.admission_status.value, rec.academic_research_use_gate
            ))
            for field, present in required.items():
                summary.append("FIELD\t{}\t{}\t{}".format(
                    p.name, field, "PASS" if present else "REVIEW_REQUIRED"
                ))
        except Exception as exc:
            item.update({"parse_status": "INVALID", "error": type(exc).__name__ + ": " + str(exc)[:160]})
            summary.append("RECORD_INVALID\t{}\t{}".format(p.name, type(exc).__name__))
        out["governance_records"].append(item)
except Exception as exc:
    out["governance_import_error"] = type(exc).__name__ + ": " + str(exc)[:160]
    summary.append("GOVERNANCE_IMPORT_ERROR\t{}".format(type(exc).__name__))

tasks = (
    "bcqe-unsupervised-composition",
    "nvce-feature-stability",
    "mlle-2d-measurement",
    "roi-anatomy-segmentation",
    "bcqe-supervised-tissue-segmentation",
    "lesion-segmentation",
    "detection-lesion-localization",
)
try:
    from oncoprecision.training.supervisor import _required_external_evidence_gates
    for task in tasks:
        out["task_gate_requirements"][task] = list(_required_external_evidence_gates(task))
except Exception as exc:
    out["task_gate_import_error"] = type(exc).__name__ + ": " + str(exc)[:160]
    summary.append("TASK_GATE_IMPORT_ERROR\t{}".format(type(exc).__name__))

gov = state / "governance"
evidence_paths = sorted(gov.glob("*evidence*.json")) if gov.exists() else []
if not evidence_paths:
    summary.append("EVIDENCE_NONE")
for p in evidence_paths:
    try:
        payload = json.loads(p.read_text(encoding="utf-8"))
        item = {"file": p.name, "gates": {}}
        for task, gates in out["task_gate_requirements"].items():
            item["gates"][task] = {gate: (payload.get(gate) is True) for gate in gates}
            for gate, passed in item["gates"][task].items():
                summary.append("EVIDENCE\t{}\t{}\t{}\t{}".format(
                    p.name, task, gate, "PASS" if passed else "REVIEW_REQUIRED"
                ))
        out["evidence_files"].append(item)
    except Exception as exc:
        out["evidence_files"].append({"file": p.name, "parse_status": "INVALID", "error": type(exc).__name__})
        summary.append("EVIDENCE_INVALID\t{}\t{}".format(p.name, type(exc).__name__))

for folder_name in ("governance", "reports", "runs"):
    folder = state / folder_name
    if not folder.exists():
        continue
    for p in folder.rglob("*"):
        if not p.is_file() or p.suffix.lower() not in (".json", ".sqlite3", ".db"):
            continue
        name = p.name.lower()
        if not any(token in name for token in ("manifest", "split", "protocol", "report", "evidence", "dataset-record", "campaign")):
            continue
        try:
            stat = p.stat()
            out["artifact_inventory"].append({
                "file": str(p.relative_to(state)),
                "bytes": stat.st_size,
                "modified_utc": datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat()
            })
        except OSError:
            pass
        if len(out["artifact_inventory"]) >= 200:
            break

db_root = state / "state"
if db_root.exists():
    db_paths = sorted(list(db_root.glob("*.sqlite3")) + list(db_root.glob("*.db")))
else:
    db_paths = []
if not db_paths:
    summary.append("SQLITE_NONE")
for p in db_paths:
    item = {"file": p.name}
    try:
        uri = "file:" + str(p.resolve()).replace("\\", "/") + "?mode=ro"
        con = sqlite3.connect(uri, uri=True, timeout=3)
        item["integrity_check"] = con.execute("PRAGMA quick_check").fetchone()[0]
        item["user_version"] = con.execute("PRAGMA user_version").fetchone()[0]
        item["tables"] = [row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
        con.close()
        summary.append("SQLITE\t{}\t{}\t{}".format(
            p.name,
            "PASS" if item["integrity_check"] == "ok" else "REVIEW_REQUIRED",
            item["integrity_check"],
        ))
    except Exception as exc:
        item["read_status"] = "UNAVAILABLE"
        item["error"] = type(exc).__name__ + ": " + str(exc)[:120]
        summary.append("SQLITE\t{}\tREVIEW_REQUIRED\t{}".format(p.name, item["error"]))
    out["sqlite_databases"].append(item)

result_path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
summary_path.write_text("\n".join(summary) + "\n", encoding="utf-8")
'@
        try {
            Set-Content -LiteralPath $helperPath -Value $helperCode -Encoding UTF8
            & $Python $helperPath $RepositoryRoot $StateRoot $stateJsonPath $stateSummaryPath 2> $helperErrorPath
            $stateCode = $LASTEXITCODE
            if ($stateCode -eq 0 -and (Test-Path $stateJsonPath) -and (Test-Path $stateSummaryPath)) {
                $stateSummaryLines = @(Get-Content -LiteralPath $stateSummaryPath)
                $Summary.local_research_state = [ordered]@{
                    detail_report_path = $stateJsonPath
                    summary_path = $stateSummaryPath
                    summary_lines = $stateSummaryLines
                }
                Add-Check "local-state" "Governance and artifact inventory" "PASS" "Read-only Python inventory completed; detailed JSON and summary are preserved under reports."
                foreach ($stateLine in $stateSummaryLines) {
                    $parts = $stateLine -split ([string][char]9)
                    switch ($parts[0]) {
                        "RECORD" {
                            $recordStatus = "BLOCKED"
                            if ($parts.Count -ge 4 -and $parts[2] -eq "ACCEPTED" -and $parts[3] -eq "PASS") {
                                $recordStatus = "PASS"
                            }
                            Add-Check "governance" $parts[1] $recordStatus ("Admission=" + $parts[2] + "; academic gate=" + $parts[3])
                        }
                        "RECORD_NONE" {
                            Add-Check "governance" "DatasetRecord" "BLOCKED" "No external Mammo-MX DatasetRecord was found."
                        }
                        "RECORD_INVALID" {
                            Add-Check "governance" $parts[1] "BLOCKED" ("DatasetRecord parse failed: " + $parts[2])
                        }
                        "FIELD" {
                            Add-Check "governance-fields" ($parts[1] + " / " + $parts[2]) $parts[3] "Required field presence check; see detailed local-state JSON."
                        }
                        "EVIDENCE" {
                            Add-Check "evidence" ($parts[1] + " / " + $parts[2] + " / " + $parts[3]) $parts[4] "External evidence flag is not authenticated by software."
                        }
                        "SQLITE" {
                            Add-Check "sqlite" $parts[1] $parts[2] $parts[3]
                        }
                        "EVIDENCE_NONE" {
                            Add-Check "evidence" "External evidence files" "REVIEW_REQUIRED" "No local *evidence*.json file was found."
                        }
                        "SQLITE_NONE" {
                            Add-Check "sqlite" "Local research databases" "REVIEW_REQUIRED" "No SQLite database was found under the state directory."
                        }
                        default {
                            if ($stateLine) { Write-Host ("Local state: " + $stateLine) }
                        }
                    }
                }
                Write-Host ("Local state detail: " + $stateJsonPath)
                Write-Host ("Local state summary: " + $stateSummaryPath)
            }
            else {
                $helperError = ""
                if (Test-Path $helperErrorPath) { $helperError = Get-Content -LiteralPath $helperErrorPath -Raw }
                Add-Check "local-state" "Governance and artifact inventory" "BLOCKED" ("Python exit " + $stateCode + ": " + $helperError)
            }
        }
        catch {
            Add-Check "local-state" "Governance and artifact inventory" "BLOCKED" $_.Exception.Message
            Write-Warning ("Local-state inspection failed but the rest of the diagnostic will continue: " + $_.Exception.Message)
        }
        finally {
            Remove-Item -LiteralPath $helperPath -Force -ErrorAction SilentlyContinue
            Remove-Item -LiteralPath $helperErrorPath -Force -ErrorAction SilentlyContinue
        }
    }

    Write-Section "4. READ-ONLY SUPERVISOR PREFLIGHTS"

    $configCandidates = @()
    if (Test-Path $StateRoot) {
        $configCandidates = @(Get-ChildItem -LiteralPath $StateRoot -Filter "*supervisor*.json" -File -Recurse -ErrorAction SilentlyContinue |
            Where-Object {
                $_.FullName -notmatch "\\(cache|runs|\.venv)\\" -and
                $_.Name -notmatch "\.example\."
            })
    }

    if ($configCandidates.Count -gt 0 -and !(Test-Path $Python)) {
        Add-Check "supervisor-preflight" "Local supervisor configs" "BLOCKED" "Configs exist but the expected Python environment is missing; no preflight was attempted."
    }

    foreach ($configFile in @($configCandidates | Where-Object { Test-Path $Python })) {
        $safeName = [IO.Path]::GetFileNameWithoutExtension($configFile.Name) -replace "[^A-Za-z0-9._-]", "_"
        $supervisorReport = Join-Path $ReportsRoot ("supervisor-preflight-" + $safeName + "-" + $UtcStamp + ".json")
        $supervisorOutput = & $Python -m oncoprecision.training.supervisor preflight --config $configFile.FullName 2>&1
        $supervisorExit = $LASTEXITCODE
        $supervisorText = ($supervisorOutput | Out-String).Trim()
        $entry = [ordered]@{
            config = $configFile.FullName
            exit_code = $supervisorExit
            status = "UNPARSED"
            report_path = $supervisorReport
            report = $null
            output_excerpt = $null
        }
        try {
            $parsed = $supervisorText | ConvertFrom-Json
            $entry.status = [string]$parsed.status
            $entry.report = $parsed
            $parsed | ConvertTo-Json -Depth 30 | Set-Content -LiteralPath $supervisorReport -Encoding UTF8
            Add-Check "supervisor-preflight" $configFile.Name $entry.status ("Exit code " + $supervisorExit + "; read-only command.")
        }
        catch {
            $entry.output_excerpt = $supervisorText.Substring(0, [Math]::Min(1200, $supervisorText.Length))
            Add-Check "supervisor-preflight" $configFile.Name "BLOCKED" $entry.output_excerpt
        }
        $Summary.supervisor_preflights += [pscustomobject]$entry
        Write-Host ($configFile.Name + " | " + $entry.status + " | exit=" + $supervisorExit)
    }

    if ($configCandidates.Count -eq 0) {
        Add-Check "supervisor-preflight" "Local supervisor config" "NOT_FOUND" "No non-example *supervisor*.json was found under the external MammoMXRemote state directory."
        Write-Host "No local supervisor config found; none was created."
    }

    Write-Section "5. ZENODO RECORD AND REMOTE RANGE PREFLIGHT"

    if ($SkipRangePreflight) {
        Add-Check "remote-source" "Zenodo metadata and 13 ZIP Range probes" "SKIPPED" "Skipped by parameter."
    }
    elseif (Test-Path $Python) {
        $preflightOutput = & $Python -m oncoprecision.datasets.remote_audit_cli --timeout-seconds 45 --report-json $PreflightReport 2>&1
        $preflightExit = $LASTEXITCODE
        $entry = [ordered]@{
            exit_code = $preflightExit
            report_path = $PreflightReport
            status = "UNAVAILABLE"
            metadata_csv_sha256 = $null
            archives_probed = 0
            archive_count_expected = 13
            dicom_members_retrieved = $null
            full_archive_downloaded = $null
            archive_results = @()
            limitations = @()
        }

        if (Test-Path $PreflightReport) {
            try {
                $remote = Get-Content -LiteralPath $PreflightReport -Raw | ConvertFrom-Json
                $entry.status = [string]$remote.status
                $entry.metadata_csv_sha256 = $remote.metadata_csv_sha256
                $entry.archives_probed = $remote.archives_probed
                $entry.archive_count_expected = $remote.archive_count_expected
                $entry.dicom_members_retrieved = $remote.dicom_members_retrieved
                $entry.full_archive_downloaded = $remote.full_archive_downloaded
                $entry.archive_results = @($remote.archive_results | ForEach-Object {
                    [pscustomobject]@{
                        archive = $_.archive
                        status = $_.status
                        validator_mode = $_.range_validator_mode
                        reason_code = $_.reason_code
                    }
                })
                $entry.limitations = @($remote.limitations)
                if ($remote.status -eq "PASS" -and $remote.archives_probed -eq 13 -and !$remote.full_archive_downloaded -and $remote.dicom_members_retrieved -eq 0) {
                    Add-Check "remote-source" "Zenodo Metadata.csv and ZIP Range probes" "PASS" "Metadata verified and all 13 endpoints returned exact HTTP 206 range probes. No DICOM or full archive downloaded."
                }
                else {
                    Add-Check "remote-source" "Zenodo Metadata.csv and ZIP Range probes" "BLOCKED" ("status=" + $remote.status + "; archives=" + $remote.archives_probed + "/" + $remote.archive_count_expected)
                }
            }
            catch {
                Add-Check "remote-source" "Parse remote preflight report" "BLOCKED" $_.Exception.Message
            }
        }
        else {
            $entry.output_excerpt = (($preflightOutput | Out-String).Trim())
            Add-Check "remote-source" "Remote preflight report" "BLOCKED" $entry.output_excerpt
        }
        $Summary.remote_preflight = [pscustomobject]$entry
        Write-Host ("Preflight: " + $entry.status + " | exit=" + $preflightExit + " | ZIP=" + $entry.archives_probed + "/" + $entry.archive_count_expected)
    }

    Write-Section "6. DECISION"

    $blockers = @($Checks | Where-Object { $_.status -eq "BLOCKED" })
    $reviews = @($Checks | Where-Object { $_.status -eq "REVIEW_REQUIRED" -or $_.status -eq "PENDING_OR_MISSING" -or $_.status -eq "NOT_FOUND" })
    $Summary.checks = @($Checks)
    $Summary.decision = [ordered]@{
        blockers_count = $blockers.Count
        review_items_count = $reviews.Count
        blockers = @($blockers | ForEach-Object { $_.section + ": " + $_.name + " - " + $_.detail })
        review_items = @($reviews | ForEach-Object { $_.section + ": " + $_.name + " - " + $_.detail })
        training_started = $false
        aime_invoked = $false
        pixel_data_decoded = $false
        dicom_members_retrieved = 0
        full_archive_downloaded = $false
        clinical_deployment = "BLOCKED"
        malignancy_pathway = "BLOCKED"
    }

    $Summary | ConvertTo-Json -Depth 40 | Set-Content -LiteralPath $DiagnosticReport -Encoding UTF8

    Write-Host ""
    Write-Host "================ FINAL RESULT ================" -ForegroundColor Green
    Write-Host ("Diagnostic report: " + $DiagnosticReport)
    Write-Host ("Checks: " + $Checks.Count + " | Blockers: " + $blockers.Count + " | Reviews/pending: " + $reviews.Count)
    if ($Summary.remote_preflight) {
        Write-Host ("Remote preflight: " + $Summary.remote_preflight.status + " (" + $Summary.remote_preflight.archives_probed + "/13)")
    }
    if ($Summary.github.remote_branch_head) {
        Write-Host ("GitHub head: " + $Summary.github.remote_branch_head)
    }
    Write-Host "No DatasetRecord approval was created or modified."
    Write-Host "No DICOM member was retrieved; no AIME or training was started."
    Write-Host "=============================================="

    if ($blockers.Count -gt 0 -or $reviews.Count -gt 0) {
        exit 2
    }
    exit 0
}
catch {
    Write-Host ("DIAGNOSTIC FAILED: " + $_.Exception.Message) -ForegroundColor Red
    $Summary.fatal_error = $_.Exception.Message
    $Summary.checks = @($Checks)
    try {
        if (!(Test-Path $ReportsRoot)) {
            New-Item -ItemType Directory -Path $ReportsRoot -Force | Out-Null
        }
        $Summary | ConvertTo-Json -Depth 40 | Set-Content -LiteralPath $DiagnosticReport -Encoding UTF8
        Write-Host ("Partial diagnostic report: " + $DiagnosticReport)
    }
    catch {}
    exit 3
}
