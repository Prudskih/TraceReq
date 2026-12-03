FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HOST=0.0.0.0 \
    PORT=5000 \
    INSTANCE_DIR=/app/instance

WORKDIR /app
COPY pyproject.toml ./
COPY src ./src
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates git \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir . \
    && useradd --create-home tracereq \
    && mkdir -p /app/instance \
    && chown tracereq:tracereq /app/instance

USER tracereq
EXPOSE 5000
CMD ["python", "-m", "tracereq"]
