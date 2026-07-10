# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added
- `--self-route-iface`/`SELF_ROUTE_IFACE`: handles a Border Router that shares this host's network namespace (e.g. an OTBR container run with `network_mode: host` on the same machine as this listener). Its RA is sourced from the host's own link-local address, and `ip -6 route add ... via <self> dev eth0` is rejected by the kernel as invalid regardless of the `onlink` flag. When `router_is_local()` detects this, the route is added directly via `self_route_iface` (e.g. `wpan0`) instead; without it configured, the route now fails fast with a clear error instead of silently and repeatedly failing on every RA.
- Multi-prefix per RA: a Border Router that advertises multiple ULA prefixes or routes in a single Router Advertisement now gets all of them configured (previously only the last one was). Affects `PacketParser` output shape: `prefixes` and `routes` are now lists.
- Operator warning when the same prefix is later advertised by a different router. The OS route is silently replaced by `ip route add`; the warning surfaces failover or misconfiguration.
- `CLEANUP_PREFIX_LENGTHS` env var on `bin/configure-ipv6-route.sh` to override the default `"64 48 32 16"` set of prefix lengths cleaned up before installing a new route.
- MIT `LICENSE`. The project was previously unlicensed, which legally blocked adoption.
- Release pipeline: pushing a `vX.Y.Z` tag now publishes the Python package to PyPI (via OIDC trusted publishing) and a multi-arch Docker image (amd64 + arm64) to both GHCR and Docker Hub.

### Fixed
- `--enable-rs` no longer crashes with `AttributeError` (`RouterSolicitor.send_solicitation()` was called as `.send()`).
- `--debug` now actually emits debug-level logs without also requiring `--verbose`.
- `bin/start.sh` now respects `-i`/`--interface` (was hardcoded to `ovs_eth2`).
- README documented a `--log-ignored` flag that does not exist; removed.

### Removed
- Four unused modules (`packet_handler.py`, `packet_filter.py`, `route_info.py`, `router_discovery.py`) that were not wired into the active code path.

## [0.1.0] - Unreleased

Initial MVP with end-to-end RA listening and route configuration. Not yet tagged.
