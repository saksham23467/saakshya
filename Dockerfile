# Hugging Face Spaces (Docker SDK): one process serving the SPA and the API on port 7860.
# Build from the repo root:
#   docker build -f deploy/huggingface/Dockerfile -t saakshya-space .
# The organiser's confidential package and data/cases/tonbo-bank are excluded by .dockerignore.

FROM node:22-alpine AS web
WORKDIR /web
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.13-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/app/backend/.venv \
    PATH="/app/backend/.venv/bin:${PATH}" \
    SAAKSHYA_STATIC_DIR=/app/frontend/dist \
    SAAKSHYA_STORAGE_DIR=/app/storage \
    SAAKSHYA_LLM_PROVIDER=replay \
    SAAKSHYA_RENDER_PROVIDER=replay

RUN apt-get update \
    && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-hin libgl1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir uv==0.13.13 \
    && useradd --create-home --uid 1000 user

WORKDIR /app/backend
COPY backend/pyproject.toml backend/uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY backend/saakshya ./saakshya
RUN uv sync --frozen --no-dev && uv pip install --python /app/backend/.venv/bin/python "boto3>=1.35"

WORKDIR /app
COPY config ./config
COPY data ./data
COPY scripts ./scripts
COPY --from=web /web/dist ./frontend/dist
COPY deploy/huggingface/start.sh /usr/local/bin/start.sh
RUN sed -i 's/\r$//' /usr/local/bin/start.sh && chmod +x /usr/local/bin/start.sh \
    && mkdir -p /app/storage \
    && chown -R user:user /app

# Seed both demo cases at build time from the recorded replay fixtures (no LLM, no API key).
# A dummy JWT secret is used only for this build step; runtime takes SAAKSHYA_JWT_SECRET or
# generates one. SAAKSHYA_DEV stays unset.
USER user
RUN SAAKSHYA_JWT_SECRET="hf-build-only-dummy-secret-not-for-runtime-use" \
    saakshya users sync \
    && for slug in tonbo; do \
         saakshya seed "$slug" --allow-missing \
         && saakshya extract "$slug" --provider replay \
         && saakshya analyse "$slug" \
         && saakshya render "$slug" --provider replay; \
       done \
    && (saakshya eval all --no-determinism || true)

EXPOSE 7860
CMD ["/usr/local/bin/start.sh"]
