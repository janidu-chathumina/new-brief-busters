import os
import re

from bedrock_agentcore.memory.integrations.strands.config import AgentCoreMemoryConfig, RetrievalConfig
from bedrock_agentcore.memory.integrations.strands.session_manager import AgentCoreMemorySessionManager
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from strands import Agent
from strands.hooks import MessageAddedEvent
from strands.types.exceptions import SessionException

from brief_auditor import config

from .recent_events import recent_user_notes


class _ChatMemorySessionManager(AgentCoreMemorySessionManager):
    def sync_agent(self, agent: Agent, **kwargs) -> None:
        """Report state-write failures through the SDK's session error type."""
        try:
            super().sync_agent(agent, **kwargs)
        except (BotoCoreError, ClientError) as error:
            raise SessionException("AgentCore Memory could not save the session state") from error

    def retrieve_customer_context(self, event: MessageAddedEvent) -> None:
        """Let SDK retrieval run first, then check recent events if it found no notes."""
        content = event.message.get("content", [])
        original_length = len(content)
        super().retrieve_customer_context(event)
        if not config.MEMORY_RECENT_EVENTS_FALLBACK or len(content) != original_length:
            return
        if event.message.get("role") != "user" or not content or not (query := content[0].get("text")):
            return

        notes = recent_user_notes(
            self.memory_client.gmdp_client, self.config.memory_id,
            self.config.actor_id, self.config.session_id, query,
        )
        if notes:
            tag = self.config.context_tag
            context = "\n".join(f"User said: {note}" for note in notes)
            content.insert(0, {"text": f"<{tag}>{context}</{tag}>"})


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
    return _ChatMemorySessionManager(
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
        boto_client_config=Config(
            connect_timeout=config.MEMORY_CONNECT_TIMEOUT,
            read_timeout=config.MEMORY_READ_TIMEOUT,
            retries={"mode": "standard", "total_max_attempts": config.MEMORY_MAX_ATTEMPTS},
        ),
    )
