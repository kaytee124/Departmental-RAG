"""Domain exceptions for auth and RBAC."""


class UnknownDepartmentError(Exception):
    """Raised when a request targets a department that is not registered."""

    def __init__(self, department: str) -> None:
        self.department = department
        super().__init__(f"Unknown department: {department}")


class InvalidCredentialsError(Exception):
    """Raised on failed login without revealing whether the email exists."""


class InactiveUserError(Exception):
    """Raised when an inactive user attempts authentication or access."""
