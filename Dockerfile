# Apify Actor Dockerfile — Social Media Places Scraper
# Base image includes Python 3.11 + headless Chromium (Playwright) pre-installed.
FROM apify/actor-python-playwright:3.11

WORKDIR /usr/src/app

# Install Python dependencies first (better Docker layer caching).
COPY requirements.txt ./
RUN pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir -r requirements.txt && \
    python -m playwright install chromium --with-deps

# Copy the project code.
COPY . ./

# The Apify Python runner calls `main()` from the entry point file.
CMD python apify_main.py
