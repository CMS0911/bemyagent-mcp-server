"""판정 엔진.

설계 원칙(기획서 3.4절)
1. 판정은 규칙표와 코드표가 한다. 이 모듈은 LLM을 쓰지 않으며 같은 입력에 같은 출력을 낸다.
2. 근거 없는 값을 만들지 않는다. 규칙이 없으면 "판정 불가 + 확인 방법"을 돌려준다.
3. 모든 판정은 rule_id → 조문 → 데이터 순으로 역추적된다.
4. 데이터 기준일과 출처를 항상 함께 돌려준다.
"""

from __future__ import annotations

from typing import Any, Iterable

from .data_index import RuleHit, RuleStore

VERDICT_ORDER = {"가능": 1, "조건부": 2, "불가": 3}
UNKNOWN = "판정불가"


def _worst(verdicts: Iterable[str]) -> str:
    """보수적 판정: 불가 > 조건부 > 가능. 하나라도 불가면 불가."""
    known = [v for v in verdicts if v in VERDICT_ORDER]
    if not known:
        return UNKNOWN
    return max(known, key=lambda v: VERDICT_ORDER[v])


def _pick_building_uses(industry_item: dict[str, Any], area_m2: float | None) -> tuple[list[dict[str, Any]], list[str]]:
    """면적 조건으로 적용 가능한 건축물 용도 후보를 고른다.

    면적이 없고 후보가 여럿이면 후보를 모두 돌려주고 '면적 확인 필요'를 남긴다.
    """
    uses = industry_item.get("building_uses", [])
    if not uses:
        return [], ["업종 매핑에 건축물 용도가 없습니다"]
    if area_m2 is None:
        notes = ["바닥면적 미입력 — 면적 기준으로 건축물 용도가 갈리는 업종입니다"] if len(uses) > 1 else []
        return list(uses), notes

    matched: list[dict[str, Any]] = []
    for use in uses:
        cond = use.get("area_condition") or {}
        lo = cond.get("min_exclusive_m2")
        hi = cond.get("max_exclusive_m2")
        if lo is not None and not (area_m2 > lo):
            continue
        if hi is not None and not (area_m2 < hi):
            continue
        matched.append(use)
    if not matched:
        return [], [f"입력한 바닥면적({area_m2}㎡)에 맞는 건축물 용도가 업종 매핑에 없습니다"]
    return matched, []


def evaluate(
    store: RuleStore,
    *,
    ucodes: list[str],
    industry: str,
    sigungu_code: str | None = None,
    area_m2: float | None = None,
    address: str | None = None,
) -> dict[str, Any]:
    """용도지역 코드 목록과 업종으로 행위제한을 판정한다."""
    findings: list[dict[str, Any]] = []
    requires: list[str] = []
    unresolved: list[str] = []

    found = store.find_industry(industry)
    if found is None:
        return {
            "schema": "jeondanseo.diagnosis/1",
            "input": {
                "address": address,
                "sigungu_code": sigungu_code,
                "ucodes": ucodes,
                "industry": industry,
                "area_m2": area_m2,
            },
            "verdict": UNKNOWN,
            "verdict_reason": "업종 매핑표에 없는 업종입니다.",
            "findings": [],
            "requires": ["업종을 건축물 용도로 변환할 근거 필요"],
            "next_steps": [
                "관할 시군구 도시계획·건축 부서에 해당 업종의 건축물 용도와 행위제한을 문의하세요.",
                "업종 매핑표(rules/industry_map.json)에 근거와 함께 추가한 뒤 다시 진단하세요.",
            ],
            "data_status": store.rule_table_meta(),
        }
    industry_key, industry_item = found
    uses, area_notes = _pick_building_uses(industry_item, area_m2)
    requires.extend(area_notes)

    for ucode in ucodes:
        ucode_name = store.ucode_name(ucode)
        if ucode_name is None:
            unresolved.append(ucode)
            continue
        if not uses:
            findings.append(
                {
                    "ucode": ucode,
                    "ucode_name": ucode_name,
                    "building_use": None,
                    "verdict": UNKNOWN,
                    "rule_id": None,
                    "basis": None,
                    "conditions": [],
                    "note": "적용할 건축물 용도를 정하지 못했습니다.",
                }
            )
            continue
        for use in uses:
            hit: RuleHit | None = store.lookup_act_rule(sigungu_code, ucode, use["use"])
            if hit is None:
                findings.append(
                    {
                        "ucode": ucode,
                        "ucode_name": ucode_name,
                        "building_use": use["use"],
                        "building_use_article": use.get("article"),
                        "verdict": UNKNOWN,
                        "rule_id": None,
                        "basis": None,
                        "conditions": [],
                        "note": "이 용도지역·건축물 용도 조합의 규칙이 아직 규칙표에 없습니다.",
                    }
                )
                continue
            findings.append(
                {
                    "ucode": ucode,
                    "ucode_name": ucode_name,
                    "building_use": use["use"],
                    "building_use_article": use.get("article"),
                    "verdict": hit.rule["verdict"],
                    "rule_id": hit.rule_id,
                    "rule_scope": hit.scope,
                    "basis": hit.rule.get("basis"),
                    "conditions": hit.rule.get("conditions", []),
                    "note": hit.rule.get("note"),
                }
            )

    if not findings:
        return {
            "schema": "jeondanseo.diagnosis/1",
            "input": {
                "address": address,
                "sigungu_code": sigungu_code,
                "ucodes": ucodes,
                "industry": industry,
                "area_m2": area_m2,
            },
            "verdict": UNKNOWN,
            "verdict_reason": "용도지역 코드를 해석하지 못했습니다."
            + (f" (알 수 없는 코드: {', '.join(unresolved)})" if unresolved else ""),
            "findings": [],
            "requires": ["용도지역(UCODE) 확인"],
            "next_steps": [
                "토지이음 토지이용계획 열람에서 해당 필지의 용도지역·지구를 확인하세요: https://www.eum.go.kr",
            ],
            "data_status": store.rule_table_meta(),
        }

    verdict = _worst(f["verdict"] for f in findings)
    reasons = {
        "가능": "용도지역 판정 결과 건축·영업이 가능한 조합입니다.",
        "조건부": "조례 등 추가 기준을 충족해야 가능한 조합입니다.",
        "불가": "용도지역상 해당 용도가 허용되지 않습니다.",
        UNKNOWN: "판정에 필요한 규칙·데이터가 부족합니다.",
    }

    if any(f["verdict"] == "조건부" for f in findings):
        requires.append("도시·군계획조례의 해당 조항 확인")
    if any(f["verdict"] == UNKNOWN for f in findings):
        requires.append("규칙표에 없는 조합 — 관할 부서 확인")

    next_steps = []
    if verdict in ("가능", "조건부"):
        next_steps.append("건축물대장의 용도·위반건축물 여부를 확인하세요.")
    if verdict == "조건부":
        next_steps.append("관할 시군구 도시계획 부서에 조례 적용 여부를 확인하세요.")
    if verdict in ("불가", UNKNOWN):
        next_steps.append("관할 시군구 도시계획·위생 부서에 가능한 업종·용도변경 가능성을 문의하세요.")

    return {
        "schema": "jeondanseo.diagnosis/1",
        "input": {
            "address": address,
            "sigungu_code": sigungu_code,
            "ucodes": ucodes,
            "industry": industry_key,
            "area_m2": area_m2,
        },
        "verdict": verdict,
        "verdict_reason": reasons[verdict],
        "findings": findings,
        "requires": requires,
        "next_steps": next_steps,
        "data_status": store.rule_table_meta(),
        "disclaimer": "최종 판단은 관할 시군구 담당 부서의 확인을 받아야 합니다.",
    }


