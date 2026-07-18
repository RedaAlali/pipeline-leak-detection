FROM python:3.9-slim

WORKDIR /app

ENV PIP_DEFAULT_TIMEOUT=180 \
    PIP_RETRIES=10

COPY ml-service/requirements.txt .
RUN pip install --no-cache-dir --default-timeout=180 -r requirements.txt

COPY ml-service/ml_service.py .
COPY ml-service/notebook_model.py .
COPY ["AI Model", "./AI Model"]

CMD ["python", "ml_service.py"]
