"""WireGuard: configuration, checks, the reconcile plan and the status API.

No tunnel is brought up here: `plan.plan` is pure and `system` is only fed canned `ip` / `wg`
output, so the tests need neither WireGuard nor privileges.
"""

import time
from datetime import timedelta

import pytest
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import Client
from django.utils import timezone

from apps.vpn import agent, conf, keys, networks, system
from apps.vpn.models import Peer, Server, Tunnel, VPNState
from apps.vpn.plan import Interface, LinkState, firewall, plan
from apps.vpn.plan import Peer as WgPeer

PRIVATE = keys.generate_private_key()
SERVER = keys.public_key(keys.generate_private_key())
PSK = keys.generate_private_key()

CONF = f"""
[Interface]
PrivateKey = {PRIVATE}
Address = 10.8.0.2/32, fd00::2/128
DNS = 10.8.0.1
MTU = 1380
PostUp = rm -rf /   # wg-quick only, never run

[Peer]
PublicKey = {SERVER}
PresharedKey = {PSK}
Endpoint = vpn.example.com:51820
AllowedIPs = 10.8.0.0/24
AllowedIPs = 192.168.1.7/24, fd00::/64
PersistentKeepalive = 25
"""


def make_tunnel(name: str = "office", **fields) -> Tunnel:
    tunnel = Tunnel(name=name, **fields)
    tunnel.apply_config(conf.parse(CONF))
    tunnel.full_clean()
    tunnel.save()
    return tunnel


# --- keys and the .conf reader -------------------------------------------------------------


def test_keys_roundtrip():
    private = keys.generate_private_key()
    assert keys.check_key(private) == private
    assert len(keys.public_key(private)) == 44
    assert keys.public_key(private) != private


def test_bad_key_message_does_not_repeat_the_value():
    with pytest.raises(ValueError) as e:
        keys.check_key("not-a-key-but-maybe-a-secret", "private key")
    assert "not-a-key" not in str(e.value)


def test_conf_takes_what_wireguard_needs_only():
    parsed = conf.parse(CONF)
    assert parsed.private_key == PRIVATE
    assert parsed.addresses == ["10.8.0.2/32", "fd00::2/128"]
    assert parsed.mtu == 1380
    assert parsed.peer_public_key == SERVER
    assert parsed.preshared_key == PSK
    assert parsed.endpoint == "vpn.example.com:51820"
    assert parsed.allowed_ips == ["10.8.0.0/24", "192.168.1.7/24", "fd00::/64"]
    assert parsed.keepalive == 25
    assert PRIVATE not in repr(parsed)


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("[Peer]\nPublicKey = x\nEndpoint = a:1", "No PrivateKey"),
        ("[Interface]\nPrivateKey = x", "exactly one [Peer]"),
        ("[Interface]\nPrivateKey = x\n[Peer]\nPublicKey = a\n[Peer]\nPublicKey = b", "found 2"),
        ("[Interface]\nPrivateKey = x\n[Peer]\nPublicKey = a", "No Endpoint"),
        ("PrivateKey = x", "inside a section"),
        ("[Interface]\nPrivateKey = x\nMTU = big\n[Peer]\nPublicKey = a\nEndpoint = a:1", "MTU"),
    ],
)
def test_conf_errors(text, message):
    with pytest.raises(conf.ConfigError, match=message.replace("[", r"\[").replace("]", r"\]")):
        conf.parse(text)


# --- network checks ------------------------------------------------------------------------


def test_allowed_ips_are_normalized():
    assert networks.check_allowed_ips(["192.168.1.7/24", "10.0.0.1", "192.168.1.0/24"]) == [
        "192.168.1.0/24",
        "10.0.0.1/32",
    ]


@pytest.mark.parametrize(
    ("values", "message"),
    [
        (["0.0.0.0/0"], "all of the backend's traffic"),
        (["fd00::/64"], "IPv6"),
        (["office-lan"], "not a network"),
        ([], "at least one"),
        ("10.0.0.0/8", "list of strings"),
    ],
)
def test_allowed_ips_refused(values, message):
    with pytest.raises(ValueError, match=message):
        networks.check_allowed_ips(values)


@pytest.mark.parametrize("value", ["vpn.example.com", "host:0", "host:70000", ":51820", "a b:1"])
def test_endpoint_refused(value):
    with pytest.raises(ValueError, match="host:port"):
        networks.check_endpoint(value)


