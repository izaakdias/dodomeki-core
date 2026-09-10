"""Small, dependency-light adapters for supported external data providers.

The adapters deliberately do not know about the database or FastAPI. They
only authenticate, validate provider configuration, and translate provider
payloads into the canonical event shape used by the API.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urljoin
from urllib.request import Request, urlopen


class AdapterError(RuntimeError):
    """An expected provider or configuration error."""

    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


@dataclass(frozen=True, slots=True)
class AdapterEvent:
    event_id: str
    user_id: str
    event: str
    timestamp: datetime
    properties: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class SyncResult:
    events: list[AdapterEvent]
    skipped: int
    next_cursor: str | None
    detail: str


def _provider_error(provider: str, exc: HTTPError | URLError) -> AdapterError:
    if isinstance(exc, HTTPError):
        status_code = exc.code
        if status_code in {401, 403}:
            return AdapterError(f"{provider} rejeitou a credencial ou o escopo read-only.", status_code=status_code)
        if status_code == 429:
            return AdapterError(f"{provider} limitou a requisição; tente novamente depois.", status_code=status_code)
        return AdapterError(f"{provider} respondeu com HTTP {status_code}.", status_code=status_code)
    return AdapterError(f"não foi possível alcançar {provider}: {exc.reason}")


def _json_request(
    url: str,
    *,
    headers: dict[str, str],
    method: str = "GET",
    body: Any = None,
    timeout: int = 15,
) -> tuple[Any, dict[str, str]]:
    request = Request(
        url,
        headers={"Accept": "application/json", **headers},
        method=method,
        data=json.dumps(body).encode("utf-8") if body is not None else None,
    )
    if body is not None:
        request.add_header("Content-Type", "application/json")
    try:
        with urlopen(request, timeout=timeout) as response:
            raw = response.read()
            return (json.loads(raw.decode("utf-8")) if raw else {}, dict(response.headers.items()))
    except (HTTPError, URLError) as exc:
        raise _provider_error("o provedor", exc) from exc


def _parse_timestamp(value: Any) -> datetime:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    if isinstance(value, str) and value:
        normalized = value.replace("Z", "+00:00")
        try:
            parsed = datetime.fromisoformat(normalized)
            return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
        except ValueError:
            pass
    if isinstance(value, (int, float)):
        try:
            seconds = float(value) / 1000 if float(value) > 10_000_000_000 else float(value)
            return datetime.fromtimestamp(seconds, tz=UTC)
        except (OverflowError, OSError, ValueError):
            pass
    return datetime.now(UTC)


def _lookup_path(payload: Any, path: str | None) -> Any:
    if not path:
        return None
    current = payload
    for part in path.split("."):
        if isinstance(current, dict):
            current = current.get(part)
        else:
            return None
    return current


def _https_url(value: Any, provider: str, *, allow_http: bool = False) -> str:
    url = str(value or "").strip().rstrip("/")
    allowed = ("http://", "https://") if allow_http else ("https://",)
    if not url.startswith(allowed):
        scheme_detail = "http ou https" if allow_http else "HTTPS"
        raise AdapterError(f"{provider} base_url deve usar {scheme_detail}.")
    return url


def _event_properties(event: AdapterEvent, source: str) -> dict[str, Any]:
    return {"source": source, "dodomeki_event_id": event.event_id, **event.properties}


def _hmac_signature(secret: str, body: bytes) -> str:
    digest = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


class _DestinationAdapter:
    provider = "external"

    def __init__(self, config: dict[str, Any]) -> None:
        self.config = dict(config)

    def _secret(self, secret: str) -> str:
        if not secret:
            raise AdapterError(f"{self.provider} exige uma credencial.")
        return secret

    def test_connection(self, secret: str) -> str:
        self._secret(secret)
        return f"{self.provider} configurado; credencial presente."


class GenericWebhookAdapter(_DestinationAdapter):
    provider = "generic_webhook"

    def __init__(self, config: dict[str, Any]) -> None:
        super().__init__(config)
        self.url = _https_url(self.config.get("url"), self.provider, allow_http=True)
        self.signature_header = str(self.config.get("signature_header") or "X-Dodomeki-Signature")

    def test_connection(self, secret: str) -> str:
        self._secret(secret)
        return f"webhook configurado para {self.url}."

    def push_events(self, events: list[AdapterEvent], secret: str) -> int:
        secret = self._secret(secret)
        body = {
            "source": "dodomeki",
            "events": [
                {
                    "event_id": event.event_id,
                    "user_id": event.user_id,
                    "event": event.event,
                    "timestamp": event.timestamp.astimezone(UTC).isoformat(),
                    "properties": _event_properties(event, self.provider),
                }
                for event in events
            ],
        }
        serialized = json.dumps(body).encode("utf-8")
        headers = {
            self.signature_header: _hmac_signature(secret, serialized),
            "User-Agent": "dodomeki-integration/1.0",
        }
        _json_request(self.url, headers=headers, method="POST", body=body)
        return len(events)


class PostHogAdapter(_DestinationAdapter):
    provider = "posthog"
    default_base_url = "https://us.i.posthog.com"

    def __init__(self, config: dict[str, Any]) -> None:
        super().__init__(config)
        self.base_url = _https_url(self.config.get("base_url") or self.default_base_url, self.provider)

    def test_connection(self, secret: str) -> str:
        self._secret(secret)
        return "PostHog configurado para ingestão server-side."

    def push_events(self, events: list[AdapterEvent], secret: str) -> int:
        secret = self._secret(secret)
        payload = {
            "api_key": secret,
            "historical_migration": bool(self.config.get("historical_migration", False)),
            "batch": [
                {
                    "event": event.event,
                    "distinct_id": event.user_id,
                    "timestamp": event.timestamp.astimezone(UTC).isoformat(),
                    "properties": _event_properties(event, self.provider),
                }
                for event in events
            ],
        }
        _json_request(f"{self.base_url}/batch/", headers={}, method="POST", body=payload)
        return len(events)


class SegmentAdapter(_DestinationAdapter):
    provider = "segment"
    default_base_url = "https://api.segment.io"

    def __init__(self, config: dict[str, Any]) -> None:
        super().__init__(config)
        self.base_url = _https_url(self.config.get("base_url") or self.default_base_url, self.provider)

    def _headers(self, secret: str) -> dict[str, str]:
        token = base64.b64encode(f"{self._secret(secret)}:".encode()).decode("ascii")
        return {"Authorization": f"Basic {token}"}

    def test_connection(self, secret: str) -> str:
        self._secret(secret)
        return "Segment configurado para Tracking API server-side."

    def push_events(self, events: list[AdapterEvent], secret: str) -> int:
        payload = {
            "batch": [
                {
                    "type": "track",
                    "messageId": event.event_id,
                    "userId": event.user_id,
                    "event": event.event,
                    "properties": _event_properties(event, self.provider),
                    "timestamp": event.timestamp.astimezone(UTC).isoformat(),
                }
                for event in events
            ]
        }
        _json_request(f"{self.base_url}/v1/batch", headers=self._headers(secret), method="POST", body=payload)
        return len(events)


class RudderStackAdapter(SegmentAdapter):
    provider = "rudderstack"
    default_base_url = "https://hosted.rudderlabs.com"


class HubSpotAdapter(_DestinationAdapter):
    provider = "hubspot"
    default_base_url = "https://api.hubapi.com"

    def __init__(self, config: dict[str, Any]) -> None:
        super().__init__(config)
        self.base_url = _https_url(self.config.get("base_url") or self.default_base_url, self.provider)
        self.event_name = str(self.config.get("event_name") or "").strip()
        self.user_id_path = str(self.config.get("user_id_path") or "objectId")
        if not self.event_name:
            raise AdapterError("HubSpot exige config.event_name com o nome qualificado do evento.")

    def _headers(self, secret: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._secret(secret)}"}

    def test_connection(self, secret: str) -> str:
        try:
            payload, _ = _json_request(
                f"{self.base_url}/events/2026-03/event-definitions?limit=1",
                headers=self._headers(secret),
            )
        except AdapterError as exc:
            raise AdapterError(str(exc), status_code=exc.status_code) from exc
        if not isinstance(payload, dict):
            raise AdapterError("HubSpot retornou uma resposta inválida.")
        return f"HubSpot autenticado; evento {self.event_name} configurado."

    def push_events(self, events: list[AdapterEvent], secret: str) -> int:
        headers = self._headers(secret)
        for event in events:
            body = {
                "eventName": self.event_name,
                "objectId": event.user_id,
                "occurredAt": event.timestamp.astimezone(UTC).isoformat(),
                "uuid": event.event_id,
                "properties": _event_properties(event, self.provider),
            }
            _json_request(f"{self.base_url}/events/2026-03/send", headers=headers, method="POST", body=body)
        return len(events)

    def pull_events(self, secret: str, *, cursor: str | None = None, limit: int = 100) -> SyncResult:
        params: dict[str, Any] = {"limit": max(1, min(limit, 100))}
        if self.config.get("event_type") or self.event_name:
            params["eventType"] = str(self.config.get("event_type") or self.event_name)
        if self.config.get("object_type"):
            params["objectType"] = str(self.config["object_type"])
        if cursor:
            params["after"] = cursor
        payload, _ = _json_request(
            f"{self.base_url}/events/event-occurrences/2026-03/?{urlencode(params)}",
            headers=self._headers(secret),
        )
        if not isinstance(payload, dict):
            raise AdapterError("HubSpot retornou ocorrências inválidas.")
        events: list[AdapterEvent] = []
        skipped = 0
        for item in payload.get("results", []):
            if not isinstance(item, dict):
                skipped += 1
                continue
            user_id = str(_lookup_path(item, self.user_id_path) or "").strip()
            provider_event_id = str(item.get("id") or item.get("eventId") or "").strip()
            if not user_id or not provider_event_id:
                skipped += 1
                continue
            raw_properties = item.get("properties") if isinstance(item.get("properties"), dict) else {}
            events.append(
                AdapterEvent(
                    event_id=f"hubspot_{provider_event_id}",
                    user_id=user_id,
                    event=str(item.get("eventType") or self.event_name),
                    timestamp=_parse_timestamp(item.get("occurredAt")),
                    properties={
                        "source": self.provider,
                        "hubspot_event_id": provider_event_id,
                        "hubspot_object_id": str(item.get("objectId") or ""),
                        **raw_properties,
                    },
                )
            )
        paging = payload.get("paging") if isinstance(payload.get("paging"), dict) else {}
        next_page = paging.get("next") if isinstance(paging.get("next"), dict) else {}
        next_cursor = str(next_page.get("after")) if next_page.get("after") is not None else None
        return SyncResult(
            events=events,
            skipped=skipped,
            next_cursor=next_cursor,
            detail=f"{len(events)} evento(s) importado(s); {skipped} ignorado(s) sem user_id estável.",
        )


class StripeAdapter(_DestinationAdapter):
    provider = "stripe"
    default_base_url = "https://api.stripe.com/v1"

    def __init__(self, config: dict[str, Any]) -> None:
        super().__init__(config)
        self.base_url = _https_url(self.config.get("base_url") or self.default_base_url, self.provider)
        self.user_id_path = str(self.config.get("user_id_path") or "data.object.metadata.user_id")
        self.event_prefix = str(self.config.get("event_prefix") or "stripe.")

    def _headers(self, secret: str) -> dict[str, str]:
        value = self._secret(secret)
        return {"Authorization": f"Bearer {value}"}

    def test_connection(self, secret: str) -> str:
        payload, _ = _json_request(f"{self.base_url}/events?limit=1", headers=self._headers(secret))
        if not isinstance(payload, dict):
            raise AdapterError("Stripe retornou uma resposta inválida.")
        return "Stripe autenticado para importação de eventos."

    def pull_events(self, secret: str, *, cursor: str | None = None, limit: int = 100) -> SyncResult:
        params: dict[str, Any] = {"limit": max(1, min(limit, 100))}
        if cursor:
            params["starting_after"] = cursor
        payload, _ = _json_request(
            f"{self.base_url}/events?{urlencode(params)}",
            headers=self._headers(secret),
        )
        if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
            raise AdapterError("Stripe retornou uma lista de eventos inválida.")
        events: list[AdapterEvent] = []
        skipped = 0
        for item in payload["data"]:
            if not isinstance(item, dict):
                skipped += 1
                continue
            provider_event_id = str(item.get("id") or "").strip()
            user_id = str(_lookup_path(item, self.user_id_path) or "").strip()
            event_type = str(item.get("type") or "stripe.event")
            if not provider_event_id or not user_id:
                skipped += 1
                continue
            data = _lookup_path(item, "data.object")
            data = data if isinstance(data, dict) else {}
            properties: dict[str, Any] = {
                "source": self.provider,
                "stripe_event_id": provider_event_id,
                "stripe_event_type": event_type,
                "stripe_object_id": str(data.get("id") or ""),
                "status": str(data.get("status") or ""),
                "currency": str(data.get("currency") or ""),
            }
            for amount_key in ("amount", "amount_paid", "amount_due", "amount_total"):
                if data.get(amount_key) is not None:
                    properties[amount_key] = data[amount_key]
            events.append(
                AdapterEvent(
                    event_id=f"stripe_{provider_event_id}",
                    user_id=user_id,
                    event=f"{self.event_prefix}{event_type}",
                    timestamp=_parse_timestamp(item.get("created")),
                    properties=properties,
                )
            )
        next_cursor = None
        if payload.get("has_more") and payload["data"]:
            last = payload["data"][-1]
            if isinstance(last, dict) and last.get("id"):
                next_cursor = str(last["id"])
        return SyncResult(
            events=events,
            skipped=skipped,
            next_cursor=next_cursor,
            detail=f"{len(events)} evento(s) importado(s); {skipped} ignorado(s) sem user_id estável.",
        )


def _webhook_items(provider: str, payload: Any) -> list[Any]:
    if provider == "stripe" and isinstance(payload, dict):
        return [payload]
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        for key in ("events", "batch", "results", "data"):
            value = payload.get(key)
            if isinstance(value, list):
                return value
        return [payload]
    return []


def normalize_provider_events(
    provider: str,
    payload: Any,
    config: dict[str, Any] | None = None,
) -> SyncResult:
    """Translate a provider webhook payload into canonical events.

    The webhook endpoint deliberately accepts only stable identifiers. Events
    without a user mapping are acknowledged but skipped, so an integration
    cannot silently create synthetic users that poison per-user features.
    """

    config = dict(config or {})
    events: list[AdapterEvent] = []
    skipped = 0
    for item in _webhook_items(provider, payload):
        if not isinstance(item, dict):
            skipped += 1
            continue
        source_item = item
        if provider == "stripe":
            data = item.get("data") if isinstance(item.get("data"), dict) else {}
            source_item = data.get("object") if isinstance(data.get("object"), dict) else {}
            event_name = str(item.get("type") or "stripe.event")
            provider_event_id = str(item.get("id") or "").strip()
            user_path = str(config.get("user_id_path") or "data.object.metadata.user_id")
            user_id = str(_lookup_path(item, user_path) or "").strip()
            prefix = str(config.get("event_prefix") or "stripe.")
            properties = {
                "source": provider,
                "stripe_event_id": provider_event_id,
                "stripe_event_type": event_name,
                "stripe_object_id": str(source_item.get("id") or ""),
                "status": str(source_item.get("status") or ""),
                "currency": str(source_item.get("currency") or ""),
            }
            for amount_key in ("amount", "amount_paid", "amount_due", "amount_total"):
                if source_item.get(amount_key) is not None:
                    properties[amount_key] = source_item[amount_key]
            timestamp = item.get("created")
        else:
            provider_event_id = str(
                item.get("event_id")
                or item.get("eventId")
                or item.get("messageId")
                or item.get("uuid")
                or item.get("id")
                or ""
            ).strip()
            if provider == "hubspot" and provider_event_id:
                provider_event_id = ":".join(
                    part
                    for part in (
                        provider_event_id,
                        str(item.get("subscriptionId") or ""),
                        str(item.get("occurredAt") or ""),
                    )
                    if part
                )
            default_user = {
                "segment": item.get("userId"),
                "posthog": item.get("distinct_id"),
                "hubspot": item.get("objectId"),
            }.get(provider)
            user_id = str(_lookup_path(item, str(config.get("user_id_path") or "")) or default_user or item.get("user_id") or "").strip()
            raw_event = item.get("event") or item.get("eventName") or item.get("subscriptionType") or item.get("type")
            event_name = str(raw_event or f"{provider}.event")
            prefix = str(config.get("event_prefix") or "")
            timestamp = item.get("timestamp") or item.get("occurredAt") or item.get("created_at")
            raw_properties = item.get("properties") if isinstance(item.get("properties"), dict) else {}
            properties = {
                "source": provider,
                "provider_event_id": provider_event_id,
                "provider_event_type": str(item.get("type") or item.get("subscriptionType") or event_name),
                **raw_properties,
            }
            if provider == "hubspot":
                properties.update(
                    {
                        "hubspot_object_id": str(item.get("objectId") or ""),
                        "hubspot_property_name": str(item.get("propertyName") or ""),
                        "hubspot_property_value": item.get("propertyValue"),
                    }
                )
        if not provider_event_id or not user_id:
            skipped += 1
            continue
        events.append(
            AdapterEvent(
                event_id=f"{provider}_{provider_event_id}",
                user_id=user_id,
                event=f"{prefix}{event_name}",
                timestamp=_parse_timestamp(timestamp),
                properties=properties,
            )
        )
    return SyncResult(
        events=events,
        skipped=skipped,
        next_cursor=None,
        detail=f"{len(events)} evento(s) recebido(s); {skipped} ignorado(s) sem user_id estável.",
    )


def _next_cursor(headers: dict[str, str]) -> str | None:
    """Extract Sentry's opaque next cursor from its RFC 5988 Link header."""

    link = headers.get("Link") or headers.get("link") or ""
    for segment in link.split(","):
        if 'rel="next"' not in segment or 'results="true"' not in segment:
            continue
        for piece in segment.split(";"):
            if "cursor=" in piece:
                return piece.split("cursor=", 1)[1].split("&", 1)[0].strip().strip('<>"')
    return None


