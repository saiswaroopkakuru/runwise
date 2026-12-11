#!/usr/bin/env bash
# Send an example Alertmanager payload to a running Runwise and print the report.
#   scripts/send-alert.sh examples/alert-crashloop.json [http://localhost:8080]
set -euo pipefail

payload="${1:?usage: send-alert.sh <payload.json> [base-url]}"
base="${2:-http://localhost:8080}"
auth=()
if [[ -n "${RUNWISE_WEBHOOK_TOKEN:-}" ]]; then
  auth=(-H "Authorization: Bearer ${RUNWISE_WEBHOOK_TOKEN}")
fi

curl -fsS -X POST "${base}/webhook/alertmanager" \
  -H "Content-Type: application/json" "${auth[@]}" --data-binary "@${payload}"
echo
# Triage runs in the background; give it a moment, then show the newest report.
for _ in $(seq 1 30); do
  report="$(curl -fsS "${base}/api/reports?limit=1")"
  if [[ "${report}" != "[]" ]]; then
    if command -v jq >/dev/null; then echo "${report}" | jq '.[0] | {alert_name, summary, runbooks, provider, duration_ms}'; else echo "${report}"; fi
    exit 0
  fi
  sleep 1
done
echo "no report after 30s; check the service logs" >&2
exit 1
