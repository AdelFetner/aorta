# aorta in Switchblade

[Switchblade](https://github.com/anomalyco/switchblade) is a keyboard launcher for macOS, Windows and Linux, written in Blood like aorta. With this plugin you press a key and type `aorta` to

- see which clouds and machines are connected, and what is wrong with those that are not,
- find a topic and read or copy what it said last,
- send a command to a machine, such as `{"setpoint": 21.5}`.

A small card on the launcher's first screen says whether everything is all right.

![The oven, its readings, and the command that just went through](screenshot.png)

## Install

It talks to the dashboard's address, `http://127.0.0.1:8080` unless you change it. Launchers only let a plugin reach the addresses it declares, so for a gateway elsewhere on your network, write its address in both `switchblade.toml` (`http`) and `plugin.blood` (`GATEWAY`).

From a clone of Switchblade, with its [toolchain](https://github.com/anomalyco/switchblade#build) installed:

```sh
bash scripts/build-plugin.sh ../aorta/extras/switchblade
switchblade ext install ../aorta/extras/switchblade
```

If the gateway has users, the plugin asks for a login of one who may subscribe to everything. Switchblade keeps it, and adds it to requests without showing it to the plugin again.

**Mind plain HTTP.** On a network you do not trust, let the gateway listen with `listen_tls` and a certificate your computer trusts, and use its `https://` address.

## Test

The tests need Switchblade's `libs/plugin` next to them in a workspace:

```sh
mkdir -p ws/libs && cp -r ../switchblade/libs/plugin ws/libs/ && cp -r extras/switchblade ws/aorta
printf 'Workspace {\n    members: ["libs/plugin", "aorta"]\n}\n' > ws/workspace.blood
cd ws && blood test aorta/plugin_tests.blood
```
