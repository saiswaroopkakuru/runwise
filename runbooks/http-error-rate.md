---
id: http-error-rate
title: HTTP 5xx error rate above SLO
alerts: [HTTPErrorRateHigh, ErrorBudgetBurn]
keywords: [error, errors, 5xx, 500, budget, burn, availability]
---
## Impact
Users are getting server errors. Check the burn rate: a fast burn exhausts the monthly
error budget in hours and should be treated as an incident.

## Checks
- Find which routes fail: `sum by (route, code) (rate(http_requests_total{code=~"5.."}[5m]))`
- `kubectl -n $NAMESPACE logs -l app=$APP --since=10m | grep -iE "error|exception" | sort | uniq -c | sort -rn | head`
- Check whether errors started at a deploy: `kubectl -n $NAMESPACE rollout history deploy/$APP`
- Check downstream dependencies (database, cache, other services) for errors or saturation
- Check whether only some pods fail: `sum by (pod) (rate(http_requests_total{code=~"5.."}[5m]))`

## Mitigation
- Errors began with a deploy: roll back first, debug after
- One bad pod: cordon its node or delete the pod so the ReplicaSet replaces it
- Dependency down: enable the feature flag or degraded mode that sheds that dependency, if one exists
