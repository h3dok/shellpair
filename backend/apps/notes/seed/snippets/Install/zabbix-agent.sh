# Zabbix agent from the distribution's packages (Debian / Ubuntu), set up and started.
ZBX_SERVER="192.0.2.10"       # the Zabbix server or proxy; several: comma-separated
ZBX_LISTEN_IP="0.0.0.0"       # the address the agent listens on (this host's IP to keep it to one)
ZBX_LISTEN_PORT="10050"
ZBX_HOSTNAME="$(hostname)"    # the host's name as it is in Zabbix

ZBX_CONF=/etc/zabbix/zabbix_agentd.conf
sudo apt update && sudo apt install -y zabbix-agent
sudo sed -i -E '/^(Server|ServerActive|ListenIP|ListenPort|Hostname)=/d' "$ZBX_CONF"
printf 'Server=%s\nServerActive=%s\nListenIP=%s\nListenPort=%s\nHostname=%s\n' \
  "$ZBX_SERVER" "$ZBX_SERVER" "$ZBX_LISTEN_IP" "$ZBX_LISTEN_PORT" "$ZBX_HOSTNAME" \
  | sudo tee -a "$ZBX_CONF" >/dev/null
sudo systemctl enable zabbix-agent && sudo systemctl restart zabbix-agent
systemctl is-active zabbix-agent && sudo ss -tlnp | grep zabbix
