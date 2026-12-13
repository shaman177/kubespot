FROM python:3.12-slim

WORKDIR /app
COPY backend/requirements.txt requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

COPY shared ./shared
COPY placement.py scoring.py ./
COPY safety ./safety
COPY policies ./policies
COPY services ./services
COPY backend ./backend

ENV PYTHONPATH=/app:/app/shared
EXPOSE 8080
CMD ["sh", "-c", "alembic -c backend/alembic.ini upgrade head && uvicorn backend.app.main:app --host 0.0.0.0 --port 8080"]
