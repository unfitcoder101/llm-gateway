# Small image: slim base, no build tools, no dev deps, non-root user.
# Python 3.13 (not the 3.14 used locally) because it's the newest slim image
# every dependency ships wheels for; nothing is compiled during the build.
FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
 && useradd --create-home --uid 10001 gateway

COPY config.py main.py ./
COPY core ./core
COPY providers ./providers

USER gateway
EXPOSE 8000
# No curl in slim images, so the healthcheck uses Python's stdlib.
HEALTHCHECK --interval=10s --timeout=3s --retries=3 \
  CMD python -c "import urllib.request,sys; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=2); sys.exit(0)"
CMD ["uvicorn", "main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000"]
