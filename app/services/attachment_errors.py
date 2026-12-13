class AttachmentError(Exception):
    """Base class for attachment-domain errors."""


class AttachmentNotFoundError(AttachmentError):
    """Raised when an attachment or its parent record is not visible."""


class AttachmentForbiddenError(AttachmentError):
    """Raised when the current user is not allowed to mutate an attachment."""


class AttachmentClosedError(AttachmentError):
    """Raised when a closed ticket blocks a public upload or deletion."""
