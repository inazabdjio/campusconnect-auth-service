import logging
import socket
import threading
import httpx

logger = logging.getLogger(__name__)


class EurekaClient:
    def __init__(
        self,
        enabled: bool,
        eureka_url: str,
        app_name: str,
        port: int,
        host_name: str | None = None,
        use_https: bool = False,
        heartbeat_interval: int = 30,
    ):
        self.enabled = enabled
        self.eureka_url = eureka_url.rstrip("/")
        self.app_name = app_name.upper()
        self.host_name = host_name or socket.gethostname()
        self.use_https = use_https or self.host_name.endswith(".onrender.com")
        self.port = 443 if self.use_https else port
        self.instance_id = f"{self.host_name}:{self.app_name.lower()}:{self.port}"
        self.heartbeat_interval = heartbeat_interval
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

    def _apps_base_url(self) -> str:
        if self.eureka_url.endswith("/eureka"):
            return f"{self.eureka_url}/apps/{self.app_name}"
        return f"{self.eureka_url}/eureka/apps/{self.app_name}"

    def _resolve_ip(self) -> str:
        try:
            return socket.gethostbyname(self.host_name)
        except OSError:
            return "127.0.0.1"

    def _instance_payload(self) -> dict:
        scheme = "https" if self.use_https else "http"
        base_url = f"{scheme}://{self.host_name}" if self.use_https else f"{scheme}://{self.host_name}:{self.port}"
        ip_addr = self._resolve_ip()

        instance: dict = {
            "instanceId": self.instance_id,
            "hostName": self.host_name,
            "app": self.app_name,
            "vipAddress": self.app_name.lower(),
            "secureVipAddress": self.app_name.lower(),
            "ipAddr": ip_addr,
            "status": "UP",
            "port": {"$": self.port, "@enabled": "false" if self.use_https else "true"},
            "securePort": {"$": 443 if self.use_https else self.port, "@enabled": "true" if self.use_https else "false"},
            "healthCheckUrl": f"{base_url}/health",
            "statusPageUrl": f"{base_url}/health",
            "homePageUrl": f"{base_url}/",
            "dataCenterInfo": {
                "@class": "com.netflix.appinfo.InstanceInfo$DefaultDataCenterInfo",
                "name": "MyOwn",
            },
        }
        return {"instance": instance}

    def register(self) -> None:
        if not self.enabled:
            return
        try:
            with httpx.Client(timeout=10.0) as client:
                resp = client.post(self._apps_base_url(), json=self._instance_payload())
                resp.raise_for_status()
            logger.info("Registered %s on Eureka as %s", self.app_name, self.instance_id)
        except Exception as exc:
            logger.warning("Eureka registration failed for %s: %s", self.app_name, exc)

    def _heartbeat_loop(self) -> None:
        while not self._stop_event.wait(self.heartbeat_interval):
            try:
                with httpx.Client(timeout=10.0) as client:
                    resp = client.put(
                        f"{self._apps_base_url()}/{self.instance_id}",
                        params={"status": "UP"},
                    )
                    if resp.status_code == 404:
                        self.register()
                    else:
                        resp.raise_for_status()
            except Exception as exc:
                logger.warning("Eureka heartbeat failed for %s: %s", self.app_name, exc)

    def start(self) -> None:
        if not self.enabled:
            return
        self.register()
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._heartbeat_loop, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        if not self.enabled:
            return
        self._stop_event.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)
        try:
            with httpx.Client(timeout=10.0) as client:
                client.delete(f"{self._apps_base_url()}/{self.instance_id}")
        except Exception as exc:
            logger.warning("Eureka deregistration failed for %s: %s", self.app_name, exc)