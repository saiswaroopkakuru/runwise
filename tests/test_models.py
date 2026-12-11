from runwise.models import AlertmanagerWebhook, AlertStatus
from tests.conftest import load_example, make_alert


def test_parses_real_alertmanager_payload() -> None:
    hook = AlertmanagerWebhook.model_validate(load_example("alert-crashloop.json"))
    assert hook.status is AlertStatus.FIRING
    alert = hook.alerts[0]
    assert alert.name == "KubePodCrashLooping"
    assert alert.severity == "critical"
    assert alert.namespace == "shop"
    assert alert.pod == "checkout-7d9f8b6c5-x2k4q"


def test_unknown_fields_are_ignored() -> None:
    payload = load_example("alert-oomkilled.json")
    payload["somethingNew"] = {"x": 1}
    payload["alerts"][0]["extra"] = True
    assert AlertmanagerWebhook.model_validate(payload).alerts[0].name == "ContainerOOMKilled"


def test_fingerprint_falls_back_to_label_hash_and_is_order_independent() -> None:
    a = make_alert(alertname="X", namespace="ns", pod="p")
    b = make_alert(pod="p", namespace="ns", alertname="X")
    assert a.stable_fingerprint() == b.stable_fingerprint()
    assert len(a.stable_fingerprint()) == 16
    assert make_alert(alertname="Y").stable_fingerprint() != a.stable_fingerprint()


def test_workload_prefers_kube_state_metrics_labels() -> None:
    assert make_alert(deployment="api", app="other").workload == "api"
    assert make_alert(service="web").workload == "web"
    assert make_alert().workload is None
