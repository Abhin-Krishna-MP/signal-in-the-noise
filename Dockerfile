FROM python:3.11-slim AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt .
RUN --mount=type=secret,id=build_ca \
    if [ -f /run/secrets/build_ca ]; then export PIP_CERT=/run/secrets/build_ca; fi; \
    pip install --no-cache-dir --no-deps -r requirements.txt && pip check
COPY signal_desk signal_desk
COPY data data
RUN groupadd --gid 10001 desk && useradd --uid 10001 --gid 10001 --create-home desk \
    && install -d -o desk -g desk /app/.runtime
USER 10001:10001
RUN python - <<'PY'
from signal_desk.market import BENCHMARK, UNIVERSE, Market

market = Market(None, "data/prices", offline=True)
missing = [ticker for ticker in (BENCHMARK, *UNIVERSE) if market.snapshot(ticker) is None]
if missing:
    raise SystemExit("Missing or invalid price snapshots: " + ", ".join(missing))
PY
EXPOSE 3000
HEALTHCHECK --interval=30s --timeout=3s --start-period=10s CMD ["python", "-c", "import os, urllib.request; opener = urllib.request.build_opener(urllib.request.ProxyHandler({})); opener.open('http://127.0.0.1:' + os.getenv('PORT', '3000') + '/health', timeout=2).close()"]
CMD ["python", "-m", "signal_desk.app"]

FROM runtime AS test
USER root
COPY requirements-dev.txt .
RUN --mount=type=secret,id=build_ca \
    if [ -f /run/secrets/build_ca ]; then export PIP_CERT=/run/secrets/build_ca; fi; \
    pip install --no-cache-dir --no-deps -r requirements-dev.txt && pip check
USER 10001:10001

FROM runtime AS production
USER root
RUN python -m pip uninstall --yes pip setuptools wheel
USER 10001:10001
