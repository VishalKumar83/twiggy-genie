class AppError(Exception):
    """An expected failure with a stable code that REST and MCP clients can act on."""

    def __init__(self, code: str, message: str, status: int = 400, **details):
        super().__init__(message)
        self.code, self.message, self.status, self.details = code, message, status, details

    def to_dict(self) -> dict:
        return {"error": {"code": self.code, "message": self.message, **self.details}}