def test_endpoint_accepted():
    assert networks.check_endpoint(" vpn.example.com:51820 ") == "vpn.example.com:51820"
    assert networks.check_endpoint("[2001:db8::1]:51820") == "[2001:db8::1]:51820"


def test_overlap():
    with pytest.raises(ValueError, match=r"192.168.1.0/24 overlaps 192.168.0.0/16 of tunnel a"):
        networks.check_free(["192.168.1.0/24"], {"tunnel a": ["192.168.0.0/16"]})
    networks.check_free(["192.168.1.0/24"], {"tunnel a": ["10.0.0.0/8"]})


# --- the model -----------------------------------------------------------------------------


@pytest.mark.django_db
def test_import_keeps_ipv4_and_reports_ipv6():
    tunnel = Tunnel(name="office")
    ignored = tunnel.apply_config(conf.parse(CONF))
    tunnel.full_clean()
    tunnel.save()
    assert ignored == ["fd00::2/128", "fd00::/64"]
    assert tunnel.addresses == ["10.8.0.2/32"]
    assert tunnel.allowed_ips == ["10.8.0.0/24", "192.168.1.0/24"]
    assert tunnel.public_key == keys.public_key(PRIVATE)
    assert tunnel.interface == f"wgc{tunnel.pk}"
    # Encrypted at rest, readable again by the agent.
    assert PRIVATE not in tunnel.private_key_encrypted
    assert tunnel.get_private_key() == PRIVATE
    assert tunnel.get_preshared_key() == PSK


@pytest.mark.django_db
def test_second_tunnel_cannot_route_the_same_network():
    first = make_tunnel("office")
    other = Tunnel(name="warehouse")
    other.apply_config(conf.parse(CONF))
    with pytest.raises(ValidationError, match="overlaps .* of tunnel office"):
        other.full_clean()
    # Even while the first one is switched off: enabling it later must not conflict.
    Tunnel.objects.filter(pk=first.pk).update(enabled=False)
    with pytest.raises(ValidationError, match="of tunnel office"):
        other.full_clean()
    first.full_clean()  # a tunnel does not clash with itself


@pytest.mark.django_db
def test_tunnel_cannot_route_the_backends_own_network():
    VPNState.objects.create(pk=1, status={"local_networks": ["192.168.0.0/20"]})
    tunnel = Tunnel(name="office")
    tunnel.apply_config(conf.parse(CONF))
    with pytest.raises(ValidationError, match="the backend's own network"):
        tunnel.full_clean()


@pytest.mark.django_db
def test_every_change_bumps_the_revision():
    tunnel = make_tunnel()
    first = VPNState.load().revision
    tunnel.enabled = False
    tunnel.save()
    second = VPNState.load().revision
    tunnel.delete()
    assert first < second < VPNState.load().revision


# --- the plan ------------------------------------------------------------------------------


def iface(**changes) -> Interface:
    fields = {
        "name": "wgc1",
        "private_key": PRIVATE,
        "addresses": ("10.8.0.2/24",),
        "peers": (
            WgPeer(
                public_key=SERVER,
                allowed_ips=("10.8.0.0/24", "192.168.1.0/24"),
                endpoint="203.0.113.9:51820",
                preshared_key=PSK,
                keepalive=25,
            ),
        ),
    }
    return Interface(**{**fields, **changes})


def settled(desired: Interface, handshake: float = 0) -> dict[str, LinkState]:
    return {
        desired.name: LinkState(
            up=True,
            mtu=desired.mtu or 1420,
            addresses=set(desired.addresses),
            routes=desired.routes(),
            handshakes={p.public_key: int(handshake) for p in desired.peers},
        )
    }


def argvs(commands) -> list[str]:
    return [" ".join(c.argv) for c in commands]


def test_new_tunnel_is_brought_up_in_order():
    commands = plan([iface(mtu=1380)], {}, {}, now=0)
    assert argvs(commands) == [
        "ip link add wgc1 type wireguard",
        "wg syncconf wgc1 /dev/stdin",
        "ip address add 10.8.0.2/24 dev wgc1",
        "ip link set wgc1 mtu 1380",
        "ip link set wgc1 up",
        # 10.8.0.0/24 comes with the address; only the LAN behind the server needs a route.
        "ip route replace 192.168.1.0/24 dev wgc1",
    ]


