# 「개업 전 진단서」 MCP 서버 (스캐폴딩 v0.1)

2026 비 마이 에이전트 공모전 출품작 「개업 전 진단서」의 개발 스캐폴딩입니다.
상가 후보지 주소와 업종으로 **그 자리에서 그 장사를 해도 되는지**를 용도지역·행위제한 규칙과 법령 원문 근거로 판정하고, **계약 특약 초안과 확인 체크리스트**까지 만듭니다.

> 원칙: **판정은 데이터·규칙이, 문장은 LLM이.** 이 서버의 도구는 LLM을 쓰지 않으며 같은 입력에 같은 출력을 냅니다. 근거가 없으면 항상 `판정불가 + 확인 방법`을 돌려줍니다.

---

## 1. 지금 바로 실행

```bash
cd documents/startup-prep/bemyagent-2026/mcp-server
pip install -r requirements.txt

# 원격(Streamable HTTP) — 기본 0.0.0.0:8000, 엔드포인트 /mcp
PYTHONPATH=src python -m jeondanseo.server

# 로컬 stdio (Claude Desktop·MCP Inspector 테스트용)
PYTHONPATH=src python -m jeondanseo.server --transport stdio
```

확인:

```bash
curl -s localhost:8000/healthz      # 규칙표 상태·연동 상태
curl -s localhost:8000/            # 도구 6개 목록
curl -s localhost:8000/info        # 규칙 기준일·외부 연동 on/off
```

MCP 클라이언트에서 붙일 주소는 `http://<호스트>:8000/mcp` 입니다(전송: Streamable HTTP, 인증 없음).
빌더(12/4 오픈)가 세션 유지에 문제가 있으면 `.env` 에 `MCP_STATELESS=true` 로 두세요.

테스트:

```bash
PYTHONPATH=src python -m pytest tests -q     # 22개 통과(키 없는 상태 기준)
python scripts/make_example.py               # examples/예시_진단서.md 생성
```

---

## 2. 도구 6개

| 도구 | 입력 | 출력(핵심) | 근거 표기 |
|---|---|---|---|
| `resolve_address` | `address` | 정규화 주소, 지번, 법정동코드, 좌표, **PNU(19자리)**, 카카오맵 링크 | 카카오 로컬 API |
| `get_land_use` | `pnu` | 용도지역·지구·구역 목록(UCODE·명칭), PNU 분해 | 브이월드 용도지역 속성 + 행정표준코드 |
| `check_act_permission` | `ucodes[]`, `industry`, `sigungu_code?`, `area_m2?`, `address?` | **가능/조건부/불가/판정불가**, 적용 `rule_id`, 조문 발췌·시행일·출처 URL, 확인 필요 항목 | 규칙표 + 국토계획법 시행령 별표 |
| `get_license_requirements` | `industry`, `sigungu_code?` | 필요 인허가, 법령 조문, 관할 부서 안내, 서류 확인 상태 | 식품위생법·공중위생관리법 |
| `draft_lease_clause` | `diagnosis` (3단계 결과) 또는 `ucodes`+`industry` | 특약 3~5문장, 확인 체크리스트 7개 | 진단 결과의 `rule_id` |
| `cite_law` | `law_name`, `article_no`, `branch?` | 조문 원문·항·시행일 | 국가법령정보 OPEN LAW MCP |

권장 호출 순서는 `resolve_address → get_land_use → check_act_permission → get_license_requirements → draft_lease_clause → cite_law` 이고, 서버 `instructions` 에도 같은 순서를 넣어 두었습니다.

### 예시 (키 없이도 동작)

```jsonc
// tools/call: check_act_permission
{"ucodes": ["UQA122"], "industry": "카페", "area_m2": 400, "sigungu_code": "11710"}
→ {
  "verdict": "조건부",
  "findings": [{
    "ucode_name": "제2종일반주거지역",
    "building_use": "제2종 근린생활시설",
    "rule_id": "NLP-S5-2-가",
    "basis": {"law": "국토의 계획 및 이용에 관한 법률 시행령", "article": "[별표 5] 2.가.",
              "excerpt": "2. 도시·군계획조례가 정하는 바에 따라 건축할 수 있는 건축물 … 가. 「건축법 시행령」 별표 1 제4호의 제2종 근린생활시설(단란주점 및 안마시술소를 제외한다)",
              "effective": "2026-09-18", "source_url": "https://www.law.go.kr/법령별표서식/(…,5)"},
    "conditions": ["도시·군계획조례가 정하는 바에 따라 건축할 수 있음 — 해당 시군구 도시계획조례 확인 필요"]
  }],
  "requires": ["도시·군계획조례의 해당 조항 확인"]
}
```

같은 자리에서 250㎡ 짜리 카페는 `가능`(`NLP-S5-1-다`, 제1종 근린생활시설)입니다. **휴게음식점은 바닥면적 300㎡를 기준으로 건축물 용도가 갈리기 때문**이며, 이 조건이 그대로 판정에 반영됩니다.

---

## 3. 폴더 구조

