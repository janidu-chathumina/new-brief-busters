"""Recall recent user messages from other AgentCore Memory sessions."""
import logging
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from html import escape

from bedrock_agentcore.memory.integrations.strands.bedrock_converter import AgentCoreMemoryConverter
from botocore.exceptions import BotoCoreError, ClientError

from brief_auditor import config
from brief_auditor.textnorm import words

log = logging.getLogger(__name__)

_STOPWORDS = {
    "about", "and", "are", "can", "could", "did", "does", "for", "from", "had",
    "has", "have", "hello", "hey", "how", "our", "please", "should", "tell",
    "thanks", "that", "the", "their", "them", "there", "they", "this", "was", "were", "what", "when",
    "where", "which", "will", "with", "would", "you", "your",
}


def _topic_words(text: str) -> set[str]:
    return {word for word in words(text) if len(word) >= 3} - _STOPWORDS


def _user_text(part: dict) -> str:
    conversation = part.get("conversational")
    if conversation and conversation.get("role") != "USER":
        return ""
    try:
        messages = AgentCoreMemoryConverter.events_to_messages([{"payload": [part]}])
    except (AttributeError, KeyError, TypeError, ValueError):
        # The earlier Memory writer stored plain text instead of a serialized Strands message.
        return conversation.get("content", {}).get("text", "") if conversation else ""
    return " ".join(
        block["text"]
        for item in messages
        if (message := item.to_message()).get("role") == "user"
        for block in message.get("content", [])
        if "text" in block
    )


def recent_user_notes(client, memory_id: str, actor_id: str, session_id: str, query: str) -> list[str]:
    """Rank short user messages by term overlap and recency."""
    topics = _topic_words(query)
    try:
        response = client.list_sessions(
            memoryId=memory_id, actorId=actor_id, maxResults=config.MEMORY_SESSION_LIST_LIMIT,
        )
    except (BotoCoreError, ClientError) as error:
        log.warning("AgentCore Memory could not list recent sessions (%s)", type(error).__name__)
        return []

    previous = [session for session in response.get("sessionSummaries", []) if session["sessionId"] != session_id]
    previous.sort(key=lambda session: str(session.get("createdAt") or ""), reverse=True)
    sessions = previous[:config.MEMORY_RECENT_SESSIONS]
    if not sessions:
        return []

    matches: list[tuple[int, str, str]] = []
    with ThreadPoolExecutor(max_workers=len(sessions)) as executor:
        reads = [
            executor.submit(
                copy_context().run, client.list_events,
                memoryId=memory_id, actorId=actor_id, sessionId=session["sessionId"],
                includePayloads=True, maxResults=config.MEMORY_EVENTS_PER_SESSION,
            )
            for session in sessions
        ]
        for read in reads:
            try:
                events = read.result().get("events", [])
            except (BotoCoreError, ClientError) as error:
                log.warning("AgentCore Memory could not read recent events (%s)", type(error).__name__)
                continue
            for event in events:
                for part in event.get("payload", []):
                    text = " ".join(_user_text(part).split())[:config.MEMORY_RECENT_NOTE_CHARS]
                    if text:
                        score = len(topics & _topic_words(text))
                        matches.append((score, str(event.get("eventTimestamp", "")), text))

    matches.sort(reverse=True)
    unique = dict.fromkeys(text for _, _, text in matches)
    return [escape(text, quote=False) for text in list(unique)[:config.MEMORY_RECENT_NOTES]]
