---
id: pod-not-ready
title: Pod not ready
alerts: [KubePodNotReady, KubeDeploymentReplicasMismatch]
keywords: [ready, readiness, pending, replicas, mismatch, unavailable]
---
## Checks
- `kubectl -n $NAMESPACE get pods -l app=$APP` to see phase: Pending, Running but not ready, or ImagePullBackOff
- Pending: `kubectl -n $NAMESPACE describe pod $POD` and look for FailedScheduling (CPU, memory, taints, PVC binding)
- Running but not ready: check the readiness probe path and the app logs around probe failures
- ImagePullBackOff: verify the image tag exists and the pull secret is valid

## Mitigation
- Insufficient capacity: scale the node group or lower requests that are clearly oversized
- Bad image tag after a deploy: `kubectl -n $NAMESPACE rollout undo deploy/$APP`
