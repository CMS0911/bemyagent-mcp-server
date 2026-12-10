"""테스트: 판정 엔진·도구·임포터·비밀값 미포함.

실행:
    cd mcp-server
    PYTHONPATH=src python -m pytest tests -q
"""

from __future__ import annotations

import asyncio
import json
import re
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import pytest

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE / "src"))

from jeondanseo import engine  # noqa: E402
from jeondanseo.config import Settings  # noqa: E402
from jeondanseo.data_index import RuleStore  # noqa: E402
from jeondanseo.tools import (  # noqa: E402
    check_act_permission,
    cite_law,
    draft_lease_clause,
    get_land_use,
    get_license_requirements,
    resolve_address,
)

STORE = RuleStore()
NO_KEYS = replace(Settings(), kakao_key="", vworld_key="", data_go_kr_key="", law_mcp_enabled=False)


# ── 규칙표 로딩 ────────────────────────────────────────────────
def test_rule_tables_load_and_validate():
    assert STORE.act_permission["schema_version"] == "1.0"
    ids = [r["rule_id"] for r in STORE.act_permission["rules"]]
    assert len(ids) == len(set(ids)), "rule_id 중복"
    for rule in STORE.act_permission["rules"]:
        assert rule["verdict"] in {"가능", "조건부", "불가"}
        assert rule["basis"].get("excerpt")


def test_ucode_table_resolves_names():
    assert STORE.ucode_name("UQA122") == "제2종일반주거지역"
    assert STORE.ucode_name("UQA121") == "제1종일반주거지역"
    assert STORE.ucode_name("UQA430") == "자연녹지지역"
    assert STORE.ucode_name("ZZZ999") is None


def test_industry_alias_lookup():
    found = STORE.find_industry("카페")
    assert found is not None and found[0] == "휴게음식점"
    found2 = STORE.find_industry("헤어샵")
    assert found2 is not None and found2[0] == "미용원"
    assert STORE.find_industry("우주정거장") is None


# ── 판정 ──────────────────────────────────────────────────────
def test_area_gates_building_use_for_cafe():
    # 250㎡ → 제1종 근린생활시설 → 제2종일반주거지역에서 '가능'
    small = engine.evaluate(STORE, ucodes=["UQA122"], industry="카페", area_m2=250)
    assert small["verdict"] == "가능"
    assert small["findings"][0]["rule_id"] == "NLP-S5-1-다"

    # 400㎡ → 제2종 근린생활시설 → '조건부'(조례 확인)
    big = engine.evaluate(STORE, ucodes=["UQA122"], industry="카페", area_m2=400)
    assert big["verdict"] == "조건부"
    assert big["findings"][0]["rule_id"] == "NLP-S5-2-가"
    assert any("조례" in c for f in big["findings"] for c in f["conditions"])


def test_area_unknown_reports_requirement_and_is_conservative():
    out = engine.evaluate(STORE, ucodes=["UQA122"], industry="휴게음식점")
    assert out["verdict"] == "조건부"  # 후보 중 더 보수적인 쪽
    assert any("면적" in r for r in out["requires"])
    assert len(out["findings"]) == 2


def test_worst_case_across_ucodes():
    out = engine.evaluate(STORE, ucodes=["UQA122", "UQA121"], industry="일반음식점")
    verdicts = {f["verdict"] for f in out["findings"]}
    assert verdicts == {"조건부"}
    assert out["verdict"] == "조건부"


def test_unknown_ucode_returns_undecidable():
    out = engine.evaluate(STORE, ucodes=["UQA430"], industry="카페", area_m2=100)
    assert out["verdict"] == "판정불가"
    assert out["findings"][0]["rule_id"] is None
    assert out["next_steps"]


def test_unknown_industry_returns_undecidable():
    out = engine.evaluate(STORE, ucodes=["UQA122"], industry="로켓발사장")
    assert out["verdict"] == "판정불가"
    assert "업종" in out["verdict_reason"]


def test_deterministic_same_input_same_output():
    a = engine.evaluate(STORE, ucodes=["UQA122"], industry="카페", area_m2=400, sigungu_code="11710")
    b = engine.evaluate(STORE, ucodes=["UQA122"], industry="카페", area_m2=400, sigungu_code="11710")
    assert json.dumps(a, ensure_ascii=False, sort_keys=True) == json.dumps(b, ensure_ascii=False, sort_keys=True)


