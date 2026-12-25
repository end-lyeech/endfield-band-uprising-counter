"""Entry point: desktop app by default; ``--image`` for offline recognition."""
from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEPS = ROOT / ".deps"
if DEPS.is_dir() and str(DEPS) not in sys.path:
    sys.path.insert(0, str(DEPS))


def _read_snapshot_from_image(path: str):
    import cv2
    import numpy as np

    from .tracker import AutoCounter
    from .worker import TableReader

    image_path = Path(path)
    if not image_path.exists():
        raise FileNotFoundError(f"找不到截图：{image_path}")
    image = cv2.imdecode(np.fromfile(str(image_path), dtype=np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError(f"无法读取图片：{image_path}")
    reader = TableReader()
    counter = AutoCounter()
    snapshot = None
    for _ in range(3):
        view = reader.read(image)
        if view is None:
            raise ValueError("没有识别到环带斗牌牌桌；请确认截图完整、窗口画面为 16:9 或 16:10。")
        snapshot = counter.update(view)
    return snapshot


def _format_snapshot(snapshot) -> str:
    from .tracker import NAMES, counts_text

    def arr(mapping):
        return tuple(mapping.get(name, 0) for name in NAMES)

    lines = [
        "=== 环带斗牌 · 自动记牌（离线截图结果） ===",
        f"状态：{snapshot.headline}  |  地主：{snapshot.landlord_label}  |  我的身份：{snapshot.my_role_label}",
        f"外面还有：{snapshot.outside_total} 张  |  我的手牌：{snapshot.hand_count} 张  |  累计已出：{snapshot.played_total} 张",
        f"底牌：{counts_text(arr(snapshot.bottom))}",
        f"我的手牌：{counts_text(arr(snapshot.hand))}",
    ]
    if snapshot.book_ready:
        lines.append("")
        lines.append("余牌（外面两家合计）：")
        for name in reversed(NAMES):
            remaining = snapshot.outside.get(name, 0)
            own = snapshot.hand.get(name, 0)
            played = snapshot.played.get(name, 0)
            bottom = snapshot.bottom.get(name, 0)
            flags = []
            if bottom:
                flags.append(f"底牌×{bottom}")
            if remaining == 0:
                flags.append("绝张")
            suffix = ("  " + " / ".join(flags)) if flags else ""
            lines.append(f"  {name:<2}  余 {remaining}   在手 {own}   已出 {played}{suffix}")
        lines.append("")
        if snapshot.history:
            lines.append("出牌记录：")
            for item in snapshot.history:
                lines.append(f"  {item['index']:02d}  {item['seat_label']}：{item['text']}")
        else:
            lines.append("出牌记录：暂无")
        if snapshot.winner:
            lines.append(f"结果：{snapshot.headline}（{snapshot.detail}）")
    if snapshot.notes:
        lines.append("校正/推测：" + "；".join(snapshot.notes))
    if snapshot.warnings:
        lines.append("提示：" + "、".join(snapshot.warnings))
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    # Make Chinese CLI output robust when the console uses a legacy code page.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    parser = argparse.ArgumentParser(
        prog="环带斗牌自动记牌器",
        description="只读屏幕，自动识别环带斗牌的底牌、手牌与出牌，并统计余牌。",
    )
    parser.add_argument(
        "--image",
        metavar="截图",
        help="离线识别一张截图并打印结果；不打开桌面窗口。",
    )
    parser.add_argument("--json", action="store_true", help="配合 --image 输出 JSON。")
    parser.add_argument("--version", action="store_true", help="显示版本后退出。")
    args = parser.parse_args(argv)

    if args.version:
        from . import __version__

        print(f"环带斗牌自动记牌器 {__version__}")
        return 0
    if args.image:
        try:
            snapshot = _read_snapshot_from_image(args.image)
        except Exception as error:
            print(f"识别失败：{error}", file=sys.stderr)
            return 2
        if args.json:
            print(json.dumps(asdict(snapshot), ensure_ascii=False, indent=2))
        else:
            print(_format_snapshot(snapshot))
        return 0

    from .gui import launch_gui

    return launch_gui()


if __name__ == "__main__":
    raise SystemExit(main())
