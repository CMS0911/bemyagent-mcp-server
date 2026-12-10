"""MCP 도구 6개의 실제 구현.

각 함수는 JSON 직렬화 가능한 dict 를 돌려준다. 모든 결과에는
- status (ok / unconfigured / not_found / error / invalid_input)
- source 와 기준일
이 함께 담긴다. 도구가 반환하지 않은 사실은 문장으로 만들지 않는다.
"""

from __future__ import annotations

from typing import Any

from . import engine
from .clients import kakao_resolve_address, law_mcp_call, luris_act_permission, vworld_land_use
from .config import Settings, get_settings
from .data_index import RuleStore, get_store
from .local_address import resolve_local_address

MAX_UCODES = 10


def _store(store: RuleStore | None = None) -> RuleStore:
    return store or get_store()


# ── 1. resolve_address ────────────────────────────────────────
def resolve_address(address: str, *, settings: Settings | None = None) -> dict[str, Any]:
    """카카오 로컬 API 우선, 실패하면 로컬 자료(주소 사전·법정동코드표)로 해석.

    로컬로 해석한 경우 source/resolution_mode 에 '외부 API 미호출'을 명시한다.
    """
    s = settings or get_settings()
    if not address or not address.strip():
        return {"status": "invalid_input", "message": "주소 문자열이 필요합니다."}

    result = kakao_resolve_address(address.strip(), s)
    kakao_status = result.get("status")
    if kakao_status != "ok":
        local = resolve_local_address(address.strip(), s)
        if local is not None:
            if kakao_status == "unconfigured":
                local["kakao_note"] = "카카오 REST API 키가 없어 로컬 자료로 해석했습니다(외부 주소 API 호출 없음)."
            else:
                local["kakao_note"] = f"카카오 로컬 API 응답이 '{kakao_status}' 이어서 로컬 자료로 해석했습니다."
            local["kakao_status"] = kakao_status
            local["tool"] = "resolve_address"
            local.setdefault("next_steps", [])
            chosen = (local.get("candidates") or [{}])[0]
            if chosen.get("sigungu_code"):
                local["sigungu_code"] = chosen["sigungu_code"]
            if chosen.get("pnu"):
                local["pnu"] = chosen["pnu"]
            return local

    result["tool"] = "resolve_address"
    result.setdefault("next_steps", [])
    if result["status"] != "ok":
        result["kakao_status"] = kakao_status
        if kakao_status == "unconfigured":
            result["status"] = "not_found"
            result["message"] = (
                "카카오 로컬 API 키가 없고, 저장소의 로컬 법정동 표에서도 이 주소를 찾지 못했습니다. "
                "'동 + 번지'(예: 서울 송파구 석촌동 220-2)로 입력하면 PNU 를 만들 수 있습니다."
            )
        result["next_steps"] = [
            "주소를 도로명 또는 지번으로 정확히 입력해 주세요.",
            "법정동(동) 이름을 함께 적어 주세요(예: 서울 송파구 석촌동 220-2).",
            "키가 없으면 PNU 없이도 용도지역 확인은 토지이음에서 할 수 있습니다: https://www.eum.go.kr",
        ]
    return result


# ── 2. get_land_use ───────────────────────────────────────────
def get_land_use(
    pnu: str,
    *,
    settings: Settings | None = None,
    store: RuleStore | None = None,
) -> dict[str, Any]:
    s = settings or get_settings()
    st = _store(store)
    if not pnu or not pnu.strip():
        return {"status": "invalid_input", "message": "PNU(19자리) 가 필요합니다.", "tool": "get_land_use"}
    pnu = pnu.strip()
    if len(pnu) != 19 or not pnu.isdigit():
        return {
            "status": "invalid_input",
            "message": "PNU 는 법정동코드(10)+산여부(1)+본번(4)+부번(4) 19자리 숫자입니다.",
            "tool": "get_land_use",
        }

    result = vworld_land_use(pnu, s)
    # 코드→이름 해석은 키 없이도 가능한 부분
    for item in result.get("items", []):
        if item.get("ucode") and not item.get("name"):
            item["name"] = st.ucode_name(item["ucode"])
    result.update({"tool": "get_land_use", "pnu": pnu, "pnu_parts": _split_pnu(pnu)})
    if result["status"] != "ok":
        result.setdefault("next_steps", ["토지이음 토지이용계획 열람에서 직접 확인: https://www.eum.go.kr"])
        result["next_steps"] = list(result["next_steps"]) + [
            "용도지역 이름을 알고 있으면 check_act_permission 에 그대로 넣어도 됩니다(예: ucodes=[\"제2종일반주거지역\"]).",
        ]
    return result


