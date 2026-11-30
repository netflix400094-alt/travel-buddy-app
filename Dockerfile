# Travel Buddy: one container = React build + FastAPI backend.
# Works on Render, Railway, Fly.io, Hugging Face Spaces (Docker) or any VPS.

FROM node:22-slim AS web
WORKDIR /src/frontend
COPY frontend/package*.json ./
RUN npm ci
COPY frontend/ ./
RUN npx vite build --outDir /out --emptyOutDir

FROM python:3.11-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PORT=8000
WORKDIR /app
COPY backend/requirements.txt backend/requirements.txt
RUN pip install --no-cache-dir -r backend/requirements.txt
COPY backend/app backend/app
COPY backend/data backend/data
COPY backend/seed backend/seed
COPY --from=web /out backend/static
RUN mkdir -p backend/runtime
EXPOSE 8000
# API keys + APP_PASSCODE come from the host's environment settings, never from the image
CMD ["sh", "-c", "uvicorn app.main:app --app-dir backend --host 0.0.0.0 --port ${PORT}"]
