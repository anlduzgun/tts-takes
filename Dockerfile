# The Studio is static at runtime. Keep Node and npm out of the final image.
FROM --platform=$BUILDPLATFORM node:24-bookworm-slim AS web
WORKDIR /build
COPY web/package.json web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY web/index.html web/vite.config.ts web/tsconfig.json ./
COPY web/src ./src
RUN npm run build

FROM python:3.11-slim-bookworm
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends sox && rm -rf /var/lib/apt/lists/* \
 && pip install --no-cache-dir uv==0.12.13 && useradd --create-home --uid 1000 studio
COPY README.md LICENSE pyproject.toml ./
# Engine installs from Model Hub use this local editable package in their own venv.
COPY --chown=studio:studio engine ./engine
COPY src ./src
RUN uv pip install --system --no-cache -e ./engine -e . && chown -R studio:studio engine/src/*.egg-info
COPY --from=web /build/dist ./web/dist
ENV HOME=/home/studio
USER studio
RUN mkdir -p /home/studio/Documents /home/studio/.cache /home/studio/.tts-takes
EXPOSE 8765
CMD ["python", "-m", "uvicorn", "tts_takes.api.app:create_app", "--factory", "--host", "0.0.0.0", "--port", "8765", "--no-access-log"]
