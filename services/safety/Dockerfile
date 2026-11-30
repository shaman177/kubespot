FROM python:3.12-slim

WORKDIR /app
COPY services/safety/requirements.txt requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

COPY shared ./shared
COPY safety ./safety
COPY services/__init__.py ./services/__init__.py
COPY services/safety ./services/safety

ENV PYTHONPATH=/app:/app/shared
EXPOSE 8003
CMD ["uvicorn", "services.safety.main:app", "--host", "0.0.0.0", "--port", "8003"]
