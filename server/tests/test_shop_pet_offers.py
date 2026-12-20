"""A missing companion model must never turn into a paid ordinary item."""

from contextlib import nullcontext
from unittest import TestCase
from unittest.mock import Mock, patch

from wakfu_server.shop_cache import PublicCatalogCache
from wakfu_server.shop_domain import ShopService, _pet_references


class ShopPetOffersTests(TestCase):
    def test_catalog_excludes_only_unmodeled_pets_and_ignores_old_cache(self):
        references = (32243, 14147, 33276, 2027)
        rows = [dict(id=i, item_ref=ref) for i, ref in enumerate(references, 1)]
        db, store = Mock(), Mock()
        store.connection.side_effect = lambda: nullcontext(db)
        service = ShopService(store)
        redis = Mock()
        redis.get.side_effect = {
            "wakemu:shop:public:v1:1": '{"articles":[{"item_ref":32243}],"categories":[]}'
        }.get
        service.public_cache = PublicCatalogCache(
            service.load_public_catalog, lambda: 1, redis_client=redis
        )

        def read(sql):
            if "native_pet_models" in sql:
                return [dict(reference=14147)]
            if "shop_articles" in sql:
                return rows
            if "shop_categories" in sql:
                return Mock(fetchall=lambda: [])
            if "shop_catalog_revision" in sql:
                return Mock(fetchone=lambda: dict(revision=1))
            self.assertTrue(sql.startswith("SET TRANSACTION"))

        db.execute.side_effect = read
        articles = service.public_catalog()["articles"]
        self.assertEqual([row["item_id"] for row in articles], list(references[1:]))
        self.assertEqual(service.catalog(), articles)

    def test_stale_order_is_denied_before_delivery_or_wallet_debit(self):
        db, store = Mock(), Mock()
        store.connection.side_effect = lambda: nullcontext(db)
        service = ShopService(store)
        service._authenticate = Mock(
            return_value=dict(account_id=9, character_id=11, generation=4)
        )
        unsupported = {32243, 32244, *range(32247, 32255)}
        self.assertTrue(unsupported <= _pet_references())

        def read(sql, params):
            if "FROM shop_articles" in sql:
                return Mock(
                    fetchone=lambda: dict(
                        item_ref=32243, quantity=1, price_kamas=350000
                    )
                )
            if "FROM native_pet_models" in sql:
                self.assertEqual(params, (32243,))
            else:
                allowed = (
                    "FROM accounts",
                    "FROM shop_orders",
                    "FROM combat_fight_participants",
                )
                self.assertTrue(any(table in sql for table in allowed))
            return Mock(fetchone=lambda: None)

        db.execute.side_effect = read
        with patch("wakfu_server.shop_domain._delivery_slot") as delivery:
            with self.assertRaisesRegex(ValueError, "companion model"):
                service.purchase("token", 17774, "stale-cart", expected_price=350000)
            delivery.assert_not_called()
