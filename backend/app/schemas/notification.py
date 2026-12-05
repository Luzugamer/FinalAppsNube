from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from typing import Annotated
from datetime import datetime

class NotificationSendRequest(BaseModel):
    servicio_id: int = Field(gt=0)
    mensaje: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]

class NotificationResponse(BaseModel):
    id: int
    cliente_id: int
    servicio_id: int
    tipo: str
    mensaje: str
    estado: str
    fecha: datetime
    model_config = ConfigDict(from_attributes=True)
