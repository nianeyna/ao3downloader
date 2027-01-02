"""Messages for the person running the script go here.

Code outside of the user interface should send its messages to this logger instead of
calling print(), so that the interface decides where (and whether) they are shown.

Not to be confused with the logfile (see FileOps.write_log), which is a record of what
the script did rather than a running commentary.
"""

import logging

logger = logging.getLogger('ao3downloader.console')
logger.setLevel(logging.INFO)


class PrintHandler(logging.Handler):
    """Shows each message with print(), exactly as it was written."""

    def emit(self, record: logging.LogRecord) -> None:
        try:
            print(self.format(record))
        except Exception:
            self.handleError(record)


def show_in_terminal() -> None:
    """Print every message to the terminal. Calling this more than once has no extra effect."""

    if not any(isinstance(handler, PrintHandler) for handler in logger.handlers):
        logger.addHandler(PrintHandler())
