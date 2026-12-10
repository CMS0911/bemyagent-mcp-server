"""MCP 서버 진입점.

- 기본: Streamable HTTP 원격 서버 (`POST/GET /mcp`) — 빌더·PlayMCP 가 붙는 형태
- 보조: stdio (`--transport stdio`) — 로컬 Claude Desktop·MCP Inspector 테스트용

실행 예
    python -m jeondanseo.server                 # 0.0.0.0:8000/mcp
    python -m jeondanseo.server --transport stdio
"""

from __future__ import annotations

import argparse
import json
from typing import Any

from mcp.server.mcpserver import MCPServer

from . import __version__
from .config import get_settings
from .data_index import get_store
from .tools import (
    check_act_permission,
    cite_law,
    draft_lease_clause,
    get_land_use,
    get_license_requirements,
    resolve_address,
)

INSTRUCTIONS = """「개업 전 진단서」 MCP 서버입니다.

상가 후보지에서 하려는 업종이 법적으로 가능한지 판정하고, 근거 조문과 계약 특약 초안을 돌려줍니다.

권장 호출 순서
1) resolve_address(주소) → PNU·법정동코드
   - source 가 "로컬 주소 사전"·"로컬 법정동코드표"이면 외부 API 를 부르지 않은 것입니다. 그대로 밝히세요.
   - status="ambiguous" 이면 candidates 를 보여 주고 시군구를 되물으세요.
   - missing 에 "지번"·"법정동(동)"이 있으면 그 값을 사용자에게 물어 다시 호출하세요.
2) get_land_use(PNU) → 용도지역 코드(ucode)
   - status="unconfigured" 이면 브이월드 키가 없는 것입니다. 사용자에게 토지이음(eum.go.kr)에서 용도지역을 확인해 달라고 하고,
     이름을 받으면 3)의 ucodes 에 그대로 넣으세요(예: ["제2종일반주거지역"]).
3) check_act_permission(ucodes, industry, sigungu_code, area_m2) → 가능/조건부/불가 + rule_id + 조문
   - ucodes 에는 코드(UQA122)와 용도지역 이름(제2종일반주거지역)을 둘 다 넣을 수 있습니다.
   - area_m2(바닥면적)를 모르면 물어보세요. 휴게음식점은 300㎡ 기준으로 건축물 용도가 갈립니다.
4) get_license_requirements(industry) → 필요 인허가
5) draft_lease_clause(diagnosis=3단계 결과) → 특약·체크리스트
6) cite_law(법령명, 조문번호) → 조문 원문 인용

지켜야 할 것
- 도구가 돌려주지 않은 사실을 만들어 쓰지 마세요. status 가 unconfigured/not_found/error 이거나 verdict 가 "판정불가"이면, 그 사실을 그대로 사용자에게 알리고 확인 방법을 안내하세요.
- 모든 답변에 근거(rule_id, 조문, 기준일)를 함께 표시하세요.
- 최종 판단은 관할 시군구 담당 부서 확인이 필요하다는 문구를 빼지 마세요.
"""