def test_keys_travel_on_stdin_only():
    commands = plan([iface()], {}, {}, now=0)
    for command in commands:
        assert PRIVATE not in " ".join(command.argv)
        assert PSK not in " ".join(command.argv)
        assert PRIVATE not in repr(command)
    sync = commands[1]
    assert f"PrivateKey = {PRIVATE}" in sync.input
    assert f"PresharedKey = {PSK}" in sync.input
    assert "AllowedIPs = 10.8.0.0/24, 192.168.1.0/24" in sync.input
    assert sync.digest == iface().digest()


def test_nothing_to_do_when_settled():
    desired = iface()
    assert plan([desired], settled(desired), {"wgc1": desired.digest()}, now=0) == []


def test_agent_restart_loads_the_configuration_once_more():
    desired = iface()
    assert argvs(plan([desired], settled(desired), {}, now=0)) == ["wg syncconf wgc1 /dev/stdin"]


def test_changed_networks_move_routes_and_reload():
    old = iface()
    new = iface(
        addresses=("10.8.0.3/24",),
        peers=(WgPeer(public_key=SERVER, allowed_ips=("10.8.0.0/24", "172.16.0.0/16")),),
    )
    commands = plan([new], settled(old), {"wgc1": old.digest()}, now=0)
    assert argvs(commands) == [
        "wg syncconf wgc1 /dev/stdin",
        "ip address del 10.8.0.2/24 dev wgc1",
        "ip address add 10.8.0.3/24 dev wgc1",
        "ip route del 192.168.1.0/24 dev wgc1",
        "ip route replace 172.16.0.0/16 dev wgc1",
    ]


def test_removed_tunnel_is_deleted_and_foreign_interfaces_are_left_alone():
    actual = {"wgc7": LinkState(up=True), "wg0": LinkState(up=True), "eth0": LinkState(up=True)}
    assert argvs(plan([], actual, {}, now=0)) == ["ip link del wgc7"]


def test_silent_server_with_a_dns_name_is_resolved_again():
    now = time.time()
    named = iface(peers=(WgPeer(public_key=SERVER, allowed_ips=("10.9.0.0/24",), endpoint="h.example:1"),))
    applied = {"wgc1": named.digest()}
    assert plan([named], settled(named, handshake=now - 30), applied, now) == []
    assert argvs(plan([named], settled(named, handshake=now - 600), applied, now)) == [
        f"wg set wgc1 peer {SERVER} endpoint h.example:1"
    ]
    # An IP address has nothing to resolve.
    fixed = iface()
    assert plan([fixed], settled(fixed), {"wgc1": fixed.digest()}, now) == []


# --- reading the system --------------------------------------------------------------------

DUMP = "\n".join(
    [
        f"wgc1\t{PRIVATE}\t{keys.public_key(PRIVATE)}\t40000\toff",
        f"wgc1\t{SERVER}\t{PSK}\t203.0.113.9:51820\t10.8.0.0/24,192.168.1.0/24\t1700000000\t92\t180\t25",
        f"wgc2\t{PRIVATE}\t{keys.public_key(PRIVATE)}\t40001\toff",
        f"wgc2\t{SERVER}\t(none)\t(none)\t(none)\t0\t0\t0\toff",
    ]
)


def test_dump_is_read_without_keys():
    shown = system.parse_dump(DUMP)
    assert PRIVATE not in str(shown) and PSK not in str(shown)
    assert shown["wgc1"]["listen_port"] == 40000
    assert shown["wgc1"]["peers"] == [
        {
            "public_key": SERVER,
            "endpoint": "203.0.113.9:51820",
            "allowed_ips": ["10.8.0.0/24", "192.168.1.0/24"],
            "latest_handshake": 1700000000,
            "rx": 92,
            "tx": 180,
            "keepalive": 25,
        }
    ]
    assert shown["wgc2"]["peers"][0]["endpoint"] == ""
    assert shown["wgc2"]["peers"][0]["allowed_ips"] == []


