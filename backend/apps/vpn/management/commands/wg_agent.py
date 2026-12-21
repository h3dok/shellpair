import logging
import shutil
import signal
import time

from django.core.management.base import BaseCommand, CommandError
from django.db import Error as DatabaseError
from django.db import close_old_connections, connection

from apps.vpn.agent import POLL, Agent

log = logging.getLogger("apps.vpn.agent")


class Command(BaseCommand):
    help = "Keep the WireGuard interfaces of this network namespace in line with the database."

    def handle(self, *args, **options) -> None:
        for tool in ("wg", "ip", "nft"):
            if shutil.which(tool) is None:
                raise CommandError(
                    f"`{tool}` is not installed. The agent runs in the `wg` service of "
                    "docker-compose (wireguard-tools, iproute2, nftables, CAP_NET_ADMIN)."
                )
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")

        running = True

        def stop(*_: object) -> None:
            nonlocal running
            running = False

        # Interfaces are left as they are: they live in this namespace and go with it.
        signal.signal(signal.SIGTERM, stop)
        signal.signal(signal.SIGINT, stop)

        agent = Agent()
        log.info("vpn: agent started")
        while running:
            try:
                close_old_connections()
                agent.step()
            except DatabaseError as e:
                log.warning("vpn: database: %s", e)
                connection.close()
            time.sleep(POLL)
