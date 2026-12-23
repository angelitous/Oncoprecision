# Mammo-MX remote Range preflight and bounded audit — operator guide

**Status:** implementation in PR #49 Draft; do not treat the procedure as real-data validated until exact-head CI and the operator-network preflight pass.

## 1. Install the current branch

From a clean checkout of the PR #49 branch, install the project in the active virtual environment:

\`\`\`powershell
python -m pip install -e .
\`\`\`

The command is available as 'oncoprecision-mammo-mx-audit'. The repository shim is also available:

\`\`\`powershell
python scripts/research/run_mammo_mx_remote_audit.py
\`\`\`

## 2. Run the non-destructive preflight first

\`\`\`powershell
oncoprecision-mammo-mx-audit --report-json D:\oncoprecision-private\mammo-mx\preflight-report.json
\`\`\`

This mode only:
- reads the pinned Zenodo record metadata;
- downloads the small Metadata.csv and verifies exact length, published MD5 and SHA-256;
- requests one byte from each of the thirteen ZIP endpoints and requires an actual HTTP 206 response, exact Content-Range and exact body length. A strong ETag is used with If-Range when the endpoint supplies one; otherwise the fixed-version Zenodo record, pinned published MD5 metadata and total object size are recorded as the source-identity fallback. A weak ETag is never sent in If-Range.

It does not index ZIP central directories, build the member catalog, create the cache, retrieve a DICOM member or run AIME. A blocked endpoint must be investigated before proceeding. No Range capability is inferred from an Accept-Ranges header alone. The fallback records a pinned source identity; it does not recompute the whole-archive MD5 because no complete ZIP is downloaded.

## 3. Prepare protected external inputs

All paths below must be outside the Git checkout. Do not put DICOM files, Metadata.csv, patient crosswalks, identity keys, cache contents, SQLite catalogs/journals, features or model weights into Git.

You need:
- a reviewed Mammo-MX DatasetRecord JSON with ACCEPTED admission and academic research-use gate PASS;
- a protected identity-key file containing at least 32 bytes, with a stable non-secret key-version label;
- an external SQLite catalog path;
- an external bounded cache directory;
- an external audit-journal SQLite path;
- an external audit-output directory.

On POSIX, protect the identity-key file before execution:

\`\`\`bash
chmod 600 /secure/path/mammo-mx-identity.key
\`\`\`

On Windows, portable Python file-mode bits do not prove the file's DACL. Protect the file so only the intended operator account, SYSTEM and Administrators can read it; for example, adapt this PowerShell ACL command to the chosen secure location:

\`\`\`powershell
icacls D:\oncoprecision-private\mammo-mx\identity.key /inheritance:r
icacls D:\oncoprecision-private\mammo-mx\identity.key /grant:r "$($env:USERNAME):(R)" "SYSTEM:(R)" "Administrators:(R)"
\`\`\`

The program does not currently inspect Windows DACLs. This remains an operator security prerequisite.

## 4. Start a bounded audit explicitly

Do not use --execute-audit until the preflight passes and local rights/ethics/consent/privacy review is complete.

\`\`\`powershell
oncoprecision-mammo-mx-audit \`
  --execute-audit \`
  --dataset-record D:\oncoprecision-private\mammo-mx\dataset-record.json \`
  --identity-key-file D:\oncoprecision-private\mammo-mx\identity.key \`
  --identity-key-version mammo-mx-research-key-v1 \`
  --catalog-db D:\oncoprecision-private\mammo-mx\catalog\remote-catalog.sqlite3 \`
  --cache-root D:\oncoprecision-private\mammo-mx\cache \`
  --cache-max-bytes 2147483648 \`
  --journal-db D:\oncoprecision-private\mammo-mx\journal\remote-audit.sqlite3 \`
  --output-dir D:\oncoprecision-private\mammo-mx\audit \`
  --max-images-per-invocation 100 \`
  --report-json D:\oncoprecision-private\mammo-mx\audit\last-invocation.json
\`\`\`

This invocation is capped at 100 newly completed source images. The default is also 100 if the cap is omitted. A PARTIAL result is expected when the release has more remaining assets; repeat the same command with the same release, catalog, identity-key bytes/key version, journal and output directory to resume. Do not rotate the key or overwrite a frozen catalog to continue an existing run.

The first explicit execution builds ZIP central-directory indexes using HTTP Range, freezes the protected HMAC catalog, then retrieves one member at a time through the bounded leased cache and canonical AIME/DICOM reader. It does not download any full ZIP archive. The whole-archive published MD5 is not claimed as verified by selective member retrieval; extracted members are checked by local-header binding, size, ZIP CRC-32 and SHA-256.

## 5. What the result means

- PASS preflight means the small Metadata.csv and all thirteen one-byte Range probes passed at that moment. It does not validate any DICOM image.
- PARTIAL audit means completed per-image receipts are durable and the remaining assets can be resumed. It is not training eligibility.
- AUDITED or CLASS_COVERAGE_INCOMPLETE refers to source/software audit status only; it is not a pathology reference, model result or clinical validation.
- Source BI-RADS/density assertions remain unresolved as image-row ground truth. Patient linkage remains pending independent DICOM/AIME review.
- The FCM protocol remains DRAFT until a legitimate frozen/preregistered protocol and complete Experiment Bundle are approved. The remote BCQE runner must block before image I/O without them. The TEST partition remains sealed; malignancy remains blocked.

## 6. Failure handling

The command fails closed if an endpoint ignores Range, changes a supplied ETag between requests, changes the pinned object size, returns malformed Content-Range, returns an unexpected response-body length, or fails another transport validator. When no strong ETag is available, the report explicitly records the lower-assurance Zenodo-version/MD5-metadata/size mode; the published MD5 is not claimed as independently recomputed. It does not fall back to a full archive download. Review reason codes, correct the underlying network/release/governance issue, and rerun preflight. Do not delete the audit journal or catalog to silence a binding mismatch; a changed release/key requires a separately reviewed new audit run.
