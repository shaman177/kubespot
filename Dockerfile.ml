FROM python:3.12-slim

WORKDIR /app
COPY deploy/requirements-ml.txt requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

COPY config.py scoring.py ml_service.py ./
COPY kubesopt_model.joblib model_meta.json ./

EXPOSE 8000
CMD ["uvicorn", "ml_service:app", "--host", "0.0.0.0", "--port", "8000"]
