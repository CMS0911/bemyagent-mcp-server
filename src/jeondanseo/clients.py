"""외부 연동 클라이언트.

원칙
- 키가 없으면 네트워크를 부르지 않고 status="unconfigured" 를 돌려준다(서버는 계속 동작).
- 실패는 예외로 터뜨리지 않고 status="error" + 사람이 읽을 수 있는 안내로 돌려준다.
  판정 파이프라인은 "데이터 없음"을 정상 상태로 다룰 수 있어야 한다.
- 응답 구조를 확신할 수 없는 API 는 파싱 결과를 "unverified" 로 표시하고 원본 키를 남긴다.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from typing import Any

from .config import Settings

UA = "jeondanseo-mcp/0.1 (+https://github.com/)"


def _http(url: str, *, headers: dict[str, str] | None = None, data: bytes | None = None, timeout: float = 8.0) -> tuple[int, bytes, dict[str, str]]:
    req = urllib.request.Request(url, data=data, headers={"User-Agent": UA, **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read(), dict(resp.headers)
    except urllib.error.HTTPError as e:  # 4xx/5xx 도 본문을 읽어 안내에 쓴다
        return e.code, e.read(), dict(e.headers or {})
    except Exception as e:  # 연결 실패·타임아웃
        raise ConnectionError(f"{type(e).__name__}: {e}") from e


def _err(status: str, message: str, **extra: Any) -> dict[str, Any]:
    return {"status": status, "message": message, **extra}


# ────────────────────────────────────────────────────────────────
# 1. 카카오 로컬 API — 주소 → 지번·법정동코드·좌표·PNU
# ────────────────────────────────────────────────────────────────
def kakao_resolve_address(address: str, settings: Settings) -> dict[str, Any]:
    if not settings.kakao_key:
        return _err(
            "unconfigured",
            "카카오 REST API 키가 설정되지 않았습니다. developers.kakao.com 에서 앱을 만들고 REST API 키를 KAKAO_REST_API_KEY 에 넣으세요.",
            docs="https://developers.kakao.com/docs/latest/ko/local/dev-guide",
        )
    q = urllib.parse.urlencode({"query": address, "size": 5, "analyze_type": "similar"})
    url = f"https://dapi.kakao.com/v2/local/search/address.json?{q}"
    try:
        code, body, _ = _http(url, headers={"Authorization": f"KakaoAK {settings.kakao_key}"}, timeout=settings.http_timeout)
    except ConnectionError as e:
        return _err("error", f"카카오 로컬 API 연결 실패: {e}")
    if code != 200:
        return _err("error", f"카카오 로컬 API 응답 오류(HTTP {code})", http_status=code)
    try:
        payload = json.loads(body.decode("utf-8"))
    except Exception:
        return _err("error", "카카오 응답을 JSON 으로 해석하지 못했습니다.")

    docs = payload.get("documents") or []
    if not docs:
        return _err("not_found", "주소 검색 결과가 없습니다. 도로명·지번 주소를 더 구체적으로 입력해 주세요.")

    candidates = []
    for d in docs:
        addr = d.get("address") or {}
        road = d.get("road_address") or {}
        b_code = d.get("b_code") or ""
        mountain = addr.get("mountain_yn", "N")
        main_no = addr.get("main_address_no") or ""
        sub_no = addr.get("sub_address_no") or ""
        pnu = None
        if len(b_code) == 10 and main_no.isdigit():
            pnu = f"{b_code}{'1' if mountain == 'Y' else '0'}{int(main_no):04d}{(int(sub_no) if sub_no.isdigit() else 0):04d}"
        candidates.append(
            {
                "address_name": d.get("address_name"),
                "address_type": d.get("address_type"),
                "jibun_address": addr.get("address_name"),
                "road_address": road.get("address_name"),
                "region": " ".join(
                    x for x in [addr.get("region_1depth_name"), addr.get("region_2depth_name"), addr.get("region_3depth_name")] if x
                ),
                "b_code_법정동코드": b_code,
                "mountain_yn": mountain,
                "main_address_no": main_no,
                "sub_address_no": sub_no,
                "pnu": pnu,
                "lon": d.get("x"),
                "lat": d.get("y"),
                "kakao_map_url": f"https://map.kakao.com/link/map/{urllib.parse.quote(str(d.get('address_name') or ''))},{d.get('y')},{d.get('x')}",
            }
        )
    return {
        "status": "ok",
        "query": address,
        "candidates": candidates,
        "chosen": candidates[0],
        "source": "카카오 로컬 API(v2/local/search/address), REST API 키 인증",
        "pnu_note": "PNU = 법정동코드(10) + 산여부(1) + 본번(4) + 부번(4) = 19자리",
    }


# ────────────────────────────────────────────────────────────────
# 2. 브이월드 — PNU → 용도지역·지구·구역
# ────────────────────────────────────────────────────────────────
def vworld_land_use(pnu: str, settings: Settings) -> dict[str, Any]:
    if not settings.vworld_key:
        return _err(
            "unconfigured",
            "브이월드 인증키가 설정되지 않았습니다. vworld.kr 로그인 후 오픈API 인증키를 발급해 VWORLD_API_KEY 에 넣으세요.",
            docs="https://www.vworld.kr/v4po_openapi_s001.do",
            alternative="키 없이 확인: 토지이음 토지이용계획 열람 https://www.eum.go.kr",
        )
    if len(pnu) != 19 or not pnu.isdigit():
        return _err("invalid_input", "PNU 는 19자리 숫자여야 합니다.")
    q = urllib.parse.urlencode({"key": settings.vworld_key, "pnu": pnu, "format": "json", "numOfRows": 100, "pageNo": 1})
    url = f"https://api.vworld.kr/ned/data/getLandUseAttr?{q}"
    try:
        code, body, _ = _http(url, timeout=settings.http_timeout)
    except ConnectionError as e:
        return _err("error", f"브이월드 API 연결 실패: {e}")
    if code != 200:
        return _err("error", f"브이월드 API 응답 오류(HTTP {code})", http_status=code)
    try:
        payload = json.loads(body.decode("utf-8"))
    except Exception:
        return _err("error", "브이월드 응답을 JSON 으로 해석하지 못했습니다.")

    # 응답 구조가 문서마다 달라 방어적으로 읽는다(확인되지 않은 구조는 unverified 로 표시).
    rows = (
        payload.get("landUseAttrList")
        or payload.get("landUseAttrs", {}).get("field")
        or payload.get("lands", {}).get("field")
        or []
    )
    if isinstance(rows, dict):
        rows = [rows]
    items = []
    for r in rows or []:
        items.append({k: r.get(k) for k in ("ucode", "uname", "prposAreaDstrCd", "prposAreaDstrNm", "cnflcAt", "lastUpdtDt") if k in r})
    return {
        "status": "ok" if items else "not_found",
        "pnu": pnu,
        "items": items,
        "parser_status": "unverified" if items and all(not i.get("ucode") for i in items) else "ok",
        "raw_keys": sorted(payload.keys()),
        "source": "국토교통부 브이월드 용도지역 속성조회(ned/data/getLandUseAttr)",
        "note": "응답 필드명은 실제 호출로 최종 검증해야 합니다(키 발급 후 1회 확인).",
    }


# ────────────────────────────────────────────────────────────────
# 3. 공공데이터포털 토지이용규제정보서비스 — 시군구·지역지구·행위명 → 가능여부
# ────────────────────────────────────────────────────────────────
def luris_act_permission(sigungu_code: str, ucodes: list[str], land_use_nm: str, settings: Settings) -> dict[str, Any]:
    if not settings.data_go_kr_key:
        return _err(
            "unconfigured",
            "공공데이터포털 서비스키가 설정되지 않았습니다. data.go.kr 15058410 활용신청(자동승인) 후 DATA_GO_KR_SERVICE_KEY 에 넣으세요.",
            docs="https://www.data.go.kr/data/15058410/openapi.do",
        )
    key = settings.data_go_kr_key
    if settings.data_go_kr_key_encoded:
        key = urllib.parse.unquote(key)
    params = {
        "serviceKey": key,
        "areaCd": sigungu_code,
        "ucodeList": ",".join(ucodes),
        "landUseNm": land_use_nm,
        "numOfRows": 100,
        "pageNo": 1,
    }
    url = "http://apis.data.go.kr/1613000/arLandUseInfoService/DTarLandUseInfo?" + urllib.parse.urlencode(params, safe=",")
    try:
        code, body, _ = _http(url, timeout=settings.http_timeout)
    except ConnectionError as e:
        return _err("error", f"공공데이터포털 API 연결 실패: {e}")
    if code != 200:
        return _err("error", f"공공데이터포털 API 응답 오류(HTTP {code})", http_status=code)
    try:
        root = ET.fromstring(body)
    except ET.ParseError:
        text = body.decode("utf-8", "replace")[:300]
        return _err("error", f"XML 을 해석하지 못했습니다: {text}")

    result_code = (root.findtext(".//resultCode") or root.findtext(".//header/resultCode") or "").strip()
    result_msg = (root.findtext(".//resultMsg") or "").strip()
    if result_code not in ("0", "00", ""):
        return _err("error", f"API 오류 코드 {result_code}: {result_msg}", result_code=result_code)

    items = []
    for item in root.findall(".//item"):
        acts = []
        for act in item.findall("actRegList"):
            conds = [c.text for c in act.findall("QNODE_CONDS/RNUM")]
            lus = []
            for lu in act.findall("luInfoList"):
                lus.append(
                    {
                        "토지이용명": lu.findtext("NODE_DESC"),
                        "참조법령1": lu.findtext("LU_REF_LAW_NM1"),
                        "참조법령2": lu.findtext("LU_REF_LAW_NM2"),
                        "참조법령3": lu.findtext("LU_REF_LAW_NM3"),
                        "정의": lu.findtext("DEF_REF"),
                    }
                )
            acts.append({"행위": act.findtext("ACT_NM"), "가능여부": act.findtext("REG_NM"), "조건번호": conds, "토지이용": lus})
        items.append(
            {
                "지역지구명": item.findtext("UNAME"),
                "지역지구코드": item.findtext("UCODE"),
                "지역지구_법령코드": item.findtext("UCODE_REF_LAW_CD"),
                "행위제한": acts,
            }
        )
    return {
        "status": "ok" if items else "not_found",
        "total_count": root.findtext(".//totalCount"),
        "items": items,
        "source": "국토교통부 토지이용규제정보서비스(arLandUseInfoService/DTarLandUseInfo)",
    }


# ────────────────────────────────────────────────────────────────
# 4. 국가법령정보 OPEN LAW MCP — 조문 원문(로그인·키 불필요)
# ────────────────────────────────────────────────────────────────
def law_mcp_call(tool: str, arguments: dict[str, Any], settings: Settings) -> dict[str, Any]:
    if not settings.law_mcp_enabled:
        return _err("disabled", "LAW_MCP_ENABLED=false 로 설정되어 있습니다.")
    body = json.dumps(
        {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": tool, "arguments": arguments}},
        ensure_ascii=False,
    ).encode("utf-8")
    try:
        code, raw, _ = _http(
            settings.law_mcp_url,
            headers={"Content-Type": "application/json", "Accept": "application/json, text/event-stream"},
            data=body,
            timeout=max(settings.http_timeout, 15),
        )
    except ConnectionError as e:
        return _err("error", f"국가법령정보 MCP 연결 실패: {e}")
    if code != 200:
        return _err("error", f"국가법령정보 MCP 응답 오류(HTTP {code})", http_status=code)

    text = raw.decode("utf-8", "replace")
    payload: dict[str, Any]
    try:
        payload = json.loads(text)
    except Exception:
        # SSE 형식(data: {...})으로 올 수도 있다
        lines = [ln[5:].strip() for ln in text.splitlines() if ln.startswith("data:")]
        try:
            payload = json.loads(lines[-1]) if lines else {}
        except Exception:
            return _err("error", "국가법령정보 MCP 응답을 해석하지 못했습니다.")

    if "error" in payload:
        return _err("error", f"MCP 오류: {payload['error']}")
    content = (payload.get("result") or {}).get("content") or []
    if content and isinstance(content, list) and content[0].get("type") == "text":
        body_text = content[0]["text"]
        try:
            return {"status": "ok", "tool": tool, "data": json.loads(body_text), "source": "국가법령정보 OPEN LAW MCP"}
        except Exception:
            return {"status": "ok", "tool": tool, "text": body_text, "source": "국가법령정보 OPEN LAW MCP"}
    return _err("error", "MCP 응답에 content 가 없습니다.")
