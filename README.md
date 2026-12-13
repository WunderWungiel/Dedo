# Dedo

A free and open-source rewrite of the Dedomil website, a source of games for retro phones.

It's a Flask app backed by MongoDB. Game files and images live in `content/`.

## Quick start with Docker

```sh
cp .env.example .env
cp config.yaml.example config.yaml
docker compose up -d --build --wait
```

Before the first start:

- In `.env`, set a real `MONGO_PASSWORD`. The other values have working defaults.
- In `config.yaml`, set `per_page` and `allow_indexing`. The rest can stay as it is.
- The app runs as UID 1000. To use another UID, set `APP_UID` and `APP_GID` in `.env`.

The site then listens on `127.0.0.1:8080`. Change that with `BIND_ADDRESS` and `PORT` in `.env`, and put your own HTTPS reverse proxy in front for a public deployment. On the first start, MongoDB restores the bundled catalogue from `db/dump`. Later starts keep the existing data.

## More documentation

- [Running without Docker](docs/operations.md#running-without-docker) and the Docker services
- [Configuration](docs/operations.md#configuration) options in `config.yaml`
- [Search engines](docs/operations.md#search-engines): `robots.txt` and sitemaps
- [Tests](docs/operations.md#tests)
