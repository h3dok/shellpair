"""Skills: `backend/memory/skills/*.md` as deferred capabilities."""

import pytest
from django.test import AsyncClient
from pydantic_ai.messages import ToolReturnPart
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel

from apps.agent import skills
from apps.agent.agent import agent

from .conftest import make_user
from .test_agent import make_session, post_chat, submit

pytestmark = pytest.mark.django_db(transaction=True)


def test_every_file_is_a_deferred_capability_with_a_short_description():
    found = skills.capabilities()
    assert {"skill_junos-basics", "skill_dell-os10"} <= {c.id for c in found}
    for capability in found:
        assert capability.defer_loading is True
        assert 0 < len(capability.description) < 200  # it is in every prompt
        assert not capability.description.startswith("description")


async def test_the_text_reaches_the_model_only_after_it_loads_the_skill():
    user = await make_user("skills-user")
    await make_session(user, session_id="sk1")
    seen = []

    async def reply(messages, info: AgentInfo):
        seen.append(f"{info.instructions}\n{messages}")
        parts = [p for m in messages for p in getattr(m, "parts", [])]
        if any(isinstance(p, ToolReturnPart) for p in parts):
            yield "loaded"
        else:
            yield {
                0: DeltaToolCall(
                    name="load_capability",
                    json_args='{"id": "skill_junos-basics"}',
                    tool_call_id="l1",
                )
            }

    client = AsyncClient()
    await client.aforce_login(user)
    with agent.override(model=FunctionModel(stream_function=reply)):
        await post_chat(client, submit("sk1", "configure the switch"))
    before, after = seen
    marker = "Change procedure (MANDATORY)"
    assert "skill_junos-basics: Any task on a Juniper device" in before  # the catalog line
    assert marker not in before
    assert marker in after and "agent/skills/junos-basics.md" in after