def test_link_states_from_ip_output():
    links = [
        {"ifname": "wgc1", "flags": ["POINTOPOINT", "NOARP", "UP", "LOWER_UP"], "mtu": 1420},
        {"ifname": "wg0", "flags": ["UP"], "mtu": 1420},
    ]
    addresses = [
        {"ifname": "lo", "addr_info": [{"family": "inet", "local": "127.0.0.1", "prefixlen": 8}]},
        {"ifname": "eth0", "addr_info": [{"family": "inet", "local": "172.18.0.5", "prefixlen": 16}]},
        {"ifname": "wgc1", "addr_info": [{"family": "inet", "local": "10.8.0.2", "prefixlen": 24}]},
    ]
    routes = [
        {"dst": "default", "gateway": "172.18.0.1", "dev": "eth0"},
        {"dst": "10.8.0.0/24", "dev": "wgc1", "protocol": "kernel"},
        {"dst": "192.168.1.0/24", "dev": "wgc1", "scope": "link"},
        {"dst": "10.1.2.3", "dev": "wgc1", "scope": "link"},
    ]
    states = system.link_states(links, addresses, routes, system.parse_dump(DUMP))
    assert list(states) == ["wgc1"]
    state = states["wgc1"]
    assert state.up and state.mtu == 1420
    assert state.addresses == {"10.8.0.2/24"}
    assert state.routes == {"192.168.1.0/24", "10.1.2.3/32"}
    assert state.handshakes == {SERVER: 1700000000}
    assert system.local_networks(addresses) == ["172.18.0.0/16"]


def test_failed_command_reports_the_specific_line():
    script = "echo \"Name or service not known: \\`h:1'\" >&2; echo 'Configuration parsing error' >&2; exit 1"
    with pytest.raises(system.CommandError) as e:
        system.run(("sh", "-c", script))
    assert str(e.value).endswith("Name or service not known: `h:1'")
    with pytest.raises(system.CommandError, match="exit code 3"):
        system.run(("sh", "-c", "exit 3"))
    with pytest.raises(system.CommandError, match="no answer in 0 s"):
        system.run(("sleep", "5"), timeout=0.2)
    assert system.run(("sh", "-c", "cat"), input="keys go here") == "keys go here"


# --- the agent -----------------------------------------------------------------------------


@pytest.mark.django_db
def test_desired_state_has_enabled_tunnels_only():
    tunnel = make_tunnel("office")
    Tunnel.objects.create(
        name="off", enabled=False, private_key_encrypted="x", peer_public_key=SERVER,
        endpoint="h:1", addresses=["10.7.0.2/32"], allowed_ips=["10.7.0.0/24"],
    )
    (desired,) = agent.desired_state()
    assert desired.name == tunnel.interface
    assert desired.private_key == PRIVATE
    assert desired.mtu == 1380
    assert desired.peers[0].preshared_key == PSK
    assert desired.peers[0].allowed_ips == ("10.8.0.0/24", "192.168.1.0/24")


def test_failure_stops_that_interface_only(monkeypatch):
    ran = []

    def run(argv, input=None):
        ran.append(" ".join(argv))
        if argv[:2] == ("wg", "syncconf") and argv[2] == "wgc1":
            raise system.CommandError("wg syncconf wgc1 /dev/stdin: Name or service not known")

    monkeypatch.setattr(system, "run", run)
    other = iface(name="wgc2", addresses=("10.9.0.2/32",), peers=(WgPeer(SERVER, ("10.9.0.0/24",)),))
    applied = {"wgc1": "stale"}
    errors = agent.execute(plan([iface(), other], {}, applied, now=0), applied)
    assert errors == {"wgc1": "wg syncconf wgc1 /dev/stdin: Name or service not known"}
    assert "ip link set wgc1 up" not in ran  # the rest of wgc1 was skipped
    assert "ip link set wgc2 up" in ran  # wgc2 went through
    assert applied == {"wgc2": other.digest()}  # wgc1 is loaded again next time


# --- status API ----------------------------------------------------------------------------


def report(tunnel: Tunnel, handshake: float, age: float = 1, errors: dict | None = None) -> None:
    VPNState.objects.update_or_create(
        pk=1,
        defaults={
            "status_at": timezone.now() - timedelta(seconds=age),
            "status": {
                "errors": errors or {},
                "local_networks": [],
                "interfaces": {
                    tunnel.interface: {
                        "public_key": tunnel.public_key,
                        "listen_port": 40000,
                        "peers": [
                            {
                                "public_key": SERVER,
                                "endpoint": "203.0.113.9:51820",
                                "allowed_ips": tunnel.allowed_ips,
                                "latest_handshake": int(handshake),
                                "rx": 92,
                                "tx": 180,
                                "keepalive": 25,
                            }
                        ],
                    }
                },
            },
        },
    )


