FROM python:3.11-slim
WORKDIR /app
COPY requirements.txt .
RUN --mount=type=secret,id=build_ca \
    if [ -f /run/secrets/build_ca ]; then export PIP_CERT=/run/secrets/build_ca; fi; \
    pip install --no-cache-dir -r requirements.txt
COPY signal_desk signal_desk
COPY data data
EXPOSE 3000
CMD ["uvicorn", "signal_desk.app:app", "--host", "0.0.0.0", "--port", "3000"]
