"""Task B 标准输入 / 标准输出命令行接口。"""

from __future__ import annotations

import sys

from fulfilment import (
    MAX_COST,
    MAX_QUANTITY,
    MAX_STOCK,
    MAX_WAREHOUSES,
    FulfilmentResult,
    ProblemValidationError,
    Warehouse,
    solve,
)


class InputFormatError(ValueError):
    """输入文本不符合题目格式。"""


def _parse_int(raw: str, minimum: int, maximum: int, field: str) -> int:
    if not raw or not raw.isascii() or not raw.isdigit():
        raise InputFormatError(f"{field} 必须是十进制整数")
    value = int(raw)
    if not minimum <= value <= maximum:
        raise InputFormatError(f"{field} 必须在 {minimum} 到 {maximum} 之间")
    return value


def _is_ascii_token(value: str) -> bool:
    return bool(value) and all(33 <= ord(char) <= 126 for char in value)


def parse_input(text: str) -> tuple[list[Warehouse], int]:
    lines = text.splitlines()
    if not lines:
        raise InputFormatError("输入不能为空")

    header = lines[0].split()
    if len(header) != 2:
        raise InputFormatError("首行必须且只能包含 W 和 Q")
    warehouse_count = _parse_int(header[0], 1, MAX_WAREHOUSES, "W")
    quantity = _parse_int(header[1], 1, MAX_QUANTITY, "Q")

    rows = lines[1:]
    if len(rows) != warehouse_count:
        raise InputFormatError(f"声明了 {warehouse_count} 个仓库，实际收到 {len(rows)} 行")

    warehouses: list[Warehouse] = []
    seen_ids: set[str] = set()
    for row_number, line in enumerate(rows, start=2):
        fields = line.split()
        if len(fields) != 4:
            raise InputFormatError(f"第 {row_number} 行必须包含 4 个字段")
        warehouse_id, stock_raw, fixed_raw, unit_raw = fields
        if not _is_ascii_token(warehouse_id):
            raise InputFormatError(f"第 {row_number} 行 warehouse_id 非法")
        if warehouse_id in seen_ids:
            raise InputFormatError(f"warehouse_id 重复: {warehouse_id}")
        seen_ids.add(warehouse_id)

        warehouses.append(
            Warehouse(
                warehouse_id=warehouse_id,
                stock=_parse_int(stock_raw, 0, MAX_STOCK, "stock"),
                fixed_cost=_parse_int(fixed_raw, 0, MAX_COST, "fixed_cost"),
                unit_cost=_parse_int(unit_raw, 0, MAX_COST, "unit_cost"),
            )
        )

    return warehouses, quantity


def format_result(result: FulfilmentResult | None) -> str:
    if result is None:
        return "-1\n"
    lines = [f"{result.warehouse_count} {result.total_cost}"]
    lines.extend(f"{allocation.warehouse_id} {allocation.quantity}" for allocation in result.allocations)
    return "\n".join(lines) + "\n"


def process_text(text: str) -> str:
    warehouses, quantity = parse_input(text)
    return format_result(solve(warehouses, quantity))


def main() -> None:
    try:
        output = process_text(sys.stdin.read())
    except (InputFormatError, ProblemValidationError) as exc:
        print(f"input error: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc
    sys.stdout.write(output)


if __name__ == "__main__":
    main()
