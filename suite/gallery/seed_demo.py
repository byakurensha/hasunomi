#!/usr/bin/env python3
"""デモデータ投入スクリプト（MIT）。

架空のギャラリー 1 件とプレースホルダ画像（samples/ の単色 PNG）を取り込み、
共有は既定で OFF のままにします。実データは含みません。

使い方:
    python3 seed_demo.py            # data/ にデモギャラリーを作成
    python3 seed_demo.py --reset    # 既存の data/ を削除して作り直す
"""
from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(APP_ROOT))
import gallery_server as app  # noqa: E402

DEMO_FOLDER = "demo"
DEMO_TITLE = "デモギャラリー（架空データ）"


def make_placeholder_samples() -> Path:
    """samples/ に単色のプレースホルダ PNG を生成（Pillow 任意・無ければ最小 PNG を直接書く）。"""
    samples = APP_ROOT / "samples"
    samples.mkdir(parents=True, exist_ok=True)
    colors = {
        "demo-01.png": (217, 119, 6),
        "demo-02.png": (26, 115, 232),
        "demo-03.png": (52, 168, 84),
        "demo-04.png": (194, 120, 240),
    }
    for name, rgb in colors.items():
        target = samples / name
        if target.exists():
            continue
        try:
            from PIL import Image  # type: ignore
            Image.new("RGB", (640, 480), rgb).save(target)
        except ImportError:
            target.write_bytes(_minimal_png(8, 6, rgb))
    return samples


def _minimal_png(width: int, height: int, rgb: tuple[int, int, int]) -> bytes:
    """依存なしの最小 PNG（単色）を生成する。"""
    import struct
    import zlib

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    raw = b"".join(b"\x00" + bytes(rgb) * width for _ in range(height))
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw, 9))
        + chunk(b"IEND", b"")
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="デモデータ投入（架空・プレースホルダのみ）")
    parser.add_argument("--reset", action="store_true", help="data/ を削除して作り直す")
    args = parser.parse_args()
    if args.reset and app.DATA_ROOT.exists():
        shutil.rmtree(app.DATA_ROOT)
    app.init_db()
    samples = make_placeholder_samples()
    inbox = app.INBOX_ROOT / DEMO_FOLDER
    if inbox.exists():
        shutil.rmtree(inbox)
    inbox.mkdir(parents=True)
    for path in sorted(samples.glob("*.png")):
        shutil.copy2(path, inbox / path.name)
    result = app.import_image_folder(inbox, DEMO_TITLE, f"inbox/{DEMO_FOLDER}")
    print(f"ok: gallery_id={result['gallery_id']} photos={result['photo_count']}")
    print(f"起動: python3 gallery_server.py --host 127.0.0.1 --port 8793")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())