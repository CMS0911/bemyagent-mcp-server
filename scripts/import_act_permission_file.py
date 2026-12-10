#!/usr/bin/env python3
"""토지이용규제 행위제한 파일데이터(XLSX/CSV) → 규칙표 변환기.

입력 파일 규격(토지이음 「행위제한정보 CSV 컬럼 정의」 2024-01, 8컬럼)
    1 구분코드            시군구 코드
    2 구분                시군구 이름
    3 용도지역지구명      행위제한이 적용된 지역·지구명
    4 법률명              관련 법령명 및 조항 번호
    5 토지이용명          해당 토지이용행위
    6 가능여부            해당 토지이용행위 가능여부
    7 조건제한예외사항    조건·제한·예외사항
    8 EXCEL파일생성일시   파일 생성일시

사용 예
    # 형식만 확인
    python scripts/import_act_permission_file.py --input data/raw/007_20261111_00000.zip --validate-only

    # 휴게음식점·일반음식점만 뽑아 규칙표 생성
    python scripts/import_act_permission_file.py \
        --input data/raw/007_20261111_00000.zip \
        --land-use 휴게음식점 일반음식점 --out rules/act_permission.generated.json

주의
- 생성물은 "원본 파일에서 기계적으로 옮긴 것"이다. 반드시 --validate-only 결과의 행 수와
  샘플 몇 건을 원본과 눈으로 대조한 뒤 사용한다.
- 지역지구명 → UCODE 연결은 data/ucode_지역지구코드_00316.json 의 이름으로 한다.
  이름이 정확히 일치하지 않는 건은 unlinked 로 따로 모아 보고한다.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import sys
import zipfile
from collections import Counter
from datetime import date
from pathlib import Path
from typing import Any, Iterable, Iterator

BASE = Path(__file__).resolve().parents[1]
DEFAULT_UCODE = BASE / "data" / "ucode_지역지구코드_00316.json"

COLUMNS = ["구분코드", "구분", "용도지역지구명", "법률명", "토지이용명", "가능여부", "조건제한예외사항", "EXCEL파일생성일시"]


def verdict_of(raw: str) -> str | None:
    """'가능여부' 문자열을 가능/조건부/불가로 정규화한다. 해석 불가는 None."""
    t = (raw or "").strip()
    if not t:
        return None
    if "불가" in t:
        return "불가"
    if "조건" in t or "일부" in t:
        return "조건부"
    if "가능" in t:
        return "가능"
    return None


def _rows_from_csv_stream(fh: io.TextIOBase) -> Iterator[list[str]]:
    # 인코딩이 섞여 있어도 최대한 읽는다
    reader = csv.reader(fh)
    for row in reader:
        if not row:
            continue
        if row[0].lstrip().startswith("#"):
            continue
        if row[0].strip() == COLUMNS[0]:  # 헤더
            continue
        yield row


def iter_rows(path: Path) -> Iterator[tuple[str, list[str]]]:
    """(시트/파일 이름, 행) 을 순서대로 낸다."""
    suffix = path.suffix.lower()
    if suffix == ".zip":
        with zipfile.ZipFile(path) as z:
            for name in z.namelist():
                if name.endswith("/") or name.startswith("__MACOSX"):
                    continue
                low = name.lower()
                with z.open(name) as raw:
                    if low.endswith((".csv", ".txt")):
                        for enc in ("utf-8-sig", "cp949", "euc-kr"):
                            try:
                                text = raw.read().decode(enc)
                                break
                            except UnicodeDecodeError:
                                continue
                        else:
                            text = raw.read().decode("utf-8", "replace")
                        yield from ((name, r) for r in _rows_from_csv_stream(io.StringIO(text)))
                    elif low.endswith((".xlsx", ".xlsm")):
                        yield from _iter_xlsx(raw, name)
    elif suffix == ".csv":
        for enc in ("utf-8-sig", "cp949", "euc-kr"):
            try:
                with path.open(encoding=enc, newline="") as fh:
                    yield from ((path.name, r) for r in _rows_from_csv_stream(fh))
                return
            except UnicodeDecodeError:
                continue
        with path.open(encoding="utf-8", errors="replace", newline="") as fh:
            yield from ((path.name, r) for r in _rows_from_csv_stream(fh))
    elif suffix in (".xlsx", ".xlsm"):
        with path.open("rb") as fh:
            yield from _iter_xlsx(fh, path.name)
    else:
        raise SystemExit(f"지원하지 않는 파일 형식: {path.suffix} (zip/csv/xlsx)")


def _iter_xlsx(fileobj: Any, label: str) -> Iterator[tuple[str, list[str]]]:
    from openpyxl import load_workbook

    wb = load_workbook(fileobj, read_only=True, data_only=True)
    for ws in wb.worksheets:  # 시트 = 시도
        header_seen = False
        for row in ws.iter_rows(values_only=True):
            values = ["" if v is None else str(v).strip() for v in row]
            if not any(values):
                continue
            if not header_seen:
                if values[0] and values[0].strip() == COLUMNS[0]:
                    header_seen = True
                continue
            yield f"{label}#{ws.title}", values


def load_ucode_by_name(path: Path) -> dict[str, str]:
    if not path.exists():
        return {}
    rows = json.loads(path.read_text(encoding="utf-8"))
    return {r["name"]: r["ucode"] for r in rows}


def build_rules(
    rows: Iterable[tuple[str, list[str]]],
    *,
    land_use_filter: set[str] | None,
    ucode_by_name: dict[str, str],
    source_file: str,
    sigungu_filter: set[str] | None = None,
) -> dict[str, Any]:
    rules: dict[tuple[str, str, str], dict[str, Any]] = {}
    stats = Counter()
    unlinked: Counter[str] = Counter()
    verdicts: Counter[str] = Counter()
    generated_at = Counter[str]()
    sigungu_names: dict[str, str] = {}

    for sheet, row in rows:
        if len(row) < 7:
            stats["짧은행"] += 1
            continue
        sg_code, sg_name, ucode_name, law, land_use, raw_verdict = row[0].strip(), row[1].strip(), row[2].strip(), row[3].strip(), row[4].strip(), row[5].strip()
        cond = row[6].strip() if len(row) > 6 else ""
        made = row[7].strip() if len(row) > 7 else ""
        stats["전체행"] += 1
        if made:
            generated_at[made] += 1
        if sigungu_filter and sg_code not in sigungu_filter:
            stats["시군구필터제외"] += 1
            continue
        if land_use_filter and land_use not in land_use_filter:
            stats["업종필터제외"] += 1
            continue
        verdict = verdict_of(raw_verdict)
        if verdict is None:
            stats["가능여부해석불가"] += 1
            continue
        if not ucode_name or not land_use:
            stats["필수값결손"] += 1
            continue
        sigungu_names[sg_code] = sg_name
        ucode = ucode_by_name.get(ucode_name)
        if not ucode:
            unlinked[ucode_name] += 1
            continue
        key = (sg_code, ucode, land_use)
        seed = f"{source_file}|{sg_code}|{ucode}|{land_use}"
        rule_id = "AP-" + hashlib.sha1(seed.encode("utf-8")).hexdigest()[:12]
        item = rules.get(key)
        if item is None:
            rules[key] = {
                "rule_id": rule_id,
                "sigungu_code": sg_code,
                "sigungu_name": sg_name,
                "ucode": ucode,
                "ucode_name": ucode_name,
                "building_use": land_use,
                "verdict": verdict,
                "conditions": [cond] if cond else [],
                "basis": {
                    "law": law,
                    "article": law,
                    "excerpt": f"{ucode_name} / {land_use} → {raw_verdict}" + (f" / {cond}" if cond else ""),
                    "source_file": source_file,
                    "file_generated_at": made or None,
                },
                "verified": True,
                "origin": "file_data",
            }
            verdicts[verdict] += 1
        else:
            stats["중복키"] += 1
            if cond and cond not in item["conditions"]:
                item["conditions"].append(cond)

    return {
        "schema_version": "1.0",
        "generated_at": date.today().isoformat(),
        "based_on": (generated_at.most_common(1)[0][0] if generated_at else None),
        "description": "토지이용규제 행위제한 파일데이터에서 기계적으로 생성한 규칙표. 원본 파일과 대조 검증 전에는 배포하지 말 것.",
        "source_file": source_file,
        "stats": dict(stats),
        "verdict_counts": dict(verdicts),
        "unlinked_ucode_names": dict(unlinked.most_common(30)),
        "rules": list(rules.values()),
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="행위제한 파일데이터 → 규칙표 변환")
    ap.add_argument("--input", required=True, help="zip / csv / xlsx 경로")
    ap.add_argument("--land-use", nargs="*", default=None, help="포함할 토지이용명(예: 휴게음식점 일반음식점). 생략하면 전체")
    ap.add_argument("--sigungu", nargs="*", default=None, help="포함할 시군구 코드(예: 11710)")
    ap.add_argument("--ucode-table", default=str(DEFAULT_UCODE))
    ap.add_argument("--out", default=None, help="생성 규칙표 경로(JSON)")
    ap.add_argument("--validate-only", action="store_true", help="파일 구조와 행 수만 확인")
    args = ap.parse_args(argv)

    path = Path(args.input)
    if not path.exists():
        print(f"입력 파일이 없습니다: {path}", file=sys.stderr)
        return 2

    rows = iter_rows(path)
    if args.validate_only:
        stats = Counter()
        sheets = Counter()
        sample: list[tuple[str, list[str]]] = []
        for sheet, row in rows:
            stats["행"] += 1
            sheets[sheet] += 1
            if len(sample) < 3:
                sample.append((sheet, row[:8]))
            if stats["행"] >= 200_000:
                break
        print(json.dumps({"sheets": dict(sheets), "rows_scanned": stats["행"], "sample": sample}, ensure_ascii=False, indent=1))
        return 0

    ucode_by_name = load_ucode_by_name(Path(args.ucode_table))
    if not ucode_by_name:
        print("경고: UCODE 코드표를 찾지 못했습니다. 이름 연결이 전부 실패합니다.", file=sys.stderr)
    result = build_rules(
        rows,
        land_use_filter=set(args.land_use) if args.land_use else None,
        ucode_by_name=ucode_by_name,
        source_file=path.name,
        sigungu_filter=set(args.sigungu) if args.sigungu else None,
    )
    out = Path(args.out) if args.out else (BASE / "rules" / "act_permission.generated.json")
    out.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    summary = {k: result[k] for k in ("stats", "verdict_counts", "based_on", "source_file")}
    summary["rules"] = len(result["rules"])
    summary["unlinked_ucode_names(top)"] = list(result["unlinked_ucode_names"].items())[:5]
    summary["out"] = str(out)
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
