FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /srv/leadpilot
COPY requirements-demo.txt ./
RUN pip install --no-cache-dir -r requirements-demo.txt && pip check \
    && useradd --create-home --uid 10001 demo
COPY app/ app/
COPY dashboard/ dashboard/
COPY prompts/ prompts/
COPY evaluation/results/controlled/ evaluation/results/controlled/
COPY .streamlit/config.toml .streamlit/config.toml
COPY start_demo.py ./
USER demo
EXPOSE 10000
CMD ["python", "-u", "start_demo.py"]
