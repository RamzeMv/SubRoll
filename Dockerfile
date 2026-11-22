FROM ghcr.io/astral-sh/uv:0.13.8 AS uv
FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends fonts-dejavu-core && rm -rf /var/lib/apt/lists/*
COPY --from=uv /uv /usr/local/bin/uv
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY circlebot ./circlebot
COPY web ./web
RUN useradd --uid 10001 --create-home app && mkdir -p /app/data /app/.cache && chown -R app:app /app
USER app
ENV HOST=0.0.0.0 PORT=8080 PYTHONUNBUFFERED=1
EXPOSE 8080
CMD ["/app/.venv/bin/python", "-m", "circlebot"]