@pytest.fixture
def api(db) -> Client:
    client = Client()
    client.force_login(get_user_model().objects.create_user("op", password="pw"))
    return client


def test_status_needs_login(db):
    assert Client().get("/api/vpn/status/").status_code == 403


def test_status_states(api):
    tunnel = make_tunnel()

    def state() -> dict:
        return api.get("/api/vpn/status/").json()

    # No agent has reported yet: nobody can tell.
    assert state()["agent"]["online"] is False
    assert state()["tunnels"][0]["state"] == "unknown"

    report(tunnel, handshake=time.time() - 20)
    body = state()
    assert body["agent"]["online"] is True
    assert body["tunnels"][0] == {
        "id": tunnel.pk,
        "name": "office",
        "enabled": True,
        "interface": tunnel.interface,
        "endpoint": "vpn.example.com:51820",
        "allowed_ips": ["10.8.0.0/24", "192.168.1.0/24"],
        "state": "up",
        "error": "",
        "latest_handshake": body["tunnels"][0]["latest_handshake"],
        "rx": 92,
        "tx": 180,
    }
    assert PRIVATE not in str(body) and PSK not in str(body)

    report(tunnel, handshake=0)
    assert state()["tunnels"][0]["state"] == "down"
    assert state()["tunnels"][0]["latest_handshake"] is None

    report(tunnel, handshake=0, errors={tunnel.interface: "wg syncconf: Name or service not known"})
    assert state()["tunnels"][0]["state"] == "error"
    assert "not known" in state()["tunnels"][0]["error"]

    report(tunnel, handshake=time.time(), age=120)  # the agent went away
    assert state()["tunnels"][0]["state"] == "unknown"

    VPNState.objects.filter(pk=1).update(status={"interfaces": {}}, status_at=timezone.now())
    assert state()["tunnels"][0]["state"] == "pending"

    Tunnel.objects.update(enabled=False)
    assert state()["tunnels"][0]["state"] == "disabled"


# --- tunnels API ---------------------------------------------------------------------------


def post(api: Client, data: dict, method: str = "post", path: str = "/api/vpn/tunnels/"):
    return getattr(api, method)(path, data, content_type="application/json")


def test_api_creates_a_tunnel_from_a_conf_and_never_returns_keys(api):
    response = post(api, {"name": "office", "config": CONF})
    assert response.status_code == 201, response.content
    body = response.json()
    assert body["interface"] == f"wgc{body['id']}"
    assert body["public_key"] == keys.public_key(PRIVATE)
    assert body["addresses"] == ["10.8.0.2/32"]
    assert body["allowed_ips"] == ["10.8.0.0/24", "192.168.1.0/24"]
    assert body["endpoint"] == "vpn.example.com:51820"
    assert body["has_preshared_key"] is True
    assert body["ignored"] == ["fd00::2/128", "fd00::/64"]
    assert "config" not in body
    listed = api.get("/api/vpn/tunnels/").content.decode()
    assert PRIVATE not in listed and PSK not in listed and PRIVATE not in str(body)
    assert Tunnel.objects.get().get_private_key() == PRIVATE


def test_edit_form_gets_the_whole_configuration_back(api):
    tunnel_id = post(api, {"name": "office", "config": CONF}).json()["id"]
    path = f"/api/vpn/tunnels/{tunnel_id}/config/"
    assert Client().get(path).status_code == 403  # signed in only
    text = api.get(path).json()["config"]
    assert text == (
        "[Interface]\n"
        f"PrivateKey = {PRIVATE}\n"
        "Address = 10.8.0.2/32\n"
        "MTU = 1380\n"
        "\n"
        "[Peer]\n"
        f"PublicKey = {SERVER}\n"
        f"PresharedKey = {PSK}\n"
        "Endpoint = vpn.example.com:51820\n"
        "AllowedIPs = 10.8.0.0/24, 192.168.1.0/24\n"
        "PersistentKeepalive = 25\n"
    )
    # What comes back can be edited and saved as it is.
    edited = text.replace("192.168.1.0/24", "192.168.2.0/24")
    body = post(api, {"config": edited}, "patch", f"/api/vpn/tunnels/{tunnel_id}/").json()
    assert body["allowed_ips"] == ["10.8.0.0/24", "192.168.2.0/24"]
    assert Tunnel.objects.get().get_private_key() == PRIVATE
    # A file without the optional lines comes back without them.
    bare = Tunnel(name="bare")
    bare.apply_config(conf.parse(f"[Interface]\nPrivateKey = {PRIVATE}\nAddress = 10.9.0.2/32\n[Peer]\nPublicKey = {SERVER}\nEndpoint = h:1\nAllowedIPs = 10.9.0.0/24"))
    assert "MTU" not in bare.config_text() and "PresharedKey" not in bare.config_text()
    assert "PersistentKeepalive" not in bare.config_text()


