"""Errors that carry a message meant for the person who made the scan."""


class InspectionError(Exception):
    """The inspection cannot produce a trustworthy result.

    ``code`` is stable and machine readable; the message says what to do next.
    """

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
