class ContractError(ValueError):
    def __init__(self, message, *, code="INVALID_REQUEST", **details):
        super().__init__(message)
        self.code, self.details = code, details


class ModelError(RuntimeError):
    pass


class DatabaseError(RuntimeError):
    def __init__(self, message, **details):
        super().__init__(message)
        self.details = details
