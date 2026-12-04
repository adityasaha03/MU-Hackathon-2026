FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends git && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir fastapi uvicorn pydantic pyyaml

COPY app ./app
COPY infra/git-sandbox ./infra/git-sandbox

EXPOSE 8090

CMD ["python", "infra/git-sandbox/server.py"]
