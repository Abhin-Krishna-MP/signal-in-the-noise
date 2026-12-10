FROM python:3.11-slim
WORKDIR /app
COPY requirements.txt .
RUN --mount=type=secret,id=build_ca \
    if [ -f /run/secrets/build_ca ]; then export PIP_CERT=/run/secrets/build_ca; fi; \
    pip install --no-cache-dir -r requirements.txt
COPY signal_desk signal_desk
COPY data data
RUN python - <<'PY'
from signal_desk.market import BENCHMARK, UNIVERSE, Market

market = Market(None, "data/prices", offline=True)
missing = [ticker for ticker in (BENCHMARK, *UNIVERSE) if market.snapshot(ticker) is None]
if missing:
    raise SystemExit("Missing or invalid price snapshots: " + ", ".join(missing))
PY
EXPOSE 3000
CMD ["python", "-m", "signal_desk.app"]
