import logging

from robo.core.settings import settings

logger = logging.getLogger("robo")
logger.setLevel(settings.LOG_LEVEL)


def log_info(message: str) -> None:
    logger.info(message)


def log_warning(message: str) -> None:
    logger.warning(message)


def log_error(message: str) -> None:
    """Registra o erro com o traceback da exceção corrente, se houver."""
    logger.error(message, exc_info=True)