class SentryAdapter:
    """Read-only Sentry event importer.

    Sentry events without a stable user identifier are skipped because they
    cannot improve a per-user churn feature without inventing a user.
    """

    provider = "sentry"
    default_base_url = "https://sentry.io"

    def __init__(self, config: dict[str, Any]) -> None:
        self.config = dict(config)
        self.base_url = str(self.config.get("base_url") or self.default_base_url).rstrip("/")
        self.organization_slug = str(self.config.get("organization_slug") or "").strip()
        self.project_slug = str(self.config.get("project_slug") or "").strip()
        self.environment = str(self.config.get("environment") or "").strip()
        self.lookback_days = int(self.config.get("lookback_days") or 7)
        self.event_name = str(self.config.get("event_name") or "sentry_error").strip()
        self._validate_config()

    def _validate_config(self) -> None:
        if not self.organization_slug:
            raise AdapterError("Sentry exige organization_slug.")
        if not self.project_slug:
            raise AdapterError("Sentry exige project_slug para importar eventos por projeto.")
        if not self.base_url.startswith("https://"):
            raise AdapterError("Sentry base_url deve usar HTTPS.")
        if not 1 <= self.lookback_days <= 30:
            raise AdapterError("Sentry lookback_days deve estar entre 1 e 30.")
        if not self.event_name or len(self.event_name) > 128:
            raise AdapterError("Sentry event_name é inválido.")

    def _url(self, path: str, params: dict[str, Any] | None = None) -> str:
        url = urljoin(f"{self.base_url}/", path.lstrip("/"))
        return f"{url}?{urlencode(params, doseq=True)}" if params else url

    def _headers(self, secret: str) -> dict[str, str]:
        if not secret:
            raise AdapterError("Sentry exige um auth token.")
        return {"Authorization": f"Bearer {secret}"}

    def test_connection(self, secret: str) -> str:
        try:
            projects, _ = _json_request(
                self._url(f"/api/0/organizations/{quote(self.organization_slug, safe='')}/projects/", {"limit": 100}),
                headers=self._headers(secret),
            )
        except AdapterError as exc:
            raise AdapterError(str(exc), status_code=exc.status_code) from exc
        if not isinstance(projects, list):
            raise AdapterError("Sentry retornou uma resposta de projetos inválida.")
        if not any(str(item.get("slug")) == self.project_slug for item in projects if isinstance(item, dict)):
            raise AdapterError("project_slug não foi encontrado na organização Sentry.", status_code=404)
        return f"Sentry autenticado; projeto {self.project_slug} disponível."

    def pull_events(self, secret: str, *, cursor: str | None = None, limit: int = 100) -> SyncResult:
        self.test_connection(secret)
        params: dict[str, Any] = {
            "statsPeriod": f"{self.lookback_days}d",
            "limit": max(1, min(limit, 100)),
            "full": "false",
        }
        if self.environment:
            params["environment"] = self.environment
        if cursor:
            params["cursor"] = cursor
        try:
            payload, headers = _json_request(
                self._url(
                    f"/api/0/projects/{quote(self.organization_slug, safe='')}/{quote(self.project_slug, safe='')}/events/",
                    params,
                ),
                headers=self._headers(secret),
            )
        except AdapterError as exc:
            raise AdapterError(str(exc), status_code=exc.status_code) from exc
        if not isinstance(payload, list):
            raise AdapterError("Sentry retornou uma lista de eventos inválida.")

        events: list[AdapterEvent] = []
        skipped = 0
        for item in payload:
            if not isinstance(item, dict):
                skipped += 1
                continue
            raw_user = item.get("user") if isinstance(item.get("user"), dict) else {}
            user_id = str(raw_user.get("id") or raw_user.get("username") or "").strip()
            event_id = str(item.get("eventID") or item.get("id") or "").strip()
            if not user_id or not event_id:
                skipped += 1
                continue
            tags = {
                str(tag.get("key")): str(tag.get("value"))
                for tag in item.get("tags", [])
                if isinstance(tag, dict) and str(tag.get("key")) in {"environment", "release", "browser", "platform"}
            }
            properties = {
                "source": "sentry",
                "sentry_event_id": event_id,
                "issue_id": str(item.get("groupID") or ""),
                "level": str(item.get("level") or "error"),
                "title": str(item.get("title") or "")[:500],
                "culprit": str(item.get("culprit") or "")[:500],
                **{f"sentry_{key}": value for key, value in tags.items()},
            }
            events.append(
                AdapterEvent(
                    event_id=f"sentry_{event_id}",
                    user_id=f"sentry:{user_id}",
                    event=self.event_name,
                    timestamp=_parse_timestamp(item.get("dateCreated")),
                    properties=properties,
                )
            )
        detail = f"{len(events)} evento(s) importado(s); {skipped} ignorado(s) sem user_id estável."
        return SyncResult(events=events, skipped=skipped, next_cursor=_next_cursor(headers), detail=detail)


