#!/usr/bin/env python3
"""행정안전부 행정표준코드 '법정동코드 전체자료' → data/legal_dong_codes.json

건물·토지 주소를 외부 API 없이 PNU로 조립하기 위한 법정동코드 표를 만든다.

원자료
    행정안전부 행정표준코드관리시스템 https://www.code.go.kr/stdcode/regCodeL.do
    POST https://www.code.go.kr/etc/codeFullDown.do  codeseId=법정동코드  → ZIP(txt, cp949)
    공공데이터(공공누리 제1유형, 출처표시). 폐지된 코드는 넣지 않는다.

사용
    # 1) 네트워크에서 바로 받아 변환
    python scripts/build_legal_dong_codes.py --download

    # 2) 이미 받아 둔 txt 를 변환
    python scripts/build_legal_dong_codes.py --txt "data/raw/법정동코드 전체자료.txt"
"""

from __future__ import annotations

import argparse
import io
import json
import re
import sys
import urllib.parse
import urllib.request
import zipfile
from datetime import date
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
OUT = BASE / "data" / "legal_dong_codes.json"
SOURCE_URL = "https://www.code.go.kr/stdcode/regCodeL.do"
DOWNLOAD_URL = "https://www.code.go.kr/etc/codeFullDown.do"
UA = "Mozilla/5.0 (jeondanseo-build/0.1)"


def download() -> str:
    body = urllib.parse.urlencode({"codeseId": "법정동코드"}).encode("utf-8")
    req = urllib.request.Request(DOWNLOAD_URL, data=body, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=120) as resp:
        raw = resp.read()
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        name = z.namelist()[0]
        return z.read(name).decode("cp949", "replace")


def parse(text: str) -> tuple[dict[str, str], str]:
    """법정동명 → 10자리 코드. 기준일은 파일 첫 줄 머리말에서 얻는다(없으면 오늘)."""
    codes: dict[str, str] = {}
    based_on = ""
    for i, line in enumerate(text.splitlines()):
        line = line.strip()
        if not line:
            continue
        cols = line.split("\t")
        if i == 0:
            continue  # 헤더: 법정동코드 / 법정동명 / 폐지여부
        if len(cols) < 3:
            continue
        code, name, status = cols[0].strip(), cols[1].strip(), cols[2].strip()
        if not re.fullmatch(r"\d{10}", code):
            continue
        if status != "존재":
            continue
        codes[name] = code
    return codes, based_on


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--download", action="store_true", help="code.go.kr 에서 전체자료를 받아 변환")
    ap.add_argument("--txt", help="미리 받아 둔 '법정동코드 전체자료.txt' 경로")
    ap.add_argument("--out", default=str(OUT))
    args = ap.parse_args(argv)

    if args.download:
        text = download()
        source_kind = DOWNLOAD_URL
    elif args.txt:
        raw = Path(args.txt).read_bytes()
        try:
            text = raw.decode("cp949")
        except UnicodeDecodeError:
            text = raw.decode("utf-8")
        source_kind = str(args.txt)
    else:
        ap.error("--download 또는 --txt 가 필요합니다")

    codes, _ = parse(text)
    if len(codes) < 1000:
        print(f"[!] 파싱 결과가 너무 적습니다: {len(codes)}", file=sys.stderr)
        return 1

    payload = {
        "schema_version": "1.0",
        "based_on": date.today().isoformat(),
        "source": {
            "기관": "행정안전부 행정표준코드관리시스템(법정동코드 전체자료)",
            "url": SOURCE_URL,
            "다운로드": source_kind,
            "라이선스": "공공데이터(공공누리 제1유형, 출처표시)",
            "설명": "폐지된 코드는 제외. 코드 = 시도(2)+시군구(3)+읍면동(3)+리(2).",
        },
        "count": len(codes),
        "codes": dict(sorted(codes.items())),
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"[ok] {out} — {len(codes)}개 법정동, {out.stat().st_size/1024:.0f}KB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
