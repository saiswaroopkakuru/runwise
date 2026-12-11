---
id: container-oomkilled
title: Container killed for exceeding its memory limit
alerts: [ContainerOOMKilled, KubeContainerOOMKilled]
keywords: [oom, oomkilled, memory, killed, limit]
---
## Impact
The container was killed by the kernel for exceeding its memory limit and restarted.
In-flight requests on that replica failed.

## Checks
- `kubectl -n $NAMESPACE describe pod $POD | grep -A5 "Last State"` to confirm OOMKilled
- `kubectl -n $NAMESPACE top pod -l app=$APP --containers` for current usage against limits
- In Grafana, plot `container_memory_working_set_bytes` for the pod over 24h: steady growth means a leak, a spike means a load or payload problem
- Compare the memory limit with the last known-good revision: `kubectl -n $NAMESPACE rollout history deploy/$APP --revision=N`

## Mitigation
- Short term: raise the memory limit (and request) by 25-50% and roll out; this buys time, it is not a fix
- If usage grows steadily, capture a heap profile before the next kill and open a bug with the owning team
- For JVM or Node services, check that heap settings respect the container limit
