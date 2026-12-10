# 「개업 전 진단서」 MCP 서버 — 컨테이너 이미지
#
# 빌더(Be My Agent Builder)의 「Git 소스 빌드」가 이 Dockerfile 로 이미지를 만든다.
#   - 컨테이너 포트: 8000 (플랫폼이 8080 을 쓰므로 8000 사용)
#   - 엔드포인트: POST /mcp (Streamable HTTP), GET /healthz
#   - API 키가 없어도 뜨고, 없는 연동은 status="unconfigured" 로 정직하게 응답한다.
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONPATH=/app/src \
    MCP_HOST=0.0.0.0 \
    MCP_PORT=8000 \
    MCP_PATH=/mcp \
    RULES_DIR=/app/rules \
    DATA_DIR=/app/data

WORKDIR /app

# 의존성 먼저 (레이어 캐시)
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

# 애플리케이션·규칙표·데이터
COPY src ./src
COPY rules ./rules
COPY data ./data
COPY scripts ./scripts

# 비루트 사용자
RUN useradd --create-home --uid 10001 appuser && chown -R appuser:appuser /app
USER appuser

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=4).status==200 else 1)"

CMD ["python", "-m", "jeondanseo.server", "--transport", "http"]
