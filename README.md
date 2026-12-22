<div align="center">

# ShellPair

**Your servers, your terminal, and an AI agent working next to you in the same shell.**

[![License: AGPL v3](https://img.shields.io/badge/license-AGPL--3.0-blue.svg)](LICENSE)
![Self-hosted](https://img.shields.io/badge/self--hosted-Docker-2496ED?logo=docker&logoColor=white)

[Quick start](#quick-start) · [Features](#features) · [Security](#security) · [Docs](#documentation)

</div>

<!-- MEDIA hero video: upload the .mp4 in GitHub's editor and put the link it gives here, on a line of its own. -->

ShellPair is a self-hosted web app for server administration. You open SSH terminals in browser
tabs, and an AI agent works in **the same terminals**: you tell it what needs doing, watch every
command it types, and step in whenever you like. It never sees a password or a key.

Not a chat that tells you what to paste, and not an agent working somewhere out of sight: a
colleague at your keyboard.

## Why ShellPair

- 👀 **You see everything.** The agent types into the terminal in front of you. Type in between,
  stop it, or take over.
- 🔑 **It never gets your credentials.** Passwords and keys stay encrypted on your server; the agent
  can only ask for a command to be run.
- 🔌 **Sessions survive.** Terminals and the agent live on the server: close the laptop, continue on
  another device.
- 🧠 **Your choice of model.** Claude, GPT, a ChatGPT plan, or a local model.
- 🖥️ **Good without AI too.** Terminals, files, notes and snippets work without any API key.

## What it is like

> **You:** nginx on web-01 returns 502 since the morning, find out why.

The agent opens a terminal on web-01, checks the service, reads the error log, follows it to the app
behind it and finds that the OOM killer stopped it. It shows you the lines that prove it and, since
a restart is a change, asks first.

![The agent finds the cause of a 502 in a shared terminal](docs/media/agent-diagnose.png)

> **You:** install Docker on the three new hosts and open port 443 on them.

It writes a plan you see as a checklist and works through the hosts one by one. If something is
unclear, it asks a question with ready answers to click.

![A plan as a checklist and a question with ready answers](docs/media/agent-plan.png)

> **You:** copy the last backup from db-01 to the storage server.

It finds the file and copies it from host to host, without passing it through your computer.

## Quick start

You need a Linux machine with Docker (with the compose plugin).

```bash
mkdir shellpair && cd shellpair
curl -fsSL https://github.com/h3dok/shellpair/releases/latest/download/shellpair.tar.gz | tar xz
./install.sh
```

The script asks for the address, who may open it and your time zone, then downloads the
images, starts everything and creates your user. Open the address in the browser, and add a model in **Settings → Models** if you
want the agent.

Firewall, certificates, updates and backups: [`docs/install.md`](docs/install.md).

## Features

### Terminals

- Tabs with terminals side by side or stacked, in any layout; layouts can be saved.
- Search in the output, and typing in all terminals of a tab at once.
- Snippets: your commands and scripts as buttons.

![Several terminals in one tab, with snippets](docs/media/terminals.png)

### Agent

- Uses only the hosts you attach to its tab, and asks before it takes another one.
- Runbooks: your procedures, called by name, such as `/install-docker on web-04`.
- Remembers what matters about every host, and your own preferences.
- Reads and edits files on hosts, searches the web, uses your MCP servers.
- Takes messages while it works, and keeps working when you close the browser.

### Hosts

- Groups and folders, saved logins and SSH keys, jump hosts, online status.
- Links to the web interfaces of a host, and bookmarks.
- Built-in WireGuard to reach hosts in private networks.

![The host tree and the settings of a host](docs/media/hosts.png)

### Files and notes

- An SFTP browser and editor, with copying from host to host.
- A notebook with folders and search that the agent can use too. Keep a guide open next to the
  terminals and copy its commands from there.

![A guide from the notes next to the terminals it is for](docs/media/runbook.png)

![Two hosts side by side in the file browser](docs/media/files.png)

## Models

| Provider | What you need |
| --- | --- |
| Claude | An Anthropic API key |
| GPT | An OpenAI API key, or a ChatGPT plan |
| Local models | Ollama or vLLM |
| Others | Any OpenAI-compatible service, such as OpenRouter |

## Security

- **Credentials stay on the server**, encrypted. The agent has no way to read them.
- **Only your addresses.** For anyone else the connection is closed as if nothing were there.
- **HTTPS out of the box**: Let's Encrypt for a domain, its own certificate for an IP address.
- **One installation, one user**: no registration and no shared accounts.

Two things to know before you let the agent work:

- **It runs commands without asking about each one.** On hosts you mark as **Production** it is told
  to ask before it changes anything. That is an instruction to the model, not a technical barrier.
- **What it reads goes to the model provider you chose**: command output, files, notes. With a local
  model it stays with you.

## Documentation

| | |
| --- | --- |
| [Installing and running](docs/install.md) | Access, firewall, certificates, updates, backup |
| [Deployment](docs/deploy.md) | How an instance is built, releases |
| [Agent](docs/agent.md) | Tools, memory, runbooks, models |
| [All areas](docs) | Workspace, inventory, files, notes, VPN |

## Development

The development stack mounts the sources and reloads on change:

```bash
echo "COMPOSE_FILE=docker-compose.dev.yml" >> .env
echo "SHELLPAIR_CREDENTIALS_KEY=$(openssl rand -base64 32 | tr '+/' '-_')" >> .env
./dev.sh    # http://localhost:3000
```

The backend is Django with DRF and Channels, the agent is built on Pydantic AI, the frontend on Next.js and
shadcn/ui. The rules of the code and the commands for tests are in [`AGENTS.md`](AGENTS.md).

## License

Copyright © 2026 h3dok. [GNU AGPL v3.0](LICENSE): use it freely, at work too. If you distribute a
modified version or offer one to others over a network, you must give them its source code.
