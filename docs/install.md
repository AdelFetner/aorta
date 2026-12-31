# Install

Linux with glibc 2.34 or newer, on x86-64 or 64-bit ARM: Debian 12, Ubuntu 22.04, Raspberry Pi OS Bookworm on a Pi 3 or newer.

## As a service

The same installer, as root, sets up a systemd service that runs as a user of its own and can write to `/var/lib/aorta` and nowhere else:

```sh
curl -fsSL https://github.com/AdelFetner/aorta/releases/latest/download/install.sh | sudo sh
```

Its configuration is `/etc/aorta/aorta.toml`; apply changes with `sudo systemctl reload aorta`. Secrets for `${NAMES}` go in `/etc/aorta/env` as `NAME=value`, and need a restart.

## In Docker

There is no published image yet. From a clone, with the archives of a release in `dist/`:

```sh
gh release download --repo AdelFetner/aorta --dir dist   # or: packaging/build.sh
docker build -f packaging/Dockerfile -t aorta .
docker run -p 1883:1883 -p 127.0.0.1:8080:8080 -v aorta:/data aorta
```

For your own configuration, start from [examples/docker.toml](../examples/docker.toml) and add `-v ./aorta.toml:/etc/aorta/aorta.toml`, with `-e NAME=value` for secrets. Inside a container aorta has to listen on `0.0.0.0` and keep its queue in `/data`, and the file has to be readable by everyone, since aorta does not run as root.

## From source

You need [Blood 0.0.28](https://github.com/anomalyco/blood#get-started) and Clang 16 or newer.

```sh
git clone https://github.com/AdelFetner/aorta && cd aorta
blood build aorta.main -o aorta
python3 examples/demo.py       # a simulated factory; open http://127.0.0.1:8080
```
