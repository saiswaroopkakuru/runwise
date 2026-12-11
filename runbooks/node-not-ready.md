---
id: node-not-ready
title: Node not ready
alerts: [KubeNodeNotReady, KubeNodeUnreachable]
keywords: [node, notready, unreachable, kubelet]
---
## Checks
- `kubectl get nodes -o wide` and `kubectl describe node $NODE` for conditions (MemoryPressure, DiskPressure, NetworkUnavailable)
- Check the cloud console for the instance state (stopped, impaired, spot interruption)
- `kubectl get pods -A --field-selector spec.nodeName=$NODE` to see what is affected

## Mitigation
- `kubectl cordon $NODE` then `kubectl drain $NODE --ignore-daemonsets --delete-emptydir-data`
- In a managed node group, terminate the instance and let the autoscaling group replace it