```
mcp-server/
├── src/jeondanseo/
│   ├── config.py        환경변수 로더 (.env, 비밀값은 여기로만)
│   ├── data_index.py    규칙표·코드표 로더와 검증
│   ├── engine.py        판정 엔진(결정적) + 특약 렌더러
│   ├── clients.py       외부 연동(카카오·브이월드·공공데이터포털·국가법령정보 MCP)
│   ├── tools.py         MCP 도구 6개 구현
│   └── server.py        MCPServer 등록 + Streamable HTTP 앱(+ /healthz)
├── rules/
│   ├── act_permission.seed.json   용도지역×건축물용도 판정 규칙(근거·시행일·출처 포함)
│   ├── industry_map.json          업종→건축물 용도→인허가 (건축법 시행령 별표 1 발췌)
│   ├── license_rules.json         업종→인허가·관할부서
│   └── lease_clauses.json         특약 템플릿·체크리스트
├── data/
│   ├── ucode_지역지구코드_00316.json   행정표준코드 지역지구 1,462건
│   └── evidence/raw/*.json            법령 별표 원문 응답 원본(추적용)
├── scripts/
│   ├── import_act_permission_file.py  행위제한 파일데이터(XLSX/CSV/ZIP)→규칙표
│   └── make_example.py                시연 예시 산출물 생성
├── tests/                             22개 테스트 + 합성 픽스처
├── examples/                          예시 진단서(JSON/MD)
├── .env.example                       필요한 키 목록(값 없음)
└── requirements.txt
```

---

## 4. 설계 결정 메모

1. **규칙표가 판정의 기준, API는 신선도 확인.** 공공 API가 심사 기간(12/11~21)에 죽어도 판정이 재현되도록 판정은 커밋된 JSON 규칙표로만 수행합니다. `check_act_permission` 은 서비스키가 있으면 `api_crosscheck` 필드에 API 결과를 '참고'로 덧붙입니다(판정을 덮어쓰지 않음).
2. **키가 없어도 서버는 정상 동작.** 외부 연동 도구는 `status="unconfigured"` 와 함께 무엇을 어디서 발급해야 하는지 돌려줍니다. 기획서에 키를 적을 수 없고(공모전 규정), 심사위원이 로그인 없이 써 봐야 하므로 이 구조가 필수입니다.
3. **판정 불가를 정직하게.** 규칙·코드가 없으면 `판정불가` + `next_steps`(토지이음 열람, 관할 부서 문의)를 돌려줍니다. 규칙이 없는 조합을 추정으로 채우지 않습니다.
4. **보수적 판정.** 면적 미입력처럼 후보가 여럿일 때는 `불가 > 조건부 > 가능` 중 가장 보수적인 값을 채택하고 `면적 확인 필요`를 남깁니다.
5. **법령 인용은 국가법령정보 OPEN LAW MCP 사용.** `https://www.law.go.kr/lawmcp` 는 법제처가 무료·무인증으로 제공하는 MCP 서버(도구 26개)입니다. 조문 조회·조례 조회(`search_ordinances`, `get_ordinance`)·인용 검증(`verify_citations`)까지 되므로 **법령 오픈API 인증키 신청(회원가입+서버 IP 등록)을 하지 않아도 됩니다.**
6. **비밀값은 .env 로만.** 규칙표·문서·테스트에 키를 넣지 않으며, 테스트가 이를 검사합니다(`test_no_secrets_committed`).

---

## 5. 아직 비어 있는 것 (의도적으로)

| 항목 | 상태 | 필요한 것 |
|---|---|---|
| 행위제한 전국 파일(2026-11-11, 58MB ZIP) | **다운로드 차단** — 토지이음 다운로드 서버가 `key check fail, access denied` 반환 | 다른 네트워크(한국 가정/사무실 IP)에서 1회 내려받아 `data/raw/` 에 넣고 `scripts/import_act_permission_file.py` 실행 |
| 규칙표 적용 범위 | 제1종·제2종일반주거지역 × 제1종·제2종 근린생활시설 **4건** | 파일데이터 임포트로 확장(용도지역 27종 × 업종) |
| 카카오 주소검색 | 키 없음(`unconfigured`) | 카카오 계정 로그인 → 앱 생성 → REST API 키 |
| 브이월드 용도지역 | 키 없음(`unconfigured`), 응답 필드명 `unverified` | vworld 로그인 → 인증키 발급 후 1회 실호출 검증 |
| 공공데이터포털 행위제한 API | 키 없음(`unconfigured`) | data.go.kr 활용신청(자동승인) |
| 조례 기반 시군구 규칙 | 없음 | `get_ordinance` 로 해당 시군구 도시계획조례 별표를 받아 규칙표에 `sigungu_code` 로 추가 |
| 배포 | 로컬만 | 빌더 호스팅 또는 VPS+도메인+TLS, 12/11~21 상시 가동 |

`resolve_address` 는 카카오 응답 필드(`address.mountain_yn`, `main_address_no`, `sub_address_no`, `b_code`)로 PNU를 조립합니다. **키 발급 후 실제 주소 1건으로 PNU 자릿수와 토지이음 조회 결과가 일치하는지 반드시 확인**하세요.

---

## 6. 빌더(12/4) 연결 체크리스트

- [ ] 카카오 AI Agent Builder 가 **커스텀 원격 MCP(Streamable HTTP)** 연결을 허용하는지 (Q&A 미답변 상태)
- [ ] 허용 시: 엔드포인트 URL을 HTTPS로 노출(`/mcp`), 인증 없이 호출 가능하게
- [ ] 불허 시: 도구 응답을 그대로 붙여넣을 수 있는 **정적 근거 파일 + 프롬프트** 구조로 축소(Plan B)
- [ ] 세션 미지원이면 `MCP_STATELESS=true`
- [ ] 도구 응답 크기(토큰 한도) 확인 — 현재 응답은 1회 2~6KB 수준
