FROM python:3.11-alpine

RUN apk add --no-cache tzdata ttf-dejavu

WORKDIR /src/filman_discord

COPY src/filman_discord/requirements.txt requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

COPY src/filman_server /src/filman_server
COPY src/filman_reports /src/filman_reports
COPY src/filman_discord /src/filman_discord

ENV PYTHONPATH=/src

CMD ["python3", "-OO", "main.py"]
