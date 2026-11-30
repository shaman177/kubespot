FROM python:3.12-slim

WORKDIR /app
COPY services/monitoring/requirements.txt requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

COPY shared ./shared
COPY placement.py ./
COPY services/__init__.py ./services/__init__.py
COPY services/monitoring ./services/monitoring

ENV PYTHONPATH=/app:/app/shared
EXPOSE 8001
CMD ["uvicorn", "services.monitoring.main:app", "--host", "0.0.0.0", "--port", "8001"]
