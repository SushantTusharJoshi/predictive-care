FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN apt-get update && apt-get install -y libgomp1 && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir -r requirements.txt
# Tesseract OCR and its Python binding for the prescription image extraction (app/ml/rx)
RUN apt-get update && apt-get install -y --no-install-recommends tesseract-ocr && rm -rf /var/lib/apt/lists/*
COPY app/ml/rx/requirements.txt requirements-rx.txt
RUN pip install --no-cache-dir -r requirements-rx.txt
COPY . .
EXPOSE 8000
# --no-access-log: uvicorn's access line holds the raw path and query (patient ids, search text, tokens);
# app/middleware/hipaa.py logs patient-data requests by route template instead
CMD uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --no-access-log
