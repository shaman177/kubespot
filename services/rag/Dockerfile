FROM python:3.12-slim

WORKDIR /app
COPY services/rag/requirements.txt requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

COPY shared ./shared
COPY policies ./policies
COPY services/__init__.py ./services/__init__.py
COPY services/rag ./services/rag

ENV PYTHONPATH=/app:/app/shared
EXPOSE 8002
CMD ["uvicorn", "services.rag.main:app", "--host", "0.0.0.0", "--port", "8002"]
