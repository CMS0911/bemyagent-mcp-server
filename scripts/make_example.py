#!/usr/bin/env python3
"""시연 시나리오 예시 산출물 생성기.

키 없이(로컬 규칙표만으로) 돌려서 examples/ 아래에 JSON 과 Markdown 을 만든다.
주소·PNU 는 자리표시자이며, 실제 값이 아니다.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE / "src"))

from jeondanseo import engine  # noqa: E402
from jeondanseo.data_index import RuleStore  # noqa: E402

OUT = BASE / "examples"
ADDRESS = "서울특별시 송파구 ○○로 ○○, 1층 (예시 주소)"


def norm(o):
    return json.loads(json.dumps(o, ensure_ascii=False))


def main() -> int:
    store = RuleStore()
    OUT.mkdir(exist_ok=True)

    steps = [
        ("1", "카페(휴게음식점) 250㎡", dict(ucodes=["UQA122"], industry="카페", area_m2=250)),
        ("2", "같은 자리 일반음식점", dict(ucodes=["UQA122"], industry="일반음식점")),
        ("3", "카페(휴게음식점) 400㎡", dict(ucodes=["UQA122"], industry="카페", area_m2=400)),
        ("4", "규칙 없는 용도지역(자연녹지)", dict(ucodes=["UQA430"], industry="카페", area_m2=100)),
    ]

    bundle = {"scenario": "개업 전 진단서 시연", "address": ADDRESS, "steps": []}
    md = ["# 「개업 전 진단서」 시연 예시 (로컬 규칙표만 사용)", ""]
    md.append(f"- 예시 주소: {ADDRESS}")
    md.append("- 판정 기준: rules/act_permission.seed.json (국토계획법 시행령 [별표 4]·[별표 5] 원문 발췌)")
    md.append("- API 키 없이 생성한 결과입니다. 외부 API 연동 항목은 '미설정'으로 표시됩니다.")
    md.append("")

    for no, label, kw in steps:
        diag = engine.evaluate(store, sigungu_code="11710", address=ADDRESS, **kw)
        clauses = engine.draft_clauses(store, diag) if no in ("2", "3") else None
        bundle["steps"].append({"no": no, "label": label, "diagnosis": norm(diag), "clauses": norm(clauses) if clauses else None})

        md.append(f"## {no}. {label}")
        md.append("")
        md.append(f"**판정: {diag['verdict']}** — {diag['verdict_reason']}")
        md.append("")
        md.append("| 용도지역 | 건축물 용도 | 판정 | 규칙 ID | 근거 |")
        md.append("|---|---|---|---|---|")
        for f in diag["findings"]:
            basis = f["basis"]["article"] if f.get("basis") else "-"
            md.append(f"| {f['ucode_name']} | {f['building_use'] or '-'} | {f['verdict']} | {f['rule_id'] or '-'} | {basis} |")
        md.append("")
        if diag["requires"]:
            md.append(f"- 확인 필요: {', '.join(diag['requires'])}")
        for n in diag["next_steps"]:
            md.append(f"- 다음 단계: {n}")
        if clauses:
            md.append("")
            md.append("<details><summary>계약 특약 초안 · 확인 체크리스트</summary>")
            md.append("")
            for c in clauses["clauses"]:
                md.append(f"**{c['id']}. {c['title']}**  ")
                md.append(f"{c['text']}")
                md.append("")
            md.append("확인 체크리스트: " + " / ".join(f"{i['item']}" for i in clauses["checklist"]))
            md.append("")
            md.append("</details>")
        md.append("")

    (OUT / "예시_진단서_JSON.json").write_text(json.dumps(bundle, ensure_ascii=False, indent=1), encoding="utf-8")
    (OUT / "예시_진단서.md").write_text("\n".join(md), encoding="utf-8")
    print(f"wrote {OUT/'예시_진단서.md'} and 예시_진단서_JSON.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