# ── 특약 초안 ─────────────────────────────────────────────────
def test_draft_clause_uses_rule_id_and_checklist():
    diag = engine.evaluate(STORE, ucodes=["UQA122"], industry="카페", area_m2=400, address="서울 송파구 ○○로 1")
    out = engine.draft_clauses(STORE, diag)
    text = " ".join(c["text"] for c in out["clauses"])
    assert "NLP-S5-2-가" in text
    assert "휴게음식점" in text
    assert len(out["clauses"]) >= 3
    assert any(item["id"] == "K0" for item in out["checklist"])  # 조건부면 조례 확인이 맨 앞
    assert out["disclaimer"]


def test_draft_clause_for_undecidable_says_hold():
    diag = engine.evaluate(STORE, ucodes=["UQA430"], industry="카페")
    out = engine.draft_clauses(STORE, diag)
    assert any("보류" in c["text"] for c in out["clauses"])


# ── 도구 래퍼 ─────────────────────────────────────────────────
def test_tools_report_unconfigured_without_keys():
    # 도로명주소만으로는 지번을 알 수 없다 → 로컬 표로 시군구까지 확인하고 지번을 요청한다
    r = resolve_address("서울 송파구 백제고분로34길 36", settings=NO_KEYS)
    assert r["status"] == "ok"
    assert r["chosen"] is None and r["missing"] == ["법정동(동)", "지번"]
    assert "외부 API 미호출" in r["source"]

    g = get_land_use("1171010400100010000", settings=NO_KEYS)
    assert g["status"] == "unconfigured"
    assert "용도지역 이름을 알고 있으면" in " ".join(g["next_steps"])
    assert g["pnu_parts"]["법정동코드"] == "1171010400"

    bad = get_land_use("123", settings=NO_KEYS)
    assert bad["status"] == "invalid_input"

    c = cite_law("식품위생법", "37", settings=NO_KEYS)
    assert c["status"] == "disabled"


def test_resolve_address_falls_back_to_local_tables():
    """키가 없어도 시연 주소는 로컬 사전·법정동코드표로 PNU 까지 만든다."""
    gaz = resolve_address("서울 송파구 올림픽로 300", settings=NO_KEYS)
    assert gaz["status"] == "ok"
    assert gaz["chosen"]["pnu"] == "1171010200000290000"
    assert gaz["chosen"]["resolution_mode"] == "local_gazetteer"
    assert "외부 API 미호출" in gaz["chosen"]["source"]

    jibun = resolve_address("서울 송파구 석촌동 220-2", settings=NO_KEYS)
    assert jibun["status"] == "ok"
    assert jibun["chosen"]["pnu"] == "1171010500002200002"
    assert jibun["chosen"]["resolution_mode"] == "local_table"
    assert jibun["chosen"]["sigungu_code"] == "11710"

    unknown = resolve_address("우주정거장 1", settings=NO_KEYS)
    assert unknown["status"] == "not_found" and unknown["next_steps"]


def test_check_act_permission_accepts_ucode_names():
    out = check_act_permission(["제2종일반주거지역"], "카페", area_m2=250, settings=NO_KEYS)
    assert out["status"] == "ok" and out["verdict"] == "가능"
    assert out["findings"][0]["ucode"] == "UQA122"
    # '일반주거지역'은 그 자체가 코드표에 있는 상위 구분(UQA120) → 규칙이 없으므로 판정불가
    vague = check_act_permission(["일반주거지역"], "카페", settings=NO_KEYS)
    assert vague["status"] == "ok" and vague["verdict"] == "판정불가"


def test_check_act_permission_wrapper_marks_api_crosscheck():
    out = check_act_permission(["UQA122"], "카페", area_m2=400, sigungu_code="11710", settings=NO_KEYS)
    assert out["status"] == "ok"
    assert out["verdict"] == "조건부"
    assert out["api_crosscheck"]["status"] == "unconfigured"


def test_check_act_permission_accepts_csv_string():
    out = check_act_permission("UQA122;UQA121", "카페", area_m2=250, settings=NO_KEYS)
    assert out["status"] == "ok"
    assert {f["ucode"] for f in out["findings"]} == {"UQA122", "UQA121"}


def test_license_requirements_have_law_basis():
    out = get_license_requirements("카페")
    assert out["status"] == "ok"
    assert out["required"][0]["law"].startswith("식품위생법 제37조")


