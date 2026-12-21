sudo apt update && sudo apt upgrade -y
sudo apt install -y net-tools bash-completion
sudo mkdir -p /etc/systemd/journald.conf.d
printf '[Journal]\nSystemMaxUse=200M\n' | sudo tee /etc/systemd/journald.conf.d/limit.conf >/dev/null
sudo systemctl restart systemd-journald
grep -q '# prepare-debian' ~/.bashrc || cat >> ~/.bashrc <<'EOF'
# prepare-debian
alias l='ls -al --color=auto'
alias i='sudo ifconfig'
alias n='sudo netstat -plntu'
alias ls='ls --color=auto'
alias grep='grep --color=auto'
if ! shopt -oq posix && [ -f /usr/share/bash-completion/bash_completion ]; then
  . /usr/share/bash-completion/bash_completion
fi
EOF
. ~/.bashrc
