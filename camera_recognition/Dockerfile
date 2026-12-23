FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PORT=8080
WORKDIR /app
RUN groupadd --gid 10001 collector && useradd --uid 10001 --gid collector --no-create-home collector \
    && mkdir -p /var/data/nsl-alphabet && chown -R collector:collector /var/data
COPY requirements-web.txt .
RUN pip install --no-cache-dir -r requirements-web.txt
COPY alphabet_collection.py phone_access.py recordings.py webcam_demo.py prepare_landmark_assets.py ./
COPY webcam ./webcam
RUN python prepare_landmark_assets.py
USER collector
EXPOSE 8080
CMD ["python", "webcam_demo.py", "--bind", "0.0.0.0", "--collection", "/var/data/nsl-alphabet"]
