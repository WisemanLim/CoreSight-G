FROM python:3.12-slim@sha256:d348349087e79cfc52b4a3eda389c62ff9cee8f71f01cafb9e0f4e3e7eb70c14
WORKDIR /app
RUN pip install --no-cache-dir uv==0.14.0
RUN useradd -m -u 1000 app && chown app /app
USER app
COPY --chown=app pyproject.toml uv.lock ./
RUN uv sync --frozen --no-install-project
COPY --chown=app . .
RUN uv sync --frozen --no-install-project
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health')"
CMD ["uv", "run", "--no-sync", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
