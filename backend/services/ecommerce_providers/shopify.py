"""Shopify Admin REST adapter (#305) — API access token auth.

Uses Admin REST ``/orders.json`` and ``/products.json``. When credentials are
missing or the remote call fails, raises ``RuntimeError`` so sync marks error.
Live HTTP is opt-in; unit tests use the mock provider.

Outbound fetches go through ``services.safe_fetch`` (https + public DNS only;
no response-body echo).
"""
from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from typing import Any, Optional

from sqlmodel import Session

from models_ecommerce import EcommerceConnection
from services.ecommerce_providers.base import (
    NormalizedLine, NormalizedOrder, NormalizedProduct,
)
from services.safe_fetch import SafeFetchError, assert_safe_https_url, safe_json


def _d(v: Any) -> Decimal:
    try:
        return Decimal(str(v or 0))
    except Exception:
        return Decimal("0")


class ShopifyProvider:
    name = "shopify"

    def _base(self, connection: EcommerceConnection) -> str:
        domain = (connection.shop_domain or "").strip().rstrip("/")
        if not domain:
            raise RuntimeError("Shopify shop_domain is required (e.g. mystore.myshopify.com)")
        try:
            root = assert_safe_https_url(domain)
        except SafeFetchError as exc:
            raise RuntimeError(str(exc)) from exc
        return f"{root}/admin/api/2024-07"

    def _get(self, connection: EcommerceConnection, path: str, params: dict | None = None) -> dict:
        if not (connection.access_token or "").strip():
            raise RuntimeError("Shopify access_token is required")
        url = f"{self._base(connection)}{path}"
        if params:
            from urllib.parse import urlencode
            url = f"{url}?{urlencode(params)}"
        try:
            return safe_json(
                url,
                headers={
                    "X-Shopify-Access-Token": connection.access_token,
                    "Content-Type": "application/json",
                    "Accept": "application/json",
                },
            )
        except SafeFetchError as exc:
            raise RuntimeError(f"Shopify {exc}") from exc

    def list_orders(
        self,
        session: Session,
        connection: EcommerceConnection,
        *,
        since: Optional[date] = None,
    ) -> list[NormalizedOrder]:
        params: dict[str, str] = {"status": "any", "limit": "50"}
        if since:
            params["created_at_min"] = f"{since.isoformat()}T00:00:00Z"
        data = self._get(connection, "/orders.json", params)
        out: list[NormalizedOrder] = []
        for o in data.get("orders") or []:
            lines = []
            for li in o.get("line_items") or []:
                lines.append(NormalizedLine(
                    external_product_id=str(li.get("product_id") or li.get("variant_id") or li.get("sku") or ""),
                    sku=str(li.get("sku") or ""),
                    title=str(li.get("title") or li.get("name") or "Item"),
                    qty=_d(li.get("quantity")),
                    unit_price=_d(li.get("price")),
                ))
            created = str(o.get("created_at") or "")[:10]
            try:
                od = date.fromisoformat(created)
            except ValueError:
                od = date.today()
            cust = o.get("customer") or {}
            name = " ".join(filter(None, [
                cust.get("first_name"), cust.get("last_name"),
            ])).strip() or str(o.get("email") or "Shopify Customer")
            out.append(NormalizedOrder(
                external_order_id=str(o.get("id")),
                order_number=str(o.get("name") or o.get("order_number") or o.get("id")),
                order_date=od,
                customer_name=name,
                customer_email=str(cust.get("email") or o.get("email") or ""),
                currency=str(o.get("currency") or ""),
                lines=tuple(lines),
                notes=str(o.get("note") or ""),
            ))
        return out

    def list_products(
        self,
        session: Session,
        connection: EcommerceConnection,
    ) -> list[NormalizedProduct]:
        data = self._get(connection, "/products.json", {"limit": "100"})
        out: list[NormalizedProduct] = []
        for p in data.get("products") or []:
            variants = p.get("variants") or [{}]
            v0 = variants[0] if variants else {}
            out.append(NormalizedProduct(
                external_product_id=str(p.get("id")),
                sku=str(v0.get("sku") or p.get("handle") or p.get("id")),
                title=str(p.get("title") or "Product"),
                price=_d(v0.get("price")),
                stock_qty=_d(v0.get("inventory_quantity")) if v0.get("inventory_quantity") is not None else None,
            ))
        return out

    def _post(self, connection: EcommerceConnection, path: str, payload: dict) -> dict:
        if not (connection.access_token or "").strip():
            raise RuntimeError("Shopify access_token is required")
        url = f"{self._base(connection)}{path}"
        try:
            return safe_json(
                url,
                data=json.dumps(payload).encode("utf-8"),
                headers={
                    "X-Shopify-Access-Token": connection.access_token,
                    "Content-Type": "application/json",
                    "Accept": "application/json",
                },
                method="POST",
            )
        except SafeFetchError as exc:
            raise RuntimeError(f"Shopify {exc}") from exc

    def push_stock(
        self,
        session: Session,
        connection: EcommerceConnection,
        *,
        external_product_id: str,
        qty: Decimal,
    ) -> None:
        """Push on-hand qty via Inventory Levels API (#305)."""
        if (connection.access_token or "").strip().lower() in ("", "sandbox", "test"):
            return

        product = self._get(connection, f"/products/{external_product_id}.json")
        variants = (product.get("product") or {}).get("variants") or []
        if not variants:
            raise RuntimeError(f"Shopify product {external_product_id} has no variants")
        inventory_item_id = variants[0].get("inventory_item_id")
        if not inventory_item_id:
            raise RuntimeError("Shopify variant missing inventory_item_id")

        location_id = None
        secret = (connection.api_secret or "").strip()
        if secret.startswith("{"):
            try:
                meta = json.loads(secret)
                location_id = meta.get("location_id")
            except Exception:
                location_id = None
        if not location_id:
            locs = self._get(connection, "/locations.json")
            active = [L for L in (locs.get("locations") or []) if L.get("active", True)]
            if not active:
                raise RuntimeError("Shopify store has no active locations for inventory push")
            location_id = active[0]["id"]

        self._post(connection, "/inventory_levels/set.json", {
            "location_id": int(location_id),
            "inventory_item_id": int(inventory_item_id),
            "available": int(qty),
        })
