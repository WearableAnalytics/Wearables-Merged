"""Chart: the chat and scheduler APIs trust the user name in a request, so only the BFF may reach them."""

import pytest
from chart import local, prod

POLICIES = [("NetworkPolicy", "llm-worker-chat"), ("NetworkPolicy", "llm-worker-scheduler")]


@pytest.mark.parametrize("render", [prod, local])
def test_only_the_bff_reaches_chat_and_scheduler(render):
    docs = render()

    for key, component, port in zip(POLICIES, ["chat", "scheduler"], [8000, 8001], strict=True):
        spec = docs[key]["spec"]
        assert spec["podSelector"]["matchLabels"]["app.kubernetes.io/component"] == component
        assert spec["policyTypes"] == ["Ingress"]
        [rule] = spec["ingress"]
        assert rule["ports"] == [{"protocol": "TCP", "port": port}]
        assert rule["from"] == [
            {
                "namespaceSelector": {"matchLabels": {"kubernetes.io/metadata.name": "wearables-bff"}},
                "podSelector": {"matchLabels": {"app": "wearables-bff"}},
            }
        ]


def test_the_policies_can_be_switched_off():
    docs = prod(set_=("networkPolicy.enabled=false",))

    assert not set(POLICIES) & set(docs)


def test_a_switched_off_component_has_no_policy():
    docs = prod(set_=("chat.enabled=false",))

    assert POLICIES[0] not in docs and POLICIES[1] in docs
