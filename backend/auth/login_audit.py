"""成功登录的来源 IP / MAC 审计；只读 Linux 路由和 ARP 缓存。"""
from __future__ import annotations

import ipaddress
import json
import logging
from pathlib import Path
import re
import sys


logger = logging.getLogger("portal.auth.login")
_ROUTE_FILE = Path("/proc/net/route")
_ARP_FILE = Path("/proc/net/arp")
_MAC_PATTERN = re.compile(r"(?:[0-9a-f]{2}:){5}[0-9a-f]{2}\Z")


def _route_address(value: str) -> int:
    
    return int.from_bytes(bytes.fromhex(value), sys.byteorder)


def _mac_for_ipv4(address: ipaddress.IPv4Address) -> dict:
    unavailable = {"mac": None, "mac_interface": None}
    try:
        gateways = set()
        best = None
        rows = _ROUTE_FILE.read_text(encoding="ascii").splitlines()
        if len(rows) < 2:
            raise ValueError("No routing information")
        for line in rows[1:]:
            fields = line.split()
            if not fields:
                continue
            interface, destination, gateway, flags = fields[:4]
            if not int(flags, 16) & 1:  
                continue
            gateway_ip = _route_address(gateway)
            if gateway_ip:
                gateways.add(gateway_ip)
            mask = _route_address(fields[7])
            if int(address) & mask == _route_address(destination) & mask:
                rank = (mask.bit_count(), -int(fields[6]))
                if best is None or rank > best[0]:
                    best = (rank, interface, gateway_ip)

        
        if int(address) in gateways:
            return {**unavailable, "mac_status": "gateway"}
        if best is None or best[2] or best[1] == "lo":
            return {**unavailable, "mac_status": "not_on_link"}

        for line in _ARP_FILE.read_text(encoding="ascii").splitlines()[1:]:
            fields = line.split()
            if len(fields) < 6 or fields[0] != str(address) or fields[5] != best[1]:
                continue
            if not int(fields[2], 16) & 2:  
                return {**unavailable, "mac_status": "neighbor_incomplete"}
            mac = fields[3].lower()
            if (not _MAC_PATTERN.fullmatch(mac) or mac == "00:00:00:00:00:00"
                    or int(mac[:2], 16) & 1):
                return {**unavailable, "mac_status": "invalid_neighbor"}
            return {"mac": mac, "mac_interface": best[1], "mac_status": "arp_cache"}
        return {**unavailable, "mac_status": "not_in_cache"}
    except (OSError, ValueError, IndexError):
        return {**unavailable, "mac_status": "lookup_unavailable"}


def client_network(client_host: str | None) -> dict:
    result = {"client_ip": None, "mac": None, "mac_interface": None}
    if not client_host:
        return {**result, "mac_status": "missing_client_ip"}
    try:
        address = ipaddress.ip_address(client_host)
    except ValueError:
        return {**result, "mac_status": "invalid_client_ip"}
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
        address = address.ipv4_mapped
    result["client_ip"] = str(address)
    if (not isinstance(address, ipaddress.IPv4Address) or address.is_loopback
            or address.is_multicast or address.is_unspecified):
        return {**result, "mac_status": "unsupported_address"}
    return {**result, **_mac_for_ipv4(address)}


def record_successful_login(request, *, user_id: int, name: str) -> None:
    """Request.client 由受信代理处理；不自行信任 XFF 或客户端上报的 MAC。"""
    try:
        event = {
            "user_id": user_id,
            "name": name,
            "path": request.scope.get("path", ""),
            **client_network(request.client.host if request.client else None),
        }
        payload = json.dumps(event, ensure_ascii=False, separators=(",", ":"))
        payload = payload.replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
        logger.info("event=auth.login.success data=%s", payload)
    except Exception:
        
        pass
