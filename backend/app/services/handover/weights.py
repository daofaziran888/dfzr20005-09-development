"""重量值对象。

全流程统一用 Decimal 记账，避免浮点误差导致「分走 + 返工 + 待处置」对不回原桶；
对外（JSON、前端展示）再转成 float。所有重量单位均为千克。
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation

ZERO = Decimal("0")


class Weight:
    """不可变重量，内部以 Decimal 存储，比较与运算都走十进制。"""

    __slots__ = ("value",)

    def __init__(self, value: Decimal | int | float | str | "Weight") -> None:
        if isinstance(value, Weight):
            self.value: Decimal = value.value
            return
        try:
            decimal_value = Decimal(str(value))
        except (InvalidOperation, ValueError) as exc:  # pragma: no cover - 入参兜底
            raise ValueError(f"无效重量：{value!r}") from exc
        if decimal_value < ZERO:
            raise ValueError(f"重量不能为负：{value!r}")
        self.value = decimal_value

    # --- 运算：返回 Decimal，便于在服务里做守恒校验 ---
    def __add__(self, other: object) -> Decimal:
        return self.value + _dec(other)

    __radd__ = __add__

    def __sub__(self, other: object) -> Decimal:
        return self.value - _dec(other)

    def __eq__(self, other: object) -> bool:
        try:
            return self.value == _dec(other)
        except TypeError:
            return NotImplemented

    def __lt__(self, other: object) -> bool:
        return self.value < _dec(other)

    def __le__(self, other: object) -> bool:
        return self.value <= _dec(other)

    def __gt__(self, other: object) -> bool:
        return self.value > _dec(other)

    def __ge__(self, other: object) -> bool:
        return self.value >= _dec(other)

    def __hash__(self) -> int:
        return hash(self.value)

    def __repr__(self) -> str:
        return f"Weight({self.value})"


def _dec(other: object) -> Decimal:
    if isinstance(other, Weight):
        return other.value
    if isinstance(other, Decimal):
        return other
    return Decimal(str(other))


def to_weight(value: Decimal | int | float | str | Weight) -> Decimal:
    """把任意合法入参归一为非负 Decimal。"""
    return Weight(value).value


def weight_float(value: Decimal | Weight) -> float:
    """Decimal/Weight 转 float，供 JSON 序列化与前端展示。"""
    if isinstance(value, Weight):
        value = value.value
    return float(value)
