import os

import pytest

from core.factory import build_agent
from core.policies import AgentSpec, CodeActPolicy


@pytest.mark.skipif(
    os.getenv("RUN_DAYTONA_CONFORMANCE") != "1",
    reason="Live test requires opt-in and Daytona/OpenRouter credentials",
)
def test_conformance_daytona_enabled():
    spec = AgentSpec(codeact=CodeActPolicy(enabled=True))
    agent = build_agent(spec)
    agent.run("Write python code to print 2+2 and execute it using the Daytona tool.")
