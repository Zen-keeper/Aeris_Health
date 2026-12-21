"""Task A - Inventory Reservation Ledger（单 SKU 库存预留台账）。

状态不变量：
    available = on_hand - reserved >= 0
    reserved 等于所有订单未关闭预留量之和。

只有格式合法、但因业务规则被拒绝的命令才写入幂等集合；格式错误的命令
不修改库存、订单或事件记录。业务拒绝写入事件记录是题目要求的例外，
因此“无部分状态变更”指库存与订单状态保持不变。
"""

from __future__ import annotations

from dataclasses import dataclass

OK = "OK"
REJECTED = "REJECTED"
DUPLICATE = "DUPLICATE"

MAX_QUANTITY = 10**12
MAX_INITIAL_STOCK = 10**12

_RESERVE = "RESERVE"
_RELEASE = "RELEASE"
_SHIP = "SHIP"
_RESTOCK = "RESTOCK"
_ORDER_COMMANDS = {_RESERVE, _RELEASE, _SHIP}


@dataclass(frozen=True)
class CommandResult:
    """单条命令处理后的状态快照。"""

    status: str
    on_hand: int
    reserved: int


def _parse_positive_int(raw: str) -> int | None:
    """按题目约束解析 qty，不接受符号、Unicode 数字或超范围值。"""
    if not raw or not raw.isascii() or not raw.isdigit():
        return None
    value = int(raw)
    return value if 1 <= value <= MAX_QUANTITY else None


def _is_ascii_token(raw: str) -> bool:
    """token 定义为非空、无空白的可见 ASCII 字符串。"""
    return bool(raw) and all(33 <= ord(char) <= 126 for char in raw)


class Ledger:
    """确定性的库存预留状态机，不包含输入输出逻辑。"""

    def __init__(self, initial_stock: int) -> None:
        if (
            not isinstance(initial_stock, int)
            or isinstance(initial_stock, bool)
            or not 0 <= initial_stock <= MAX_INITIAL_STOCK
        ):
            raise ValueError(f"initial_stock 必须在 0 到 {MAX_INITIAL_STOCK} 之间")
        self.on_hand = initial_stock
        self.reserved = 0
        self._orders: dict[str, int] = {}
        self._processed: set[str] = set()

    def available(self) -> int:
        """当前可预留库存。"""
        return self.on_hand - self.reserved

    def open_reservations(self) -> list[tuple[str, int]]:
        """返回非零预留订单，按 order_id 的 ASCII 字典序排列。"""
        return sorted((oid, qty) for oid, qty in self._orders.items() if qty > 0)

    def process(self, line: str) -> CommandResult:
        """处理一条命令；预期的失败通过结果状态返回，不使用异常控制流程。"""
        tokens = line.split()
        if not tokens:
            return self._reject()

        verb = tokens[0]
        if verb == _RESTOCK:
            if len(tokens) != 3:
                return self._reject()
            event_id, order_id, qty_raw = tokens[1], "", tokens[2]
        elif verb in _ORDER_COMMANDS:
            if len(tokens) != 4:
                return self._reject()
            event_id, order_id, qty_raw = tokens[1], tokens[2], tokens[3]
        else:
            return self._reject()

        # 先完成全部格式校验，确保 malformed 命令既不写状态，也不消耗 event_id。
        if not _is_ascii_token(event_id):
            return self._reject()
        if verb in _ORDER_COMMANDS and not _is_ascii_token(order_id):
            return self._reject()
        qty = _parse_positive_int(qty_raw)
        if qty is None:
            return self._reject()

        # 同一 event_id 跨命令类型、跨订单或不同数量重放，均直接判定为重复。
        if event_id in self._processed:
            return CommandResult(DUPLICATE, self.on_hand, self.reserved)

        status = self._apply(verb, order_id, qty)
        # OK 和业务 REJECTED 都必须记录；此前不存在库存或订单的部分修改。
        self._processed.add(event_id)
        return CommandResult(status, self.on_hand, self.reserved)

    def _apply(self, verb: str, order_id: str, qty: int) -> str:
        if verb == _RESTOCK:
            self.on_hand += qty
            return OK

        current = self._orders.get(order_id, 0)

        if verb == _RESERVE:
            if qty > self.available():
                return REJECTED
            self._orders[order_id] = current + qty
            self.reserved += qty
            return OK

        # RELEASE / SHIP 超量时整单拒绝，不允许部分释放或部分发货。
        if qty > current:
            return REJECTED

        remaining = current - qty
        if remaining:
            self._orders[order_id] = remaining
        else:
            self._orders.pop(order_id, None)
        self.reserved -= qty

        if verb == _SHIP:
            self.on_hand -= qty

        return OK

    def _reject(self) -> CommandResult:
        return CommandResult(REJECTED, self.on_hand, self.reserved)
