"""Registry service for device and manager registration with lease tracking."""

from __future__ import annotations

import logging
import json
import threading
import time
from typing import Any, Dict, Optional, Tuple

import rpyc

import functools
from typing import Callable


def locked_method(
    func: Callable[..., Any] | None = None,
    *,
    lock_attr: str = "lock",
    before: str | None = None,
) -> Callable[..., Any]:
    """Run an instance method while holding its configured lock.

    Args:
        func: Method supplied when the decorator is used without arguments.
        lock_attr: Name of the instance attribute containing the lock.
        before: Optional instance method called under the same lock first.

    Returns:
        The decorated method or a decorator awaiting a method.
    """

    def decorator(method: Callable[..., Any]) -> Callable[..., Any]:
        """Attach the configured locking behavior to a method."""

        @functools.wraps(method)
        def wrapper(self: Any, *args: Any, **kwargs: Any) -> Any:
            """Run the optional hook and method under the instance lock."""
            lock = getattr(self, lock_attr)
            with lock:
                if before is not None:
                    getattr(self, before)()
                return method(self, *args, **kwargs)

        return wrapper

    if func is not None:
        return decorator(func)
    return decorator


def _compact_json(value: Any) -> str:
    """Encode a registry result as compact JSON."""
    return json.dumps(value, separators=(",", ":"))


