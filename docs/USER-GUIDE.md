# User guide

[Русский](USER-GUIDE.ru.md) · [Architecture](ARCHITECTURE.md) · [Installation status](INSTALLATION.md)

The examples assume a working existing deployment. Labels follow the selected interface language. Functions depend on the deployed host and integrations; the source snapshot has not been tested as a complete new installation.

## Overview and system

Open **Обзор** for a current CPU chart, memory, temperature, storage and service shortcuts. **Система** provides device information, on-demand directory-size measurement and desktop controls. The disk breakdown covers the root filesystem and does not include separately mounted volumes. The CPU chart in the browser is a current-session view, not historical monitoring.

![Overview](images/overview.png)

![System and storage](images/storage.png)

## Services and resources

In **Сервисы**, find a service, inspect its state and start/stop it. Configured entries include Agent Zero, Portainer, PostgreSQL, Ollama, Nextcloud, ONLYOFFICE, n8n, ZAP, Pi-hole and Gluetun. A card can show CPU/RAM and resource controls where supported. A displayed card does not prove the service is installed or healthy. State, addresses, passwords and persistence depend on the actual installation.

Example: start Nextcloud and ONLYOFFICE when needed; verify integration, credentials, volume persistence and working backups in the applications. Stopping a database while dependent services are running can interrupt them.

![Services](images/services.png)

## Files

The two panes can display configured main-host roots; in supported browsers the second pane may use a local device folder. Select an item before using copy, rename, delete, permissions, ZIP, extract, preview or Telegram. Availability varies by source and destination. Remote SSH node browsing is restricted to its SSH user's home, with a 1 MiB upload and 8 MiB download cap in the main-panel snapshot. For larger transfers, open **Files → Transfer between nodes** and select two enrolled nodes. Choose paths inside their transfer folders. The transfer limit is 128 GiB per file, subject to free space.

Temporary Cloudflare file sharing grants read access to anyone with the link until expiry or stop; test the link and delivery limits and do not share secrets. Browser folder access depends on the browser and permissions.

## Terminal and Pi nodes

Use **Терминал** to select the main host or an added SSH host, then start and stop an interactive session. Idle timeout in the snapshot is 15 minutes. Terminal commands run with the configured account's permissions; SSH sessions use the target account. Never treat model output as permission to execute commands.

In **Узлы Pi**, discover or enter an address and port, verify the SSH fingerprint independently, provide credentials manually or through the vault, and check the device. The auto-setup flow installs a separate lightweight node service on a compatible authorized host with adequate resources and root/passwordless sudo. Inspect status and container controls from the main panel or open the node panel directly. This is not distributed scheduling, and the node's tunnel/settings sections show state rather than full configuration.

## Network and connectivity

**Сеть** and **Настройки** include network inventory and Wi-Fi/Bluetooth functions in the source. Saved or hidden Wi-Fi networks still need a known SSID and credentials; scanning cannot reveal every hidden SSID. Interface selection and automatic scans can affect connectivity. Before changing a route, test a recovery path. Only scan systems you are authorized to assess.

A Tailscale subnet router requires an approved advertised route, IP forwarding, client-side route acceptance and working return/firewall paths. Containers require their own connectivity test. Cloudflare exposes only configured services, while Gluetun affects selected containers. See [architecture](ARCHITECTURE.md#connections).

## AI, knowledge and secrets

In **ИИ чат**, select Ollama, Groq or OpenRouter, choose an available model and manage chat history. Ollama needs an installed model; hosted providers need internet and credentials. Optional system context gives the model a limited set of diagnostic read-only tools. The knowledge area supports notes and a local-model query in this snapshot; completeness of Obsidian/CouchDB sync and hierarchical editing has not been verified.

In **Пароли и секреты**, use KDBX functionality for supported entries and integration. Protect the vault and master password; confirm export and restore on a test copy before relying on them. Some provider settings also write keys to host configuration, so do not assume all secrets exist exclusively in KDBX.

## Telegram alerts

1. Create a bot using Telegram's BotFather and obtain its token securely.
2. Start a conversation with the bot or add it to the intended chat; obtain the correct numeric chat ID through a trusted method. Ensure the bot is permitted to post there.
3. Open **Уведомления**, enter the token and chat ID, enable alerts, save and press the test button. The token stays in host configuration and must not be shared or committed.
4. Confirm reception. The source checks temperature, disk, available memory, undervoltage and selected expected services, with fixed thresholds and rate limits described in [architecture](ARCHITECTURE.md#telegram). Sustained CPU alerts are configured separately for in-panel notifications.
5. No alert can be delivered while internet, Telegram, the panel or the bot configuration is unavailable. Check the actual deployment and use independent monitoring if continuous coverage matters.

## Backups and recovery

In **Settings → Data → Backup**, configure an age public recipient, prepare a USB drive and make the first backup. After verification, choose manual, daily, weekly or on-insert backups. For an off-device copy, select a paired Pi. Keep the private age identity separately. The recovery wizard verifies the set and extracts files into a private staging directory. Review a PostgreSQL dump before importing it separately. See [operations and recovery](OPERATIONS.md#server-maintenance-and-usb-recovery).

## File selection and quick widgets

In Files, select entries with checkboxes, Ctrl/Command or Shift. Ctrl/Command+A selects visible entries in the current pane. Right-click, use the row's ellipsis, or press Shift+F10 to open its action menu. Open the destination in the other pane before copying or moving. Batch operations report per-item failures. ZIP combines the chosen entries into one archive.

Enable the quick widgets in System, Network, VPN & Tunnels or Files. Preferences are saved in the current browser. System history shows CPU, temperature or disk usage for the last hour, day or week. History starts after installing the update when the monitoring timer is active.

Open **Widgets** from any page and choose an enabled tool. Passwords appears in the same list when its vault preference is on. In Wi-Fi, choose **Connect** next to a saved profile, wait for **Connected**, then **Confirm** within two minutes. If the panel address changes, reopen it at the new address and use the confirmation in Wi-Fi settings. **Find networks** shows nearby SSIDs and signal strength. Save a supported profile, then choose it from the saved list.

Each Files pane shows a clickable folder path and a count beside its filter. When filtering, the count shows matches out of the folder total. The Copy and Move arrows point to the destination pane.

### Preparing external Raspberry Pi storage

In **Files → Prepare USB and microSD**, select an external USB drive or a microSD connected through a USB reader. The panel excludes internal SD storage and drives in system use. Unmount manually mounted volumes before they can appear in the list. Close any open files before proceeding.

Choose ext4 to format a selected volume, or save a `.img` or `.img.xz` from the [Raspberry Pi OS downloads](https://www.raspberrypi.com/software/operating-systems/) under the controller's home folder and enter its relative path. Writing the image replaces the contents of the selected disk. Enter the device name shown and confirm. If supplied, SHA-256 refers to the decompressed image. Wait for the read-back verification before ejecting the disk. Configure the new system on first boot. The web workflow does not preconfigure user accounts, Wi-Fi or SSH.
