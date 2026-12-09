"""Settings of the API, read from environment variables when it starts."""

import os

from pydantic import BaseModel, Field


class Settings(BaseModel):
    # Longest sequence accepted, in bases
    MAX_SEQUENCE_LENGTH: int = Field(gt=0)
    # Cores that each annotation uses
    PLANNOTATE_CORES: int = Field(gt=0)
    # Annotations run at the same time; the other requests wait for their turn
    PLANNOTATE_WORKERS: int = Field(gt=0)
    # Requests that may wait for their turn; when that many are waiting, others are refused (503)
    PLANNOTATE_MAX_WAITING: int = Field(ge=0)
    # Seconds an annotation may run before it is stopped, and the request fails
    PLANNOTATE_TIMEOUT: float = Field(gt=0)
    # Largest request accepted (413 otherwise), in MB. A 20 kb plasmid is well under 1 MB in any format.
    MAX_REQUEST_BODY_SIZE_MB: float = Field(gt=0)


settings = Settings(
    MAX_SEQUENCE_LENGTH=int(os.environ.get('MAX_SEQUENCE_LENGTH', 20000)),
    PLANNOTATE_CORES=int(os.environ.get('PLANNOTATE_CORES', 1)),
    PLANNOTATE_WORKERS=int(os.environ.get('PLANNOTATE_WORKERS', 2)),
    PLANNOTATE_MAX_WAITING=int(os.environ.get('PLANNOTATE_MAX_WAITING', 10)),
    PLANNOTATE_TIMEOUT=float(os.environ.get('PLANNOTATE_TIMEOUT', 300)),
    MAX_REQUEST_BODY_SIZE_MB=float(os.environ.get('MAX_REQUEST_BODY_SIZE_MB', 5)),
)
