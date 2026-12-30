FROM python:3.11-slim

WORKDIR /app

RUN pip install --no-cache-dir fastapi uvicorn[standard] pydantic>=2.0 httpx beautifulsoup4 pyyaml structlog

COPY packages/ ./packages/
COPY apps/agent_service/ ./apps/agent_service/

RUN useradd -m -u 1000 agentuser && chown -R agentuser:agentuser /app
USER agentuser

ENV PYTHONPATH=/app
ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1

EXPOSE 8100

CMD ["uvicorn", "apps.agent_service.main:app", "--host", "0.0.0.0", "--port", "8100"]
