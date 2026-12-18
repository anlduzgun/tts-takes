# The Studio is static at runtime. Keep Node and npm out of the final image.
FROM --platform=$BUILDPLATFORM node:24-bookworm-slim@sha256:115c0283a4266dd3efe6c0cd3841738842d8fd66fb8b4fd2eebbaee2ff7d27b8 AS web
WORKDIR /build
COPY web/package.json web/package-lock.json ./
RUN npm ci --ignore-scripts --no-audit --no-fund
COPY web/index.html web/vite.config.ts web/tsconfig.json ./
COPY web/src ./src
RUN npm run build

FROM python:3.11-slim-bookworm@sha256:ef56ae98435cc40d8a27020b0b32a9941515acd5840f0fba34858bb34dd362d1
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app
RUN apt-get update \
 && DEBIAN_FRONTEND=noninteractive apt-get -y upgrade \
 && apt-get install -y --no-install-recommends sox \
 && rm -rf /var/lib/apt/lists/* \
 && useradd --create-home --uid 1000 studio
COPY docker/requirements.txt ./requirements.txt
RUN python -m pip install --no-cache-dir --only-binary=:all: --require-hashes -r requirements.txt
COPY README.md LICENSE pyproject.toml ./
# Engine installs from Model Hub use this local editable package in their own venv.
COPY --chown=studio:studio engine ./engine
COPY src ./src
RUN python -m pip install --no-build-isolation --no-deps --no-index -e ./engine -e . \
 && python -m pip check
COPY --from=web /build/dist ./web/dist
ENV HOME=/home/studio
USER studio
RUN mkdir -p /home/studio/Documents /home/studio/.cache /home/studio/.tts-takes
EXPOSE 8765
CMD ["python", "-m", "uvicorn", "tts_takes.api.app:create_app", "--factory", "--host", "0.0.0.0", "--port", "8765", "--no-access-log", "--no-server-header"]
