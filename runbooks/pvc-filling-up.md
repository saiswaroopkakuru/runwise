---
id: pvc-filling-up
title: Persistent volume filling up
alerts: [KubePersistentVolumeFillingUp]
keywords: [disk, volume, pvc, space, filling, storage]
---
## Checks
- `kubectl -n $NAMESPACE get pvc` and find the claim from the alert labels
- Growth rate: `predict_linear(kubelet_volume_stats_available_bytes[6h], 24*3600)`
- `kubectl -n $NAMESPACE exec $POD -- du -sh /data/* | sort -h | tail` to find what grew

## Mitigation
- If the StorageClass allows expansion: increase `spec.resources.requests.storage` on the PVC
- Clean up old logs, WAL segments or temp files only if the owning team confirms they are safe to delete
