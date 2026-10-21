#!/usr/bin/env bash
# Ask the TradingCenter API whether this capability-repair workflow run may
# act for its job (docs/capability-center.md, "One run per dispatch").
#
#   capability_repair_authorize_run.sh start|publish
#
# Runs from the trusted checkout of the approved commit in the
# capability-repair-agent workflow, in a job with `id-token: write`. It
# presents the run's GitHub OIDC token (the API reads the run id and
# attempt from the verified token) and the SHA-256 of the signed manifest.
# Fails closed: no API URL, no OIDC token, an HTTP error or any answer but
# {"authorized": true} stops the job. The token is masked and never printed.
set -euo pipefail

phase="${1:-}"
[[ "$phase" == start || "$phase" == publish ]] || { echo "::error::phase must be start or publish"; exit 1; }
[[ "${API_URL:-}" =~ ^https://[A-Za-z0-9.-]+(:[0-9]{1,5})?$ ]] || {
  echo "::error::CAPABILITY_REPAIR_API_URL (repository variable, https origin) is not set"; exit 1; }
[[ "${JOB_ID:-}" =~ ^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$ ]] || {
  echo "::error::invalid job id"; exit 1; }
[[ "${MANIFEST_SHA256:-}" =~ ^[0-9a-f]{64}$ ]] || { echo "::error::manifest hash missing"; exit 1; }
[[ -n "${ACTIONS_ID_TOKEN_REQUEST_URL:-}" && -n "${ACTIONS_ID_TOKEN_REQUEST_TOKEN:-}" ]] || {
  echo "::error::no GitHub OIDC token (the job needs id-token: write)"; exit 1; }
audience="${AUDIENCE:-tradingcenter-capability-repair}"
[[ "$audience" =~ ^[A-Za-z0-9._:-]{1,100}$ ]] || { echo "::error::invalid audience"; exit 1; }

token=$(curl -fsS --max-time 20 \
  -H "Authorization: bearer ${ACTIONS_ID_TOKEN_REQUEST_TOKEN}" \
  "${ACTIONS_ID_TOKEN_REQUEST_URL}&audience=${audience}" \
  | python3 -I -c 'import json,sys; print(json.load(sys.stdin)["value"])')
[[ -n "$token" ]] || { echo "::error::empty OIDC token"; exit 1; }
echo "::add-mask::${token}"

body=$(python3 -I -c 'import json,os,sys; print(json.dumps({"job_id": os.environ["JOB_ID"], "manifest_sha256": os.environ["MANIFEST_SHA256"], "phase": sys.argv[1]}))' "$phase")
answer="${RUNNER_TEMP:-/tmp}/authorize-${phase}.json"
code=$(curl -sS --max-time 30 -o "$answer" -w '%{http_code}' -X POST \
  -H "Authorization: Bearer ${token}" -H "Content-Type: application/json" \
  --data "$body" "${API_URL}/v1/capability-repair/authorize-run" || echo 000)
python3 -I - "$answer" "$code" "$phase" <<'PY'
import json, sys
path, code, phase = sys.argv[1], sys.argv[2], sys.argv[3]
try:
    data = json.load(open(path))
except Exception:
    data = {}
if code == "200" and data.get("authorized") is True:
    print(f"RUN_AUTHORIZED phase={phase} reason={data.get('reason')} run={data.get('run_id')}/{data.get('run_attempt')}")
    sys.exit(0)
print(f"::error::run not authorized (phase={phase}, HTTP {code}): {data.get('detail') or 'no answer'}")
sys.exit(1)
PY
