FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app

# Dependencies first so a source edit doesn't invalidate the install layer.
COPY pyproject.toml README.md ./
RUN pip install --no-cache-dir \
      "httpx>=0.27" "sqlalchemy>=2.0" "psycopg[binary]>=3.1" "pgvector>=0.2" \
      "pyyaml>=6" "typer>=0.12" "rich>=13" "beautifulsoup4>=4.12" "anthropic>=0.40" \
      "fastapi>=0.110" "uvicorn[standard]>=0.29" "jinja2>=3.1" "python-multipart>=0.0.9"

COPY src ./src
RUN pip install --no-cache-dir --no-deps -e .

CMD ["sleep", "infinity"]