def test_api_full_tunnel_conf_is_refused_with_the_way_out(api):
    full = CONF.replace("AllowedIPs = 10.8.0.0/24", "AllowedIPs = 0.0.0.0/0")
    response = post(api, {"name": "office", "config": full})
    assert response.status_code == 400
    assert "Put the networks behind the server there instead" in response.json()["config"][0]


def test_api_errors_land_on_the_form(api):
    assert post(api, {"name": "office"}).json() == {
        "config": ["Paste the client configuration from the WireGuard server."]
    }
    assert "No PrivateKey" in post(api, {"name": "a", "config": "[Peer]\nPublicKey = x"}).json()["config"][0]
    bad_key = CONF.replace(PRIVATE, "not-a-key")
    assert "private key" in post(api, {"name": "a", "config": bad_key}).json()["config"][0]
    post(api, {"name": "office", "config": CONF})
    assert "name" in post(api, {"name": "office", "config": CONF}).json()
    assert "overlaps" in post(api, {"name": "second", "config": CONF}).json()["config"][0]


def test_api_renames_and_switches_without_the_conf_and_replaces_it_with_one(api):
    tunnel_id = post(api, {"name": "office", "config": CONF}).json()["id"]
    path = f"/api/vpn/tunnels/{tunnel_id}/"
    revision = VPNState.load().revision
    body = post(api, {"name": "hq", "enabled": False}, "patch", path).json()
    assert (body["name"], body["enabled"]) == ("hq", False)
    assert Tunnel.objects.get().get_private_key() == PRIVATE  # the keys stay
    assert VPNState.load().revision > revision  # the agent hears about it
    # Anything else changes by pasting the file again.
    moved = CONF.replace("vpn.example.com:51820", "203.0.113.9:51820")
    body = post(api, {"config": moved}, "patch", path).json()
    assert body["endpoint"] == "203.0.113.9:51820" and body["name"] == "hq"
    assert api.delete(path).status_code == 204
    assert not Tunnel.objects.exists()


def test_api_needs_login(db):
    assert Client().get("/api/vpn/tunnels/").status_code == 403
    assert post(Client(), {"name": "office", "config": CONF}).status_code == 403


# --- the server and its peers --------------------------------------------------------------


def put_server(api: Client, **data):
    return api.put("/api/vpn/server/", data, content_type="application/json")


def add_peer(api: Client, name: str):
    return post(api, {"name": name}, path="/api/vpn/peers/")


def test_server_is_set_up_once_and_keeps_its_key(api):
    assert api.get("/api/vpn/server/").json() is None
    response = put_server(api, host="shellpair.example.com")
    assert response.status_code == 200, response.content
    body = response.json()
    assert (body["port"], body["endpoint"]) == (51820, "shellpair.example.com:51820")
    assert body["subnet"] == "10.88.0.0/24" and body["address"] == "10.88.0.1"
    assert len(body["public_key"]) == 44 and "private" not in str(body)
    again = put_server(api, enabled=False, port=51825).json()  # a partial change keeps the rest
    assert again["public_key"] == body["public_key"] and again["enabled"] is False
    assert again["endpoint"] == "shellpair.example.com:51825"


def test_server_checks(api):
    make_tunnel("office")  # routes 10.8.0.0/24 and 192.168.1.0/24
    assert "host" in put_server(api).json()
    assert "not an IPv4 network" in put_server(api, host="h", subnet="lan").json()["subnet"][0]
    assert "of tunnel office" in put_server(api, host="h", subnet="192.168.1.0/24").json()["subnet"][0]
    assert "port" in put_server(api, host="h", port=70000).json()
    assert put_server(api, host="203.0.113.5", port=443, subnet="172.20.0.1/28").json()["subnet"] == "172.20.0.0/28"


def test_peer_needs_a_server(api):
    assert add_peer(api, "laptop").json() == {"name": ["Set up the server first."]}


