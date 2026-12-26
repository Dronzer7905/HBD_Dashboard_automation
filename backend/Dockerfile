FROM python:3.11-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
ENV PLAYWRIGHT_BROWSERS_PATH=/ms-playwright
RUN python -m playwright install --with-deps chromium

COPY . .

RUN mkdir -p /app/tmp/uploads

ENV PYTHONUNBUFFERED=1

CMD gunicorn app:app -b 0.0.0.0:${PORT:8000}