@rpyc.service
class RegistryService(rpyc.Service):
    """Track device managers and device endpoints with renewable leases."""

    def __init__(
        self,
        registry_hostname: str | None = None,
        registry_port: int | None = None,
        cleanup_interval_s: float = 1.0,
        lease_grace_s: float | None = None,
    ) -> None:
        """Initialize registry storage and start lease cleanup.

        Args:
            registry_hostname: Registry hostname reserved against device registration.
            registry_port: Registry TCP port reserved against device registration.
            cleanup_interval_s: Seconds between checks for expired leases.
            lease_grace_s: Extra seconds allowed after a missed heartbeat.
                None selects the original adaptive grace period.
        """
        super().__init__()
        self.devices: Dict[str, Dict[str, Any]] = {}
        self.device_managers: Dict[str, Dict[str, Any]] = {}
        self.registry_hostname = registry_hostname
        self.registry_port = registry_port
        self.cleanup_interval_s = cleanup_interval_s
        self.lease_grace_s = lease_grace_s
        self.lock = threading.Lock()
        self._stop_event = threading.Event()
        self._cleanup_thread = threading.Thread(target=self._cleanup_loop,
                                                daemon=True)

        self.logger = logging.getLogger("Registry")
        handler = logging.StreamHandler()
        formatter = logging.Formatter(
            "[%(asctime)s] %(levelname)s %(name)s: %(message)s")
        handler.setFormatter(formatter)
        if not self.logger.hasHandlers():
            self.logger.addHandler(handler)
        self.logger.setLevel(logging.INFO)

        self._cleanup_thread.start()

    def close(self) -> None:
        """Stop the background cleanup thread."""
        self._stop_event.set()
        if self._cleanup_thread.is_alive():
            self._cleanup_thread.join(timeout=2)

    def _lease_expiry(self, heartbeat_interval_s: float) -> float:
        """Calculate the expiry time for a renewed lease.

        Args:
            heartbeat_interval_s: Expected seconds between heartbeats.

        Returns:
            The lease expiry time expressed as a Unix timestamp.
        """
        heartbeat_s = float(heartbeat_interval_s)
        grace_s = self.lease_grace_s
        if grace_s is None:
            grace_s = max(120.0, 2.0 * heartbeat_s)
        return time.time() + heartbeat_s + float(grace_s)

    def _cleanup_loop(self) -> None:
        """Remove expired records at the configured cleanup interval."""
        while not self._stop_event.wait(self.cleanup_interval_s):
            with self.lock:
                self._expire_stale_locked()

    def _expire_stale_locked(self) -> None:
        """Expire stale managers and devices while the registry lock is held."""
        now = time.time()
        stale_managers = [
            name for name, info in self.device_managers.items()
            if info["lease_expires_at"] <= now
        ]
        for manager_name in stale_managers:
            self.logger.warning("Expiring stale manager: %s", manager_name)
            self._remove_manager_locked(manager_name)

        stale_devices = [
            name for name, info in self.devices.items()
            if info["lease_expires_at"] <= now
        ]
        for device_name in stale_devices:
            self.logger.warning("Expiring stale device: %s", device_name)
            self.devices.pop(device_name, None)

    def _remove_manager_locked(self, manager_name: str) -> None:
        """Remove a manager and every device registered to it."""
        if manager_name not in self.device_managers:
            return
        device_names = [
            device_name for device_name, info in self.devices.items()
            if info["devicemanager"] == manager_name
        ]
        for device_name in device_names:
            self.devices.pop(device_name, None)
        self.device_managers.pop(manager_name, None)

    def _hostname_port_in_use(
        self,
        hostname: str,
        port: int,
        ignore_name: str | None = None,
    ) -> bool:
        """Check whether a registry or device endpoint already uses an address.

        Args:
            hostname: Hostname to check.
            port: TCP port to check.
            ignore_name: Device to exclude when renewing its registration.

        Returns:
            True when the hostname and port are already reserved.
        """
        if (self.registry_hostname is not None and
                self.registry_port is not None and
                hostname == self.registry_hostname and
                port == self.registry_port):
            return True

        for device_name, info in self.devices.items():
            if ignore_name is not None and device_name == ignore_name:
                continue
            if info["hostname"] == hostname and info["port"] == port:
                return True
        return False

    @rpyc.exposed
    @locked_method(before="_expire_stale_locked")
    def register_device_manager(
        self,
        manager_name: str,
        hostname: str,
        heartbeat_interval_s: float = 60.0,
    ) -> None:
        """Register a manager or renew its existing lease.

        Args:
            manager_name: Name identifying the manager.
            hostname: Hostname of the manager process.
            heartbeat_interval_s: Expected seconds between heartbeats.
        """
        existing = self.device_managers.get(manager_name)
        if existing is not None:
            if existing["hostname"] == hostname:
                existing["heartbeat_interval_s"] = float(heartbeat_interval_s)
                existing["last_seen"] = time.time()
                existing["lease_expires_at"] = self._lease_expiry(
                    heartbeat_interval_s)
                return
            raise ValueError("Manager name already registered.")

        self.device_managers[manager_name] = {
            "hostname": hostname,
            "heartbeat_interval_s": float(heartbeat_interval_s),
            "last_seen": time.time(),
            "lease_expires_at": self._lease_expiry(heartbeat_interval_s),
        }
        self.logger.info("Registered manager: %s at %s.", manager_name,
                         hostname)

    @rpyc.exposed
    @locked_method(before="_expire_stale_locked")
    def heartbeat_device_manager(self, manager_name: str) -> None:
        """Renew the lease for an existing device manager."""
        manager = self.device_managers.get(manager_name)
        if manager is None:
            raise KeyError("Manager not found.")
        manager["last_seen"] = time.time()
        manager["lease_expires_at"] = self._lease_expiry(
            manager["heartbeat_interval_s"])

    @rpyc.exposed
    @locked_method(before="_expire_stale_locked")
    def unregister_device_manager(self, manager_name: str) -> None:
        """Remove a manager and all devices registered to it."""
        if manager_name not in self.device_managers:
            raise KeyError("Manager not found.")
        self._remove_manager_locked(manager_name)
        self.logger.info("Unregistered manager: %s.", manager_name)

    @rpyc.exposed
    @locked_method(before="_expire_stale_locked")
    def register_device(
        self,
        name: str,
        model: str,
        devicemanager: str,
        hostname: str,
        port: int,
        heartbeat_interval_s: float = 60.0,
    ) -> None:
        """Register a device endpoint or renew its matching registration.

        Args:
            name: Device name used for discovery.
            model: Device model identifier.
            devicemanager: Name of its registered manager.
            hostname: Hostname of the device RPC server.
            port: TCP port of the device RPC server.
            heartbeat_interval_s: Expected seconds between heartbeats.
        """
        if devicemanager not in self.device_managers:
            raise ValueError("Device manager does not exist.")
        if self._hostname_port_in_use(hostname, port, ignore_name=name):
            raise ValueError("Hostname and port already in use.")

        existing = self.devices.get(name)
        if existing is not None:
            if (existing["model"] == model and
                    existing["hostname"] == hostname and
                    existing["port"] == port and
                    existing["devicemanager"] == devicemanager):
                existing["heartbeat_interval_s"] = float(heartbeat_interval_s)
                existing["last_seen"] = time.time()
                existing["lease_expires_at"] = self._lease_expiry(
                    heartbeat_interval_s)
                return
            raise ValueError("Device name already registered.")

        self.devices[name] = {
            "model": model,
            "hostname": hostname,
            "port": int(port),
            "devicemanager": devicemanager,
            "heartbeat_interval_s": float(heartbeat_interval_s),
            "last_seen": time.time(),
            "lease_expires_at": self._lease_expiry(heartbeat_interval_s),
        }
        self.logger.info(
            "Registered device: %s->%s on %s (%s:%s).",
            model,
            name,
            devicemanager,
            hostname,
            port,
        )

    @rpyc.exposed
    @locked_method(before="_expire_stale_locked")
    def heartbeat_device(self, name: str) -> None:
        """Renew the lease for an existing device."""
        device = self.devices.get(name)
        if device is None:
            raise KeyError("Device not found.")
        device["last_seen"] = time.time()
        device["lease_expires_at"] = self._lease_expiry(
            device["heartbeat_interval_s"])

    @rpyc.exposed
    @locked_method(before="_expire_stale_locked")
    def unregister_device(self, name: str) -> None:
        """Remove one device registration."""
        if name not in self.devices:
            raise KeyError("Device not found.")
        self.devices.pop(name, None)
        self.logger.info("Unregistered device: %s.", name)

    @rpyc.exposed
    @locked_method(before="_expire_stale_locked")
    def list_devices(
        self,
        name: Optional[str] = None,
        model: Optional[str] = None,
    ) -> str:
        """Return matching device endpoints as JSON.

        Args:
            name: Optional exact device name filter.
            model: Optional exact model filter.

        Returns:
            A JSON mapping from device names to their original endpoint fields.
        """
        results: Dict[str, Dict[str, Any]] = {}
        for device_name, info in self.devices.items():
            if name and device_name != name:
                continue
            if model and info["model"] != model:
                continue
            results[device_name] = {
                "model": info["model"],
                "hostname": info["hostname"],
                "port": info["port"],
                "devicemanager": info["devicemanager"],
            }
        return _compact_json(results)

    @rpyc.exposed
    @locked_method(before="_expire_stale_locked")
    def list_device_managers(
        self,
        manager_name: Optional[str] = None,
    ) -> str:
        """Return matching manager hostnames as JSON.

        Args:
            manager_name: Optional exact manager name filter.

        Returns:
            A JSON mapping from manager names to their hostnames.
        """
        results: Dict[str, Dict[str, Any]] = {}
        for name, info in self.device_managers.items():
            if manager_name and name != manager_name:
                continue
            results[name] = {"hostname": info["hostname"]}
        return _compact_json(results)

    def _clear_all_registrations(self) -> None:
        """Clear all device and manager records under the registry lock."""
        with self.lock:
            self.devices.clear()
            self.device_managers.clear()


if __name__ == "__main__":
    from rpyc.utils.server import ThreadedServer

    REGISTRY_HOSTNAME = "localhost"
    REGISTRY_PORT = 18861

    service = RegistryService(
        registry_hostname=REGISTRY_HOSTNAME,
        registry_port=REGISTRY_PORT,
    )
    server = ThreadedServer(
        service,
        hostname=REGISTRY_HOSTNAME,
        port=REGISTRY_PORT,
    )
    print(f"Registry started on {REGISTRY_HOSTNAME}:{REGISTRY_PORT}")
    try:
        server.start()
    finally:
        service.close()
