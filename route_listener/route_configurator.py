"""Route configuration module for IPv6 routes."""

import os
import subprocess
from dataclasses import dataclass

from .config import DEFAULT_INTERFACE
from .logger import Logger


@dataclass
class Route:
    """Represents an IPv6 route."""

    prefix: str
    router: str | None
    interface: str
    is_prefix: bool = False  # Whether this is a prefix (on-link) or route (off-link)

    def __str__(self) -> str:
        return f"{self.prefix} via {self.router} ({'prefix' if self.is_prefix else 'route'})"

    def is_ula(self) -> bool:
        """Check if this is a ULA prefix (starts with 'fd')."""
        return self.prefix.startswith("fd")

    def get_route_key(self) -> str:
        """Get a unique key for this route."""
        # Remove any existing prefix length notation
        base_prefix = self.prefix.split("/")[0]
        return f"{base_prefix}|{self.router}|{self.interface}|{self.is_prefix}"


def router_is_local(router: str, iface: str) -> bool:
    """Check whether an RA's advertised router address is actually this
    host's own address on iface.

    This happens when the Border Router shares this host's network
    namespace (e.g. an OTBR container running with network_mode: host on
    the same machine as this listener) - its RA is sourced from the host's
    own link-local address. A route via your own address as the gateway is
    invalid at the kernel level ("RTNETLINK answers: Invalid argument"),
    regardless of the 'onlink' flag, so callers need to detect this case and
    route directly through a different interface instead.
    """
    try:
        result = subprocess.run(
            ["ip", "-6", "addr", "show", "dev", iface, "scope", "link"],
            capture_output=True,
            text=True,
            check=False,
        )
        return router in result.stdout
    except Exception:
        # If we can't determine this, fall back to the previous behavior
        # (attempt the normal gateway route) rather than silently skipping it.
        return False


class RouteExecutor:
    """Handles the actual execution of route configuration commands."""

    def __init__(
        self,
        logger: Logger,
        interface: str = DEFAULT_INTERFACE,
        self_route_iface: str | None = None,
    ):
        """Initialize route executor.

        Args:
            logger: Logger instance for output
            interface: Network interface to use (default: eth0)
            self_route_iface: Interface to route directly through when the RA's
                router turns out to be this host's own address on `interface`
                (see `router_is_local`). Typically the Border Router's own
                mesh interface, e.g. `wpan0` for a co-located OTBR.
        """
        self.logger = logger
        self.interface = interface
        self.self_route_iface = self_route_iface
        self.script_path = os.path.join(
            os.path.dirname(__file__), "..", "bin", "configure-ipv6-route.sh"
        )

    def execute(self, route: Route, prefix_len: int) -> bool:
        """Execute the route configuration command.

        Args:
            route: The route to configure
            prefix_len: Prefix length

        Returns:
            bool: True if configuration was successful, False otherwise
        """
        try:
            # Set environment variables for the script
            env = os.environ.copy()
            env["PREFIX"] = route.prefix
            env["PREFIX_LEN"] = str(prefix_len)
            env["IS_PREFIX"] = "1" if route.is_prefix else "0"

            direct = route.router is not None and router_is_local(route.router, self.interface)
            if direct:
                if not self.self_route_iface:
                    self.logger.error(
                        f"⚠️  Router {route.router} for {route.prefix}/{prefix_len} is this "
                        f"host's own address on {self.interface} (the Border Router shares "
                        f"this host's network namespace). A gateway route via yourself is "
                        f"invalid, so this route cannot be added as-is. Set "
                        f"--self-route-iface/SELF_ROUTE_IFACE to the interface that actually "
                        f"leads to the mesh (e.g. wpan0 for a co-located OTBR) to route it "
                        f"directly instead."
                    )
                    return False
                self.logger.info(
                    f"🔁 Router {route.router} is this host's own address on {self.interface}; "
                    f"routing {route.prefix}/{prefix_len} directly via "
                    f"{self.self_route_iface} instead"
                )
                env["IFACE"] = self.self_route_iface
                env["DIRECT"] = "1"
            else:
                env["IFACE"] = self.interface
                env["DIRECT"] = "0"
                if route.router:
                    env["ROUTER"] = route.router

            # Log the parameters before running the script
            self.logger.info("🔍 Running script with parameters:")
            self.logger.info(f"   PREFIX: {route.prefix}")
            self.logger.info(f"   PREFIX_LEN: {prefix_len}")
            self.logger.info(f"   IFACE: {env['IFACE']}")
            if env.get("ROUTER"):
                self.logger.info(f"   ROUTER: {env['ROUTER']}")
            elif not direct:
                self.logger.error("⚠️  No router address provided")
            self.logger.info(f"   TYPE: {'prefix' if route.is_prefix else 'route'}")

            # Run the script and capture output
            result = subprocess.run(
                [self.script_path], env=env, capture_output=True, text=True, check=False
            )

            # Check the return code
            kind = "Prefix" if route.is_prefix else "Route"
            kind_lower = "prefix" if route.is_prefix else "route"
            if result.returncode == 0:
                self.logger.info(f"✅ {kind} configured successfully: {result.stdout}")
                return True
            else:
                self.logger.error(f"❌ Failed to configure {kind_lower}: {result.stderr}")
                self.logger.debug(f"Command output: {result.stdout}")
                self.logger.debug(f"Command error: {result.stderr}")
                self.logger.debug(f"Return code: {result.returncode}")
                return False

        except Exception as e:
            self.logger.error(f"❌ Unexpected error during route configuration: {e!s}")
            self.logger.debug(f"Error details: {e!s}")
            return False


