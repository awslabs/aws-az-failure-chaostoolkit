import logging
import re

__all__ = ["logger"]


def _version_tuple(package: str):
    try:
        from importlib.metadata import version
    except ImportError:  # Python < 3.8
        from importlib_metadata import version

    return tuple(int(n) for n in re.findall(r"\d+", version(package))[:2])


def get_logger() -> logging.Logger:
    """
    Return the logger used by the Chaos Toolkit runtime so that messages from
    this extension end up in the same handlers (console, chaostoolkit.log).

    Chaos Toolkit 1.19+ (and chaostoolkit-lib 1.42+) dropped logzero in favour
    of the standard "chaostoolkit" logger. Older versions still use logzero.
    """
    logger_name = "logzero_default"

    try:
        try:
            if _version_tuple("chaostoolkit") >= (1, 19):
                logger_name = "chaostoolkit"
        except Exception:
            # Chaos Toolkit CLI not installed, fall back to the library version
            if _version_tuple("chaostoolkit-lib") >= (1, 42):
                logger_name = "chaostoolkit"
    except Exception:
        pass

    return logging.getLogger(logger_name)


logger = get_logger()
