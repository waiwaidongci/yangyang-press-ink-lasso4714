from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query

from src.cache import write_allowed
from src.enums import Role
from src.errors import Problem
from src.principal import current_user, require
from src.schemas.ink import (
    BucketInput, BucketItem, OrderDetail, OrderInput, PickupInput, PickupItem, ReceiptInput,
)
from src.services import ink


router = APIRouter(prefix="/ink-buckets", tags=["Shared return ink"])


@router.post("", response_model=BucketItem, status_code=201)
def create_bucket(data: BucketInput, user=Depends(require(Role.ANALYST))):
    if not write_allowed(f"ink-bucket:{user['id']}", 12):
        raise Problem(429, "ink_limited", "Bucket quota reached.")
    return ink.create_bucket(data, user["id"])


@router.get("", response_model=list[BucketItem])
def list_buckets(
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    offset: Annotated[int, Query(ge=0)] = 0,
    _user=Depends(current_user),
):
    return ink.list_buckets(limit, offset)


@router.post("/orders", response_model=OrderDetail, status_code=201)
def create_order(data: OrderInput, user=Depends(require(Role.ANALYST))):
    if not write_allowed(f"ink-order:{user['id']}", 30):
        raise Problem(429, "ink_limited", "Order quota reached.")
    return ink.create_order(data, user["id"])


@router.get("/orders/{order_id}", response_model=OrderDetail)
def read_order(order_id: UUID, _user=Depends(current_user)):
    return ink.order(order_id)


@router.get("/{bucket_id}/plan")
def read_plan(bucket_id: UUID, _user=Depends(current_user)):
    """Which orders the bucket can currently form, and what stays unfulfilled."""
    return ink.plan(bucket_id)


@router.post("/{bucket_id}/pickups", response_model=PickupItem, status_code=201)
def claim_pickup(bucket_id: UUID, data: PickupInput, user=Depends(require(Role.ANALYST))):
    if not write_allowed(f"ink-pickup:{user['id']}", 60):
        raise Problem(429, "ink_limited", "Pickup quota reached.")
    return ink.claim_pickup(bucket_id, data, user["id"])


@router.post("/{bucket_id}/receipts")
def receive(
    bucket_id: UUID,
    data: ReceiptInput,
    key: Annotated[str | None, Header(alias="Idempotency-Key", min_length=1, max_length=96)] = None,
    user=Depends(require(Role.ANALYST)),
):
    if not write_allowed(f"ink-receipt:{user['id']}", 120):
        raise Problem(429, "ink_limited", "Receipt quota reached.")
    return ink.receive(bucket_id, data, key, user["id"])


@router.get("/{bucket_id}/handoff")
def read_handoff(bucket_id: UUID, _user=Depends(current_user)):
    """Shift handoff: actual weighed amounts and predicted densities."""
    return ink.handoff(bucket_id)