def test_draft_tool_without_diagnosis_requires_inputs():
    out = draft_lease_clause(settings=NO_KEYS)
    assert out["status"] == "invalid_input"


# ── 임포터(합성 픽스처) ───────────────────────────────────────
def test_importer_parses_8_columns(tmp_path):
    sys.path.insert(0, str(BASE / "scripts"))
    import import_act_permission_file as imp  # type: ignore

    fixture = BASE / "tests" / "fixtures" / "act_permission_sample.csv"
    ucodes = imp.load_ucode_by_name(BASE / "data" / "ucode_지역지구코드_00316.json")
    result = imp.build_rules(
        imp.iter_rows(fixture),
        land_use_filter={"휴게음식점", "일반음식점"},
        ucode_by_name=ucodes,
        source_file=fixture.name,
    )
    assert result["stats"]["전체행"] == 6
    assert result["stats"]["가능여부해석불가"] == 1
    assert result["stats"]["중복키"] == 1
    assert result["unlinked_ucode_names"].get("존재하지않는지구명") == 1
    keys = {(r["sigungu_code"], r["ucode"], r["building_use"]) for r in result["rules"]}
    assert ("11710", "UQA122", "휴게음식점") in keys
    assert ("11710", "UQA122", "일반음식점") in keys
    hop = [r for r in result["rules"] if r["building_use"] == "휴게음식점" and r["ucode"] == "UQA122"][0]
    assert len(hop["conditions"]) == 2  # 중복 행의 조건도 합쳐짐
    assert hop["basis"]["law"].endswith("[별표 5]")


def test_importer_cli_validate_only():
    fixture = BASE / "tests" / "fixtures" / "act_permission_sample.csv"
    proc = subprocess.run(
        [sys.executable, str(BASE / "scripts" / "import_act_permission_file.py"), "--input", str(fixture), "--validate-only"],
        capture_output=True,
        text=True,
        check=True,
    )
    payload = json.loads(proc.stdout)
    assert payload["rows_scanned"] == 6
    assert payload["sample"][0][1][0] == "11710"


# ── MCP 서버 등록 ─────────────────────────────────────────────
def test_server_registers_six_tools():
    from jeondanseo.server import build_server

    server = build_server()
    tools = asyncio.run(server.list_tools())
    names = {t.name for t in tools}
    assert names == {
        "resolve_address",
        "get_land_use",
        "check_act_permission",
        "get_license_requirements",
        "draft_lease_clause",
        "cite_law",
    }
    for t in tools:
        assert t.description


def test_server_tool_call_roundtrip(monkeypatch):
    from jeondanseo.server import build_server

    # 도구 호출이 실제로 응답을 만드는지(키 없는 상태)
    server = build_server()
    result = asyncio.run(server.call_tool("check_act_permission", {"ucodes": ["UQA122"], "industry": "카페", "area_m2": 250}))
    text = json.dumps(result if isinstance(result, (dict, list)) else str(result), ensure_ascii=False)
    assert "가능" in text


# ── 비밀값 하드코딩 금지 ──────────────────────────────────────
def test_no_secrets_committed():
    suspicious = re.compile(r"(KAKAO_REST_API_KEY|VWORLD_API_KEY|DATA_GO_KR_SERVICE_KEY)[ \t]*=[ \t]*[^\s#]{8,}")
    offenders = []
    for path in BASE.rglob("*"):
        if path.is_dir() or path.name == ".env":
            continue
        if path.suffix.lower() in {".png", ".zip", ".xlsx", ".hwp"}:
            continue
        if "__pycache__" in path.parts:
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        for m in suspicious.finditer(text):
            line = text[max(0, m.start() - 60) : m.end()]
            if ".env.example" in str(path) and "=#" in line:
                continue
            if m.group(0).strip().endswith("="):
                continue
            offenders.append(f"{path.name}: {m.group(0)[:40]}")
    assert not offenders, offenders
    assert not (BASE / ".env").exists(), ".env 는 저장소에 커밋하지 않는다"


def test_env_example_lists_all_keys():
    text = (BASE / ".env.example").read_text(encoding="utf-8")
    for key in ("KAKAO_REST_API_KEY", "VWORLD_API_KEY", "DATA_GO_KR_SERVICE_KEY", "LAW_MCP_URL", "MCP_PORT"):
        assert f"{key}=" in text
