"""로컬 주소 해석(폴백).

카카오 로컬 API 키가 없거나 호출이 실패해도 **데모 시연 주소가 죽지 않도록**
저장소에 커밋된 자료만으로 주소를 해석한다. 외부 API 를 부른 것처럼 꾸미지 않는다.

쓰는 자료
  1) rules/address_gazetteer.json — 실제로 확인한 도로명주소·지번·좌표 사전(시연용 상권·랜드마크)
  2) data/legal_dong_codes.json — 행정안전부 행정표준코드 법정동코드 전체자료

해석 결과의 `source`·`resolution_mode` 로 어느 자료를 썼는지 항상 밝힌다.
PNU 는 법정동코드(10) + 산여부(1) + 본번(4) + 부번(4) 로 조립하며, 지번이 없으면
PNU 를 만들지 않고 무엇이 빠졌는지(`missing`) 알려 준다.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

from .config import Settings, get_settings

SIDO_ALIASES = {
    "서울": "서울특별시", "부산": "부산광역시", "대구": "대구광역시", "인천": "인천광역시",
    "광주": "광주광역시", "대전": "대전광역시", "울산": "울산광역시", "세종": "세종특별자치시",
    "경기": "경기도", "강원": "강원특별자치도", "충북": "충청북도", "충남": "충청남도",
    "전북": "전북특별자치도", "전남": "전라남도", "경북": "경상북도", "경남": "경상남도",
    "제주": "제주특별자치도",
}

ROAD_RE = re.compile(r"([가-힣0-9]+(?:로|길))\s*(\d{1,5})(?:\s*-\s*(\d{1,5}))?")
JIBUN_RE = re.compile(r"(산\s*)?(\d{1,4})(?:\s*-\s*(\d{1,4}))?")

LOCAL_SOURCE_TABLE = "로컬 법정동코드표(행정안전부 행정표준코드) — 외부 API 미호출"
LOCAL_SOURCE_GAZETTEER = "로컬 주소 사전(rules/address_gazetteer.json) — 외부 API 미호출"


def _norm(text: str) -> str:
    """공백·괄호·쉼표·마침표를 지워 비교용 문자열로 만든다(하이픈은 지번 구분자라 남긴다)."""
    t = re.sub(r"[\s,()\[\]·ㆍ]", "", text or "")
    return t.replace("．", "").replace(".", "")


@dataclass(frozen=True)
class DongHit:
    full_name: str
    code: str
    score: int  # 2 = 시군구까지 일치, 1 = 동 이름만 일치


@lru_cache(maxsize=4)
def _load_codes(path: str) -> dict[str, str]:
    p = Path(path)
    if not p.exists():
        return {}
    return json.loads(p.read_text(encoding="utf-8")).get("codes", {})


@lru_cache(maxsize=4)
def _load_gazetteer(path: str) -> list[dict[str, Any]]:
    p = Path(path)
    if not p.exists():
        return []
    return json.loads(p.read_text(encoding="utf-8")).get("entries", [])


def _codes_path(settings: Settings) -> str:
    return str(Path(settings.data_dir) / "legal_dong_codes.json")


def _gazetteer_path(settings: Settings) -> str:
    return str(Path(settings.rules_dir) / "address_gazetteer.json")


def _norm_short(road_address: str) -> str:
    """'서울특별시 강남구 테헤란로 152' → '테헤란로152' (시도·시군구 제거)."""
    parts = (road_address or "").split()
    return _norm(" ".join(parts[-2:])) if len(parts) >= 3 else _norm(road_address)


def _match_gazetteer(address: str, settings: Settings) -> dict[str, Any] | None:
    entries = _load_gazetteer(_gazetteer_path(settings))
    if not entries:
        return None
    q = _norm(address)
    best: tuple[int, dict[str, Any]] | None = None
    for e in entries:
        keys = [e.get("road_address", ""), e.get("jibun_address", ""), e.get("label", ""), *e.get("aliases", [])]
        keys.append(_norm_short(e.get("road_address", "")))
        for key in keys:
            nk = _norm(key)
            if nk and nk in q and (best is None or len(nk) > best[0]):
                best = (len(nk), e)
    if best is None:
        return None
    e = best[1]
    src = e.get("source", {})
    cand = {
        "address_name": e.get("road_address") or e.get("jibun_address"),
        "address_type": "ROAD",
        "label": e.get("label"),
        "jibun_address": e.get("jibun_address"),
        "road_address": e.get("road_address"),
        "region": e.get("dong"),
        "b_code_법정동코드": e.get("b_code"),
        "sigungu_code": e.get("sigungu_code"),
        "pnu": e.get("pnu"),
        "lat": e.get("lat"),
        "lon": e.get("lon"),
        "kakao_map_url": (
            f"https://map.kakao.com/link/map/{e.get('label') or e.get('road_address')},{e.get('lat')},{e.get('lon')}"
            if e.get("lat") and e.get("lon") else None
        ),
        "resolution_mode": "local_gazetteer",
        "source": LOCAL_SOURCE_GAZETTEER,
        "notes": [
            "카카오 로컬 API 를 호출하지 않고, 저장소에 등록된 주소 사전 값을 그대로 씁니다.",
            f"지번 대조: {src.get('지번대조', '기록 없음')} (확인일 {src.get('확인일', '기록 없음')})",
            "좌표·지번의 최종 확인은 토지이음(eum.go.kr) 또는 건축물대장에서 하세요.",
        ],
    }
    return {
        "status": "ok",
        "query": address.strip(),
        "candidates": [cand],
        "chosen": cand,
        "resolution_mode": "local_gazetteer",
        "pnu_note": "PNU = 법정동코드(10) + 산여부(1) + 본번(4) + 부번(4) = 19자리",
        "source": LOCAL_SOURCE_GAZETTEER,
        "limitations": [
            "카카오 REST API 키가 없어 등록된 주소만 이 방식으로 해석합니다.",
            "등록되지 않은 주소는 '동 + 지번' 형태로 입력하면 법정동코드표로 PNU 를 만들 수 있습니다.",
        ],
    }


def _is_hangul(ch: str) -> bool:
    return bool(ch) and "가" <= ch <= "힣"


def _occurs(q: str, token: str, anchor: str) -> bool:
    """q 안에서 token 이 '단어'로 나타나는지.

    - 뒤 글자가 한글이면 다른 단어의 일부다('천동' ⊂ '신천동').
    - 앞 글자가 한글이면 시군구 이름 바로 뒤일 때만 인정한다('송파구석촌동').
    """
    p = _norm(token)
    if not p:
        return False
    a = _norm(anchor)
    i = q.find(p)
    while i != -1:
        before = q[i - 1] if i > 0 else ""
        after = q[i + len(p)] if i + len(p) < len(q) else ""
        if not _is_hangul(after) and (not _is_hangul(before) or (a and q[:i].endswith(a))):
            return True
        i = q.find(p, i + 1)
    return False


def _find_dong(address: str, settings: Settings) -> list[DongHit]:
    codes = _load_codes(_codes_path(settings))
    if not codes:
        return []
    q = _norm(address)
    hits: list[DongHit] = []
    prefix_hits: list[DongHit] = []
    for full, code in codes.items():
        parts = full.split()
        if len(parts) < 3:
            continue  # 시도·시군구 단위는 동이 아니다
        sido, sgg, dong = parts[0], " ".join(parts[1:-1]), parts[-1]
        short_sido = next((k for k, v in SIDO_ALIASES.items() if v == sido), sido[:2])
        has_sido = _norm(short_sido) in q or _norm(sido) in q
        has_sgg = bool(sgg) and _norm(sgg) in q
        if has_sido:
            score = 2 if has_sgg else 1
            if not has_sgg and " " in sgg:  # '수원시 장안구' 같은 복합 시군구는 마지막 토큰만 봐도 인정
                score = 1 if _norm(sgg.split()[-1]) in q else 0
                if score == 0:
                    continue
        else:
            score = 0  # 시도가 없는 입력(예: '잠실동 40-1')은 후보가 하나뿐일 때만 인정
        if _occurs(q, dong, sgg):
            hits.append(DongHit(full, code, score))
        elif has_sido and has_sgg and _norm(dong).startswith(_norm_dong_stem(q, sgg, dong)) and _norm_dong_stem(q, sgg, dong):
            prefix_hits.append(DongHit(full, code, score))
    hits.sort(key=lambda h: (h.score, len(_norm(h.full_name))), reverse=True)
    if not hits and prefix_hits:
        prefix_hits.sort(key=lambda h: len(_norm(h.full_name)))
        return prefix_hits
    return hits


def _norm_dong_stem(q: str, sgg: str, dong: str) -> str:
    """'서울 중구 명동 1' → '명동'(법정동 '명동1가'의 앞부분). 없으면 ''."""
    a = _norm(sgg)
    i = q.find(a) if a else -1
    if i < 0:
        return ""
    rest = q[i + len(a):]
    m = re.match(r"([가-힣]{2,6}?)(?:동|가|리)?(?:\d|$)", rest)
    if not m:
        return ""
    stem = m.group(1)
    return stem if dong.startswith(stem) else ""


def _looks_like_building_no(tail: str, m: re.Match[str]) -> bool:
    """'테헤란로 152' 의 152 는 건물번호이지 지번이 아니다 — 바로 앞이 로/길 인지 본다."""
    return bool(re.search(r"(로|길)\s*$", tail[: m.start()]))


def _match_sigungu(address: str, settings: Settings) -> dict[str, str] | None:
    """동까지는 몰라도 시군구는 알아볼 수 있는지(예: '서울 송파구 백제고분로34길 36')."""
    codes = _load_codes(_codes_path(settings))
    q = _norm(address)
    best: tuple[int, str, str] | None = None
    for full, code in codes.items():
        parts = full.split()
        if len(parts) != 2:
            continue
        sido, sgg = parts
        short = next((k for k, v in SIDO_ALIASES.items() if v == sido), sido[:2])
        if _norm(sgg) not in q:
            continue
        if _norm(short) not in q and _norm(sido) not in q:
            continue
        if best is None or len(_norm(sgg)) > best[0]:
            best = (len(_norm(sgg)), full, code)
    if not best:
        return None
    return {"full_name": best[1], "code": best[2]}


def resolve_local_address(address: str, settings: Settings | None = None) -> dict[str, Any] | None:
    """로컬 자료로만 주소를 해석한다. 아무것도 못 찾으면 None."""
    s = settings or get_settings()
    q = address.strip()

    found = _match_gazetteer(q, s)
    if found:
        return found

    dongs = _find_dong(q, s)
    if not dongs:
        sgg = _match_sigungu(q, s)
        if not sgg:
            return None
        return {
            "status": "ok",
            "query": q,
            "resolution_mode": "local_table",
            "source": LOCAL_SOURCE_TABLE,
            "region": sgg["full_name"],
            "sigungu_code": sgg["code"][:5],
            "candidates": [{
                "address_name": q,
                "region": sgg["full_name"],
                "b_code_법정동코드": sgg["code"],
                "sigungu_code": sgg["code"][:5],
                "pnu": None,
                "resolution_mode": "local_table",
                "source": LOCAL_SOURCE_TABLE,
            }],
            "chosen": None,
            "missing": ["법정동(동)", "지번"],
            "message": "시군구까지만 확인했고, 법정동(동)과 번지가 없어 PNU 를 만들지 못했습니다.",
            "next_steps": [
                "'동 + 번지'로 알려 주세요(예: '석촌동 220-2').",
                "지번은 토지이음(eum.go.kr) 또는 건축물대장에서 확인할 수 있습니다.",
            ],
        }
    top_score = dongs[0].score
    dongs = [d for d in dongs if d.score == top_score]
    if len(dongs) > 1:
        exact = [d for d in dongs if _norm(d.full_name) in _norm(q)]
        if exact:
            dongs = exact
    if len(dongs) > 1:
        return {
            "status": "ambiguous",
            "query": q,
            "candidates": [{"dong": d.full_name, "b_code_법정동코드": d.code} for d in dongs[:8]],
            "message": (
                "같은 이름의 법정동이 여러 곳입니다. 시군구까지 함께 입력해 주세요."
                if top_score == 0
                else "같은 이름의 법정동이 여러 곳입니다. 주소를 더 구체적으로 입력해 주세요."
            ),
            "source": LOCAL_SOURCE_TABLE,
        }

    dong = dongs[0]
    dong_name = dong.full_name.split()[-1]
    tail = q.split(dong_name, 1)[-1] if dong_name in q else q
    road_m = ROAD_RE.search(tail)
    jibun_m = JIBUN_RE.search(tail)
    has_jibun = bool(jibun_m) and not _looks_like_building_no(tail, jibun_m)

    base = {
        "query": q,
        "region": dong.full_name,
        "b_code_법정동코드": dong.code,
        "sigungu_code": dong.code[:5],
        "resolution_mode": "local_table",
        "source": LOCAL_SOURCE_TABLE,
    }

    if not has_jibun:
        missing = ["지번"] if road_m else ["번지"]
        msg = (
            "법정동은 확인했지만 도로명주소만으로는 지번을 알 수 없어 PNU 를 만들지 못했습니다."
            if road_m
            else "법정동만 확인했고 번지가 없어 PNU 를 만들지 못했습니다."
        )
        cand = {
            "address_name": q,
            "address_type": "ROAD" if road_m else "JIBUN",
            "road_address": q if road_m else None,
            "jibun_address": None,
            **{k: base[k] for k in ("region", "b_code_법정동코드", "sigungu_code", "resolution_mode", "source")},
            "pnu": None,
            "lat": None,
            "lon": None,
        }
        return {
            "status": "ok",
            **{k: base[k] for k in ("query", "source", "resolution_mode")},
            "candidates": [cand],
            "chosen": None,
            "missing": missing,
            "message": msg,
            "next_steps": [
                "지번 주소를 함께 입력해 주세요(예: '석촌동 220-2').",
                "지번은 토지이음(eum.go.kr) 또는 건축물대장에서 확인할 수 있습니다.",
            ],
        }

    mountain = bool(jibun_m.group(1))
    main_no = int(jibun_m.group(2))
    sub_no = int(jibun_m.group(3) or 0)
    pnu = f"{dong.code}{'1' if mountain else '0'}{main_no:04d}{sub_no:04d}"
    jibun_address = f"{dong.full_name} {'산' if mountain else ''}{main_no}" + (f"-{sub_no}" if sub_no else "")
    cand = {
        "address_name": jibun_address,
        "address_type": "JIBUN",
        "jibun_address": jibun_address,
        "road_address": None,
        **{k: base[k] for k in ("region", "b_code_법정동코드", "sigungu_code", "resolution_mode", "source")},
        "mountain_yn": "Y" if mountain else "N",
        "main_address_no": str(main_no),
        "sub_address_no": str(sub_no) if sub_no else "",
        "pnu": pnu,
        "lat": None,
        "lon": None,
        "notes": [
            "외부 API 를 호출하지 않았습니다. 법정동코드는 행정안전부 행정표준코드 자료를 씁니다.",
            "좌표는 제공하지 않습니다(지오코딩 키 없음). 위치 확인은 카카오맵·토지이음에서 하세요.",
            "번지가 그 주소의 지번인지 최종 확인은 토지이음·건축물대장에서 하세요.",
        ],
    }
    return {
        "status": "ok",
        **{k: base[k] for k in ("query", "source", "resolution_mode")},
        "candidates": [cand],
        "chosen": cand,
        "pnu_note": "PNU = 법정동코드(10) + 산여부(1) + 본번(4) + 부번(4) = 19자리",
        "limitations": ["좌표·도로명주소는 제공하지 않습니다(지오코딩 키 없음)."],
    }
