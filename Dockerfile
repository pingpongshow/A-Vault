FROM --platform=$BUILDPLATFORM node:24-slim AS web
WORKDIR /web
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

# Everything the browser needs is fetched here once, so the app never loads anything from the internet.
FROM --platform=$BUILDPLATFORM python:3.13-slim AS assets
RUN apt-get update && apt-get install -y --no-install-recommends curl unzip ca-certificates && rm -rf /var/lib/apt/lists/*
WORKDIR /a
RUN curl -fsSL -o pdfjs.zip https://github.com/mozilla/pdf.js/releases/download/v6.5.438/pdfjs-6.5.438-dist.zip \
 && echo "fcbe9ba21d9911843e3502adc178a7f549a524a4055f887bedc942e5490c6ba1  pdfjs.zip" | sha256sum -c - \
 && unzip -q pdfjs.zip -d pdfjs && find pdfjs -name '*.map' -delete && rm -f pdfjs/web/*.pdf
RUN curl -fsSL https://codeload.github.com/protomaps/basemaps-assets/tar.gz/028c18f713baecad011301ff7a69acc39bcc2ae7 | tar xz \
 && mkdir map && mv basemaps-assets-*/fonts map/fonts && mv basemaps-assets-*/sprites/v4 map/sprites

FROM ghcr.io/protomaps/go-pmtiles@sha256:06574f01f55a78f78f887bc7ebf729a5c093c0d6e17d9876300cfcb0758b59d3 AS pmtiles

FROM python:3.13-slim
ARG OCR_PACKAGES="tesseract-ocr-eng"
RUN apt-get update && apt-get install -y --no-install-recommends poppler-utils tesseract-ocr fonts-dejavu-core ${OCR_PACKAGES} \
 && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY backend/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY --from=pmtiles /go-pmtiles /usr/local/bin/pmtiles
COPY --from=assets /a/pdfjs static/pdfjs
COPY --from=assets /a/map static/map
COPY --from=web /web/dist static
COPY backend/avault avault
COPY entrypoint.sh /entrypoint.sh
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
EXPOSE 8480 8481
ENTRYPOINT ["/entrypoint.sh"]
CMD ["serve"]