def draft_clauses(store: RuleStore, diagnosis: dict[str, Any]) -> dict[str, Any]:
    """진단 결과로 계약 특약 초안과 체크리스트를 만든다(템플릿 기반, 결정적)."""
    cfg = store.lease_clauses
    verdict = diagnosis.get("verdict", UNKNOWN)
    inputs = diagnosis.get("input", {})
    findings = diagnosis.get("findings", [])

    building_use = None
    ucode_name = None
    rule_id = None
    for f in findings:
        if f.get("verdict") == verdict:
            building_use = f.get("building_use")
            ucode_name = f.get("ucode_name")
            rule_id = f.get("rule_id")
            break
    if ucode_name is None and findings:
        ucode_name = findings[0].get("ucode_name")
        building_use = building_use or findings[0].get("building_use")
        rule_id = rule_id or findings[0].get("rule_id")

    variables = {
        "industry": inputs.get("industry", "해당 업종"),
        "building_use": building_use or "해당 건축물 용도",
        "ucode_name": ucode_name or "해당 용도지역",
        "address": inputs.get("address") or "목적물",
        "authority": "관할 시장·군수·구청장",
        "verdict": verdict,
        "rule_id": rule_id or "근거 미확인",
    }

    def render(tpl: dict[str, Any]) -> dict[str, Any]:
        text = tpl["text"]
        for key, value in variables.items():
            text = text.replace("{" + key + "}", str(value))
        return {"id": tpl["id"], "title": tpl["title"], "text": text}

    key = verdict if verdict in cfg["templates"] else UNKNOWN
    clauses = [render(t) for t in cfg["templates"]["공통"]]
    clauses += [render(t) for t in cfg["templates"][key]]

    checklist = [dict(item) for item in cfg.get("checklist", [])]
    if verdict == "조건부":
        checklist.insert(
            0,
            {
                "id": "K0",
                "item": "도시·군계획조례 해당 조항 확인",
                "why": "이 판정은 조례가 정하는 바에 따라 가능한 '조건부'입니다. 조례 조항을 직접 확인해야 합니다.",
            },
        )

    return {
        "schema": "jeondanseo.clauses/1",
        "verdict": verdict,
        "variables": variables,
        "clauses": clauses,
        "checklist": checklist,
        "disclaimer": cfg.get("disclaimer"),
        "data_status": diagnosis.get("data_status"),
    }
