"""환경설정 로더.

원칙
- 비밀값(API 키·토큰)은 코드/문서에 절대 하드코딩하지 않는다. 오직 환경변수(.env)로만 받는다.
- 값이 없어도 서버는 뜬다. 그때 해당 외부 호출 도구는 "미설정(unconfigured)" 상태를 정직하게 반환한다.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[2]  # mcp-server/


def _load_dotenv(path: Path) -> None:
    """python-dotenv 가 있으면 사용하고, 없으면 아주 단순한 파서로 대체한다."""
    if not path.exists():
        return
    try:  # pragma: no cover - 선택 의존성
        from dotenv import load_dotenv  # type: ignore

        load_dotenv(path, override=False)
        return
    except Exception:
        pass
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip())


def _bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or raw == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "y", "on"}


def _path(name: str, default: str) -> Path:
    raw = os.getenv(name) or default
    p = Path(raw)
    return p if p.is_absolute() else (BASE_DIR / p)


@dataclass(frozen=True)
class Settings:
    # 서버
    host: str = field(default_factory=lambda: os.getenv("MCP_HOST", "0.0.0.0"))
    port: int = field(default_factory=lambda: int(os.getenv("MCP_PORT") or os.getenv("PORT") or "8000"))
    path: str = field(default_factory=lambda: os.getenv("MCP_PATH", "/mcp"))
    stateless: bool = field(default_factory=lambda: _bool("MCP_STATELESS", False))
    http_timeout: float = field(default_factory=lambda: float(os.getenv("HTTP_TIMEOUT", "8")))

    # 외부 API (없으면 미설정 상태로 동작)
    kakao_key: str = field(default_factory=lambda: os.getenv("KAKAO_REST_API_KEY", "").strip())
    vworld_key: str = field(default_factory=lambda: os.getenv("VWORLD_API_KEY", "").strip())
    data_go_kr_key: str = field(default_factory=lambda: os.getenv("DATA_GO_KR_SERVICE_KEY", "").strip())
    data_go_kr_key_encoded: bool = field(default_factory=lambda: _bool("DATA_GO_KR_KEY_IS_ENCODED", False))

    # 국가법령정보 OPEN LAW MCP (무료·무인증)
    law_mcp_url: str = field(default_factory=lambda: os.getenv("LAW_MCP_URL", "https://www.law.go.kr/lawmcp"))
    law_mcp_enabled: bool = field(default_factory=lambda: _bool("LAW_MCP_ENABLED", True))

    # 경로
    rules_dir: Path = field(default_factory=lambda: _path("RULES_DIR", "rules"))
    data_dir: Path = field(default_factory=lambda: _path("DATA_DIR", "data"))

    def configured(self) -> dict[str, bool]:
        """어떤 외부 연동이 켜져 있는지(값 자체는 노출하지 않음)."""
        return {
            "kakao_local": bool(self.kakao_key),
            "vworld": bool(self.vworld_key),
            "data_go_kr": bool(self.data_go_kr_key),
            "law_mcp": bool(self.law_mcp_enabled),
        }


def get_settings() -> Settings:
    _load_dotenv(BASE_DIR / ".env")
    return Settings()
