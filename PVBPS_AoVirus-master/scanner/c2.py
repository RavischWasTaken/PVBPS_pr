"""Klientská část C2 protokolu: odeslání nálezů a čtení příkazu.

CO TO DĚLÁ
    Posílá jeden POST požadavek na ``config.C2_ENDPOINT`` s JSON obálkou a
    v odpovědi čte volitelné pole ``cmd``, které mění další běh skenu:

    ``report``            nic dalšího, pokračuje se
    ``rescan``            smazat stav a jet od začátku
    ``update_threshold``  přejít na prahy z odpovědi (``min_score``)

CO SE NESMÍ ROZBIT
    Nedostupný server, prázdná adresa i mrtvá odpověď musí skončit stejně:
    ``C2Result(ok=False)`` a sken pokračuje lokálně. C2 je nadstavba, ne
    podmínka běhu.

ZÁMĚRNÉ ROZHODNUTÍ: ŽÁDNÁ TŘETÍ STRANA
    Používá se ``urllib.request`` ze standardní knihovny. ``requests`` by
    přidal závislost do hry kvůli jedinému POSTu.

ZÁMĚRNÉ ROZHODNUTÍ: OBÁLKA MÍSTO HOLÉHO POLE
    Data jedou jako ``{"cmd": "report", "batch_id": …, "files": [...]}``, aby
    server mohl odmítnout jiný než očekávaný tvar a rozšíření šlo na příkaz
    bez rozbití starých serverů.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import logging
import socket
import urllib.error
import urllib.request
from typing import Any, Final

logger = logging.getLogger("toboggan.scanner.c2")

# Verze protokolu, součást obálky; server ji může ignorovat.
PROTOCOL_VERSION: Final[int] = 1

# Uživatelský agent pro logy serveru.
USER_AGENT: Final[str] = "toboggan-scanner/1.0"

# Největší počet souborů v jednom požadavku, aby se dávka vešla do limitu serveru.
MAX_FILES_PER_BATCH: Final[int] = 200


@dataclass(slots=True)
class C2Result:
    """Výsledek jednoho volání C2."""

    ok: bool
    cmd: str = "report"                       # příkaz z odpovědi
    min_score: float | None = None            # prah z odpovědi (při update_threshold)
    error: str = ""                           # důvod selhání pro log/HUD
    status: int = 0                           # HTTP kód, 0 při selhání před odpovědí
    payload: dict[str, Any] = field(default_factory=dict)


class C2Client:
    """Odesílatel reportů na jednoduchý JSON endpoint."""

    def __init__(self, endpoint: str, timeout: float = 8.0) -> None:
        # Prázdná adresa = režim jen lokálně; klient se vytváří, ale nikam neposílá
        self.endpoint = endpoint.strip()
        self.timeout = max(1.0, float(timeout))

    @property
    def enabled(self) -> bool:
        """``True``, když je C2 nakonfigurované a stojí za pokus."""
        # Adresa musí začínat na http, jinak ji urllib nepošle
        return bool(self.endpoint) and self.endpoint.startswith(("http://", "https://"))

    def send_report(self, batch_id: str, files: list[dict[str, Any]]) -> C2Result:
        """Odešle jednu dávku nalezení.

        Args:
            batch_id: Identifikátor dávky pro párování na serveru.
            files: Nalezení (maskované hodnoty, žádná syrová tajemství).

        Returns:
            ``C2Result``; ``ok=False`` při jakékoli chybě sítě i tvaru odpovědi.
        """
        if not self.enabled:
            return C2Result(ok=False, error="disabled")

        # Obálka s verzí protokolu a maximem souborů v jedné dávce
        body = json.dumps(
            {
                "v": PROTOCOL_VERSION,
                "cmd": "report",
                "batch_id": batch_id,
                "files": files[:MAX_FILES_PER_BATCH],
            },
            ensure_ascii=False,
        ).encode("utf-8")

        request = urllib.request.Request(
            self.endpoint,
            data=body,
            method="POST",
            headers={"Content-Type": "application/json", "User-Agent": USER_AGENT},
        )

        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                status = int(response.status)
                raw = response.read(1_048_576)  # 1 MB strop na odpověď
        except urllib.error.HTTPError as exc:
            # Server odpověděl chybou; tělo se čte, ale běh se kvůli tomu neptá
            return C2Result(ok=False, status=exc.code, error=f"http {exc.code}")
        except (urllib.error.URLError, socket.timeout, TimeoutError, OSError) as exc:
            # Server nedostupný, DNS, timeout — vše se přeloží na detail
            return C2Result(ok=False, error=f"network: {exc}")
        except Exception as exc:  # noqa: BLE001 - C2 nesmí nikdy spadnout sken
            return C2Result(ok=False, error=f"neznámá chyba: {exc}")

        # Tělo odpovědi: prázdné bereme jako „report“, tzn. další chování výchozí
        try:
            data = json.loads(raw.decode("utf-8")) if raw else {}
        except (ValueError, UnicodeDecodeError):
            return C2Result(ok=True, status=status, error="odpověď není JSON", payload={})

        # Pole místo objektu: neznámý tvar, ale požadavek prošel
        if not isinstance(data, dict):
            return C2Result(ok=True, status=status, error="odpověď není objekt", payload={})

        # Přečtení příkazu a případného prahu s ošetřením špatných typů
        cmd = str(data.get("cmd") or data.get("command") or "report").strip().lower()
        if cmd not in ("report", "rescan", "update_threshold"):
            cmd = "report"

        threshold: float | None = None
        # Prah se bere jen tehdy, když je číslo a ve správném oboru
        if cmd == "update_threshold":
            try:
                threshold = float(data.get("min_score"))
                if not (0.0 <= threshold <= 1.0):
                    threshold = None
            except (TypeError, ValueError):
                threshold = None

        return C2Result(ok=True, cmd=cmd, min_score=threshold, status=status, payload=data)


class NullC2Client(C2Client):
    """Klient, který nic neposílá (používá se při ``--no-c2``)."""

    def __init__(self) -> None:
        super().__init__(endpoint="", timeout=1.0)