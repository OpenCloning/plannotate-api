"""Settings of the API, read from environment variables when it starts."""

import os
import shutil

from pydantic import BaseModel, Field


class Settings(BaseModel):
    # Longest sequence accepted, in bases
    MAX_SEQUENCE_LENGTH: int = Field(gt=0)
    # Cores that each annotation uses (`plannotate batch --cores`)
    PLANNOTATE_CORES: int = Field(gt=0)
    # Annotations run at the same time; the other requests wait for their turn
    PLANNOTATE_WORKERS: int = Field(gt=0)
    # Seconds an annotation may run before it is stopped, and the request fails
    PLANNOTATE_TIMEOUT: float = Field(gt=0)
    # The pLannotate command
    PLANNOTATE_EXECUTABLE: str


settings = Settings(
    MAX_SEQUENCE_LENGTH=int(os.environ.get('MAX_SEQUENCE_LENGTH', 20000)),
    PLANNOTATE_CORES=int(os.environ.get('PLANNOTATE_CORES', 1)),
    PLANNOTATE_WORKERS=int(os.environ.get('PLANNOTATE_WORKERS', 2)),
    PLANNOTATE_TIMEOUT=float(os.environ.get('PLANNOTATE_TIMEOUT', 300)),
    PLANNOTATE_EXECUTABLE=os.environ.get('PLANNOTATE_EXECUTABLE') or shutil.which('plannotate') or 'plannotate',
)
