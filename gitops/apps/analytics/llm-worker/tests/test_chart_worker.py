"""The worker and the model endpoints it reaches (llm-light / llm-heavy), in production and locally."""

import shutil
import subprocess

import pytest
from chart import CHART, container, deployments, env, local, prod, render, values

pytestmark = pytest.mark.skipif(shutil.which("helm") is None, reason="helm not installed")

WORKER = ("Deployment", "llm-worker")


def test_production_reaches_the_shared_ollama_by_its_dns_name():
    docs, llm = prod(), values()["llm"]
    e = env(docs[WORKER])

    for tier in ("light", "heavy"):
        service = docs[("Service", f"llm-{tier}")]
        assert service["spec"]["type"] == "ExternalName"
        assert service["spec"]["externalName"] == "ollama.bayes-llm.svc.cluster.local"
        assert ("EndpointSlice", f"llm-{tier}") not in docs
        assert e[f"WORKER_LLM_{tier.upper()}_MODEL"] == llm[tier]["model"]


def test_service_mode_points_each_tier_at_its_host():
    docs = prod(set_=("llm.light.host=ollama.other.svc.cluster.local",))

    assert docs[("Service", "llm-light")]["spec"]["externalName"] == "ollama.other.svc.cluster.local"
    assert "selector" not in docs[("Service", "llm-light")]["spec"]


def test_production_can_turn_the_worker_off():
    docs = prod(set_=("worker.enabled=false",))

    assert WORKER not in docs
    assert not [k for k in docs if k[1].startswith("llm-light") or k[1].startswith("llm-heavy")]


def test_locally_the_worker_runs_the_run_command():
    worker = local()[WORKER]

    c = container(worker)
    assert c["command"] == ["python", "-m", "llm_worker", "run"]
    assert c["envFrom"] == [{"secretRef": {"name": "llm-worker-secrets"}}]
    assert c["resources"]["limits"]["memory"] == "1Gi"  # importing lotus alone takes ~0.6 GB
    assert worker["spec"]["template"]["spec"]["terminationGracePeriodSeconds"] >= 60  # finishes its batch


def test_the_worker_reaches_the_two_tiers_by_their_service_names():
    e = env(local()[WORKER])

    assert e["WORKER_LLM_LIGHT_BASE_URL"] == "http://llm-light.llm.svc.cluster.local:11434/v1"
    assert e["WORKER_LLM_HEAVY_BASE_URL"] == "http://llm-heavy.llm.svc.cluster.local:11434/v1"
    assert e["WORKER_TEMPLATES"] == ""


def test_locally_the_tiers_reach_ollama_on_the_host_by_name():
    # Argo CD does not apply EndpointSlices (excluded by default), so an Argo CD install needs ExternalName Services.
    docs = local()

    for tier in ("light", "heavy"):
        service = docs[("Service", f"llm-{tier}")]
        assert service["spec"]["type"] == "ExternalName"
        assert service["spec"]["externalName"] == "host.minikube.internal"
        assert ("EndpointSlice", f"llm-{tier}") not in docs


def test_external_endpoints_point_at_the_configured_address():
    docs = local(set_=("llm.mode=external", "llm.light.address=10.0.0.5", "llm.heavy.address=10.0.0.5"))

    for tier in ("light", "heavy"):
        service = docs[("Service", f"llm-{tier}")]
        assert "selector" not in service["spec"]
        slice_ = docs[("EndpointSlice", f"llm-{tier}")]
        assert slice_["metadata"]["labels"]["kubernetes.io/service-name"] == f"llm-{tier}"
        assert slice_["endpoints"][0]["addresses"] == ["10.0.0.5"]
        assert slice_["ports"][0]["port"] == 11434


def test_a_worker_pool_can_be_limited_to_some_templates():
    e = env(local(set_=("worker.templates=shift_review", "worker.replicas=2"))[WORKER])

    assert e["WORKER_TEMPLATES"] == "shift_review"
    assert local(set_=("worker.replicas=2",))[WORKER]["spec"]["replicas"] == 2


def test_in_cluster_mode_runs_one_ollama_per_tier_on_a_gpu_node():
    docs = local(set_=("llm.mode=in-cluster",))

    assert ("EndpointSlice", "llm-light") not in docs
    for tier in ("light", "heavy"):
        ollama = docs[("Deployment", f"ollama-{tier}")]
        assert container(ollama)["resources"]["limits"]["nvidia.com/gpu"] == 1
        service = docs[("Service", f"llm-{tier}")]
        assert service["spec"]["selector"]["app.kubernetes.io/component"] == f"ollama-{tier}"
    assert set(deployments(docs)) >= {"llm-worker", "ollama-light", "ollama-heavy"}


@pytest.mark.parametrize(
    "setting, message",
    [
        ("llm.mode=external,llm.light.address=gpu-vm.example", "IPv4"),
        ("llm.mode=cloud", "external, service or in-cluster"),
        ("llm.mode=service,llm.light.host=", "llm.light.host"),
    ],
)
def test_bad_model_settings_fail_to_render(setting, message):
    args = ["helm", "template", "llm-worker", str(CHART), "-f", str(CHART / "values.yaml")]
    args += ["-f", str(CHART / "values-local.yaml"), "--set", setting]
    result = subprocess.run(args, capture_output=True, text=True)

    assert result.returncode != 0 and message in result.stderr


def test_render_helper_keeps_the_namespace():
    assert render("values.yaml", "values-local.yaml", namespace="llm-test")[WORKER]["metadata"]["name"] == "llm-worker"
