"""Database-authoritative shop purchases with one OG/kama wallet and receipts."""

import secrets
from functools import lru_cache


@lru_cache(maxsize=1)
def _pet_references():
    from wakfu_server.combat.combat_equipment_type_condition import type_catalog

    # The native type index is pinned for the life of this process. Slot 22
    # also accepts standalone accessories, which need no companion model.
    return frozenset(
        int(ref) for ref, kind in type_catalog()["items"].items() if kind == 582
    )


def _public_articles(db):
    # Name-based shop deduplication can select a different, fixed-stat item
    # over a same-name companion. Never substitute a different item at sale.
    models = {
        row["reference"]
        for row in db.execute("SELECT reference FROM native_pet_models")
    }
    unsupported = _pet_references() - models
    rows = db.execute(
        "SELECT a.* FROM shop_articles a JOIN shop_categories c ON c.key=a.category "
        "WHERE a.enabled AND c.enabled ORDER BY c.sort_order,c.id,a.id"
    )
    return [
        dict(row, item_id=row["item_ref"])
        for row in rows
        if row["item_ref"] not in unsupported
    ]


def _delivery_slot(db, owner, reference, quantity, rule):
    """Keep each receipt on one UID, with the same state as a fresh grant."""
    from wakfu_server import (
        account_quest_inventory,
        inventory_elements,
        inventory_product_placement,
        item_custody_metadata,
        quest_inventory,
    )

    if (
        reference in quest_inventory.REFERENCES
        or reference in account_quest_inventory.REFERENCES
    ):
        # The ordinary grant routine routes these directly to the native purse.
        return dict(uid=None, container=0, slot=0)
    bags = db.execute(
        "SELECT * FROM inventory_containers WHERE character_id=%s ORDER BY kind,uid",
        (owner,),
    ).fetchall()
    items = db.execute(
        "SELECT uid,character_id,reference,container,slot,quantity "
        "FROM inventory_items WHERE character_id=%s",
        (owner,),
    ).fetchall()
    maximum = min(rule["maximum"], 32767)
    candidates = [
        row["uid"]
        for row in items
        if rule["minimal_mergeable"]
        and row["reference"] == reference
        and row["quantity"] + quantity <= maximum
    ]
    compatible = set()
    builds = {}
    if candidates:
        builds = {
            row["build_index"]: dict(equipment=bytes(row["equipment"]).hex())
            for row in db.execute(
                "SELECT build_index,equipment FROM character_builds WHERE character_id=%s",
                (owner,),
            )
        }
        offered = {
            row["uid"]
            for row in db.execute(
                "SELECT i.uid FROM player_exchange_items i "
                "JOIN player_exchanges e ON e.id=i.exchange_id "
                "WHERE i.character_id=%s AND e.state IN ('invitation','active')",
                (owner,),
            )
        }
        selection = inventory_elements.create(reference)
        fresh = {"inventory_item_elements": selection} if selection is not None else {}
        snapshots = item_custody_metadata.snapshot_many(db, candidates)
        compatible = {
            uid
            for uid, state in snapshots.items()
            if uid not in offered and item_custody_metadata.identity(state) == fresh
        }
    (placement,) = inventory_product_placement.plan(
        dict(id=owner, inventory_containers=bags, inventory_items=items, builds=builds),
        {reference: quantity},
        stack_rules={reference: dict(rule, maximum=maximum)},
        mergeable=lambda item: item["uid"] in compatible,
        whole_quantity=True,
    )
    return placement


