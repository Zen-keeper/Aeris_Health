"""Task B - Fulfilment Split Optimiser。

求解顺序：
1. 按库存降序确定最少仓库数 K；
2. 用后缀 DP 求恰好使用 K 个仓库、恰好分配 Q 件的最低费用；
3. 保存各后缀 DP 层，从 warehouse_id 最小的仓库开始回溯字典序最优解。

DP 转移通过单调队列优化，避免枚举每个状态的分配量。费用使用 array('q')
保存：题目约束下最大费用远小于有符号 64 位整数上限。
"""

from __future__ import annotations

from array import array
from collections import deque
from dataclasses import dataclass
from typing import Sequence

MAX_WAREHOUSES = 30
MAX_QUANTITY = 2_000
MAX_STOCK = 2_000
MAX_COST = 10**6
INF = (1 << 63) - 1


class ProblemValidationError(ValueError):
    """输入问题不符合题目约束。"""


@dataclass(frozen=True)
class Warehouse:
    warehouse_id: str
    stock: int
    fixed_cost: int
    unit_cost: int


@dataclass(frozen=True)
class Allocation:
    warehouse_id: str
    quantity: int


@dataclass(frozen=True)
class FulfilmentResult:
    warehouse_count: int
    total_cost: int
    allocations: tuple[Allocation, ...]


def _is_ascii_token(value: str) -> bool:
    return isinstance(value, str) and bool(value) and all(33 <= ord(c) <= 126 for c in value)


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _validate_problem(warehouses: Sequence[Warehouse], quantity: int) -> None:
    if not _is_int(quantity) or not 1 <= quantity <= MAX_QUANTITY:
        raise ProblemValidationError(f"Q 必须在 1 到 {MAX_QUANTITY} 之间")
    if not 1 <= len(warehouses) <= MAX_WAREHOUSES:
        raise ProblemValidationError(f"W 必须在 1 到 {MAX_WAREHOUSES} 之间")

    seen_ids: set[str] = set()
    for warehouse in warehouses:
        if not isinstance(warehouse, Warehouse):
            raise ProblemValidationError("仓库数据必须使用 Warehouse")
        if not _is_ascii_token(warehouse.warehouse_id):
            raise ProblemValidationError("warehouse_id 必须是非空可见 ASCII token")
        if warehouse.warehouse_id in seen_ids:
            raise ProblemValidationError(f"warehouse_id 重复: {warehouse.warehouse_id}")
        seen_ids.add(warehouse.warehouse_id)
        if not _is_int(warehouse.stock) or not 0 <= warehouse.stock <= MAX_STOCK:
            raise ProblemValidationError("stock 必须在 0 到 2000 之间")
        for name, value in (("fixed_cost", warehouse.fixed_cost), ("unit_cost", warehouse.unit_cost)):
            if not _is_int(value) or not 0 <= value <= MAX_COST:
                raise ProblemValidationError(f"{name} 必须在 0 到 10^6 之间")


def minimum_warehouse_count(warehouses: Sequence[Warehouse], quantity: int) -> int | None:
    """返回满足数量的最少仓库数；总库存不足时返回 None。"""
    if sum(warehouse.stock for warehouse in warehouses) < quantity:
        return None

    running_stock = 0
    for count, stock in enumerate(
        sorted((warehouse.stock for warehouse in warehouses), reverse=True), start=1
    ):
        running_stock += stock
        if running_stock >= quantity:
            return count
    return None  # 防御性返回；总库存充足时循环必然提前返回。


def _new_layer(max_used: int, quantity: int) -> list[array]:
    return [array("q", [INF]) * (quantity + 1) for _ in range(max_used + 1)]


