import logging
import sys
from app.config import settings


class SecretRedactionFilter(logging.Filter):
    """Automatically scrubs configured secrets from every log message."""

    def filter(self, record: logging.LogRecord) -> bool:
        msg = record.getMessage()
        secrets = [settings.github_token, settings.groq_api_key, settings.webhook_secret]
        redacted = msg
        for secret in secrets:
            if secret and len(secret) >= 6:
                redacted = redacted.replace(secret, "***")
        if redacted != msg:
            record.msg = redacted
            record.args = ()
        return True


def setup_logger(name: str = "release-agent") -> logging.Logger:
    log = logging.getLogger(name)
    log.setLevel(logging.INFO)

    if not log.handlers:
        handler = logging.StreamHandler(sys.stdout)
        handler.setLevel(logging.INFO)
        handler.setFormatter(
            logging.Formatter("%(asctime)s - %(name)s - %(levelname)s - %(message)s")
        )
        handler.addFilter(SecretRedactionFilter())
        log.addHandler(handler)

    return log


logger = setup_logger()