class RouteConfigurator:
    """Handles IPv6 route configuration."""

    def __init__(
        self,
        logger: Logger,
        interface: str = DEFAULT_INTERFACE,
        self_route_iface: str | None = None,
    ):
        """Initialize route configurator.

        Args:
            logger: Logger instance for output
            interface: Network interface to use (default: eth0)
            self_route_iface: Interface to route directly through when a Border
                Router's RA turns out to be sourced from this host's own address
                on `interface` (see `router_is_local`). Typically the interface
                a co-located Border Router uses for its mesh, e.g. `wpan0`.
        """
        self.logger = logger
        self.interface = interface
        self.seen_routes: set[str] = set()
        # Track the most recent router that advertised each prefix, so we can
        # warn when a different router takes over (the OS route silently
        # changes; this surface lets us notice).
        self.prefix_to_router: dict[str, str] = {}
        self.executor = RouteExecutor(logger, interface, self_route_iface=self_route_iface)

    def is_configured(self, prefix: str, prefix_len: int, is_prefix: bool = False) -> bool:
        """Check if a route is already configured.

        Args:
            prefix: IPv6 prefix to check
            prefix_len: Prefix length
            is_prefix: Whether this is a prefix (on-link) or route (off-link)

        Returns:
            bool: True if the route is already configured, False otherwise
        """
        # Create a Route object to get the route key
        route = Route(prefix, None, self.interface, is_prefix)
        route_key = route.get_route_key()
        return route_key in self.seen_routes

    def configure(
        self,
        prefix: str,
        prefix_len: int,
        router: str | None = None,
        is_prefix: bool = False,
    ) -> None:
        """Configure a route for the given prefix.

        Args:
            prefix: IPv6 prefix to configure
            prefix_len: Prefix length
            router: Router address (optional)
            is_prefix: Whether this is a prefix (on-link) or route (off-link)
        """
        # Create a Route object
        route = Route(prefix, router, self.interface, is_prefix)

        # Skip if we've seen this route before
        route_key = route.get_route_key()
        if route_key in self.seen_routes:
            self.logger.info(
                f"⏭️  {'Prefix' if is_prefix else 'Route'} already configured: {prefix}/{prefix_len}"
            )
            return

        # Warn if a different router previously advertised this prefix - the
        # ip command will overwrite the existing route, which is silent in the
        # OS but worth flagging since it usually means failover or a config
        # change.
        base_prefix = prefix.split("/")[0]
        previous_router = self.prefix_to_router.get(base_prefix)
        if router and previous_router and previous_router != router:
            self.logger.error(
                f"⚠️  Prefix {prefix}/{prefix_len} now advertised by {router}; "
                f"previously configured via {previous_router}. Existing route "
                f"will be replaced."
            )

        self.logger.info(
            f"🔧 Configuring {'prefix' if is_prefix else 'route'} for {prefix}/{prefix_len}"
        )

        # Execute the route configuration
        if self.executor.execute(route, prefix_len):
            self.seen_routes.add(route_key)
            if router:
                self.prefix_to_router[base_prefix] = router

    def process_packet_info(self, packet_info: dict) -> None:
        """Process packet information from a Router Advertisement.

        Args:
            packet_info: Dictionary containing packet information:
                - src_ip: Source IP address of the Router Advertisement
                - prefixes: List of prefix information dictionaries
                - routes: List of route information dictionaries

        Iterates both lists so all prefixes and routes in a single RA get
        configured (a Border Router can advertise several at once).
        """
        if not packet_info:
            return

        src_ip = packet_info["src_ip"]

        for prefix_info in packet_info.get("prefixes", []):
            prefix = prefix_info["address"]
            prefix_len = prefix_info["length"]
            if prefix.startswith("fd"):
                self.configure(prefix, prefix_len, router=src_ip, is_prefix=True)

        for route_info in packet_info.get("routes", []):
            route = route_info["address"]
            route_len = route_info["length"]
            if route.startswith("fd"):
                self.configure(route, route_len, router=src_ip, is_prefix=False)
