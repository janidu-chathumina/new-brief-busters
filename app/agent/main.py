import logging
import os

from bedrock_agentcore.runtime import BedrockAgentCoreApp

from brief_auditor.casedb import get_db
from brief_auditor.pipeline import audit

logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO").upper())
logger = logging.getLogger(__name__)

try:
    get_db()
except Exception as exc:
    logger.warning("get_db() failed at import: %s: %s", type(exc).__name__, exc)

app = BedrockAgentCoreApp()


@app.entrypoint
def invoke(payload, context=None):
    return audit(payload if isinstance(payload, dict) else {})


if __name__ == "__main__":
    app.run()
