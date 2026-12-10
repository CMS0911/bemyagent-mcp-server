"""규칙표·코드표 로더.

저장소에 커밋되는 JSON 규칙표를 읽어 인덱스를 만든다.
모든 규칙표에는 schema_version / 기준일 / 출처가 있어야 하며, 없으면 로드 시 경고를 남긴다.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

from .config import get_settings

REQUIRED_RULE_FIELDS = ("rule_id", "verdict", "basis")


class RuleTableError(RuntimeError):
    pass


@dataclass(frozen=True)
class RuleHit:
    rule: dict[str, Any]
    scope: str  # "sigungu" | "national"

    @property
    def rule_id(self) -> str:
        return self.rule["rule_id"]


def _read_json(path: Path) -> dict[str, Any]:
    if not path.exists():
        raise RuleTableError(f"규칙표 파일이 없습니다: {path}")
    with path.open(encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict):
        raise RuleTableError(f"규칙표는 JSON 객체여야 합니다: {path}")
    return data


class RuleStore:
    """규칙표 묶음. 경로를 주입할 수 있어 테스트에서 임시 규칙표를 쓸 수 있다."""

    def __init__(self, rules_dir: Path | None = None, data_dir: Path | None = None) -> None:
        s = get_settings()
        self.rules_dir = Path(rules_dir) if rules_dir else s.rules_dir
        self.data_dir = Path(data_dir) if data_dir else s.data_dir

        self.industry_map = _read_json(self.rules_dir / "industry_map.json")
        self.act_permission = _read_json(self.rules_dir / "act_permission.seed.json")
        self.license_rules = _read_json(self.rules_dir / "license_rules.json")
        self.lease_clauses = _read_json(self.rules_dir / "lease_clauses.json")
        self._ucode: dict[str, str] | None = None

        for name, table in (
            ("industry_map", self.industry_map),
            ("act_permission.seed", self.act_permission),
            ("license_rules", self.license_rules),
            ("lease_clauses", self.lease_clauses),
        ):
            if "schema_version" not in table:
                raise RuleTableError(f"{name} 규칙표에 schema_version 이 없습니다")

        self._validate_act_rules()

    # ── 검증 ─────────────────────────────────────────
    def _validate_act_rules(self) -> None:
        seen: set[str] = set()
        for rule in self.act_permission.get("rules", []):
            missing = [f for f in REQUIRED_RULE_FIELDS if f not in rule]
            if missing:
                raise RuleTableError(f"행위제한 규칙에 필수 필드 누락 {missing}: {rule}")
            if rule["verdict"] not in {"가능", "조건부", "불가"}:
                raise RuleTableError(f"verdict 값이 잘못되었습니다: {rule}")
            if rule["rule_id"] in seen:
                raise RuleTableError(f"rule_id 중복: {rule['rule_id']}")
            seen.add(rule["rule_id"])

    # ── 지역지구 코드 ─────────────────────────────────
    @property
    def ucode_index(self) -> dict[str, str]:
        if self._ucode is None:
            path = self.data_dir / "ucode_지역지구코드_00316.json"
            if path.exists():
                rows = json.loads(path.read_text(encoding="utf-8"))
                self._ucode = {r["ucode"]: r["name"] for r in rows}
            else:  # 코드표가 없으면 규칙표에 적힌 이름만 쓴다
                self._ucode = {}
        return self._ucode

    def ucode_name(self, ucode: str) -> str | None:
        return self.ucode_index.get(ucode)

    def ucode_by_name(self, name: str) -> str | None:
        """용도지역 이름 → 코드. 정확 일치만 받고, '제' 생략 정도만 보정한다.

        ('일반주거지역'을 멋대로 제1종으로 단정하지 않는다 — 모르면 못 찾은 것으로 낸다.)
        """
        if not name:
            return None
        t = "".join(str(name).split())
        if t in self.ucode_index:
            return t  # 이미 코드
        for cand in (t, f"제{t}"):
            for code, nm in self.ucode_index.items():
                if "".join(nm.split()) == cand:
                    return code
        return None

    def resolve_ucode_tokens(self, tokens: list[str]) -> tuple[list[str], list[str]]:
        """코드·이름이 섞인 입력을 코드 목록으로 바꾼다. (해석된 코드, 해석 못 한 입력)"""
        codes: list[str] = []
        unknown: list[str] = []
        for tok in tokens:
            code = self.ucode_by_name(tok)
            if code:
                if code not in codes:
                    codes.append(code)
            else:
                unknown.append(tok)
        return codes, unknown

    # ── 업종 ─────────────────────────────────────────
    def find_industry(self, text: str) -> tuple[str, dict[str, Any]] | None:
        """업종명·별칭으로 업종 항목을 찾는다. 정확 일치 우선, 다음 부분 일치."""
        if not text:
            return None
        t = text.strip()
        industries: dict[str, dict[str, Any]] = self.industry_map.get("industries", {})
        if t in industries:
            return t, industries[t]
        for key, item in industries.items():
            names = [key, *item.get("aliases", [])]
            if any(n and n in t for n in names):
                return key, item
        return None

    # ── 행위제한 규칙 ─────────────────────────────────
    def lookup_act_rule(self, sigungu_code: str | None, ucode: str, building_use: str) -> RuleHit | None:
        """시군구 한정 규칙을 먼저, 없으면 전국 규칙을 찾는다(구체 규칙 우선)."""
        rules = self.act_permission.get("rules", [])
        for scope, code in (("sigungu", sigungu_code), ("national", None)):
            for rule in rules:
                if rule.get("ucode") != ucode:
                    continue
                if rule.get("building_use") != building_use:
                    continue
                rule_scope = rule.get("sigungu_code")
                if scope == "sigungu" and rule_scope != code:
                    continue
                if scope == "national" and rule_scope not in (None, "", "전국"):
                    continue
                return RuleHit(rule=rule, scope=scope)
        return None

    def rule_table_meta(self) -> dict[str, Any]:
        return {
            "상위_버전": self.act_permission.get("schema_version"),
            "기준일": self.act_permission.get("based_on"),
            "갱신일": self.act_permission.get("updated_at"),
            "규칙수": len(self.act_permission.get("rules", [])),
            "출처": self.act_permission.get("sources", []),
        }


@lru_cache(maxsize=1)
def get_store() -> RuleStore:
    """프로세스 내 단일 규칙 저장소(테스트에서는 RuleStore 를 직접 만든다)."""
    return RuleStore()


def clear_store_cache() -> None:
    get_store.cache_clear()
