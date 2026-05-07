"""
Motor de transformación de datos basado en YAML.

Lee archivos de mapeo desde ``mappings/`` y los aplica a las cargas útiles (payloads)
brutas de los webhooks de Shopify, produciendo diccionarios listos para el CRM.
No existen nombres de campos "hardcoded" en el código Python — todos los mapeos
se declaran en YAML.

Transformaciones soportadas (registradas en TRANSFORM_REGISTRY)
─────────────────────────────────────────────────────────────
  to_float                  "123.45" → 123.45
  to_int                    "42"     → 42
  to_str                    42       → "42"
  bool_to_yes_no            True     → "YES"
  bool_invert               True     → False
  strip_html                "<p>Hola" → "Hola"
  shopify_tags_to_hs_status "vip,wholesale" → "CUSTOMER"
  shopify_status_to_bool    "active" → True
  iso_to_timestamp          "2024-01-01T00:00:00Z" → 1704067200000
  iso_to_date               "2024-01-01T00:00:00Z" → "2024-01-01"
  sum_refund_transactions   [{amount:"10.00"}, ...] → 10.0
"""

from __future__ import annotations

import html
import logging
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

import yaml

logger = logging.getLogger(__name__)

# ─── Registro de funciones de transformación ──────────────────────────────────

TransformFn = Callable[[Any], Any]
TRANSFORM_REGISTRY: dict[str, TransformFn] = {}


def register(name: str) -> Callable[[TransformFn], TransformFn]:
    """Decorador para añadir una función al registro de transformaciones."""
    def decorator(fn: TransformFn) -> TransformFn:
        TRANSFORM_REGISTRY[name] = fn
        return fn
    return decorator


