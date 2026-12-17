"""Chart: the chat and scheduler processes (the submitting side)."""

import pytest
from chart import container, deployments, env, local, prod


@pytest.mark.parametrize("render", [prod, local])
def test_chat_and_scheduler_are_on_by_default(render):
    found = deployments(render())

    assert {"llm-worker-chat", "llm-worker-scheduler"} <= set(found)
    assert container(found["llm-worker-chat"])["command"] == ["python", "-m", "llm_worker", "web"]
    assert container(found["llm-worker-scheduler"])["command"] == ["python", "-m", "llm_worker", "scheduler"]


def test_both_can_be_switched_off():
    found = prod(set_=("chat.enabled=false", "scheduler.enabled=false"))

    assert not {"llm-worker-chat", "llm-worker-scheduler"} & set(deployments(found))
    assert ("Service", "chat") not in found and ("Service", "scheduler") not in found


def test_scheduler_is_one_replica_recreated():
    scheduler = deployments(prod(set_=("chat.replicas=3",)))["llm-worker-scheduler"]

    assert scheduler["spec"]["replicas"] == 1 and scheduler["spec"]["strategy"]["type"] == "Recreate"


def test_both_listen_on_all_interfaces():
    found = deployments(prod())

    assert env(found["llm-worker-chat"])["WORKER_WEB_HOST"] == "0.0.0.0"
    assert env(found["llm-worker-scheduler"])["WORKER_SCHEDULER_HOST"] == "0.0.0.0"


def test_services_point_at_the_named_port():
    found = prod()

    assert found[("Service", "chat")]["spec"]["ports"][0]["port"] == 8000
    assert found[("Service", "scheduler")]["spec"]["ports"][0]["port"] == 8001
    assert found[("Service", "chat")]["spec"]["ports"][0]["targetPort"] == "http"


@pytest.mark.parametrize("render", [prod, local])
def test_secrets_come_from_the_existing_secret(render):
    for name in ("llm-worker-chat", "llm-worker-scheduler"):
        c = container(deployments(render())[name])
        assert c["envFrom"] == [{"secretRef": {"name": "llm-worker-secrets"}}]
        e = env(deployments(render())[name])
        assert not any(k.endswith(("PASSWORD", "TOKEN", "API_KEY")) for k in e)
        assert "$(WORKER_DB_PASSWORD)" in e["WORKER_DSN"]  # only a reference to the Secret
