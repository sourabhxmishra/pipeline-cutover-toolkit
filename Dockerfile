FROM python:3.11-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY src ./src
COPY cutover.yaml .
ENV PYTHONPATH=/app/src
ENTRYPOINT ["python", "-m", "cutover"]
CMD ["--help"]