def test_peer_is_a_name_and_gets_an_address_and_a_config(api):
    server = put_server(api, host="shellpair.example.com", port=51821).json()
    response = add_peer(api, "my-laptop")
    assert response.status_code == 201, response.content
    body = response.json()
    assert body["address"] == "10.88.0.2"
    peer = Peer.objects.get()
    config = conf.parse(body["config"])  # a file wg-quick (and our own reader) accepts
    assert keys.public_key(config.private_key) == peer.public_key  # the key that was handed out
    assert config.addresses == ["10.88.0.2/32"]
    assert config.peer_public_key == server["public_key"]
    assert config.preshared_key == peer.get_preshared_key() != ""
    assert config.endpoint == "shellpair.example.com:51821"
    assert config.allowed_ips == ["10.88.0.0/24"] and config.keepalive == 25
    # The private key is not kept anywhere and is never returned again.
    listed = api.get("/api/vpn/peers/").json()
    assert listed[0]["config"] is None and config.private_key not in str(listed)
    assert config.preshared_key not in str(listed)
    # The next peer takes the next address; a name is taken once.
    assert add_peer(api, "web-nat-01").json()["address"] == "10.88.0.3"
    assert "name" in add_peer(api, "my-laptop").json()


def test_rotate_replaces_the_keys(api):
    put_server(api, host="h")
    first = add_peer(api, "nat-01").json()
    path = f"/api/vpn/peers/{first['id']}/"
    rotated = post(api, {}, path=path + "rotate/").json()
    assert rotated["public_key"] != first["public_key"] and rotated["address"] == first["address"]
    assert keys.public_key(conf.parse(rotated["config"]).private_key) == rotated["public_key"]
    renamed = post(api, {"name": "nat-1", "enabled": False}, "patch", path).json()
    assert (renamed["name"], renamed["enabled"], renamed["config"]) == ("nat-1", False, None)
    assert renamed["public_key"] == rotated["public_key"]


def test_server_with_peers_keeps_its_subnet_and_cannot_be_deleted(api):
    put_server(api, host="h")
    peer_id = add_peer(api, "nat-01").json()["id"]
    assert "Delete them before" in put_server(api, subnet="10.89.0.0/24").json()["subnet"][0]
    assert api.delete("/api/vpn/server/").status_code == 409
    api.delete(f"/api/vpn/peers/{peer_id}/")
    assert put_server(api, subnet="10.89.0.0/24").json()["address"] == "10.89.0.1"
    assert api.delete("/api/vpn/server/").status_code == 204
    assert api.get("/api/vpn/server/").json() is None


def test_subnet_full(api):
    put_server(api, host="h", subnet="10.88.0.0/29")  # .1 server, .2 to .6 peers
    for n in range(5):
        assert add_peer(api, f"p{n}").status_code == 201
    assert "no free address" in str(add_peer(api, "p5").json())


def test_a_tunnel_cannot_route_the_servers_subnet(api):
    put_server(api, host="h")
    other = Tunnel(name="t")
    other.apply_config(conf.parse(CONF.replace("192.168.1.7/24", "10.88.0.0/16")))
    with pytest.raises(ValidationError, match="the VPN server's subnet"):
        other.full_clean()


def test_server_interface_in_the_desired_state(api):
    put_server(api, host="h", port=51823)
    add_peer(api, "nat-01")
    add_peer(api, "laptop")
    off = add_peer(api, "off").json()
    post(api, {"enabled": False}, "patch", f"/api/vpn/peers/{off['id']}/")
    (server,) = agent.desired_state()
    assert server.name == "wgs0" and server.listen_port == 51823
    assert server.addresses == ("10.88.0.1/24",)
    assert sorted(p.allowed_ips for p in server.peers) == [("10.88.0.2/32",), ("10.88.0.3/32",)]
    assert all(p.preshared_key and not p.endpoint for p in server.peers)
    commands = plan([server], {}, {}, now=0)
    assert "ListenPort = 51823" in commands[1].input
    # Peer addresses are inside the server's own subnet: no route of their own.
    assert not [a for a in argvs(commands) if "route" in a]
    Server.objects.update(enabled=False)
    assert agent.desired_state() == []


