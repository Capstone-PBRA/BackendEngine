# The PBRA API as a container: FastAPI + the calculation engine, no Streamlit.
#
#   docker build -t pbra-api .
#   docker run -p 8000:8000 pbra-api                       # in-memory store (dev)
#   docker run -p 8000:8000 -e PBRA_REPOSITORY=postgres \
#       -e PBRA_DATABASE_URL=postgresql://... pbra-api      # PostgreSQL; migrates on start
#
# CI passes the commit id so every run records which code produced it:
#   docker build --build-arg GIT_SHA=$(git rev-parse HEAD) -t pbra-api .

FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# 1. Dependencies first, read from pyproject.toml (engine + the "api" extra).
#    This layer is only rebuilt when pyproject.toml changes, so a code-only
#    change rebuilds in seconds.
COPY pyproject.toml ./
RUN python -c "import tomllib; p = tomllib.load(open('pyproject.toml', 'rb'))['project']; \
print('\n'.join(p['dependencies'] + p['optional-dependencies']['api']))" > /tmp/requirements.txt \
 && pip install -r /tmp/requirements.txt \
 && rm /tmp/requirements.txt

# 2. The code and the data it reads at run time. The engine finds config/ and
#    data/ relative to the repo, so the package is installed in place (-e).
COPY README.md alembic.ini ./
COPY engine ./engine
COPY api ./api
COPY config ./config
COPY migrations ./migrations
COPY data/clean/weather.parquet ./data/clean/weather.parquet
# E9 (validation case) runs the test house through scripts/validate.py.
COPY scripts/validate.py scripts/start.sh ./scripts/
COPY tests/fixtures/test_house.yaml ./tests/fixtures/test_house.yaml
RUN pip install --no-deps -e . \
 && chmod +x scripts/start.sh

# 3. Which commit this is (there's no .git in the image). Reported on every run.
ARG GIT_SHA=unknown
ENV PBRA_ENGINE_VERSION=${GIT_SHA}

# Don't run as root.
RUN useradd --create-home --uid 10001 app && chown -R app /app
USER app

EXPOSE 8000
CMD ["/app/scripts/start.sh"]
