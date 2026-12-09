from pydantic import BaseModel


class TraceStep(BaseModel):
    event: str
    elapsed_ms: float
    statement: str | None = None
