FROM python:3.12-slim

WORKDIR /app
COPY controller/requirements.txt requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

COPY shared ./shared
COPY placement.py scoring.py ./
COPY controller ./controller

ENV PYTHONPATH=/app:/app/shared
EXPOSE 8090
CMD ["python", "-m", "controller.main"]
