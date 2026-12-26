FROM python:3.11-alpine

RUN apk add --no-cache tzdata ttf-dejavu

WORKDIR /src

COPY src/filman_crawler/requirements.txt requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

COPY src/filman_server /src/filman_server
COPY src/filman_crawler /src/filman_crawler
COPY src/filman_reports /src/filman_reports

ENV PYTHONPATH=/src/filman_server:/src/filman_crawler:/src/filman_reports

CMD [ "python3", "-m", "filman_crawler.main" ]