def _split_pnu(pnu: str) -> dict[str, str]:
    return {
        "법정동코드": pnu[:10],
        "산여부": "산" if pnu[10] == "1" else "대지",
        "본번": str(int(pnu[11:15])),
        "부번": str(int(pnu[15:19])),
    }


# ── 3. check_act_permission ───────────────────────────────────
def check_act_permission(
    ucodes: list[str],
    industry: str,
    *,
    sigungu_code: str | None = None,
    area_m2: float | None = None,
    address: str | None = None,
    settings: Settings | None = None,
    store: RuleStore | None = None,
) -> dict[str, Any]:
    s = settings or get_settings()
    st = _store(store)

    if isinstance(ucodes, str):
        ucodes = [u.strip() for u in ucodes.replace(";", ",").split(",") if u.strip()]
    if not ucodes:
        return {"status": "invalid_input", "message": "용도지역 코드(ucode) 목록이 필요합니다.", "tool": "check_act_permission"}
    # 코드 대신 이름('제2종일반주거지역')으로 와도 받는다 — 키 없이 대화로 이어갈 수 있게.
    resolved, unknown = st.resolve_ucode_tokens([str(u) for u in ucodes])
    if unknown and not resolved:
        return {
            "status": "invalid_input",
            "message": "용도지역 코드·이름을 알아보지 못했습니다: " + ", ".join(unknown),
            "tool": "check_act_permission",
            "next_steps": ["'제2종일반주거지역'처럼 용도지역 이름으로 알려 주세요."],
        }
    ucodes = resolved or ucodes
    if len(ucodes) > MAX_UCODES:
        return {
            "status": "invalid_input",
            "message": f"한 번에 최대 {MAX_UCODES}개까지 판정합니다.",
            "tool": "check_act_permission",
        }

    diagnosis = engine.evaluate(
        st,
        ucodes=ucodes,
        industry=industry,
        sigungu_code=sigungu_code,
        area_m2=area_m2,
        address=address,
    )

    # 신선도 확인: 서비스키가 있으면 규정 API 결과를 '참고'로 덧붙인다(판정은 로컬 규칙이 기준).
    if s.data_go_kr_key and sigungu_code:
        api = luris_act_permission(sigungu_code, ucodes, industry, s)
        diagnosis["api_crosscheck"] = {
            "status": api.get("status"),
            "message": api.get("message"),
            "items": api.get("items", [])[:3] if api.get("status") == "ok" else [],
            "note": "판정 자체는 규칙표(rule_id)가 기준입니다. 이 값은 시점 확인용입니다.",
        }
    else:
        diagnosis["api_crosscheck"] = {
            "status": "unconfigured" if not s.data_go_kr_key else "skipped",
            "note": "공공데이터포털 서비스키가 없거나 시군구 코드가 없어 API 대조를 생략했습니다. 판정은 규칙표 기준입니다.",
        }

    diagnosis["tool"] = "check_act_permission"
    diagnosis["status"] = "ok"
    return diagnosis


