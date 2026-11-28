FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HOST=0.0.0.0 \
    PORT=5000 \
    INSTANCE_DIR=/app/instance

WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir . \
    && useradd --create-home tracereq \
    && mkdir -p /app/instance \
    && chown tracereq:tracereq /app/instance

USER tracereq
EXPOSE 5000
CMD ["python", "-m", "tracereq"]