@register("to_float")
def _to_float(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


@register("to_int")
def _to_int(value: Any) -> int | None:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


@register("to_str")
def _to_str(value: Any) -> str | None:
    return str(value) if value is not None else None


@register("bool_to_yes_no")
def _bool_to_yes_no(value: Any) -> str:
    return "YES" if value else "NO"


@register("bool_invert")
def _bool_invert(value: Any) -> bool:
    return not bool(value)


@register("strip_html")
def _strip_html(value: Any) -> str:
    if not value:
        return ""
    text = re.sub(r"<[^>]+>", " ", str(value))
    text = html.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


@register("shopify_tags_to_hs_status")
def _shopify_tags_to_hs_status(value: Any) -> str:
    """Mapea cadenas de etiquetas de Shopify a valores de estado de lead en HubSpot."""
    tags = {t.strip().lower() for t in str(value).split(",")} if value else set()
    if "vip" in tags or "wholesale" in tags:
        return "CUSTOMER"
    if "prospect" in tags:
        return "IN_PROGRESS"
    return "NEW"


@register("shopify_status_to_bool")
def _shopify_status_to_bool(value: Any) -> bool:
    return str(value).lower() == "active"


@register("iso_to_timestamp")
def _iso_to_timestamp(value: Any) -> int | None:
    """Convierte cadena ISO 8601 a milisegundos Unix (formato HubSpot)."""
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return int(dt.timestamp() * 1000)
    except ValueError:
        return None


@register("iso_to_date")
def _iso_to_date(value: Any) -> str | None:
    """Convierte cadena ISO 8601 a YYYY-MM-DD (formato CloseDate de Salesforce)."""
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return dt.date().isoformat()
    except ValueError:
        return None


@register("sum_refund_transactions")
def _sum_refund_transactions(value: Any) -> float:
    """Suma el campo ``amount`` de todos los objetos de transacción de reembolso."""
    if not isinstance(value, list):
        return 0.0
    total = 0.0
    for txn in value:
        try:
            total += float(txn.get("amount", 0))
        except (TypeError, ValueError):
            pass
    return round(total, 2)


# ─── Resolutor de campos ──────────────────────────────────────────────────────

def _resolve_field(source: dict[str, Any], path: str) -> Any:
    """
    Resuelve una ruta de campo con notación de puntos contra un diccionario anidado.

    Soporta:
      "email"                     → source["email"]
      "default_address.city"      → source["default_address"]["city"]
      "variants.0.price"          → source["variants"][0]["price"]
    """
    parts = path.split(".")
    current: Any = source
    for part in parts:
        if current is None:
            return None
        if isinstance(current, list):
            try:
                current = current[int(part)]
            except (IndexError, ValueError):
                return None
        elif isinstance(current, dict):
            current = current.get(part)
        else:
            return None
    return current


# ─── Cargador de mapeos ───────────────────────────────────────────────────────

_MAPPINGS_DIR = Path(__file__).parent.parent.parent / "mappings"
_mapping_cache: dict[str, dict[str, Any]] = {}


def _load_mapping(destination: str) -> dict[str, Any]:
    """Carga (y cachea) un archivo de mapeo YAML para el CRM de destino dado."""
    if destination not in _mapping_cache:
        path = _MAPPINGS_DIR / f"shopify_to_{destination}.yaml"
        if not path.exists():
            raise FileNotFoundError(f"Archivo de mapeo no encontrado: {path}")
        with path.open("r", encoding="utf-8") as fh:
            _mapping_cache[destination] = yaml.safe_load(fh) or {}
        logger.debug("Archivo de mapeo cargado: %s", path)
    return _mapping_cache[destination]


# ─── TransformEngine ──────────────────────────────────────────────────────────

class TransformEngine:
    """
    Aplica un mapeo de campos definido en YAML a un diccionario de carga útil de Shopify.

    Retorna un ``TransformResult`` que contiene:
      - ``data``          : el diccionario transformado listo para el CRM
      - ``target_object`` : tipo de objeto CRM (ej. "contact", "deal")
      - ``action``        : "create" | "archive" | "adjust_value"
      - ``stage``         : cadena de etapa del CRM (para eventos de negocio), o None
      - ``upsert_key``    : campo utilizado para encontrar registros existentes, o None
    """

    def transform(
        self,
        event_type: str,
        destination: str,
        raw_payload: dict[str, Any],
    ) -> "TransformResult":
        mapping_file = _load_mapping(destination)
        event_cfg: dict[str, Any] | None = mapping_file.get(event_type)

        if event_cfg is None:
            raise ValueError(
                f"No hay mapeo definido para el evento '{event_type}' en el archivo de mapeo '{destination}'"
            )

        fields_cfg: dict[str, Any] = event_cfg.get("fields", {})
        result: dict[str, Any] = {}

        for source_path, target_spec in fields_cfg.items():
            raw_value = _resolve_field(raw_payload, source_path)

            if isinstance(target_spec, str):
                # Renombrado simple: source_path → target_field
                if raw_value is not None:
                    result[target_spec] = raw_value

            elif isinstance(target_spec, dict):
                target_field = target_spec["target"]
                transform_name = target_spec.get("transform")

                if transform_name:
                    fn = TRANSFORM_REGISTRY.get(transform_name)
                    if fn is None:
                        logger.warning(
                            "Transformación desconocida '%s' para el campo '%s' — omitiendo",
                            transform_name, source_path,
                        )
                        continue
                    raw_value = fn(raw_value)

                if raw_value is not None:
                    result[target_field] = raw_value

        return TransformResult(
            data=result,
            target_object=event_cfg.get("target_object", "contact"),
            action=event_cfg.get("action", "create"),
            stage=event_cfg.get("stage"),
            upsert_key=event_cfg.get("upsert_key"),
        )


class TransformResult:
    """Resultado de una llamada a TransformEngine.transform()."""

    __slots__ = ("data", "target_object", "action", "stage", "upsert_key")

    def __init__(
        self,
        *,
        data: dict[str, Any],
        target_object: str,
        action: str,
        stage: str | None,
        upsert_key: str | None,
    ) -> None:
        self.data = data
        self.target_object = target_object
        self.action = action
        self.stage = stage
        self.upsert_key = upsert_key

    def __repr__(self) -> str:
        return (
            f"TransformResult(target_object={self.target_object!r}, "
            f"action={self.action!r}, fields={list(self.data.keys())})"
        )