class ShopService:
    def __init__(self, store):
        self.store = store
        self.public_cache = None

    def catalog_revision(self):
        with self.store.connection() as db:
            return db.execute(
                "SELECT revision FROM shop_catalog_revision WHERE id=1"
            ).fetchone()["revision"]

    def load_public_catalog(self):
        # One MVCC snapshot binds both collections to the same invalidation revision.
        with self.store.connection() as db:
            db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            revision = db.execute(
                "SELECT revision FROM shop_catalog_revision WHERE id=1"
            ).fetchone()["revision"]
            categories = db.execute(
                "SELECT * FROM shop_categories WHERE enabled ORDER BY sort_order,id"
            ).fetchall()
            articles = _public_articles(db)
        return {
            "revision": revision,
            "categories": [dict(row) for row in categories],
            "articles": articles,
        }

    def public_catalog(self):
        if self.public_cache is not None:
            return self.public_cache.get()
        return self.load_public_catalog()

    def _authenticate(self, db, token):
        if not isinstance(token, str) or not 20 <= len(token) <= 512:
            raise PermissionError("Invalid shop authentication")
        row = db.execute(
            "SELECT t.account_id,t.generation,s.character_id FROM tokens t "
            "JOIN sessions s ON s.account_id=t.account_id AND s.generation=t.generation "
            "WHERE t.digest=%s AND t.kind='api' AND t.expires_at>%s AND s.expires_at>%s",
            (self.store.digest(token), self.store.now(), self.store.now()),
        ).fetchone()
        if row is None:
            raise PermissionError("Shop session expired; reconnect to the game")
        return dict(row)

    def authenticate(self, token):
        with self.store.connection() as db:
            return self._authenticate(db, token)

    def balance(self, token):
        with self.store.connection() as db:
            auth = self._authenticate(db, token)
            return db.execute(
                "SELECT kamas FROM account_wallets WHERE account_id=%s",
                (auth["account_id"],),
            ).fetchone()["kamas"]

    def categories(self):
        with self.store.connection() as db:
            rows = db.execute(
                "SELECT * FROM shop_categories WHERE enabled ORDER BY sort_order,id"
            ).fetchall()
        return [dict(row) for row in rows]

    def catalog(self):
        with self.store.connection() as db:
            return _public_articles(db)

    @staticmethod
    def _receipt(row):
        return dict(
            order_id=row["id"],
            account_id=row["account_id"],
            character_id=row["character_id"],
            balance=row["balance"],
            article_id=row["article_id"],
            price_kamas=row["price_kamas"],
            item=dict(
                uid=row["item_uid"], reference=row["item_ref"], quantity=row["quantity"]
            ),
        )

    def purchase(self, token, article_id, request_key, *, expected_price=None):
        from wakfu_server import shop_feedback

        try:
            return self._purchase(
                token, article_id, request_key, expected_price=expected_price
            )
        except shop_feedback.InventoryFull as error:
            shop_feedback.record(self.store, error, request_key)
            raise

    def _purchase(self, token, article_id, request_key, *, expected_price=None):
        if type(article_id) is not int or article_id <= 0:
            raise ValueError("Invalid shop article")
        if not isinstance(request_key, str) or not 1 <= len(request_key) <= 200:
            raise ValueError("Invalid shop operation key")
        from wakfu_server.inventory_move import STACKS
        from wakfu_server.inventory_items import grant
        from wakfu_server.inventory_product_placement import NoProductSpace

        with self.store.connection() as db:
            auth = self._authenticate(db, token)
            account = auth["account_id"]
            # Account lock serializes retries and purchases across characters.
            db.execute("SELECT id FROM accounts WHERE id=%s FOR UPDATE", (account,))
            auth = self._authenticate(db, token)
            prior = db.execute(
                "SELECT * FROM shop_orders WHERE account_id=%s AND request_key=%s",
                (account, request_key),
            ).fetchone()
            if prior is not None:
                if prior["article_id"] != article_id:
                    raise ValueError("Operation key belongs to a different request")
                return self._receipt(prior)
            character = auth["character_id"]
            if character is None:
                raise ValueError("Select a character before purchasing")
            self.store.lock_character(db, account, auth["generation"], character)
            if db.execute(
                "SELECT 1 FROM combat_fight_participants p JOIN combat_fights f ON f.id=p.fight_id "
                "WHERE p.character_id=%s AND f.status IN ('placement','active') "
                "AND NOT EXISTS (SELECT 1 FROM combat_pve_withdrawals w "
                "WHERE w.fight_id=p.fight_id AND w.character_id=p.character_id) LIMIT 1",
                (character,),
            ).fetchone():
                raise ValueError("Shop purchases are unavailable during combat")
            article = db.execute(
                "SELECT a.* FROM shop_articles a JOIN shop_categories c ON c.key=a.category WHERE a.id=%s AND a.enabled AND c.enabled FOR SHARE OF a,c",
                (article_id,),
            ).fetchone()
            if article is None:
                raise ValueError("Shop article is unavailable")
            if (
                article["item_ref"] in _pet_references()
                and db.execute(
                    "SELECT reference FROM native_pet_models WHERE reference=%s FOR KEY SHARE",
                    (article["item_ref"],),
                ).fetchone()
                is None
            ):
                raise ValueError("Shop pet has no supported companion model")
            if expected_price is not None and article["price_kamas"] != expected_price:
                raise ValueError("The catalog price changed; reopen the shop")
            rule = STACKS.get(article["item_ref"])
            if rule is None or article["quantity"] > min(rule["maximum"], 32767):
                raise ValueError("Shop article is outside the supported native catalog")
            try:
                destination = _delivery_slot(
                    db, character, article["item_ref"], article["quantity"], rule
                )
            except NoProductSpace as error:
                from wakfu_server.shop_feedback import InventoryFull

                raise InventoryFull(account, character, auth["generation"]) from error
            wallet = db.execute(
                "UPDATE account_wallets SET kamas=kamas-%s WHERE account_id=%s AND kamas>=%s RETURNING kamas",
                (article["price_kamas"], account, article["price_kamas"]),
            ).fetchone()
            if wallet is None:
                raise ValueError("Insufficient kamas (OG mirrors the same wallet)")
            if destination["uid"] is None:
                item = grant(
                    self.store,
                    account,
                    auth["generation"],
                    character,
                    reference=article["item_ref"],
                    quantity=article["quantity"],
                    container=destination["container"],
                    slot=destination["slot"],
                    allowed_references=STACKS,
                    db=db,
                )
            else:
                item = db.execute(
                    "UPDATE inventory_items SET quantity=quantity+%s "
                    "WHERE uid=%s AND character_id=%s AND reference=%s "
                    "AND container=%s AND slot=%s AND quantity=%s RETURNING uid",
                    (
                        article["quantity"],
                        destination["uid"],
                        character,
                        article["item_ref"],
                        destination["container"],
                        destination["slot"],
                        destination["quantity"] - article["quantity"],
                    ),
                ).fetchone()
                if item is None:
                    raise ValueError("Shop destination changed during purchase")
            row = db.execute(
                "INSERT INTO shop_orders(id,account_id,character_id,request_key,article_id,item_uid,"
                "item_ref,quantity,price_kamas,balance) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *",
                (
                    secrets.token_hex(16),
                    account,
                    character,
                    request_key,
                    article_id,
                    item["uid"],
                    article["item_ref"],
                    article["quantity"],
                    article["price_kamas"],
                    wallet["kamas"],
                ),
            ).fetchone()
            db.execute(
                "UPDATE shop_purchase_feedback SET delivered_at=now() "
                "WHERE account_id=%s AND character_id=%s AND generation=%s",
                (account, character, auth["generation"]),
            )
            return self._receipt(row)