def build_server() -> MCPServer:
    mcp = MCPServer(
        name="개업 전 진단서",
        version=__version__,
        instructions=INSTRUCTIONS,
    )

    @mcp.tool(
        name="resolve_address",
        description="주소 문자열을 정규화해 지번·법정동코드·좌표·PNU(19자리)·카카오맵 링크를 돌려줍니다. 실패 시 status 로 이유를 알려줍니다.",
    )
    def tool_resolve_address(address: str) -> dict[str, Any]:
        return resolve_address(address)

    @mcp.tool(
        name="get_land_use",
        description="PNU(19자리)로 해당 필지의 용도지역·지구·구역 목록과 명칭을 조회합니다.",
    )
    def tool_get_land_use(pnu: str) -> dict[str, Any]:
        return get_land_use(pnu)

    @mcp.tool(
        name="check_act_permission",
        description=(
            "용도지역 코드(ucode) 목록과 업종으로 그 자리에서의 영업 가능 여부를 '가능/조건부/불가/판정불가'로 판정합니다. "
            "적용 규칙 ID와 조문 근거(법령명·별표·발췌·시행일·출처 URL)를 함께 돌려줍니다."
        ),
    )
    def tool_check_act_permission(
        ucodes: list[str],
        industry: str,
        sigungu_code: str | None = None,
        area_m2: float | None = None,
        address: str | None = None,
    ) -> dict[str, Any]:
        return check_act_permission(
            ucodes=ucodes,
            industry=industry,
            sigungu_code=sigungu_code,
            area_m2=area_m2,
            address=address,
        )

    @mcp.tool(
        name="get_license_requirements",
        description="업종에 필요한 인허가(법령 조문 근거)와 관할 부서 안내, 서류 확인 상태를 돌려줍니다.",
    )
    def tool_get_license_requirements(industry: str, sigungu_code: str | None = None) -> dict[str, Any]:
        return get_license_requirements(industry, sigungu_code=sigungu_code)

    @mcp.tool(
        name="draft_lease_clause",
        description=(
            "진단 결과(check_act_permission 의 반환값)를 받아 계약 특약 3~5문장과 계약 전 확인 체크리스트를 만듭니다. "
            "diagnosis 없이 ucodes+industry 로 직접 호출해도 됩니다."
        ),
    )
    def tool_draft_lease_clause(
        diagnosis: dict[str, Any] | None = None,
        ucodes: list[str] | None = None,
        industry: str | None = None,
        sigungu_code: str | None = None,
        area_m2: float | None = None,
        address: str | None = None,
    ) -> dict[str, Any]:
        return draft_lease_clause(
            diagnosis=diagnosis,
            ucodes=ucodes,
            industry=industry,
            sigungu_code=sigungu_code,
            area_m2=area_m2,
            address=address,
        )

    @mcp.tool(
        name="cite_law",
        description="법령 조문 원문을 국가법령정보에서 그대로 인용합니다(로그인·API 키 불필요). 예: 법령명='식품위생법', 조문번호='37'.",
    )
    def tool_cite_law(law_name: str, article_no: str, branch: str | None = None) -> dict[str, Any]:
        return cite_law(law_name, article_no, branch=branch)

    return mcp


def build_app(mcp: MCPServer | None = None):
    """Streamable HTTP 앱 + 운영용 부가 라우트(/healthz, /)."""
    from starlette.requests import Request
    from starlette.responses import JSONResponse

    settings = get_settings()
    server = mcp or build_server()
    app = server.streamable_http_app(
        streamable_http_path=settings.path,
        stateless_http=settings.stateless,
        host=settings.host,
    )

    async def healthz(_: Request) -> JSONResponse:
        store = get_store()
        return JSONResponse(
            {
                "status": "ok",
                "service": "개업 전 진단서",
                "version": __version__,
                "mcp_endpoint": settings.path,
                "rules": store.rule_table_meta(),
                "external": settings.configured(),
            }
        )

    async def index(_: Request) -> JSONResponse:
        names = ["resolve_address", "get_land_use", "check_act_permission", "get_license_requirements", "draft_lease_clause", "cite_law"]
        return JSONResponse(
            {
                "service": "개업 전 진단서 MCP",
                "version": __version__,
                "mcp_endpoint": settings.path,
                "transport": "streamable-http",
                "tools": names,
                "health": "/healthz",
            }
        )

    async def info(_: Request) -> JSONResponse:
        store = get_store()
        return JSONResponse(
            {
                "rules": store.rule_table_meta(),
                "industry_map_updated": store.industry_map.get("updated_at"),
                "external": settings.configured(),
                "disclaimer": "최종 판단은 관할 시군구 담당 부서의 확인을 받아야 합니다.",
            }
        )

    app.add_route("/healthz", healthz)
    app.add_route("/", index)
    app.add_route("/info", info)
    return app


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="개업 전 진단서 MCP 서버")
    parser.add_argument("--transport", choices=["http", "stdio"], default="http")
    parser.add_argument("--host", default=None)
    parser.add_argument("--port", type=int, default=None)
    args = parser.parse_args(argv)

    settings = get_settings()
    server = build_server()

    if args.transport == "stdio":
        server.run("stdio")
        return

    import uvicorn

    app = build_app(server)
    host = args.host or settings.host
    port = args.port or settings.port
    print(json.dumps({"event": "start", "host": host, "port": port, "mcp_path": settings.path}, ensure_ascii=False))
    uvicorn.run(app, host=host, port=port, log_level="info")


if __name__ == "__main__":
    main()
