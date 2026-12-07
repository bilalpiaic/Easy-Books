"""WooCommerce REST adapter (#305) — consumer key + secret.

Uses WC REST ``/wp-json/wc/v3/orders`` and ``/products``.
Outbound fetches go through ``services.safe_fetch``.
"""
from __future__ import annotations

import base64
import json
from datetime import date
from decimal import Decimal
from typing import Any, Optional
from urllib.parse import urlencode

from sqlmodel import Session

from models_ecommerce import EcommerceConnection
from services.ecommerce_providers.base import (
    NormalizedLine, NormalizedOrder, NormalizedProduct,
)
from services.safe_fetch import SafeFetchError, assert_safe_https_url, safe_json, safe_urlopen


def _d(v: Any) -> Decimal:
    try:
        return Decimal(str(v or 0))
    except Exception:
        return Decimal("0")


class WooCommerceProvider:
    name = "woocommerce"

    def _base(self, connection: EcommerceConnection) -> str:
        domain = (connection.shop_domain or "").strip().rstrip("/")
        if not domain:
            raise RuntimeError("WooCommerce shop_domain is required (e.g. https://shop.example.com)")
        try:
            root = assert_safe_https_url(domain)
        except SafeFetchError as exc:
            raise RuntimeError(str(exc)) from exc
        return f"{root}/wp-json/wc/v3"

    def _auth_header(self, connection: EcommerceConnection) -> str:
        key = (connection.access_token or "").strip()
        secret = (connection.api_secret or "").strip()
        if not key or not secret:
            raise RuntimeError("WooCommerce consumer key (access_token) and secret are required")
        token = base64.b64encode(f"{key}:{secret}".encode()).decode()
        return f"Basic {token}"

    def _get(self, connection: EcommerceConnection, path: str, params: dict | None = None) -> Any:
        url = f"{self._base(connection)}{path}"
        if params:
            url = f"{url}?{urlencode(params)}"
        try:
            return safe_json(
                url,
                headers={
                    "Authorization": self._auth_header(connection),
                    "Content-Type": "application/json",
                    "Accept": "application/json",
                },
            )
        except SafeFetchError as exc:
            raise RuntimeError(f"WooCommerce {exc}") from exc

    def list_orders(
        self,
        session: Session,
        connection: EcommerceConnection,
        *,
        since: Optional[date] = None,
    ) -> list[NormalizedOrder]:
        params: dict[str, str] = {"per_page": "50", "orderby": "date", "order": "desc"}
        if since:
            params["after"] = f"{since.isoformat()}T00:00:00"
        data = self._get(connection, "/orders", params)
        if not isinstance(data, list):
            data = []
        out: list[NormalizedOrder] = []
        for o in data:
            lines = []
            for li in o.get("line_items") or []:
                lines.append(NormalizedLine(
                    external_product_id=str(li.get("product_id") or li.get("sku") or ""),
                    sku=str(li.get("sku") or ""),
                    title=str(li.get("name") or "Item"),
                    qty=_d(li.get("quantity")),
                    unit_price=_d(li.get("price")),
                ))
            created = str(o.get("date_created") or "")[:10]
            try:
                od = date.fromisoformat(created)
            except ValueError:
                od = date.today()
            billing = o.get("billing") or {}
            name = " ".join(filter(None, [
                billing.get("first_name"), billing.get("last_name"),
            ])).strip() or str(billing.get("email") or "Woo Customer")
            out.append(NormalizedOrder(
                external_order_id=str(o.get("id")),
                order_number=str(o.get("number") or o.get("id")),
                order_date=od,
                customer_name=name,
                customer_email=str(billing.get("email") or ""),
                currency=str(o.get("currency") or ""),
                lines=tuple(lines),
                notes=str(o.get("customer_note") or ""),
            ))
        return out

    def list_products(
        self,
        session: Session,
        connection: EcommerceConnection,
    ) -> list[NormalizedProduct]:
        data = self._get(connection, "/products", {"per_page": "100"})
        if not isinstance(data, list):
            data = []
        out: list[NormalizedProduct] = []
        for p in data:
            out.append(NormalizedProduct(
                external_product_id=str(p.get("id")),
                sku=str(p.get("sku") or p.get("id")),
                title=str(p.get("name") or "Product"),
                price=_d(p.get("price") or p.get("regular_price")),
                stock_qty=_d(p.get("stock_quantity")) if p.get("stock_quantity") is not None else None,
            ))
        return out

    def push_stock(
        self,
        session: Session,
        connection: EcommerceConnection,
        *,
        external_product_id: str,
        qty: Decimal,
    ) -> None:
        if (connection.access_token or "").strip().lower() in ("", "sandbox", "test"):
            return
        url = f"{self._base(connection)}/products/{external_product_id}"
        body = json.dumps({
            "manage_stock": True,
            "stock_quantity": int(qty),
        }).encode("utf-8")
        try:
            safe_urlopen(
                url,
                data=body,
                headers={
                    "Authorization": self._auth_header(connection),
                    "Content-Type": "application/json",
                },
                method="PUT",
            )
        except SafeFetchError as exc:
            raise RuntimeError(f"WooCommerce stock push failed: {exc}") from exc
