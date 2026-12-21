FROM ghcr.io/astral-sh/uv:0.10.8 AS uv
FROM python:3.12-slim
COPY --from=uv /uv /usr/local/bin/uv
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PATH="/app/.venv/bin:$PATH" DATABASE_URL=sqlite:////data/predylics.sqlite
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project --no-cache && useradd --system --uid 10001 --create-home relais && install -d -o relais /data
COPY app/ app/
COPY fixtures/ fixtures/
COPY config/clinic.example.json config/
USER relais
EXPOSE 8080
CMD ["uvicorn", "app.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8080", "--no-access-log"]
