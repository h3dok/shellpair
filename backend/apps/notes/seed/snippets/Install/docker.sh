# Docker Engine from get.docker.com, then this user may run docker without sudo
# (log in again for the group to apply). Skipped if docker is already installed.
if ! command -v docker >/dev/null; then
  curl -fsSL https://get.docker.com | sudo sh
  sudo usermod -aG docker "$USER"
fi
docker --version
