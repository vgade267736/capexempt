FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 \
    PIP_DEFAULT_TIMEOUT=120 PIP_RETRIES=10
WORKDIR /app

# Dependencies first so a source edit doesn't invalidate the install layer.
# The pip cache is a BuildKit cache mount (not part of the image), so a build
# that dies mid-download on a slow link resumes instead of starting over.
COPY pyproject.toml README.md ./
RUN --mount=type=cache,target=/root/.cache/pip pip install \
      "httpx>=0.27" "sqlalchemy>=2.0" "psycopg[binary]>=3.1" "pgvector>=0.2" \
      "pyyaml>=6" "typer>=0.12" "rich>=13" "beautifulsoup4>=4.12" "anthropic>=0.40" \
      "fastapi>=0.110" "uvicorn[standard]>=0.29" "jinja2>=3.1" "python-multipart>=0.0.9" \
      "playwright>=1.44" "rendercv[full]>=2.8" "geonamescache>=2.0" \
      "pypdf>=4.2" "python-docx>=1.1" "openai>=1.40" "google-genai>=0.3" "openpyxl>=3.1"

# Chromium is used to fingerprint ATS platforms (careers pages are JS-rendered,
# so the real endpoint only shows up in network traffic) and later for autofill.
# Playwright's bundled Node needs libatomic, which python:*-slim lacks on arm64,
# and `--with-deps` can't install it because that Node is what runs the installer.
RUN apt-get update && apt-get install -y --no-install-recommends libatomic1 \
    && rm -rf /var/lib/apt/lists/* \
    && playwright install --with-deps chromium

COPY src ./src
RUN pip install --no-cache-dir --no-deps -e .

CMD ["sleep", "infinity"]
