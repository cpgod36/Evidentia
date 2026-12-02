"""Merchant/hồ sơ dùng cùng nguồn tiền; chỉ kiểm sự kiện thô (10.S1–S4, S7–S8)."""

from dataclasses import replace
from unittest.mock import patch

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from evidentia.canon import canonical
from evidentia.ledger import WriteRejected
from evidentia_gen import EventSchedule
from tests.gen.test_foundation import customers, source


def registered_shop(ops):
    point = ops.onboarding_point("shop-point")
    party = ops.party("shop", kind="organization")
    account = ops.account("shop", party, point, kind="merchant_settlement")
    return party, account


def test_S1_merchant_payments_use_normal_balanced_transfers_without_special_money():
    ledger, _, ops = source()
    try:
        bank, buyer, supplier = customers(ops)
        _, shop = registered_shop(ops)
        merchant = ops.merchant("shop", shop, mcc="5411")
        ops.deposit("salary", buyer, 100, clearing=bank, external_key="employer")
        ops.transfer("purchase", buyer, shop, 80)
        ops.transfer("supply", shop, supplier, 50)
        assert [ops.balance(a) for a in (bank, buyer, shop, supplier)] == [-100, 20, 30, 50]
        onboarded, = ledger.scan(type_="MerchantOnboarded")
        assert onboarded["payload"]["merchant_id"] == merchant
        assert onboarded["payload"]["settlement_account_id"] == shop
        assert onboarded["payload"]["legal_name"].startswith("id:")
        assert "shop" not in canonical(onboarded).decode()
        assert all(ledger.cat.spec(e["type"])[0].family == "world" for e in ledger.scan())
        head = ledger.head()
        assert ops.merchant("shop", shop, mcc="5411") == merchant
        assert ledger.head() == head
        with pytest.raises(ValueError, match="different inputs"):
            ops.merchant("shop", shop, mcc="5732")
        assert ledger.verify_chain()
    finally:
        ledger.db.close()


@pytest.mark.parametrize("party_kind, account_kind", [("individual", "merchant_settlement"),
                                                     ("organization", "wallet"), ("organization", "internal")])
def test_S1_merchant_requires_organization_and_correct_account_type(party_kind, account_kind):
    ledger, _, ops = source()
    try:
        party = ops.party("holder", kind=party_kind)
        account = ops.account("settlement", party, ops.onboarding_point("point"), kind=account_kind)
        before = ledger.head()
        with pytest.raises(ValueError, match="merchant settlement"):
            ops.merchant("bad", account, mcc="5411")
        assert ledger.head() == before
    finally:
        ledger.db.close()


@pytest.mark.parametrize("result", ["match", "mismatch"])
def test_S4_business_declaration_and_verification_keep_reference_assertion_and_retry_identity(result):
    ledger, clock, ops = source()
    try:
        party, _ = registered_shop(ops)
        profile = ops.business_profile("profile", party, activity_kind="retail", sales_channel="store",
                                       expected_monthly_volume=1000)
        verified_fields = ["activity_kind", "sales_channel", "expected_monthly_volume"]
        verification = ops.verify_business_profile("verified", profile, method="license", verifier_key="reviewer",
                                                   fields=verified_fields, result=result)
        declaration = ledger.get(profile)
        verified = ledger.get(verification)
        assert declaration["type"] == "BusinessProfileDeclared" and declaration["assertion"] == "observed"
        assert verified["type"] == "BusinessProfileVerified" and verified["assertion"] == "attested"
        assert verified["payload"]["profile_ref"] == profile
        assert verified["payload"]["party_id"] == party
        assert verified["payload"]["verified_fields"] == verified_fields
        assert verified["payload"]["verified_by"].startswith("id:")
        assert verified["payload"]["result"] == result
        clock.advance_to(clock.now_us() + 1_000_000)
        head = ledger.head()
        assert ops.business_profile("profile", party, activity_kind="retail", sales_channel="store",
                                    expected_monthly_volume=1000) == profile
        assert ops.verify_business_profile("verified", profile, method="license", verifier_key="reviewer",
                                           fields=verified_fields, result=result) == verification
        assert ledger.head() == head
        with pytest.raises(ValueError, match="different inputs"):
            ops.business_profile("profile", party, activity_kind="retail", sales_channel="social")
        with pytest.raises(ValueError, match="different inputs"):
            ops.verify_business_profile("verified", profile, method="site_visit", verifier_key="reviewer",
                                        fields=verified_fields, result=result)
        assert ledger.head() == head
    finally:
        ledger.db.close()


@pytest.mark.parametrize("amount", [-1, True, 1.5, "1000"])
def test_W14_declared_volume_must_be_nonnegative_integer(amount):
    ledger, _, ops = source()
    try:
        party = ops.party("person")
        head = ledger.head()
        with pytest.raises(ValueError, match="integer"):
            ops.business_profile("bad", party, activity_kind="retail", sales_channel="store",
                                 expected_monthly_volume=amount)
        assert ledger.head() == head
    finally:
        ledger.db.close()


