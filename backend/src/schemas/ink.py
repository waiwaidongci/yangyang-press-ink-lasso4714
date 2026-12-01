from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


from src.enums import PickupState


class TrialMeasurement(BaseModel):
    """Process readings taken on a trial drawdown of one grade."""
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False, strict=True)
    viscosity_s: float = Field(ge=10, le=150)
    humidity_pct: float = Field(ge=0, le=100)
    ink_temp_c: float = Field(ge=5, le=65)
    press_speed: float = Field(ge=0, le=20000)
    return_flow_ml: float = Field(ge=0, le=2000)
    mix_minutes: float = Field(ge=0, le=90)


class GradeInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    label: str = Field(min_length=1, max_length=40, pattern=r"^[A-Za-z0-9._-]+$")
    amount_ml: float = Field(gt=0, le=1_000_000)
    measurements: TrialMeasurement


class BucketInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=3, max_length=120, pattern=r"^[^/\\]+$")
    capacity_ml: float = Field(gt=0, le=1_000_000)


class OrderInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    bucket_id: UUID
    run_id: UUID
    name: str = Field(min_length=1, max_length=120)
    target_density: float = Field(ge=0, le=5)
    tolerance: float = Field(0.02, gt=0, le=2)
    grades: list[GradeInput] = Field(min_length=1, max_length=12)


class PickupInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    order_id: UUID
    grade: str = Field(min_length=1, max_length=40)
    amount_ml: float | None = Field(None, gt=0, le=1_000_000)


class ReceiptInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    pickup_id: UUID
    actual_ml: float = Field(ge=0, le=1_000_000)
    measurements: TrialMeasurement


class BucketItem(BaseModel):
    id: UUID
    name: str
    capacity_ml: float
    created_at: datetime


class OrderItem(BaseModel):
    id: UUID
    bucket_id: UUID
    run_id: UUID
    name: str
    target_density: float
    tolerance: float
    fulfilled_at: datetime | None
    fulfilled_pickup_id: UUID | None
    created_at: datetime


class PickupItem(BaseModel):
    id: UUID
    bucket_id: UUID
    order_id: UUID
    grade_id: UUID
    reserved_ml: float
    actual_ml: float
    status: PickupState
    created_at: datetime
    received_at: datetime | None


class ReceiptItem(BaseModel):
    id: UUID
    pickup_id: UUID
    receipt_key: str
    actual_ml: float
    measurements: dict[str, Any]
    predicted_density: float
    created_at: datetime


class OrderDetail(OrderItem):
    grades: list[dict[str, Any]]
