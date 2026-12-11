---
id: http-latency
title: Request latency above SLO
alerts: [HTTPLatencyHigh]
keywords: [latency, slow, p99, p95, duration, timeout]
---
## Checks
- p99 by route: `histogram_quantile(0.99, sum by (le, route) (rate(http_request_duration_seconds_bucket[5m])))`
- CPU throttling: `rate(container_cpu_cfs_throttled_periods_total[5m]) / rate(container_cpu_cfs_periods_total[5m])`
- Check pod count against HPA limits: `kubectl -n $NAMESPACE get hpa`
- Check downstream latency (database query time, external APIs) on the service dashboard

## Mitigation
- CPU throttled: raise the CPU limit or remove it and rely on requests
- HPA at max replicas: raise `maxReplicas` if the cluster has room
- A slow dependency: lower client timeouts so requests fail fast instead of piling up
