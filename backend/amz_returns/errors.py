"""Only bounded, credential-free messages cross the task/API boundary."""
class TaskError(RuntimeError):
    def __init__(self, code, message, *, retry_seconds=None):
        super().__init__(message)
        self.code = code
        self.retry_seconds = retry_seconds

class LostLease(RuntimeError):
    pass
