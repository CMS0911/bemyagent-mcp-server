#!/usr/bin/env python3
"""데모용 주소 사전(rules/address_gazetteer.json) 빌드.

외부 API 키(카카오·브이월드·공공데이터포털)가 없는 상태에서도 시연 주소가
`unconfigured` 로 죽지 않도록, **실제로 확인한** 도로명주소 ↔ 지번 ↔ 좌표를
사전에 등록한다. 값을 지어내지 않는다.

확인 방법
  1) 도로명주소 → 지번 : 공개 주소정보 조회 페이지(https://jusozip.kr/<시도>/<시군구>/<법정동>/<도로명>/<건물번호>)
     — 법정동코드는 행정안전부 행정표준코드(공공 주소정보 기준)와 같은 값인지 대조한다.
  2) 좌표 : OpenStreetMap Nominatim(ODbL). 도로명+건물번호로 질의한 결과만 쓴다.
  3) PNU : 법정동코드(10) + 산여부(1) + 본번(4) + 부번(4) — 법정동코드표(data/legal_dong_codes.json)에서 조립.

사용
    python scripts/build_address_gazetteer.py            # 등록 목록 전체 재확인 후 저장
    python scripts/build_address_gazetteer.py --offline  # 좌표는 기존 값 유지(네트워크 없이 재생성)
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date
from pathlib import Path
from typing import Any

BASE = Path(__file__).resolve().parents[1]
OUT = BASE / "rules" / "address_gazetteer.json"
CODES = BASE / "data" / "legal_dong_codes.json"
UA = "Mozilla/5.0 (compatible; jeondanseo-gazetteer/0.1)"

# 등록 대상: 상가 밀집지·랜드마크(개인 주거지는 넣지 않는다)
SEEDS: list[dict[str, Any]] = [
    {"label": "강남파이낸스센터", "sido": "서울특별시", "sgg": "강남구", "dong": "역삼동",
     "road": "테헤란로", "no": "152", "aliases": ["강남파이낸스", "GFC", "역삼역"]},
    {"label": "코엑스", "sido": "서울특별시", "sgg": "강남구", "dong": "삼성동",
     "road": "영동대로", "no": "513", "aliases": ["코엑스몰", "삼성역", "무역센터"]},
    {"label": "롯데월드몰", "sido": "서울특별시", "sgg": "송파구", "dong": "신천동",
     "road": "올림픽로", "no": "300", "aliases": ["잠실역", "롯데월드타워"]},
    {"label": "롯데백화점 잠실점", "sido": "서울특별시", "sgg": "송파구", "dong": "잠실동",
     "road": "올림픽로", "no": "240", "aliases": ["잠실 롯데백화점"]},
    {"label": "홍대입구역 인근 상가", "sido": "서울특별시", "sgg": "마포구", "dong": "서교동",
     "road": "홍익로", "no": "3", "aliases": ["홍대", "홍대입구역", "서교동 상가"]},
    {"label": "성수 연무장길 상가", "sido": "서울특별시", "sgg": "성동구", "dong": "성수동2가",
     "road": "연무장길", "no": "39", "aliases": ["성수동 카페거리", "연무장길"]},
    {"label": "성수역 인근 상가", "sido": "서울특별시", "sgg": "성동구", "dong": "성수동1가",
     "road": "아차산로", "no": "7", "aliases": ["성수역"]},
    {"label": "종각역 인근 상가", "sido": "서울특별시", "sgg": "종로구", "dong": "종로2가",
     "road": "종로", "no": "51", "aliases": ["종각", "종로2가 상가"]},
    {"label": "더현대 서울", "sido": "서울특별시", "sgg": "영등포구", "dong": "여의도동",
     "road": "여의대로", "no": "108", "aliases": ["여의도 더현대", "더현대서울"]},
]


def fetch(url: str, timeout: float = 25) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def lookup_jibun(seed: dict[str, Any]) -> tuple[str, str]:
    """도로명주소 → (지번주소, 출처 URL). 실패하면 예외."""
    parts = [seed["sido"], seed["sgg"], seed["dong"], seed["road"], seed["no"]]
    url = "https://jusozip.kr/" + "/".join(urllib.parse.quote(p) for p in parts)
    html = fetch(url)
    text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html))
    m = re.search(r"지번주소\s*([^\s]+)\s+([^\s]+)\s+([^\s]+)\s+([0-9]+(?:-[0-9]+)?)", text)
    if not m:
        raise RuntimeError("지번주소를 찾지 못했습니다")
    return f"{m.group(1)} {m.group(2)} {m.group(3)} {m.group(4)}", url


def geocode(road_address: str) -> tuple[float, float] | None:
    q = urllib.parse.urlencode({"q": road_address, "format": "jsonv2", "limit": 1})
    try:
        data = json.loads(fetch(f"https://nominatim.openstreetmap.org/search?{q}"))
    except Exception:
        return None
    if not data:
        return None
    return float(data[0]["lat"]), float(data[0]["lon"])


def pnu_from(jibun_address: str, codes: dict[str, str]) -> tuple[str | None, str | None, str | None]:
    """'시도 시군구 동 본번-부번' → (법정동코드, PNU, 동 전체명)."""
    m = re.match(r"(.+?)\s+(\d+)(?:-(\d+))?$", jibun_address)
    if not m:
        return None, None, None
    head, main_no, sub_no = m.group(1), m.group(2), m.group(3) or "0"
    b_code = codes.get(head)
    if not b_code:
        return None, None, None
    pnu = f"{b_code}0{int(main_no):04d}{int(sub_no):04d}"
    return b_code, pnu, head


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--offline", action="store_true", help="기존 좌표를 재사용(네트워크 호출 생략)")
    args = ap.parse_args(argv)

    codes_blob = json.loads(CODES.read_text(encoding="utf-8"))
    codes: dict[str, str] = codes_blob["codes"]
    prev = {}
    if OUT.exists():
        prev = {e["road_address"]: e for e in json.loads(OUT.read_text(encoding="utf-8")).get("entries", [])}

    entries = []
    problems = []
    for seed in SEEDS:
        road_address = f"{seed['sido']} {seed['sgg']} {seed['road']} {seed['no']}"
        try:
            jibun, src = lookup_jibun(seed)
        except (urllib.error.HTTPError, urllib.error.URLError, RuntimeError) as e:
            problems.append(f"{road_address}: 지번 확인 실패 ({e})")
            continue
        b_code, pnu, dong_full = pnu_from(jibun, codes)
        if not pnu:
            problems.append(f"{road_address}: 법정동코드표에서 '{jibun}' 을 찾지 못했습니다")
            continue
        if args.offline and road_address in prev:
            coords = (prev[road_address].get("lat"), prev[road_address].get("lon"))
            geo_src = prev[road_address].get("source", {}).get("좌표", "")
        else:
            coords = geocode(road_address)
            geo_src = "OpenStreetMap Nominatim (ODbL)"
            time.sleep(1.2)
        entries.append({
            "label": seed["label"],
            "aliases": seed["aliases"],
            "road_address": road_address,
            "jibun_address": jibun,
            "dong": dong_full,
            "b_code": b_code,
            "sigungu_code": b_code[:5],
            "pnu": pnu,
            "lat": coords[0] if coords else None,
            "lon": coords[1] if coords else None,
            "source": {
                "지번대조": src,
                "좌표": geo_src if coords else "확인 안 됨",
                "확인일": date.today().isoformat(),
                "지번대조_설명": "공개 주소정보 조회 페이지에서 도로명주소↔지번을 대조(법정동코드는 행정안전부 행정표준코드 사용)",
            },
        })

    if not entries:
        print("[!] 등록된 항목이 없습니다", file=sys.stderr)
        return 1

    payload = {
        "schema_version": "1.0",
        "based_on": date.today().isoformat(),
        "note": (
            "외부 API 키가 없을 때 resolve_address 가 쓰는 로컬 주소 사전. "
            "좌표·지번은 위 source 에 적힌 공개 자료로 확인한 값이며, 최종 확인은 토지이음·건축물대장에서 해야 한다."
        ),
        "source": {
            "법정동코드": "행정안전부 행정표준코드관리시스템(법정동코드 전체자료)",
            "도로명주소_지번": "공개 주소정보 조회 페이지(항목별 URL은 각 entry.source 참조)",
            "좌표": "OpenStreetMap Nominatim(ODbL)",
        },
        "count": len(entries),
        "entries": entries,
    }
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[ok] {OUT} — {len(entries)}건")
    for p in problems:
        print(f"[skip] {p}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
