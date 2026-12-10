FROM python:3.15-slim

WORKDIR /app

# Dependencies first: this layer stays cached when only app.py changes.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app.py .

# Print logs immediately and run without root privileges.
ENV PYTHONUNBUFFERED=1
USER 10001

EXPOSE 8000

# The slim image has no curl, so the check uses Python.
HEALTHCHECK --interval=5s --timeout=3s --retries=5 \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=2)"]

# 0.0.0.0 makes the app reachable from outside the container.
# One worker only: deployments and metrics are kept in this process's memory.
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8000"]