# ── 4. get_license_requirements ───────────────────────────────
def get_license_requirements(
    industry: str,
    *,
    sigungu_code: str | None = None,
    store: RuleStore | None = None,
) -> dict[str, Any]:
    st = _store(store)
    found = st.find_industry(industry)
    if found is None:
        return {
            "status": "not_found",
            "message": "업종 매핑표에 없는 업종입니다.",
            "tool": "get_license_requirements",
            "next_steps": ["관할 시군구 인허가 담당 부서에 문의하세요."],
        }
    key, item = found
    rules = st.license_rules.get("licenses", {}).get(key) or {}
    required = rules.get("required", [])
    return {
        "status": "ok",
        "tool": "get_license_requirements",
        "industry": key,
        "sigungu_code": sigungu_code,
        "required": required,
        "documents_status": "확인 필요" if any(r.get("documents_status") == "확인 필요" for r in required) else "n/a",
        "note": rules.get("note"),
        "authority_hint": "관할 시장·군수·구청장 소속 부서(위생·인허가 담당). 정확한 부서명·연락처는 시군구별로 다르므로 확인이 필요합니다.",
        "next_steps": [
            "관할 시군구청 대표번호로 담당 부서를 확인하고 영업신고 구비서류를 문의하세요.",
            "인허가 전에 건축물대장 용도와 시설기준 충족 여부를 먼저 확인하세요.",
        ],
        "source": st.license_rules.get("sources", []),
        "data_status": {"갱신일": st.license_rules.get("updated_at")},
    }


# ── 5. draft_lease_clause ────────────────────────────────────
def draft_lease_clause(
    *,
    diagnosis: dict[str, Any] | None = None,
    ucodes: list[str] | None = None,
    industry: str | None = None,
    sigungu_code: str | None = None,
    area_m2: float | None = None,
    address: str | None = None,
    settings: Settings | None = None,
    store: RuleStore | None = None,
) -> dict[str, Any]:
    st = _store(store)
    if diagnosis is None:
        if not ucodes or not industry:
            return {
                "status": "invalid_input",
                "message": "진단 결과(diagnosis) 또는 (ucodes, industry) 가 필요합니다.",
                "tool": "draft_lease_clause",
            }
        diagnosis = engine.evaluate(
            st, ucodes=ucodes, industry=industry, sigungu_code=sigungu_code, area_m2=area_m2, address=address
        )
    result = engine.draft_clauses(st, diagnosis)
    result["status"] = "ok"
    result["tool"] = "draft_lease_clause"
    return result


# ── 6. cite_law ──────────────────────────────────────────────
def cite_law(
    law_name: str,
    article_no: str,
    *,
    branch: str | None = None,
    settings: Settings | None = None,
) -> dict[str, Any]:
    s = settings or get_settings()
    if not law_name:
        return {"status": "invalid_input", "message": "법령명이 필요합니다.", "tool": "cite_law"}
    args: dict[str, Any] = {"law_name": law_name, "no": str(article_no)}
    if branch:
        args["branch"] = str(branch)
    out = law_mcp_call("get_article", args, s)
    out["tool"] = "cite_law"
    out["request"] = {"law_name": law_name, "article_no": str(article_no), "branch": branch}
    if out["status"] != "ok":
        out.setdefault("next_steps", ["국가법령정보센터에서 직접 확인: https://www.law.go.kr"])
    return out


TOOL_SPECS = [
    {
        "name": "resolve_address",
        "fn": resolve_address,
        "summary": "주소 문자열을 정규화하고 지번·법정동코드·좌표·PNU(19자리)와 카카오맵 링크를 돌려준다.",
    },
    {
        "name": "get_land_use",
        "fn": get_land_use,
        "summary": "PNU로 해당 필지의 용도지역·지구·구역(지역지구 코드와 명칭)을 조회한다.",
    },
    {
        "name": "check_act_permission",
        "fn": check_act_permission,
        "summary": "용도지역 코드와 업종으로 가능/조건부/불가를 판정하고, 적용 규칙 ID와 조문 근거를 함께 돌려준다.",
    },
    {
        "name": "get_license_requirements",
        "fn": get_license_requirements,
        "summary": "업종에 필요한 인허가(법령 근거)와 관할 부서 안내를 돌려준다.",
    },
    {
        "name": "draft_lease_clause",
        "fn": draft_lease_clause,
        "summary": "진단 결과로 계약 특약 초안 3~5개와 계약 전 확인 체크리스트를 만든다.",
    },
    {
        "name": "cite_law",
        "fn": cite_law,
        "summary": "법령 조문 원문을 국가법령정보에서 그대로 인용한다(로그인·키 불필요).",
    },
]
