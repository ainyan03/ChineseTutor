"""発音レッスンの固定データを検算する: 手書きのピンイン（声調記号）が採点側の期待値（pypinyin）と一致するか。

使い方: .venv/bin/python scripts/check_lessons.py   （--score を付けるとお手本 TTS 自身を採点して一覧表示）
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.lessons import LESSONS, ITEMS, verify  # noqa: E402

bad = verify()
for ls in LESSONS:
    print(f'{ls["id"]}: {ls["title"]}  ({len(ls["items"])} 語)')
print(f"{len(LESSONS)} レッスン / {len(ITEMS)} 語、不一致 {len(bad)}")
for b in bad:
    print("  NG", b)
if "--score" in sys.argv:
    import yaml
    from app import pronounce as P
    root = Path(__file__).resolve().parent.parent
    cfg = yaml.safe_load(open(root / "config.yaml"))
    P.load_model(str(root / cfg["pronounce"]["ctc_model"]))
    for it in ITEMS.values():
        ref = P.synth_reference(it["hanzi"], cfg["pronounce"]["ref_voice"], str(root / "data" / "ref"))
        r = P.evaluate(ref, it["hanzi"], cfg["pronounce"]["ref_voice"], str(root / "data" / "ref"))
        print(f'{it["id"]:9s} {it["hanzi"]}  総合 {r.get("overall")}  音素 {r.get("overall_phone")}  声調 {r.get("overall_tone")}')
sys.exit(1 if bad else 0)
