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
COPY forensics ./forensics
COPY agent ./agent
COPY bench ./bench
# ml/: runtime feature code and the (tiny, optional) router weights. train_router.py needs torch and is NOT copied.
COPY ml/__init__.py ml/features.py ./ml/
COPY ml/weights ./ml/weights
COPY evals/__init__.py evals/run.py evals/stats.py evals/data.py evals/scorers.py ./evals/

# A writable data dir for the non-root user (SQLite traces). /app itself stays root-owned.
RUN mkdir /data && chown gateway /data
ENV TRACE_DB=/data/traces.db

USER gateway
EXPOSE 8000
# No curl in slim images, so the healthcheck uses Python's stdlib.
HEALTHCHECK --interval=10s --timeout=3s --retries=3 \
  CMD python -c "import os,urllib.request; urllib.request.urlopen('http://127.0.0.1:%s/health' % os.environ.get('PORT','8000'), timeout=2)"
# Hosts like Render pass the port in $PORT; locally and in compose it defaults to 8000.
CMD ["sh", "-c", "exec uvicorn main:create_app --factory --host 0.0.0.0 --port ${PORT:-8000}"]
