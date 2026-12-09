FROM python:3.12-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY --chown=10001:10001 . .
USER 10001
EXPOSE 3000
CMD ["sh", "-c", "exec python -m uvicorn server:api --host 0.0.0.0 --port \"${PORT:-3000}\""]
