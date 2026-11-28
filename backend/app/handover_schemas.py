"""停机交接专用接口契约（独立于通用资源路由的 EntryPayload）。"""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class BucketIn(BaseModel):
    bucket_code: str
    original_weight: float
    filtered_weight: float = 0.0
    note: str | None = None


class HandoverIn(BaseModel):
    batch_no: str
    reason: str | None = None
    operator: str | None = None
    idem_key: str | None = None
    buckets: list[BucketIn]


class IdemIn(BaseModel):
    idem_key: str | None = None


class SupplementIn(BaseModel):
    bucket_code: str
    amount: float
    idem_key: str | None = None


class BackupFailIn(BaseModel):
    reason: str


class PickIn(BaseModel):
    amount: float
    idem_key: str


class HandoverResult(BaseModel):
    ok: bool = True
    message: str = ""
    data: dict[str, Any] = Field(default_factory=dict)
