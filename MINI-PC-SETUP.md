# Mini PC Setup Runbook

A runbook for the mini PC (the "streamnico") that the Pi coding agent can follow.
It covers two things:

1. **Pi coding agent** — why it keeps asking for login, and how to fix it.
2. **Access** — how to reach the mini PC and its services over SSH, the LAN, and remotely.

The full media-stack build (Ubuntu install, Docker, Gluetun, Jellyfin, etc.) lives in
the **Build & Deploy** chapter of `index.html`. This file focuses on the agent and on
access/connectivity.

---

## 1. Pi coding agent — fix the "asks for login again" problem

### Why it happens

Pi stores your API key in `auth.json` inside the **agent directory**:

```
~/.pi/agent/auth.json
```

`~` is resolved from the `HOME` environment variable of the user running Pi.

- Running as your normal user → Pi looks in `/home/<user>/.pi/agent/auth.json` (has the key).
- Running with `sudo` → `HOME` becomes `/root`, so Pi looks in `/root/.pi/agent/auth.json`
  (empty or missing) and prompts you to log in again.

Your key is not lost — it is just in a different directory.

### The fix (pick one)

**Option A — run Pi without sudo (recommended).**
Run Pi as your normal user and only use `sudo` for the specific commands that need root.

**Option B — keep sudo but point Pi at your real agent dir:**

```bash
sudo env PI_CODING_AGENT_DIR=/home/<user>/.pi/agent pi
```

**Option C — keep `HOME` pointing at your user when using sudo:**

```bash
sudo --preserve-env=HOME pi
# or, if sudoers allows it:
sudo -E pi
```

### Verify

```bash
ls -la ~/.pi/agent/auth.json
sudo ls -la /root/.pi/agent/auth.json
```

The key should live in **your** user's `~/.pi/agent/auth.json`. If a stray key was created
under `/root`, remove it so there is only one source of truth:

```bash
sudo rm -f /root/.pi/agent/auth.json
```

---

## 2. Access — reach the mini PC and its services

### 2.1 SSH into the box

OpenSSH server should already be enabled (it was a checkbox during Ubuntu install).
Verify and get the IP:

```bash
systemctl status ssh --no-pager
hostname -I
```

From your laptop:

```bash
ssh <user>@<ip>
```

### 2.2 Give the box a stable address (do one)

**Preferred — DHCP reservation on the router.**
In the router admin UI, find the mini PC by MAC address and reserve a fixed LAN IP
(e.g. `192.168.1.50`). This survives reboots and reinstalls without touching the box.

**Alternative — static IP via netplan.**
Only do this if you cannot reserve on the router:

```bash
sudo nano /etc/netplan/50-cloud-init.yaml
```

```yaml
network:
  version: 2
  ethernets:
    enp1s0:
      dhcp4: no
      addresses: [192.168.1.50/24]
      routes:
        - to: default
          via: 192.168.1.1
      nameservers:
        addresses: [1.1.1.1, 8.8.8.8]
```

Apply with `sudo netplan apply`. Adjust the interface name (`ip link` to confirm).

### 2.3 Hostname & friendly names

The stack advertises Jellyfin as `http://streamnico`. The mini PC hostname should be
`streamnico` (set during install, or `sudo hostnamectl set-hostname streamnico`).

On your laptop, either use the raw IP or add mDNS (`streamnico.local`) / a hosts entry:

```bash
# macOS / Linux laptop
ssh user@streamnico.local
```

If `.local` does not resolve, add to your laptop's `/etc/hosts`:

```
192.168.1.50  streamnico
```

### 2.4 Service URLs on the LAN

Once the Docker stack is up, reach each UI at:

| Service    | URL                    | Notes |
|------------|------------------------|-------|
| Jellyfin   | http://streamnico:8096   | Media playback |
| Moonfin    | http://streamnico:8096/Moonfin/Web/ | Seerr catalog + request + watch (one app) |
| Seerr  | http://streamnico:5055   | Request manager (backend) |
| Bazarr     | http://streamnico:6767   | Subtitles (EN + PT) |
| Sonarr     | http://streamnico:8989   | TV |
| Radarr     | http://streamnico:7878   | Movies |
| Prowlarr   | http://streamnico:9696   | Indexers |
| FlareSolverr | http://streamnico:8191 | Cloudflare bypass for Prowlarr |
| qBittorrent | http://streamnico:8081  | WebUI (routed through Gluetun/VPN) |

### 2.5 Firewall (only if UFW is enabled)

The default Ubuntu Server install has UFW inactive. If you enable it, allow SSH and the
LAN-facing service ports:

```bash
sudo ufw allow OpenSSH
sudo ufw allow 8096/tcp
sudo ufw allow 5055/tcp
sudo ufw allow 8989/tcp
sudo ufw allow 7878/tcp
sudo ufw allow 9696/tcp
sudo ufw enable
```

Do **not** expose these ports to the public internet. For remote access use Tailscale.

### 2.6 Remote access (Tailscale)

The stack already includes a Tailscale container (see `docker-compose.yml` in the playbook).
Once it is up and authenticated:

```bash
docker logs tailscale --tail 50
# or, to see its status/address:
docker exec tailscale tailscale status
```

Then from any device on your Tailscale network:

- Jellyfin: `http://streamnico:8096` (Tailscale MagicDNS) or the box's `100.x.y.z` address.
- SSH: `ssh <user>@<tailscale-ip>`.

Only the services you want on the VPN/remote path need to be reachable through Tailscale;
Jellyfin and Seerr are the normal ones to reach remotely.

---

## 3. Playback stability (Samsung TV)

Root causes and measured fixes: [docs/PLAYBACK-STABILITY.md](docs/PLAYBACK-STABILITY.md) (in the media-learnings repo). Quick rules:

- **Moonfin bitrate:** Auto/max for episodes and normal 4K. Use **20 Mbit/s** only for heavy files (Oppenheimer, Home Alone 1–2, Michael); the server then re-encodes in real time with QSV.
- **Best upgrade:** an Ethernet cable to the TV (100 Mbit/s, no Wi-Fi queueing).
- **Jellyfin → Playback → Transcoding:** hardware decoding must include **HEVC, VP9, AV1**.
- **Radarr 2160p size cap:** 150 MB/min (≈ 20 Mbit/s).
- **Bazarr:** "Ignore embedded PGS/VobSub" on, so TVs get text `.srt` subtitles.
- **Jellyfin → Playback → Transcoding:** "Enable VPP Tone mapping" on (otherwise re-encoded HDR looks grey).
- **Jellyfin user → Subtitles:** mode **Smart**, language English; pick external **SUBRIP** tracks, not PGSSUB/DVDSUB.
- **Jellyfin → Playback → Resume:** minimum resume percentage 1%.
- **Server changelog + rollbacks:** `~/streamnico/ops/README.md`.
