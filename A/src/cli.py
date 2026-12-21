"""Task A 命令行入口：读取标准输入并输出命令结果。

文件级格式错误（首行、命令总数）在stderr报告并以状态码2退出；单条命令
格式错误则输出REJECTED并继续处理后续命令。
"""

from __future__ import annotations

import sys

from ledger import Ledger, MAX_INITIAL_STOCK

MAX_COMMANDS = 200_000


class InputFormatError(ValueError):
    """输入文件头或命令总数不符合协议。"""


def _parse_bounded_int(raw: str, minimum: int, maximum: int, field: str) -> int:
    if not raw or not raw.isascii() or not raw.isdigit():
        raise InputFormatError(f"{field} 必须是十进制整数")
    value = int(raw)
    if not minimum <= value <= maximum:
        raise InputFormatError(f"{field} 必须在 {minimum} 到 {maximum} 之间")
    return value


def process_lines(lines: list[str]) -> list[str]:
    """处理完整输入并返回输出行；文件结构错误时不处理任何命令。"""
    if not lines:
        raise InputFormatError("输入不能为空")

    header = lines[0].split()
    if len(header) != 2:
        raise InputFormatError("首行必须且只能包含初始库存 S 与命令数 N")

    initial_stock = _parse_bounded_int(header[0], 0, MAX_INITIAL_STOCK, "S")
    count = _parse_bounded_int(header[1], 1, MAX_COMMANDS, "N")

    command_lines = lines[1:]
    if len(command_lines) != count:
        raise InputFormatError(f"声明了 {count} 条命令，实际收到 {len(command_lines)} 条")

    ledger = Ledger(initial_stock)
    output: list[str] = []
    for line in command_lines:
        result = ledger.process(line)
        output.append(f"{result.status} {result.on_hand} {result.reserved}")

    # 示例只展示了 OPEN 0；这里采用“数量行 + 后续明细行”的非空输出约定。
    open_reservations = ledger.open_reservations()
    output.append(f"OPEN {len(open_reservations)}")
    for order_id, qty in open_reservations:
        output.append(f"{order_id} {qty}")

    return output


def main() -> None:
    try:
        output = process_lines(sys.stdin.read().splitlines())
    except InputFormatError as exc:
        print(f"input error: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc

    sys.stdout.write("\n".join(output) + "\n")


if __name__ == "__main__":
    main()