class HimetricaAdapter:
    """Hímetrica bridge for sending canonical events to Himetrica.

    The documented Hímetrica Server API exposes write operations (`track` and
    `identify`) rather than a historical read/export endpoint. This adapter
    therefore acts as a destination/bridge, not as a historical importer.
    """

    provider = "himetrica"
    default_base_url = "https://app.himetrica.com/api/v1"

    def __init__(self, config: dict[str, Any]) -> None:
        self.config = dict(config)
        self.base_url = str(self.config.get("base_url") or self.default_base_url).rstrip("/")
        if not self.base_url.startswith("https://"):
            raise AdapterError("Hímetrica base_url deve usar HTTPS.")

    def _headers(self, secret: str) -> dict[str, str]:
        if not secret:
            raise AdapterError("Hímetrica exige uma secret key.")
        return {"X-API-Key": secret}

    def test_connection(self, secret: str) -> str:
        try:
            _json_request(
                f"{self.base_url}/user-id?{urlencode({'visitorId': 'dodomeki_healthcheck'})}",
                headers=self._headers(secret),
            )
        except AdapterError as exc:
            if exc.status_code == 404:
                return "Hímetrica autenticada; visitor de healthcheck ainda não existe."
            raise
        return "Hímetrica autenticada e API disponível."

    def push_event(self, event: AdapterEvent, secret: str) -> None:
        body = {
            "userId": event.user_id,
            "eventName": event.event,
            "timestamp": event.timestamp.astimezone(UTC).isoformat(),
            "properties": {"source": "dodomeki", **event.properties},
        }
        try:
            _json_request(f"{self.base_url}/track", headers=self._headers(secret), method="POST", body=body)
        except AdapterError as exc:
            raise AdapterError(str(exc), status_code=exc.status_code) from exc

    def push_events(self, events: list[AdapterEvent], secret: str) -> int:
        for event in events:
            self.push_event(event, secret)
        return len(events)


ADAPTERS: dict[str, type[Any]] = {
    "generic_webhook": GenericWebhookAdapter,
    "posthog": PostHogAdapter,
    "segment": SegmentAdapter,
    "rudderstack": RudderStackAdapter,
    "hubspot": HubSpotAdapter,
    "stripe": StripeAdapter,
    "sentry": SentryAdapter,
    "himetrica": HimetricaAdapter,
}


def build_adapter(provider: str, config: dict[str, Any] | None = None) -> Any:
    adapter_type = ADAPTERS.get(provider)
    if adapter_type is None:
        raise AdapterError(f"provider não suportado: {provider}")
    return adapter_type(config or {})
