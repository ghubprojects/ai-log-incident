FROM python:3.11-slim

ARG WHEELHOUSE_DIR="backend/requirements.txt"
ARG INSTALL_LLM="false"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/backend \
    OFFLINE_MODE=true \
    HOME=/home/ailog

WORKDIR /app

COPY backend/requirements.txt backend/requirements-llm.txt /tmp/reqs/
COPY ${WHEELHOUSE_DIR} /tmp/wheels/

RUN if ls /tmp/wheels/*.whl >/dev/null 2>&1; then \
        pip install --no-cache-dir --no-index --find-links=/tmp/wheels -r /tmp/reqs/requirements.txt; \
        if [ "$INSTALL_LLM" = "true" ]; then \
            pip install --no-cache-dir --no-index --find-links=/tmp/wheels -r /tmp/reqs/requirements-llm.txt; \
        fi; \
    else \
        pip install --no-cache-dir -r /tmp/reqs/requirements.txt; \
        if [ "$INSTALL_LLM" = "true" ]; then \
            pip install --no-cache-dir -r /tmp/reqs/requirements-llm.txt; \
        fi; \
    fi \
    && rm -rf /tmp/reqs /tmp/wheels

COPY backend/ /app/backend/
COPY config/ /app/config/
COPY frontend/ /app/frontend/
COPY knowledge_base/ /app/knowledge_base/
COPY models/ /app/models/
COPY simulator/ /app/simulator/

RUN groupadd --system ailog \
    && useradd --system --gid ailog --create-home ailog \
    && mkdir -p /app/data \
    && chown -R ailog:ailog /app/data

USER ailog

EXPOSE 8000

HEALTHCHECK --interval=15s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/v1/health', timeout=4)"

CMD ["sh", "-c", "alembic -c backend/alembic.ini upgrade head && uvicorn app.main:app --app-dir backend --host 0.0.0.0 --port 8000"]