def test_status_of_server_and_peers(api):
    put_server(api, host="h")
    peer = Peer.objects.get(pk=add_peer(api, "nat-01").json()["id"])
    quiet = Peer.objects.get(pk=add_peer(api, "nat-02").json()["id"])

    def seen(public_key: str, handshake: float) -> dict:
        return {
            "public_key": public_key, "endpoint": "198.51.100.7:40123" if handshake else "",
            "allowed_ips": [], "latest_handshake": int(handshake), "rx": 10, "tx": 20, "keepalive": 0,
        }

    body = api.get("/api/vpn/status/").json()
    assert body["server"]["state"] == "unknown" and body["peers"][0]["state"] == "unknown"
    VPNState.objects.filter(pk=1).update(
        status_at=timezone.now(),
        status={"interfaces": {"wgs0": {"public_key": "x", "listen_port": 51820, "peers": [
            seen(peer.public_key, time.time() - 5), seen(quiet.public_key, 0),
        ]}}},
    )
    body = api.get("/api/vpn/status/").json()
    assert body["server"] == {"state": "up", "error": ""}
    by_id = {p["id"]: p for p in body["peers"]}
    assert by_id[peer.pk]["state"] == "up" and by_id[peer.pk]["remote"] == "198.51.100.7:40123"
    assert by_id[quiet.pk]["state"] == "down" and by_id[quiet.pk]["latest_handshake"] is None


def test_firewall_failure_keeps_everything_down(db, monkeypatch):
    make_tunnel()
    ran = []

    def run(argv, input=None, timeout=20):
        ran.append(" ".join(argv))
        if argv[0] == "nft":
            raise system.CommandError("nft -f /dev/stdin: Operation not supported")
        return ""

    monkeypatch.setattr(system, "run", run)
    monkeypatch.setattr(system, "read_state", lambda: ({"wgc1": LinkState(up=True)}, [], {}))
    worker = agent.Agent()
    worker.reconcile()
    assert worker.errors == {"firewall": "nft -f /dev/stdin: Operation not supported"}
    assert "ip link del wgc1" in ran  # what was up is taken down
    assert not any(a.startswith("wg syncconf") for a in ran)  # and nothing is brought up
    VPNState.objects.filter(pk=1).update(status={"errors": worker.errors}, status_at=timezone.now())
    from apps.vpn import status

    body = status.payload()
    assert "not supported" in body["agent"]["firewall_error"]
    assert body["tunnels"][0]["state"] == "error"


def test_firewall_is_loaded_once_and_again_when_it_changes_or_is_gone(api, monkeypatch):
    ran = []
    gone = False

    def run(argv, input=None, timeout=20):
        ran.append((" ".join(argv), input))
        if argv[:2] == ["nft", "list"] and gone:
            raise system.CommandError("No such file or directory")
        return ""

    monkeypatch.setattr(system, "run", run)
    worker = agent.Agent()
    assert worker.ensure_firewall() == ""
    assert ran == [("nft -f /dev/stdin", firewall())]
    assert worker.ensure_firewall() == "" and ran[-1][0] == "nft list table inet shellpair_vpn"
    gone = True
    assert worker.ensure_firewall() == "" and ran[-1] == ("nft -f /dev/stdin", firewall())
    gone = False
    # A peer that may open ShellPair changes the ruleset, so it is loaded again.
    put_server(api, host="h")
    post(api, {"name": "laptop", "ui_access": True}, path="/api/vpn/peers/")
    assert worker.ensure_firewall() == ""
    assert ran[-1] == ("nft -f /dev/stdin", firewall(["10.88.0.2"]))


def test_only_peers_with_the_flag_may_open_shellpair(api):
    put_server(api, host="h")
    server_peer = add_peer(api, "web-nat-01").json()
    laptop = post(api, {"name": "laptop", "ui_access": True}, path="/api/vpn/peers/").json()
    assert server_peer["ui_access"] is False and laptop["ui_access"] is True
    assert agent.ui_sources() == [laptop["address"]]
    rules = firewall(agent.ui_sources())
    assert 'iifname "wgs*" ip saddr { 10.88.0.3 } tcp dport { 3000, 8000 } accept' in rules
    assert server_peer["address"] not in rules
    # The exception sits before the final drop of the input chain, and nothing is forwarded.
    assert rules.index("tcp dport") < rules.index("        drop")
    assert 'iifname "wgs*" drop' in rules and 'oifname "wgs*" drop' in rules
    # Without such peers there is no exception at all; a switched-off peer loses it.
    assert "tcp dport" not in firewall()
    post(api, {"enabled": False}, "patch", f"/api/vpn/peers/{laptop['id']}/")
    assert agent.ui_sources() == []
