FROM python:3.12-slim

# Install system dependencies (tesseract for Telegram OCR)
RUN apt-get update && apt-get install -y --no-install-recommends \
    tesseract-ocr \
    tesseract-ocr-eng \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Install Python dependencies
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy application code (large data files excluded by .dockerignore)
COPY . .

# Make entrypoint executable
RUN chmod +x /app/scripts/docker_entrypoint.sh

EXPOSE 8790

ENTRYPOINT ["/app/scripts/docker_entrypoint.sh"]
CMD ["python3", "nse_search_app.py"]