def test_S4_invalid_profile_fields_and_event_kind_do_not_write_or_consume_retry_key():
    ledger, _, ops = source()
    try:
        party, shop = registered_shop(ops)
        ops.merchant("shop", shop, mcc="5411")
        with pytest.raises(ValueError):
            ops.business_profile("unknown", "missing", activity_kind="retail", sales_channel="store")
        head = ledger.head()
        with pytest.raises(WriteRejected):
            ops.business_profile("profile", party, activity_kind="retail", sales_channel="invalid")
        assert ledger.head() == head
        profile = ops.business_profile("profile", party, activity_kind="retail", sales_channel="store",
                                       description="Dữ liệu tổng hợp")
        head = ledger.head()
        for fields in ([], ["expected_monthly_volume"], [{}]):
            with pytest.raises(ValueError):
                ops.verify_business_profile("verified", profile, method="license", verifier_key="staff", fields=fields)
        with pytest.raises(WriteRejected):
            ops.verify_business_profile("verified", profile, method="invalid", verifier_key="staff",
                                        fields=["activity_kind"])
        with pytest.raises(WriteRejected):
            ops.verify_business_profile("verified", profile, method="license", verifier_key="staff",
                                        fields=["description"])
        for reference in ("missing", ledger.scan(type_="MerchantOnboarded")[0]["id"]):
            with pytest.raises(ValueError):
                ops.verify_business_profile("verified", reference, method="license", verifier_key="staff",
                                            fields=["activity_kind"])
        assert ledger.head() == head
        ops.verify_business_profile("verified", profile, method="license", verifier_key="staff",
                                    fields=["activity_kind"])
        assert ledger.verify_chain()
    finally:
        ledger.db.close()


def test_S4_merchant_profile_and_verification_retry_after_real_source_rejections():
    ledger, _, ops = source()
    try:
        party, shop = registered_shop(ops)
        spec = ledger.cat.events["MerchantOnboarded"]
        ledger.cat.events["MerchantOnboarded"] = replace(spec, family="derived")
        head = ledger.head()
        with pytest.raises(ValueError, match="world"):
            ops.merchant("shop", shop, mcc="5411")
        assert ledger.head() == head
        ledger.cat.events["MerchantOnboarded"] = spec
        ops.merchant("shop", shop, mcc="5411")
        with (
            patch.object(ledger, "append", side_effect=WriteRejected("W1", "temporary")),
            pytest.raises(WriteRejected),
        ):
            ops.business_profile("profile", party, activity_kind="retail", sales_channel="store")
        profile = ops.business_profile("profile", party, activity_kind="retail", sales_channel="store")
        with (
            patch.object(ledger, "append", side_effect=WriteRejected("W1", "temporary")),
            pytest.raises(WriteRejected),
        ):
            ops.verify_business_profile("verified", profile, method="license", verifier_key="staff",
                                        fields=["activity_kind"])
        ops.verify_business_profile("verified", profile, method="license", verifier_key="staff",
                                    fields=["activity_kind"])
        assert len(ledger.scan(type_="MerchantOnboarded")) == 1
        assert len(ledger.scan(type_="BusinessProfileDeclared")) == 1
        assert len(ledger.scan(type_="BusinessProfileVerified")) == 1
    finally:
        ledger.db.close()


def commerce_world(path, cuts):
    ledger, clock, ops = source(path)
    try:
        bank, buyer, _ = customers(ops)
        party, shop = registered_shop(ops)
        ops.merchant("shop", shop, mcc="5411")
        profile = ops.business_profile("profile", party, activity_kind="retail", sales_channel="store")
        schedule = EventSchedule(clock)
        start = clock.now_us()
        schedule.schedule(start + 1, "salary", lambda: ops.deposit("salary", buyer, 100, clearing=bank,
                                                                   external_key="employer"))
        schedule.schedule(start + 2, "buy", lambda: ops.transfer("purchase", buyer, shop, 70))
        schedule.schedule(start + 3, "verify", lambda: ops.verify_business_profile(
            "verified", profile, method="site_visit", verifier_key="staff", fields=["sales_channel"]))
        for cut in sorted(cuts):
            schedule.advance(start + cut)
        schedule.advance(start + 5)
        assert ledger.verify_chain()
        return canonical(ledger.scan()), ledger.head()
    finally:
        ledger.db.close()


@given(st.lists(st.integers(min_value=0, max_value=5), max_size=8))
@settings(max_examples=12, deadline=None)
def test_S8_commerce_is_invariant_under_advance_partition(cuts):
    assert commerce_world(":memory:", cuts) == commerce_world(":memory:", [])


def test_T2_commerce_database_and_keys_match_byte_for_byte(tmp_path):
    first, second = tmp_path / "one.db", tmp_path / "two.db"
    assert commerce_world(first, []) == commerce_world(second, [1, 2, 3, 4, 5])
    assert first.read_bytes() == second.read_bytes()
    assert first.with_suffix(".db.keys").read_bytes() == second.with_suffix(".db.keys").read_bytes()


def test_S4_business_verification_rejects_party_identifier_before_append():
    ledger, _, ops = source()
    try:
        party, _ = registered_shop(ops)
        profile = ops.business_profile("profile", party, activity_kind="retail", sales_channel="store")
        before = ledger.head()
        with patch.object(ledger, "append", wraps=ledger.append) as append:
            for fields in (["party_id"], ["activity_kind", "party_id"]):
                with pytest.raises(ValueError, match="non-key business"):
                    ops.verify_business_profile("verified", profile, method="license", verifier_key="staff", fields=fields)
            append.assert_not_called()
        assert ledger.head() == before
        ops.verify_business_profile("verified", profile, method="license", verifier_key="staff", fields=["activity_kind"])
        assert ledger.verify_chain()
    finally:
        ledger.db.close()
