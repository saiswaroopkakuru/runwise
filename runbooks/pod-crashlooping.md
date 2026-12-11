---
id: pod-crashlooping
title: Pod is crash looping
alerts: [KubePodCrashLooping]
keywords: [crash, crashloop, backoff, restart, restarting, looping]
---
## Impact
Replicas of the workload keep restarting. If every replica is affected the service is down;
if only some are, capacity is reduced and requests may fail intermittently.

## Checks
- `kubectl -n $NAMESPACE get pods -l app=$APP -o wide` to see how many replicas are affected
- `kubectl -n $NAMESPACE logs $POD --previous --tail=100` for the crash reason of the last run
- `kubectl -n $NAMESPACE describe pod $POD` and read Last State, Exit Code and Events
- `kubectl -n $NAMESPACE rollout history deploy/$APP` to see if a deploy just happened
- Check whether a dependency (database, config, secret) changed at the same time

## Common causes
- Exit code 1 or a stack trace: application error on start, often bad config or a missing env var
- Exit code 137: killed for memory (see the OOMKilled runbook) or by a failing liveness probe
- Exit code 143: SIGTERM, usually a liveness probe that is too aggressive
- Missing ConfigMap or Secret keys after a config change

## Mitigation
- If a rollout started the crashes: `kubectl -n $NAMESPACE rollout undo deploy/$APP`
  (undo again to return to the new revision once fixed)
- If a liveness probe kills a slow starter: raise `initialDelaySeconds` or add a `startupProbe`
- Do not delete pods in a loop; it hides the evidence and does not fix the cause
