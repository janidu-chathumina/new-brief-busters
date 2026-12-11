import os
import re

from bedrock_agentcore.memory.integrations.strands.config import AgentCoreMemoryConfig, RetrievalConfig
from bedrock_agentcore.memory.integrations.strands.session_manager import AgentCoreMemorySessionManager

from brief_auditor import config


def get_actor_id(payload: dict) -> str:
    """Keep an actor's identity stable across chat sessions."""
    for key in ("actor_id", "actorId", "user_id", "userId"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return re.sub(r"[^A-Za-z0-9_-]", "_", value.strip())[:100]
    return config.DEFAULT_ACTOR_ID


def get_memory_session_manager(session_id: str, actor_id: str) -> AgentCoreMemorySessionManager | None:
    """Give Strands the runtime Memory resource and the actor's semantic namespace."""
    memory_id = os.environ.get("MEMORY_AGENTMEMORY_ID") or next(
        (value for key, value in os.environ.items()
         if key.startswith("MEMORY_") and key.endswith("_ID") and value),
        os.environ.get("MEMORY_ID", ""),
    )
    if not memory_id:
        return None
    return AgentCoreMemorySessionManager(
        AgentCoreMemoryConfig(
            memory_id=memory_id,
            session_id=session_id,
            actor_id=actor_id,
            retrieval_config={
                "/users/{actorId}/facts": RetrievalConfig(top_k=config.MEMORY_RECORDS_TOP_K),
            },
            filter_restored_tool_context=True,
            async_mode=True,
        ),
        region_name=config.AWS_REGION,
    )