def _build_suffix_dp(
    warehouses: Sequence[Warehouse], max_used: int, quantity: int
) -> list[list[array]]:
    """构建 suffix[i][j][q]：从第 i 个仓库开始的最优费用。"""
    count = len(warehouses)
    suffix: list[list[array]] = [_new_layer(max_used, quantity) for _ in range(count + 1)]

    # 没有仓库时，只有“使用 0 个仓库、分配 0 件”可达。
    suffix[count][0][0] = 0

    for index in range(count - 1, -1, -1):
        warehouse = warehouses[index]
        next_layer = suffix[index + 1]
        # 先复制“不使用当前仓库”的所有状态。
        current_layer = [array("q", row) for row in next_layer]
        stock = warehouse.stock
        fixed = warehouse.fixed_cost
        unit = warehouse.unit_cost

        for used in range(1, max_used + 1):
            previous = next_layer[used - 1]
            current = current_layer[used]
            # 队列元素为 (D[next][used-1][p] - unit*p, p)，值保持递增。
            candidates: deque[tuple[int, int]] = deque()

            for allocated in range(quantity + 1):
                p = allocated - 1
                if p >= 0:
                    previous_cost = previous[p]
                    if previous_cost != INF:
                        adjusted = previous_cost - unit * p
                        while candidates and candidates[-1][0] >= adjusted:
                            candidates.pop()
                        candidates.append((adjusted, p))

                oldest_allowed = allocated - stock
                while candidates and candidates[0][1] < oldest_allowed:
                    candidates.popleft()

                if candidates:
                    candidate_cost = fixed + unit * allocated + candidates[0][0]
                    if candidate_cost < current[allocated]:
                        current[allocated] = candidate_cost

        suffix[index] = current_layer

    return suffix


def _reconstruct_lexicographically_smallest(
    warehouses: Sequence[Warehouse],
    suffix: list[list[array]],
    used_count: int,
    quantity: int,
) -> tuple[Allocation, ...]:
    """按 ID 正向选择；能用当前仓库则优先使用，并选最小可行分配量。"""
    allocations: list[Allocation] = []
    remaining_used = used_count
    remaining_quantity = quantity

    for index, warehouse in enumerate(warehouses):
        if remaining_used == 0:
            break

        target = suffix[index][remaining_used][remaining_quantity]
        if target == INF:
            raise RuntimeError("DP 状态不可达，无法回溯")

        # 给剩余 used-1 个仓库各预留至少 1 件。
        max_allocation = min(warehouse.stock, remaining_quantity - (remaining_used - 1))
        chosen_quantity: int | None = None
        for allocated in range(1, max_allocation + 1):
            rest = suffix[index + 1][remaining_used - 1][remaining_quantity - allocated]
            if rest == INF:
                continue
            if warehouse.fixed_cost + warehouse.unit_cost * allocated + rest == target:
                chosen_quantity = allocated
                break

        if chosen_quantity is not None:
            allocations.append(Allocation(warehouse.warehouse_id, chosen_quantity))
            remaining_used -= 1
            remaining_quantity -= chosen_quantity
        else:
            # 当前仓库不在字典序最优解中，跳过必须仍保持同一最优费用。
            if suffix[index + 1][remaining_used][remaining_quantity] != target:
                raise RuntimeError("DP 回溯无法保持最优费用")

    if remaining_used != 0 or remaining_quantity != 0:
        raise RuntimeError("DP 回溯未满足仓库数或数量约束")
    return tuple(allocations)


def solve(warehouses: Sequence[Warehouse], quantity: int) -> FulfilmentResult | None:
    """求解最优分配；订单不可满足时返回 None。"""
    _validate_problem(warehouses, quantity)
    used_count = minimum_warehouse_count(warehouses, quantity)
    if used_count is None:
        return None

    # 零库存仓库不会产生分配，过滤可减少 DP 状态，但不影响 ID 排序。
    usable = sorted(
        (warehouse for warehouse in warehouses if warehouse.stock > 0),
        key=lambda warehouse: warehouse.warehouse_id,
    )
    suffix = _build_suffix_dp(usable, used_count, quantity)
    total_cost = suffix[0][used_count][quantity]
    if total_cost == INF:
        # 最小仓库数由库存判定；若此处不可达说明实现或输入状态存在矛盾。
        raise RuntimeError("库存判定可行，但 DP 未找到分配方案")

    allocations = _reconstruct_lexicographically_smallest(usable, suffix, used_count, quantity)
    return FulfilmentResult(used_count, total_cost, allocations)
