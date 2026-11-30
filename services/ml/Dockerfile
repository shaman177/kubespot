FROM python:3.12-slim

WORKDIR /app
COPY services/ml/requirements.txt requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

COPY shared ./shared
COPY scoring.py ./
COPY services/__init__.py ./services/__init__.py
COPY services/ml ./services/ml
COPY kubesopt_model.joblib kubespot_mem_model.joblib model_meta.json ./

ENV PYTHONPATH=/app:/app/shared
EXPOSE 8000
CMD ["uvicorn", "services.ml.main:app", "--host", "0.0.0.0", "--port", "8000"]
