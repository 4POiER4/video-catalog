FROM python:3.12-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 TMPDIR=/data/tmp
COPY requirements.lock .
RUN pip install --no-cache-dir -r requirements.lock
COPY app.py quick_preview.py .
COPY templates templates
COPY static static
USER 1000:1000
EXPOSE 8000
CMD ["gunicorn","--bind","0.0.0.0:8000","--workers","1","--threads","8","--timeout","3600","--access-logfile","-","--no-control-socket","app:app"]
