FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    GOOGLE_GENAI_USE_VERTEXAI=FALSE \
    PORT=8000

# System deps required by Playwright 1.66+ (Node.js 26 requires libatomic1 on slim images)
RUN apt-get update && apt-get install -y --no-install-recommends \
    libatomic1 \
    ca-certificates \
    curl \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir -r requirements.txt

# Install Chromium + OS deps for Playwright workers
# Note: On 512 MB Render Free instances, offload heavy browser bursts to GitHub Actions
# (playwright_hops_cron.yml) and use Render for Brain + Heart + Dual Bridge + API workers.
RUN playwright install --with-deps chromium

COPY autonomous_body_machine.py .

EXPOSE 8000

CMD ["sh", "-c", "uvicorn autonomous_body_machine:app --host 0.0.0.0 --port ${PORT:-8000}"]
